# -*- coding: utf-8 -*-
"""转写层：本地 SenseVoice ONNX（sherpa-onnx），30秒分块、静音块跳过、
逐块回调（调用方即时落盘 → 中断可续转）。全离线，不用大模型、不联网。

v3.1 加固：自解析 PCM wav 头，不依赖 RIFF/data 长度字段 ——
录音中途断电/被硬杀留下的"未闭合 wav"也能照常读出音频转文字。
"""
import os
import math
import struct
import threading

import numpy as np

import config as cfg


def speech_ratio(x, frame=400):
    """能量法语音占比：帧RMS超过 max(0.005, 均值25%) 视为有声帧。"""
    if len(x) < frame * 4:
        return 0.0
    fr = x[:len(x) // frame * frame].reshape(-1, frame)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    if rms.mean() <= 1e-5:
        return 0.0
    return float((rms > max(0.005, rms.mean() * 0.25)).mean())


def _open_pcm_info(wav_path):
    """解析 16bit PCM wav 头，返回 (sr, ch, sw, data_off, total_frames)。

    不依赖 RIFF/data 长度（未闭合文件里可能是 0）；按文件实际字节数兜底。
    """
    size = os.path.getsize(wav_path)
    if size < 44:
        raise RuntimeError("wav 文件太小")
    with open(wav_path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise RuntimeError("不是有效 WAV 文件")
        pos = 12
        sr = ch = sw = None
        data_off = None
        data_size = 0
        while pos + 8 <= size:
            f.seek(pos)
            h = f.read(8)
            if len(h) < 8:
                break
            cid = h[:4]
            csz = struct.unpack("<L", h[4:8])[0]
            if cid == b"fmt ":
                fmt = f.read(16)
                if len(fmt) < 16:
                    break
                audio_fmt, ch, sr, _, _, bits = struct.unpack("<HHLLHH", fmt)
                if audio_fmt != 1:
                    raise RuntimeError("只支持 PCM wav (format=%d)" % audio_fmt)
                sw = bits // 8
            elif cid == b"data":
                data_off = pos + 8
                data_size = csz
                break
            pos += 8 + csz + (csz & 1)
        if sr is None or ch is None or data_off is None:
            raise RuntimeError("wav 缺少 fmt/data 块")
        if sw != 2:
            raise RuntimeError("仅支持16bit wav，当前位宽=%s bit" % (sw * 8 if sw else sw))
        bpf = ch * sw
        real_bytes = max(0, size - data_off)
        total_frames = max(data_size, real_bytes) // bpf
        return sr, ch, sw, data_off, total_frames


def _to_16k(x, sr):
    if sr == 16000 or len(x) == 0:
        return x
    n_out = int(len(x) * 16000 / sr)
    if n_out <= 0:
        return np.zeros(0, dtype=np.float32)
    idx = np.linspace(0, len(x) - 1, n_out)
    return np.interp(idx, np.arange(len(x)), x).astype(np.float32)


def _clean(text):
    text = (text or "").strip()
    return text.encode("utf-8", "ignore").decode("utf-8", "ignore")


class Transcriber:
    def __init__(self):
        import sherpa_onnx
        if not os.path.exists(cfg.MODEL) or not os.path.exists(cfg.TOKENS):
            raise RuntimeError("模型缺失: %s / %s" % (cfg.MODEL, cfg.TOKENS))
        self.model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=cfg.MODEL, tokens=cfg.TOKENS,
            language=cfg.LANGUAGE, use_itn=True, num_threads=cfg.NUM_THREADS)
        self.lock = threading.Lock()

    def _decode(self, x):
        with self.lock:
            s = self.model.create_stream()
            s.accept_waveform(16000, x)
            self.model.decode_stream(s)
            return _clean(s.result.text)

    def transcribe(self, wav_path, done=None, on_start=None, on_block=None):
        """按 30 秒分块、边读边转（内存友好）。

        done: {块序号: 文字}，已转好的块（断点续转）；空串表示该块静音
        on_start(total_blocks)
        on_block(idx, total, text, is_speech)
        返回 {text, chunks, skipped, duration, total_blocks}
        """
        done = done or {}
        sr, ch, sw, data_off, n = _open_pcm_info(wav_path)
        src_chunk = int(sr * cfg.TRANSCRIBE_CHUNK_SEC)
        total = int(math.ceil(n / src_chunk)) if src_chunk else 0
        if on_start:
            on_start(total)
        parts = []
        speech = 0
        skipped = 0
        bpf = ch * sw
        step_bytes = src_chunk * bpf
        with open(wav_path, "rb") as f:
            f.seek(data_off)
            for idx in range(total):
                raw = f.read(step_bytes)
                if not raw:
                    break
                raw = raw[:len(raw) // bpf * bpf]
                if not raw:
                    break
                if idx in done:
                    t = done[idx] or ""
                    if t:
                        parts.append(t)
                        speech += 1
                    else:
                        skipped += 1
                    continue
                x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if ch > 1:
                    x = x.reshape(-1, ch).mean(axis=1)
                x = _to_16k(x, sr)
                ratio = speech_ratio(x)
                if ratio < cfg.SILENCE_RATIO_MIN:
                    skipped += 1
                    if on_block:
                        on_block(idx, total, "", False)
                    continue
                speech += 1
                t = self._decode(x)
                if t:
                    parts.append(t)
                if on_block:
                    on_block(idx, total, t, True)
        return {"text": "".join(parts), "chunks": speech, "skipped": skipped,
                "duration": (n / sr if sr else 0.0), "total_blocks": total}
