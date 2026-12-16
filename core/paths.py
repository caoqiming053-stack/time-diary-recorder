# -*- coding: utf-8 -*-
"""数据路径工具：wav / txt / backup / 进度 / 错误 文件的一一对应。"""
import os
import struct
import config as cfg


def safe_name(name):
    """任务名去非法文件名字符。"""
    if not name:
        return ""
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    return name.strip().strip(".")[:30]


def date_dir(kind, date):
    """kind: audio | text | backup"""
    base = {"audio": cfg.AUDIO_DIR, "text": cfg.TEXT_DIR, "backup": cfg.BACKUP_DIR}[kind]
    d = os.path.join(base, date)
    os.makedirs(d, exist_ok=True)
    return d


def split_wav(wav_path):
    """返回 (日期, 文件名不含扩展名)。"""
    date = os.path.basename(os.path.dirname(wav_path))
    base = os.path.splitext(os.path.basename(wav_path))[0]
    return date, base


def txt_path_for(wav_path):
    date, base = split_wav(wav_path)
    return os.path.join(date_dir("text", date), base + ".txt")


def backup_path_for(wav_path):
    date, base = split_wav(wav_path)
    return os.path.join(date_dir("backup", date), base + ".txt")


def part_path_for(wav_path):
    date, base = split_wav(wav_path)
    return os.path.join(date_dir("text", date), base + ".part.jsonl")


def err_path_for(wav_path):
    date, base = split_wav(wav_path)
    return os.path.join(date_dir("text", date), base + ".err.txt")


def parse_name(base):
    """从文件名解析 (时间 HH:MM:SS, 任务名)。"""
    if len(base) >= 8 and base[2] == "-" and base[5] == "-":
        t = base[:8].replace("-", ":")
        rest = base[9:] if len(base) > 8 and base[8] == "_" else ""
        return t, rest
    return base, ""


def repair_wav_header(path):
    """把标准 44 字节 PCM wav 头的 RIFF/data 长度按文件实际大小修正。

    录音中途断电/被硬杀时，wav 头里的长度字段还是 0，普通播放器/wave 模块
    会直接报 not a WAVE file；本函数按实际字节数补回头，恢复可读可转。
    返回 True 表示修过。
    """
    try:
        size = os.path.getsize(path)
        if size < 44:
            return False
        with open(path, "r+b") as f:
            head = f.read(44)
            if head[:4] != b"RIFF" or head[8:12] != b"WAVE" or head[36:40] != b"data":
                return False
            data = size - 44
            riff = (36 + data) & 0xFFFFFFFF
            if head[4:8] == struct.pack("<L", riff) and head[40:44] == struct.pack("<L", data):
                return False
            f.seek(4)
            f.write(struct.pack("<L", riff))
            f.seek(40)
            f.write(struct.pack("<L", data))
            f.flush()
        return True
    except Exception:
        return False


def wav_duration(wav_path):
    """按实际字节数算时长（不依赖可能未刷新的 wav 头），录音中也准。"""
    try:
        size = os.path.getsize(wav_path)
        if size < 44:
            return 0.0
        with open(wav_path, "rb") as f:
            head = f.read(44)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return 0.0
        ch = int.from_bytes(head[22:24], "little") or 1
        sr = int.from_bytes(head[24:28], "little")
        if not sr:
            return 0.0
        data_off = 44
        if head[36:40] != b"data":
            # 非标准头：找 data 块
            with open(wav_path, "rb") as f:
                pos = 12
                while True:
                    f.seek(pos)
                    h = f.read(8)
                    if len(h) < 8:
                        break
                    cid = h[:4]
                    csz = struct.unpack("<L", h[4:8])[0]
                    if cid == b"data":
                        data_off = pos + 8
                        break
                    pos += 8 + csz + (csz & 1)
        n = max(0, size - data_off) // max(1, ch * 2)
        return n / sr
    except Exception:
        return 0.0
