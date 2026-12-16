# -*- coding: utf-8 -*-
"""转写管理：单 worker 串行消费队列。

关键设计（都是踩坑换来的）：
  - 停止录音只是 enqueue，立刻返回；转写线程独立 → 转写时还能继续录
  - 每转完一块立即追加落盘 part.jsonl → 45分钟音频转写约20分钟，中断也能续转
  - 转完原子写 txt（tmp+replace）+ 双备份到 data/backup/
  - 异常写 *.err.txt 并打日志，绝不静默吞掉
  - 状态可查：queued / transcribing(带进度) / done / empty(无声音) / failed
"""
import os
import json
import time
import queue
import traceback
import threading

import config as cfg
from .paths import txt_path_for, backup_path_for, part_path_for, err_path_for
from .transcriber import Transcriber


class Manager:
    def __init__(self, log_fn=None, get_transcriber=None):
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.queued = set()
        self.force = set()
        self.state = {}
        self.errors = {}
        self.current = None
        self.tr = None
        self.get_transcriber = get_transcriber
        self.model_error = ""
        self._thread = None
        self.log_fn = log_fn or (lambda s: print(s, flush=True))

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="transcribe-worker")
            self._thread.start()

    def state_of(self, wav):
        with self.lock:
            return self.state.get(wav, "")

    def progress(self):
        with self.lock:
            return dict(self.current) if self.current else None

    def enqueue(self, wav, force=False):
        with self.lock:
            if wav in self.queued:
                if force:
                    self.force.add(wav)
                return False
            if not force and os.path.exists(txt_path_for(wav)):
                return False
            if force:
                self.force.add(wav)
            self.queued.add(wav)
            self.state[wav] = "queued"
        self.q.put(wav)
        return True

    def _get_transcriber(self):
        if self.tr is None:
            self.tr = self.get_transcriber() if self.get_transcriber else Transcriber()
        return self.tr

    def _load_part(self, part):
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

    def _loop(self):
        while True:
            wav = self.q.get()
            try:
                self._run(wav)
            except Exception as e:
                msg = "%r\n%s" % (e, traceback.format_exc())
                try:
                    with open(err_path_for(wav), "w", encoding="utf-8") as f:
                        f.write(msg)
                except Exception:
                    pass
                with self.lock:
                    self.state[wav] = "failed"
                    self.errors[wav] = str(e)
                self.log_fn("[转写失败] %s: %r" % (os.path.basename(wav), e))
            finally:
                with self.lock:
                    self.queued.discard(wav)
                    self.current = None

    def _run(self, wav):
        base = os.path.splitext(os.path.basename(wav))[0]
        if not os.path.exists(wav):
            return
        txt = txt_path_for(wav)
        part = part_path_for(wav)
        err = err_path_for(wav)
        with self.lock:
            force = wav in self.force
            self.force.discard(wav)
        if os.path.exists(txt) and not force:
            with self.lock:
                self.state[wav] = "done"
            return
        if force:
            for p in (txt, part, err):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
        done = self._load_part(part)
        tr = self._get_transcriber()
        started = time.time()
        with self.lock:
            self.current = {"wav": wav, "base": base, "done": len(done),
                            "total": 0, "started": started}
            self.state[wav] = "transcribing"
        self.log_fn("[转写开始] %s（续转 %d 块）" % (base, len(done)))

        def on_start(total):
            with self.lock:
                if self.current is not None:
                    self.current["total"] = total

        def on_block(idx, total, text, is_speech):
            with open(part, "a", encoding="utf-8") as f:
                f.write(json.dumps({"i": idx, "t": text}, ensure_ascii=False) + "\n")
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            done[idx] = text
            with self.lock:
                if self.current is not None:
                    self.current["done"] = len(done)
                    self.current["total"] = total

        res = tr.transcribe(wav, done=done, on_start=on_start, on_block=on_block)
        text = res.get("text", "")
        # 噪声/静音幻觉过滤（踩坑：静音会幻觉出 "123456789"/"。" 之类）
        # 规则：有效汉字/字母 <2 → 无声音；数字>=10 且是字母数的3倍以上 → 噪声幻觉
        import re as _re
        letters = _re.findall(r"[A-Za-z\u4e00-\u9fa5]", text)
        digits = _re.findall(r"\d", text)
        if len(letters) < 2 or (len(digits) >= 10 and len(digits) > 3 * len(letters)):
            text = ""

        # 原子写主文字
        os.makedirs(os.path.dirname(txt), exist_ok=True)
        tmp = txt + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, txt)
        # 双备份
        b = backup_path_for(wav)
        os.makedirs(os.path.dirname(b), exist_ok=True)
        with open(b, "w", encoding="utf-8") as f:
            f.write(text)
        # 清进度与错误
        for p in (part, err):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        with self.lock:
            self.state[wav] = "done" if text else "empty"
        self.log_fn("[转写完成] %s 时长%.1fs 块%d(跳%d) 字数%d 用时%.1fs" % (
            base, res.get("duration", 0), res.get("chunks", 0),
            res.get("skipped", 0), len(text), time.time() - started))
        # 任务卡钩子（留空，另一个 AI 可接）
        try:
            from hooks.on_text_ready import on_text_ready
            on_text_ready(wav, txt, text)
        except Exception as e:
            self.log_fn("[钩子异常] %r" % (e,))
