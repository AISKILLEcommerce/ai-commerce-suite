#!/usr/bin/env python3
"""Validate V1.1 review records and prompt binding, not actual creative merit."""
import argparse
import hashlib
import itertools
import json
import sys
from pathlib import Path

WEIGHTS = dict(hook=30, purchase=30, visual=15, novelty=15, narrative=5, market=5)
GATES = ('facts','constraints','hook_visible','purchase_visible','mechanism','distinct','feasible_story','rights_safety')
FINGERPRINT = ('opening','tension','progression','proof','payoff')
DEFAULT = dict(candidate_multiplier=3,min_total=80,min_hook=4,min_purchase=4)

def nonempty(x):
    return isinstance(x,str) and bool(x.strip())

def validate(root):
    errors=[]
    def fail(msg): errors.append(msg)
    def read(name): return json.loads((root/name).read_text(encoding='utf-8-sig'))
    index=read('creative-index.json'); review=read('quality-review.json')
    if review.get('schema_version') not in ('1.1','1.2','1.3'): fail('Wrong schema version')
    if review.get('status')!='pending_review': fail('Batch is not pending_review (blocked or missing)')
    policy=review.get('policy',{})
    if not isinstance(policy,dict): raise ValueError('Invalid policy')
    modern = review.get('schema_version') == '1.3'
    weights = dict(retention=30, desire=25, visual=25, conversion=20) if modern else WEIGHTS
    defaults = dict(candidate_multiplier=3, min_total=80) if modern else DEFAULT
    if modern and 'weights' in policy:
        custom = policy['weights']
        if (not isinstance(custom, dict) or set(custom) != set(weights)
                or any(type(v) is not int or v <= 0 for v in custom.values())
                or sum(custom.values()) != 100 or not nonempty(policy.get('weight_reason'))):
            fail('Invalid task weights or missing rationale')
        else:
            weights = custom
    for k,v in defaults.items():
        x=policy.get(k)
        if type(x) is not int or not 1<=x<=(100 if k=='min_total' else 5 if k!='candidate_multiplier' else 100):
            fail('Invalid policy '+k); policy[k]=v
    if any(policy[k]!=v for k,v in defaults.items()) and not nonempty(policy.get('user_override')): fail('Policy override lacks explicit user instruction record')
    def unique_map(items,label):
        if not isinstance(items,list): raise ValueError(label+' must be a list')
        result={}
        for x in items:
            if not isinstance(x,dict) or not nonempty(x.get('id')): fail(label+' invalid ID'); continue
            if x['id'] in result: fail(label+' duplicate ID '+x['id'])
            result[x['id']]=x
        return result
    def fields(x,keys,tag):
        for k in keys:
            if not nonempty(x.get(k)): fail(tag+' missing '+k)
    def assessment(x,tag,required):
        scores=x.get('scores',{}); ev=x.get('evidence',{}); gates=x.get('gates',{})
        if not all(isinstance(z,dict) for z in (scores,ev,gates)): fail(tag+' invalid assessment'); return
        if modern:
            fields(x, ('weakness','novelty_review','execution_risk'), tag)
            if tag.startswith('Candidate '):
                fields(x, ('potential','readiness'), tag)
        valid=all(type(scores.get(k)) is int and 0<=scores[k]<=5 for k in weights)
        if not valid: fail(tag+' invalid scores')
        elif required:
            total=sum(scores[k]*v for k,v in weights.items())/5
            if modern:
                weak = review.get('batch_mode') == 'exploration' and scores['retention'] < 4
            else:
                weak = scores['hook']<policy['min_hook'] or scores['purchase']<policy['min_purchase']
            if total<policy['min_total'] or weak: fail(tag+f' below quality threshold ({total:g})')
        fields(ev,weights,tag+' evidence')
        for k in (GATES + ('language','timing') if modern and tag.startswith('Final ') else GATES):
            g=gates.get(k)
            if not isinstance(g,dict) or type(g.get('pass')) is not bool or not nonempty(g.get('reason')): fail(tag+' invalid gate '+k)
            elif required and not g['pass']: fail(tag+' failed gate '+k)
    videos=unique_map(index['videos'],'video'); candidates=unique_map(review['candidates'],'candidate'); finals=unique_map(review['finals'],'final')
    target=index.get('target_count')
    if type(target) is not int or target<=0: raise ValueError('Invalid target_count')
    if len(videos)!=target: fail('Target count mismatch')
    if len(candidates)<target*policy['candidate_multiplier']: fail('Insufficient candidate pool')
    selected=set()
    for cid,c in candidates.items():
        tag='Candidate '+cid; fields(c,('concept','source_transfer','decision_reason'),tag)
        if c.get('decision') not in ('selected','rejected'): fail(tag+' invalid decision')
        if c.get('decision')=='selected': selected.add(cid)
        assessment(c,tag,cid in selected)
    if set(finals)!=set(videos): fail('Final review IDs do not match index')
    used=set(); fingerprints=set()
    for vid,f in finals.items():
        tag='Final '+vid; cid=f.get('candidate_id')
        if not isinstance(cid,str) or cid not in selected or cid in used: fail(tag+' invalid or reused selected candidate')
        else: used.add(cid)
        assessment(f,tag,True); fields(f,('timing_language_review','history_review'),tag)
        fp=f.get('fingerprint',{})
        if not isinstance(fp,dict): fail(tag+' invalid fingerprint')
        else:
            fields(fp,FINGERPRINT,tag+' fingerprint')
            if all(nonempty(fp.get(k)) for k in FINGERPRINT):
                key=tuple(''.join(fp[k].split()).casefold() for k in FINGERPRINT)
                if key in fingerprints and not (review.get('schema_version') in ('1.2','1.3') and review.get('batch_mode')=='validation'): fail(tag+' exact duplicate fingerprint')
                fingerprints.add(key)
        if vid in videos:
            path=(root/videos[vid]['prompt_path']).resolve()
            if not path.is_relative_to(root) or not path.is_file(): fail(tag+' invalid prompt path')
            elif hashlib.sha256(path.read_bytes()).hexdigest()!=f.get('prompt_sha256'): fail(tag+' prompt changed or hash missing; re-review required')
    if used!=selected: fail('Selected candidate mapping mismatch')
    expected={frozenset(pair) for pair in itertools.combinations(videos,2)}; seen=set()
    for pair in review['pairs']:
        if not isinstance(pair,dict) or not all(nonempty(pair.get(k)) for k in ('a','b','reason')): fail('Invalid pair record'); continue
        key=frozenset((pair['a'],pair['b']))
        if key not in expected or key in seen: fail('Unknown or duplicate pair '+str(sorted(key)))
        seen.add(key)
        if pair.get('verdict')!='distinct':
            if not (review.get('schema_version') in ('1.2','1.3') and review.get('batch_mode')=='validation' and pair.get('verdict')=='controlled_variant'): fail('Unresolved duplicate '+str(sorted(key)))
    if seen!=expected: fail('Incomplete pairwise review')
    return errors

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('batch'); a=p.parse_args()
    try: errors=validate(Path(a.batch).resolve())
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as e: errors=['Invalid review files: '+str(e)]
    print(json.dumps(dict(passed=not errors,errors=errors,scope='Record completeness and threshold/hash checks only; semantic and human review still required.'),ensure_ascii=False,indent=2))
    return int(bool(errors))
if __name__=='__main__': sys.exit(main())
