import json,sqlite3,time,unicodedata
from contextlib import contextmanager
from pathlib import Path
from .library import digest,combo_key
SCHEMA='''
CREATE TABLE IF NOT EXISTS diversity_plans(plan_id TEXT PRIMARY KEY,request_key TEXT UNIQUE,seed INTEGER,mode TEXT,status TEXT,expires REAL,content TEXT,created REAL);
CREATE TABLE IF NOT EXISTS visual_assignments(assignment_id TEXT PRIMARY KEY,plan_id TEXT,product_key TEXT,category TEXT,combo_key TEXT,profile TEXT,status TEXT,job_id TEXT DEFAULT '',created REAL,expires REAL);
CREATE INDEX IF NOT EXISTS visual_product_history ON visual_assignments(product_key,created);
CREATE INDEX IF NOT EXISTS visual_plan_status ON visual_assignments(plan_id,status);
CREATE TABLE IF NOT EXISTS visual_legacy(job_id TEXT PRIMARY KEY,product_key TEXT,profile TEXT,unknown_fields TEXT,created REAL);
CREATE TABLE IF NOT EXISTS visual_reviews(assignment_id TEXT,script_key TEXT,passed INTEGER,created REAL,PRIMARY KEY(assignment_id,script_key));
'''
@contextmanager
def connect(db):
    db=Path(db);db.parent.mkdir(parents=True,exist_ok=True);con=sqlite3.connect(db,timeout=30);con.row_factory=sqlite3.Row
    try:
        con.executescript(SCHEMA)
        with con:yield con
    finally:con.close()
def product_key(product):
    if product.get('product_id'):return 'id:'+str(product['product_id'])
    name=unicodedata.normalize('NFKC',product.get('canonical_name') or product['product_name']).casefold().strip()
    return 'ref:'+digest([name,sorted(set(product['image_sha256']))])
def expire(con,now=None):
    now=time.time() if now is None else now
    con.execute("UPDATE visual_assignments SET status='expired' WHERE status='reserved' AND expires<?",(now,))
    con.execute("UPDATE diversity_plans SET status='expired' WHERE status='reserved' AND expires<?",(now,))
def history(con,key,category,config):
    now=time.time();cut=now-config['history_days']*86400
    rows=con.execute("SELECT profile FROM visual_assignments WHERE status IN ('reserved','enqueued') AND (status='enqueued' OR expires>?) AND ((product_key=? AND created>?) OR (? AND category=? AND created>?))",(now,key,cut,int(config.get('include_category_history',False)),category,now-config['category_days']*86400)).fetchall()
    return [json.loads(r[0]) for r in rows]+[json.loads(r[0]) for r in con.execute('SELECT profile FROM visual_legacy WHERE product_key=? AND created>?',(key,cut))]
def cancel(db,plan_id):
    with connect(db) as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute("SELECT 1 FROM visual_assignments WHERE plan_id=? AND status='enqueued'",(plan_id,)).fetchone():raise ValueError('计划已有入队任务，不能取消或释放其历史组合')
        con.execute("UPDATE visual_assignments SET status='cancelled' WHERE plan_id=? AND status='reserved'",(plan_id,));con.execute("UPDATE diversity_plans SET status='cancelled' WHERE plan_id=?",(plan_id,))
def import_legacy(db,lib):
    """Read old scripts only. Missing evidence remains unknown; never rewrite old jobs."""
    added=0
    with connect(db) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():return 0
        for row in con.execute('SELECT * FROM jobs').fetchall():
            if con.execute('SELECT 1 FROM visual_legacy WHERE job_id=?',(row['id'],)).fetchone():continue
            folder=Path(row['folder'])
            if not (folder/'script.json').exists() or not (folder/'job.json').exists():
                con.execute('INSERT OR IGNORE INTO visual_legacy VALUES (?,?,?,?,?)',(row['id'],'unknown:'+row['id'],json.dumps({'parameters':{},'reason':'旧任务缺少可读取的script.json或job.json'},ensure_ascii=False),json.dumps(['product_identity','visual_style','color_tone','lighting','scene','interior_style','camera_style','composition','actor']),row['created']));added+=1;continue
            s=json.loads((folder/'script.json').read_text(encoding='utf-8-sig'));j=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
            if s.get('visual_profile'):continue
            refs=[folder/x for x in j.get('images',[])];import hashlib
            product={'product_name':j.get('product_name',row['title']),'image_sha256':[hashlib.sha256(x.read_bytes()).hexdigest() for x in refs if x.exists()]}
            fields={'scene':s.get('brief',{}).get('scene',''),'actor':s.get('brief',{}).get('actor','')}
            fields['visual_style']='';fields['interior_style']=fields['scene'];fields['color_tone']=fields['scene']
            for category,shotfield in [('lighting','light'),('camera_style','camera'),('composition','framing')]:fields[category]=' '.join(x.get(shotfield,'') for x in s.get('shots',[]))
            params={}
            for category,text in fields.items():
                found=[p for p in lib.values() if p['category']==category and p['name'] in text]
                if len(found)==1:params[category]=found[0]
            unknown=[c for c in ('visual_style','color_tone','lighting','scene','interior_style','camera_style','composition','actor') if c not in params]
            con.execute('INSERT OR IGNORE INTO visual_legacy VALUES (?,?,?,?,?)',(row['id'],product_key(product),json.dumps({'parameters':params},ensure_ascii=False),json.dumps(unknown),row['created']));added+=1
    return added
