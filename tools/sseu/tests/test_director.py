import io, json, subprocess, pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.main import app
from app.core import db
from app.director import FluText, binary
from conftest import progress

def image():
    b=io.BytesIO()
    Image.new('RGB',(320,560),'green').save(b,'PNG')
    return ('item.png',b.getvalue(),'image/png')

def setup_client(video=None):
    client=TestClient(app)
    assert client.get('/director').status_code==200
    client.headers['X-CSRF-Token']=client.cookies['csrf']
    files={'product':image()}
    if video: files['video']=video
    r=client.post('/director',data=dict(country='法国'),files=files)
    assert r.status_code==200,r.text[-600:]
    return client,r.url.path

def edit():
    return dict(language='fr',**{'v'+str(i):'visual'+str(i) for i in range(9)},a0='Bonjour')

@pytest.mark.parametrize('attach',[True,False])
def test_director_queue(attach):
    c,u=setup_client()
    assert c.post(u,data=dict(revision=0,operation='manual')).is_success
    f=edit()
    assert c.post(u,data=dict(**f,revision=1,operation='upload'),files={'board':image()}).is_success
    assert c.get(u+'/asset/1').is_success
    f.update(revision=2,operation='video',unit='1',review='on',video='legacy-video|preview')
    if attach: f['attach']='on'
    r=c.post(u,data=f)
    assert '/batches/' in r.url.path,r.text[-1100:]
    assert c.post(u,data=f).status_code==400
    for _ in range(6):progress()
    with db() as conn:
        row=conn.execute('select * from videos').fetchone()
        product=json.loads(conn.execute('select product_json from batches').fetchone()[0])
        assert len(json.loads(product['image_refs']))==1+int(attach)
        assert row['state']=='needs_review',dict(row)
        assert 'Bonjour' in row['script']

def test_reverse_and_draw(tmp_path,monkeypatch):
    path=tmp_path/'demo.mp4'
    subprocess.run([binary('FFMPEG_PATH','ffmpeg'),'-v','error','-f','lavfi','-i','testsrc2=size=180x320:rate=25','-t','3',str(path)],check=True)
    c,u=setup_client(('demo.mp4',path.read_bytes(),'video/mp4'))
    assert c.get(u+'/asset/5').is_success
    with db(True) as conn:
        n=conn.execute("""INSERT INTO model_profiles(kind,name,provider,model,resolutions,capabilities,api_url_env,api_key_env,enabled)
                   VALUES('text','Test','flu','fake','[]','{}','TEST_URL','TEST_KEY',1)""").lastrowid
    def fake(self,instruction,refs,director):
        assert director and len(refs)==5 and '24' in instruction
        return dict(language='fr',analysis='视觉样本',shots=[dict(visual='画面',voice='')]*9)
    monkeypatch.setattr(FluText,'generate',fake)
    base=dict(profile=f'profile-{n}',paid='on')
    assert '视觉样本' in c.post(u,data=dict(**base,operation='write',revision=0)).text
    import base64, httpx
    monkeypatch.setattr(FluText,'credentials',lambda self: ('test','https://example.invalid'))
    def draw(self,url,**kwargs):
        assert url.endswith('/images/edits') and kwargs['files']['image']
        return httpx.Response(200,request=httpx.Request('POST',url),json=dict(data=[dict(b64_json=base64.b64encode(image()[1]).decode())]))
    monkeypatch.setattr(httpx.Client,'post',draw)
    assert c.request('POST',u,data=dict(**base,**edit(),operation='draw',model='test',revision=1)).is_success
    assert c.get(u+'/asset/1').is_success


def test_custom_image_no_credential_fallback(monkeypatch):
    from app.director import draw
    monkeypatch.setenv('DIRECTOR_IMAGE_URL','https://example.invalid/v1')
    monkeypatch.setenv('DIRECTOR_IMAGE_KEY',' ')
    with pytest.raises(ValueError,match='DIRECTOR_IMAGE_KEY'):
        draw({},'demo',None)

def test_no_board_rejected_and_recover():
    c,u=setup_client()
    c.post(u,data=dict(revision=0,operation='manual'))
    f=dict(**edit(),revision=1,operation='video',unit='1',review='on',attach='on',video='legacy-video|preview')
    assert '请先生成或上传' in c.post(u,data=f).text
    with db(True) as conn:
        assert not conn.execute('select * from batches').fetchall()
        conn.execute("update director_projects set busy='video'")
    assert '操作正在进行' in c.get(u).text

