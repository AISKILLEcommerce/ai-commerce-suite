import base64,io,json,uuid
import pytest
import httpx
from PIL import Image
from test_prompt_quick import quick_ai,picture,session
from test_mili import supplier,selection
from app import worker,service,prompts,auto_text
from app.core import db,DATA,controlled
from app.images import paths
from app.haomao import HaomaoVideo
from app.mili import MiliVideo

def files(count=5):return [('image',(f'ref{i}.png',picture((20,120+i*20,40)),'image/png')) for i in range(count)]

def test_five_images_reach_text_model_and_duplicate_is_one_call(quick_ai):
    c,h=session();identity=uuid.uuid4().hex
    data=dict(name='绿植',request_id=identity)
    for _ in range(2):assert c.post('/prompts/quick',headers=h,data=data,files=files()).status_code==200
    assert len(quick_ai['calls'])==1
    content=json.loads(quick_ai['calls'][0].content)['messages'][1]['content'];assert len(content)==6
    for i,item in enumerate(content[1:]):
        with Image.open(io.BytesIO(base64.b64decode(item['image_url']['url'].split(',',1)[1]))) as image:
            assert abs(image.getpixel((0,0))[1]-(120+i*20))<5
    with db() as conn:
        d=prompts.get_draft(conn,identity);assert len(paths(d['product_json']))==5 and d['product_json']['image']==paths(d['product_json'])[0]

@pytest.mark.parametrize('mode',['six','broken','oversize'])
def test_bad_multi_upload_is_atomic_and_never_calls_ai(quick_ai,mode):
    c,h=session();uploads=files(6 if mode=='six' else 5)
    if mode!='six':uploads[2]=('image',('bad.png',b'bad' if mode=='broken' else b'x'*(5*1024*1024+1),'image/png'))
    before=set((DATA/'images').iterdir())
    r=c.post('/prompts/quick',headers=h,data=dict(name='商品',request_id=uuid.uuid4().hex),files=uploads)
    assert r.status_code==400 and not quick_ai['calls'] and set((DATA/'images').iterdir())==before

def test_product_five_image_upload_and_single_image_compatibility(quick_ai,options):
    c,h=session();old='images/old.png';controlled(old,'images').write_bytes(picture())
    with db(True) as conn:conn.execute('UPDATE products SET image=? WHERE id=1',(old,))
    n=service.create_batch(1,options,2,1,1)
    assert c.post('/products/1/image',headers=h,files=files()).status_code==200
    for i in range(5):assert c.get('/products/1/image?index='+str(i)).status_code==200
    assert c.get('/products/1/image?index=5').status_code==404
    with db() as conn:assert json.loads(conn.execute('SELECT product_json FROM batches WHERE id=?',(n,)).fetchone()[0])['image']==old
    assert controlled(old,'images').exists()

def test_legacy_product_hash_survives_added_empty_column():
    product=dict(id=1,sku='X',facts='绿色',image='images/old.png')
    assert prompts.digest(product)==prompts.digest(dict(product,image_refs='[]'))

def test_h3_five_assets_are_persisted_separately_and_sent(options,supplier,monkeypatch):
    refs=[];uploads=[]
    def transport(req):
        if req.url.host=='haomao.pro':
            if req.url.path.endswith('/uploads'):
                uploads.append(req.content);return httpx.Response(200,json={'id':'file_'+str(len(uploads))})
            fid=req.url.path.rsplit('/',1)[1];return httpx.Response(200,json={'url':'https://media.example/'+fid+'.jpg'})
        return supplier(req)
    monkeypatch.setattr(HaomaoVideo,'client',lambda self:httpx.Client(transport=httpx.MockTransport(transport),follow_redirects=False))
    for i in range(5):
        rel=f'images/h3-multi-{i}.png';controlled(rel,'images').write_bytes(picture((20,120+i*20,40)));refs.append(rel)
    with db(True) as conn:conn.execute('UPDATE products SET image=?,image_refs=? WHERE id=1',(refs[0],json.dumps(refs)))
    n=service.create_batch(1,selection(options),3,1.5,1);worker.tick()
    payload=supplier.payloads[0];assert len(payload['metadata']['content'])==5 and len(uploads)==5
    assert len({x['image_url']['url'] for x in payload['metadata']['content']})==5
    journal=next((DATA/'provider_jobs').glob('*.json'));record=json.loads(journal.read_text())
    assert len(record['reference_assets'])==5 and record['client_id'].startswith('V') and record['provider_id']
    worker.recover();worker.tick();assert supplier.submits==1
