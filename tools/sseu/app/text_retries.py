"""An explicitly authorized round: one initial request plus at most two retries."""
import json,os,time,uuid
from .core import db
from . import prompts

def alive(pid):
    if pid==os.getpid():return True
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return ctypes.get_last_error()==5
        try:
            code=wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
        finally:kernel.CloseHandle(handle)
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True

def recover():
    with db() as c:runs=c.execute("SELECT * FROM text_retry_runs WHERE state IN ('running','waiting')").fetchall()
    for run in runs:
        if alive(run['owner_pid']):continue
        with db(True) as c:
            c.execute("UPDATE text_retry_runs SET state='paused',next_at=0 WHERE id=? AND state IN ('running','waiting')",(run['id'],))
            c.execute("UPDATE prompt_ai_requests SET status='unknown',error='text_ai_interrupted' WHERE draft_id=? AND revision=? AND status='sending'",(run['draft_id'],run['current_revision']))

def latest(c,n):
    row=c.execute('SELECT * FROM text_retry_runs WHERE draft_id=? ORDER BY rowid DESC LIMIT 1',(n,)).fetchone()
    return dict(row) if row else None

def generate(n,revision,profile_id,should_stop=lambda:False):
    recover();revision=int(revision);identity=uuid.uuid4().hex
    with db(True) as c:
        d=prompts.get_draft(c,n)
        if d['revision']!=revision or d['state']!='draft':raise ValueError('草稿版本已变化，请刷新')
        if c.execute('SELECT 1 FROM text_retry_runs WHERE draft_id=? AND (start_revision=? OR state IN (\'running\',\'waiting\'))',(n,revision)).fetchone():
            raise ValueError('本轮已经开始或结束，不会重复创建自动重试；请查看状态')
        if c.execute('SELECT 1 FROM prompt_ai_requests WHERE draft_id=? AND revision=?',(n,revision)).fetchone():raise ValueError('此版本已有调用，不会自动重跑旧记录')
        c.execute('INSERT INTO text_retry_runs(id,draft_id,start_revision,current_revision,profile_id,owner_pid) VALUES(?,?,?,?,?,?)',
            (identity,n,revision,revision,profile_id,os.getpid()))
    expected=revision
    try:
        for attempt in range(1,4):
            if should_stop():break
            with db(True) as c:
                d=prompts.get_draft(c,n)
                if d['revision']!=expected:raise ValueError('创作期间草稿已修改，停止自动重试，保留新输入')
                c.execute("UPDATE text_retry_runs SET attempts=?,state='running',next_at=0 WHERE id=?",(attempt,identity))
            try:prompts.generate_ai(n,expected,profile_id)
            except ValueError:pass
            with db() as c:
                d=prompts.get_draft(c,n)
                call=c.execute('SELECT * FROM prompt_ai_requests WHERE draft_id=? AND revision=?',(n,expected)).fetchone()
            if not call:break  # Local validation/configuration error; no paid request to retry.
            if call['status']=='stale':
                with db(True) as c:c.execute("UPDATE text_retry_runs SET state='cancelled' WHERE id=?",(identity,))
                return '已保留迟到结果；检测到草稿修改，停止自动重试。'
            if call['status']=='completed' and d['script']['ready'] and d['script'].get('generator',{}).get('request_id')==call['id']:
                with db(True) as c:c.execute("UPDATE text_retry_runs SET state='completed',next_at=0 WHERE id=?",(identity,))
                return '真实文本创作已完成。'
            if attempt==3 or should_stop():break
            # Failed transport calls retain their revision; returned unusable
            # scripts already advanced once. Reject unexpected concurrent edits.
            wanted=expected+1 if call['status']=='completed' else expected
            if d['revision']!=wanted:raise ValueError('草稿已修改，停止自动重试')
            diag=json.loads(call['diagnostics'] or '{}')
            try:base=max(0,min(60,float(os.getenv('TEXT_RETRY_BASE_DELAY','2'))))
            except ValueError:base=2
            delay=max(base*attempt,float(diag.get('retry_after',0)))
            with db(True) as c:c.execute("UPDATE text_retry_runs SET state='waiting',next_at=? WHERE id=?",(time.time()+delay,identity))
            deadline=time.monotonic()+delay
            while time.monotonic()<deadline:
                if should_stop():break
                time.sleep(max(0,min(.25,deadline-time.monotonic())))
            if should_stop():break
            expected=prompts.save_draft(n,d['revision'],d['brief'],d['script']['storyboard'])
            with db(True) as c:c.execute('UPDATE text_retry_runs SET current_revision=? WHERE id=?',(expected,identity))
    except Exception:
        with db(True) as c:c.execute("UPDATE text_retry_runs SET state='paused',next_at=0 WHERE id=?",(identity,))
        raise
    with db(True) as c:c.execute("UPDATE text_retry_runs SET state='paused',next_at=0 WHERE id=?",(identity,))
    raise ValueError('本轮未获得可用脚本，已暂停；最多首次加2次重试，所有费用记录保留。')
