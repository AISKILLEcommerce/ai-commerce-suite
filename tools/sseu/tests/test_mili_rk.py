"""RK public-image contract through durable queue, not a paid integration test."""
import json
import httpx
import pytest
from app import service, worker
from app.adapters import MockVideo, ProviderError, providers, validate_media
from app.core import DATA, controlled, db
from app.haomao import HaomaoVideo
from app.mili import RK_MODEL
from app.models import save_profile
from test_mili import Supplier, supplier, rows, books, advance


def rk_options(options, **changes):
    identity=save_profile(dict(kind='video',name='RK H3 test',provider='mili',model=RK_MODEL,
        resolutions=['480p','768p','1080p'],enabled='1',api_url_env='TEST_H3_URL',api_key_env='TEST_H3_KEY'))
    return dict(options,duration=5,resolution='768p',text_model_id='legacy-text',
        video_model_id=f'profile-{identity}',**changes)


def pictures(count=1):
    refs=[f'images/rk-{i}.jpg' for i in range(count)]
    for i,rel in enumerate(refs):controlled(rel,'images').write_bytes(b'fixture-'+str(i).encode())
    with db(True) as c:c.execute('UPDATE products SET image=?,image_refs=? WHERE id=1',(refs[0],json.dumps(refs)))
    return refs


@pytest.mark.parametrize('quality,seconds',[('480p',5),('768p',15),('1080p',20)])
def test_rk_contract_and_original_task_after_restart(options,supplier,quality,seconds):
    pictures()
    opts=rk_options(options);opts.update(resolution=quality,duration=seconds)
    n=service.create_batch(1,opts,15,'1.50',1)
    worker.tick();original=rows()[0]
    assert supplier.submits==1 and books(n)==(0,150)
    payload=supplier.payloads[0]
    assert payload==dict(model=RK_MODEL,prompt=payload['prompt'],seconds=seconds,resolution=quality,
        ratio='9:16',images=['https://media.example/reference.jpg'])
    assert 'metadata' not in payload and 'example.com/portrait' not in json.dumps(payload)
    for status in ('queued','in_progress'):
        supplier.states[original['provider_id']]=status
        worker.recover();advance()
        assert rows()[0]['provider_id']==original['provider_id'] and supplier.submits==1
        assert books(n)==(0,150)


def test_rk_all_five_images_are_hosted_once_and_parent_order_survives(options,supplier,monkeypatch):
    refs=pictures(5)
    def transport(request):
        if request.url.host=='haomao.pro':
            supplier.calls[('haomao.pro',request.method,request.url.path)]+=1
            if request.method=='POST':
                number=sum(v for (h,m,p),v in supplier.calls.items() if h=='haomao.pro' and m=='POST')
                return httpx.Response(200,json={'id':f'file_rk_{number}'})
            return httpx.Response(200,json={'url':'https://media.example/'+request.url.path.rsplit('/',1)[1]+'.jpg'})
        return supplier(request)
    monkeypatch.setattr(HaomaoVideo,'client',lambda self:httpx.Client(transport=httpx.MockTransport(transport),follow_redirects=False))
    n=service.create_batch(1,rk_options(options),15,'1.50',1);worker.tick()
    v=rows()[0]
    with db() as c:opts=json.loads(c.execute('SELECT options FROM batches WHERE id=?',(n,)).fetchone()[0])
    adapter=providers(opts)[1]
    journal=json.loads(adapter.journal_path(f"V{v['id']:06d}-v1").read_text())
    assert len(journal['reference_assets'])==5 and journal['phase']=='accepted'
    assert journal['order_key']==supplier.order_keys[0]
    assert len(supplier.payloads[0]['images'])==5 and len(set(supplier.payloads[0]['images']))==5
    assert adapter.submit(dict(options=opts,reference_images=refs,script={'prompt':'unused'}),f"V{v['id']:06d}-v1")==v['provider_id']
    assert supplier.submits==1 and books(n)==(0,150)
    assert sum(v for (h,m,p),v in supplier.calls.items() if h=='haomao.pro' and m=='POST')==5


@pytest.mark.parametrize('changes',[{'duration':4},{'duration':21},{'duration':5.5},{'aspect':'16:9'},{'aspect':'1:1'},{'resolution':'720p'},{'scenario':'generation_fail'}])
def test_rk_invalid_options_fail_before_batch_budget_or_generation(options,supplier,changes):
    pictures();opts=rk_options(options);opts.update(changes)
    with pytest.raises(ValueError):service.create_batch(1,opts,15,'1.50',1)
    assert not rows() and supplier.submits==0


def test_rk_requires_picture_before_any_text_creation(options,supplier,monkeypatch):
    def forbidden(*a,**k):raise AssertionError('must reject before creating text or video')
    monkeypatch.setattr('app.adapters.MockText.generate',forbidden)
    with pytest.raises(ValueError,match='参考图'):service.create_batch(1,rk_options(options),15,'1.50',1)
    assert not rows() and supplier.submits==0


def test_rk_unknown_submission_keeps_order_and_reservation_without_repost(options,supplier):
    pictures();supplier.mode='timeout'
    n=service.create_batch(1,rk_options(options),15,'1.50',2);worker.tick()
    first=rows()[0]
    assert first['state']=='submission_unknown' and rows()[1]['state']=='pending'
    worker.recover();advance()
    assert supplier.submits==1 and books(n)==(0,150)
    with pytest.raises(ValueError):service.retry(first['id'],1)
    with db() as c:opts=json.loads(c.execute('SELECT options FROM batches WHERE id=?',(n,)).fetchone()[0])
    with pytest.raises(ProviderError,match='submission_unknown'):
        providers(opts)[1].submit(dict(options=opts),f"V{first['id']:06d}-v1")
    assert supplier.submits==1 and books(n)==(0,150)


def test_rk_download_503_retries_original_content_and_exports(options,supplier):
    pictures();opts=rk_options(options);opts.update(resolution='480p')
    n=service.create_batch(1,opts,15,'1.50',1);worker.tick();v=rows()[0]
    supplier.states[v['provider_id']]='completed';supplier.download_fail=True
    for _ in range(4):advance()
    assert rows()[0]['state']=='failed' and rows()[0]['failure_kind']=='result'
    mock=MockVideo();pid=mock.submit(dict(options=dict(options,duration=5,resolution='480p'),attempts=0),'rk-media')
    file=DATA/'rk-media.mp4';mock.download(pid,file);supplier.media=file.read_bytes();supplier.download_fail=False
    service.retry(v['id'],1);worker.recover();advance()
    final=rows()[0]
    assert final['state']=='needs_review' and final['provider_id']==v['provider_id'] and supplier.submits==1
    validate_media(controlled(final['path']),5,'9:16','480p',native_resolution=True)
    assert books(n)==(0,150) and final['fee_status']=='needs_reconciliation'
    assert service.export_batch(n,True).is_file()


def test_rk_terminal_failure_releases_slot_keeps_fee_and_new_generation_is_explicit(options,supplier):
    pictures();n=service.create_batch(1,rk_options(options),15,'1.50',2);worker.tick();old=rows()[0]
    supplier.states[old['provider_id']]='failed';advance()
    assert rows()[0]['failure_kind']=='generation_terminal' and rows()[0]['provider_id']==old['provider_id']
    assert rows()[1]['provider_id'] and supplier.submits==2 and books(n)==(0,300)
    with pytest.raises(ValueError):service.retry(old['id'],1)
    service.regenerate(old['id'],1);assert books(n)==(0,450)
    supplier.states[rows()[1]['provider_id']]='failed';worker.recover();advance()
    assert supplier.submits==3 and supplier.order_keys[0]!=supplier.order_keys[2]
    with db() as c:assert json.loads(c.execute('SELECT record FROM archives WHERE video_id=?',(old['id'],)).fetchone()[0])['provider_id']==old['provider_id']


def test_rk_download_honors_retry_after(options,supplier,monkeypatch,tmp_path):
    pictures();n=service.create_batch(1,rk_options(options),15,'1.50',1)
    with db() as c:opts=json.loads(c.execute('SELECT options FROM batches WHERE id=?',(n,)).fetchone()[0])
    adapter=providers(opts)[1]
    monkeypatch.setattr(adapter,'client',lambda:httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(503,headers={'Retry-After':'30'}))))
    with pytest.raises(ProviderError) as error:adapter.download('rk_original',tmp_path/'result.mp4')
    assert error.value.retry_after==30 and error.value.transient and supplier.submits==0


def test_rk_native_grid_still_checks_true_quality_audio_and_aspect(monkeypatch,tmp_path):
    from types import SimpleNamespace
    info=dict(format={'duration':'5.1'},streams=[{'codec_type':'video','width':480,'height':864},{'codec_type':'audio'}])
    monkeypatch.setattr('app.adapters.subprocess.run',lambda *a,**k:SimpleNamespace(stdout=json.dumps(info)))
    file=tmp_path/'fixture.mp4'
    validate_media(file,5,'9:16','480p',native_resolution=True)
    with pytest.raises(ProviderError):validate_media(file,5,'9:16','480p')
    with pytest.raises(ProviderError):validate_media(file,5,'9:16','1080p',native_resolution=True)
    info['streams'][0]['width']=864;info['streams'][0]['height']=480
    with pytest.raises(ProviderError):validate_media(file,5,'9:16','480p',native_resolution=True)
    info['streams']=[{'codec_type':'video','width':480,'height':864}]
    with pytest.raises(ProviderError):validate_media(file,5,'9:16','480p',native_resolution=True)
