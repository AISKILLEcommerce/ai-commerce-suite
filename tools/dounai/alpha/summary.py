from paths import *
import math,statistics
groups={}
for row in (OUT/'bench.jsonl').read_text().splitlines():
    r=json.loads(row)
    groups.setdefault((r['accounts'],r['candidates']),[]).append(r)
result={}
for (n,k),runs in groups.items():
    seconds=[r['seconds'] for r in runs]
    p95=sorted(seconds)[math.ceil(len(seconds)*.95)-1]
    result[f'{n}/{k}']=dict(n=len(runs),first=seconds[0],warm_p50=statistics.median(seconds[1:]),p50=statistics.median(seconds),p95=p95,maximum=max(seconds),
        connections=runs[0]['connections'],selects=runs[0]['selects'],writes=runs[0]['writes'],transactions=runs[0]['transactions'],
        cpu=[min(r['cpu_core_pct'] for r in runs),max(r['cpu_core_pct'] for r in runs)],peak=max(r['peak_MiB'] for r in runs),
        errors=sum(sum(r[x] for x in ('excess','wrong','duplicates','errors','conflicts')) for r in runs))
save(OUT/'summary.json',result)

