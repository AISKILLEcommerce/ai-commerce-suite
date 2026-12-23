# 比特浏览器独立自动化与稳定性实验室

Python 3.11+ / FastAPI / Playwright Async / HTTPX / SQLite / CDP。独立运行，不依赖或修改 AI 视频生产系统。AdsPower 仅保留供应商接口，尚未实现，选择后会明确报错。

## 启动

Windows PowerShell：

```powershell
cd <工程目录>
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

首次启动自动创建项目 `.venv` 并安装锁定的直接依赖；需可用的 Python 3.11+。也可手动：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn lab.app:app --host 127.0.0.1 --port 8765 --workers 1
```

本次开发环境使用 Python 3.12.14，完整已验证依赖写入 `requirements.lock.txt`。`run.ps1` 优先使用该完整锁文件。若默认 PyPI 访问不稳定，可传 `-IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple`（本次安装使用该镜像成功）。

打开 http://127.0.0.1:8765 ，服务接口文档 http://127.0.0.1:8765/docs 。通过 CDP 连接现有比特浏览器，不需要下载 Playwright Chromium。仅支持单服务进程，禁止多 workers；同一数据目录不要启动两个实例。SQLite WAL 数据、JSONL 日志、截图位于 `data/`，环境变量 `BBLAB_DATA` 可以指定其他独立目录。Token 保存在本机 SQLite，不回显、不记入日志，请保护该数据目录。

## 接入与工作流

默认地址 `http://127.0.0.1:54345`。在管理页配置 Token（比特浏览器启用鉴权时使用 X-API-KEY）和并发上限。健康检查使用 **POST /health**。环境分页从 0 开始；详情返回时会屏蔽密码、Cookie 等敏感字段。界面可查看 PID、提交启动/关闭/访问/压力任务、暂停/恢复/取消、查看报告和异常截图。

所有操作经过 Provider 边界，BitBrowser 当前封装 `/health`、`/browser/list`、`/browser/detail`、`/browser/open`、`/browser/close`、`/browser/pids`。AdsPower 需实现相同协议并完成契约测试后启用。API 拒绝、网络、超时、协议、CDP、人工验证、进程范围等分开分类。仅标注可重试的基础设施异常可进入有限指数退避，默认压力任务不重试，避免掩盖首次失败。

任务持久化后再排队。并发限制按实际占用的环境数计数；同一环境有独占锁。程序重启时 queued/retrying 继续，running 转 paused，避免盲目重复副作用；人工核对后恢复。有未落盘结果的压力轮次视为结果不确定，禁止恢复该任务，保留报告后新建测试。暂停/取消会释放本任务连接，并对未处于人工验证的测试环境执行关闭清理。

访问任务使用新标签，不导航已有标签。检测可见验证码关键词、密码框、登录 URL、验证码 iframe 后暂停并保留验证标签和截图；人工处理完成后恢复会重新执行该轮检查。此检测为保守启发式，不能保证覆盖所有平台；平台专有检测可扩展 `Session.guard`。不包含验证码识别、绕过安全限制或登录自动化。观察类访问可在 CDP/进程丢失后重新建立连接和标签，不自动重放提交、支付等业务动作。

## 完整真实压力测试

使用独立、空白、无业务数据的环境。若当前账号没有 20 个额外窗口配额，创建会真实失败；不得以重复 ID 凑并发数。创建不会自动删除，创建中途失败会在输出文件保留已创建 ID，便于核对和清理。

```powershell
.\.venv\Scripts\python.exe -m lab.cli create-profiles --count 20 --output profiles.json
```

启用 Token 时，该命令另传 `--token`；避免在共享终端保留密钥历史。管理页将并发上限设为 20，然后提交完整矩阵：

```powershell
.\.venv\Scripts\python.exe -m lab.cli suite --profiles profiles.json --allow-crash --output suite.json
```

矩阵包含：启动关闭 100 次、CDP 连接 100 次、1/3/5/10/20 不同浏览器并发、CDP 传输断开恢复、强制结束指定浏览器 PID 后恢复、86400 秒有效执行稳定性。并发轮次所有浏览器完成连接后通过屏障再执行页面往返，保存屏障事件；不足配额的级别记为 not_executed。故障注入检查 `BBLAB-` 名称、Provider 返回的 PID、进程名以及远程调试参数，仅终止被选中的浏览器主进程。CDP 测试停止真实 Playwright 传输后重新连接，不声称覆盖所有网络故障。长稳测试按轮次重复打开、CDP 接管、页面检查和关闭，累计有效执行时间，不把服务停机或排队时间算入 24 小时。

`suite.json` 只是提交清单，不是通过报告。队列可能持续超过 24 小时；保持本机、比特浏览器和服务运行。每个测试独立查看终态和报告，任何失败轮次使测试失败。暂停的任务必须人工处置。压力测试不设自动“通过”阈值；最终上线验收需审阅全部矩阵结果、故障恢复事件和资源趋势。

```powershell
.\.venv\Scripts\python.exe -m lab.cli export <任务ID> --output report.json
.\.venv\Scripts\python.exe -m pytest -q
```

报告保存真实事件时间戳、启动秒数、每次 CDP 尝试、成功率、单轮时长、系统 CPU/内存、所选浏览器及其子进程 CPU/RSS 和 PID。每 2 秒采样；CPU 首次采样为基线，进程树 CPU 可超过 100%（多核总和），RSS 为进程 RSS 总和可能包含共享页；系统数据包括其他应用。未发生的连接和任务成功率为 null，不伪造为 100%。组件测试使用 MockTransport 检查失败分支，明确不是浏览器真实测试结果。

## 资料

- 用户提供的官方入口：https://doc2.bitbrowser.cn/jiekou.html
- 官方可读接口参考：https://doc.bitbrowser.cn/api-jie-kou-wen-dang/liu-lan-qi-jie-kou
- 实机版本、接口差异、账号窗口配额和环境状态会影响执行，以真实错误和报告为准。
