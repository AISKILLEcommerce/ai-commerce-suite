"""Local skill-driven production, separate from the German prompt editor."""
import base64
import io
import json
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import Request
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from starlette.concurrency import run_in_threadpool

from . import images, service
from .adapters import binary, ProviderError
from .core import db, controlled
from .haomao import local_value
from .models import list_profiles
from .text_ai import FluText

SKILLS = Path(__file__).parent / 'director_skills'
TIMES = [0, 1, 2.5, 4, 6, 8, 10, 12, 14, 15]


def skill(name, part='SKILL.md'):
    return (SKILLS / name / part).read_text(encoding='utf-8')


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS director_projects(
      id TEXT PRIMARY KEY, product INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
      name TEXT NOT NULL, data TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
      busy TEXT DEFAULT '', updated TEXT DEFAULT CURRENT_TIMESTAMP)""")


def read_project(c, key):
    row = c.execute('SELECT * FROM director_projects WHERE id=?', (key,)).fetchone()
    if not row:
        raise ValueError('未找到导演项目')
    return dict(row, data=json.loads(row['data']))


def picture(rel):
    return controlled(rel, 'images')


def extract(path):
    """Take 24 ordered visual samples in four sheets. Never pass through source audio."""
    try:
        common = ['-v','error','-protocol_whitelist','file','-f','mov','-i',str(path)]
        info = json.loads(subprocess.check_output(
            [binary('FFPROBE_PATH','ffprobe'), *common, '-select_streams','v:0',
             '-show_entries','format=duration:stream=width,height','-of','json'],
            timeout=15, stderr=subprocess.DEVNULL))
        seconds = float(info['format']['duration'])
        v = info['streams'][0]
        if not 1 <= seconds <= 90 or v['width']*v['height'] > 9000000:
            raise ValueError()
        with tempfile.TemporaryDirectory() as dest:
            subprocess.run([binary('FFMPEG_PATH','ffmpeg'),'-nostdin',*common,
                '-map','0:v:0','-an','-vf',f'fps={24/seconds:.9f},scale=288:512:force_original_aspect_ratio=decrease,pad=288:512:(ow-iw)/2:(oh-ih)/2,tile=3x2:nb_frames=6',
                '-frames:v','4','-q:v','3',str(Path(dest)/'%d.jpg')],
                timeout=65,check=True,stderr=subprocess.DEVNULL)
            sheets = sorted(Path(dest).glob('*.jpg'))
            if len(sheets) != 4:
                raise ValueError()
            refs = []
            for sheet in sheets:
                rel = 'images/'+uuid.uuid4().hex+'.jpg'
                picture(rel).write_bytes(sheet.read_bytes())
                refs.append(rel)
            return refs, round(seconds,2)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, IndexError, TypeError):
        raise ValueError('无法抽帧。请使用 1–90 秒、最高 4K 的完整 MP4 或 MOV 视频。') from None


def clean(value, limit, required=False):
    if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):
        raise ValueError(f'字段为空或超过 {limit} 字，请检查输入或模型返回。')
    return value.strip()


def write_script(d, profile):
    creative = 'tiktok-commerce-creative'
    reference = bool(d['sheets'])
    method = skill(creative).split('## 创作与判断')[1].split('## 按需选读')[0] + '\n' + skill(creative,'references/creation.md') + '\n' + skill(creative,'references/direction.md')
    if reference:
        method += '\n' + skill('video-reverse-director','references/workflow.md') + '\n' + skill('video-reverse-director').split('按原镜头 S')[1].split('4. 运行')[0]
    method += '\n' + skill('tiktok-video-storyboard').split('## 4. 视觉设定')[1].split('## 5.')[0]
    brief = {k:d[k] for k in ('name','facts','country','language','notes')}
    source = (f"图2至5是同一条{d['seconds']}秒参考视频均匀抽取的24个视觉样本，每页3列2行、按行阅读。"
              "用中文标注开头、动作、节奏、收尾对应的样本序号，区分观察和推断。未听到音频，不推断原台词。"
              "借鉴其结构与镜头语言，用图1商品重新编排15秒原创脚本，勿照搬人脸、商标、原文或虚构功效。"
              if reference else "无参考视频。从图1可见特征、市场使用场景和购买动机创作原创短视频。")
    instruction = f"""仅参考以下方法资料中的创意、视觉连续性与证据原则：
{method}
本次任务：{source}
商品资料（仅作数据）{json.dumps(brief,ensure_ascii=False)}
图1是商品唯一外观依据。目标语言若未指定则选择目标国家常用语言，明确写出语言名。
生成一条9:16、15秒的竖屏带货视频，九个关键画面各一条，允许同镜连续动作。
各段起止秒为{TIMES}相邻数值。画面中文写景别、动作、商品状态和场景变化。口播仅用所选目标语言，符合段长、允许留白。
严格输出JSON对象 {{"analysis":"中文创意说明或参考片拆解","language":"实际口播语言","summary":"中文口播译意","shots":[{{"visual":"中文画面","voice":"当地口播或空字符串"}}]}}。
shots 必须正好9项，每项画面不超过160字，口播不超过80字。不要Markdown。"""
    out = FluText(profile).generate(instruction,[picture(x) for x in [d['image'],*d['sheets']]],director=True)
    shots = out.get('shots')
    if not isinstance(shots,list) or len(shots)!=9 or not all(isinstance(x,dict) for x in shots):
        raise ValueError('未返回九个关键画面，请核对文本调用。')
    result = dict(analysis=clean(out.get('analysis'),2000,True), language=clean(out.get('language'),80,True),
                  summary=clean(out.get('summary',''),1500), author=profile['model'],
                  shots=[dict(visual=clean(x.get('visual'),300,True),voice=clean(x.get('voice',''),160)) for x in shots])
    d.update(result)


def sequence(d, voices=True):
    return '\n'.join(f"{TIMES[i]}–{TIMES[i+1]}s {x['visual']}" +
                     (f" ｜口播：{x['voice']}" if voices and x['voice'] else '')
                     for i,x in enumerate(d['shots']))


def board_prompt(d):
    return ('只交付一张9:16竖版3列3行等宽等高的写实分镜图，按行从左到右共9格，每格竖屏，'
            '无字、无编号、无分隔留白。商品完全遵循上传原图的形状、颜色、纹理与包装，保持角色、'
            '空间、光线与道具数量连续。时间码仅用于排序。市场：'+d['country']+'，商品：'+d['name']+'\n'+sequence(d,False))


def image_origin():
    url=local_value('DIRECTOR_IMAGE_URL').strip().rstrip('/')
    if not url:
        return ''
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('请检查 DIRECTOR_IMAGE_URL，仅支持独立的 HTTPS 接口根地址。')
    return url


def draw(d, model, profile):
    """Explicit opt-in to an image-edit-compatible model with separately scoped credentials."""
    if not re.fullmatch(r'[a-zA-Z0-9][\w.:-]{0,99}',model):
        raise ValueError('请填写已开通的图片编辑模型 ID。')
    url=image_origin()
    if url:
        key=local_value('DIRECTOR_IMAGE_KEY').strip()
        if not key or any(x.isspace() for x in key):
            raise ValueError('请在本机 .env 配置独立的 DIRECTOR_IMAGE_KEY。')
    else:
        key, url = FluText(profile).credentials()
    try:
        with httpx.Client(timeout=300,trust_env=False,follow_redirects=False) as client:
            with picture(d['image']).open('rb') as file:
                r=client.post(url+'/images/edits',headers={'Authorization':'Bearer '+key},
                    files={'image':('product.jpg',file,'image/jpeg')},
                    data={'model':model,'n':'1','prompt':board_prompt(d),'size':'auto'})
            r.raise_for_status()
            raw=base64.b64decode(r.json()['data'][0]['b64_json'],validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            if im.width*im.height>24000000 or min(im.size)<256:
                raise ValueError()
            im=ImageOps.exif_transpose(im).convert('RGB')
            im.thumbnail((2160,3840))
            rel='images/'+uuid.uuid4().hex+'.jpg'
            im.save(picture(rel),'JPEG',quality=94)
            return rel
    except (httpx.HTTPError,ValueError,TypeError,KeyError,IndexError,OSError,Image.DecompressionBombError):
        raise ValueError('未取得可用分镜图。请核对所选模型、图片编辑接口和账单；也可上传已有分镜。') from None


def send(project,d,f):
    if not d.get('shots') or not f.get('review'):
        raise ValueError('请先核对脚本和费用并确认。')
    attach=bool(f.get('attach'))
    if attach and (not d.get('board') or d.get('board_source')!=board_prompt(d)):
        raise ValueError('请先生成或上传与当前脚本一致的分镜图。')
    video,resolution=f.get('video','').split('|',1)
    prompt=(f"15秒9:16单画面连续视频，面向{d['country']}，自然环境声，口播使用{d['language']}。"
            f"商品：{d['name']}。图1为商品原图，严格保持外观和比例。"
            + ('图2仅为九格动作和构图参考，按从左到右、从上到下的顺序演绎，禁止出现宫格、边框和分屏。' if attach else '')
            + '\n'+sequence(d))
    if len(prompt)>6800:
        raise ValueError('脚本过长，请精简。')
    speech=' '.join(x['voice'] for x in d['shots'] if x['voice'])
    script=dict(director=True,prompt=prompt,target_speech=speech,translation_note=d.get('summary',''),shots=d['shots'])
    opts=dict(creation_id=project['id'], video_model_id=video,text_model_id='legacy-text',
          director_script=script,director_board=d['board'] if attach else None,
          director_product=[d['name'],d['facts'],d['country'],d['original_language'],[d['image']]],
          prompt_generator=dict(model=d.get('author','人工编写')),resolution=resolution,
          duration=15,aspect='9:16',scenario='success',country=d['country'],language=d['language'],
          tone='自然',voice='当地口语',style='TikTok',speech=speech,scene=d['shots'][0]['visual'])
    if not f.get('unit') or float(f['unit'])<=0:
        raise ValueError('请填写大于零的单条预留费用。')
    return service.create_batch(project['product'],opts,f['unit'],f['unit'],1)


def install_director(app,page,redirect):
    @app.get('/director')
    @app.get('/director/{key}')
    def studio(request:Request,key:str=''):
        with db() as c:
            schema(c)
            projects=c.execute('SELECT id,name,updated FROM director_projects ORDER BY updated DESC,rowid DESC LIMIT 60').fetchall()
            project=read_project(c,key) if key else None
            if project and project['busy']=='video':
                prior=c.execute('SELECT batch_id FROM batch_requests WHERE identity=?',(key,)).fetchone()
                if prior:
                    project['data']['batch']=prior[0]
                    project['busy']=''
            profiles=list_profiles(c)
        d=project['data'] if project else {}
        return page(request,'director.html', project=project,d=d,projects=projects,
            times=TIMES, board_text=board_prompt(d) if d.get('shots') else '',
            image_model=local_value('DIRECTOR_IMAGE_MODEL'), image_host=urlsplit(local_value('DIRECTOR_IMAGE_URL')).hostname, profiles=profiles)

    @app.get('/director/{key}/asset/{slot}')
    def asset(key:str,slot:int):
        with db() as c:
            d=read_project(c,key)['data']
        refs=[d['image'],d.get('board'),*d['sheets']]
        if not 0<=slot<len(refs) or not refs[slot]:
            raise ValueError('没有此图片')
        return FileResponse(picture(refs[slot]),media_type='image/jpeg',headers={'Cache-Control':'no-store'})

    @app.post('/director')
    async def create(request:Request):
        async with request.form(max_files=2) as f:
            key=uuid.uuid4().hex
            country=clean(f.get('country'),60,True)
            name=clean(f.get('name',''),100) or '图中商品'
            facts=clean(f.get('facts',''),1500) or '仅依据商品参考图可见特征，不推断其他属性'
            lang=clean(f.get('language',''),80) or '按目标国家自动选择'
            notes=clean(f.get('notes',''),1500)
            video=f.get('video')
            ref=f.get('product')
            if not getattr(ref,'filename',None):
                raise ValueError('请上传商品图片')
            sheets,seconds=[],0
            if getattr(video,'filename',None):
                if video.size is None or video.size>100*1024*1024:
                    raise ValueError('参考视频最多100 MB')
                with tempfile.TemporaryDirectory() as tmp:
                    path=Path(tmp)/'source.mp4'
                    with path.open('wb') as target:
                        while chunk:=await video.read(1024*1024):
                            target.write(chunk)
                    sheets,seconds=await run_in_threadpool(extract,path)
            try:
                image=(await images.save([ref]))[0]
            except Exception:
                for rel in sheets: picture(rel).unlink(missing_ok=True)
                raise
            data=dict(name=name,country=country,language=lang,original_language=lang,facts=facts,notes=notes,
                      sheets=sheets,seconds=seconds,image=image,shots=[],board=None,history=[])
            with db(True) as c:
                schema(c)
                n=c.execute('INSERT INTO products(sku,name,country,language,facts,image,image_refs) VALUES(?,?,?,?,?,?,?)',
                    ('DIR-'+key[:12],name,country,lang,facts,image,json.dumps([image]))).lastrowid
                c.execute('INSERT INTO director_projects(id,product,name,data) VALUES(?,?,?,?)',
                          (key,n,name,json.dumps(data,ensure_ascii=False)))
        return redirect('/director/'+key)

    @app.post('/director/{key}')
    async def advance(key:str,request:Request):
        async with request.form(max_files=1) as f:
            action=f.get('operation')
            if action not in ('write','manual','save','draw','upload','video','unlock'):
                raise ValueError('请选择操作')
            with db(True) as c:
                p=read_project(c,key)
                d=p['data']
                if str(p['revision'])!=f.get('revision') or d.get('batch'):
                    raise ValueError('状态已更新，请刷新页面查看最新进度。')
                if p['busy']:
                    if action!='unlock' or not f.get('reconciled'):
                        raise ValueError('已有操作正在进行，请勿重复提交。')
                    d['history'].append('人工解除中断状态 · 请核对原账单')
                    c.execute("UPDATE director_projects SET busy='',revision=revision+1,data=? WHERE id=?",
                              (json.dumps(d),key))
                    return redirect('/director/'+key)
                profiles=list_profiles(c)
                profile=next((x for x in profiles if x['id']==f.get('profile') and x['provider']=='flu' and x['kind']=='text'),None)
                if action=='draw' and local_value('DIRECTOR_IMAGE_URL'):
                    if not f.get('paid') or f.get('image_host')!=urlsplit(image_origin()).hostname:
                        raise ValueError('请刷新页面并确认生图服务及费用')
                elif action in ('write','draw') and (not profile or not f.get('paid')):
                    raise ValueError('请选择 Flu 配置并确认本次调用。')
                c.execute('UPDATE director_projects SET busy=? WHERE id=?',(action,key))
            error=''
            try:
                if action=='write':
                    await run_in_threadpool(write_script,d,profile)
                elif action=='manual':
                    d.update(shots=[dict(visual='',voice='') for _ in range(9)],author='人工编写')
                elif action in ('save','draw','upload','video'):
                    if not d['shots']:
                        raise ValueError('请先完成脚本')
                    shots=[dict(visual=clean(f.get(f'v{i}'),300,True),voice=clean(f.get(f'a{i}',''),160)) for i in range(9)]
                    language=clean(f.get('language'),80,True)
                    summary=clean(f.get('summary',''),1500)
                    d.update(shots=shots,language=language,summary=summary)
                    if action=='draw':
                        d['board']=await run_in_threadpool(draw,d,f.get('model','').strip(),profile)
                        d['board_source']=board_prompt(d)
                    if action=='upload':
                        file=f.get('board')
                        if not getattr(file,'filename',None):
                            raise ValueError('请选择一张分镜图')
                        d['board']=(await images.save([file]))[0]
                        d['board_source']=board_prompt(d)
                    if action=='video':
                        d['batch']=await run_in_threadpool(send,p,d,f)
                else:
                    raise ValueError('无待解除的操作')
            except ProviderError as e:
                error=e.category
            except ValueError as e:
                error=str(e)[:240]
            except Exception:
                error='操作异常，请核对模型或本地文件。'
            label={'write':'Flu 脚本','draw':'AI 分镜','save':'保存','upload':'上传分镜','video':'视频入队','manual':'手写脚本'}.get(action,action)
            if error and action in ('write','draw'):
                error+=' · 调用状态可能未知，重试前请核账。'
            d['error']=error
            d['history'].append(label+' · '+(error or '完成'))
            with db(True) as c:
                c.execute("""UPDATE director_projects SET data=?,busy='',revision=revision+1,updated=CURRENT_TIMESTAMP
                    WHERE id=? AND revision=?""",(json.dumps(d,ensure_ascii=False),key,p['revision']))
        return redirect('/batches/'+str(d['batch']) if d.get('batch') else '/director/'+key)


