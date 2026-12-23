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
