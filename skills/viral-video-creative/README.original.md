# 爆款视频参考与自主创新 Skill V1.0

适用于 Codex Windows 本地工作区。独立安装，不修改现有豆奶批量视频工具。

## 安装
解压后将整个 `viral-video-creative` 文件夹复制到项目 `.agents/skills/` 下，即 `<项目>/.agents/skills/viral-video-creative/SKILL.md`。如需所有项目共享，可放入 `%USERPROFILE%\.agents\skills\`。开启新 Codex 会话，在项目目录中输入 `$viral-video-creative` 或直接指定调用此 Skill。若未识别，检查文件夹层级、工作区及 Codex 版本。

## 依赖（Windows PowerShell）
Python 3.10+（推荐使用 3.11 或 3.12 虚拟环境，便于可选语音依赖）；FFmpeg / FFprobe 已在 PATH。以下命令按需要执行，已安装则跳过：

```powershell
winget install --id Gyan.FFmpeg -e
# 安装后重新打开终端，确认 ffmpeg -version 与 ffprobe -version 可用
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install Pillow
# 可选语音转录
.\.venv\Scripts\python.exe -m pip install faster-whisper
```

首次安装依赖或下载 ASR 模型需要网络；默认解析脚本不上传素材、不自动下载模型。需要语音识别时，用户允许下载后执行以下命令获取 small 模型权重（仅下载模型，不读取视频）：

```powershell
.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"
```

随后运行解析脚本（工作区根目录，替换实际目录）：

```powershell
.\.venv\Scripts\python.exe .agents/skills/viral-video-creative/scripts/analyze_video.py "D:\素材\爆款视频" --asr
```

输入可为单文件、多文件或目录（仅扫描直接子文件）。默认语言自动识别；可用 `--language de` 等参数指定。无 ASR 时去掉 `--asr`，仍会抽取音频与画面；如缺 Pillow 则只生成原帧。默认缓存 `.cache/viral-creative/`，支持 `--output`、`--force`、`--opening-step`、`--step`、`--scene-threshold`。长视频或高密度抽帧会增加耗时和磁盘使用。抽帧时间为请求定位时间，不是逐帧实测 PTS；自动转场候选需视觉确认。ASR 不是音效分析，画面文字需视觉核对或另行调用 OCR。本包不包含独立 OCR/PySceneDetect 脚本（使用 FFmpeg 场景变化检测与视觉读图代替）。若 Codex 接入模型不能看图，无法完整执行视频创意拆解。

## 使用
把参考 MP4、商品图片、商品资料放在工作区指定目录。复制 `assets/task-template.md` 给 Codex 并填入路径、数量及模式。Codex 应先执行解析，再打开宫格及关键原帧，最后按 Skill 创作。解析脚本只提供证据，不自动产生创意；创作由 Codex 完成。

输出示例 `output/viral-creative/<batch-id>/`。如需结构校验：

```powershell
.\.venv\Scripts\python.exe .agents/skills/viral-video-creative/scripts/validate_batch.py "output/viral-creative/<batch-id>" --count 10 --duration 15
```

输出待人工审核，可复制最终提示词至既有豆奶工具自由成稿入口。未连接生产 API，不自动提交、挂车或发布。批次索引为本 Skill 的内部格式，不保证现有工具可以直接导入 JSON。

## 后续扩展
保留参考解析缓存、批次创意索引和实际发布数据，可以形成创意库。V1.0 不含数据库、自动绩效抓取、跨批次自动检索服务或成片质量评估器；Codex 可读取已归档的历史记录进行人工/语义对比。评分只是创意初筛，不代表爆款概率。
