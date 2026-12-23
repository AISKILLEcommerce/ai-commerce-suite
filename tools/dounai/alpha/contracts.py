"""Alpha contracts. Deliberately not wired to production entry points."""
from typing import Protocol
import hashlib,json
from pathlib import Path
import plant44
ENTRY=('Plant44','workbench','manual','batch','storyboard','regenerate','direct')
class Executor(Protocol):
    def prepare(self,task:dict)->dict: ...
class Simulation:
    def prepare(self,task):
        if task.get('mode')!='test' or task.get('challenge'):raise PermissionError('manual_required')
        return dict(source=task['source_task_id'],executed=False,state='test_only')
def validate(entry,sku,version,images,boards=(),source='catalog'):
    if entry not in ENTRY or source!='catalog' or sku not in plant44.INDEX:raise ValueError('unverified')
    master=plant44.INDEX[sku]
    if version!=master['version']:raise ValueError('stale')
    prod,block=plant44.profile(sku)
    if len(images)!=len(prod['reference_images']):raise ValueError('missing')
    for file,ref in zip(images,prod['reference_images']):
        if Path(file).resolve()!=Path(ref['path']).resolve() or plant44.sha(file)!=ref['sha256']:raise ValueError('mismatch')
    proofs=prod['reference_images']+[dict(sha256=plant44.sha(f)) for f in boards]
    plant44.verify(sku,prod['product_id'],block+'商品展示',proofs)
    return dict(sku=sku,version=version,hashes=master['hashes'],dimensions={k:v for k,v in master.items() if '_cm' in k},structure_and_restrictions=block,packaging=master.get('packaging'),input_verified=True,output_quality='unchecked')
