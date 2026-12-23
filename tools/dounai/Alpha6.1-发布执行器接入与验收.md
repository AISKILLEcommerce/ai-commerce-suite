# 豆奶 V5.0 Alpha 6.1 开发检查点

以 `v5.0-alpha.6` 的 `0660177` 为基础，在 `alpha/5.0-a6.1` 开发。正式 V4.4 继续保持 `submission_paused=true`。本轮真实生成、上传、商品挂载、预约及真实发布均为零。此前 316 个已发布文件和 37 个待确认文件全部命中阻断，353 条音频索引和发布事实检查点仍有效。

## 后台执行模式

| 模式 | 当前业务链路 | 正式启用状态 |
| --- | --- | --- |
| offline | 隔离台账中的模拟领取、素材占用、预约和结果登记 | 仅用于离线验收 |
| assisted | 继续使用经过明确授权的人工发布包，实际预约或作品回执由用户提供并按原任务、主体和变体核对 | 软件不自动发送平台请求 |
| direct_post | 普通视频执行器可由受信运行环境接入统一状态机，分别持久化初始化意图、上传意图及平台回执 | 当前内部自管用途不适用，桌面和命令行部署不提供启用开关 |
| shop | 经过许可的 HTTPS 签名网关可接入领取、账号/商品权限、上传、预检、正式提交、结果查询及永久登记 | 当前没有获准网关及凭据。隔离夹具已跑过完整状态链路 |
| web | 受信运行环境的网页接口分支仅接受经验证的明确平台许可，原生预约另需许可和回执 | 当前无许可或正式网页执行器，保持关闭 |

普通 Direct Post 的官方指南排除仅服务自管账号的上传工具。 [TikTok Content Sharing Guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines)

Shop 官方文档提供创作者授权、视频上传、预检、商品锚点、发布及状态查询。文档出现这些接口并不能证明本账号在德国市场可用。当前缺少应用适用资格、店铺和创作者授权、对应操作权限、120 指定变体的挂载凭证和可用签名网关。未核实 Shop 或 Direct Post 的适用平台原生预约接口。获准的本地定时提交独立设置为 `local_timer`，后台到时提交普通立即发布请求，不发送预约字段。 [TikTok Shop Partner Center](https://partner.tiktokshop.com/docv2/page/ng0l9170) · [创作者授权指南](https://partner.tiktokshop.com/docv2/page/creator-authorization-guide) · [Direct Post 接口](https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post)

白号 128 的账号主体和旧草稿仍待核，橱窗号 120 的主体和实际商品权限仍待核。本阶段没有打开真实发布页面，也没有对这两个账号做上传测试。待收到两条未发布的新片及明确的素材、账号、范围和发布授权，再进行真实联调。

## 正式 Shop 网关接入条件

`DOUNAI_SHOP_GATEWAY_CONFIG` 指向由运营方独立核验并维护的 JSON 配置。仅允许配置 `shop`。配置提供经过许可的 HTTPS `url`、令牌环境变量名 `token_env` 及 `permission`。许可需明确 `mode=shop`、`market=DE`、有效期、平台主体 ID、店铺、授权证据标识、店铺和创作者均已授权，以及 `upload`、`precheck`、`post`、`status` 对应操作与允许的提交方式。软件不从桌面输入推断平台许可。

该地址应为获准持有 TikTok Shop 签名凭据的独立服务。客户端定义 `identity`、`product-permission`、`upload`、`precheck`、`precheck-status`、`post`、`status` 的 JSON 交互，上传传 MP4 数据。生产签名和令牌交换由该服务承担。本次未部署该服务，也未凭协议夹具认定德国站正式接口通过。任务授权还需绑定具体源文件哈希、计划版本、账号主体、平台授权证据、披露选项与可见范围。

## 后台监控与环境

- 在目录监控页添加目录，设置扫描间隔、文件静置时长、默认元数据和可选 CSV 或 XLSX。视频 `example.mp4` 的同目录覆盖文件为 `example.mp4.json`。
- 扫描由独立进程执行并持久化目录、文件版本与处理结果。检测视频及元数据是否稳定。缺少 SKU、商品版本、市场、来源或账号类型时记录待补资料。已自动登记的素材进入待质检，仍须确认来源、发布历史和素材权利才能参加发布排期。
- `Start-Alpha6.cmd`、`Stop-Alpha6.cmd` 和 Windows 服务脚本优先使用 `ALPHA_PYTHON`，其次是项目 `.venv` 或系统 Python。桌面仍用 Tkinter。建议安装含 Tcl/Tk 的 Python 3.12+，再执行 `python -m pip install -r requirements-alpha6.txt`。
- `python release_doctor.py --db <台账>` 核验依赖、FFmpeg/FFprobe、目录、SQLite 与防重检查点和后台心跳。`--headless` 用于不带 Tk 的后台部署。媒体工具可配置 `DOUNAI_MEDIA_TOOLS`。
- 用独立下载的 CPython 3.12.10 运行 Windows 临时计划任务。未打开豆奶桌面时，服务读取合成 MP4 与 CSV，登记一条待质检素材并按请求正常停止。另通过子进程终止并重启验证目录配置和已观察文件状态持续有效。测试期间未关闭用户的 Codex 客户端，独立性证据来自 Windows 计划任务实际拉起的非 Codex Python 进程和持久化心跳。

## 验收清单

| 项目 | 结果 |
| --- | --- |
| V4.4 全量回归 | 337 项通过 |
| Alpha 6.1 全量发现 | 337 项通过，大部分与 V4.4 同名 |
| V5 独立、发布专项与 Alpha 6.1 用例 | 沿用原套件并加入 9 项 Alpha 6.1 专项，详见最终日志 |
| V5 运营回归 | 32 项通过 |
| 模式隔离与平台许可 | 模拟仅走模拟执行器，人工任务不被后台计作自动发布，未配置适配器不可领取，模拟和正式回执不能混用 |
| 正式执行架构 | Shop 夹具走通预检、发布和作品核对，夹具回执独立分类。预检后撤销授权会阻止正式提交 |
| 预约与未知保护 | 原生预约夹具只提交一次。上传超时持久化未知状态，素材占用仍有效 |
| 独立目录监控 | CSV、Excel、同名元数据、桌面未打开、进程重启恢复均已验证，未自动授权待质检素材 |
| 防重与生产保护 | 353 个历史或隔离文件全部拦截。正式 V4.4 仍为 `submission_paused=true` |

源码包不含真实账号凭据、正式数据库或历史视频。实际结果和自动化证据按已审批渠道、人工回填、离线模拟和协议夹具分别记账。

