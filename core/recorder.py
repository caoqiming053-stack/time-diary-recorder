# -*- coding: utf-8 -*-
"""录音层：默认麦克风纯全录，按一次开始→停止 = 一个任务录音。

长录音安全设计（2026-12-16 加固）：
  - 纯全录不做 VAD，静音也写盘
  - 每 30 秒把已写数据量刷进 wav 头（断电/硬杀后文件仍可读）
  - 单段最长 2 小时：到点自动关旧段开新段继续录（不中断），旧段经 on_split 入队转写
  - 录音期间阻止系统睡眠（SetThreadExecutionState）
  - 停止时正常 close，wav 头完全闭合
"""
import os
import time
import struct
import queue
import wave
import datetime
import threading

import numpy as np
import sounddevice as sd

import config as cfg
from .paths import date_dir

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class Recorder:
    def __init__(self, on_split=None):
        self.on_split = on_split or (lambda path: None)
        self.sr = cfg.SAMPLE_RATE
        self.block = int(self.sr * cfg.BLOCK_MS / 1000)
        self.q = None
        self.running = False
        self.stream = None
        self.lock = threading.Lock()
        self.dev_sr = self.sr
        self.start_ts = None
        self.seg_start_ts = None
        self.wav_path = None
        self.task_name = ""
        self.last_error = ""
        self._thread = None
        self._w = None
        self._last_patch_t = 0.0

    def _sanitize(self, name):
        if not name:
            return ""
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "_")
        return name.strip().strip(".")[:30]

    def _begin_segment(self, task_name):
        now = datetime.datetime.now()
        date = now.strftime("%Y-%m-%d")
        d = date_dir("audio", date)
        safe = self._sanitize(task_name)
        base = now.strftime("%H-%M-%S") + ("_" + safe if safe else "")
        p = os.path.join(d, base + ".wav")
        n = 2
        while os.path.exists(p):
            p = os.path.join(d, "%s_%d.wav" % (base, n))
            n += 1
        w = wave.open(p, "wb")
        w.setnchannels(cfg.CHANNELS)
        w.setsampwidth(2)
        w.setframerate(self.dev_sr)
        self.wav_path = p
        self._w = w
        self.seg_start_ts = time.time()
        self._last_patch_t = self.seg_start_ts
        return p

    def _patch_header(self):
        """把当前文件实际大小写进 wav 头；录音中断也不至于整个文件读不了。"""
        p = self.wav_path
        if not p:
            return
        try:
            self._w._file.flush()
        except Exception:
            pass
        try:
            size = os.path.getsize(p)
            data = max(0, size - 44)
            with open(p, "r+b") as f:
                f.seek(4)
                f.write(struct.pack("<L", (36 + data) & 0xFFFFFFFF))
                f.seek(40)
                f.write(struct.pack("<L", data & 0xFFFFFFFF))
        except Exception:
            pass

    def _set_awake(self, on):
        """录音时阻止系统进入睡眠，停止后恢复。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except Exception:
            pass

    def start(self, task_name=""):
        """开始录音。返回 (ok, wav_path 或错误信息)。"""
        with self.lock:
            if self.running:
                return False, "已在录音中"
            try:
                dev_sr = self.sr
                if cfg.DEVICE is not None:
                    try:
                        dev_sr = int(sd.query_devices(cfg.DEVICE)["default_samplerate"])
                    except Exception:
                        dev_sr = self.sr
                self.dev_sr = dev_sr
                self.block = int(dev_sr * cfg.BLOCK_MS / 1000)
                self.q = queue.Queue()
                self.task_name = (task_name or "").strip()
                self.start_ts = time.time()
                self.last_error = ""
                p = self._begin_segment(self.task_name)

                self.running = True
                self._thread = threading.Thread(target=self._worker, daemon=True, name="recorder")
                self._thread.start()
                stream = sd.InputStream(
                    samplerate=dev_sr, channels=cfg.CHANNELS, dtype="float32",
                    blocksize=self.block, device=cfg.DEVICE, callback=self._cb)
                stream.start()
                self.stream = stream
                self._set_awake(True)
                return True, p
            except Exception as e:
                self.last_error = "打开麦克风失败: %r" % (e,)
                self.running = False
                self._set_awake(False)
                try:
                    if self._w is not None:
                        self._w.close()
                except Exception:
                    pass
                self._w = None
                self.stream = None
                if self.wav_path and os.path.exists(self.wav_path) and os.path.getsize(self.wav_path) <= 44:
                    try:
                        os.remove(self.wav_path)
                    except Exception:
                        pass
                self.wav_path = None
                return False, self.last_error

    def _cb(self, indata, frames, tinfo, status):
        if self.running:
            try:
                x = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                self.q.put_nowait(x)
            except queue.Full:
                pass

    def _worker(self):
        while True:
            try:
                block = self.q.get(timeout=0.2)
            except queue.Empty:
                if not self.running:
                    break
                continue
            if block is None:
                break
            try:
                pcm = (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)
                self._w.writeframes(pcm.tobytes())
            except Exception as e:
                self.last_error = "写盘失败: %r" % (e,)
                continue
            now = time.time()
            if cfg.HEADER_PATCH_SEC and now - self._last_patch_t >= cfg.HEADER_PATCH_SEC:
                self._patch_header()
                self._last_patch_t = now
            if cfg.MAX_RECORD_SEGMENT_SEC and (now - self.seg_start_ts) >= cfg.MAX_RECORD_SEGMENT_SEC:
                old = self.wav_path
                try:
                    self._w.close()
                except Exception:
                    pass
                self._begin_segment(self.task_name)
                try:
                    self.on_split(old)
                except Exception:
                    pass

    def elapsed(self):
        if self.running and self.start_ts:
            return time.time() - self.start_ts
        return 0.0

    def segment_elapsed(self):
        if self.running and self.seg_start_ts:
            return time.time() - self.seg_start_ts
        return 0.0

    def stop(self):
        """停止录音，关闭 wav 并返回最后一段文件路径（失败返回 None）。"""
        if not self.running:
            return None
        self.running = False
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass
        self.stream = None
        try:
            self.q.put(None)
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=5)
        try:
            while True:
                try:
                    block = self.q.get_nowait()
                except queue.Empty:
                    break
                if block is None:
                    continue
                pcm = (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)
                self._w.writeframes(pcm.tobytes())
        except Exception:
            pass
        try:
            if self._w is not None:
                self._w.close()
        except Exception:
            pass
        self._w = None
        p = self.wav_path
        self.wav_path = None
        self.start_ts = None
        self.seg_start_ts = None
        self._set_awake(False)
        return p
