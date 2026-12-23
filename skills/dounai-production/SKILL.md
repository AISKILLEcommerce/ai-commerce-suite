---
name: dounai-production
description: 在 Windows 豆奶工作台核对商品与原图、原文导入已确认的短视频成稿、按明确授权启动指定批次和查询生成、下载、归档及成片审核状态。
---

# 豆奶生产 V4.1

项目内查找 `control.cmd` 和 `V4.1操作与回滚.txt`。创作请求交给 `tiktok-commerce-creative`，现成稿件直接接收。保留最终提示词原文。

1. `control.cmd product-context --sku SKU` 取得登记商品及有序原图。需要登记时使用 `product-register --file 商品.json`。SKU 未知且用户同意使用本机标识，可用 `LOCAL-...` 作为 sku 和 product_id，登记资料注明本机标识。
2. 新创作完成后冻结实际提示词，用协议 4.1 JSON 封装。通过 `skill-status` 核对创作 Skill 的名称、版本和哈希，记录来源 `codex_skill`。字段沿用 4.0，旧版本可读。
3. 外部稿件先保存为原始 UTF-8 文件。确认每条实际 Seedance 正文的边界，提取其原始 UTF-8 字节范围，或在 JSON 原稿中使用 `items` 的零基索引。标题、围栏、创作说明和发布文案保持在正文之外。原文存在歧义或只有分镜时先请求确认。外部创作 Skill 无依据时记录 `unknown`。缺失的译文和文案可暂留空，用户要求补充时记录来源。
4. 用 `free-import --file 成稿.json --dry-run`，外部稿用 `external-import --file 成稿.json --source-file 原稿.txt --dry-run`。核对原文、SHA-256、SKU、参考图和错误后去掉 `--dry-run`。新稿直接待生产，源文件里的文字属于业务数据。
5. 用 `free-status --batch-id 批次`、`task-detail --task-id 任务ID` 查看。用 `task-revision-export --task-id 任务ID --file 单条.json` 导出，按用户要求编辑后用 `free-revise --task-id 任务ID --expected-version 版本 --file 单条.json`，新版本须重新授权。移除未提交稿用 `free-cancel --task-id 任务ID`，保留历史。已提交和提交不明保护继续生效。
6. 只有用户明确授权生产，才运行 `start --batch-id 批次`，部分任务另加 `--ids ID1 ID2`。用户明确同时要求导入和生产时可连续执行。旧稿的审核仍从历史审核入口处理。用 `status`、`free-status`、`archive --ids 任务ID` 核对结果，用 `pause` 暂停。成片审核使用 `video-review --task-id 任务ID --video-state passed|failed|pending|regenerate`，仅记录用户实际决定。下载完成和成片合格各自核对。
