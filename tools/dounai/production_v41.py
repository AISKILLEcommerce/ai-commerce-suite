"""Content integrity and authorization for finished drafts without a script review."""
import json
import time
from pathlib import Path

from prompt_approval import ReviewRequired, binding, connect, digest, require_folder


def migrate(con):
    con.execute('''CREATE TABLE IF NOT EXISTS production_bindings (
        task_id TEXT NOT NULL, version INTEGER NOT NULL, binding_sha256 TEXT NOT NULL,
        binding_json TEXT NOT NULL, authorized_at REAL, PRIMARY KEY(task_id,version))''')
    con.execute('''CREATE TABLE IF NOT EXISTS video_review_events (
        id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, state TEXT NOT NULL,
        note TEXT NOT NULL, decided_at REAL NOT NULL)''')


def manifest_binding(folder):
    folder=Path(folder)
    try:
        job=json.loads((folder/'job.json').read_bytes())
        script=json.loads((folder/'script.json').read_bytes())
        if (folder/'最终视频提示词.txt').read_bytes()!=job['prompt'].encode('utf-8'):
            raise ReviewRequired('最终提示词文件已变化')
        if job.get('asset_pin',{}).get('sku'):
            from plant44 import inspect_job
            inspect_job(job,folder)
        bound=binding(job,script,folder)
        bound.update(sku=job['sku'],product_id=job['product_id'],draft_version=script['draft_version'],
                     expected_image_sha256=[m['sha256'] for m in job['image_materials']])
        if [m['sha256'] for m in bound['images']]!=bound['expected_image_sha256']:
            raise ReviewRequired('参考图片内容或顺序已变化')
        return bound
    except (OSError,ValueError,KeyError,TypeError) as exc:
        raise ReviewRequired('生产正文、参考图或规格资料损坏') from exc


def register(con,folder,task,version):
    bound=manifest_binding(folder)
    if bound['job_id']!=task or bound['draft_version']!=version:
        raise ReviewRequired('生产稿件身份或版本不一致')
    con.execute('INSERT INTO production_bindings VALUES(?,?,?,?,NULL)',
                (task,version,digest(bound),json.dumps(bound,ensure_ascii=False)))


def verify_direct(con,folder,task,version,require_authorized=True):
    row=con.execute('''SELECT b.*,d.authorized_version,d.sku FROM production_bindings b JOIN free_drafts d
                       ON d.task_id=b.task_id AND d.version=b.version WHERE b.task_id=? AND b.version=?''',
                    (task,version)).fetchone()
    if not row or (require_authorized and (row['authorized_at'] is None or row['authorized_version']!=version)):
        raise ReviewRequired('当前稿件版本尚未获得生产授权')
    bound=manifest_binding(folder)
    if bound['sku']!=row['sku'] or digest(bound)!=row['binding_sha256']:
        raise ReviewRequired('正文、图片或生成规格已变化；须修订并重新授权')
    return dict(authorization='batch_dispatch',task_id=task,version=version,authorized_at=row['authorized_at'],
                binding_sha256=row['binding_sha256'],prompt_sha256=bound['prompt_sha256'])


def require_production(db,folder,con=None):
    if con is None:
        from contextlib import closing
        with closing(connect(db)) as c:
            return require_production(db,folder,c)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_bindings'").fetchone():
        return require_folder(db,folder,con)
    # Trust the database and its canonical folder, not an editable job.json mode.
    row=con.execute('''SELECT d.task_id,d.version,d.review_id FROM free_drafts d JOIN jobs j
                       ON j.id=d.task_id WHERE j.folder=?''',(str(Path(folder)),)).fetchone()
    if row and not row['review_id']:
        return verify_direct(con,folder,row['task_id'],row['version'])
    return require_folder(db,folder,con)


def video_review(q,task,state,note=''):
    if state not in ('pending','passed','failed','regenerate'):
        raise ValueError('无效成片审核状态')
    with q.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute('SELECT state,folder FROM jobs WHERE id=?',(task,)).fetchone()
        if not row or row['state']!='completed' or not (Path(row['folder'])/'成片.mp4').is_file():
            raise ValueError('仅可审核已经归档的成片')
        con.execute('INSERT INTO video_review_events(task_id,state,note,decided_at) VALUES(?,?,?,?)',
                    (task,state,note,time.time()))
    q.export()
    return dict(task_id=task,video_review_state=state,note=note,started=False)
