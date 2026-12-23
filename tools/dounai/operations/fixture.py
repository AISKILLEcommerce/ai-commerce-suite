"""Local upload/form test server. It never represents a TikTok publication."""
import argparse
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

HTML='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>运营上传测试页</title>
<h1>本地测试 · 不会发布到 TikTok</h1><input type="file" data-testid="video" accept="video/mp4">
<p data-testid="processed">等待上传</p><label>发布文案<textarea data-testid="caption"></textarea></label>
<label><input type="checkbox" data-testid="ai">AI生成内容披露</label>
<button data-testid="prepare">校验表单</button><p data-testid="ready"></p>
<script>let hash='';document.querySelector('[data-testid=video]').onchange=async e=>{
 const r=await fetch('/upload',{method:'POST',body:e.target.files[0]});const d=await r.json();hash=d.sha256;
 document.querySelector('[data-testid=processed]').textContent='processed:'+hash;};
 document.querySelector('[data-testid=prepare]').onclick=async()=>{const d={sha256:hash,caption:document.querySelector('textarea').value,ai:document.querySelector('[data-testid=ai]').checked};
 const r=await fetch('/prepare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});
 document.querySelector('[data-testid=ready]').textContent=r.ok?'TEST_READY':'FAILED';};</script></html>'''


def serve(port=8877,directory=None):
    root=Path(directory) if directory else None
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(HTML.encode())
        def do_POST(self):
            length=int(self.headers.get('Content-Length',0))
            if length>500*1024*1024:self.send_error(413);return
            if self.path=='/upload':
                digest=hashlib.sha256();remaining=length
                while remaining:
                    block=self.rfile.read(min(1024*1024,remaining))
                    if not block:self.send_error(400);return
                    digest.update(block);remaining-=len(block)
                data={'sha256':digest.hexdigest(),'bytes':length,'type':'local_test_upload'}
            elif self.path=='/prepare':
                data=json.loads(self.rfile.read(length));data['type']='local_test_form'
            else:self.send_error(404);return
            if root:
                root.mkdir(parents=True,exist_ok=True)
                import time,uuid
                (root/(str(time.time_ns())+'-'+uuid.uuid4().hex+'.json')).write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(data).encode())
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    return server


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8877);p.add_argument('--data');a=p.parse_args()
    print('Local fixture on http://127.0.0.1:'+str(a.port),flush=True)
    serve(a.port,a.data).serve_forever()
