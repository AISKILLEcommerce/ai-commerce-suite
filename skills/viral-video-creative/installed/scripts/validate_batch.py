#!/usr/bin/env python3
"""Validate batch structure, not semantic quality or factual accuracy."""
import argparse, json, re, sys
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('batch'); p.add_argument('--count',type=int); p.add_argument('--duration',type=float); a=p.parse_args(); root=Path(a.batch).resolve(); errors=[]; warnings=[]
    try: data=json.loads((root/'creative-index.json').read_text(encoding='utf-8-sig')); videos=data['videos']; expected=a.count if a.count is not None else data['target_count']; assert isinstance(videos,list) and isinstance(expected,int) and expected>0
    except Exception as e: print('Invalid index:',e); return 1
    if len(videos)!=expected: errors.append(f'Expected {expected}, found {len(videos)}')
    ids=set(); paths=set(); texts=set()
    for v in videos:
        if not isinstance(v,dict): errors.append('Invalid video object'); continue
        id=v.get('id'); tag=str(id)
        if not isinstance(id,str) or not id or id in ids: errors.append(f'Invalid/duplicate id: {tag}')
        else: ids.add(id)
        for key in ('mode','mechanism','innovation','purchase_reason'):
            if not isinstance(v.get(key),str) or not v[key].strip(): errors.append(f'{tag}: missing {key}')
        if not isinstance(v.get('source_ids'),list): errors.append(f'{tag}: invalid source_ids')
        if v.get('status')!='pending_review': errors.append(f'{tag}: status must be pending_review')
        d=v.get('duration_sec')
        if not isinstance(d,(float,int)) or isinstance(d,bool) or d<=0 or (a.duration is not None and d!=a.duration): errors.append(f'{tag}: invalid duration')
        for field in ('prompt_path','caption_path'):
            value=v.get(field)
            if not isinstance(value,str) or not value: errors.append(f'{tag}: missing {field}'); continue
            path=(root/value).resolve()
            if not path.is_relative_to(root) or not path.is_file(): errors.append(f'{tag}: invalid file {value}'); continue
            if path in paths: errors.append(f'{tag}: duplicate path {value}')
            paths.add(path)
            try: content=path.read_text(encoding='utf-8-sig').strip()
            except Exception as e: errors.append(f'{tag}: unreadable {value}: {e}'); continue
            if not content: errors.append(f'{tag}: empty {value}')
            if field=='prompt_path':
                normalized=re.sub(r'\s+','',content).casefold()
                if normalized in texts: errors.append(f'{tag}: exact duplicate prompt')
                texts.add(normalized)
    for name in ('all-prompts.txt','product-facts.md','review.md'):
        if not (root/name).is_file(): errors.append(f'Missing {name}')
    if not (root/'analysis').is_dir(): warnings.append('No analysis directory; verify reference availability')
    print(json.dumps({'passed':not errors,'count':len(videos),'errors':errors,'warnings':warnings,'scope':'Structural validation only; human/semantic review required.'},ensure_ascii=False,indent=2)); return int(bool(errors))
if __name__=='__main__': sys.exit(main())
