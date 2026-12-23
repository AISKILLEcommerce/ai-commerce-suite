# 爆款视频参考与自主创新 Skill V1.3——视觉创意总监与消费者欲望驱动版

## 安装 / 从 V1.1 升级
备份旧版同名目录，将本包 `viral-video-creative` 整体替换到 `<项目>/.agents/skills/`，或 `%USERPROFILE%\.agents\skills\`（原有安装位置优先）。不要并存两个同名 Skill。开启新 Codex 会话调用 `$viral-video-creative`。保留工作区素材、历史输出、解析缓存；解析器版本变化使用新缓存键，旧 V1.0/V1.1 缓存不会被删除，也不自动转换为新证据。旧批次保持原审核记录；重审才采用新格式。库默认存工作区 `data/viral-creative/library.sqlite3`，不放在 Skill 目录，升级时保留。

## 本地依赖（Windows PowerShell）
Python 3.10+（推荐3.11/3.12）；FFmpeg/FFprobe PATH；Pillow 用于宫格。可选 ASR 与 OCR：faster-whisper 及已下载模型、Tesseract 及语言包（德语 deu、英语 eng、简体中文 chi_sim 按需）。依赖安装需要用户许可，解析器本身不联网、不上传、不自动下载模型。
```powershell
winget install --id Gyan.FFmpeg -e
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install Pillow
# 可选 ASR
.\.venv\Scripts\python.exe -m pip install faster-whisper
# 允许下载模型后执行（仅下载权重）
.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"
# 可选安装 Tesseract 后，确认 PATH 及语言包
 tesseract --list-langs
```

## 日常工作（工作区根目录）
将参考 MP4、商品图片、事实、可选真实评论及绩效放入指定目录。把 `assets/task-template.md` 发给 Codex 并填入路径。Codex 负责真实看图、分析、创作、审稿及调用脚本，脚本本身不生成创意。以下是工具调用示例（按实际路径修改）：
```powershell
$S = '.agents/skills/viral-video-creative/scripts'
$P = '.\.venv\Scripts\python.exe'
& $P "$S/analyze_video.py" 'D:\素材\爆款视频' --asr --ocr --ocr-lang deu+eng
# 无本地模型或 OCR 时去掉相应参数；缺失轨道记录在 manifest
# 将实际输出的一个或多个 manifest 路径传给下列命令
& $P "$S/build_evidence.py" '<缓存目录>/manifest.json' --output 'output/viral-creative/B001/evidence.json'
& $P "$S/creative_library.py" search '空间改造 视觉反差' --kind mechanism
& $P "$S/creative_library.py" import 'output/viral-creative/B001/library-assets.json'
& $P "$S/creative_library.py" stats
# 用户提供并确认映射的标准 CSV，不能直接假定任意 GMV Max 导出列匹配
& $P "$S/creative_library.py" import-feedback-csv 'feedback-mapped.csv'
& $P "$S/creative_library.py" feedback 'C-B001-01'
```
输入可为多个文件或直接子文件目录，默认缓存 `.cache/viral-creative`；支持 --output、--force、--opening-step、--step、--scene-threshold、--no-dynamic、--ocr、--ocr-lang、--asr、--language、--model、--device。抽帧为采样非连续观看，实际时间来自解码 PTS 相对容器起点；异常起点需核查。画面差异候选不是语义动作。较长视频会增加资源消耗；本工具针对短视频。OCR/ASR 需人或模型核对；缺失时不伪造。外部原生视频模型（如 Gemini）未内置 API，不自动上传；如用户明确授权可另行接入并核实可用性。

## 审核
工作区输出 `output/viral-creative/<batch-id>/`，结构见 output.md 与 engine-schema.md。新批次执行三个程序，且人工/语义复审通过才能标待人工审核：
```powershell
& $P "$S/validate_batch.py" 'output/viral-creative/B001' --count 5 --duration 15
& $P "$S/validate_quality.py" 'output/viral-creative/B001'
& $P "$S/validate_engine.py" 'output/viral-creative/B001'
& $P -m unittest discover -s '.agents/skills/viral-video-creative/tests' -v
```
程序检查实际文件、证据 ID、时间段、评分、配对、哈希，不独立证明创意好坏或审核真实。相似度为本地词法提示，不是向量语义模型。实验控制项由 Codex 和人工复核。正式聊天成稿与文件共用 scripts/validate_delivery.py <批次目录>，运行时使用 Skill 专属 Python。无程序环境须明确标注仅完成语义审核。旧 V1.1 质量校验保持兼容。

## 生产边界
只输出独立最终提示词、文案及审核资料，人工审核后复制到豆奶工具自由成稿入口。没有自动生成、挂车、发布、广告抓取、生产数据库修改；不假定现有工具的导入 API。GMV Max CSV 需人工列映射，非随机曝光下不能保证因果。库内真实反馈不等于训练模型。开源调研启发的机制为独立实现，没有引入第三方仓库代码；FFmpeg、Pillow、Tesseract、faster-whisper 是外部可选依赖，按各自授权使用。

## 已初始化的 Windows 环境

在素材工作区运行：

```powershell
$skill = "$env:USERPROFILE/.codex/skills/viral-video-creative"
& "$skill/.runtime/venv/Scripts/python.exe" "$skill/scripts/analyze_video.py" "D:\素材\爆款视频" --asr
```

脚本优先查找 Skill 内的 FFmpeg 和本地模型，此运行环境支持离线 CPU 转录。
