"""Rehearse additive v4 migration on an isolated publishing copy and restore to new files."""
from matrix_ui import *
from a3_verify import profile
from a3_import import ro
def verify():
    if not __debug__:raise ValueError('assertions disabled')
    directory=HOME/'verified'/uuid.uuid4().hex;directory.mkdir(parents=True)
    run=json.loads((ROOT/'results/migration.json').read_bytes())['run']
    path=directory/'shadow.sqlite3'
    snapshot(HOME/run/'publish.sqlite3',path)
    before=profile(path)
    try:migrate(path,fail=True)
    except RuntimeError as exc:assert str(exc)=='injected'
    else:raise RuntimeError('rollback failure')
    assert before==profile(path)
    bak=migrate(path);assert migrate(path) is None
    restore(bak,directory/'prior.sqlite3')
    assert profile(directory/'prior.sqlite3')==before
    report=dict(folder=str(directory),fault_rollback=True,idempotent=True,original_tables=len(before),restored=True)
    for mode in ('demo','offline'):
        src=HOME/'matrix-v4'/mode/'publish.sqlite3'
        backup=directory/(mode+'.bak');target=directory/(mode+'.db')
        h=snapshot(src,backup);backup.with_suffix('.sha256').write_text(h)
        restore(backup,target);assert profile(target)==profile(src)
        with db(target) as c:
            assert realm(c)==mode
            report[mode]=dict(sha256=h,counts=dict(c.execute('select kind,count(*) from mx_item group by kind')))
            if mode=='offline':
                assert not allof(c,'account') and not allof(c,'grant') and not allof(c,'video')
                assert len(allof(c,'archive'))==312 and len(allof(c,'todo'))==117
    q=ro(HOME.parent/'baseline/data/queue.sqlite3')
    facts=q.execute("select j.id,a.account_id,a.attempt_id from jobs j join account_locks a on a.job_id=j.id where j.state='submission_unknown'").fetchall()
    assert len(facts)==1 and digest(list(facts[0]))==json.loads((ROOT/'results/a3/restore.json').read_bytes())['unknown_fingerprint']
    report['unknown_lock_same']=True
    for k,n in [('jobs',387),('attempts',422),('daily_quota_entries',215)]:
        report[k]=q.execute('select count(*) from '+k).fetchone()[0];assert report[k]==n
    records=datafile('admission');cases=datafile('samples')
    report['local']=dict(collections.Counter(r['sku'] or 'pending' for r in records))
    assert len(set(r['task'] for r in records))==312 and not any(x['platform_id'] for x in records)
    assert not any(x['sku'] for x in records if x['group']=='仅有产品名待核')
    split={k:{r['task'] for r in cases if r['split']==k} for k in ['调参','盲验']}
    assert len(split['调参'])==len(split['盲验'])==20 and not split['调参']&split['盲验']
    report['split']=dict(collections.Counter(r['split']+' '+r['group'] for r in cases))
    report['sample_mapped']=sum(bool(r['mapped']) for r in cases)
    with db(DB) as c:
        assert c.execute('select count(*) from asset').fetchone()[0]==312
        for r in c.execute("select path,h from asset"):assert sha(r[0])==r[1]
    report['source_hashes']=312
    from PIL import Image
    evidence=[]
    for f in (HOME/'visual').iterdir():
        if f.suffix=='.png':
            with Image.open(f) as im:size=im.size
        else:size=None
        evidence.append(dict(file=f.name,size=size,sha=sha(f)))
    report['evidence']=evidence
    (OUT/'verify.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(report['local'],report['offline']['counts'])
if __name__=='__main__':verify()
