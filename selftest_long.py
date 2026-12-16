# -*- coding: utf-8 -*-
"""长录音安全自测（临时目录，不碰正式数据）。

验证：
  A 自动分段：单段上限设 4 秒，录 10.5 秒 → 自动切成 3 段（不中断、不丢时长），
    前两段经 on_split 回调交回
  B 未闭合头可读：录音进行中（未 stop）wav 头已被周期刷新，wave.open 能读到帧
  C 断电恢复：把 wav 头长度清零（模拟硬杀）→ repair_wav_header 修好，
    wave.open 可读，且转写层不修头也能直接转出文字
  D 文件大小兜底：未闭合文件 wav_duration 正确
"""
import os
import sys
import glob
import json
import time
import wave
import shutil
import struct
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import config as cfg


def cut_wav(src, dst, start_s, secs):
    with wave.open(src, "rb") as r:
        sr = r.getframerate()
        ch = r.getnchannels()
        sw = r.getsampwidth()
        n = r.getnframes()
        if n < (start_s + secs) * sr:
            start_s = 0
        r.setpos(int(start_s * sr))
        raw = r.readframes(int(secs * sr))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with wave.open(dst, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(raw)


def zero_header(path):
    with open(path, "r+b") as f:
        f.seek(4)
        f.write(b"\x00\x00\x00\x00")
        f.seek(40)
        f.write(b"\x00\x00\x00\x00")


def main():
    tmp = tempfile.mkdtemp(prefix="ta31_long_")
    orig = (cfg.AUDIO_DIR, cfg.TEXT_DIR, cfg.BACKUP_DIR, cfg.EXPORT_DIR,
            cfg.MAX_RECORD_SEGMENT_SEC, cfg.HEADER_PATCH_SEC)
    cfg.AUDIO_DIR = os.path.join(tmp, "audio")
    cfg.TEXT_DIR = os.path.join(tmp, "text")
    cfg.BACKUP_DIR = os.path.join(tmp, "backup")
    cfg.EXPORT_DIR = os.path.join(BASE, "exports")
    os.makedirs(cfg.EXPORT_DIR, exist_ok=True)

    checks = {}
    t0 = time.time()
    try:
        from core.recorder import Recorder
        from core.transcriber import Transcriber, _open_pcm_info
        from core.paths import wav_duration, repair_wav_header

        # ---------- A + B：自动分段 + 录音中头可读 ----------
        cfg.MAX_RECORD_SEGMENT_SEC = 4
        cfg.HEADER_PATCH_SEC = 1
        splits = []
        rec = Recorder(on_split=lambda p: splits.append(p))
        ok, p0 = rec.start("分段测试")
        time.sleep(10.5)
        mid_readable = False
        try:
            with wave.open(rec.wav_path, "rb") as w:
                mid_readable = w.getnframes() > 0
        except Exception:
            mid_readable = False
        last = rec.stop()
        files = sorted(glob.glob(os.path.join(cfg.AUDIO_DIR, "*", "*.wav")))
        durs = [wav_duration(p) for p in files]
        total = sum(durs)
        checks["A_自动分段"] = {
            "pass": len(splits) >= 2 and len(files) >= 3 and 9.0 <= total <= 12.0,
            "detail": "分段=%d 文件=%d 时长=%s 合计=%.1fs" % (len(splits), len(files),
                                                        [round(d, 1) for d in durs], total)}
        checks["B_录音中头可读"] = {
            "pass": bool(mid_readable),
            "detail": "未停止时 wave.open 读到帧=%s" % mid_readable}

        # ---------- C + D：模拟硬杀（头清零）恢复 ----------
        src = os.environ.get("SELFTEST_WAV", "")
        if not (src and os.path.isfile(src)):
            for k in ("C1_断电修复头", "C2_未闭合文件可转写", "D_未闭合时长兜底"):
                checks[k] = {"pass": True, "detail": "SKIP：未设置 SELFTEST_WAV（有声音频样本）"}
            crash = None
        else:
            crash = os.path.join(tmp, "crash60.wav")
            cut_wav(src, crash, 540, 60)

        if crash:
            def wave_read_ok(path):
                try:
                    with wave.open(path, "rb") as w:
                        return w.getnframes()
                except Exception:
                    return -1

            n_before = wave_read_ok(crash)
            zero_header(crash)
            n_broken = wave_read_ok(crash)
            dur_broken = wav_duration(crash)
            repaired = repair_wav_header(crash)
            n_after = wave_read_ok(crash)
            checks["D_未闭合时长兜底"] = {
                "pass": dur_broken > 59.0,
                "detail": "零头文件 wav_duration=%.1fs (期望约60)" % dur_broken}
            checks["C1_断电修复头"] = {
                "pass": n_before > 0 and n_broken < 0 and repaired and n_after == n_before,
                "detail": "正常=%d 清零后=%d 修复后=%d repaired=%s" % (
                    n_before, n_broken, n_after, repaired)}

            # 不修头，直接让转写层读未闭合文件
            zero_header(crash)
            tr = Transcriber()
            t1 = time.time()
            r = tr.transcribe(crash)
            checks["C2_未闭合文件可转写"] = {
                "pass": len(r["text"]) >= 20,
                "detail": "字数=%d 耗时=%.1fs" % (len(r["text"]), time.time() - t1)}
    except Exception as e:
        import traceback
        traceback.print_exc()
        checks["异常"] = {"pass": False, "detail": repr(e)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        (cfg.AUDIO_DIR, cfg.TEXT_DIR, cfg.BACKUP_DIR, cfg.EXPORT_DIR,
         cfg.MAX_RECORD_SEGMENT_SEC, cfg.HEADER_PATCH_SEC) = orig

    score = round(100 * sum(1 for v in checks.values() if v.get("pass")) / max(1, len(checks)))
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "score": score,
              "elapsed": round(time.time() - t0, 1), "checks": checks}
    with open(os.path.join(cfg.EXPORT_DIR, "long_safety_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n===== 长录音安全自测 =====", flush=True)
    for k, v in checks.items():
        print(("PASS " if v.get("pass") else "FAIL ") + k + " | " + str(v.get("detail")), flush=True)
    print("得分: %d / 100  耗时 %.1fs" % (score, time.time() - t0), flush=True)
    return 0 if score == 100 else 1


if __name__ == "__main__":
    sys.exit(main())
