"""Offline acceptance, authored examples and read-only historical replay."""
import copy,hashlib,json,sqlite3,sys
from pathlib import Path
from batch import Queue,check,dump
from diversity.service import plan_request
from diversity.library import library
from diversity.behavior_similarity import classify,CAMERA_RULES,SUBJECT_RULES
from diversity.content_contract import opening_pairs
from pipeline import prepare

OUT=Path('data/content-fix');ROOT=Path.cwd();DB=OUT/'runs'/__import__('uuid').uuid4().hex/'queue.sqlite3'

def main():
    historical=json.loads(Path('data/v32-comparison/V3.2正式对照/comparison.json').read_text(encoding='utf-8'))['items'];replay=[];oldjobs=[]
    for i,item in enumerate(historical,1):
        source=Path(item['source']);raw=source.read_bytes();s=json.loads(raw);r=check(s,item['title'])
        replay.append(dict(title=item['title'],before_prompt=item['reports']['original']['prompt'],after_prompt=r['compiled']['prompt'],audit=r['compiled']['content_contract'],preview=r['compiled']['operator_preview'],ready=r['validation']['ready']))
        oldjobs.append(dict(title=item['title'],script=s));assert raw==source.read_bytes()
    dump(OUT/'历史10条只读回放.json',dict(items=replay,opening_pairs=opening_pairs(oldjobs)))
    q=Queue(DB.parent,archive_root=OUT/'isolated/archive');jobs=[]
    old=json.loads((Path(historical[0]['source']).parent/'job.json').read_text(encoding='utf-8'))
    refs=[str((Path(historical[0]['source']).parent/n).resolve()) for n in old['images']]
    facts=copy.deepcopy(oldjobs[0]['script']['product_facts']);name=facts.get('product_name') or '5英尺仿真散尾葵配白盆'
    # Preserve unknown offer information, while authoring only non-promotional angles.
    angles=[
      dict(title='沙发旁的高度',intent='让想布置沙发旁空位的买家，通过整株与沙发同框，判断150cm的仿真棕榈摆在那里有多高。',need='想看沙发旁空位的装饰高度',reason='整株和沙发的高低关系帮助选择摆放位置',sub=['Wie hoch am Sofa?','1,50 m Gesamthöhe','Dein Platz entscheidet'],audio=['Wie hoch wirkt diese Kunstpalme neben deinem Sofa?','Die Areca ist 150 cm hoch. Im Bild siehst du die ganze Pflanze neben der Sofalehne.','Vergleiche diese Höhe mit deinem freien Platz. Passt dieser grüne Akzent zu deiner Einrichtung?'],zh=['这株仿真棕榈放在沙发旁显得多高？','散尾葵高150厘米，画面展示整株与沙发靠背。','结合空位比较这个高度，这处绿色点缀适合你的布置吗？'],frames=['整株全景平视，沙发靠背与盆底同时入镜','整株全景平视，保留沙发靠背作空间参照','整株全景平视，同一空位保留周围家具'],evidence=['整株与沙发靠背的高低关系','叶冠到盆底完整轮廓；精确高度来自已确认规格','商品与可用空位的空间关系']),
      dict(title='羽状叶近看',intent='让关注仿真植物叶形的买家，通过羽状叶近景，判断细长小叶的排列是否符合自己的款式偏好。',need='挑选前希望近看叶片排列',reason='羽状叶与细长小叶的排列支持款式选择',sub=['Wie sehen die Blätter aus?','Gefiederte Blätter','Dein Stil?'],audio=['Welche Blattform hat diese Kunstpalme?','Hier erkennst du die schmalen Blättchen entlang der Blattachse. Der Bildausschnitt zeigt ihre Anordnung.','Magst du diese gefiederte Form? Schau dir die Blattdetails genauer an.'],zh=['近看这株仿真棕榈的叶片是什么样？','这里能看到沿叶轴排列的细长小叶，画面展示它们的排列。','你喜欢这种羽状叶形吗？进一步看看叶片细节。'],frames=['叶片近景平视，叶轴与两侧小叶清楚入镜','叶片特写平视，固定观察同一叶轴排列','叶片近景平视，同一片叶保留形状'],evidence=['羽状叶与两侧细长小叶','叶轴两侧小叶的排列','同一叶片的轮廓']),
      dict(title='白盆与深色地板',intent='让已有深色地板的买家，通过白盆与深色地板同框，判断这组明暗搭配是否符合家中风格。',need='想比较白色盆体在深色地板上的视觉搭配',reason='白盆和深色地板形成可见明暗对照',sub=['Weiß auf dunklem Boden?','Heller Topf, dunkler Boden','Passt der Kontrast?'],audio=['Passt der weiße Topf dieser Kunstpalme zu dunklem Boden?','Im Bild bildet der helle Topf einen klaren Kontrast zum dunklen Untergrund. Die grünen Blätter bleiben darüber sichtbar.','Gefällt dir diese Kombination? Vergleiche den Kontrast mit deinem Zimmer.'],zh=['这株仿真棕榈的白盆适合深色地板吗？','画面里浅色盆体与深色地面形成明暗对照，上方仍能看见绿色叶片。','你喜欢这个组合吗？结合自己的房间比较明暗搭配。'],frames=['盆体中景平视，白盆与深色地板同框','盆体近景平视，保留周围深色地面','商品中景平视，白盆与地板关系清楚'],evidence=['白盆与深色地面的明暗对照','同一盆体外观和地面色彩关系','白盆与绿色叶片的配色关系'])]
    style=next(p for p in library().values() if p['category']=='visual_style' and '手机' in p['name'] and not any(x in p['prompt'] for x in ('手持','移动','推进')))
    camera=next(p for p in library().values() if p['category']=='camera_style' and '固定' in p['prompt'])
    for i,a in enumerate(angles,1):
        request=dict(products=[dict(product_name=name,quantity=1,images=refs,category='decorative_plant',product_facts=facts,actor_mode='none',speech_profile='natural_talk',video_types=['product_showcase'])],diversity=dict(mode='standard',seed=100+i,locked={'camera_style':camera['id'],'visual_style':style['id']},creative_config={'locked':{'actor_presentation':'actor_presentation__no_actor','narrative_structure':'narrative_structure__detail_evidence','shot_structure':'shot_structure__three'}}),batch_id='content-fix-'+str(i))
        file=OUT/f'example-{i}-request.json';dump(file,request);plan=plan_request(file,OUT/f'plan-{i}',DB);vp=plan['assignments'][0];cp=vp['creative_profile'];p=vp['parameters'];shots=[]
        s=copy.deepcopy(oldjobs[0]['script']);s.update(creative_intent=a['intent'],creative_profile=cp,visual_profile=vp,product_facts=cp['product_facts'],speech_profile='natural_talk')
        s['brief'].update(confirmed_facts='已确认仿真散尾葵，绿色羽状叶，白色盆体；高度150cm，重量4.8kg。',video_type='product_showcase',actor_mode='none',actor='',scene=p['scene']['name']+'：'+p['scene']['prompt']+'；'+p['interior_style']['name']+'：'+p['interior_style']['prompt']+'；'+('深色地板' if i==3 else '沙发旁空位' if i==1 else '商品叶片观察区'),pain=a['need'],core_benefit=a['reason'],result='画面显示：'+a['reason'],offer='无',offer_confirmed=False)
        times=cp['shot_structure']
        for k in range(3):
            action=('相机观察整株与沙发靠背的高低关系' if i==1 else '相机观察羽状叶细长小叶的排列' if i==2 else '相机观察白盆与深色地板的明暗对照')+'，商品静置，结束停稳。'
            if k==0:action=a['frames'][0]+'；'+action
            shots.append(dict(start=times[k],end=times[k+1],stage=['购买问题','画面证据','选择下一步'][k],shot_role=['hook','evidence','cta'][k],shot_size=['wide','close','medium'][i-1],camera_action=classify(p['camera_style']['prompt'],CAMERA_RULES),subject_action='static_display',actor_action='none',product_interaction='none',scene_event=a['reason'],evidence=a['evidence'][k],framing=a['frames'][k]+'；'+p['composition']['prompt'],action=action,camera=p['camera_style']['prompt'],light=p['lighting']['prompt'],emotion='清楚、自然',details='商品与家具位置固定；'+('镜尾直接切入同侧下一证据。' if k<2 else '末镜保持本镜主体停留收束。'),subtitle_de=a['sub'][k],subtitle_zh=a['zh'][k],audio_mode='speak',audio_de=a['audio'][k],audio_zh=a['zh'][k]))
        s['shots']=shots;s['hook'].update(hook_family=cp['hook_family'],hook_visual=a['frames'][0],hook_audio_de=a['audio'][0],hook_audio_zh=a['zh'][0],hook_duration=min(3,times[1]),hook_subject='reference_product',hook_payoff=a['reason'])
        r=check(s,name,compilation_mode='original');dump(OUT/f'example-{i}.json',s);dump(OUT/f'example-{i}-compiled.json',r)
        (OUT/f'example-{i}-豆包完整提示词.txt').write_text(r['compiled']['prompt'],encoding='utf-8')
        pub=dict(creative_id=cp['creative_id'],caption_de=a['audio'][-1],caption_zh=a['zh'][-1],hashtags=['#Kunstpalme','#Wohnideen'])
        manifest=OUT/f'example-{i}-manifest.json';dump(manifest,{'diversity_mode':'standard','jobs':[dict(title=a['title'],product_name=name,images=refs,script=s,publishing_copy=pub,compilation_mode='original')]})
        request.update(manifest=manifest.name);dump(file,request)
        try:
            prepare(file,OUT/f'prepared-{i}',DB);status='passed'
        except Exception as e:status=type(e).__name__+': '+str(e)
        jobs.append(dict(title=a['title'],script=s,compiled=r,normal_prepare=status))
    dump(OUT/'三条新示例及入口验收.json',{'items':jobs,'opening_pairs':opening_pairs(jobs),'paid_generation':False})
    print(json.dumps([dict(title=x['title'],prepare=x['normal_prepare'],ready=x['compiled']['validation']['ready'],issues=x['compiled']['validation']['issues']) for x in jobs],ensure_ascii=False,indent=2))

if __name__=='__main__':main()
