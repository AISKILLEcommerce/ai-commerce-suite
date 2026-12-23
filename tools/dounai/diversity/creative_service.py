"""Shared entry boundary, indexed behavior history and immutable V3 archive proofs."""
import collections,json,sqlite3,time
from contextlib import closing
from pathlib import Path
from .library import digest,read
from .creative_library import settings
from .behavior_similarity import descriptor,detect
from .history import connect

DDL='''
CREATE TABLE IF NOT EXISTS creative_content_history(script_key TEXT PRIMARY KEY,job_id TEXT,product_key TEXT,assignment_id TEXT,content_fingerprint TEXT,descriptor TEXT,unknown_fields TEXT,created REAL);
CREATE INDEX IF NOT EXISTS creative_product_created ON creative_content_history(product_key,created DESC);
CREATE INDEX IF NOT EXISTS creative_content_fingerprint ON creative_content_history(product_key,content_fingerprint);
CREATE TABLE IF NOT EXISTS creative_review_log(assignment_id TEXT,script_key TEXT,status TEXT,created REAL,PRIMARY KEY(assignment_id,script_key));
CREATE TABLE IF NOT EXISTS creative_manual_reviews(assignment_id TEXT,script_key TEXT,reason TEXT,created REAL,PRIMARY KEY(assignment_id,script_key));
CREATE TABLE IF NOT EXISTS creative_history_cache(job_id TEXT PRIMARY KEY,script_key TEXT,signature TEXT,descriptor TEXT,created REAL);
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY,applied REAL,description TEXT);
'''

def migrate(db):
    with connect(db) as con:
        con.executescript(DDL)
        con.execute('INSERT OR IGNORE INTO schema_migrations VALUES(3,?,?)',(time.time(),'Additive SSEU V3 content/history/review indexes; jobs untouched'))

def known_keys(db):
    if not Path(db).exists():return set()
    with closing(sqlite3.connect(db,timeout=30)) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():return set()
        return {r[0] for r in c.execute('SELECT script_key FROM jobs WHERE script_key IS NOT NULL')}

def boundary(jobs,db,explicit_original=False):
    from batch import script_fingerprint
    known=known_keys(db)
    from .ugc_policy import require_new
    require_new(jobs if jobs and all(j["script"].get("creative_profile",{}).get("execution_version")=="sseu-execution-3.4" for j in jobs) else [j for j in jobs if script_fingerprint(j["script"]) not in known])
    for j in jobs:
        s=j.get('script')
        if not isinstance(s,dict):raise ValueError('姣忔潯浠诲姟閮藉繀椤绘彁渚涘彲瑙ｆ瀽鐨勮剁湰JSON')
        version=s.get('script_schema_version',2)
        if script_fingerprint(s) in known:continue
        if version==3:
            if any(not isinstance(s.get(k),dict) for k in ('creative_profile','visual_profile','product_facts')):raise ValueError('新V3任务缺少完整创意、视觉计划或商品事实；请先plan')
            if not isinstance(j.get('publishing_copy'),dict):raise ValueError('每条新V3任务必须有对应独立发布文案')
            if j['publishing_copy'].get('creative_id')!=s['creative_profile'].get('creative_id'):raise ValueError('发布文案与创意编号不一致')
        elif version==2 and explicit_original:continue
        else:raise ValueError('新任务默认SSEU V3；V2旧稿需明确选择compatibility_mode=original，不能静默跳过创意审核')

def index_history(db,limit=500):
    """Bounded canonical jobs only. Cache file signatures; never rewrite archived scripts."""
    import hashlib
    from .history import product_key
    migrate(db);indexed=0
    with connect(db) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():return 0
        rows=c.execute('SELECT id,folder,script_key,created FROM jobs ORDER BY created DESC LIMIT ?',(limit,)).fetchall()
        for row in rows:
            if not row['script_key'] or c.execute('SELECT 1 FROM creative_content_history WHERE script_key=?',(row['script_key'],)).fetchone():continue
            folder=Path(row['folder']);source=folder/'script.json';meta=folder/'job.json'
            if not source.is_file() or not meta.is_file():continue
            s=read(source);j=read(meta);profile=s.get('visual_profile') or {};refs=[folder/x for x in j.get('images',[])]
            pk=profile.get('product_key') or product_key(dict(product_name=j.get('product_name',j.get('title','unknown')),image_sha256=[hashlib.sha256(p.read_bytes()).hexdigest() for p in refs if p.is_file()]))
            b=descriptor(s);unknown=b['unknown_fields']+([] if s.get('creative_profile') else ['creative_profile','narrative_structure','actor_presentation'])
            c.execute('INSERT OR IGNORE INTO creative_content_history VALUES(?,?,?,?,?,?,?,?)',(row['script_key'],row['id'],pk,profile.get('assignment_id','unknown'),b['fingerprints']['content_fingerprint'],json.dumps(b,ensure_ascii=False),json.dumps(unknown),row['created']))
            indexed+=1
    return indexed

def preflight(jobs,db,out,rewrite_round=0):
    from batch import check,script_fingerprint,dump
    selected=[j for j in jobs if j['script'].get('script_schema_version',2)==3]
    if not selected:return None
    if type(rewrite_round) is not int or not 0<=rewrite_round<=2:raise ValueError('只允许初稿和两轮改稿')
    migrate(db);out=Path(out);out.mkdir(parents=True,exist_ok=True);items=[];qualities={};proofs={};cfg=settings();known=known_keys(db)
    from .ugc_policy import require_new
    require_new(selected if selected and all(j['script'].get('creative_profile',{}).get('execution_version')=='sseu-execution-3.4' for j in selected) else [j for j in selected if script_fingerprint(j['script']) not in known])
    index_history(db,cfg['history_candidates'])
    with connect(db) as c:
        for j in selected:
            s=j['script'];cp=s['creative_profile'];key=script_fingerprint(s)
            row=c.execute('SELECT profile,status,expires,job_id FROM visual_assignments WHERE assignment_id=?',(cp['assignment_id'],)).fetchone()
            if not row or json.loads(row['profile'])!=s['visual_profile'] or s['visual_profile'].get('creative_profile')!=cp:raise ValueError('V3计划未登记或快照被修改')
            if row['status'] not in ('reserved','enqueued') or row['status']=='reserved' and row['expires']<time.time():raise ValueError('V3计划已过期或取消')
            failures=c.execute("SELECT count(*) FROM creative_review_log WHERE assignment_id=? AND status!='passed'",(cp['assignment_id'],)).fetchone()[0]
            reviewed=c.execute('SELECT 1 FROM creative_review_log WHERE assignment_id=? AND script_key=?',(cp['assignment_id'],key)).fetchone()
            if failures>=3 and not reviewed:raise ValueError('初稿和两轮改稿仍未通过；等待人工处理，不能通过重置rewrite_round绕过')
            report=check(s,j['product_name'],s.get('speech_profile','natural_talk'));quality=report['compiled']['quality']
            for f in report['compiled'].get('content_contract',{}).get('findings',[]):
                quality['hard_error' if f['level']=='error' else 'warning'].append(dict(field=f['field'],message=f['reason']+' 原文：'+f['original']))
            qualities[key]=quality
            items.append(dict(id=cp['assignment_id'],product_key=cp['product_key'],script_key=key,behavior=quality['behavior'],already_queued=key in known))
            proofs[key]=dict(creative=cp,product_facts=s['product_facts'],quality=quality,behavior=quality['behavior'])
        historical=[]
        for pk in sorted({x['product_key'] for x in items}):
            for r in c.execute('SELECT job_id,script_key,product_key,descriptor FROM creative_content_history WHERE product_key=? ORDER BY created DESC LIMIT ?',(pk,cfg['history_candidates'])):
                historical.append(dict(id=r['job_id'],script_key=r['script_key'],product_key=r['product_key'],behavior=json.loads(r['descriptor'])))
    from .content_contract import opening_pairs
    opening_findings=opening_pairs(selected)
    from .intra_video_quality import rhythm_findings
    rhythm=rhythm_findings(selected)
    dump(out/'节奏与语义复核.json',dict(rhythm=rhythm,semantic_review='未执行语义复核',scope='本地确定性统计。实际语义复核由创作者另行记录。'))
    dump(out/'首屏与购买理由重复报告.json',{'pairs':opening_findings,'scope':'显式匹配与可解释提示，不是完整语义判断'})
    behavior=detect(items,historical,cfg);rejected=[]
    captions=collections.Counter((j['publishing_copy']['caption_de'].strip(),' '.join(j['publishing_copy']['hashtags'])) for j in selected)
    with connect(db) as c:
        for item,r in zip(items,behavior['items']):
            q=qualities[item['script_key']];approved=c.execute('SELECT reason FROM creative_manual_reviews WHERE assignment_id=? AND script_key=?',(item['id'],item['script_key'])).fetchone()
            if approved:
                try:binding=json.loads(approved['reason'])
                except (ValueError,TypeError):binding={}
                job_for_review=next(j for j in selected if script_fingerprint(j['script'])==item['script_key'])
                final=check(job_for_review['script'],job_for_review['product_name'])['compiled']
                if binding.get('final_prompt_sha256')!=final.get('final_prompt_sha256'):approved=None
            blocked=bool(q['hard_error'] or r['status']=='hard_error' or (q['manual_review'] or r['status']=='manual_review') and not approved)
            job=next(j for j in selected if script_fingerprint(j['script'])==item['script_key'])
            pub=job['publishing_copy']
            if captions[(pub['caption_de'].strip(),' '.join(pub['hashtags']))]>1:blocked=True;q['hard_error'].append(dict(field='publishing_copy',message='本批次发布文案与标签组合重复'))
            status='needs_review' if blocked else 'passed';c.execute('INSERT OR IGNORE INTO creative_review_log VALUES(?,?,?,?)',(item['id'],item['script_key'],status,time.time()))
            proofs[item['script_key']]['content_diversity']=r
            if blocked:rejected.append(dict(assignment_id=item['id'],script_key=item['script_key'],quality=q,behavior=r))
    summary=dict(passed=not rejected,count=len(selected),rejected=len(rejected),rewrite_round=rewrite_round,scope='本地事实、结构和行为规则；成片视觉与真实语音仍由人工审核')
    dump(out/'内容多样性报告.json',dict(summary,behavior=behavior));dump(out/'脚本质量检测报告.json',qualities);dump(out/'V3待重新创作清单.json',dict(items=rejected,max_rounds=2,next_action='等待人工处理' if rewrite_round>=2 and rejected else '根据具体风险重写，不改标题绕过'))
    if rejected:raise ValueError('V3生成前审核未通过，整批不入队；详见 '+str(out/'V3待重新创作清单.json'))
    return dict(summary=summary,proofs=proofs)

def commit(con,script,job_id,key):
    cp=script.get('creative_profile')
    if not cp:return
    b=descriptor(script)
    con.execute('INSERT OR IGNORE INTO creative_content_history VALUES(?,?,?,?,?,?,?,?)',(key,job_id,cp['product_key'],cp['assignment_id'],b['fingerprints']['content_fingerprint'],json.dumps(b,ensure_ascii=False),json.dumps(b['unknown_fields']),time.time()))

def archive_proofs(folder,script,proof,task_id,script_key):
    from batch import dump
    cp=script['creative_profile'];link=dict(product_key=cp['product_key'],creative_id=cp['creative_id'],assignment_id=cp['assignment_id'],task_id=task_id,script_key=script_key,schema_version=3,compiler_version='sseu-local-3.0.0')
    values={'商品事实.json':script['product_facts'],'内容创意.json':cp,'创意结构指纹.json':proof['behavior']['fingerprints'],'镜头行为指纹.json':proof['behavior'],'内容多样性报告.json':proof['content_diversity'],'脚本质量检测报告.json':proof['quality']}
    for name,value in values.items():dump(folder/name,dict(value,**link))

def approve(db,assignment_id,script_key,reason):
    if not isinstance(reason,str) or len(reason.strip())<8:raise ValueError('人工复核需填写具体核对依据，至少8字符')
    migrate(db)
    with connect(db) as c:
        if not c.execute('SELECT 1 FROM creative_review_log WHERE assignment_id=? AND script_key=?',(assignment_id,script_key)).fetchone():raise ValueError('只能核对已产生报告的具体脚本')
        c.execute('INSERT OR REPLACE INTO creative_manual_reviews VALUES(?,?,?,?)',(assignment_id,script_key,reason,time.time()))
    return {'recorded':True,'scope':'仅允许具体脚本的manual_review继续；hard_error及完全重复仍阻止'}
