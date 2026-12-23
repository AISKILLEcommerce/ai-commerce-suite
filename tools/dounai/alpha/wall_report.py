"""Read-only collector for the existing Alpha 2 endurance run."""
import json,sys,datetime,hashlib
from pathlib import Path
root=Path(__file__).resolve().parents[1];work=root.parents[1]/'work'
status=json.loads((work/'wall24-status.json').read_bytes())
path=Path(status['path'])
if path.resolve()!=work/'alpha-runs/a2-5936baaacb6c47eb9ea27822322bb8cf':raise ValueError('unexpected run')
samples=(path/'samples.jsonl').read_bytes()
points=[json.loads(x) for x in samples.splitlines()]
if not points or len(points)!=status['cycle']:raise ValueError('status/log divergence')
done=status['complete'] and status['elapsed']>=86400 and len(points)==288
clean=all(x['pid']==status['pid'] and x['cycle']==i and x['processed']==i and not x['duplicate'] and not x['excess'] and
          sum(x[k] for k in ['failed','paused','unknown','success'])==i for i,x in enumerate(points,1))
intervals=[round(b['elapsed']-a['elapsed'],3) for a,b in zip(points,points[1:])]
result=dict(status=status,count=len(points),complete=done,consistent=clean,passed=bool(done and clean),
            max_gap=max(intervals,default=None),min_gap=min(intervals,default=None),
            peak={k:max(x[k] for x in points) for k in ['rss','handles','db_bytes']},
            sha256=hashlib.sha256(samples).hexdigest(),collected=datetime.datetime.now().astimezone().isoformat())
if '--final' in sys.argv:
    if not done:raise RuntimeError('未满真实24小时或采样未完成，禁止签收')
    dest=root.parent/'Alpha2-24h'
else:dest=root/'results/a3/wall-progress'
dest.mkdir(parents=True,exist_ok=True)
(dest/'samples.jsonl').write_bytes(samples)
(dest/'status.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
state=('通过' if clean else '异常') if done else '运行中，尚未验收'
(dest/'长稳报告.md').write_text(f"""# Alpha 2 真实时间离线长测 · {state}

截至 {result['collected']}，共 {len(points)} / 288 个周期，实际经过 {status['elapsed']:.1f} 秒。仅模拟提交与故障注入，未接入平台。

成功 {status['success']}，失败 {status['failed']}，暂停 {status['paused']}，未知 {status['unknown']}，故障恢复 {status['recoveries']}。重复 {status['duplicate']}，超额 {status['excess']}。最大采样间隔 {result['max_gap']} 秒。峰值工作集 {result['peak']['rss']/1048576:.2f} MiB，峰值句柄 {result['peak']['handles']}。

以原始 samples.jsonl 与 status.json 为准。完成条件包括满 86400 秒、288 个连续周期、进程和状态计数一致、全程零重复和零超额。35 天加速模拟单独统计。
""",encoding='utf8')
print(state,dest)

