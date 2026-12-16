# -*- coding: utf-8 -*-
"""时间日记 3.1（time_audit31）— 半自动任务录音机 + 本地转文字。

定位：工作学习记载。按一次开始 → 录工作/学习片段（45分钟也行）→ 按一次停止 →
自动转文字（转写时还能继续录）。桌面软件，全离线。
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
AUDIO_DIR = os.path.join(DATA_DIR, "audio")      # data/audio/<日期>/HH-MM-SS[_任务名].wav
TEXT_DIR = os.path.join(DATA_DIR, "text")        # data/text/<日期>/HH-MM-SS[_任务名].txt
BACKUP_DIR = os.path.join(DATA_DIR, "backup")    # 文字备份（防丢）
EXPORT_DIR = os.path.join(BASE_DIR, "exports")

# 文件转写（选本地音频文件 → txt）默认输出目录
FILE_TEXT_DIR = os.path.join(DATA_DIR, "file_text")
# ffmpeg 路径（转 mp3/m4a/flac 用；可选。留空自动找 PATH / 项目目录）
FFMPEG_BIN = os.environ.get("FFMPEG_BIN", "")

# 录音：默认麦克风，纯全录（不做 VAD，静音也写盘，不丢声音）
SAMPLE_RATE = 16000
CHANNELS = 1
BLOCK_MS = 100
DEVICE = None          # None=系统默认麦克风；录电脑内放可填设备号（如 13 立体声混音）

# 转写：本地 SenseVoice ONNX（离线，不联网、不用大模型）
# 模型默认放项目下 models/sensevoice/，也可用环境变量 SENSEVOICE_DIR 指向已有模型目录
_MODEL_DIR = os.environ.get("SENSEVOICE_DIR") or os.path.join(BASE_DIR, "models", "sensevoice")
MODEL = os.path.join(_MODEL_DIR, "model.int8.onnx")
TOKENS = os.path.join(_MODEL_DIR, "tokens.txt")
LANGUAGE = "zh"
NUM_THREADS = 4
TRANSCRIBE_CHUNK_SEC = 30
SILENCE_RATIO_MIN = 0.03

# 长录音安全设计
MAX_RECORD_SEGMENT_SEC = 5 * 3600   # 单段最长5小时：到点自动切下一段继续录（不中断、不丢），旧段自动入队转写
HEADER_PATCH_SEC = 30               # 每30秒把已写大小刷进 wav 头（断电/硬杀也能读）

# 热键：F9 开始/停止（全局热键；注册失败则窗口内 F9 仍可用）
HOTKEY_F9 = True

# 不自动删除任何文件（先不考虑删除）
AUTO_DELETE = False

# 本机私有覆盖（可选，不进 git）：在 local_config.py 里写 FFMPEG_BIN / DEVICE 等
try:
    from local_config import *  # noqa: F401,F403
except Exception:
    pass
