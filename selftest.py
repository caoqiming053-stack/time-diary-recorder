# -*- coding: utf-8 -*-
"""time_audit31 自测（在临时数据目录里跑，不污染正式数据）。

验证：
  1. 录音完整性：录 5 秒，wav 时长 4.5~6.2 秒
  2. 本地转写：有 SELFTEST_WAV 样本则截 60 秒转写并检查字数；没有则用本次录音验证管线
  3. 文字落盘+备份：txt 存在、backup 存在、内容一致
  4. 转写时可继续录音（并行不打架）
  5. 断点续转：done={0:"断点续转测试"} 时第 0 块不重转，直接沿用
  6. 进度文件清理

用法：
  set SELFTEST_WAV=D:\\path\\to\\speech.wav    （可选：提供一段有声音频做转写样本）
  .venv\\Scripts\\python.exe selftest.py
"""
import os
import sys
import time
import json
import wave
import shutil
import tempfile

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import config as cfg


def cut_wav(src, dst, secs=60):
    """截取源音频中间 secs 秒（有声音频样本）。"""
    with wave.open(src, "rb") as r:
        sr = r.getframerate()
        ch = r.getnchannels()
        sw = r.getsampwidth()
        n = r.getnframes()
        want = min(n, secs * sr)
        start = max(0, (n - want) // 2)
        r.setpos(start)
        raw = r.readframes(want)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with wave.open(dst, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(raw)


def main():
    tmp = tempfile.mkdtemp(prefix="ta31_selftest_")
    orig = (cfg.AUDIO_DIR, cfg.TEXT_DIR, cfg.BACKUP_DIR, cfg.EXPORT_DIR)
    cfg.AUDIO_DIR = os.path.join(tmp, "audio")
    cfg.TEXT_DIR = os.path.join(tmp, "text")
    cfg.BACKUP_DIR = os.path.join(tmp, "backup")
    cfg.EXPORT_DIR = os.path.join(BASE, "exports")
    os.makedirs(cfg.EXPORT_DIR, exist_ok=True)

    from core.recorder import Recorder
    from core.manager import Manager
    from core.transcriber import Transcriber
    from core.paths import wav_duration, txt_path_for, backup_path_for, part_path_for

    checks = {}
    t_all = time.time()
    try:
        # 1) 真实录 5 秒
        rec = Recorder()
        ok, p = rec.start("自测")
        time.sleep(5)
        wav = rec.stop()
        dur = wav_duration(wav) if wav else 0
        checks["1_录音完整"] = {"pass": bool(ok and wav and 4.5 <= dur <= 6.2),
                               "detail": "wav=%s 时长=%.2fs" % (os.path.basename(wav or ""), dur)}

        # 2/3/4) 转写样本：有 SELFTEST_WAV 用样本，否则用本次录音
        sample = os.environ.get("SELFTEST_WAV", "")
        has_sample = bool(sample and os.path.isfile(sample))
        src_wav = wav
        if has_sample:
            src_wav = os.path.join(cfg.AUDIO_DIR, "2026-12-16", "slice60.wav")
            cut_wav(sample, src_wav, 60)

        mgr = Manager(log_fn=lambda s: print("  ", s, flush=True))
        mgr.start()
        mgr.enqueue(src_wav)
        t0 = time.time()
        while mgr.state_of(src_wav) not in ("transcribing",) and time.time() - t0 < 30:
            time.sleep(0.2)
        # 转写进行中，同时再录 3 秒
        rec2 = Recorder()
        ok2, p2 = rec2.start("并发测试")
        time.sleep(3)
        wav2 = rec2.stop()
        dur2 = wav_duration(wav2) if wav2 else 0
        t1 = time.time()
        while mgr.state_of(src_wav) not in ("done", "empty", "failed") and time.time() - t1 < 300:
            time.sleep(1)
        st = mgr.state_of(src_wav)
        txt = txt_path_for(src_wav)
        bak = backup_path_for(src_wav)
        part = part_path_for(src_wav)
        text = ""
        if os.path.exists(txt):
            with open(txt, encoding="utf-8") as f:
                text = f.read()
        if has_sample:
            tr_ok = st == "done" and len(text) >= 20
        else:
            tr_ok = st in ("done", "empty")
        checks["2_本地转写"] = {
            "pass": tr_ok,
            "detail": "state=%s 字数=%d 转写耗时=%.1fs %s" % (
                st, len(text), time.time() - t1, "(样本)" if has_sample else "(本次录音)")}
        checks["3_文字落盘与备份"] = {
            "pass": os.path.exists(txt) and os.path.exists(bak) and
                    open(bak, encoding="utf-8").read() == text,
            "detail": "txt=%d bytes backup=%s part存在=%s" % (
                os.path.getsize(txt) if os.path.exists(txt) else -1,
                os.path.exists(bak), os.path.exists(part))}
        checks["4_转写时继续录音"] = {"pass": bool(ok2 and wav2 and 2.4 <= dur2 <= 4.0),
                                    "detail": "并发录音时长=%.2fs" % dur2}

        # 5) 断点续转：第 0 块已在 done 里 → 直接沿用不重转
        tr = Transcriber()
        done = {0: "断点续转测试"}
        called = []
        r = tr.transcribe(wav if wav and os.path.exists(wav) else src_wav,
                          done=done, on_block=lambda i, t, s, sp: called.append(i))
        checks["5_断点续转"] = {"pass": r["text"].startswith("断点续转测试") and 0 not in called,
                               "detail": "text前缀=%r 新转块=%s" % (r["text"][:8], called)}

        # 6) 进度文件完成清理
        part_clean = not os.path.exists(part_path_for(src_wav))
        checks["6_进度文件清理"] = {"pass": part_clean, "detail": "part.jsonl 已清理=%s" % part_clean}
    except Exception as e:
        import traceback
        traceback.print_exc()
        checks["异常"] = {"pass": False, "detail": repr(e)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        cfg.AUDIO_DIR, cfg.TEXT_DIR, cfg.BACKUP_DIR, cfg.EXPORT_DIR = orig

    score = round(100 * sum(1 for v in checks.values() if v.get("pass")) / max(1, len(checks)))
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "score": score,
              "elapsed": round(time.time() - t_all, 1), "checks": checks}
    with open(os.path.join(cfg.EXPORT_DIR, "selftest_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n===== 自测结论 =====", flush=True)
    for k, v in checks.items():
        print(("PASS " if v.get("pass") else "FAIL ") + k + " | " + str(v.get("detail")), flush=True)
    print("综合得分: %d / 100  总耗时 %.1fs" % (score, time.time() - t_all), flush=True)
    return 0 if score == 100 else 1


if __name__ == "__main__":
    sys.exit(main())
