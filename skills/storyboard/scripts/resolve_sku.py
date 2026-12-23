"""Verify the exact local PlantKit assets before drafting or rendering."""
from pathlib import Path
import json, hashlib, sys
INDEX=json.loads((Path(__file__).resolve().parents[1]/'references'/'plantkit.json').read_text('utf8'))
def resolve(root,sku):
    if sku not in INDEX: raise ValueError('规格未确认，禁止自动替代')
    item=INDEX[sku]
    folder=Path(root).resolve()/sku
    for name,expected in item['hashes'].items():
        f=folder/name
        if hashlib.sha256(f.read_bytes()).hexdigest()!=expected:
            raise ValueError('母版内容改变 '+str(f))
    return dict(sku=sku,version=item['version'],images=[str(folder/n) for n in item['default_inputs']],
                review=str(folder/'03_scale.png'),constraints=(folder/'prompt.txt').read_text('utf8'))
if __name__=='__main__':
    if len(sys.argv)!=3: sys.exit('resolve_sku.py PLANTKIT_ROOT SKU')
    print(json.dumps(resolve(*sys.argv[1:]),ensure_ascii=False,indent=2))
