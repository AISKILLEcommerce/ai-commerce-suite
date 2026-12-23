#!/usr/bin/env python3
"""Local SQLite creative assets, evidence and measured feedback. No network."""
import argparse, csv, hashlib, json, re, sqlite3, sys
from pathlib import Path
from collections import Counter
from math import sqrt
KINDS={'mechanism':('name','core_event','psychology','payoff','preserve','variables','limitations','evidence_ids'), 'hook':('name','event','psychology','payoff','mechanism_ids'), 'comment':('text','source','market','observed_at'), 'creative':('batch_id','video_id','fingerprint','mechanism_ids','purchase_reason'), 'performance':('creative_id','source','period_start','period_end','currency','metrics')}
METRICS={'impressions','views','views_2s','views_6s','completions','clicks','orders','spend','gmv','avg_watch_sec'}
def load(p): return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def canon(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def connect(path):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True); c=sqlite3.connect(p); c.execute('PRAGMA foreign_keys=ON'); c.execute('CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)'); c.execute('CREATE INDEX IF NOT EXISTS assets_kind ON assets(kind)'); return c

def import_records(c,records):
    if not isinstance(records,list): raise ValueError('Expected JSON array')
    added=0
    with c:
        # Allow forward references in the same import; reject dangling typed links.
        batch={}
        for r in records:
            if not isinstance(r,dict) or not isinstance(r.get('id'),str) or not r['id'].strip() or r.get('kind') not in KINDS: raise ValueError('Invalid asset ID/kind')
            if r['id'] in batch: raise ValueError('Duplicate import ID '+r['id'])
            batch[r['id']]=r
            for k in KINDS[r['kind']]:
                v=r.get(k)
                if k in ('evidence_ids','mechanism_ids'):
                    if not isinstance(v,list) or any(not isinstance(x,str) or not x.strip() for x in v) or (k=='evidence_ids' and not v): raise ValueError('Invalid '+k+' '+r['id'])
                elif k in ('metrics','fingerprint'):
                    if not isinstance(v,dict) or not v: raise ValueError('Invalid '+k)
                elif k=='variables':
                    if not isinstance(v,list) or not v or any(not isinstance(x,str) or not x.strip() for x in v): raise ValueError('Invalid variables')
                elif not isinstance(v,str) or not v.strip(): raise ValueError('Missing '+k+' '+r['id'])
            if r['kind']=='mechanism' and r.get('verification') not in ('hypothesis','observed_pattern'): raise ValueError('Mechanism verification must be hypothesis or observed_pattern, never implied causal proof')
            if r['kind']=='performance':
                from datetime import date
                if date.fromisoformat(r['period_end'])<date.fromisoformat(r['period_start']): raise ValueError('Invalid period')
                import math
                if any(k not in METRICS or type(v) not in (int,float) or not math.isfinite(v) or v<0 for k,v in r['metrics'].items()): raise ValueError('Invalid metrics')
                if not re.fullmatch('[A-Z]{3}',r['currency']): raise ValueError('Use ISO currency code; no implicit conversion')
        for r in records:
            links=[(x,'mechanism') for x in r.get('mechanism_ids',[])]+([(r['creative_id'],'creative')] if r['kind']=='performance' else [])
            for ident,kind in links:
                existing=c.execute('SELECT kind FROM assets WHERE id=?',(ident,)).fetchone()
                if (batch[ident]['kind'] if ident in batch else existing[0] if existing else None)!=kind: raise ValueError('Unresolved link '+ident)
            body=canon(r); old=c.execute('SELECT body FROM assets WHERE id=?',(r['id'],)).fetchone()
            if old:
                if old[0]!=body: raise ValueError('ID conflict; use versioned ID, never overwrite '+r['id'])
            else: c.execute('INSERT INTO assets(id,kind,body) VALUES(?,?,?)',(r['id'],r['kind'],body)); added+=1
    return added

def grams(s):
    s=s.casefold(); tokens=re.findall(r'[a-z0-9äöüß]+|[\u3400-\u9fff]+',s); out=[]
    for t in tokens:
        out.append(t)
        if len(t)>1: out.extend(t[i:i+2] for i in range(len(t)-1))
    return Counter(out)
def similarity(a,b):
    a,b=grams(a),grams(b); denom=sqrt(sum(x*x for x in a.values())*sum(x*x for x in b.values())); return sum(v*b[k] for k,v in a.items())/denom if denom else 0

def search(c,query,kind=None,limit=10):
    rows=c.execute('SELECT body FROM assets WHERE kind=?',(kind,)) if kind else c.execute('SELECT body FROM assets')
    hits=[]
    for (body,) in rows:
        r=json.loads(body); text=' '.join(str(v) for k,v in r.items() if k not in ('id','kind','metrics','evidence_ids','mechanism_ids'))
        score=similarity(query,text)
        if score>0: hits.append({'lexical_score':round(score,5),'asset':r})
    return sorted(hits,key=lambda x:(-x['lexical_score'],x['asset']['id']))[:limit]

def metrics(r):
    m=r['metrics']; out={}
    for key,a,b in [('ctr','clicks','impressions'),('click_to_order','orders','clicks'),('roas','gmv','spend'),('view_2s_rate','views_2s','views'),('completion_rate','completions','views')]:
        if a in m and m.get(b,0)>0: out[key]=m[a]/m[b]
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--db',default='data/viral-creative/library.sqlite3'); sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('import'); a.add_argument('json'); a=sub.add_parser('search'); a.add_argument('query'); a.add_argument('--kind',choices=KINDS); a.add_argument('--limit',type=int,default=10)
    a=sub.add_parser('get'); a.add_argument('id'); a=sub.add_parser('feedback'); a.add_argument('creative_id'); sub.add_parser('stats')
    a=sub.add_parser('import-feedback-csv'); a.add_argument('csv')
    args=p.parse_args()
    try:
        c=connect(args.db)
        if args.cmd=='import': out={'inserted':import_records(c,load(args.json))}
        elif args.cmd=='import-feedback-csv':
            with open(args.csv,encoding='utf-8-sig',newline='') as f:
                reader=csv.DictReader(f); required={'id','creative_id','source','period_start','period_end','currency'}
                if not required.issubset(reader.fieldnames or []) or set(reader.fieldnames or [])-required-METRICS: raise ValueError('Use canonical CSV columns; map platform export manually')
                rows=[dict({k:r[k] for k in required},kind='performance',metrics={k:float(r[k]) for k in METRICS if r.get(k,'').strip()}) for r in reader]
            out={'inserted':import_records(c,rows)}
        elif args.cmd=='search': out=search(c,args.query,args.kind,max(1,min(args.limit,100)))
        elif args.cmd=='stats': out=dict(c.execute('SELECT kind,count(*) FROM assets GROUP BY kind'))
        elif args.cmd=='get':
            row=c.execute('SELECT body FROM assets WHERE id=?',(args.id,)).fetchone(); out=json.loads(row[0]) if row else None
        else:
            out=[]
            for (body,) in c.execute("SELECT body FROM assets WHERE kind='performance'"):
                r=json.loads(body)
                if r['creative_id']==args.creative_id: out.append({'record':r,'derived':metrics(r)})
        print(json.dumps(out,ensure_ascii=False,indent=2)); c.close(); return 0
    except (ValueError,OSError,sqlite3.Error,KeyError,TypeError) as e: print(str(e),file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
