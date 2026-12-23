#!/usr/bin/env python3
"""Collect actual parser evidence indexes into a batch catalog; no interpretation."""
import argparse, hashlib, json, sys
from pathlib import Path

def build(manifests):
    sources=[]; evidence=[]; seen=set()
    for path in manifests:
        p=Path(path).resolve(); m=json.loads(p.read_text(encoding='utf-8-sig')); base=p.parent
        idx=json.loads((base/m['evidence_file']).read_text(encoding='utf-8-sig'))
        if idx['sha256']!=m['sha256'] or idx['source_id']!=m['source_id']: raise ValueError('Evidence index source mismatch')
        if any(s['source_id']==m['source_id'] for s in sources): raise ValueError('Use one parse per source')
        sources.append({'source_id':m['source_id'],'sha256':m['sha256'],'duration_sec':m['duration_sec'],'manifest':str(p),'complete':m['complete'],'notes':m['notes']})
        for e in idx['evidence']:
            path=(base/e['file']).resolve()
            if not path.is_relative_to(base) or not path.is_file() or e['id'] in seen: raise ValueError('Invalid evidence '+e['id'])
            seen.add(e['id']); evidence.append(dict(e,source_id=m['source_id'],origin_file=str(path),file_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    return {'schema_version':'1.2','sources':sources,'evidence':evidence}

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('manifests',nargs='+'); p.add_argument('--output',required=True); a=p.parse_args()
    try:
        out=Path(a.output); out.parent.mkdir(parents=True,exist_ok=True); out.write_text(json.dumps(build(a.manifests),ensure_ascii=False,indent=2),encoding='utf-8'); return 0
    except (OSError,ValueError,KeyError,TypeError) as e: print(str(e),file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
