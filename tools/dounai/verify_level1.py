"""Level 1 verification for profiles 120 and 128. Writes sanitized evidence only."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
API = 'http://127.0.0.1:54345'
LOCAL = build_opener(ProxyHandler({}))
LABELS = ('Beiträge','Hochladen','Video auswählen','Beschreibung','Hashtags','Cover bearbeiten',
          'Jetzt','Zeitplan','Entwurf speichern','Uploads von hoher Qualität','Kommentar',
          'Wiederverwendung von Inhalten','Beitragsinhalt offenlegen','KI-generierter Inhalt',
          'Publikumseinstellungen','Kurze Inhaltsprüfung','Produkte','Link hinzufügen',
          'Mein Shop','Produkte im Schaufenster','Geplant','Anmelden','Log in','Verify','Captcha',
          'Zwei-Schritt-Verifizierung','TikTok Studio','Seller Center')

def post(route, payload):
    req = Request(API+route,json.dumps(payload).encode(),{'Content-Type':'application/json'},method='POST')
    with LOCAL.open(req,timeout=25) as response:
        result = json.load(response)
    if result.get('success') is False:
        raise RuntimeError('Local API success=false')
    return result.get('data',result)

def profile(seq):
    result = post('/browser/list',{'page':0,'pageSize':10,'seq':seq})
    matches = [x for x in result.get('list',[]) if str(x.get('seq'))==str(seq)]
    if len(matches)!=1:
        raise LookupError('Exact profile not unique')
    return matches[0]

def fingerprint(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:16] if value else None

def read_pages(pw, endpoint, seq):
    url = urlparse(endpoint)
    if url.scheme!='ws' or url.hostname!='127.0.0.1' or not url.port:
        raise PermissionError('CDP outside localhost')
    browser = pw.chromium.connect_over_cdp(endpoint,timeout=12000)
    try:
        pages = []
        vault = ROOT.parents[1]/'work/alpha52/level1-private'
        vault.mkdir(parents=True,exist_ok=True)
        for context in browser.contexts:
            for page in context.pages:
                current = urlparse(page.url)
                if current.scheme!='https' or not current.hostname or not (
                    current.hostname=='tiktok.com' or current.hostname.endswith('.tiktok.com') or
                    current.hostname.endswith('.tiktokglobalshop.com')
                ):
                    continue
                parts = current.path.strip('/').split('/')
                category = next((x for x in ('tiktokstudio','upload','manage','product','creator')
                                 if x in parts),'other')
                if category=='tiktokstudio':
                    try:
                        page.get_by_text(__import__('re').compile('Beiträge|Hochladen|TikTok Studio|Anmelden|Log in|Access Denied|Verifizierung|Posts|Upload',__import__('re').I)).first.wait_for(timeout=14000)
                    except Exception:
                        pass
                body = page.locator('body').inner_text(timeout=4000)
                links = page.locator('header a[href^="/@"], [role=banner] a[href^="/@"]').evaluate_all(
                    "(links) => links.map(l => l.getAttribute('href')).filter(Boolean)")
                row_type = 'blank' if not body.strip() else 'rendered'
                if any(x in body.casefold() for x in ('access denied','err_connection','unable to connect','proxy connection','captcha','verifiziere')):
                    row_type = 'network_or_challenge'
                labels = [label for label in LABELS if label.casefold() in body.casefold()]
                if category=='tiktokstudio' and row_type=='rendered':
                    page.screenshot(path=str(vault/f'profile-{seq}.png'),timeout=7000)
                controls = page.get_by_role('button').evaluate_all("buttons => buttons.map(x => x.innerText.trim()).filter(Boolean)")
                exact = [name for name in LABELS if name in controls]
                pages.append(dict(unsaved_edit=('wurde nicht gespeichert' in body),exact_button_labels=exact,host=current.hostname,section=category,labels=labels,render=row_type,
                                  header_profile_links=[fingerprint(x) for x in sorted(set(links))],
                                  authentication_prompt=any(x in labels for x in ('Anmelden','Log in','Captcha','Zwei-Schritt-Verifizierung'))))
        return pages
    finally:
        browser.close()

def run():
    output = ROOT/'results/a52/level1.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    report = dict(health=False,profiles=[])
    try:
        post('/health',{})
        report['health']=True
    except (OSError, ValueError, RuntimeError) as error:
        report['health_error']=type(error).__name__
    with sync_playwright() as pw:
        for seq in (128,120):
            row=dict(profile=seq)
            report['profiles'].append(row)
            target=None
            was_open=None
            opened=False
            try:
                match=profile(seq)
                target=match['id']
                row.update(listed=True,profile_key=fingerprint(target),
                           name_present=bool(match.get('name')),group_key=fingerprint(match.get('groupId')))
                was_open=bool(post('/browser/pids/alive',{'ids':[target]}).get(target))
                row['already_open']=was_open
                connection=post('/browser/open',{'id':target})
                opened=True
                row['cdp_pages']=read_pages(pw,connection['ws'],seq)
                row['cdp_connected']=True
            except Exception as error:
                row['error_type']=type(error).__name__
                if isinstance(error,HTTPError):row['http_status']=error.code
            finally:
                if opened and was_open is False:
                    try:
                        post('/browser/close',{'id':target})
                        row['closed_owned_window']=True
                    except Exception as error:
                        row['close_error']=type(error).__name__
                output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(output.read_text(encoding='utf8'))

if __name__=='__main__':
    run()
