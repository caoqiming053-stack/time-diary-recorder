# -*- coding: utf-8 -*-
"""文件转写自测（临时目录，不碰正式数据）。

验证：
  1. wav 文件 → 转出 txt，状态 done/empty，文本落盘
  2. 再转一次同名 → 输出自动加 _1 后缀（不覆盖）
  3. mp3 文件（经 ffmpeg）→ 转出 txt（无 ffmpeg 时 SKIP）
可选环境变量 SELFTEST_WAV：提供 ≥20 秒有声音频；没有则合成 3 秒静音 wav 验证管线。
"""
import os
import sys
import time
import json
import wave
import shutil
import tempfile
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import config as cfg


def cut_wav(src, dst, secs=20):
    with wave.open(src, "rb") as r:
        sr, ch, sw, n = r.getframerate(), r.getnchannels(), r.getsampwidth(), r.getnframes()
        want = min(n, secs * sr)
        start = max(0, (n - want) // 2)
        r.setpos(start)
        raw = r.readframes(want)
    with wave.open(dst, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(raw)


def wait_done(mgr, path, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = mgr.state_of(path)
        if st in ("done", "empty", "failed"):
            return st
        time.sleep(0.5)
    return mgr.state_of(path) or "timeout"


def main():
    tmp = tempfile.mkdtemp(prefix="ta31_filetest_")
    orig = (cfg.FILE_TEXT_DIR,)
    cfg.FILE_TEXT_DIR = os.path.join(tmp, "out")
    out_dir = cfg.FILE_TEXT_DIR
    checks = {}
    t0 = time.time()
    try:
        from core.file_job import FileJobManager, _find_ffmpeg
        from core.ui import get_shared_transcriber

        sample = os.environ.get("SELFTEST_WAV", "")
        has_sample = bool(sample and os.path.isfile(sample))
        src = os.path.join(tmp, "测试音频.wav")
        if has_sample:
            cut_wav(sample, src, 20)
        else:
            sr = 16000
            with wave.open(src, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(b"\x00\x00" * sr * 3)

        mgr = FileJobManager(get_shared_transcriber, log_fn=lambda s: print("  ", s, flush=True))
        mgr.start()

        mgr.enqueue(src, out_dir)
        st = wait_done(mgr, src)
        res = mgr.result_of(src)
        out1 = res.get("out", "")
        text1 = ""
        if out1 and os.path.exists(out1):
            with open(out1, encoding="utf-8", errors="replace") as f:
                text1 = f.read()
        ok_text = (len(text1) >= 10) if has_sample else (text1 == "")
        checks["1_wav文件转写"] = {
            "pass": st in ("done", "empty") and os.path.exists(out1) and ok_text,
            "detail": "state=%s 字数=%d out=%s" % (st, len(text1), os.path.basename(out1 or ""))}

        mgr.enqueue(src, out_dir)
        st2 = wait_done(mgr, src)
        res2 = mgr.result_of(src)
        out2 = res2.get("out", "")
        checks["2_重名自动加后缀"] = {
            "pass": st2 in ("done", "empty") and os.path.exists(out2) and
                    out2 != out1 and os.path.basename(out2) == "测试音频_1.txt",
            "detail": "第二次输出=%s" % os.path.basename(out2 or "")}

        ff = _find_ffmpeg()
        if not ff:
            checks["3_mp3经ffmpeg转写"] = {"pass": True, "detail": "SKIP：未找到 ffmpeg"}
        else:
            mp3 = os.path.join(tmp, "测试音频.mp3")
            r = subprocess.run([ff, "-y", "-i", src, "-codec:a", "libmp3lame", "-q:a", "4", mp3],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ok_mp3 = os.path.exists(mp3) and os.path.getsize(mp3) > 0
            st3 = "skip"
            out3 = ""
            text3 = ""
            if ok_mp3:
                mgr.enqueue(mp3, out_dir)
                st3 = wait_done(mgr, mp3)
                res3 = mgr.result_of(mp3)
                out3 = res3.get("out", "")
                if out3 and os.path.exists(out3):
                    with open(out3, encoding="utf-8", errors="replace") as f:
                        text3 = f.read()
            ok3 = ok_mp3 and st3 in ("done", "empty") and os.path.exists(out3)
            if has_sample:
                ok3 = ok3 and len(text3) >= 10
            checks["3_mp3经ffmpeg转写"] = {
                "pass": ok3, "detail": "state=%s 字数=%d out=%s" % (
                    st3, len(text3), os.path.basename(out3 or ""))}
    except Exception as e:
        import traceback
        traceback.print_exc()
        checks["异常"] = {"pass": False, "detail": repr(e)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        cfg.FILE_TEXT_DIR = orig[0]

    score = round(100 * sum(1 for v in checks.values() if v.get("pass")) / max(1, len(checks)))
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "score": score,
              "elapsed": round(time.time() - t0, 1), "checks": checks}
    os.makedirs(cfg.EXPORT_DIR, exist_ok=True)
    with open(os.path.join(cfg.EXPORT_DIR, "file_selftest_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("\n===== 文件转写自测 =====", flush=True)
    for k, v in checks.items():
        print(("PASS " if v.get("pass") else "FAIL ") + k + " | " + str(v.get("detail")), flush=True)
    print("得分: %d / 100  耗时 %.1fs" % (score, time.time() - t0), flush=True)
    return 0 if score == 100 else 1


if __name__ == "__main__":
    sys.exit(main())
