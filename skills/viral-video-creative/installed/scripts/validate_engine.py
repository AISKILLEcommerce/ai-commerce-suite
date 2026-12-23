#!/usr/bin/env python3
"""V1.2 evidence, hook, timeline, controlled-variable and hash checks. Not a semantic judge."""
import argparse, hashlib, itertools, json, math, sys
from pathlib import Path
from validate_quality import validate as quality, FINGERPRINT
from creative_library import similarity

def check(root):
    errors=quality(root); warnings=[]
    def require(ok,msg):
        if not ok: errors.append(msg)
    def read(n): return json.loads((root/n).read_text(encoding='utf-8-sig'))
    def text(x): return isinstance(x,str) and bool(x.strip())
    def path(n):
        p=(root/n).resolve()
        if not p.is_relative_to(root) or not p.is_file(): raise ValueError('Missing/invalid batch path: '+str(n))
        return p
    def hashfile(n): return hashlib.sha256(path(n).read_bytes()).hexdigest()
    def unique(rows,key='id'):
        out={}
        for x in rows:
            k=x[key]; require(text(k) and k not in out,'Duplicate/invalid ID '+str(k)); out[k]=x
        return out
    idx=read('creative-index.json'); q=read('quality-review.json'); e=read('engine-review.json'); cat=read('evidence.json'); facts=read('product-facts.json')
    require(q.get('schema_version') in ('1.2','1.3') and e.get('schema_version')==q.get('schema_version'),'Matching engine and quality schemas required')
    mode=e.get('batch_mode'); require(mode in ('exploration','validation') and q.get('batch_mode')==mode,'Batch mode mismatch')
    freedom=e.get('creative_freedom'); require(type(freedom) is int and 1<=freedom<=5,'Invalid freedom')
    for f in ('creative-index.json','quality-review.json','product-facts.json','product-facts.md','evidence.json','all-prompts.txt'):
        require(e.get('bound_files',{}).get(f)==hashfile(f),'Changed or missing bound file '+f)
    ev=unique(cat['evidence']); sources=unique(cat['sources'],'source_id'); ft=unique(facts['facts']); videos=unique(idx['videos']); candidates=unique(q['candidates']); cdetail=unique(e['candidates']); finals=unique(e['finals']); hooks=unique(e['hooks'],'video_id')
    require(set(cdetail)==set(candidates),'Candidate detail coverage mismatch'); require(set(finals)==set(hooks)==set(videos),'Final/hook detail coverage mismatch')
    for sid,s in sources.items():
        require(text(s.get('sha256')) and s['sha256'][:12]==sid,'Source ID mismatch '+sid)
        if not s.get('complete'): warnings.append('Partial source parse '+sid)
    for ident,r in ev.items():
        require(r.get('source_id') in sources and ident.startswith(r.get('source_id','')+':'),'Unknown evidence source '+ident)
        p=Path(r['origin_file']); require(p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==r['file_sha256'],'Evidence missing/changed '+ident)
    def refs(ids,lookup,tag,allow_empty=False):
        ok=isinstance(ids,list) and (allow_empty or bool(ids)) and all(isinstance(x,str) and x in lookup for x in ids) and len(set(ids))==len(ids); require(ok,tag+' invalid references'); return ok
    for f in ft.values(): require(f.get('status') in ('confirmed','unknown','rejected') and text(f.get('claim')) and text(f.get('source')),'Invalid fact '+f['id'])
    confirmed={k:v for k,v in ft.items() if v.get('status')=='confirmed'}
    declared_groups={g['id']:g for g in e.get('experiment_groups',[])}
    seen={}
    for cid,d in cdetail.items():
        fp=d['fingerprint']; require(all(text(fp.get(k)) for k in FINGERPRINT),'Candidate fingerprint '+cid)
        key=tuple(''.join(str(fp.get(k,'')).split()).casefold() for k in FINGERPRINT)
        # Explicitly controlled variants still need differing actual opening/variable expression.
        for prev in seen.get(key,[]):
            g=d.get('variant_group'); other=cdetail[prev]; expr=d.get('variable_expression')
            allowed=mode=='validation' and g in declared_groups and declared_groups[g].get('variable')!='hook' and other.get('variant_group')==g and text(expr) and text(other.get('variable_expression')) and expr!=other.get('variable_expression')
            require(allowed,'Exact duplicate candidate fingerprint '+cid)
        seen.setdefault(key,[]).append(cid)
        require(text(d.get('purchase_motive')) and text(d.get('counterargument')) and text(d.get('transfer_comparison')),'Missing creative reasoning '+cid)
        ids=d.get('evidence_ids'); no_ref=d.get('no_reference_reason'); refs(ids,ev,cid,allow_empty=text(no_ref) and text(e.get('no_reference_authorization')))
        refs(d.get('fact_ids'),confirmed,cid+' confirmed facts',allow_empty=candidates.get(cid,{}).get('decision')=='rejected')
    # Lexical hints only; Codex must compare meaning, no automatic quality inference.
    for a,b in itertools.combinations(cdetail,2):
        sa=' '.join(str(cdetail[a]['fingerprint'].get(k,'')) for k in FINGERPRINT); sb=' '.join(str(cdetail[b]['fingerprint'].get(k,'')) for k in FINGERPRINT)
        score=similarity(sa,sb)
        if score>=.78 and len(warnings)<100: warnings.append(f'Lexical overlap {a}/{b}: {score:.2f}; review meaning')
    groups=unique(e.get('experiment_groups',[])); membership={}
    if mode=='validation':
        require(bool(groups),'Validation needs experiment groups')
        for gid,g in groups.items():
            require(g.get('variable') in ('hook','voiceover','proof','payoff','visual_style') and text(g.get('hypothesis')) and text(g.get('constants')) and text(g.get('metric')),'Invalid group '+gid)
            ids=g.get('video_ids'); refs(ids,videos,gid); require(isinstance(ids,list) and len(ids)>=2,'Group requires at least 2 variants')
            for v in ids:
                require(v not in membership,'Overlapping experiment groups'); membership[v]=gid
        require(set(membership)==set(videos),'Every validation video needs group')
    else: require(not groups,'Exploration cannot use controlled groups')
    for pair in q['pairs']:
        if pair['verdict']=='controlled_variant': require(mode=='validation' and membership.get(pair['a']) is not None and membership.get(pair['a'])==membership.get(pair['b']),'Unauthorized controlled pair')
        elif mode=='validation' and membership.get(pair['a'])==membership.get(pair['b']): require(False,'Within experiment group must be marked controlled_variant')
    expressions={}; group_hooks={}; final_fp={}
    base_finals=unique(q['finals'])
    combined=path('all-prompts.txt').read_text(encoding='utf-8-sig')
    for vid,v in videos.items():
        f=finals[vid]; h=hooks[vid]; prompt=path(v['prompt_path']).read_text(encoding='utf-8-sig'); caption=path(v['caption_path'])
        require(prompt.strip() in combined,'Combined file missing actual prompt '+vid)
        require(f.get('caption_sha256')==hashfile(v['caption_path']),'Caption changed '+vid)
        refs(f.get('fact_ids'),confirmed,vid+' facts'); refs(f.get('evidence_ids'),ev,vid,allow_empty=text(f.get('no_reference_reason')) and text(e.get('no_reference_authorization')))
        require(set(v.get('source_ids',[])).issubset(sources),'Unknown index source '+vid)
        if v.get('source_ids'): require(bool(f.get('evidence_ids')) and set(v['source_ids']).issubset({ev[x]['source_id'] for x in f['evidence_ids'] if x in ev}),'Final lacks source evidence '+vid)
        require(text(f.get('market_review')) and text(f.get('consistency_review')) and text(f.get('retention_risk')),'Missing final review '+vid)
        options=unique(h['options']); chosen=h.get('chosen_id'); require(len(options)>=3 and chosen in options,'Hook Lab requires three options and winner '+vid)
        modern = q.get('schema_version') == '1.3'
        if modern:
            require(all(type(opt.get('passes_hook')) is bool for opt in options.values())
                    and options.get(chosen, {}).get('passes_hook') is True,
                    'Chosen hook did not clear absolute review '+vid)
        events=set()
        for opt in options.values():
            require(all(text(opt.get(k)) for k in ('event','psychology','payoff','tradeoff')),'Incomplete hook option '+vid)
            events.add(''.join(str(opt.get('event','')).split()).casefold())
        require(len(events)==len(options),'Duplicate hook event '+vid); require(text(h.get('reason')),'Missing hook choice reason '+vid)
        require(text(h.get('prompt_excerpt')) and h['prompt_excerpt'] in prompt,'Hook not linked to final text '+vid)
        timeline=f['timeline']; end=0.; require(bool(timeline),'Missing timeline '+vid)
        for seg in timeline:
            start,stop=seg['start'],seg['end']; valid=type(start) in (float,int) and type(stop) in (float,int) and math.isfinite(start) and math.isfinite(stop) and abs(start-end)<=.01 and stop>start
            require(valid,'Noncontiguous/invalid timeline '+vid); end=stop
            require(text(seg.get('excerpt')) and seg['excerpt'] in prompt,'Timeline not linked to final prompt '+vid)
            require(text(seg.get('visual')) and text(seg.get('viewer_value')),'Missing visual/value '+vid)
            if modern and text(seg.get('voiceover')):
                read = seg.get('read_sec')
                pause = seg.get('reserved_sec')
                numeric = all(type(n) in (int,float) and math.isfinite(n) for n in (read,pause))
                require(valid and numeric and read > 0 and pause >= 0 and read+pause <= stop-start+.001
                        and text(seg.get('spoken_form')), 'Voice exceeds window or missing spoken budget '+vid)
            for k in ('voiceover','subtitle','sound'): require(isinstance(seg.get(k),str),'Missing track '+k+' '+vid)
        require(abs(end-v['duration_sec'])<=.01,'Timeline duration mismatch '+vid)
        if mode=='validation':
            require(text(f.get('variable_expression')) and text(f.get('constants_review')),'Missing experiment review '+vid)
            cand=cdetail[base_finals[vid]['candidate_id']]
            if cand.get('variant_group') is not None:
                require(cand.get('variant_group')==membership.get(vid) and cand.get('variable_expression')==f.get('variable_expression'),'Candidate variant mismatch '+vid)
            gid=membership.get(vid)
            if gid in groups and groups[gid]['variable']!='hook' and chosen in options:
                event=options[chosen]['event']; require(gid not in group_hooks or group_hooks[gid]==event,'Non-hook experiment changed chosen hook '+vid); group_hooks[gid]=event
            key=tuple(''.join(base_finals[vid]['fingerprint'][k].split()).casefold() for k in FINGERPRINT)
            for prior in final_fp.get(key,[]):
                require(gid in groups and membership.get(prior)==gid and groups[gid]['variable']!='hook','Uncontrolled duplicate final fingerprint '+vid)
            final_fp.setdefault(key,[]).append(vid)
            k=(gid,f.get('variable_expression')); require(k not in expressions,'Repeated experiment variable '+vid); expressions[k]=vid
    return errors,warnings

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('batch'); a=p.parse_args()
    try: errors,warnings=check(Path(a.batch).resolve())
    except (ValueError,OSError,TypeError,KeyError,AttributeError,IndexError) as e: errors=[str(e)]; warnings=[]
    print(json.dumps({'passed':not errors,'errors':errors,'warnings':warnings,'scope':'Structural evidence and review linkage only; not semantic or performance verification.'},ensure_ascii=False,indent=2)); return int(bool(errors))
if __name__=='__main__': sys.exit(main())
