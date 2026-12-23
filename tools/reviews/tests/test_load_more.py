"""Offline Chromium fixtures for Portal Load more: async append, replacement, duplicate, stop, limit."""
from pathlib import Path
from playwright.sync_api import sync_playwright
BASE=Path(__file__).resolve().parents[1]
URL='https://www.amazon.de/-/en/portal/customer-reviews/B0BX8QKD8P/ref=cm_cr_dp_d_show_all_top'
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    def setup(total=30,mode='normal',label='Load more reviews'):
        page=b.new_page()
        page.set_content('<p>'+str(total)+' customer reviews</p><main id="reviews"></main><div id="controls"></div>')
        page.evaluate('''({url,mode,label})=>{window.fakeLoc=new URL(url);fakeLoc.assign=()=>{throw Error('Unexpected navigation')};window.saved={};window.chrome={runtime:{sendMessage:async()=>({id:7}),onMessage:{addListener:f=>window.listener=f}},storage:{local:{get:async k=>({[k]:saved[k]}),set:async v=>Object.assign(saved,JSON.parse(JSON.stringify(v)))}}};window.send=(action,options)=>new Promise(r=>window.listener({namespace:'amz-review-v1',action,options},{},r));window.clicks=0;let list=document.querySelector('#reviews'),control=document.querySelector('#controls');function add(i){let a=document.createElement('article');a.innerHTML=`<div>Nora</div><div><span aria-label="5 out of 5 stars">★★★★★</span><b>Title ${i}</b></div><div>Reviewed in Spain on 5 October 2026</div><div>Size Name: 182.9 cm</div><div>Verified Purchase</div><p>Review text ${i}</p>`;list.append(a)};for(let i=0;i<10;i++)add(i);function button(){let btn=document.createElement('button');btn.innerText=label;control.replaceChildren(btn);btn.onclick=()=>{window.clicks++;btn.disabled=true;setTimeout(()=>{if(mode==='timeout'){btn.disabled=false;return;}let k=window.clicks;add(0);for(let i=k*10;i<k*10+10;i++)add(i);if(k<2)button();else control.replaceChildren();},700)}}button();}''',dict(url=URL,mode=mode,label=label))
        # Shorten polling timeout only in fixture; production remains >=15s.
        code=(BASE/'amazon.js').read_text().replace('location.','fakeLoc.').replace('Math.max(15000,state.options.delay*4)','1800')
        page.add_script_tag(content=code)
        return page
    def start(page,limit=500,pages=50):
        assert page.evaluate("send('status')")['diagnostic']['loadMore']
        assert page.evaluate("o=>send('start',o)",dict(limit=limit,maxPages=pages,delay=2500))['ok']
    def finish(page):
        page.wait_for_function("saved.amz_tab_7 && saved.amz_tab_7.status !== 'running'",timeout=20000)
        return page.evaluate('saved.amz_tab_7')
    page=setup();start(page);s=finish(page);assert s['status']=='done' and len(s['rows'])==30 and len(s['pages'])==3,s;assert page.evaluate('clicks')==2 and len({r['record_id'] for r in s['rows']})==30;page.close()
    page=setup(label='Weitere Rezensionen laden');start(page,limit=15);s=finish(page);assert s['status']=='limit' and len(s['rows'])==15 and page.evaluate('clicks')==1;page.close()
    page=setup();start(page,pages=1);s=finish(page);assert s['status']=='limit' and len(s['rows'])==10 and page.evaluate('clicks')==0;page.close()
    page=setup();start(page);page.wait_for_function('saved.amz_tab_7?.rows.length===10');page.evaluate("send('stop')");s=finish(page);page.wait_for_timeout(3000);assert s['status']=='stopped' and len(s['rows'])==10 and page.evaluate('clicks')==0;page.close()
    page=setup(mode='timeout');start(page);s=finish(page);assert s['status']=='partial' and len(s['rows'])==10 and page.evaluate('clicks')==1 and '超时' in s['reason'];page.close()
    b.close();print('PASS: async Load more, replacement, duplicate rows, German label, batch and row limits, stop, timeout with no repeated clicks')
