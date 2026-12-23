"""Synthetic Amazon.de navigation and export test (no live website or credentials)."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import json, subprocess, tempfile, io
from openpyxl import load_workbook
BASE=Path(__file__).resolve().parents[1]
URL='https://www.amazon.de/product-reviews/B012345678'
store={}
def review(id, rating, country, text, verified=True):
    return f'''<div data-hook="review" id="{id}"><span class="a-profile-name">Testname</span><a data-hook="review-title"><i class="a-icon-alt">{rating},0 von 5 Sternen</i><span>Titel {id}</span></a><i data-hook="review-star-rating"><span class="a-icon-alt">{rating},0 von 5 Sternen</span></i><span data-hook="review-date">Rezension aus {country} vom 1. Dezember 2026</span><span data-hook="format-strip">Größe: 120 cm</span>{'<span data-hook="avp-badge">Verifizierter Kauf</span>' if verified else ''}<div data-hook="review-body"><span>{text}</span></div><span data-hook="helpful-vote-statement">12 Personen fanden diese Informationen hilfreich</span></div>'''
with sync_playwright() as p:
    b=p.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    def make_page(url,body,nxt=''):
        page=b.new_page();page.set_content(f'<a data-hook="product-link">Olivenbaum 120cm</a><span data-hook="total-review-count">187 globale Bewertungen</span><div data-hook="cr-filter-info-review-rating-count">2 Kundenrezensionen</div>{body}{nxt}')
        page.expose_binding('getStore',lambda source,k:{k:store.get(k)})
        page.expose_binding('setStore',lambda source,v:store.update(v))
        page.evaluate("""url=>{window.fakeLoc=new URL(url);fakeLoc.assign=u=>window.nextURL=u;window.chrome={runtime:{sendMessage:async()=>({id:7}),onMessage:{addListener:f=>window.listener=f}},storage:{local:{get:k=>getStore(k),set:v=>setStore(v)}}};window.send=(action,options)=>new Promise(r=>window.listener({namespace:'amz-review-v1',action,options},{},r));}""",url)
        # In fixture only, replace location with fakeLoc and use its URL for relative pagination.
        code=(BASE/'amazon.js').read_text().replace('location.', 'fakeLoc.').replace('new URL(a.href,fakeLoc.href)','new URL(a.getAttribute("href"),fakeLoc.href)')
        page.add_script_tag(content=code);return page
    r1=review('RABC1',5,'Deutschland','Sehr schön!')
    r2=review('RABC2',1,'Spanien','Zu klein',False)
    page=make_page(URL+'?filterByStar=all_stars',r1,'<ul class="a-pagination"><li class="a-last"><a href="?pageNumber=2&filterByStar=all_stars">Weiter</a></li></ul>')
    assert page.evaluate("send('start',{limit:100,maxPages:5,delay:2500})")['ok']
    page.wait_for_function('!!window.nextURL',timeout=10000);n=page.evaluate('nextURL');page.close()
    page=make_page(n,r1+r2)
    for _ in range(80):
        page.wait_for_timeout(100)
        if store.get('amz_tab_7',{}).get('status')=='done':break
    s=store['amz_tab_7'];assert s['status']=='done',s; assert len(s['rows'])==2 and len(s['pages'])==2 and s['expected']==2 and s['globalRatings']==187,s
    a,c=s['rows']; assert a['rating']==5 and a['review_country']=='Deutschland' and a['verified_purchase'] and a['helpful_votes']==12 and not a['author_display'];assert c['rating']==1 and not c['verified_purchase'] and c['review_country']=='Spanien'
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp); (tmp/'s.json').write_text(json.dumps(s,ensure_ascii=False)); (tmp/'out.js').write_text((BASE/'export.js').read_text()+"\nconst fs=require('fs');const s=JSON.parse(fs.readFileSync(process.argv[2]));TKCExport.xlsx(s).arrayBuffer().then(b=>fs.writeFileSync(process.argv[3],Buffer.from(b)));fs.writeFileSync(process.argv[4],TKCExport.csv(s));")
        subprocess.run(['node',str(tmp/'out.js'),str(tmp/'s.json'),str(tmp/'out.xlsx'),str(tmp/'out.csv')],check=True)
        w=load_workbook(tmp/'out.xlsx');assert w['评论明细'].max_row==3 and w['评论明细']['H2'].value==5; assert '评价国家' in (tmp/'out.csv').read_text(encoding='utf-8-sig')
    page.close();page=make_page(URL+'?blocked=1','<form action="/errors/validateCaptcha"><input id="captchacharacters"></form>');assert not page.evaluate("send('start',{})")['ok']
    # Alternative review routes: ASIN in product link, not in pathname.
    page.close();store.clear()
    page=make_page('https://www.amazon.de/gp/customer-reviews/list', '<div id="cm_cr-product_info"><a href="/dp/B012345678">Olivenbaum</a></div>'+r1)
    status=page.evaluate("send('status')");assert status['currentVideo']['id']=='B012345678',status;assert status['diagnostic']['visibleCards']==1,status
    assert page.evaluate("send('start',{limit:100,maxPages:5,delay:2500})")['ok'];page.wait_for_function("true");page.wait_for_timeout(300);assert len(store['amz_tab_7']['rows'])==1,store
    page.close();store.clear();page=make_page('https://www.amazon.de/gp/customer-reviews/list',r1)
    status=page.evaluate("send('status')");assert status['currentVideo'] is None and 'ASIN' in status['diagnostic']['message'],status
    page.close();store.clear();page=make_page('https://www.amazon.de/gp/aw/reviews/B012345678',r1)
    assert page.evaluate("send('status')")['currentVideo']['id']=='B012345678'
    page.close();store.clear();page=make_page('https://www.amazon.de/product-reviews?asin=B012345678',r1)
    assert page.evaluate("send('status')")['currentVideo']['id']=='B012345678'
    # Portal route and semantic markup reconstructed from screenshot; not a live DOM capture.
    page.close();store.clear()
    portal='https://www.amazon.de/-/en/portal/customer-reviews/B0GRBGN353/ref=cm_cr_dp_d_show_all_top'
    def portal_card(title, country, text, rating):
        return f'<article><div>Nora</div><div><span aria-label="{rating} out of 5 stars">★★★★★</span><b>{title}</b></div><div>Reviewed in {country} on 5 October 2026</div><div>Colour Name: Bamboo | Size Name: 120 cm</div><div>Verified Purchase</div><p>{text}</p><div>Helpful</div></article>'
    html='<section><p>104 customer reviews</p><span>187 global ratings</span><h3>From Germany</h3><p>There are 0 reviews from Germany</p><h3>From other countries</h3>'+portal_card('Bambu','Spain','Es un artículo que cumple con las expectativas.',5)+portal_card('Zu klein','Austria','Der Baum ist zu klein.',2)+'</section>'
    page=make_page(portal,html)
    page.evaluate("document.querySelectorAll('[data-hook]').forEach(e=>e.remove())")
    status=page.evaluate("send('status')");assert status['currentVideo']['id']=='B0GRBGN353',status;assert status['diagnostic']['visibleCards']==2,status;assert status['diagnostic']['expected']==104,status;assert status['diagnostic']['globalRatings']==187,status
    assert page.evaluate("send('start',{limit:100,maxPages:5,delay:2500})")['ok']
    page.wait_for_timeout(500);s=store['amz_tab_7'];assert s['status']=='partial' and len(s['rows'])==2,s;assert s['rows'][0]['review_country']=='Spain' and s['rows'][0]['rating']==5 and s['rows'][0]['review_text']=='Es un artículo que cumple con las expectativas.',s;assert s['rows'][1]['review_country']=='Austria' and s['rows'][1]['rating']==2,s
    print('PASS portal URL and semantic review extraction: 104 textual reviews, 187 global ratings, two independent foreign-country cards, partial status when pagination unavailable')
    b.close();print('PASS V1.3: DOM ASIN fallback, missing ASIN diagnosis, mobile and query routes; PASS Amazon: two-page navigation, dedup, counts, country, stars, variants, verified badge, helpful, anonymity, CAPTCHA stop, XLSX/CSV')
