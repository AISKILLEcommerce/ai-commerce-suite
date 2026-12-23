# 交付与审核

建议输出结构（用户指定格式优先）：
```
<batch>/
  analysis/<source-id>.md
  product-facts.md
  creative-index.json
  prompts/01.txt
  prompts/02.txt
  captions/01.txt
  captions/02.txt
  all-prompts.txt
  review.md
```
`prompts/*.txt` 仅包含实际提交生成模型的完整中文提示词，禁止夹带评分、分析记录和发布文案。`all-prompts.txt` 为同一批次完整提示词按编号合并，不能省略单条独立成稿。`captions/*.txt` 为对应德语发布文案及适量相关标签；禁止编造优惠或价格。分析记录单独存放。

## 单条成稿
可采用下述组织方式，但不强制固定分镜或统一视觉风格：
- 基础生成要求（时长、比例、模型、语言、视频风格）。
- 商品与人物参考约束（使用本条真正需要的事实及素材）。
- 核心创意、开场和发生环境（简洁）。
- 时间段与实际可见的事件、动作、机位、声音、口播/字幕。时间轴覆盖全片；镜头数量由创意决定。
- 结尾回报及适合该视频的购买引导。CTA 并非每条强制口播。
- 针对本条必要的负面约束（避免产品变形、人物变化等）。

## 索引格式
`creative-index.json` UTF-8，形如：
```json
{"batch_id":"example","target_count":1,"videos":[{"id":"01","mode":"机制变体","source_ids":["abc123"],"mechanism":"疑问→反差揭晓","innovation":"新的视觉事件","purchase_reason":"空间装饰","duration_sec":15,"prompt_path":"prompts/01.txt","caption_path":"captions/01.txt","status":"pending_review"}]}
```
真实源 ID、机制、创新点和购买理由必须填写；自主创意允许 source_ids 为空，但须标明没有可用参考。不得写入虚构发布结果。历史记录可另设人工维护的 JSONL，以 batch_id + id 唯一；不自动写入外部数据库。

## review.md
列出素材解析覆盖、无法核实的事实、未完成的检查、数量及分配、事实检查、语义去重结论、提示词/字幕/口播时长检查、模型生成风险和待人工审核状态。执行结构校验后记录其实际结果。结构校验不能验证画面质量、营销效果和语义事实。未经审核不要启动生产。

## V1.3 正式交付协议

保留 V1.2 的索引、证据、配对、候选映射、最终哈希和输出目录。新批次 quality-review.json 与 engine-review.json 同设 schema_version 为字符串 1.3；evidence.json 沿用解析器的证据协议。旧批次维持原版本。

quality-review 含 batch_mode、status、policy、candidates、finals、pairs。policy 默认 candidate_multiplier=3、min_total=80；沿用用户显式覆盖记录 user_override。按任务调整权重时写 policy.weights（四项正整数，合计100）和 weight_reason。候选及最终记录沿用 id、scores、evidence、gates；scores 与 evidence 的键均为 retention/desire/visual/conversion。先写 weakness，再给分，另写 novelty_review、execution_risk。候选单独记 potential、readiness、concept、source_transfer、decision、decision_reason。高潜力有缺口的记录在 decision_reason 中写深化结果。成稿写 candidate_id、fingerprint、timing_language_review、history_review 及实际 prompt_sha256。gates 沿用 facts/constraints/hook_visible/purchase_visible/mechanism/distinct/feasible_story/rights_safety，每项含 pass 和 reason；成稿额外要求 language 和 timing。配对逐对给 a/b/verdict/reason。

engine-review 继承 engine-schema.md 的候选指纹、实验组、证据关联、文件绑定与四轨时间轴。各开场备选增加 passes_hook 布尔值，在 tradeoff 解释绝对判断；只有已通过的开场能选中。所有失败时先返工或标记 blocked。每个有口播的时间段在已有 timeline 上增加 spoken_form（按实际读法展开）、read_sec（朗读秒数或注明估算依据）、reserved_sec（让给音效、停顿等的秒数），分段窗口必须覆盖两者之和，跨镜头口播按实际分配拆段。timing_language_review 说明实读或估读方法。

将最终稿保存到批次目录，再运行 scripts/validate_delivery.py <批次目录>。它依次运行结构、质量、引擎校验并报告各自结果；聊天中的正式提示词直接使用校验过的文件文本。改稿后重新语义审查、绑定哈希、运行校验。仅讨论概念无需建立批次。程序不可运行时说明仅完成语义审核及原因；程序返回失败时应修复或报告阻塞。
