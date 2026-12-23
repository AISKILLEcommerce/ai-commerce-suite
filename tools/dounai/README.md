# 豆奶 V5.0 Alpha 2
生产核心加固、调度修复与性能优化。开发分支 alpha/5.0-a2，基于 4a5e209。当前为本机内部离线工程版本。请先看 [验收报告](Alpha2验收.md)、[19 项对照](19项修复对照.md) 和 [下一阶段方案](第四阶段方案.md)。旧版第二阶段报告及第三阶段计划仅供追溯。

## 本机复跑
在本目录启动 PowerShell 7。原项目、第一阶段快照、Alpha 1 工作树均无需改变。脚本会刷新本版 results 中对应日志，标签保留交付时的数据。不要同时执行多次相同测试。

```powershell
pwsh -NoProfile -File .\Alpha.ps1 check
pwsh -NoProfile -File .\Alpha.ps1 build
pwsh -NoProfile -File .\Alpha.ps1 regress
pwsh -NoProfile -File .\Alpha.ps1 special
pwsh -NoProfile -File .\Alpha.ps1 benchmark
pwsh -NoProfile -File .\Alpha.ps1 migrate
pwsh -NoProfile -File .\Alpha.ps1 shadow
pwsh -NoProfile -File .\Alpha.ps1 lineage
pwsh -NoProfile -File .\Alpha.ps1 fast
pwsh -NoProfile -File .\Alpha.ps1 all
```

- check 重验快照、测试结果及既有视频备份和恢复副本哈希，不复制视频。build 只编译 DLL。regress 使用临时测试目录。special 包括原专项、模拟事实、凭证和新增故障注入。benchmark 全量 27 轮，summary 汇总。all 不包含 wall24。
- 24 小时任务已启动，不要重复启动。查看当前进度可运行下方命令。独立重跑才使用 pwsh -NoProfile -File .\Alpha.ps1 wall24，需让进程连续运行。进度以最近一次检查点为准，进程退出或机器休眠不能视为完整持续运行。不要把旧状态文件当作本次结果。
```powershell
$state = Get-Content ..\..\work\wall24-status.json -Raw | ConvertFrom-Json
$state
Get-Content (Join-Path $state.path samples.jsonl) -Tail 5
Get-Process -Id $state.pid -ErrorAction SilentlyContinue
```
- 迁移前先运行 migrate 生成隔离的四库副本，再运行 shadow 在副本中演练本次扩展和回退。恢复初始四库使用 pwsh -NoProfile -File .\Alpha.ps1 restore c73f8065b92f4e09bc4ea0f7f1f2eae3；编号取自 results/migration.json。只写新目录。本次扩展迁移工具还会按 results/shadow.json 指示生成独立 pre-a2 备份、恢复库，放在 work/alpha-runs 下。不要把影子库接到活动应用。历史授权保留不代表新授权。
- 本机私有依赖位于本会话 work，可通过 ALPHA_WORK 定位。Python 3.12、Pillow、FFmpeg、.NET Framework 编译器，work/runtime 含 Playwright、psutil、httpx、tzdata；work/deps 含 pytest 和 pytest-asyncio。work/browsers 是测试 Chromium。work/alpha-fixtures、fixture-hashes.json、baseline、assets、assets.sha256、alpha-vault 及父目录快照.sha256 均是本机资源。仅复制 Git 仓库不包含全部测试依赖。
- 禁止直接启用 legacy-disabled、Update44 或历史安装器。数据库、路径、证据和本地 Git 历史需内部保管。无公开远端，未向外发送业务数据。

