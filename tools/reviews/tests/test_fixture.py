"""Synthetic browser DOM tests. Not a live TikTok test. Run with Python playwright + chromium."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import json, time
BASE=Path(__file__).resolve().parents[1]
HTML='''<!doctype html><style>body{margin:0}#list{height:160px;width:400px;overflow-y:auto}.DivCommentItemContainer{min-height:70px}button{display:block}</style>
<span data-e2e="browse-comment-count">5</span><div id="list" data-e2e="comment-list">
<div class="DivCommentItemWrapper"><div class="DivCommentItemContainer" data-comment-id="1234567890123456789"><a href="/@u1">U1</a><p data-e2e="comment-level-1">Woher ist der Topf?</p><span data-e2e="comment-like-count">86</span><time>8-11</time></div><button id="replies">查看 2 条回复</button><div id="r"></div></div>
<div class="DivCommentItemWrapper"><div class="DivCommentItemContainer"><a href="/@u2">U2</a><p data-e2e="comment-level-1">Wie lange dauert die Lieferung?</p><span data-e2e="comment-like-count">0</span><time>11-1</time></div></div>
<div class="DivCommentItemWrapper"><div class="DivCommentItemContainer"><a href="/@u3">U3</a><p data-e2e="comment-level-1">Sehr schön 😍</p><span data-e2e="comment-like-count">1,2K</span><time>8-25</time></div></div></div>
<script>document.querySelector('#replies').onclick=()=>{document.querySelector('#r').innerHTML='<div class="DivReplyItem"><a href="/@u4">U4</a><span data-e2e="comment-level-2">Bei Amazon.</span><span data-e2e="comment-like-count">5</span></div><div class="DivReplyItem"><a href="/@u5">U5</a><span data-e2e="comment-level-2">Danke!</span></div>';document.querySelector('#replies').textContent='收起回复';};</script>'''
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    page=browser.new_page()
    page.set_content(HTML)
    page.evaluate('''() => {window.saved={};window.chrome={runtime:{onMessage:{addListener:f=>window.listener=f}},storage:{local:{set:async x=>Object.assign(window.saved,x)}}};window.send=(action,options)=>new Promise(r=>window.listener({namespace:'tkc-v1',action,options},{},r));}''')
    page.add_script_tag(content=(BASE/'collector.js').read_text().replace('location.pathname', '"/@test/video/1234567890123456789"').replace('location.origin', '"https://www.tiktok.com"'))
    assert page.evaluate("send('start',{limit:100,replies:true,delay:1200})")['ok']
    def wait_for(pred):
        for _ in range(80):
            result=page.evaluate("send('status')")['state']
            if pred(result): return result
            page.wait_for_timeout(250)
        raise AssertionError(result)
    wait_for(lambda s:len(s['rows'])==5)
    state=page.evaluate("send('status')")['state']
    rows=state['rows']; assert len(rows)==5 and len({r['record_id'] for r in rows})==5
    root=next(r for r in rows if r['comment_text']=='Woher ist der Topf?')
    assert root['likes']==86 and root['reply_count']==2 and root['platform_comment_id']=='1234567890123456789',root
    assert all(r['parent_record_id']==root['record_id'] for r in rows if r['level']==2),rows
    assert all(not r['author_display'] for r in rows)
    assert next(r for r in rows if 'schön' in r['comment_text'])['likes']==1200
    page.evaluate("send('stop')")
    wait_for(lambda s:s['status']=='stopped')
    state=page.evaluate("send('status')")['state'];assert len(state['rows'])==5
    assert len(page.evaluate("saved.tkc_last_v1.rows"))==5
    page.evaluate("send('start',{limit:2,replies:false,delay:1200})")
    wait_for(lambda s:s['status']=='limit')
    assert len(page.evaluate("send('status')")['state']['rows'])==2
    print('PASS: DOM parsing, Chinese reply expansion, German text, native ID, thread mapping, dedup, local snapshot, stop, limit, anonymity, localized likes')
    browser.close()
