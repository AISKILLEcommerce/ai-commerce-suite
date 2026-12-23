import io
import json
import re
import secrets
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, RedirectResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool
from PIL import Image, ImageOps, UnidentifiedImageError
from .core import ROOT, DATA, db, caption, controlled, settings, video_id
from . import service
from .adapters import ProviderError, providers, binary
from .presentation import snapshot, phase, LABELS, error_label
from .formulas import FORMULA_ID, FORMULA_NAME, MASTER_PROMPT, OPTION_KEYS, build_script
from .models import list_profiles, save_profile, RESOLUTIONS, CAPABILITIES, quality_label, select_models
from . import prompts
from .text_retries import generate as generate_text_with_retry,latest as latest_text_retry,recover as recover_text_retries
from .images import paths as image_paths,save as save_images

app = FastAPI(title='AI 视频本地测试工作台')
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])
app.mount('/static', StaticFiles(directory=ROOT / 'app' / 'static'), name='static')
templates = Jinja2Templates(directory=ROOT / 'app' / 'templates')
templates.env.filters['vid'] = video_id
templates.env.filters['money'] = lambda n: f'{n / 100:.2f}'
templates.env.filters['status_label'] = lambda s: LABELS.get(s, s)
templates.env.filters['quality_label'] = quality_label
templates.env.filters['error_label'] = error_label

@app.middleware('http')
async def local_guard(request, call_next):
    token = request.cookies.get('csrf') or secrets.token_hex(24)
    if request.method == 'POST':
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'detail': '拒绝跨站请求'}, status_code=403)
        # Forms carry synchronizer token; JSON callers use X-CSRF-Token.
        supplied = request.headers.get('x-csrf-token')
        if not supplied and 'multipart/form-data' not in request.headers.get('content-type', ''):
            await request.body()
            form = await request.form()
            supplied = form.get('csrf')
        if not supplied or not secrets.compare_digest(str(supplied), token):
            return JSONResponse({'detail': '页面已失效，请刷新后重试'}, status_code=403)
    request.state.csrf = token
    response = await call_next(request)
    response.set_cookie('csrf', token, httponly=True, samesite='strict')
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; media-src 'self'; frame-ancestors 'none'; form-action 'self'"
    return response

@app.exception_handler(ValueError)
async def invalid(request, exc):
    return templates.TemplateResponse(request=request, name='error.html', context={'message': str(exc)}, status_code=400)

@app.exception_handler(ProviderError)
async def provider_error(request, exc):
    return templates.TemplateResponse(request=request, name='error.html', context={'message': exc.category}, status_code=400)

def page(request, name, **context):
    return templates.TemplateResponse(request=request, name=name, context=context)

def redirect(url):
    return RedirectResponse(url, status_code=303)

@app.get('/')
def home(request: Request):
    if any(k in request.query_params for k in ('q', 'product', 'state')):
        return redirect('/tasks?' + request.url.query)
    return page(request, 'landing.html')

@app.get('/tasks')
def task_center(request: Request):
    with db() as c:
        data = snapshot(c)
    return page(request, 'home.html', **data)

@app.get('/guide')
def guide(request: Request):
    return page(request, 'guide.html')

@app.get('/api/status')
def live_status(batch_id: int | None = None):
    with db() as c:
        data = snapshot(c, batch_id)
    if batch_id is not None and not data['batches']:
        raise HTTPException(404, detail='任务不存在')
    return JSONResponse(data, headers={'Cache-Control': 'no-store'})

@app.get('/products')
def products_page(request: Request):
    with db() as c:
        products = [dict(x) for x in c.execute('SELECT * FROM products WHERE deleted=0 ORDER BY id DESC')]
        batches = []
        for row in c.execute('SELECT * FROM batches ORDER BY id DESC'):
            b = dict(row)
            items = [dict(x) for x in c.execute('SELECT * FROM videos WHERE batch_id=?', (b['id'],))]
            b.update(status=service.batch_status(b, items), total=len(items), done=sum(x['state'] == 'needs_review' for x in items))
            batches.append(b)
    return page(request, 'products.html', products=products)

@app.get('/library')
def library(request: Request):
    with db() as c:
        data = snapshot(c)
    return page(request, 'library.html', **data)

@app.get('/costs')
def costs(request: Request):
    with db() as c:
        data = snapshot(c)
        data['text_fee_pending']=c.execute("SELECT count(*) FROM prompt_ai_requests WHERE fee_status='needs_reconciliation'").fetchone()[0]
    return page(request, 'costs.html', **data)


@app.get('/metrics')
def performance_page(request: Request):
    from .metrics import summary
    from .worker_config import limits
    with db() as c:data=summary(c)
    return page(request,'metrics.html',metrics=data,limits=limits())


@app.get('/api/metrics')
def performance_data():
    from .metrics import summary
    with db() as c:
        c.execute('BEGIN')
        data=summary(c)
    return JSONResponse(data,headers={'Cache-Control':'no-store'})

@app.get('/products/new')
@app.get('/products/{n}/edit')
def product_form(request: Request, n: int = 0):
    with db() as c:
        p = c.execute('SELECT * FROM products WHERE id=? AND deleted=0', (n,)).fetchone()
    if n and not p:
        raise HTTPException(404)
    return page(request, 'product.html', p=dict(p) if p else {},reference_images=image_paths(dict(p)) if p else [])

@app.post('/products')
async def save_product(request: Request):
    f = await request.form()
    values = [str(f.get(k, '')).strip()[:8000] for k in ('sku', 'name', 'color', 'specs', 'facts', 'banned', 'country', 'language')]
    if not values[0] or not values[1] or not values[4] or not values[7]:
        raise ValueError('SKU、名称、已确认事实及语言不能为空')
    n = int(f.get('id') or 0)
    import sqlite3
    try:
        with db(True) as c:
            if n:
                c.execute('UPDATE products SET sku=?,name=?,color=?,specs=?,facts=?,banned=?,country=?,language=? WHERE id=? AND deleted=0', (*values, n))
            else:
                n = c.execute('INSERT INTO products(sku,name,color,specs,facts,banned,country,language) VALUES (?,?,?,?,?,?,?,?)', values).lastrowid
    except sqlite3.IntegrityError:
        raise ValueError('SKU 已存在') from None
    return redirect(f'/products/{n}/edit')

@app.post('/products/{n}/image')
async def upload(request: Request, n: int, image: list[UploadFile] = File(...)):
    with db() as c:
        if not c.execute('SELECT id FROM products WHERE id=? AND deleted=0', (n,)).fetchone():
            raise HTTPException(404)
    refs=await save_images(image)
    try:
        with db(True) as c:
            c.execute('UPDATE products SET image=?,image_refs=? WHERE id=?',(refs[0],json.dumps(refs) if len(refs)>1 else '[]',n))
    except BaseException:
        for rel in refs:controlled(rel,'images').unlink(missing_ok=True)
        raise
    return redirect(f'/products/{n}/edit')

@app.get('/products/{n}/image')
def product_image(n: int,index: int=0):
    with db() as c:
        p = c.execute('SELECT * FROM products WHERE id=?', (n,)).fetchone()
    refs=image_paths(dict(p)) if p else []
    if not 0<=index<len(refs):
        raise HTTPException(404)
    return FileResponse(controlled(refs[index], 'images'))

@app.post('/products/{n}/delete')
def delete_product(n: int):
    with db(True) as c:
        c.execute('UPDATE products SET deleted=1 WHERE id=?', (n,))
    return redirect('/tasks')

@app.get('/settings')
def model_settings(request: Request, edit: int = 0):
    s = settings()
    with db() as c:
        profiles = list_profiles(c, include_disabled=True)
    selected = next((p for p in profiles if p['id'] == f'profile-{edit}'), None)
    if edit and not selected:
        raise HTTPException(404, detail='模型配置不存在')
    return page(request, 'settings.html', settings=s, profiles=profiles, editing=selected,
                resolutions=RESOLUTIONS, capabilities=CAPABILITIES)

@app.post('/settings/models')
async def model_save(request: Request):
    n = save_profile(await request.form())
    return redirect(f'/settings?edit={n}#model-editor')

@app.post('/settings/check')
def check_settings(request: Request):
    _, video = providers()
    binary('FFMPEG_PATH', 'ffmpeg')
    binary('FFPROBE_PATH', 'ffprobe')
    return page(request, 'error.html', message='默认适配器与 FFmpeg/ffprobe 路径检查通过。本检查不提交真实生成；好猫按所选模型读取本机凭据。能力声明：' + json.dumps(video.capabilities(), ensure_ascii=False))

@app.get('/batches/new')
def batch_form(request: Request, product_id: int = 0, formula: str = '', prompt_id: str = '', prompt_revision: int = 0):
    with db() as c:
        products = [dict(x) for x in c.execute('SELECT * FROM products WHERE deleted=0')]
        profiles = list_profiles(c)
        approved_prompt=prompts.get_draft(c,prompt_id) if prompt_id else None
        approved_prompts=[]
        if approved_prompt:
            if approved_prompt['state']!='approved' or approved_prompt['revision']!=prompt_revision:
                raise ValueError('请先在提示词工作台定稿当前版本，再创建任务')
            product_id=approved_prompt['product_id']
            live=c.execute('SELECT * FROM products WHERE id=? AND deleted=0',(product_id,)).fetchone()
            if live:
                product=dict(live);product_hash=prompts.digest(product);seen=set()
                rows=[approved_prompt]
                rows.extend(prompts.get_draft(c,r['id']) for r in c.execute(
                    "SELECT id FROM prompt_drafts WHERE product_id=? AND state='approved' ORDER BY updated DESC,id DESC",
                    (product_id,)).fetchall() if r['id']!=approved_prompt['id'])
                for draft in rows:
                    kind=draft['brief'].get('video_type','pain_solution')
                    if (draft['product_hash']!=product_hash or draft['script'].get('formula_id')!=prompts.FORMULA_ID
                            or kind not in prompts.VIDEO_TYPES or kind in seen):continue
                    draft['brief'].setdefault('video_type',kind)
                    draft['video_type_label']=prompts.VIDEO_TYPES[kind]['label']
                    approved_prompts.append(draft);seen.add(kind)
    return page(request, 'batch_new.html', products=products, selected=product_id, settings=settings(),
                selected_formula=FORMULA_ID if formula == FORMULA_ID else '',
                profiles=profiles, resolutions=RESOLUTIONS, approved_prompt=approved_prompt,
                approved_prompts=approved_prompts,video_types=prompts.VIDEO_TYPES,creation_id=uuid.uuid4().hex)


@app.get('/prompts')
def prompt_center(request: Request):
    with db() as c:
        products=[dict(r) for r in c.execute('SELECT * FROM products WHERE deleted=0 ORDER BY id DESC')]
        drafts=[dict(r) for r in c.execute('SELECT id,title,state,revision,updated FROM prompt_drafts ORDER BY updated DESC,id DESC')]
        text_profiles=[p for p in list_profiles(c) if p['kind']=='text' and p['provider']=='flu']
    return page(request,'prompts_simple.html',products=products,drafts=drafts,text_profiles=text_profiles,video_types=prompts.VIDEO_TYPES,request_id=uuid.uuid4().hex)


@app.post('/prompts/quick')
async def prompt_quick(request: Request,name: str=Form(...),image: list[UploadFile]=File(...),
        request_id: str=Form(...),text_profile_id: str=Form(''),video_type: str=Form('pain_solution')):
    from .quick_prompts import create_image_draft
    from .text_ai import FluText
    prompts.clean_text(name,120)
    if not name.strip():raise ValueError('请填写商品名称')
    with db() as c:
        profiles=[p for p in list_profiles(c) if p['kind']=='text' and p['provider']=='flu']
    profile=next((p for p in profiles if p['id']==text_profile_id),None) if text_profile_id else next(iter(profiles),None)
    if not profile:raise ValueError('请先在模型设置启用真实文本模型，再使用图片创作')
    FluText(profile).credentials()
    refs=await save_images(image)
    try:n,created=create_image_draft(name,refs,request_id,video_type)
    except BaseException:
        for rel in refs:controlled(rel,'images').unlink(missing_ok=True)
        raise
    with db() as c:d=prompts.get_draft(c,n)
    used=image_paths(d['product_json'])
    for rel in refs:
        if rel not in used:controlled(rel,'images').unlink(missing_ok=True)
    if created:
        try:await run_in_threadpool(generate_text_with_retry,n,1,profile['id'])
        except ValueError:pass  # The result page retains input and the controlled call status.
    return redirect('/prompts/'+n)


@app.post('/prompts/{n}/quick-generate')
async def prompt_quick_generate(request: Request,n: str):
    f=await request.form()
    with db() as c:
        d=prompts.get_draft(c,n)
        profiles=[p for p in list_profiles(c) if p['kind']=='text' and p['provider']=='flu']
        unknown=c.execute("SELECT 1 FROM prompt_ai_requests WHERE draft_id=? AND status='unknown'",(n,)).fetchone()
        sending=c.execute("SELECT 1 FROM prompt_ai_requests WHERE draft_id=? AND status='sending'",(n,)).fetchone()
    if d['brief'].get('input_mode')!='image_name':raise ValueError('此操作只用于图片与名称创作')
    if sending:raise ValueError('已有文本调用仍在进行，请等待或先核对供应商状态')
    if unknown and f.get('confirmed_reconciled')!='1':raise ValueError('已有调用结果未知，须先核对并明确确认新一次创作，不会自动重发')
    if not profiles:raise ValueError('请先启用真实文本模型')
    rev=prompts.save_draft(n,int(f['revision']),d['brief'],d['script']['storyboard'])
    try:await run_in_threadpool(generate_text_with_retry,n,rev,profiles[0]['id'])
    except ValueError:pass
    return redirect('/prompts/'+n)


@app.post('/prompts/create')
async def prompt_create(request: Request):
    form=await request.form()
    return redirect('/prompts/'+prompts.create_draft(int(form['product_id'])))


@app.get('/prompts/{n}')
def prompt_detail(request: Request,n: str,revision: int=0):
    recover_text_retries()
    with db() as c:
        retry_run=latest_text_retry(c,n)
        draft=prompts.get_draft(c,n);historical=bool(revision and revision!=draft['revision'])
        if historical:
            old=c.execute('SELECT * FROM prompt_revisions WHERE draft_id=? AND revision=?',(n,revision)).fetchone()
            if not old:raise ValueError('历史版本不存在')
            draft.update(revision=revision,state=old['state'],brief=json.loads(old['brief']),script=json.loads(old['script']))
        history=[dict(r) for r in c.execute('SELECT revision,state,created FROM prompt_revisions WHERE draft_id=? ORDER BY revision DESC',(n,))]
        calls=[dict(r) for r in c.execute('SELECT * FROM prompt_ai_requests WHERE draft_id=? ORDER BY rowid DESC',(n,))]
        for call in calls:call['diagnostics']=json.loads(call.get('diagnostics') or '{}')
        text_profiles=[p for p in list_profiles(c) if p['kind']=='text' and p['provider']=='flu']
        live=c.execute('SELECT * FROM products WHERE id=? AND deleted=0',(draft['product_id'],)).fetchone()
        product_changed=not live or prompts.digest(dict(live))!=draft['product_hash']
    response=page(request,'prompt_editor.html',d=draft,history=history,calls=calls,text_profiles=text_profiles,
        historical=historical,product_changed=product_changed,retry_run=retry_run,requires_reconciliation=any(x['status']=='unknown' for x in calls),brief_fields=prompts.BRIEF_FIELDS,
        routes=prompts.ROUTES,video_types=prompts.VIDEO_TYPES,writing_request=prompts.writing_request(draft))
    response.headers['X-Prompt-Revision']=str(draft['revision'])
    return response


@app.get('/prompts/{n}/status')
def prompt_generation_status(n: str):
    recover_text_retries()
    with db() as c:
        d=prompts.get_draft(c,n);run=latest_text_retry(c,n)
        call=c.execute('SELECT status,diagnostics FROM prompt_ai_requests WHERE draft_id=? ORDER BY rowid DESC LIMIT 1',(n,)).fetchone()
    active=run and run['state'] in ('running','waiting')
    status='sending' if active else ('paused' if run and run['state']=='paused' else (call['status'] if call else 'not_started'))
    retry_info={k:run[k] for k in ('attempts','state','next_at')} if run else None
    return JSONResponse(dict(revision=d['revision'],state=d['state'],ai_status=status,ready=d['script']['ready'],retry=retry_info,diagnostics=json.loads(call['diagnostics'] or '{}') if call else {}),headers={'Cache-Control':'no-store'})


@app.post('/prompts/{n}/save')
async def prompt_save(request: Request,n: str):
    f=await request.form()
    with db() as c:previous=prompts.get_draft(c,n)
    brief={k:str(f.get('brief_'+k,'')) for k in prompts.BRIEF_FIELDS}
    brief['video_type']=str(f.get('brief_video_type',''))
    for key in ('actor_mode','usage_mode','purchase_route'):brief[key]=str(f.get('brief_'+key,''))
    for key in ('facts_confirmed','offer_confirmed'):brief[key]=bool(f.get('brief_'+key))
    shots=[{k:str(f.get(f'shot_{i}_{k}','')) for k in prompts.SHOT_FIELDS} for i in range(7)]
    type_changed=bool(brief['video_type']) and brief['video_type']!=previous['brief'].get('video_type','pain_solution')
    rebuild=f.get('intent')=='outline' or (f.get('intent')=='ai' and type_changed)
    rev=prompts.save_draft(n,int(f['revision']),brief,shots,rebuild=rebuild)
    if f.get('intent')=='ai':
        # Saving first is an optimistic lock: duplicate POSTs cannot charge twice.
        try:await run_in_threadpool(generate_text_with_retry,n,rev,str(f.get('text_profile_id','')))
        except ValueError as exc:
            return JSONResponse({'detail':str(exc)},status_code=400,headers={'X-Prompt-Revision':str(rev)})
    return redirect('/prompts/'+n)


@app.post('/prompts/{n}/approve')
async def prompt_approve(request: Request,n: str):
    f=await request.form();prompts.approve(n,int(f['revision']),bool(f.get('review_confirmed')))
    if f.get('next')=='task':
        with db() as c:d=prompts.get_draft(c,n)
        return redirect(f'/batches/new?prompt_id={n}&prompt_revision={d["revision"]}')
    return redirect('/prompts/'+n)


@app.post('/prompts/{n}/import')
async def prompt_import(request: Request,n: str):
    f=await request.form();prompts.import_shots(n,int(f['revision']),str(f.get('script_json','')))
    return redirect('/prompts/'+n)


@app.get('/prompts/{n}/export')
def prompt_export(n: str,format: str='txt',revision: int=0):
    with db() as c:
        draft=prompts.get_draft(c,n)
        if revision and revision!=draft['revision']:
            row=c.execute('SELECT brief,script FROM prompt_revisions WHERE draft_id=? AND revision=?',(n,revision)).fetchone()
            if not row:raise ValueError('历史版本不存在')
            draft['brief'],draft['script']=json.loads(row['brief']),json.loads(row['script'])
    if format=='json':
        payload=dict(brief=draft['brief'],shots=[{k:s.get(k,'') for k in prompts.SHOT_FIELDS} for s in draft['script']['storyboard']])
        content=json.dumps(payload,ensure_ascii=False,indent=2)
    elif format=='txt':content=draft['script']['copy_text']
    elif format=='srt':
        def stamp(sec):return f'00:00:{sec:02d},000'
        content='\n\n'.join(f"{i+1}\n{stamp(s['start'])} --> {stamp(s['end'])}\n{s['subtitle_de']}" for i,s in enumerate(draft['script']['storyboard']))
    else:raise ValueError('请选择 txt、json 或 srt')
    return Response(content,media_type='application/json' if format=='json' else 'text/plain',headers={
        'Content-Disposition':f'attachment; filename="prompt-{n}-r{revision or draft["revision"]}.{format}"','Cache-Control':'no-store'})

@app.get('/formulas')
def formulas_page(request: Request):
    return page(request, 'formulas.html', formula_id=FORMULA_ID,
                formula_name=FORMULA_NAME, master_prompt=MASTER_PROMPT)

def script_options(form):
    return {k: str(form.get(k, '')).strip()[:4000] for k in OPTION_KEYS}

@app.post('/api/script-preview')
async def preview_script(request: Request):
    f = await request.form()
    options = script_options(f)
    options['creation_id']=str(f.get('creation_id',''))
    options['style']=options.get('style') or '自然生活方式'
    if options.get('script_formula') != FORMULA_ID:
        raise ValueError('请先选择“德国场景转化公式”再预览')
    with db() as c:
        row = c.execute('SELECT * FROM products WHERE id=? AND deleted=0', (int(f['product_id']),)).fetchone()
        if not row:
            raise ValueError('商品不存在')
        select_models(c, options)
        script = build_script(dict(row), options)
    return JSONResponse({'script': script, 'mode': 'local_template', 'submitted': False},
                        headers={'Cache-Control': 'no-store'})

@app.post('/batches')
async def batch_create(request: Request):
    f = await request.form()
    options = script_options(f)
    options['creation_id']=str(f.get('creation_id',''))
    options['style']=options.get('style') or '自然生活方式'
    selected_ids=f.getlist('prompt_selected') if hasattr(f,'getlist') else []
    if options.get('script_formula')==prompts.FORMULA_ID and f.get('prompt_draft_id'):
        if not selected_ids:
            if any(str(k).startswith('prompt_count_') for k in f):raise ValueError('请至少选择一种已定稿的视频类型')
            selected_ids=[str(f['prompt_draft_id'])]
        selections=[]
        for identity in selected_ids:
            if not re.fullmatch(r'[a-f0-9]{32}',identity):raise ValueError('视频类型脚本选择无效，请刷新页面')
            amount=1 if f.get('sample') else int(f.get('prompt_count_'+identity,f.get('count','1')))
            if not 1<=amount<=100:raise ValueError('每种视频类型数量须为 1 至 100')
            selections.append(dict(prompt_draft_id=identity,prompt_revision=str(f.get('prompt_revision_'+identity,f.get('prompt_revision',''))),count=amount))
        if f.get('sample'):
            selections=selections[:1]
            selections[0]['count']=1
        total=sum(x['count'] for x in selections)
        if total>100:raise ValueError('不同视频类型的总数量不能超过 100')
        options['prompt_selections']=selections
        options['prompt_draft_id']=selections[0]['prompt_draft_id']
        options['prompt_revision']=selections[0]['prompt_revision']
        n=service.create_batch(int(f['product_id']),options,f['budget'],f['unit_cost'],total)
    else:
        if any(str(k).startswith('type_count_') for k in f):
            from .distribution import parse
            options['video_type_sequence']=parse(f,int(f['count']),bool(f.get('sample')))
        options.setdefault('style','自然生活方式')
        n = service.create_batch(int(f['product_id']), options, f['budget'], f['unit_cost'], 1 if f.get('sample') else f['count'])
    return redirect(f'/batches/{n}')

@app.get('/batches/{n}')
def batch_detail(request: Request, n: int):
    with db() as c:
        row = c.execute('SELECT * FROM batches WHERE id=?', (n,)).fetchone()
        if not row:
            raise HTTPException(404)
        b = dict(row)
        items = []
        for raw in c.execute('SELECT * FROM videos WHERE batch_id=? ORDER BY id', (n,)):
            v = dict(raw)
            v['phase'] = phase(v, bool(b['paused']))
            v['caption'] = caption(c, v['id'], v['version'])
            v['script'] = json.loads(v['script']) if v['script'] else None
            v['history'] = [dict(x) for x in c.execute('SELECT * FROM captions WHERE video_id=? ORDER BY id DESC', (v['id'],))]
            v['generations'] = []
            for archive in c.execute('SELECT * FROM archives WHERE video_id=? ORDER BY id DESC', (v['id'],)):
                old = dict(archive)
                old['snapshot'] = json.loads(old['record'])
                v['generations'].append(old)
            items.append(v)
        events = [dict(x) for x in c.execute('SELECT e.* FROM events e JOIN videos v ON v.id=e.video_id WHERE v.batch_id=? ORDER BY e.id DESC LIMIT 50', (n,))]
    return page(request, 'batch.html', b=b, items=items, options=json.loads(b['options']), product=json.loads(b['product_json']), status=service.batch_status(b, items), events=events)

@app.post('/batches/{n}/pause')
async def pause(request: Request, n: int):
    f = await request.form()
    with db(True) as c:
        c.execute('UPDATE batches SET paused=?,reason=? WHERE id=?', (0 if f.get('resume') else 1, '', n))
    return redirect(f'/batches/{n}')

@app.post('/videos/{n}/{action}')
async def video_action(request: Request, n: int, action: str):
    f = await request.form()
    if action == 'retry':
        service.retry(n, int(f['version']))
    elif action == 'regenerate':
        service.regenerate(n, int(f['version']))
    elif action == 'settle-fee':
        if not f.get('confirmed_fee'):
            raise ValueError('请先人工核对供应商费用，再勾选确认')
        service.settle_fee(n, int(f['version']), str(f['amount']))
    elif action == 'resolve':
        service.resolve_unknown(n, str(f.get('provider_id', '')).strip() or None, bool(f.get('confirmed')), int(f['version']), bool(f.get('confirmed_match')))
    elif action == 'caption':
        service.edit_caption(n, str(f.get('text', ''))[:8000], str(f.get('tags', ''))[:2000], str(f.get('translation', ''))[:8000], str(f.get('review')), int(f['version']))
    else:
        raise HTTPException(404)
    with db() as c:
        v = c.execute('SELECT batch_id FROM videos WHERE id=?', (n,)).fetchone()
    return redirect(f'/batches/{v[0]}#video-{n}')

@app.get('/videos/{n}/file')
def video_file(n: int, download: bool = False):
    with db() as c:
        v = c.execute('SELECT * FROM videos WHERE id=?', (n,)).fetchone()
    if not v or not v['path'] or v['state'] != 'needs_review':
        raise HTTPException(404)
    return FileResponse(controlled(v['path'], 'videos'), media_type='video/mp4', filename=f'{video_id(n)}_v{v["version"]}.mp4' if download else None)

@app.post('/batches/{n}/export')
async def batch_export(request: Request, n: int):
    f = await request.form()
    path = service.export_batch(n, bool(f.get('include_pending')))
    return FileResponse(path, filename=f'batch-{n}.zip', media_type='application/zip')

from .director import install_director
install_director(app, page, redirect)

@app.get('/health')
def health():
    return {'ok': True, 'mode': 'per_task', 'video_adapters': ['mock', 'haomao', 'mili', 'reelbox']}
