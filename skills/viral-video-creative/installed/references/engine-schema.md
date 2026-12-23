# V1.2 文件协议（UTF-8 JSON）

在 V1.1 的 creative-index.json、quality-review.json、prompts、captions、product-facts.md、all-prompts.txt、review.md 和 analysis/ 基础上新增。所有 ID 唯一；示例是字段规范，不是可直接伪装成真实评审的内容。先写实际内容再审稿，不编造 evidence IDs、分数、数据或审核。若资料不足，blocked 并说明缺口。本页描述 V1.2 基础字段；V1.3 的版本号、扩展字段及正式交付要求以 output.md 为准。

## evidence.json
由 `build_evidence.py <manifest...> --output <batch>/evidence.json` 生成。使用真实 manifest 的 `evidence_file`，包含 sources[]（source_id、sha256、duration_sec、manifest、complete、notes）与 evidence[]（id、kind、source_id、实际时间或转写区间、origin_file、file_sha256，必要时 text/frame_id）。缓存需保留供验收；迁移机器后按真实新路径重建并重审。完全无参考且用户允许自主创新时可写 `{ "schema_version":"1.2", "sources":[], "evidence":[] }`，并在候选、成稿记录原因及用户授权；有参考但解析缺失不冒称复刻。部分解析要列明缺失轨道和受影响范围。

## product-facts.json
对象 `facts` 数组，每项 `{id, claim, source, status}`，status=confirmed/unknown/rejected。source 是真实商品图文件名/用户资料位置等可核对来源；仅 confirmed 可被成稿引用。建议另记录 SKU、不可变特征、人物参考、购买动机地图、评论来源及不确定性；不要把推断混入 confirmed。同步 product-facts.md 供人审阅。

## quality-review.json
保留 references/output.md 定义的所有字段，schema_version 改为字符串 `1.2`，新增 `batch_mode`。pairs 组内允许 controlled_variant，其他 distinct。旧版校验器仍能验 V1.1；新文件批次必须再运行 validate_engine.py。旧批次不自动补造 V1.2 审核。

## engine-review.json
顶层：schema_version=`1.2`；batch_mode=`exploration`/`validation`；creative_freedom=1..5；no_reference_authorization（无参考时记录用户明确授权）；bound_files（下述哈希）；candidates[]；hooks[]；finals[]；experiment_groups[]（探索模式空）。

- candidates 每个 quality-review.candidates 的 ID 必须有一项 `{id, fingerprint, purchase_motive, counterargument, transfer_comparison, evidence_ids, fact_ids, no_reference_reason}`。fingerprint 的五键 opening/tension/progression/proof/payoff 与基础审核一致，内容具体；拒绝项可无 confirmed facts，入选项必须有。对比至少两种迁移表达和潜在弱化；无证据时仅在明确获准自主创新且说明原因时允许空 evidence_ids。先冻结候选记录再写成稿。程序检查完全重复指纹；非钩子验证实验可保留同一视觉指纹，但候选需注明 variant_group（实验组 ID）和不同的 variable_expression（且与入选成稿一致）；词法相似仅提示；Codex 做语义审查。
- hooks 每条入选视频一项 `{video_id, options:[{id,event,psychology,payoff,tradeoff}], chosen_id, reason, prompt_excerpt}`。至少三种非重复事件，prompt_excerpt 必须逐字出现在最终提示词中；不要伪造时间轴。非钩子验证可共享相同获胜开场与备选。
- finals 每条一项 `{id, caption_sha256, fact_ids, evidence_ids, no_reference_reason, market_review, consistency_review, retention_risk, timeline, variable_expression, constants_review}`。timeline 为从0到目标时长的连续段列表，每项 `{start,end,excerpt,visual,viewer_value,voiceover,subtitle,sound}`，秒为数字，excerpt 为最终提示词中逐字出现的段落或短句；其他轨道可为空字符串（如无口播）。画面和观看价值必须填写。variable_expression、constants_review 在验证模式必需，探索可省略。最终提示词中的实际时间和语言自然度仍需人工/语义核查。final evidence_ids 应覆盖 creative-index 中列出的来源。fact_ids 必须是 confirmed。
- experiment_groups 每组 `{id,variable,hypothesis,constants,metric,video_ids}`；variable=hook/voiceover/proof/payoff/visual_style，video_ids 至少两条，组间不重叠，验证模式全覆盖。同组唯一 variable_expression，记录其余控制项是否一致，未控制的差异须说明且不得声称严格实验。
- bound_files：`creative-index.json`、`quality-review.json`、`product-facts.json`、`product-facts.md`、`evidence.json`、`all-prompts.txt` 每个文件实际 SHA256；单条 prompt SHA 沿用 quality-review，caption SHA 在 finals。最终审稿并写完上述文件后计算，任何绑定文件变更都需重审，不只是刷新哈希。程序校验文件一致性，不证明审核是真实执行的。

## library-assets.json（可选，数组）
每项 id 和 kind 必需，id 建议使用类型+源ID/批次ID+版本。可增加 source_sha256、evidence_catalog_path、market、sku、tags 等字段。机制/钩子关联应真实存在。示例字段：
- mechanism: name, core_event, psychology, payoff, preserve, variables (字符串数组), limitations, evidence_ids (非空字符串数组), verification (`hypothesis` 或 `observed_pattern`)。证据 ID 必须来自实际证据目录，由 Codex核对；数据库程序只校验形状，不验证媒体语义。
- hook: name, event, psychology, payoff, mechanism_ids (数组)。
- comment: text, source, market, observed_at；推荐记录商品、原始链接/文件、评论时间与采集范围。
- creative: batch_id, video_id, fingerprint (对象), mechanism_ids (数组), purchase_reason；实际成稿状态应记录为待审、已生成、已发布等真实状态，非绩效保证。
- performance: creative_id, source, period_start, period_end (ISO 日期), currency (ISO币种), metrics (非负数对象)。支持 impressions, views, views_2s, views_6s, completions, clicks, orders, spend, gmv, avg_watch_sec。不存在的字段不要填0。CSV 使用相同字段，指标作为列。id 相同且内容相同可幂等导入，冲突拒绝；修订使用新 ID 并注明替代关系。数据库不合计重叠记录。
