"""Local DouNai queue; local image paths follow the installed task form schema."""
from __future__ import annotations
import argparse, base64, hashlib, json, mimetypes, os, re, shutil, sqlite3, sys, threading, time, uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, quote

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
CONFIG = ROOT / 'config.json'
SETTINGS = Path(os.environ.get('APPDATA', str(Path.home() / 'AppData/Roaming'))) / 'DounaiStudio/engine-state/service-settings.json'
SKILL = ROOT / 'legacy_runtime/sseu-de-video-prompts'
from archive_layout import folder_for,product_title,archive_date
from media_checks import verify_video,MediaCheckError,sha256 as media_sha256
from image_quality import build_manifest, inspect_image, validate_bound_materials

def check(*args, **kwargs):
    # Only historical maintenance and regression tests call the old compiler.
    path=str(SKILL/'scripts')
    if path not in sys.path:
        sys.path.insert(0,path)
    from check_script import check as legacy_check
    return legacy_check(*args, **kwargs)


LABELS = {'generation_failed':'视频生成失败','script_blocked':'脚本或内容待处理','account_blocked':'账号权限异常','waiting_account':'等待空闲资源','waiting_quota':'等待额度恢复','quota_review':'额度及授权待核对','ready':'待提交','submitting':'提交中','submission_unknown':'提交待核对','submitted':'生成中',
          'downloading':'待下载','completed':'已归档','failed':'生成失败','paused':'已暂停','archive_invalid':'成片待核验','material_blocked':'素材异常已拦截','material_review':'素材待复核','test_pending':'对照测试待授权'}

def dump(path, obj):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        for attempt in range(6):
            try:
                os.replace(tmp, path); break
            except PermissionError:
                if attempt==5: raise
                time.sleep(.04*2**attempt)
    finally:
        if tmp.exists(): tmp.unlink()

def safe_name(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', value).strip(' .')[:65] or '商品'
    if value.upper().split('.')[0] in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}: value = '_' + value
    return value

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None

class APIError(Exception): pass

class Client:
    def __init__(self, settings=SETTINGS, media_root=None, app_settings=None):
        raise PermissionError('Alpha 1: disabled production transport')
        cfg = json.loads(Path(settings).read_text(encoding='utf-8-sig'))
        self.base = 'http://127.0.0.1:' + str(int(cfg['port']))
        self.token = cfg['token']
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        if media_root is None:
            native_settings=Path(app_settings) if app_settings else (SETTINGS.parent.parent/'app-settings.json' if Path(settings).resolve()==SETTINGS.resolve() else None)
            if native_settings and native_settings.exists():
                directory=json.loads(native_settings.read_text(encoding='utf-8-sig')).get('downloadDirectory')
                if directory:
                    if not isinstance(directory,str) or not Path(directory).is_absolute():
                        raise APIError('豆奶配置的下载目录必须为绝对路径')
                    media_root=directory
        self.media_root=Path(media_root or (Path.home()/'Downloads/DounaiStudioMedia')).resolve()

    def request(self, method, path, body=None, timeout=30):
        raw = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
        req = Request(self.base + path, data=raw, method=method,
                      headers={'Authorization':'Bearer ' + self.token, 'Content-Type':'application/json'})
        try:
            with self.opener.open(req, timeout=timeout) as res:
                return json.load(res)
        except HTTPError as e:
            # Only a bounded, redacted error is retained; no request/image/key logging.
            message = e.read(8000).decode('utf-8', 'replace').replace(self.token, '[hidden]')
            raise APIError(f'HTTP {e.code}: {message[:1200]}') from None

    def health(self): return self.request('GET','/health')
    def models(self): return self.request('GET','/v1/models')
    def create(self, body): return self.request('POST','/v1/videos',body,90)
    def get(self, remote): return self.request('GET','/v1/videos/' + quote(remote, safe=''))
    def list(self): return self.request('GET','/v1/videos')

    def accounts(self):
        # Read only the IDs and labels required to pin a task to one account.
        ledger=SETTINGS.parent.parent/'workspace/profile-ledger.json'
        raw=json.loads(ledger.read_text(encoding='utf-8-sig'))
        if not isinstance(raw,dict) or not isinstance(raw.get('items'),list) or any(not isinstance(a,dict) for a in raw['items']):
            raise APIError('豆奶本机账号清单不完整')
        return [{'id':a['id'],'name':a.get('name',a['id'])} for a in raw['items']
                if a.get('platformId') in ('doubao','doubao-mobile') and not any(a.get(k) for k in ('archived','skipAutomation','pendingStorageCleanup'))]

    def download(self, remote, destination, fallback=None, local_path=None):
        """Use local content route first. Never forward local credentials to a CDN."""
        if local_path:
            source=Path(local_path).resolve()
            if not source.is_relative_to(self.media_root) or source.suffix.lower()!='.mp4':
                raise APIError('豆奶本地成片路径不在已核对的下载目录中')
            if source.is_file():
                size=source.stat().st_size
                with source.open('rb') as inp: head=inp.read(64)
                if not 64<=size<=1024*1024*1024 or b'ftyp' not in head:
                    raise APIError('豆奶本地成片不是可识别的MP4文件')
                part=Path(str(destination)+'.part')
                try:
                    shutil.copyfile(source,part)
                    checksum=hashlib.sha256(part.read_bytes()).hexdigest()
                    os.replace(part,destination)
                    return {'bytes':size,'sha256':checksum,'source':'dounai_local_download'}
                finally:
                    if part.exists(): part.unlink()
        url = self.base + '/v1/videos/' + quote(remote, safe='') + '/content'
        for step in range(4):
            parsed = urlparse(url)
            local = parsed.scheme == 'http' and parsed.netloc == urlparse(self.base).netloc
            if parsed.username or parsed.password or (not local and parsed.scheme != 'https'):
                raise APIError('下载地址必须是豆奶本地地址或HTTPS地址')
            headers = {'Authorization':'Bearer ' + self.token} if local else {}
            try:
                response = self.opener.open(Request(url, headers=headers), timeout=60)
            except HTTPError as e:
                if e.code in (301,302,303,307,308) and e.headers.get('Location'):
                    from urllib.parse import urljoin
                    url = urljoin(url,e.headers['Location']); continue
                if e.code in (404,405) and fallback:
                    url, fallback = fallback, None; continue
                raise APIError(f'下载HTTP {e.code}') from None
            part = Path(str(destination) + '.part')
            try:
                with response, part.open('wb') as out:
                    total = 0
                    while chunk := response.read(1024*1024):
                        total += len(chunk)
                        if total > 1024*1024*1024: raise APIError('视频超过1GB，下载已停止')
                        out.write(chunk)
                with part.open('rb') as inp: head = inp.read(64)
                if total < 64 or b'ftyp' not in head: raise APIError('下载内容不是可识别的MP4视频，未标为完成')
                os.replace(part, destination)
                return {'bytes':total,'sha256':hashlib.sha256(Path(destination).read_bytes()).hexdigest()}
            finally:
                if part.exists(): part.unlink()
        raise APIError('下载重定向过多')

def video_url(obj):
    for key in ('url','video_url','download_url'):
        if isinstance(obj.get(key),str) and obj[key]: return obj[key]
    for key in ('output','result','video'):
        if isinstance(obj.get(key),dict):
            found = video_url(obj[key])
            if found: return found
    if isinstance(obj.get('data'),list):
        for row in obj['data']:
            if isinstance(row,dict) and (found := video_url(row)): return found
    return None

from failure_classifier import classify as classify_failure, message as failure_message

def script_fingerprint(script):
    # Titles, models and reference filenames cannot turn the same script into a new job.
    content={'brief':script['brief'],'shots':script['shots']}
    for extra in ('voice_beats','creative_intent'):
        if extra in script:content[extra]=script[extra]
    if script.get('script_schema_version',2)==3:content['fingerprint_version']='sseu-v3-actual-script';content['schema_version']=3
    return hashlib.sha256(json.dumps(content,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()

def validate_type_distribution(jobs):
    """Require a useful spread of skill-defined types for multi-video batches."""
    versioned=[j for j in jobs if isinstance(j.get('script'),dict) and j['script'].get('creative_profile',{}).get('execution_version')=='sseu-execution-3.4']
    if versioned:
        if len(versioned)!=len(jobs):raise ValueError('新旧执行版本不能混在同一生产批次')
        from diversity.production_strategy import validate_actual
        import collections
        groups=collections.defaultdict(list)
        for j in versioned:groups[j['script']['creative_profile']['product_key']].append(j)
        for group in groups.values():
            targets=[j['script']['visual_profile'].get('target_video_type_counts') for j in group]
            if not targets[0] or any(t!=targets[0] for t in targets):raise ValueError('缺少一致的正式类型目标快照')
            validate_actual([j['script']['brief']['video_type'] for j in group],targets[0])
        return
    counts={}
    for item in jobs:
        script=item.get('script')
        if isinstance(script,str):
            # Resolve after the manifest is opened by Queue.add; the parsed
            # scripts are attached there before this helper is called.
            kind=item.get('_video_type')
        else:
            kind=item.get('_video_type') or (script or {}).get('brief',{}).get('video_type')
        if not kind: raise ValueError('批量脚本必须逐条明确标注brief.video_type')
        counts[kind]=counts.get(kind,0)+1
    if len(jobs)<5: return
    required=min(5,len(jobs))
    maximum=(len(jobs)+required-1)//required
    if len(counts)<required or max(counts.values())>maximum:
        raise ValueError(f'视频类型分布不均：{len(jobs)}条任务至少使用{required}种适用类型，单一类型最多{maximum}条；当前为{counts}')

def failover_allowed(remote):
    # V3.1 requires human classification before any retry or account change.
    return False

from failure_classifier import uncertain as submission_uncertain

class Queue:
    def __init__(self, root=DATA, client=None, max_active=None, reference_protocol_verified=False, archive_root=None, media_verifier=None, daily_quota=None):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
        config=json.loads(CONFIG.read_text(encoding='utf-8-sig')) if self.root.resolve()==DATA.resolve() and CONFIG.exists() else {}
        from daily_quota import DailyLedger
        ledger_settings=config.get('daily_quota',{}) if daily_quota is None else daily_quota
        self.ledger=DailyLedger(**ledger_settings)
        self.generation_states=('submitting','submitted','submission_unknown') if self.ledger.simplified_dispatch else (
            'submitting','submitted','submission_unknown','downloading')
        if archive_root is None:
            archive_root=ROOT/'sandbox'/'archive'
        if max_active is None:
            max_active=int(config.get('max_active',4))
        self.archive_root=Path(archive_root).resolve() if archive_root else self.root.resolve()/'archive'
        self.db=self.root/'queue.sqlite3'; self.client=client; self.max_active=max(1,min(4,max_active))
        self.require_dispatch_scope=self.root.resolve()==DATA.resolve()
        self.stop=threading.Event(); self.thread=None; self.last_error=''; self.network_error=''
        self.reference_protocol_verified=reference_protocol_verified
        self.media_verifier=media_verifier or (verify_video if self.root.resolve()==DATA.resolve() and config.get('verify_media',True) else None)
        with self.connect() as con:
            con.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY,title TEXT,state TEXT,folder TEXT,remote TEXT,error TEXT,created REAL,updated REAL)')
            columns={r['name'] for r in con.execute('PRAGMA table_info(jobs)')}
            if 'account_id' not in columns: con.execute("ALTER TABLE jobs ADD COLUMN account_id TEXT NOT NULL DEFAULT ''")
            if 'script_key' not in columns: con.execute('ALTER TABLE jobs ADD COLUMN script_key TEXT')
            if 'failure_class' not in columns: con.execute("ALTER TABLE jobs ADD COLUMN failure_class TEXT NOT NULL DEFAULT ''")
            con.execute('CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY,job_id TEXT,account_id TEXT,remote_id TEXT,status TEXT,error_code TEXT,created REAL,updated REAL)')
            attempt_columns={r['name'] for r in con.execute('PRAGMA table_info(attempts)')}
            if 'failure_class' not in attempt_columns: con.execute("ALTER TABLE attempts ADD COLUMN failure_class TEXT NOT NULL DEFAULT ''")
            if 'error_detail' not in attempt_columns: con.execute("ALTER TABLE attempts ADD COLUMN error_detail TEXT NOT NULL DEFAULT ''")
            from submission_review import migrate_failures
            migrate_failures(con)
            con.execute('CREATE TABLE IF NOT EXISTS safety_events (id INTEGER PRIMARY KEY,at REAL,event TEXT,reason TEXT,attempt_id INTEGER)')
            con.execute('CREATE TABLE IF NOT EXISTS safety_control (id INTEGER PRIMARY KEY CHECK(id=1),is_open INTEGER NOT NULL DEFAULT 0,reason TEXT NOT NULL DEFAULT \'\',ack_attempt_id INTEGER NOT NULL DEFAULT 0,updated REAL NOT NULL DEFAULT 0)')
            con.execute("INSERT OR IGNORE INTO safety_control(id,is_open,reason,ack_attempt_id,updated) VALUES(1,0,'',0,?)",(time.time(),))
            # Upgrade saved jobs without resetting their status or discarding remote IDs.
            for old in con.execute('SELECT * FROM jobs WHERE script_key IS NULL').fetchall():
                source=Path(old['folder'])/'script.json'
                if not source.exists(): continue
                key=script_fingerprint(json.loads(source.read_text(encoding='utf-8-sig')))
                if con.execute('SELECT 1 FROM jobs WHERE script_key=?',(key,)).fetchone():
                    con.execute("UPDATE jobs SET state='paused',error=? WHERE id=?",('相同脚本已存在，已阻止重复提交',old['id'])); continue
                con.execute('UPDATE jobs SET script_key=? WHERE id=?',(key,old['id']))
                # Preserve the previous attempt from its saved response when migrating.
                response=Path(old['folder'])/'remote.json'
                if old['remote'] and response.exists():
                    previous=json.loads(response.read_text(encoding='utf-8-sig'))
                    account=previous.get('metadata',{}).get('account_id','')
                    error=previous.get('error') or {}; code=error.get('code','') if isinstance(error,dict) else ''
                    con.execute('UPDATE jobs SET account_id=? WHERE id=?',(account,old['id']))
                    con.execute('INSERT INTO attempts(job_id,account_id,remote_id,status,error_code,created,updated) VALUES(?,?,?,?,?,?,?)',
                                (old['id'],account,old['remote'],previous.get('status',old['state']),code,old['created'],time.time()))
            con.execute('CREATE UNIQUE INDEX IF NOT EXISTS jobs_script_key ON jobs(script_key) WHERE script_key IS NOT NULL')
        from account_pool import migrate,AccountPool
        migrate(self.db,self.ledger.simplified_dispatch)
        self.pool=AccountPool(self)
        from prompt_approval import migrate as migrate_reviews
        migrate_reviews(self.db)
        from free_creation import migrate as migrate_free
        with self.connect() as con:
            migrate_free(con)
            from lifecycle_v43 import migrate as migrate_lifecycle
            migrate_lifecycle(con)
            self.ledger.migrate(con)
            self.ledger.refresh(con)
        from scheduler_safety import migrate_protections
        with self.connect() as con:migrate_protections(con)
        import a2_store
        a2_store.migrate(self.db,'production')
        # Rebuild the persistent breaker from immutable attempt history after restart.
        self.evaluate_safety('')

    @contextmanager
    def connect(self):
        con=sqlite3.connect(self.db,timeout=15); con.row_factory=sqlite3.Row
        try:
            with con: yield con
        finally: con.close()

    def rows(self):
        with self.connect() as con: return [dict(r) for r in con.execute('SELECT * FROM jobs ORDER BY created')]

    def local_generation_count(self,con):
        states=','.join('?' for _ in self.generation_states)
        return con.execute(f"SELECT COUNT(*) FROM jobs j WHERE state IN ({states}) AND NOT (state='submission_unknown' AND EXISTS(SELECT 1 FROM v43_isolation i WHERE i.task_id=j.id))",self.generation_states).fetchone()[0]

    def generation_count(self,con):
        states=','.join('?' for _ in self.generation_states)
        return con.execute(f"SELECT COUNT(*) FROM jobs j WHERE state IN ({states}) OR EXISTS(SELECT 1 FROM attempts a WHERE a.job_id=j.id AND a.id=(SELECT MAX(id) FROM attempts WHERE job_id=j.id AND status<>'not_submitted') AND a.terminal_at IS NULL AND a.status IN ('submitting','submitted','unknown','queued','pending','in_progress','running','processing','generating'))",self.generation_states).fetchone()[0]

    def update(self, job, state, remote=None, error='', account_id=None):
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            prior=con.execute('SELECT state,account_id FROM jobs WHERE id=?',(job,)).fetchone()
            if prior and prior['state']=='submission_unknown':
                return False
            if prior and state in ('submission_unknown','submitted') and prior['state']=='submitting':
                from a2_store import production
                attempt=con.execute('SELECT MAX(id) FROM attempts WHERE job_id=?',(job,)).fetchone()[0]
                production(con,job,attempt,'unknown' if state=='submission_unknown' else 'accepted',prior['account_id'],remote=remote,evidence=error[:200])
            if remote is None: con.execute('UPDATE jobs SET state=?,error=?,updated=? WHERE id=?',(state,error[:1500],time.time(),job))
            else: con.execute('UPDATE jobs SET state=?,remote=?,error=?,updated=? WHERE id=?',(state,remote,error[:1500],time.time(),job))
            if account_id is not None: con.execute('UPDATE jobs SET account_id=? WHERE id=?',(account_id,job))
            if state=='submission_unknown':
                latest=con.execute('SELECT MAX(id) FROM attempts WHERE job_id=?',(job,)).fetchone()[0]
                self.ledger.settle(con,latest,'unknown')
        self.export()

    def attempt_update(self, row, remote, attempt_id=None):
        error=remote.get('error') or {};code=error.get('code','') if isinstance(error,dict) else ''
        detail=error.get('message','') if isinstance(error,dict) else str(error or '')
        with self.connect() as con:
            if attempt_id is None:
                found=con.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1',(row['id'],)).fetchone()
                if not found:return False
                attempt_id=found['id']
            attempt=con.execute('SELECT * FROM attempts WHERE id=? AND job_id=? AND account_id=?',(attempt_id,row['id'],row['account_id'])).fetchone()
            latest=con.execute('SELECT MAX(id) FROM attempts WHERE job_id=?',(row['id'],)).fetchone()[0]
            if not attempt or latest!=attempt_id or (attempt['remote_id'] and attempt['remote_id']!=remote.get('id')):return False
            if attempt['terminal_at']:return False
            terminal=remote.get('status') in ('failed','completed','succeeded','success') and not submission_uncertain(remote)
            con.execute('UPDATE attempts SET remote_id=?,status=?,error_code=?,failure_class=?,error_detail=?,raw_response=?,terminal_at=?,updated=? WHERE id=?',
                (remote.get('id',row['remote']),remote.get('status','unknown'),code,classify_failure(remote),str(detail)[:1500],json.dumps(remote,ensure_ascii=False),time.time() if terminal else None,time.time(),attempt_id))
            if classify_failure(remote):con.execute('UPDATE jobs SET failure_class=? WHERE id=?',(classify_failure(remote),row['id']))
        return True

    def handle_remote_result(self,row,remote):
        from remote_results import process
        return process(self,row,remote)

    def safety_status(self):
        from scheduler_safety import statistics, UNKNOWN_QUOTA
        with self.connect() as con:
            control,_,summary=statistics(con)
            trigger=con.execute('''SELECT e.at,e.attempt_id,a.job_id,a.error_code,a.error_detail,a.failure_class
                FROM safety_events e LEFT JOIN attempts a ON a.id=e.attempt_id
                WHERE e.event='breaker_opened' ORDER BY e.id DESC LIMIT 1''').fetchone()
            blocks=[dict(r) for r in con.execute("""SELECT p.*,COALESCE(e.checked_at,e.reviewed_at) AS last_review_at
                FROM dispatch_protections p LEFT JOIN failure_review_events e ON e.id=(
                    SELECT MAX(id) FROM failure_review_events WHERE attempt_id=p.attempt_id)
                WHERE p.resolved_at IS NULL ORDER BY p.at""")]
            for block in blocks:
                block['pending_reason']=block['reason']+(
                    '；尚无可信的额度归属结论，跨日不会自动解除' if block['kind']=='unknown_quota' else
                    '；须通过正式入口核对共享额度已恢复')
            legacy_quota_breaker=bool(control['is_open'] and trigger and trigger['failure_class'] in UNKNOWN_QUOTA)
            summary.update(updated_at=control['updated'],trigger=dict(trigger) if trigger else None,protections=blocks,
                legacy_quota_breaker=legacy_quota_breaker,
                protection_label=('历史全局保护' if trigger and trigger['failure_class'] not in ('platform_service_error',
                    'system_network_error','account_permission','manual_verification','platform_risk_control','rate_limit')
                    else '系统故障熔断' if trigger and trigger['failure_class'] in ('platform_service_error','system_network_error')
                    else '全局安全保护') if control['is_open'] else '',

                impact='global' if control['is_open'] else '',
                recovery_required=(
                    '核实额度保护范围和至少一个符合资格的账号；旧任务可继续待核对；恢复后单独启动指定批次'
                    if legacy_quota_breaker else
                    '核对触发原因与账号额度；提交状态明确、豆奶同步正常；恢复后再明确启动指定批次'
                    if control['is_open'] else ''))
            return summary

    def evaluate_safety(self, job_id, failure_class=''):
        from scheduler_safety import statistics,STOP
        with self.connect() as con:control,rows,stats=statistics(con)
        if control['is_open']:return
        blocked=next((r for r in reversed(rows) if r['status']=='failed' and r['failure_class'] in STOP),None)
        reason='检测到'+blocked['failure_class']+'，停止新提交等待人工处理' if blocked else ''
        if reason:
            with self.connect() as con:
                at=time.time()
                changed=con.execute('UPDATE safety_control SET is_open=1,reason=?,updated=? WHERE id=1 AND is_open=0 AND ack_attempt_id=?',
                                    (reason,at,control['ack_attempt_id'])).rowcount
                if not changed:return
                con.execute('INSERT INTO safety_events(at,event,reason,attempt_id) VALUES(?,?,?,?)',
                            (at,'breaker_opened',reason,blocked['id']))
            self.last_error='安全熔断：'+reason

    def recheck_legacy_breaker(self):
        from scheduler_safety import statistics, STOP, UNKNOWN_QUOTA, ACCOUNT_QUOTA, GENERATION
        if not self.ledger.simplified_dispatch:
            raise ValueError('此入口用于 V4.2 历史失败率保护复评')
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            control,samples,_=statistics(con)
            if not control['is_open']:
                return dict(changed=False,reason='当前无全局熔断')
            trigger=con.execute("""SELECT a.id,a.failure_class FROM safety_events e JOIN attempts a
                ON a.id=e.attempt_id WHERE e.event='breaker_opened' AND e.at=?
                ORDER BY e.id DESC LIMIT 1""",(control['updated'],)).fetchone()
            if (not trigger or not control['reason'].startswith('最近20条终态任务失败率达到')
                    or trigger['failure_class'] not in UNKNOWN_QUOTA|ACCOUNT_QUOTA|GENERATION):
                return dict(changed=False,reason='当前保护不是可重新评估的历史失败率保护')
            service=con.execute('SELECT restriction FROM pool_service WHERE id=1').fetchone()
            if service['restriction'] or any(r['status']=='failed' and r['failure_class'] in STOP for r in samples):
                return dict(changed=False,reason='另有系统或平台保护，保留当前全局保护')
            if trigger['failure_class'] in UNKNOWN_QUOTA and not con.execute(
                    'SELECT 1 FROM dispatch_protections WHERE attempt_id=?',(trigger['id'],)).fetchone():
                return dict(changed=False,reason='找不到该额度异常的范围保护，保留当前全局保护')
            now=time.time()
            reason='已复评并退役旧版失败率全局保护，现有范围保护继续生效'
            con.execute('UPDATE safety_control SET is_open=0,reason=?,updated=? WHERE id=1',(reason,now))
            con.execute('INSERT INTO safety_events(at,event,reason,attempt_id) VALUES(?,?,?,?)',
                        (now,'legacy_rate_reassessed',reason,trigger['id']))
        self.export()
        return dict(changed=True,reason=reason)

    def acknowledge_safety(self, evidence):
        from account_pool import validate_evidence
        from scheduler_safety import UNKNOWN_QUOTA, STOP, dispatch_protection, statistics
        validate_evidence(evidence)
        if (not isinstance(evidence,dict) or evidence.get('resolved') is not True
                or len(str(evidence.get('reason','')).strip())<8 or not evidence.get('evidence_reference')):
            raise ValueError('须明确确认根因已解决，并提供核对依据和出处')
        self.pool.refresh(self.client or Client())
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            control=con.execute('SELECT * FROM safety_control WHERE id=1').fetchone()
            if not control['is_open'] or evidence.get('breaker_updated_at')!=control['updated']:
                raise ValueError('熔断已变化，请重新读取熔断详情后确认')
            state=con.execute('SELECT * FROM pool_service WHERE id=1').fetchone()
            if not state['license_active'] or not state['max_concurrency'] or state['sync_error']:
                raise ValueError('豆奶服务尚未恢复')
            trigger=con.execute("""SELECT a.failure_class FROM safety_events e JOIN attempts a
                ON a.id=e.attempt_id WHERE e.event='breaker_opened' ORDER BY e.id DESC LIMIT 1""").fetchone()
            legacy_quota=bool(trigger and trigger['failure_class'] in UNKNOWN_QUOTA)
            if legacy_quota:
                _,samples,_=statistics(con)
                if state['restriction'] or any(r['status']=='failed' and r['failure_class'] in STOP for r in samples):
                    raise ValueError('仍有独立的系统或平台安全异常，须先通过相应流程核实')
                if dispatch_protection(con,{'model':'seedance2.0fast','platform':'doubao'}):
                    raise ValueError('Seedance 2.0 Fast 仍有未排除的额度保护，须先核实真实影响范围')
            if con.execute("SELECT 1 FROM jobs WHERE state IN ('submitting','submission_unknown')").fetchone():
                raise ValueError('存在提交状态未明确的任务，先核对原账号和远端记录')
            candidates=con.execute("""SELECT * FROM account_pool WHERE present=1 AND enabled=1 AND remote_status='clear'
                AND restriction='' AND authorization_scope='independent_resource' AND authorization_evidence<>''
                AND account_id NOT IN (SELECT account_id FROM account_locks)""")
            if not any(self.pool.quota_available(con,r,'seedance2.0fast') for r in candidates):
                raise ValueError('需要至少一个同步正常、空闲且授权与额度已核对的账号')
            if con.execute("SELECT 1 FROM model_quota_blocks WHERE model='seedance2.0fast'").fetchone():
                raise ValueError('Seedance 2.0 Fast 模型额度仍阻塞，请先核对模型额度')
            last=con.execute('SELECT COALESCE(MAX(id),0) FROM attempts').fetchone()[0]
            now=time.time()
            con.execute('INSERT INTO safety_events(at,event,reason,attempt_id) VALUES(?,?,?,?)',
                        (now,'human_acknowledged',json.dumps(evidence,ensure_ascii=False),last))
            con.execute('UPDATE safety_control SET is_open=0,reason=?,ack_attempt_id=?,updated=? WHERE id=1',
                        ('人工确认恢复；保留历史失败计数',last,now))
            if not legacy_quota:
                con.execute("UPDATE pool_service SET restriction='' WHERE id=1")
            # Drop old dispatch grants; in-flight lookups/downloads are independent.
            from dispatch_scope import current
            scope=current(con)
            if scope:
                con.execute('INSERT INTO dispatch_scopes(batch,at) VALUES(?,?)',(scope['batch'],now))
        self.export()
        return self.safety_status()

    def choose_account(self, api, health, row):
        account,state,reason=self.pool.choose(row)
        if not account:self.update(row['id'],state,error=reason)
        return account

    def claim(self, row, account, scope_epoch=None):
        from account_pool import ACTIVE,WAIT
        job=json.loads((Path(row['folder'])/'job.json').read_text(encoding='utf-8-sig'))
        from prompt_approval import ReviewRequired
        from production_v41 import require_production as require_folder
        try:require_folder(self.db,row['folder'])
        except ReviewRequired:return False
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            require_folder(self.db,row['folder'],con)
            if (self.root/'stop.request').exists() or con.execute('SELECT is_open FROM safety_control WHERE id=1').fetchone()[0]:return False
            service=con.execute('SELECT * FROM pool_service WHERE id=1').fetchone()
            maximum=min(self.max_active,service['max_concurrency'])
            active=self.generation_count(con)
            current=con.execute('SELECT * FROM jobs WHERE id=?',(row['id'],)).fetchone()
            from free_creation import authorized
            from dispatch_scope import allows
            if not current or not allows(con,row,scope_epoch,self.require_dispatch_scope) or current['folder']!=row['folder'] or not authorized(con,row) or not self.pool.dispatchable(dict(current)) or active>=maximum:return False
            if not self.pool.eligible(con,account,job,current):return False
            if con.execute('SELECT 1 FROM account_locks WHERE account_id=? OR job_id=?',(account,row['id'])).fetchone():return False
            # Preserve previous root files before a new attempt can replace them.
            previous=con.execute('SELECT id FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1',(row['id'],)).fetchone()
            if previous:
                history=Path(row['folder'])/'attempts'/str(previous['id']);history.mkdir(parents=True,exist_ok=True)
                for name in ('submission.json','remote.json','request-summary.json','upload-material-check.json'):
                    source=Path(row['folder'])/name
                    if source.exists() and not (history/name).exists():shutil.copy2(source,history/name)
            now=time.time()
            cur=con.execute('INSERT INTO attempts(job_id,account_id,remote_id,status,error_code,created,updated,dispatch_basis) VALUES(?,?,?,?,?,?,?,?)',(row['id'],account,'','submitting','',now,now,'授权、额度、绑定、并发及数据库独占校验通过'))
            attempt=cur.lastrowid
            self.ledger.reserve(con,account,job.get("model"),row["id"],attempt)
            con.execute("UPDATE jobs SET state='submitting',account_id=?,remote='',updated=? WHERE id=?",(account,now,row['id']))
            con.execute('UPDATE account_locks SET attempt_id=? WHERE job_id=?',(attempt,row['id']))
            con.execute('UPDATE account_pool SET last_used_at=?,reserved_job_id=?,reserved_attempt_id=? WHERE account_id=?',(now,row['id'],attempt,account))
            from a2_store import production
            production(con,row['id'],attempt,'prepared',account,job)
            self.pool.audit(con,account,row['id'],'claim',{'attempt_id':attempt})
        self.export();return True

    def export(self):
        safety=self.safety_status()
        rows=self.rows()
        from lifecycle_v43 import copy_block
        with self.connect() as con:
            paused={x[0] for x in con.execute("select task from a2_pause where attempt=(select max(id) from attempts where job_id=task)")}
            copies={r[0] for r in con.execute('SELECT task_id FROM v43_copies')}
            isolated={r[0] for r in con.execute('SELECT task_id FROM v43_isolation')}
            for row in rows:
                if row['id'] in paused and row['state']=='generation_failed':
                    row.update(state='paused',failure_state='generation_failed')
                if row['id'] in copies and not row['remote'] and row['state']!='cancelled':
                    row['copy_blocked_reason']=copy_block(con,row['id'])
                if row['id'] in isolated and row['state']=='submission_unknown':
                    row['remote_isolated']=True
        dump(self.root/'queue-status.json',{'jobs':rows,'archive_root':str(self.archive_root),'max_active':self.max_active,'safety':safety,'error':self.network_error or self.last_error,'updated':time.time(),**self.pool.summary(),'quota_failure_count':safety['quota_failure_count'],'generation_failure_count':safety['generation_failure_count']})

    def material_info(self, identifier):
        row=next((r for r in self.rows() if r['id']==identifier),None)
        if not row:raise ValueError('任务不存在')
        folder=Path(row['folder']);job=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
        cfg=json.loads(CONFIG.read_text(encoding='utf-8-sig')) if CONFIG.exists() else {}
        declared=job.get('image_materials') or []
        items=[]
        for i,name in enumerate(job.get('images',[])):
            old=declared[i] if i<len(declared) else {}
            observed=inspect_image(folder/name,cfg,product_name=job.get('product_name',''),source=old.get('source','历史任务目录'),source_row_id=job.get('source_row_id',''),source_cell=old.get('source_cell',''))
            observed['expected_sha256']=old.get('sha256','')
            observed['hash_matches']=not old.get('sha256') or old.get('sha256')==observed.get('sha256')
            observed['manual_approved']=old.get('manual_approved',False)
            observed['reason']=observed.get('error') or observed.get('warning','') or ('' if observed['hash_matches'] else '文件哈希与入队素材记录不一致')
            items.append(observed)
        return {'job_id':identifier,'title':job.get('title'),'product_name':job.get('product_name'),'state':row['state'],'images':items,
                'quality_status':'blocked' if any(i['status']=='blocked' or not i['hash_matches'] for i in items) else 'manual_review' if any(i['status']=='manual_review' and not i['manual_approved'] for i in items) else 'warning' if any(i['status']=='warning' for i in items) else 'passed'}

    def approve_materials(self, identifier):
        row=next((r for r in self.rows() if r['id']==identifier),None)
        if not row or row['state'] not in ('material_review','material_blocked','ready','failed','paused','prompt_review_required'):
            raise ValueError('只有未提交的待办任务可以人工审核素材')
        folder=Path(row['folder']);job=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
        report=self.material_info(identifier)
        if any(i['status']=='blocked' or not i['hash_matches'] for i in report['images']):raise ValueError('素材不合格或已变更；请先重新关联合格原图')
        for i,proof in enumerate(report['images']):
            proof['manual_approved']=True
            proof['binding_verified']=True
        job['image_materials']=report['images'];dump(folder/'job.json',job)
        if row['state']=='material_review':self.update(identifier,'ready',error='素材已人工复核通过；仍需人工启动调度')
        else:self.export()
        return self.material_info(identifier)

    def restore_images_from_completed(self, identifiers):
        result=[]; rows={r['id']:r for r in self.rows()}
        for identifier in identifiers:
            row=rows.get(identifier)
            if not row:raise ValueError('任务不存在：'+identifier)
            if row['state'] in ('submitting','submitted','downloading','submission_unknown','completed'):
                raise ValueError('仅可修复未提交或明确终态任务：'+row['title'])
            folder=Path(row['folder']);job=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'));product=job.get('product_name','')
            candidates=[]
            for source_row in rows.values():
                if source_row['state']!='completed':continue
                source_folder=Path(source_row['folder'])
                try:source_job=json.loads((source_folder/'job.json').read_text(encoding='utf-8-sig'))
                except Exception:continue
                if source_job.get('product_name')!=product:continue
                names=source_job.get('images') or [];checks=[]
                for name in names:
                    checks.append(inspect_image(source_folder/name,product_name=product))
                if 1<=len(checks)<=5 and all(x.get('status') in ('passed','warning') and x.get('short_edge',0)>=1000 for x in checks):
                    candidates.append((min(x['short_edge'] for x in checks),source_row,source_folder,source_job,checks))
            if not candidates:raise ValueError('找不到同名商品、已完成且原图短边均≥1000px的归档任务：'+product)
            _,source_row,source_folder,source_job,checks=max(candidates,key=lambda x:(x[0],x[1]['updated']))
            history=folder/'material-history'/time.strftime('%Y%m%d-%H%M%S');history.mkdir(parents=True,exist_ok=False)
            for name in job.get('images',[]):
                old=folder/name
                if old.is_file():shutil.copy2(old,history/old.name)
            if (folder/'job.json').exists():shutil.copy2(folder/'job.json',history/'job-before.json')
            new_names=[];new_materials=[]
            for index,(name,oldproof) in enumerate(zip(source_job['images'],checks),1):
                src=(source_folder/name).resolve();dest=folder/f'reference_{index}{src.suffix.lower()}'
                shutil.copy2(src,dest);proof=inspect_image(dest,product_name=product,source='同商品已完成归档原图：'+source_row['id'],source_row_id=job.get('source_row_id',''))
                proof.update(path=dest.name,source='同商品已完成归档原图：'+source_row['id'],source_row_id=job.get('source_row_id',''),manual_approved=False,binding_verified=True)
                new_names.append(dest.name);new_materials.append(proof)
            job['images']=new_names;job['image_materials']=new_materials
            dump(folder/'job.json',job)
            result.append({'job_id':identifier,'product_name':product,'source_job_id':source_row['id'],'source_folder':str(source_folder),'images':new_materials,'history_folder':str(history)})
        self.export();return result

    def reconcile(self, identifiers):
        api=self.client or Client();result=[]
        for identifier in identifiers:
            row=next((r for r in self.rows() if r['id']==identifier),None)
            if not row or not row['remote']:raise ValueError('没有已保存的远端ID')
            remote=api.get(row['remote']);outcome=self.handle_remote_result(row,remote)
            result.append({'id':identifier,'remote':row['remote'],'outcome':outcome,'failure_class':classify_failure(remote)})
        self.export();return result

    def add(self, manifest, original_compat=None, draft_only=False):
        path=Path(manifest).resolve(); raw=json.loads(path.read_text(encoding='utf-8-sig'))
        source=raw.get('jobs')
        if not isinstance(source,list) or not 1<=len(source)<=200: raise ValueError('清单需要1–200个jobs')
        if raw.get('diversity_mode','original')!='original' or any(isinstance(j.get('script'),dict) and j['script'].get('visual_profile') for j in source):
            dump(self.root/'import-drafts'/hashlib.sha256(path.read_bytes()).hexdigest()[:16]/'原始清单.json',raw)
        prepared=[]
        bindings={}
        from publishing_copy import validate_copy,save_copy
        from diversity.creative_service import boundary
        boundary_jobs=[]
        for source_item in source:
            payload=source_item.get('script')
            if isinstance(payload,str):payload=json.loads((path.parent/payload).read_text(encoding='utf-8-sig'))
            boundary_jobs.append(dict(source_item,script=payload))
        boundary(boundary_jobs,self.db,raw.get('compatibility_mode')=='original' if original_compat is None else original_compat)
        # Validate the entire manifest before inserting any job.
        for item in source:
            validate_copy(item.get('publishing_copy'))
            title=item.get('title','').strip()
            if not title: raise ValueError('缺少商品标题')
            preferred=item.get('preferred_account_id','')
            if not isinstance(preferred,str) or (preferred and not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',preferred)):
                raise ValueError('指定账号ID格式不正确')
            refs=[(path.parent / p).resolve() for p in item.get('images',[])]
            if not 1<=len(refs)<=5: raise ValueError('每条任务需1–5张图片')
            config=json.loads(CONFIG.read_text(encoding='utf-8-sig')) if CONFIG.exists() else {}
            materials=[]; supplied=item.get('image_materials') or []
            if supplied and len(supplied)!=len(refs):raise ValueError('逐图素材清单数量与图片不一致')
            for index,ref in enumerate(refs):
                if not ref.is_file() or ref.suffix.lower() not in ('.png','.jpg','.jpeg','.webp'): raise ValueError('图片不存在或格式不支持')
                if ref.stat().st_size>15*1024*1024: raise ValueError('单张图片不能超过15MB')
                proof=inspect_image(ref,config,product_name=item.get('product_name') or product_title(item.get('title','')),
                                    source='清单指定图片路径',source_row_id=item.get('source_row_id',''))
                if proof['status']=='blocked':raise ValueError('素材质量拦截：'+item.get('title','')+'；'+proof.get('error','图片不可用'))
                if supplied:
                    declared=supplied[index]
                    if declared.get('sha256')!=proof.get('sha256') or declared.get('product_name')!=proof['product_name']:
                        raise ValueError('图片与已校验素材清单不匹配：'+item.get('title',''))
                    if declared.get('source_row_id') and declared.get('source_row_id')!=item.get('source_row_id',''):
                        raise ValueError('图片素材来源行与任务行不匹配：'+item.get('title',''))
                    proof.update(source=declared.get('source','清单指定图片路径'),source_cell=declared.get('source_cell',''))
                proof['binding_verified']=bool(supplied)
                materials.append(proof)
            script=item.get('script')
            if isinstance(script,str): script=json.loads((path.parent/script).read_text(encoding='utf-8-sig'))
            validate_copy(item.get('publishing_copy'),script.get('product_facts'))
            item['script']=script
            item['_video_type']=(script.get('brief') or {}).get('video_type','') if isinstance(script,dict) else ''
            if not item['_video_type']:
                raise ValueError('每条脚本都必须明确填写brief.video_type；请按最新SSEU技能选择类型')
            mode=item.get('compilation_mode',raw.get('compilation_mode','optimized' if script.get('production_contract') or script.get('creative_profile',{}).get('execution_version')=='sseu-execution-3.4' else 'original'))
            report=check(script,title,script.get('speech_profile','fast_commerce') if script.get('visual_profile') else 'fast_commerce',mode,raw.get('prompt_options'))
            from _prompt_modes import review_satisfied
            if script.get('creative_profile',{}).get('execution_version')!='sseu-execution-3.4' and mode!='original' and not review_satisfied(report['compiled'],script,item.get('prompt_review')):
                raise ValueError('优化提示词存在待人工复核冲突；请先导出比较报告并修稿，不能直接入队')
            if not report['validation']['ready']:
                issues=[i['message'] for i in report['validation']['issues'] if i['level']=='error']
                raise ValueError('脚本规则未通过：'+'；'.join(issues))
            # A detailed self-contained prompt is compiled from the seven shot fields.
            for shot in report['shots']:
                if not re.search('衔接|切入|切镜|镜尾|停留|收束',shot['details']): raise ValueError('每镜details需写明连续性与切镜衔接')
            model=item.get('model','seedance2.0fast')
            if model not in ('seedance2.0fast','seedance2.0mini'): raise ValueError('首版限定2.0Fast/Mini，15秒9:16；避免误用会员模型')
            seed=json.dumps({'title':title,'script':script,'model':model,'images':[hashlib.sha256(r.read_bytes()).hexdigest() for r in refs]},ensure_ascii=False,sort_keys=True)
            identifier=hashlib.sha256(seed.encode()).hexdigest()[:24]
            import plant44
            sku=item.get('sku') or script.get('sku')
            pid=item.get('product_id')
            if sku in plant44.INDEX:
                prod,block=plant44.profile(sku)
                pid=pid or prod['product_id']
                compiled=report['compiled']
                if plant44.MARK not in compiled['prompt']:compiled['prompt']=block+compiled['prompt']
            pin=plant44.verify(sku,pid,report['compiled']['prompt'],materials)
            if not pin and not (plant44.external_catalog and (draft_only or self.client is not None)):raise ValueError('请先完成SKU母版映射')
            bindings[identifier]=dict(sku=sku,product_id=pid,asset_pin=pin or {'state':'待映射'})
            product=item.get('product_name') or product_title(title)
            if not isinstance(product,str) or not product.strip():raise ValueError('商品名称不能为空')
            folder=folder_for(self.archive_root,title,identifier,product)
            for proof in materials:proof['product_name']=product
            prepared.append((identifier,title,refs,script,report,folder,model,script_fingerprint(script),preferred,product,item.get('source_row_id',''),item.get('publishing_copy'),materials,mode))
        validate_type_distribution(source)
        diversity_result=None
        if raw.get('diversity_mode','original')!='original' or any(x[3].get('visual_profile') for x in prepared):
            from diversity.service import preflight
            diversity_result=preflight([dict(title=x[1],product_name=x[9],images=[str(r) for r in x[2]],script=x[3],publishing_copy=x[11]) for x in prepared],self.db,self.root/'diversity-checks'/hashlib.sha256(path.read_bytes()).hexdigest()[:16],raw.get('diversity_mode','original'),raw.get('rewrite_round',0))
        from prompt_approval import register_batch,require,ReviewRequired
        review_specs={}
        for x in prepared:
            identifier,title,refs,script,report,folder,model,key,preferred,product,source_row_id,publishing_copy,materials,mode=x
            review_specs[identifier]=dict(id=identifier,images=[str(r) for r in refs],model=model,seconds=15,aspect_ratio='9:16',
                prompt=report['compiled']['prompt'],compilation_mode=mode,compiler_version=report['compiled'].get('compiler_version','v2'),
                creative_profile=script.get('creative_profile'),visual_profile=script.get('visual_profile'))
        self.last_review=register_batch(self.db,[(review_specs[x[0]],x[3],path.parent) for x in prepared],path,
            dict(full_batch_passed=True,script_keys=[x[7] for x in prepared],type_counts=dict(__import__('collections').Counter(x[3]['brief']['video_type'] for x in prepared)),validation_version='3.4'))
        if draft_only:return 0
        added=0
        for identifier,title,refs,script,report,folder,model,key,preferred,product,source_row_id,publishing_copy,materials,mode in prepared:
            with self.connect() as con:
                if con.execute('SELECT 1 FROM jobs WHERE id=? OR script_key=?',(identifier,key)).fetchone(): continue
            try:require(self.db,review_specs[identifier],script,path.parent)
            except ReviewRequired:continue
            folder.mkdir(parents=True,exist_ok=True); image_names=[]; saved_materials=[]
            for i,ref in enumerate(refs):
                dest=folder/f'reference_{i+1}{ref.suffix.lower()}'; shutil.copyfile(ref,dest); image_names.append(dest.name)
                proof=dict(materials[i]);proof['path']=dest.name;proof['product_name']=product;proof['manual_approved']=False;proof['binding_verified']=bool(materials[i].get('binding_verified',False));saved_materials.append(proof)
            dump(folder/'运营口播预览.json',report['compiled'].get('operator_preview',{}))
            dump(folder/'script.json',script); dump(folder/'validation.json',report['validation'])
            if mode!='original':dump(folder/'提示词优化报告.json',report['compiled']['prompt_optimization'])
            save_copy(folder,publishing_copy,identifier,key,product)
            if script.get('script_schema_version')==3:
                from diversity.creative_service import archive_proofs
                archive_proofs(folder,script,diversity_result['proofs'][key]['creative_proof'],identifier,key)
            if script.get('visual_profile'):
                proof=diversity_result['proofs'][key]
                dump(folder/'视觉风格.json',proof['visual']);dump(folder/'多样性检测报告.json',dict(diversity_result['summary'],assignment=proof['diversity']))
                dump(folder/'脚本相似度报告.json',proof['similarity'])
            (folder/'脚本与提示词.txt').write_text(report['compiled']['copy_text'],encoding='utf-8')
            (folder/'最终视频提示词.txt').write_bytes(report['compiled']['prompt'].encode('utf-8'))
            dump(folder/'job.json',{**bindings[identifier],'id':identifier,'title':title,'product_name':product,'archive_date':folder.parent.name,'source_row_id':source_row_id,'images':image_names,'image_materials':saved_materials,'model':model,
                'preferred_account_id':preferred,'compilation_mode':mode,'subtitle_delivery':'editorial_overlay' if script.get('production_contract') else None,
                'seconds':15,'aspect_ratio':'9:16','prompt':report['compiled']['prompt'],
                'visual_profile':script.get('visual_profile'),
                'creative_profile':script.get('creative_profile'),'script_schema_version':script.get('script_schema_version',2),'compiler_version':report['compiled'].get('compiler_version','v2'),
                'skill_sha256':hashlib.sha256((SKILL/'CREATIVE_HISTORY.md').read_bytes()).hexdigest()})
            from prompt_approval import require_folder
            require_folder(self.db,folder)
            # Target subtitles only: never presented as an actual audio transcript.
            from subtitles import write_srt
            write_srt(folder/'德语字幕草案.srt',report['compiled']['storyboard'])
            now=time.time()
            with self.connect() as con:
                con.execute('BEGIN IMMEDIATE')
                if con.execute('SELECT 1 FROM jobs WHERE id=? OR script_key=?',(identifier,key)).fetchone():continue
                if script.get('visual_profile'):
                    from diversity.service import commit_assignment
                    commit_assignment(con,script['visual_profile'],identifier)
                if script.get('script_schema_version')==3:
                    from diversity.creative_service import commit
                    commit(con,script,identifier,key)
                initial_state='material_review' if not all(x.get('binding_verified') for x in saved_materials) or any(x['status']=='manual_review' for x in saved_materials) else 'ready'
                initial_error='素材尺寸或商品来源关联需人工复核；完成素材审核前不会提交' if initial_state=='material_review' else ''
                con.execute('INSERT INTO jobs(id,title,state,folder,remote,error,created,updated,script_key) VALUES (?,?,?,?,?,?,?,?,?)',(identifier,title,initial_state,str(folder),'',initial_error,now,now,key))
            added+=1
        self.export()
        return added

    def dispatch_state(self,task):
        with self.connect() as c:
            r=c.execute("select j.state, p.attempt from jobs j left join a2_pause p on p.task=j.id and p.attempt=(select max(id) from attempts where job_id=j.id) where j.id=?",(task,)).fetchone()
            return 'paused' if r['attempt'] and r['state']=='generation_failed' else r['state']
    def recover(self):
        for row in self.rows():
            if row['state']=='submitting': self.update(row['id'],'submission_unknown',error='上次提交中断；请先核对豆奶任务列表，禁止盲目重发')

    def tick(self):
        api=self.client or Client()
        self.network_error=''
        try:
            health=self.pool.refresh(api)
        except Exception as e:
            health={'manager_license_active':False,'account_count':0,'max_concurrency':0}
            self.network_error='账号资源同步失败：'+str(e)[:300]
        # Poll/download existing tasks even when no new jobs can be submitted.
        for row in self.rows():
            if row['state'] not in ('submitted','downloading') and not (
                    self.ledger.simplified_dispatch and row['state']=='submission_unknown' and row['remote']):
                continue
            try:
                remote=api.get(row['remote'])
                folder=Path(row['folder'])
                outcome=self.handle_remote_result(row,remote)
                if outcome!='success':continue
                self.update(row['id'],'downloading')
                meta=api.download(row['remote'],folder/'成片.mp4',video_url(remote),local_path=remote.get('metadata',{}).get('local_path'))
                dump(folder/'archive.json',dict(remote_id=row['remote'],downloaded_at=time.strftime('%Y-%m-%d %H:%M:%S'),**meta))
                if self.media_verifier:
                    proof=self.media_verifier(folder/'成片.mp4',meta.get('sha256'))
                    dump(folder/'media-check.json',proof)
                job_meta=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
                if job_meta.get('subtitle_delivery')=='editorial_overlay':
                    from subtitles import burn
                    try:burn(folder,editorial=True)
                    except Exception as e:raise MediaCheckError('可见字幕衍生失败：'+str(e)) from e
                self.update(row['id'],'completed')
                # Publishing is isolated: a wakeup failure never alters generation/archive state.
                try:
                    from operations.source import archive_completed
                    archive_completed(ROOT,row['id'],data_root=self.root)
                except Exception:
                    pass  # The publishing worker compensates by reading canonical jobs every 30s.

            except MediaCheckError as e:
                self.update(row['id'],'archive_invalid',error=str(e)+'；保留原任务和成片，不重新生成')
            except Exception as e:
                # Downloads and GETs can safely be retried; POSTs cannot.
                current=next(r for r in self.rows() if r['id']==row['id'])
                self.update(row['id'],current['state'],error=type(e).__name__+': '+str(e)[:1000])
        # Closing an accepted account page must not stop scheduling. Keep
        # accepted jobs in the four-task in-flight count, then fill available
        # slots with ready scripts in this tick.
        with self.connect() as con:active=self.generation_count(con)
        if not health.get('manager_license_active',True):
            self.last_error='豆奶授权未就绪'; return
        if int(health.get('account_count',0))==0:
            self.last_error='豆奶没有可用的已添加账号'; return
        self.last_error=''
        if self.ledger.enabled:
            from submission_review import refresh_uncertain_quota
            refresh_uncertain_quota(self,api)
        if (self.root/'stop.request').exists():
            self.last_error='人工暂停新提交；已受理任务仍可查询归档';return
        safety=self.safety_status()
        if safety['open']:
            self.last_error='安全熔断：'+safety['reason'];return
        from lifecycle_v43 import refresh_copy_scope
        refresh_copy_scope(self,api)
        slots=max(0,min(self.max_active,int(health.get('max_concurrency',1)))-active)
        if self.ledger.enabled and slots:
            from submission_review import recover_eligible_failures
            recover_eligible_failures(self,api)
        # Receipt of a video task is not evidence that image attachments arrived.
        # Keep production submissions paused until one real API upload is observed.
        protocol=self.root/'reference-protocol.json'
        verified=self.reference_protocol_verified
        if protocol.exists():
            attestation=json.loads(protocol.read_text(encoding='utf-8'))
            verified=attestation.get('api_upload_observed') is True and attestation.get('field')=='image_paths'
        from dispatch_scope import allows,current as current_scope
        with self.connect() as con:
            scope=current_scope(con)
            scope_epoch=scope['id'] if scope else None
            rows=[r for r in self.rows() if allows(con,r,scope_epoch,self.require_dispatch_scope)]
        pending=[r for r in rows if self.pool.dispatchable(r)]
        if not verified and pending:
            self.last_error='图片接口待实测：已改为image_paths，确认豆包对话出现参考图后才恢复自动提交。'
            return
        for row in pending:
            if slots<=0:
                # Batch this projection; writing/exporting all pending jobs one
                # at a time makes large queues quadratic and delays polling.
                with self.connect() as con:
                    con.executemany("UPDATE jobs SET state='waiting_account',error=?,updated=? WHERE id=? AND state IN ('ready','waiting_account')",
                        [('活动任务已达到本地或服务授权并发上限；继续查询已有任务',time.time(),r['id'])
                         for r in pending if allows(con,r,scope_epoch,self.require_dispatch_scope)])
                self.export();break
            if self.stop.is_set() or (self.root/'stop.request').exists(): break
            from free_creation import authorized
            with self.connect() as con:
                if not allows(con,row,scope_epoch,self.require_dispatch_scope) or not authorized(con,row):continue
            folder=Path(row['folder']); job=json.loads((folder/'job.json').read_text(encoding='utf-8'))
            try:
                cfg=json.loads(CONFIG.read_text(encoding='utf-8-sig'))
                material_checks=validate_bound_materials(folder,job,cfg,allow_manual=True)
                from plant44 import verify
                from plant44 import inspect_job
                inspect_job(job,folder,self.client is not None)
            except Exception as e:
                self.update(row['id'],'material_blocked',error='提交前素材复核失败：'+str(e)[:800])
                continue
            from prompt_approval import ReviewRequired,submission_snapshot
            from production_v41 import require_production as require_folder
            try:require_folder(self.db,folder)
            except ReviewRequired as e:
                self.stop_for_binding(row,str(e));continue
            from submission_review import verify_recovery_before_claim
            if not verify_recovery_before_claim(self,api,row):continue
            account=self.choose_account(api,health,row)
            if not account:
                continue
            refs=[]
            for image in job['images']:
                p=(folder/image).resolve()
                if not p.is_file(): raise ValueError('参考图片文件不存在，已阻止提交')
                refs.append(str(p))
            if not refs: raise ValueError('商品任务缺少参考图片，已阻止提交')
            # Same local-path schema as the installed DouNai task form.
            body={'model':job['model'],'prompt':job['prompt'],'seconds':'15','size':'720x1280',
                  'platform':'doubao','ratio':'9:16','image_paths':refs,
                  'account_id':account,'fast_auto_switch':False,
                  'metadata':{'client_job_id':job['id']}}
            try:
                if not self.claim(row,account,scope_epoch):continue
            except ReviewRequired:
                continue  # A concurrent revision or revocation won the claim.
            slots-=1
            dump(folder/'upload-material-check.json',{'checked_at':time.strftime('%Y-%m-%d %H:%M:%S'),'product_name':job['product_name'],'image_materials':material_checks,'passed':True})
            dump(folder/'request-summary.json',{'image_field':'image_paths','image_paths':refs,
                'reference_count':len(refs),'image_sha256':[hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in refs],
                'image_dimensions':[{'width':x['width'],'height':x['height']} for x in material_checks],
                'model':job['model'],'seconds':15,'ratio':'9:16','account_id':account,'fast_auto_switch':False})
            with self.connect() as con:
                attempt_id=con.execute('SELECT MAX(id) FROM attempts WHERE job_id=?',(row['id'],)).fetchone()[0]
                con.execute('UPDATE attempts SET request_json=? WHERE id=?',(json.dumps(body,ensure_ascii=False),attempt_id))
            history=folder/'attempts'/str(attempt_id);history.mkdir(parents=True,exist_ok=True)
            for name in ('request-summary.json','upload-material-check.json'):shutil.copy2(folder/name,history/name)
            post_started=False
            try:
                validate_bound_materials(folder,job,cfg,allow_manual=True)
                with submission_snapshot(self.db,folder,body) as approved_body:
                    # The snapshot may take time; recheck at the final local POST boundary.
                    with self.connect() as con:
                        current=con.execute('SELECT state,folder,account_id FROM jobs WHERE id=?',(row['id'],)).fetchone()
                        service=con.execute('SELECT max_concurrency FROM pool_service WHERE id=1').fetchone()[0]
                        occupied=self.generation_count(con)
                        if (self.stop.is_set() or (self.root/'stop.request').exists() or
                                con.execute('SELECT is_open FROM safety_control WHERE id=1').fetchone()[0] or
                                not current or current['state']!='submitting' or current['folder']!=row['folder'] or
                                current['account_id']!=account or not authorized(con,row) or
                                not allows(con,row,scope_epoch,self.require_dispatch_scope) or
                                occupied>min(self.max_active,service) or
                                not self.pool.eligible(con,account,job,row,exclude_attempt=attempt_id)):
                            raise ReviewRequired('生产已暂停、熔断或当前版本失去生产资格；未调用提交接口')
                        con.execute('BEGIN IMMEDIATE')
                        from a2_store import production
                        if not con.execute("select 1 from jobs j join account_locks l on l.job_id=j.id where j.id=? and l.attempt_id=? and j.state='submitting' and l.account_id=?",(row['id'],attempt_id,account)).fetchone():
                            raise ReviewRequired('提交租约失效')
                        inspect_job(job,folder,self.client is not None)
                        production(con,row['id'],attempt_id,'intent',account,job,evidence=hashlib.sha256(json.dumps(approved_body,sort_keys=True,default=str).encode()).hexdigest())
                    post_started=True
                    result=api.create(approved_body)
                dump(folder/'submission.json',result)
                remote=result.get('id')
                if not isinstance(remote,str) or not remote: raise ValueError('提交响应缺少id')
                self.update(row['id'],'submitted',remote=remote)
                dump(history/'submission.json',result)
                self.handle_remote_result(dict(row,account_id=account,remote=remote),result)
            except ReviewRequired as e:
                if post_started:
                    self.update(row['id'],'submission_unknown',error=str(e));continue
                # This exception is raised only before entering the POST call.
                with self.connect() as con:
                    con.execute("UPDATE attempts SET status='not_submitted',error_detail=?,terminal_at=?,updated=? WHERE id=? AND status='submitting'",(str(e),time.time(),time.time(),attempt_id))
                    self.ledger.settle(con,attempt_id,'not_sent')
                if str(e).startswith('生产已暂停'):
                    self.update(row['id'],'ready',error=str(e),account_id='')
                else:
                    self.stop_for_binding(row,str(e))
                slots+=1
            except Exception as e:
                if not post_started:
                    with self.connect() as con:
                        con.execute("UPDATE attempts SET status='not_submitted',error_detail=?,terminal_at=?,updated=? WHERE id=? AND status='submitting'",(str(e),time.time(),time.time(),attempt_id))
                        self.ledger.settle(con,attempt_id,'not_sent')
                    self.stop_for_binding(row,'提交前校验中止：'+str(e));slots+=1;continue
                # Even a server error can occur after a task is accepted.
                self.update(row['id'],'submission_unknown',error=type(e).__name__+': '+str(e)[:1000])

    def stop_for_binding(self,row,error):
        task=row['id']
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            current=con.execute('SELECT folder,state,remote FROM jobs WHERE id=?',(task,)).fetchone()
            if not current or current['folder']!=row['folder'] or current['remote'] or current['state'] in ('cancelled','completed'):
                return
            draft=con.execute('SELECT review_id FROM free_drafts WHERE task_id=?',(task,)).fetchone()
            state='pending_production' if draft and not draft['review_id'] else 'prompt_review_required'
            if state=='pending_production':
                con.execute('UPDATE free_drafts SET authorized_version=NULL WHERE task_id=?',(task,))
            con.execute('UPDATE jobs SET state=?,error=?,updated=? WHERE id=?',(state,error[:1500],time.time(),task))
        self.export()

    def run(self, interval=5, on_tick=None):
        control=self.root/'stop.request'
        # Manual pause persists across restarts; GET/download remain available.
        self.recover()
        while not self.stop.is_set():
            try: self.tick()
            except Exception as e: self.network_error=type(e).__name__+': '+str(e)[:500]
            self.verify_completed(limit=2)
            self.write_automation_status()
            self.export()
            if on_tick:
                try:on_tick(self)
                except Exception as e:self.network_error='批次报告暂未写入：'+type(e).__name__
            if self.last_error.startswith('图片接口待实测'): break
            from dispatch_scope import allows,current as current_scope
            with self.connect() as con:
                scope=current_scope(con)
                epoch=scope['id'] if scope else None
                isolated={r[0] for r in con.execute('SELECT task_id FROM v43_isolation')}
                states={r['state'] for r in self.rows() if not (r['state']=='submission_unknown' and r['id'] in isolated) and (r['state'] in ('submitting','submitted','downloading','submission_unknown')
                        or allows(con,r,epoch,self.require_dispatch_scope))}
            if not states.intersection({'ready','submitting','submitted','downloading','submission_unknown','waiting_account','waiting_quota','quota_review'}) and not self.has_unverified_completed(): break
            if states and not states.intersection({'submitting','submitted','downloading'}) and ((self.root/'stop.request').exists() or self.safety_status()['open']):
                self.last_error='生产已暂停，未完成；已受理任务已保留并处理';self.write_automation_status();break
            if states and not states.intersection({'submitting','submitted','downloading','submission_unknown','ready'}) and states.intersection({'waiting_account','waiting_quota','quota_review'}):
                if not self.ledger.enabled:
                    self.last_error='资源等待，未完成；核对恢复后重新启动继续';self.write_automation_status();break
                self.last_error='等待账号额度、授权或下一额度周期；保留指定批次';
                self.write_automation_status()
                self.stop.wait(max(interval,20))
                continue
            self.stop.wait(interval)

    def verify_completed(self,limit=2):
        if not self.media_verifier:return
        checked=0
        for row in self.rows():
            if row['state']!='completed':continue
            folder=Path(row['folder']);file=folder/'成片.mp4';proof=folder/'media-check.json'
            if proof.exists():continue
            try:
                archive=json.loads((folder/'archive.json').read_text(encoding='utf-8'))
                dump(proof,self.media_verifier(file,archive.get('sha256')))
            except MediaCheckError as e:self.update(row['id'],'archive_invalid',error=str(e)+'；保留原任务，不重新生成')
            except Exception as e:self.network_error='成片复核暂未完成：'+type(e).__name__
            checked+=1
            if checked>=limit:break

    def has_unverified_completed(self):
        return bool(self.media_verifier) and any(r['state']=='completed' and not (Path(r['folder'])/'media-check.json').exists() for r in self.rows())

    def write_automation_status(self):
        rows=self.rows();counts={}
        for row in rows:counts[row['state']]=counts.get(row['state'],0)+1
        dump(self.root/'automation-status.json',{'updated_at':time.strftime('%Y-%m-%d %H:%M:%S'),'counts':counts,'max_active':self.max_active,'poll_interval_seconds':5,'archive_root':str(self.archive_root),'safety':self.safety_status(),'issues':[{'id':r['id'],'title':r['title'],'state':r['state'],'error':r['error']} for r in rows if r['state'] in ('submission_unknown','failed','archive_invalid','paused','material_blocked','material_review','generation_failed','script_blocked','account_blocked')],'error':self.network_error or self.last_error,**self.pool.summary(),'quota_failure_count':self.safety_status()['quota_failure_count'],'generation_failure_count':self.safety_status()['generation_failure_count']})

    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.stop.clear(); self.thread=threading.Thread(target=self.run,daemon=True); self.thread.start()

    def bind(self, job, remote):
        api=self.client or Client(); result=api.get(remote)
        if result.get('id') != remote: raise ValueError('无法确认远端任务ID')
        row=next((r for r in self.rows() if r['id']==job),None)
        if not row or row['state']!='submission_unknown': raise ValueError('只可关联提交待核对的任务')
        observed=result.get('metadata',{}).get('account_id','')
        if row['account_id'] and observed and row['account_id']!=observed: raise ValueError('远端账号不匹配，不能用其他账号的任务替代当前待核对任务')
        if row['remote']!=remote:
            spec=json.loads((Path(row['folder'])/'job.json').read_text(encoding='utf-8-sig'))
            if observed!=row['account_id'] or result.get('prompt')!=spec['prompt']:
                raise ValueError('关联不同远端ID需要精确账号及完整提示词一致的远端证据')
            with self.connect() as con:
                con.execute('BEGIN IMMEDIATE')
                latest=con.execute('SELECT * FROM attempts WHERE job_id=? ORDER BY id DESC LIMIT 1',(job,)).fetchone()
                if not latest or latest['terminal_at']:raise ValueError('缺少可核对的当前提交尝试')
                from a2_store import production
                production(con,job,latest['id'],'accepted',row['account_id'],remote=remote,evidence='verified binding')
                self.pool.audit(con,row['account_id'],job,'reviewed_remote_binding',{'attempt_id':latest['id'],'original_remote_id':row['remote'],'remote_id':remote})
                con.execute('UPDATE attempts SET remote_id=? WHERE id=?',(remote,latest['id']))
                con.execute("UPDATE jobs SET state='submitted',remote=?,updated=? WHERE id=? AND state='submission_unknown'",(remote,time.time(),job))
        else:self.update(job,'submitted',remote=remote)
        self.handle_remote_result(dict(row,remote=remote),result)

    def retry(self, identifier, previous=None):
        row=next((r for r in self.rows() if r['id']==identifier),None)
        from lifecycle_v43 import superseded
        with self.connect() as con:
            if superseded(con,identifier):raise ValueError('已复制为新任务；请取消新稿后再重试原任务')
        if row and row['state']=='quota_review':
            raise ValueError('额度待核对请使用失败证据复核入口，普通重试不会解除保护')
        if not row or row['state'] not in ('failed','paused'): raise ValueError('只能人工复核失败任务；提交待核对的任务应先关联远端ID')
        if self.safety_status()['open']: raise ValueError('全局熔断仍开启；请先排查原因并通过任务台人工确认恢复')
        api=self.client or Client()
        from plant44 import inspect_job
        inspect_job(json.loads((Path(row['folder'])/'job.json').read_bytes()),row['folder'],self.client is not None)
        previous=previous or api.get(row['remote'])
        outcome=self.handle_remote_result(row,previous)
        if outcome not in ('failed',) or previous.get('status')!='failed' or submission_uncertain(previous): raise ValueError('豆包未确认这次任务失败，禁止重新提交')
        folder=Path(row['folder']); history=folder/'attempts'/safe_name(row['remote'] or 'no-remote')
        history.mkdir(parents=True,exist_ok=True)
        for name in ('submission.json','remote.json'):
            if (folder/name).exists(): shutil.copyfile(folder/name,history/name)
        job=json.loads((folder/'job.json').read_text(encoding='utf-8-sig'))
        validate_bound_materials(folder,job,json.loads(CONFIG.read_text(encoding='utf-8-sig')),allow_manual=True)
        if classify_failure(previous)=='account_quota_confirmed':
            job.pop('manual_retry_account_id',None)  # Explicit human retry after quota failure may use another untried account.
        elif classify_failure(previous) in ('account_quota','quota_scope_unknown'):
            raise ValueError('额度范围未核实，保留quota_review；不能通过人工重试解除账号限制')
        elif row.get('account_id'):job['manual_retry_account_id']=row['account_id']
        dump(folder/'job.json',job)
        with self.connect() as con:
            changed=con.execute("UPDATE jobs SET state='ready',remote='',error=?,updated=? WHERE id=? AND state IN ('failed','paused','waiting_quota')",
                ('人工确认重试；保持原账号 '+str(row.get('account_id') or '待人工指定')+'，不会自动换号',time.time(),identifier)).rowcount
            if not changed: raise ValueError('任务状态已改变，已阻止重复重试')
        self.export()

def main():
    if hasattr(sys.stdout,'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser(); parser.add_argument('action',nargs='?',default='gui',choices=['gui','check','add','status','run','bind','retry','organize','materials','approve-materials','restore-images','reconcile','safety-ack'])
    parser.add_argument('file',nargs='?'); parser.add_argument('--evidence',type=Path); parser.add_argument('--remote'); parser.add_argument('--ids',nargs='+'); parser.add_argument('--data',type=Path,default=DATA)
    compatibility=parser.add_mutually_exclusive_group();compatibility.add_argument('--original',action='store_true');compatibility.add_argument('--require-v3',action='store_true')
    args=parser.parse_args(); q=Queue(args.data)
    # Cross-process mutex prevents two instances from submitting the same queue.
    import msvcrt
    lock=(args.data/'runner.lock').open('a+b'); lock.seek(0); lock.write(b'0'); lock.flush(); lock.seek(0)
    if args.action in ('gui','run','organize'):
        try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError: raise SystemExit('任务台已经运行，请使用已打开的窗口。')
    if args.action=='gui':
        import subprocess
        subprocess.Popen([str(ROOT/'TaskBoard.exe')],creationflags=0x08000000)
    elif args.action=='check':
        api=Client(); h=api.health(); result={'accounts':h.get('account_count'),'max_concurrency':h.get('max_concurrency'),'tracking_limit':q.max_active,'models':api.models(),'checked_at':time.strftime('%Y-%m-%d %H:%M:%S')}
        dump(q.root/'connection-check.json',result); print(json.dumps(result,ensure_ascii=False,indent=2))
    elif args.action=='add': print(json.dumps({'added':q.add(args.file,True if args.original else False if args.require_v3 else None),'mode':'original（V2显式兼容）' if args.original else 'V3默认或已入队历史恢复'},ensure_ascii=False))
    elif args.action=='status': print(json.dumps(q.rows(),ensure_ascii=False,indent=2))
    elif args.action=='organize':
        from archive_layout import organize
        print(json.dumps(organize(q),ensure_ascii=False))
    elif args.action=='run':
        try: q.run()
        except KeyboardInterrupt: q.stop.set()
    elif args.action=='bind': q.bind(args.file,args.remote)
    elif args.action=='retry': q.retry(args.file)
    elif args.action=='materials': print(json.dumps(q.material_info(args.file),ensure_ascii=False,indent=2))
    elif args.action=='approve-materials': print(json.dumps(q.approve_materials(args.file),ensure_ascii=False,indent=2))
    elif args.action=='restore-images': print(json.dumps(q.restore_images_from_completed(args.ids or [args.file]),ensure_ascii=False,indent=2))
    elif args.action=='reconcile': print(json.dumps(q.reconcile(args.ids or ([args.file] if args.file else [])),ensure_ascii=False,indent=2))
    elif args.action=='safety-ack':
        if not args.evidence:raise ValueError('需要 --evidence 人工核对文件')
        print(json.dumps(q.acknowledge_safety(json.loads(args.evidence.read_text(encoding='utf-8-sig'))),ensure_ascii=False,indent=2))

if __name__=='__main__': main()
