from html.parser import HTMLParser

from fastapi.testclient import TestClient
from app.main import app
from app.core import db


def test_sseu_home_is_separate_from_task_center_and_preserves_navigation():
    client=TestClient(app)
    response=client.get('/')
    assert response.status_code==200 and '<title>SSEU</title>' in response.text
    assert 'class="experience-cta" href="/tasks"' in response.text
    assert 'data-chapter="Hero"' in response.text and 'canvas-wrapper' in response.text
    assert 'class="sidebar"' not in response.text
    class Targets(HTMLParser):
        targets=[]
        def handle_starttag(self,tag,attrs):
            if tag=='a':
                href=dict(attrs).get('href','')
                if href.startswith('/') and href not in self.targets:self.targets.append(href)
    links=Targets();links.feed(response.text)
    assert '/tasks' in links.targets and '/guide' in links.targets
    for target in links.targets:
        assert client.get(target).status_code==200,target
    tasks=client.get('/tasks').text
    assert 'class="sidebar"' in tasks and 'data-live="overview"' in tasks
    assert 'href="/tasks"' in tasks and 'SSEU' in tasks
    legacy=client.get('/?q=DEMO&state=queued',follow_redirects=False)
    assert legacy.status_code==303 and legacy.headers['location']=='/tasks?q=DEMO&state=queued'


def test_home_and_guide_are_readonly_and_credentials_are_not_exposed(monkeypatch):
    monkeypatch.setenv('VIDEO_API_KEY','NEVER_RETURN_LANDING_SECRET')
    monkeypatch.setenv('VIDEO_API_URL','https://private.example/?key=hidden')
    with db() as c: before='\n'.join(c.iterdump())
    client=TestClient(app)
    for route in ('/','/guide','/tasks'):
        page=client.get(route)
        assert page.status_code==200
        assert 'NEVER_RETURN_LANDING_SECRET' not in page.text and 'private.example' not in page.text
    assert client.post('/settings/models',data={'kind':'video'}).status_code==403
    with db() as c: assert '\n'.join(c.iterdump())==before


def test_landing_assets_are_self_hosted_and_served_with_security_headers():
    client=TestClient(app)
    response=client.get('/')
    assert "script-src 'self'" in response.headers['content-security-policy']
    assert response.headers['x-content-type-options']=='nosniff'
    for route in ('/static/sseu-landing.css','/static/sseu-adaptation.css','/static/sseu-scene.js',
                  '/static/sseu-landing.js','/static/sseu-mark.svg',
                  '/static/sseu-scene/_astro/GlobalApp.single-page.js',
                  '/static/sseu-scene/assets/models/mountains.glb',
                  '/static/sseu-previews/tasks.png'):
        assert client.get(route).status_code==200,route
    class Sources(HTMLParser):
        remote=[]
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if tag in ('script','img','image','link'):
                value=attrs.get('src') or attrs.get('href','')
                if value.startswith('http'):self.remote.append(value)
    sources=Sources();sources.feed(response.text)
    assert not sources.remote
