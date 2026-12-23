"""Offline UI/CLI bridge: no account API imports or video submission."""
import argparse,json,sys,shutil
from pathlib import Path
from diversity.library import ROOT,read,library,settings
def main():
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    if hasattr(sys.stderr,'reconfigure'):sys.stderr.reconfigure(encoding='utf-8')
    extended=['creative-library','creative-profiles','creative-save','creative-reset','creative-config','facts','facts-save','creative-history','creative-approve','migrate-v3','audit-history','subtitles']
    p=argparse.ArgumentParser();p.add_argument('action',choices=['library','save','reset','plan','check','cancel','import-history']+extended);p.add_argument('file',nargs='?');p.add_argument('--out');p.add_argument('--db');a=p.parse_args()
    from batch import DATA,dump,script_fingerprint,check
    db=Path(a.db) if a.db else DATA/'queue.sqlite3'
    if a.action in extended:
        from diversity.creative_commands import execute
        result=execute(a.action,a.file,db,a.out)
    elif a.action=='library':result={'parameters':list(library().values()),'profiles':read(ROOT/'profiles.json')}
    elif a.action=='save':
        obj=read(a.file);tmp=ROOT/'style_library.edit.json';dump(tmp,{'schema_version':1,'parameters':obj['parameters']})
        try:library(tmp)
        finally:tmp.unlink(missing_ok=True)
        old=library();new=obj['parameters']
        if {x['id'] for x in new}!=set(old):raise ValueError('UI编辑不允许删除或重命名参数ID；请启用/停用')
        for x in new:
            previous=old[x['id']]
            if any(x.get(k)!=previous.get(k) for k in ('prompt','description','name','negative_prompt','family','compatible_tags','conflict_tags')):x['version']=previous['version']+1
        cfg=obj['profiles'];settings(cfg.get('default_mode','original'),cfg)
        dump(ROOT/'style_library.before-edit.json',read(ROOT/'style_library.json'));dump(ROOT/'profiles.before-edit.json',read(ROOT/'profiles.json'))
        dump(ROOT/'style_library.json',{'schema_version':1,'parameters':new});dump(ROOT/'profiles.json',cfg);result={'saved':True}
    elif a.action=='reset':
        dump(ROOT/'style_library.before-edit.json',read(ROOT/'style_library.json'));shutil.copyfile(ROOT/'style_library.defaults.json',ROOT/'style_library.json');result={'reset':True,'scope':'仅恢复参数库；不修改计划、历史、任务和账号'}
    elif a.action=='plan':
        from diversity.service import plan_request
        result=plan_request(a.file,a.out,db);result={k:v for k,v in result.items() if k not in ('assignments','products')}
    elif a.action=='cancel':
        from diversity.history import cancel
        cancel(db,a.file);result={'cancelled':a.file}
    elif a.action=='import-history':
        from diversity.history import import_legacy
        result={'legacy_rows':import_legacy(db,library())}
    else:
        from diversity.service import preflight
        manifest=Path(a.file).resolve();obj=read(manifest);jobs=[]
        for j in obj['jobs']:
            j=dict(j);j['script']=read(manifest.parent/j['script']) if isinstance(j['script'],str) else j['script'];j['images']=[str((manifest.parent/x).resolve()) for x in j['images']];jobs.append(j)
        out=Path(a.out) if a.out else DATA/'diversity-manifest-checks'
        if any(j['script'].get('visual_profile') or j['script'].get('script_schema_version')==3 for j in jobs) or obj.get('diversity_mode','original')!='original':
            result=preflight(jobs,db,out,obj.get('diversity_mode','standard'),obj.get('rewrite_round',0));result=result['summary']
        else:
            from diversity.service import history_scripts
            from diversity.similarity import detect
            historical=history_scripts(db);known={x['script_key'] for x in historical};items=[]
            for i,j in enumerate(jobs):
                r=check(j['script'],j.get('product_name',j['title']));key=script_fingerprint(j['script']);items.append({'id':j.get('title',str(i)),'script':j['script'],'prompt':r['compiled']['prompt'],'script_key':key,'already_queued':key in known})
            result=detect(items,historical,settings());dump(out/'原始草稿清单.json',{'jobs':jobs});dump(out/'脚本相似度报告.json',result);dump(out/'待重新创作清单.json',{'items':[r for r in result['items'] if not r['passed']],'scope':'离线检测旧稿，不修改历史或入队'})
            if not result['passed']:raise ValueError('脚本相似度未通过；报告：'+str(out))
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':
    try:main()
    except Exception as e:
        print(str(e),file=sys.stderr);sys.exit(2)
