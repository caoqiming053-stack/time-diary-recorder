# -*- coding: utf-8 -*-
"""文件转写入口：选本地音频文件 → 用同一个本地 SenseVoice 引擎转成 txt。

与「任务录音」共用同一个 Transcriber（同一把锁串行推理），互不影响录音。
支持：
  - 16bit PCM wav（直接 30 秒分块流式转）
  - mp3 / m4a / flac / ogg / 其它 wav（用 ffmpeg 转成 16k 单声道 wav 再转；需装 ffmpeg）
输出：<输出目录>/<原文件名>.txt（重名自动 _1/_2）；逐块落盘 part 文件，断了可续转；
纯静音/噪声也生成空 txt，状态显示 ○ 无声音。
"""
import os
import re
import json
import queue
import shutil
import tempfile
import threading
import time
import subprocess

import config as cfg


def _find_ffmpeg():
    """找 ffmpeg：环境变量/本机配置 → 项目 tools\\ffmpeg.exe（便携版自带）→ PATH。"""
    cands = []
    if getattr(cfg, "FFMPEG_BIN", ""):
        cands.append(cfg.FFMPEG_BIN)
    base = getattr(cfg, "BASE_DIR", "")
    if base:
        cands.append(os.path.join(base, "tools", "ffmpeg.exe"))
        cands.append(os.path.join(base, "ffmpeg.exe"))
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    for c in cands:
        if c and os.path.exists(c):
            return c
    return ""


class FileJobManager:
    def __init__(self, get_transcriber, log_fn=None):
        self.get_transcriber = get_transcriber
        self.log_fn = log_fn or (lambda s: print(s, flush=True))
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.queued = set()
        self.state = {}      # src -> queued / transcribing / done / empty / failed
        self.result = {}     # src -> {"out": ...} or {"error": ...}
        self.current = None
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="file-transcribe")
            self._thread.start()

    def state_of(self, src):
        with self.lock:
            return self.state.get(src, "")

    def result_of(self, src):
        with self.lock:
            return dict(self.result.get(src, {}))

    def progress(self):
        with self.lock:
            return dict(self.current) if self.current else None

    def enqueue(self, src, out_dir=None):
        src = os.path.abspath(src)
        out_dir = out_dir or cfg.FILE_TEXT_DIR
        with self.lock:
            if src in self.queued:
                return False
            self.queued.add(src)
            self.state[src] = "queued"
            self.result.pop(src, None)
        self.q.put((src, out_dir))
        return True

    @staticmethod
    def _out_path(src, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(src))[0]
        p = os.path.join(out_dir, base + ".txt")
        i = 1
        while os.path.exists(p):
            p = os.path.join(out_dir, "%s_%d.txt" % (base, i))
            i += 1
        return p

    def _prepare_wav(self, src, tmpdir):
        """16bit PCM wav 直接用；其它格式用 ffmpeg 转 16k 单声道 wav。"""
        if src.lower().endswith(".wav"):
            try:
                from .transcriber import _open_pcm_info
                _open_pcm_info(src)
                return src
            except Exception:
                pass  # 非16bit/异常 wav → 尝试 ffmpeg
        ff = _find_ffmpeg()
        if not ff:
            raise RuntimeError("该格式需 ffmpeg（16bit wav 可直接转；mp3/m4a 请安装 ffmpeg 或设 FFMPEG_BIN）")
        out = os.path.join(tmpdir, "in16k.wav")
        cmd = [ff, "-y", "-i", src, "-ar", "16000", "-ac", "1", "-sample_fmt", "s16", out]
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode != 0 or not os.path.exists(out):
            err = p.stderr.decode("utf-8", "ignore")[-200:]
            raise RuntimeError("ffmpeg 转换失败: %s" % err)
        return out

    def _loop(self):
        while True:
            src, out_dir = self.q.get()
            try:
                self._run(src, out_dir)
            except Exception as e:
                with self.lock:
                    self.state[src] = "failed"
                    self.result[src] = {"error": str(e)}
                self.log_fn("[文件转写失败] %s: %r" % (os.path.basename(src), e))
            finally:
                with self.lock:
                    self.queued.discard(src)
                    self.current = None

    def _run(self, src, out_dir):
        if not os.path.exists(src):
            raise RuntimeError("文件不存在: %s" % src)
        with self.lock:
            self.state[src] = "transcribing"
        tr = self.get_transcriber()
        out = self._out_path(src, out_dir)
        part = out + ".part.jsonl"
        done = self._load_part(part)
        tmpdir = tempfile.mkdtemp(prefix="ta31_file_")
        started = time.time()
        self.log_fn("[文件转写开始] %s（续转 %d 块）" % (os.path.basename(src), len(done)))
        try:
            wav = self._prepare_wav(src, tmpdir)
            with self.lock:
                self.current = {"src": src, "done": len(done), "total": 0,
                                "started": started}

            def on_start(total):
                with self.lock:
                    if self.current is not None:
                        self.current["total"] = total

            def on_block(idx, total, text, is_speech):
                with open(part, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"i": idx, "t": text}, ensure_ascii=False) + "\n")
                    f.flush()
                done[idx] = text
                with self.lock:
                    if self.current is not None:
                        self.current["done"] = len(done)
                        self.current["total"] = total

            res = tr.transcribe(wav, done=done, on_start=on_start, on_block=on_block)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        # 噪声/静音幻觉过滤（与录音转写同一规则）
        text = res.get("text", "")
        letters = re.findall(r"[A-Za-z\u4e00-\u9fa5]", text)
        digits = re.findall(r"\d", text)
        if len(letters) < 2 or (len(digits) >= 10 and len(digits) > 3 * len(letters)):
            text = ""

        tmp = out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, out)
        if os.path.exists(part):
            try:
                os.remove(part)
            except Exception:
                pass
        with self.lock:
            self.state[src] = "done" if text else "empty"
            self.result[src] = {"out": out}
        self.log_fn("[文件转写完成] %s 时长%.1fs 字数%d 用时%.1fs → %s" % (
            os.path.basename(src), res.get("duration", 0), len(text),
            time.time() - started, out))

    @staticmethod
    def _load_part(part):
        done = {}
        if os.path.exists(part):
            try:
                with open(part, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            o = json.loads(line)
                            done[int(o["i"])] = o.get("t", "")
                        except Exception:
                            continue
            except Exception:
                pass
        return done
