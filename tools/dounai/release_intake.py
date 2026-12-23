"""Import producer completions read-only. Identity and archive evidence are mandatory."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import subprocess

from release5 import LEDGER, ledger, file_hash, fingerprint, blocked, register

def import_completed(queue, archive, registry=LEDGER, *, ids=None):
    archive = Path(archive).resolve(strict=True)
    conn = Path(queue).resolve(strict=True).as_uri() + '?mode=ro'
    with ledger(registry) as db:
        row = db.execute("SELECT value FROM control WHERE name='cutoff'").fetchone()
        if not row:
            raise ValueError('发布历史未建基线')
        cutoff = float(row[0])
        freeze = db.execute("SELECT value FROM control WHERE name='trial_cutoff'").fetchone()
        if freeze:
            cutoff=max(cutoff,float(freeze[0]))
    with closing(sqlite3.connect(conn,uri=True)) as db:
        rows = list(db.execute("""
            SELECT j.id, j.folder, j.remote, a.id, j.updated FROM jobs j
            JOIN attempts a ON j.id=a.job_id AND j.remote=a.remote_id
            WHERE j.state='completed' AND a.status='completed'"""))
    report = []
    for task, folder, remote, attempt, updated in rows:
        if ids is not None and task not in ids:
            continue
        identity = dict(task=str(task),attempt=str(attempt),asset='video-'+str(task))
        try:
            if not isinstance(updated,(int,float)) or updated <= cutoff:
                continue
            folder = Path(folder).resolve(strict=True)
            if not folder.is_relative_to(archive):
                raise ValueError('不在批准的归档根目录')
            file = (folder/'成片.mp4').resolve(strict=True)
            if file.parent != folder:
                raise ValueError('视频路径脱离归档')
            job, receipt, quality = (json.loads((folder/name).read_bytes())
                                     for name in ('job.json','archive.json','media-check.json'))
            digest = file_hash(file)
            if not (job['id']==task and receipt['remote_id']==remote and remote
                    and receipt['sha256']==quality['sha256']==digest
                    and receipt['bytes']==file.stat().st_size and quality['passed'] is True):
                raise ValueError('生产主体、归档或技术结果不符')
            with ledger(registry) as db:
                registered = db.execute('SELECT 1 FROM source WHERE task=? AND hash=? AND path=?',
                                        (str(task),digest,str(file))).fetchone()
            if registered:
                continue
            fp = fingerprint(file)
            with ledger(registry,True) as db:
                if file_hash(file)!=digest:
                    raise ValueError('归档内容发生变化')
                reason = blocked(db,digest,identity,fp,compare_new=True)
                if reason:
                    report.append(dict(task=task,state='发布历史或重复待确认',reason=reason))
                    continue
                if db.execute('SELECT 1 FROM media WHERE hash=?',(digest,)).fetchone():
                    report.append(dict(task=task,state='重复文件'))
                    continue
                pin=job.get('asset_pin') or {}
                if pin.get('sku'):
                    import plant44
                    pin=plant44.inspect_job(job,folder)
                elif job.get('sku') == 'OL26001WP-6FT' and ids is not None:
                    import plant44
                    master=plant44.profile('OL180-BASKET')[0]
                    images=job.get('images') or []
                    paths=[(folder/name).resolve(strict=True) for name in images]
                    if (job.get('product_id')!='OL26001WP-6FT' or len(paths)!=2
                            or any(path.parent!=folder for path in paths)
                            or [plant44.sha(path) for path in paths] !=
                            [ref['sha256'] for ref in master['reference_images']]):
                        raise ValueError('编织篮款变体及原始参考图身份不一致')
                    pin={'sku':'OL180-BASKET','asset':master['facts']['plantkit_version']}
                register(db,digest,'new',fp,path=file,sku=job.get('sku'),**identity,
                         evidence=dict(technical=True,version=pin.get('asset') or job.get('asset_version') or job.get('master_version'),
                                       state='商品质量及发布历史待确认',producer_completed=updated, asset_catalog_sku=pin.get('sku'),
                                       script=job.get('prompt'),storyboard=pin.get('storyboard') or job.get('storyboard_version'),
                                       model=job.get('model'),market=job.get('target_market'),
                                       language=job.get('locale')))
                report.append(dict(task=task,state='商品质量及发布历史待确认',sha256=digest))
        except (OSError,KeyError,ValueError,TypeError,subprocess.SubprocessError) as exc:
            report.append(dict(task=task,state='入库待核对',reason=type(exc).__name__))
    return report
