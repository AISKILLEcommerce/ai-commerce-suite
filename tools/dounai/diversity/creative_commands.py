"""Operations for the existing offline CLI and WinForms editor."""
import collections,json,sqlite3,time
from contextlib import closing
from pathlib import Path
from .library import ROOT,read,digest

def execute(action,file,db,out=None):
    from batch import dump
    from .creative_library import library,settings,save_library,resolved_references
    project=ROOT.parent;target=Path(out) if out else project/'data/v3-reports'
    if action=='creative-library':return dict(parameters=list(library().values()),profiles=settings(),references=resolved_references())
    if action=='creative-profiles':return settings()
    if action=='creative-save':return save_library(read(file))
    if action=='creative-reset':
        current=library();defaults={x['id']:x for x in read(ROOT/'creative_library.defaults.json')['parameters']}
        # Custom IDs survive as disabled entries; old plan snapshots continue to resolve.
        for k,p in current.items():
            if k not in defaults:defaults[k]=dict(p,enabled=False)
        return save_library({'parameters':list(defaults.values())})
    if action=='creative-config':
        cfg=settings(read(file));dump(ROOT/'creative_profiles.before-edit.json',read(ROOT/'creative_profiles.json'));dump(ROOT/'creative_profiles.json',cfg);return {'saved':True}
    if action=='facts':
        path=project/'data/product-facts.json';return read(path) if path.exists() else {}
    if action=='facts-save':
        from .product_facts import normalize
        obj=read(file)
        if not isinstance(obj,dict):raise ValueError('商品事实库需要以商品名或product_key为键的对象')
        normalized={k:normalize(v,v.get('product_name',k)) for k,v in obj.items()}
        path=project/'data/product-facts.json'
        if path.exists():dump(path.with_name('product-facts.before-edit.json'),read(path))
        dump(path,normalized);return {'saved':True,'products':len(normalized)}
    if action=='creative-history':
        from .creative_service import migrate,index_history
        migrate(db);index_history(db,settings()['history_candidates'])
        with closing(sqlite3.connect(db)) as c:
            c.row_factory=sqlite3.Row
            return {'items':[dict(r) for r in c.execute('SELECT job_id,product_key,assignment_id,content_fingerprint,unknown_fields,created FROM creative_content_history ORDER BY created DESC LIMIT ?',(settings()['history_candidates'],))],'scope':'缺少的历史创意字段保持unknown；只读取正式队列来源'}
    if action=='creative-approve':
        from .creative_service import approve
        data=read(file);return approve(db,data['assignment_id'],data['script_key'],data['reason'])
    if action=='migrate-v3':
        from .creative_service import migrate
        migrate(db);return {'migrated':True,'version':3,'scope':'只新增表和索引，不修改jobs及attempts'}
    if action=='audit-history':return audit_history(db,target)
    if action=='subtitles':
        from subtitles import burn
        data=read(file);return burn(data['folder'],data.get('reviewed') is True,data.get('config'))
    raise ValueError('未知离线创意命令')

def audit_history(db,out):
    from batch import dump
    from .behavior_similarity import descriptor,classify,SUBJECT_RULES
    out=Path(out);out.mkdir(parents=True,exist_ok=True);items=[];skipped=[]
    # Only canonical production jobs. Never enumerate abandoned draft/test directories.
    with closing(sqlite3.connect(db)) as c:
        c.row_factory=sqlite3.Row
        rows=c.execute('SELECT id,title,folder,state,script_key FROM jobs ORDER BY created LIMIT 500').fetchall()
        for row in rows:
            folder=Path(row['folder'])
            if any(word in str(folder) for word in ('作废','discarded')):skipped.append(row['id']);continue
            source=folder/'script.json';meta=folder/'job.json'
            if not source.exists() or not meta.exists():continue
            s=read(source);j=read(meta);b=descriptor(s);speech=' '.join(x.get('audio_de','') for x in s['shots'] if x.get('audio_mode')=='speak')
            camera_only=all(x in ('static_display','inspect_product') for x in b['actual']['subject']) and s['brief'].get('actor_mode')=='none'
            items.append(dict(task_id=row['id'],title=row['title'],state=row['state'],source=str(source),compiled_prompt_characters=len(j.get('prompt','')),video_type=s['brief'].get('video_type'),actor_mode=s['brief'].get('actor_mode','unknown'),usage_mode=s['brief'].get('usage_mode','unknown'),has_visual_profile=bool(s.get('visual_profile')),camera_only_observation=camera_only,behavior=b,opening_words=speech.split()[:4],speech_shape=digest([len(repr(x.get('audio_de','')).split()) for x in s['shots']]),creative_fields='known' if s.get('creative_profile') else 'unknown'))
    formal40=[x for x in items if '_新类型_' in x['title']][:40]
    def stats(data):
        patterns=collections.defaultdict(list)
        for x in data:patterns[x['behavior']['fingerprints']['action_sequence_fingerprint']+'|'+x['behavior']['fingerprints']['camera_sequence_fingerprint']].append(x)
        cross=[dict(count=len(v),types=sorted({x['video_type'] for x in v}),task_ids=[x['task_id'] for x in v]) for v in patterns.values() if len({x['video_type'] for x in v})>1]
        return dict(count=len(data),all_no_actor=bool(data) and all(x['actor_mode']=='none' for x in data),visual_profile_missing=sum(not x['has_visual_profile'] for x in data),camera_only_observation=sum(x['camera_only_observation'] for x in data),repeated_action_camera_groups=sum(len(v)>1 for v in patterns.values()),cross_type_same_actions=cross,opening_patterns=dict(collections.Counter(' '.join(x['opening_words']) for x in data)),unknown_creative_fields=sum(x['creative_fields']=='unknown' for x in data))
    result=dict(actual_production_samples=stats(items),formal_40_from_canonical_queue=stats(formal40),items=items,skipped_discarded=skipped,scope='实际正式任务归档的本地行为归类；统计不预设检出率，unknown不补造为已知，不代表成片质量结论')
    dump(out/'历史同质化检测报告.json',result);return result
