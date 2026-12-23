"""Use only local Playwright and the project's existing offline Chromium."""
import os,json
from pathlib import Path
root=Path(__file__).resolve().parent
os.environ['PLAYWRIGHT_BROWSERS_PATH']=str(root.parents[1]/'work/browsers')
from playwright.sync_api import sync_playwright,expect
out=root/'output/playwright';out.mkdir(parents=True,exist_ok=True)
def check(browser,mode,source,method):
    ctx=browser.new_context(offline=True,viewport={'width':1280,'height':1050})
    page=ctx.new_page();page.set_default_timeout(4000)
    errors=[];urls=[]
    page.on('pageerror',lambda exc:errors.append(str(exc)))
    page.on('request',lambda r:urls.append(r.url))
    page.goto((root/'studio_local'/(mode+'.html')).as_uri())
    def click(label):page.get_by_role('button',name=label,exact=True).click()
    def snap(name):page.screenshot(path=out/(name+'.png'),full_page=True)
    click('Nur lokal simulieren');expect(page.locator('#result')).to_contain_text('Angehalten')
    click('Testvideo auswählen');expect(page.locator('#media')).to_contain_text('Verarbeitung abgeschlossen')
    if mode=='shop':
        page.locator('#source').select_option(label=source)
        click('Hinzufügen');click('Weiter');click(source)
        page.locator('#pick').check();expect(page.locator('#next')).to_be_disabled()
        click('2');page.get_by_placeholder('Produkte suchen').fill('Strelitzie')
        page.locator('#pick').check();expect(page.locator('#next')).to_be_enabled()
        snap('shop-'+str(method));click('Weiter');click('Testlink bestätigen')
        expect(page.locator('#attached')).to_contain_text('9000000000000000120')
    else:expect(page.locator('#link')).to_have_count(0)
    page.locator('#method').select_option(index=method)
    page.locator('#ad').uncheck();click('Prüfung simulieren');click('Nur lokal simulieren')
    expect(page.locator('#result')).to_contain_text('Angehalten')
    page.locator('#ad').check();click('Prüfung simulieren')
    expect(page.locator('#checked')).to_have_text('Keine Probleme gefunden.')
    click('Nur lokal simulieren')
    expect(page.locator('#result')).to_contain_text(['Geplant','In Prüfung','Entwurf gespeichert'][method])
    expect(page.locator('#send')).to_be_disabled()
    if method==0:snap(mode+'-result')
    assert not errors and all(x.startswith('file:') for x in urls),(errors,urls)
    print(mode,source,method,page.locator('#result').inner_text(),'external requests=0 PASS',flush=True)
    ctx.close()
if __name__=='__main__':
    with sync_playwright() as pw:
        b=pw.chromium.launch(headless=True)
        for mode,source in [('white',''),('shop','Mein Shop'),('shop','Produkte im Schaufenster')]:
            for m in range(3):check(b,mode,source,m)
        b.close()
