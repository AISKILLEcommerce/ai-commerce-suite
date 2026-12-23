"""Private native review-window protocol. Not a Codex/control approval command."""
import ctypes,json,os,secrets,sys
from pathlib import Path
from prompt_approval import list_reviews,detail,human_decision,connect,ReviewRequired

def desktop_parent():
    import ctypes.wintypes as w
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,ctypes.POINTER(w.DWORD)]
    k.CloseHandle.argtypes=[w.HANDLE]
    h=k.OpenProcess(0x1000,False,os.getppid())
    if not h:return False
    try:
        buf=ctypes.create_unicode_buffer(32768);size=w.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(h,0,buf,ctypes.byref(size)):return False
        exe=Path(buf.value).resolve();root=Path(__file__).resolve().parent
        return exe.parent==root and exe.name in ('TaskBoard.exe','TaskBoard.next.exe','OperationsManager.exe','OperationsManager.next.exe')
    finally:k.CloseHandle(h)

def main():
    if not desktop_parent():raise SystemExit('Only the installed native review window may open this private session.')
    sys.stdin.reconfigure(encoding='utf-8');sys.stdout.reconfigure(encoding='utf-8')
    from batch import Queue
    from free_creation import review_metadata, revise
    q=Queue();nonce=secrets.token_hex(32)
    print(json.dumps({'session':nonce}),flush=True)
    for line in sys.stdin:
        try:
            req=json.loads(line)
            if req.get('session')!=nonce:raise ReviewRequired('审核会话不一致')
            action=req.get('action')
            if action=='list':result={'reviews':list_reviews(q.db)}
            elif action=='detail':
                result=detail(q.db,req['review_id'])
                meta=review_metadata(q,result['job_id'],result['revision'])
                if meta:result['free']=meta
            elif action=='revise_free':
                shown=detail(q.db,req['review_id'])
                meta=review_metadata(q,shown['job_id'],shown['revision'])
                if not meta or meta['version']!=shown['revision'] or req['binding_sha256']!=shown['binding_sha256']:
                    raise ReviewRequired('只可编辑当前版本，请刷新审核窗口')
                replacement=meta['material']['record']
                replacement['reference_images']=[{'order':i,'path':path} for i,path in enumerate(meta['image_paths'],1)]
                replacement['final_prompt']=req['prompt']
                replacement['voiceover_de']=req['voiceover_de']
                result=revise(q,shown['job_id'],shown['revision'],q.root/'review-native.json',req.get('comment',''),replacement)
            elif action=='approve_selected':
                result={'approved':[],'errors':[]}
                for approval in req['items']:
                    try:
                        shown=detail(q.db,approval['review_id'])
                        if not review_metadata(q,shown['job_id']):raise ReviewRequired('此批量操作仅用于自由成稿')
                        item=human_decision(q.db,approval['review_id'],'approved','人工批量确认完整正文',
                                            os.environ.get('USERNAME','Windows user'),approval['binding_sha256'])
                        result['approved'].append(item['job_id'])
                    except (ValueError,RuntimeError) as exc:
                        result['errors'].append(dict(review_id=approval['review_id'],error=str(exc)))
            elif action=='decision':
                result=human_decision(q.db,req['review_id'],req['state'],req.get('comment',''),os.environ.get('USERNAME','Windows user'),req['binding_sha256'])
                if req['state']=='approved' and not review_metadata(q,result['job_id']):
                    with connect(q.db) as c:
                        b=c.execute('SELECT b.manifest_path FROM final_review_batches b JOIN final_review_members m ON b.batch_id=m.batch_id WHERE m.review_id=? AND b.valid=1 ORDER BY b.validated_at DESC LIMIT 1',(req['review_id'],)).fetchone()
                    try:result['enqueued']=q.add(b[0])
                    except Exception as e:result['enqueue_error']=str(e)
            else:raise ReviewRequired('未知界面动作')
            print(json.dumps(dict(ok=True,result=result),ensure_ascii=False),flush=True)
        except Exception as e:print(json.dumps(dict(ok=False,message=str(e)),ensure_ascii=False),flush=True)
if __name__=='__main__':main()
