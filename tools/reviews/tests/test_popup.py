from pathlib import Path
from playwright.sync_api import sync_playwright
P=Path(__file__).resolve().parents[1]
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    page=b.new_page();page.set_content((P/'popup.html').read_text().replace('<script src="export.js"></script><script src="popup.js"></script>',''))
    page.evaluate('''()=>{window.current=null;window.starts=0;window.chrome={tabs:{query:async()=>[{id:7,url:'https://www.amazon.de/gp/customer-reviews/list'}],sendMessage:async(id,m)=>m.action==='start'?(window.starts++,{ok:true}):{ok:true,state:null,currentVideo:window.current,diagnostic:{path:'/gp/customer-reviews/list',visibleCards:3,expected:104,blocked:false,message:window.current?'评价页已识别':'未找到商品 ASIN'}}},storage:{local:{get:async()=>({})}},scripting:{executeScript:async()=>[]}}}''')
    page.add_script_tag(path=str(P/'popup.js'));page.wait_for_function("document.querySelector('#diagnostic').innerText.includes('ASIN')")
    assert page.locator('#start').is_disabled();assert '本地快照' not in page.locator('#status').inner_text();assert page.locator('#expected').inner_text()=='104'
    page.evaluate("window.current={id:'B012345678',title:'Olivenbaum',url:'https://www.amazon.de/gp/customer-reviews/list'}")
    page.locator('#recheck').click();page.wait_for_function("!document.querySelector('#start').disabled");page.locator('#start').click();page.wait_for_function('window.starts===1')
    b.close();print('PASS popup: no false cache notice, visible count, recheck, start enabled, start message')
