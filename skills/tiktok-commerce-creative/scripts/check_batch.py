"""Shortlist creative collisions for editorial review. No score or automatic rejection."""
import argparse
import json
import re
from collections import defaultdict
from itertools import combinations
from pathlib import Path


def norm(value):
    return re.sub(r'[\W_]+', '', value.casefold())


def review(rows, count=None):
    if not isinstance(rows, list) or not rows:
        raise ValueError('Expected a nonempty JSON array')
    ids, exact, pairs = set(), [], []
    content = ('event', 'product', 'payoff')
    form = ('opening', 'acting', 'camera', 'sound', 'medium')
    buckets = defaultdict(list)
    for r in rows:
        for k in ('id', 'mode', 'group') + content + form:
            if not isinstance(r.get(k), str) or not norm(r[k]):
                raise ValueError(f'Missing {k} in {r.get("id")}')
        if r['id'] in ids:
            raise ValueError('Repeated id: ' + r['id'])
        ids.add(r['id'])
        if r['mode'] not in ('explore', 'style', 'variant', 'test'):
            raise ValueError('Unknown mode')
        if r['mode'] != 'test':
            for k in form:
                buckets[(r['mode'], k, norm(r[k]))].append(r['id'])
    drift = []
    for a,b in combinations(rows, 2):
        if a['group'] == b['group'] and a['mode'] == b['mode'] == 'test':
            if a.get('allow', []) != b.get('allow', []):
                raise ValueError('Inconsistent allowed fields')
            allow = a.get('allow', [])
            if not isinstance(allow,list) or set(allow) - set(content+form):
                raise ValueError('Unknown allowed field')
            diff = [k for k in content+form if k not in allow and a[k] != b[k]]
            if diff:
                drift.append([a['id'], b['id'], diff])
            continue
        same = [k for k in content + form if norm(a[k]) == norm(b[k])]
        record = [a['id'], b['id'], same]
        if all(k in same for k in content):
            exact.append(record)
        elif 'event' in same or ('payoff' in same and 'product' in same) or all(k in same for k in form):
            pairs.append(record)
    return dict(count=len(rows), count_matches=None if count is None else count == len(rows),
                test_drift=drift, same_story=exact, inspect=pairs,
                repetitions=[[*key, group] for key,group in buckets.items() if len(group)>1])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--count', type=int)
    args = parser.parse_args()
    result = review(json.loads(args.file.read_text(encoding='utf-8-sig')), args.count)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result['count_matches'] is False:
        raise SystemExit(1)
