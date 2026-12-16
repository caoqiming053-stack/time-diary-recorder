# 时间日记录音机 3.3（time_audit31）

> 半自动任务录音 + 本地转文字的 Windows 桌面小工具。
> 按一次 F9 开始录一段，再按一次停止 → 自动转成纯文字；转写时还能继续录下一段。
> 3.2 起多一个**文件转写**入口：选任意本地音频文件（可多选）→ 选输出目录 → 转成 txt。
> 3.3 起提供**完整便携版**：整个文件夹复制到 U 盘/新电脑即可用，自带 Python 运行时 + 模型 + ffmpeg。
> **全离线、纯本地、零 API、零大模型**。

不是 24 小时全录黑匣子，是「按一次录一段」的工作学习记载工具：比如工作 45 分钟按一下停止，
得到一个 `wav` + 一份纯文字 `txt`，表格按时间列好，双击看全文。
（45 分钟只是使用场景举例，**不是时长上限**；单次最长 **5 小时一整段**，见下。）

## 能录多久？

- **单次按键最长 5 小时一整段**（`MAX_RECORD_SEGMENT_SEC = 18000`）；超过 5 小时不中断，自动切成下一段继续录，每段独立入队转写。
- 2 小时、3 小时、5 小时都是按一次开始、按一次停止，中间不用管。
- 转写按 30 秒块流式读取，**内存恒定**（不随录音时长增长），逐块落盘、断了可续转；
  实测约 2.2 倍实时（4 核 Celeron N5100），5 小时录音约需 2~2.5 小时后台转写，
  期间可继续录音、继续干别的，表格里会显示转写百分比。
- 体积：16k 单声道 16bit ≈ 115MB/小时；5 小时约 576MB；WAV 4GB 上限约 35 小时，5 小时自动分段已规避。

## 功能

- 桌面窗口（Tkinter，非网页）：两个页签——「任务录音」「文件转写」
- **文件转写入口**：选本地音频文件（可多选）→ 选输出目录 → 后台转成 txt；与录音共用同一引擎
- **F9 全局热键**：任何窗口下都能开始 / 停止录音（`RegisterHotKey`，窗口内 F9 也可用）
- **纯全录**：默认麦克风直接写 16kHz 单声道 WAV，不做 VAD、不判断静音，不丢声音
- **本地转写**：SenseVoice ONNX（sherpa-onnx），纯 CPU 离线，30 秒分块、静音块跳过
- **转写与录音并行**：停止即入后台队列，转写时还能继续录下一段
- **中断可续转**：每块转完立即落盘 `*.part.jsonl`，关软件 / 断电后重开自动续转
- **文字双备份**：原子写 `data/text/` + `data/backup/`，不自动删除
- **长录音安全**：单段 5 小时自动续段；每 30 秒刷新 WAV 头；断电/硬杀后启动自动修复；
  转写流式分块内存恒定；录音期间阻止系统睡眠；单实例锁防止开多个窗口抢 F9
- **表格状态**：`● 录音中` / `待转写` / `转写中 xx%` / `✓ 已转写` / `○ 无声音` / `⚠ 转写失败`
- **任务卡钩子**：`hooks/on_text_ready.py` 留空，可接自己的后处理

## 便携版 / 迁移（复制文件夹即可）

完整便携版的文件夹是自包含的：

```
time_audit31\
├─ 启动录音机.bat            双击启动（优先用 runtime\python）
├─ runtime\python\           自带 Python 3.12 运行时（含 tkinter，约 159MB）
├─ models\sensevoice\        本地模型真实文件（约 229MB，不是联接/快捷方式）
├─ tools\ffmpeg.exe          音频转换工具（约 101MB，mp3/m4a 靠它）
├─ data\                     录音与文字（跟着文件夹一起搬）
├─ main.py / core\ / hooks\  程序
└─ 迁移说明.txt              给用户看的搬迁说明
```

迁移步骤：
1. 退出录音机（录着的先按 F9 停止）。
2. 把**整个 `time_audit31` 文件夹**复制到 U 盘 / 移动硬盘。
3. 到新电脑复制到任意盘任意路径，双击 `启动录音机.bat` 即可使用。

为什么以前迁不走（已在 3.3 修掉）：
- `.venv` 的 `pyvenv.cfg` 写死了原电脑的 Python 路径 → 新电脑打不开 → 改为自带 `runtime\python`；
- `models\sensevoice` 曾是 NTFS 联接指向外部目录，复制时不会带上模型 → 改为文件夹内真实文件；
- `ffmpeg` 曾在外部 `D:\ffbin` → 改为 `tools\ffmpeg.exe`，程序自动查找。

注意：`runtime\`、`models\`、`tools\`、`data\` 都很大且不进 git（见 `.gitignore`），
从 GitHub 只拿到源码时需要按「快速开始」自己装环境；要搬家就直接复制本机完整文件夹。

## 快速开始（Windows）

前置：Python 3.10–3.12（官方安装包自带 tkinter），并安装依赖：

```bash
git clone https://github.com/caoqiming053-stack/time-diary-recorder.git
cd time-diary-recorder

python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

准备本地模型（模型文件不随仓库分发，~239MB）：

1. 下载 SenseVoice ONNX 模型（sherpa-onnx 发布的 SenseVoice 模型包，含 `model.int8.onnx` 与 `tokens.txt`）
2. 放到 `models/sensevoice/` 目录；或设置环境变量 `SENSEVOICE_DIR` 指向已有模型目录

启动：

```bash
.venv\Scripts\python.exe main.py
```
或双击 `启动录音机.bat`（用 `pythonw` 启动，无黑框）。

## 使用

1. 打开软件，任务名**可不填**（填了会进文件名，停止后可改）。
2. 按 **F9**（或大按钮）开始录音。
3. 再按 **F9** 停止 → 生成 `data/audio/<日期>/HH-MM-SS[_任务名].wav`，自动入队转写。
4. 转写中可继续按 F9 录下一段。
5. 表格：日期 / 时间 / 任务名 / 时长 / 状态 / 预览；**双击一行看全文**。
6. 工具栏：查看全文、改任务名、重新转写、刷新、打开音频文件夹。

## 文件转写（选本地音频 → txt）

1. 切到窗口上方「文件转写」页签。
2. 点「选择文件…」：可多选 `wav / mp3 / m4a / flac / ogg`（非 wav 自动调用 ffmpeg 转 16k 单声道）。
3. 「输出位置」默认 `data/file_text/`，可点「选择文件夹…」改到任意目录（比如 E 盘某个文件夹）。
4. 点「开始转写」：逐个后台转写；表格显示 文件 / 状态（排队中 · 转写中 xx% · ✓ 已转写 · ○ 无声音 · ⚠ 失败）/ 输出位置。
5. 双击某行看全文；点「打开输出文件夹」可直接打开结果目录。

- 输出命名：`<原文件名>.txt`；同名已存在自动 `_1`、`_2`，**不覆盖**。
- 与「任务录音」共用同一个本地 SenseVoice 引擎（模型只加载一次），文件转写**不影响正在进行的录音**。
- 大文件同样按 30 秒块流式转写（内存恒定）、逐块落盘 `part.jsonl` 可续转。
- 纯静音/噪声生成空 txt，状态显示 `○ 无声音`。

## 目录

```
time_audit31/
├─ main.py                     入口 + 单实例锁
├─ config.py                   参数（采样率 / 模型路径 / 热键 / 长录音上限）
├─ selftest.py                 自测：录音 / 转写 / 并行 / 续转
├─ selftest_long.py            自测：自动分段 / 断电修复 / 未闭合文件可转
├─ selftest_file.py            自测：文件转写（wav / mp3 / 重名后缀）
├─ 启动录音机.bat              Windows 一键启动（pythonw）
├─ config.py / local_config.py 参数；local_config.py 为本机私有覆盖（可选，不进仓库）
├─ core/
│  ├─ recorder.py              纯全录 + 长录音加固（刷头 / 自动分段 / 防睡眠）
│  ├─ transcriber.py           SenseVoice 分块转写（自解析 PCM 头，可续转）
│  ├─ manager.py               录音转写队列 / 进度 / 原子落盘 / 双备份 / 钩子
│  ├─ file_job.py              文件转写队列（选文件→txt，ffmpeg 兼容 mp3 等）
│  ├─ ui.py                    Tkinter 窗口（两个页签）+ F9 全局热键
│  └─ paths.py                 路径 / 命名 / wav 头修复 / 时长
├─ hooks/on_text_ready.py      转写完成钩子（留空）
├─ models/sensevoice/          SenseVoice ONNX 模型（不提交，自行下载）
├─ data/audio|text|backup/     录音与文字（不提交，仅本地）
└─ exports/                    自测报告（不提交）
```

## 本地转写说明

- 模型：SenseVoice ONNX（`model.int8.onnx` + `tokens.txt`）
- 运行时：`sherpa-onnx`，纯 CPU，全离线，不调外部 API / 大模型
- 每段按 30 秒切块；语音占比 < 3% 的静音块跳过不转
- 实测速度约 **2.2 倍实时**（4 核 Celeron N5100：849 秒音频 → 392 秒），
  45 分钟录音约转 20 分钟，后台运行不耽误录音
- 纯噪声 / 静音段会过滤为 `○ 无声音`，不会写乱码
- 错别字、人名、术语难免，适合给 AI 或自己回看

## 长录音安全设计

| 风险 | 做法 |
|---|---|
| WAV 4GB / 超大文件 | `MAX_RECORD_SEGMENT_SEC = 18000`：单段 5 小时自动切下一段继续录，旧段自动入队转写 |
| 录音中断电 / 硬杀 | 每 30 秒把已写大小刷进 WAV 头；启动时自动修复未闭合头；转写层自解析 PCM 头 |
| 系统自动睡眠断录 | 录音时 `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)`，停止后恢复 |
| 转写积压 | 转写比实时快，队列可跟上；进度/排队状态在表格可见 |
| 开两个窗口抢 F9 | `main.py` 单实例锁（Windows 命名 mutex） |

体积参考：16k 单声道 16bit WAV ≈ **115MB/小时**（≈1.9MB/分钟）。

## 自测

```bash
.venv\Scripts\python.exe selftest.py
.venv\Scripts\python.exe selftest_long.py
.venv\Scripts\python.exe selftest_file.py
```

可选环境变量 `SELFTEST_WAV`：提供一段 ≥60 秒有声音频，自测会截取中间片段做转写验证；
不提供则用本次录音验证完整管线（部分检查标 SKIP）。`selftest_file.py` 额外验证 mp3 经 ffmpeg 转写。

## 参数（config.py）

| 参数 | 默认 | 说明 |
|---|---|---|
| `SAMPLE_RATE` | 16000 | 录音采样率（实际按设备原生采样率写入 WAV） |
| `DEVICE` | None | 默认麦克风；录电脑内放可填设备号 |
| `NUM_THREADS` | 4 | 转写线程数（机器吃力可降为 3） |
| `TRANSCRIBE_CHUNK_SEC` | 30 | 转写分块秒数 |
| `SILENCE_RATIO_MIN` | 0.03 | 跳静音阈值（漏字就调小） |
| `MAX_RECORD_SEGMENT_SEC` | 18000 | 单段最长秒数（5 小时），到点自动续段
| `HEADER_PATCH_SEC` | 30 | 刷新 WAV 头周期 |
| `HOTKEY_F9` | True | 是否启用 F9 全局热键 |
| `FILE_TEXT_DIR` | data/file_text | 文件转写默认输出目录 |
| `FFMPEG_BIN` | 空 | ffmpeg 路径（转 mp3/m4a/flac 用；留空自动找 PATH / 项目目录） |

模型路径：默认 `models/sensevoice/`，可用环境变量 `SENSEVOICE_DIR` 覆盖。
本机私有配置：可新建 `local_config.py`（已被 `.gitignore` 排除）写 `FFMPEG_BIN`、`DEVICE` 等覆盖项。

## 钩子

`hooks/on_text_ready.py` 的 `on_text_ready(wav_path, txt_path, text)` 目前为空函数，
每次转写完成后被调用；可在这里接任务卡 / 台账 / 通知等后处理。

## 限制

- 仅 Windows（全局热键与防睡眠用了 Win32 API；其余逻辑跨平台）
- 输出为纯文字，不做总结；任务卡未内置（只留钩子）
- 模型文件不随仓库分发，需自行下载
- 文件转写：16bit PCM wav 可直接转；mp3/m4a/flac/ogg 需要 ffmpeg（自动调用，或设 `FFMPEG_BIN`）
- 转写速度取决于 CPU；低配机 45 分钟录音约 20 分钟转完
- 暂不支持自动删除（“先不考虑删除”）

## 许可与合规声明

MIT License（见 `LICENSE`）。

本工具仅提供本地录音与语音转文字的技术方法，不包含任何第三方音频、视频、字幕或版权文本；
使用者须遵守所在地法律法规，自行负责录音行为的合法性（包括取得被录音人的同意）；
转写结果仅供个人学习、工作记录使用，不保证逐字准确，不得用于侵权或非法用途。
SenseVoice 模型的版权与许可归其原始发布方所有，本仓库不重新分发模型文件。
