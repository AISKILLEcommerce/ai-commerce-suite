"""Persistent, unattended intake of completed external MP4 files."""
import json
from pathlib import Path
import sqlite3
import time

from release5 import ledger, pack
from release_external import batch, rows
from release_flow import require


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS watch_directory(
        root TEXT PRIMARY KEY, config TEXT NOT NULL, next_scan REAL NOT NULL DEFAULT 0,
        last_scan REAL, error TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS watch_file(
        root TEXT NOT NULL REFERENCES watch_directory, path TEXT NOT NULL, signature TEXT NOT NULL,
        first_seen REAL NOT NULL, state TEXT NOT NULL, detail TEXT,
        PRIMARY KEY(root,path))""")


def configure(registry, directory, *, interval=30, stable=20, metadata=None, manifest=None, enabled=True):
    root = Path(directory).resolve(strict=True)
    require(root.is_dir() and type(interval) is int and interval>=5 and type(stable) is int and stable>=5,
            '目录无效或扫描间隔、静置秒数不足')
    require(metadata is None or isinstance(metadata,dict), '默认元数据须为对象')
    if manifest:
        relative=Path(manifest)
        require(not relative.is_absolute() and (root/relative).resolve().is_relative_to(root)
                and relative.suffix.lower() in ('.csv','.xlsx'), '清单须位于监控目录内')
    config=dict(interval=interval,stable=stable,metadata=metadata or {},manifest=manifest,enabled=bool(enabled))
    with ledger(registry, True) as db:
        migrate(db)
        db.execute("""INSERT INTO watch_directory(root,config) VALUES(?,?)
                      ON CONFLICT(root) DO UPDATE SET config=excluded.config,next_scan=0""",(str(root),pack(config)))


def set_enabled(registry, directory, enabled):
    root=str(Path(directory).resolve())
    with ledger(registry,True) as db:
        migrate(db)
        row=db.execute('SELECT config FROM watch_directory WHERE root=?',(root,)).fetchone()
        require(row,'监控目录不存在')
        config=dict(json.loads(row[0]),enabled=bool(enabled))
        db.execute('UPDATE watch_directory SET config=?,next_scan=0 WHERE root=?',(pack(config),root))


def view(registry):
    with ledger(registry) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='watch_directory'").fetchone():
            return {'directories':[],'files':[]}
        return dict(directories=[dict(row, config=json.loads(row['config'])) for row in
                                 db.execute('SELECT * FROM watch_directory ORDER BY root')],
                    files=[dict(row) for row in db.execute('SELECT * FROM watch_file ORDER BY first_seen DESC LIMIT 100')])


def version(path):
    if not path or not path.is_file():
        return None
    stat=path.stat()
    return [stat.st_size,stat.st_mtime_ns]


def scan(registry, root, config, now):
    manifest=(root/config['manifest']).resolve() if config.get('manifest') else None
    require(manifest is None or manifest.is_relative_to(root), '监控清单不在目录内')
    manifest_version=version(manifest)
    records={}
    if manifest_version:
        for item in rows(manifest):
            item_path=Path(item['path']).resolve()
            if item_path.is_relative_to(root):
                records[item_path]=item
    for file in sorted(root.iterdir()):
        if not file.is_file() or file.suffix.lower()!='.mp4':
            continue
        path=file.resolve()
        if not path.is_relative_to(root):
            continue
        media_version=version(path)
        if not media_version:
            continue
        sidecar=path.with_name(path.name+'.json').resolve()
        require(sidecar.is_relative_to(root), '素材元数据不在目录内')
        sidecar_version=version(sidecar)
        signature=pack([media_version,sidecar_version,manifest_version,
                        config['metadata'],config.get('manifest')])
        with ledger(registry,True) as db:
            saved=db.execute('SELECT signature,first_seen,state FROM watch_file WHERE root=? AND path=?',
                             (str(root),str(path))).fetchone()
            if not saved or saved['signature']!=signature:
                db.execute("""INSERT INTO watch_file VALUES(?,?,?,?,'settling',NULL)
                    ON CONFLICT(root,path) DO UPDATE SET signature=excluded.signature,
                    first_seen=excluded.first_seen,state='settling',detail=NULL""",
                    (str(root),str(path),signature,now))
                continue
            if saved['state']!='settling' or now-saved['first_seen']<config['stable']:
                continue
        if now-max(item[1] for item in (media_version,sidecar_version,manifest_version)
                   if item is not None)/1_000_000_000<config['stable']:
            continue
        metadata=dict(config['metadata'],**records.get(path,{}))
        try:
            if sidecar_version:
                metadata.update(json.loads(sidecar.read_text(encoding='utf-8-sig')))
            tags=metadata.get('hashtags')
            if isinstance(tags,str):
                metadata['hashtags']=json.loads(tags) if tags.lstrip().startswith('[') else tags.split()
            if [version(path),version(sidecar),version(manifest)] != [media_version,sidecar_version,manifest_version]:
                continue
            if not all(metadata.get(key) for key in ('sku','asset_version','origin','market','account_type')):
                state,detail='metadata_pending','缺少 SKU、商品版本、来源、市场或目标账号类型'
            else:
                from release5 import file_hash
                current_hash=file_hash(path)
                with ledger(registry) as db:
                    existing=db.execute("""SELECT 1 FROM source JOIN media USING(hash)
                        WHERE path=? AND hash=? AND media.class='new'""",(str(path),current_hash)).fetchone()
                result = {'sha256':current_hash} if existing else batch(registry,[dict(metadata,path=str(path))])[0]
                state,detail=('blocked',result['blocked']) if 'blocked' in result else ('imported',result['sha256'])
        except (ValueError, OSError, TypeError) as error:
            state,detail='metadata_pending',str(error)
        with ledger(registry,True) as db:
            db.execute('UPDATE watch_file SET state=?,detail=? WHERE root=? AND path=? AND signature=?',
                       (state,detail,str(root),str(path),signature))


def scan_due(registry, now=time.time):
    stamp=now()
    with ledger(registry, True) as db:
        migrate(db)
        configured=db.execute('SELECT root,config FROM watch_directory WHERE next_scan<=?',(stamp,)).fetchall()
    for row in configured:
        config=json.loads(row['config'])
        if not config['enabled']:
            continue
        error=None
        try:
            scan(registry,Path(row['root']),config,stamp)
        except (ValueError,OSError,TypeError,sqlite3.Error) as exc:
            error=type(exc).__name__+': '+str(exc)
        with ledger(registry,True) as db:
            db.execute('UPDATE watch_directory SET next_scan=?,last_scan=?,error=? WHERE root=? AND config=?',
                       (now()+config['interval'],stamp,error,row['root'],row['config']))
