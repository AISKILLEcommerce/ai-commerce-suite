"""Excel and authored scripts -> validated queue -> generation -> verified archive."""
import argparse,collections,hashlib,json,sys,time
from pathlib import Path
from batch import ROOT,DATA,Queue,Client,check,dump,script_fingerprint,validate_type_distribution
from sheet_tasks import parse_workbook
from image_quality import inspect_image
def prepare(request_file,out=None,db=None):
    db=Path(db) if db else DATA/'queue.sqlite3'
    request_file=Path(request_file).resolve();request=json.loads(request_file.read_text(encoding='utf-8-sig'))
    if not request.get('manifest'):raise ValueError('尚未提供脚本清单；创作前请先运行pipeline.py plan 请求.json')
    workbook=(request_file.parent/request['excel']).resolve() if request.get('excel') else None;manifest=(request_file.parent/request['manifest']).resolve()
    source=json.loads(manifest.read_text(encoding='utf-8-sig'));jobs=source.get('jobs',[])
    if not jobs:raise ValueError('脚本清单为空；需先由助手看图并按技能创作脚本')
    stamp=hashlib.sha256((workbook.read_bytes() if workbook else request_file.read_bytes())+manifest.read_bytes()).hexdigest()[:16]
    out=Path(out).resolve() if out else DATA/'pipeline-batches'/stamp;out.mkdir(parents=True,exist_ok=True)
    production_config=json.loads((ROOT/'config.json').read_text(encoding='utf-8-sig')) if (ROOT/'config.json').exists() else {}
    if workbook:
        if workbook.suffix.lower()!='.xlsx':raise ValueError('自动批次需要.xlsx任务表')
        extracted=parse_workbook(workbook,out/'参考图',production_config);selection=request.get('rows')
        if selection is not None and (not isinstance(selection,list) or any(type(n) is not int for n in selection)):raise ValueError('rows必须为Excel行号整数列表')
        selected=[r for r in extracted['rows'] if selection is None or r['row'] in selection]
        if not selected or selection is not None and len(selected)!=len(set(selection)):raise ValueError('所选任务行不存在或跨工作表行号重复')
    else:
        from diversity.service import products_from_request
        _,selected,extracted,_=products_from_request(request_file,out)
    normalized=[];groups={r['source_row_id']:[] for r in selected};keys=set();types=collections.Counter()
    aliases=request.get('product_aliases',{})
    if not isinstance(aliases,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in aliases.items()):raise ValueError('商品别名必须是名称映射')
    for item in jobs:
        refs=[(manifest.parent/p).resolve() for p in item.get('images',[])]
        hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in refs]
        declared=item.get('product_name','');declared=aliases.get(declared,declared)
        matches=[r for r in selected if r['image_sha256']==hashes and r['product_name']==declared]
        # A name is required to disambiguate reused pictures between products.
        if len(matches)>1:matches=[r for r in matches if r['product_name']==item.get('product_name')]
        if len(matches)!=1:raise ValueError('脚本参考图无法唯一匹配所选表格行：'+item.get('title',''))
        row=matches[0];script=item.get('script')
        if isinstance(script,str):script=json.loads((manifest.parent/script).read_text(encoding='utf-8-sig'))
        from diversity.creative_service import boundary
        boundary([dict(item,script=script)],db,request.get('diversity',{}).get('mode')=='original' or request.get('compatibility_mode')=='original')
        compile_mode=item.get('compilation_mode',request.get('compilation_mode',source.get('compilation_mode','optimized' if script.get('production_contract') or script.get('creative_profile',{}).get('execution_version')=='sseu-execution-3.4' else 'original')))
        from publishing_copy import validate_copy
        validate_copy(item.get('publishing_copy'),script.get('product_facts'))
        result=check(script,row['product_name'],script.get('speech_profile','fast_commerce') if script.get('visual_profile') else 'fast_commerce',compile_mode,request.get('prompt_options'))
        from _prompt_modes import review_satisfied
        if script.get('creative_profile',{}).get('execution_version')!='sseu-execution-3.4' and compile_mode!='original' and not review_satisfied(result['compiled'],script,item.get('prompt_review')):raise ValueError('提示词冲突需人工复核；未入队')
        if not result['validation']['ready']:raise ValueError('脚本结构未通过：'+item.get('title',''))
        fingerprint=script_fingerprint(script)
        if fingerprint in keys:raise ValueError('批次含重复脚本')
        keys.add(fingerprint);kind=script['brief']['video_type'];types[kind]+=1
        materials=[]
        for i,path in enumerate(row['images']):
            cell=row.get('image_cells',[])[i] if i<len(row.get('image_cells',[])) else ''
            image_source=row['image_materials'][i]['source'] if workbook else '请求清单原图：'+str(item.get('images',[])[i])
            proof=inspect_image(path,production_config if workbook else {},product_name=row['product_name'],source=image_source,source_row_id=row['source_row_id'],source_cell=cell)
            if proof['status']=='blocked':raise ValueError('入队前素材检测失败：'+item.get('title','')+'；'+proof.get('error','图片不可用'))
            materials.append(proof)
        job=dict(item,compilation_mode=compile_mode,product_name=row['product_name'],images=row['images'],image_materials=materials,script=script,source_row_id=row['source_row_id'])
        job.pop('_video_type',None);normalized.append(job);groups[row['source_row_id']].append(job)
    for row in selected:
        product_jobs=groups[row['source_row_id']]
        if len(product_jobs)!=row['quantity']:raise ValueError(f'{row["product_name"]}要求{row["quantity"]}条，但脚本为{len(product_jobs)}条')
        validate_type_distribution(product_jobs)
    mode=request.get('diversity',{}).get('mode','standard');diversity_result=None
    if request.get('compatibility_mode')=='original':mode='original'
    if request.get('diversity_plan'):
        vp=json.loads((request_file.parent/request['diversity_plan']).read_text(encoding='utf-8-sig'));expected={a['assignment_id'] for a in vp['assignments']}
        actual={j['script'].get('visual_profile',{}).get('assignment_id') for j in normalized}
        if actual!=expected:raise ValueError('脚本创作编号与所选多样性计划不完全对应')
        mode=vp['mode']
    if mode!='original' or any(j['script'].get('visual_profile') for j in normalized):
        from diversity.service import preflight
        diversity_result=preflight(normalized,db,out,mode,request.get('rewrite_round',0))
    dump(out/'已校验任务清单.json',{'jobs':normalized,'prompt_options':request.get('prompt_options'),'diversity_mode':mode,'compatibility_mode':'original' if request.get('diversity',{}).get('mode')=='original' or request.get('compatibility_mode')=='original' else None,'rewrite_round':request.get('rewrite_round',0)})
    plan={'prepared_at':time.strftime('%Y-%m-%d %H:%M:%S'),'request':str(request_file),'excel':str(workbook),'excel_sha256':extracted['source_sha256'],'source_manifest':str(manifest),'normalized_manifest':str(out/'已校验任务清单.json'),'job_count':len(normalized),'rows':[{'row':r['row'],'product_name':r['product_name'],'quantity':r['quantity'],'reference_count':len(r['images'])} for r in selected],'type_counts':dict(types),'script_keys':sorted(keys),'max_active':4,'interval_seconds':5,'scope':'Excel和脚本校验通过；准备阶段未提交视频。脚本由助手实际看图后创作，本机入口不伪装成独立文字模型。'}
    review_queue=Queue(db.parent)
    review_queue.add(out/'已校验任务清单.json',draft_only=True)
    plan['final_prompt_review']=review_queue.last_review
    plan['reassign_unsubmitted']=request.get('reassign_unsubmitted') is True
    plan['workflow']=dict(plan_generated=all(j['script'].get('visual_profile') for j in normalized),scripts_authored=True,scripts_validated=True,enqueue_allowed=False,review_state="pending_review",scope='规则通过；未提交，未人工审片')
    if diversity_result:plan['diversity']=diversity_result['summary']
    dump(out/'自动批次计划.json',plan);return plan,out
def report(q,plan,out):
    selected=[r for r in q.rows() if r['script_key'] in plan['script_keys']];counts=dict(collections.Counter(r['state'] for r in selected));items=[]
    for row in selected:
        folder=Path(row['folder']);proof=folder/'media-check.json';verification=json.loads(proof.read_text(encoding='utf-8')) if proof.exists() else None
        items.append({'id':row['id'],'title':row['title'],'state':row['state'],'account_id':row['account_id'],'remote':row['remote'],'file':str(folder/'成片.mp4'),'error':row['error'],'media_verified':bool(verification and verification.get('passed'))})
    complete=len(items)==plan['job_count'] and all(x['state']=='completed' and x['media_verified'] for x in items)
    active=any(r['state'] in ('submitting','submitted','downloading') for r in selected)
    state='completed' if complete else 'running' if active else 'waiting_quota' if counts.get('waiting_quota') else 'quota_review' if counts.get('quota_review') else 'waiting_for_accounts' if counts.get('ready') or counts.get('waiting_account') else 'needs_attention'
    result={'updated_at':time.strftime('%Y-%m-%d %H:%M:%S'),'state':state,'requested':plan['job_count'],'counts':counts,'verified_completed':sum(x['state']=='completed' and x['media_verified'] for x in items),'max_active':q.max_active,'archive_root':str(q.archive_root),'items':items,**q.pool.summary()}
    if plan.get('diversity'):result['diversity']=plan['diversity']
    dump(out/'自动批次报告.json',result)
    (out/'成片与异常目录.txt').write_text('自动批次状态：'+state+'\n\n'+'\n\n'.join(x['title']+'\n状态：'+x['state']+'\n'+(x['file'] if x['state']=='completed' else x['error']) for x in items),encoding='utf-8')
    return result
def run_request(request_file):
    plan,out=prepare(request_file);q=Queue()
    import msvcrt
    with (q.root/'runner.lock').open('a+b') as lock:
        lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError('已有调度器运行，计划已保存；请使用同一任务台，禁止启动第二个提交进程') from None
        added=q.add(plan['normalized_manifest']);dump(out/'入队记录.json',{'added':added,'already_present':plan['job_count']-added,'started_at':time.strftime('%Y-%m-%d %H:%M:%S')})
        if plan.get('reassign_unsubmitted'):
            from resubmit_ready import release_unsubmitted
            dump(out/'待提交重分配结果.json',release_unsubmitted(q,Client(),set(plan['script_keys'])))
        q.run(interval=5,on_tick=lambda current:report(current,plan,out))
        return report(q,plan,out)
def main():
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    p=argparse.ArgumentParser();p.add_argument('action',choices=('plan','prepare','run','report'));p.add_argument('request');p.add_argument('--out');p.add_argument('--db',type=Path,help='仅plan离线测试可指定隔离数据库');args=p.parse_args()
    if args.action=='plan':
        from diversity.service import plan_request
        result=plan_request(args.request,args.out,args.db)
        result={k:v for k,v in result.items() if k!='assignments'}
    elif args.action=='run':result=run_request(args.request)
    else:
        plan,out=prepare(args.request,args.out,args.db);result=report(Queue(args.db.parent) if args.db else Queue(),plan,out) if args.action=='report' else plan
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':
    try:main()
    except Exception as e:
        dump(DATA/'pipeline-last-error.json',{'updated_at':time.strftime('%Y-%m-%d %H:%M:%S'),'error':type(e).__name__+': '+str(e)[:1500],'request':sys.argv[2] if len(sys.argv)>2 else ''})
        raise
