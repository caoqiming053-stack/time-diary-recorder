# -*- coding: utf-8 -*-
"""桌面外壳（Tkinter）：半自动任务录音机 + 本地转文字。

主窗口：
  - 任务名（可不填）
  - 大按钮 开始/停止录音（F9 全局热键）
  - 计时器、状态（录音中 / 转写中 xx%）
  - 表格：日期 / 时间 / 任务名 / 时长 / 状态 / 预览（双击看全文）
  - 查看全文、改任务名、重新转写、打开文件夹
"""
import os
import time
import queue
import ctypes
import threading
import datetime

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, scrolledtext

import config as cfg
from .paths import (parse_name, wav_duration, txt_path_for, backup_path_for,
                    part_path_for, err_path_for, safe_name, repair_wav_header)
from .recorder import Recorder
from .manager import Manager


class HotkeyListener(threading.Thread):
    """全局热键（Win32 RegisterHotKey），F9 在任何窗口都能开始/停止。"""

    def __init__(self, vk, on_press):
        super().__init__(daemon=True)
        self.vk = vk
        self.on_press = on_press
        self.ok = False
        self.err = ""

    def run(self):
        try:
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            if not user32.RegisterHotKey(None, 1, 0x4000, self.vk):  # MOD_NOREPEAT
                self.err = "RegisterHotKey 失败（F9 可能被其他程序占用）"
                return
            self.ok = True
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    try:
                        self.on_press()
                    except Exception:
                        pass
        except Exception as e:
            self.err = repr(e)


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("时间日记录音机 3.1 — 半自动任务录音 + 本地转文字")
        self.root.geometry("1120x760")
        self.root.minsize(920, 560)

        self.actions = queue.Queue()
        self.recorder = Recorder(on_split=lambda path: self.actions.put(("split", path)))
        self.manager = Manager(log_fn=self._log)
        self.manager.start()

        self.iid_to_wav = {}
        self.wav_to_iid = {}
        self.wav_meta = {}
        self.preview_cache = {}     # wav -> (mtime, preview)
        self.hotkey = None

        self._build_ui()
        self._repair_wavs()
        self.reload_rows()
        self._resume_pending()
        self._bind_hotkey()
        self.root.after(100, self._poll_actions)
        self.root.after(500, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- 日志 ----------
    def _log(self, msg):
        try:
            print(msg, flush=True)
        except Exception:
            pass

    # ---------- 界面 ----------
    def _build_ui(self):
        top = tk.Frame(self.root)
        top.pack(fill="x", padx=12, pady=10)

        tk.Label(top, text="任务名(可不填)：", font=("Microsoft YaHei UI", 10)
                 ).pack(side="left")
        self.entry_task = tk.Entry(top, width=26, font=("Microsoft YaHei UI", 11))
        self.entry_task.pack(side="left", padx=6)

        self.btn_rec = tk.Button(
            top, text="● 开始录音 (F9)", font=("Microsoft YaHei UI", 13, "bold"),
            bg="#1f8a3b", fg="white", activebackground="#2aa84a",
            activeforeground="white", width=16, height=2, bd=0,
            command=self._toggle_record)
        self.btn_rec.pack(side="left", padx=10)

        self.lb_timer = tk.Label(top, text="00:00:00", font=("Consolas", 22, "bold"))
        self.lb_timer.pack(side="left", padx=12)

        self.lb_status = tk.Label(top, text="就绪", font=("Microsoft YaHei UI", 10),
                                  fg="#555")
        self.lb_status.pack(side="left", padx=6)

        bar = tk.Frame(self.root)
        bar.pack(fill="x", padx=12)
        tk.Button(bar, text="查看全文", command=self._view_selected).pack(side="left", padx=2)
        tk.Button(bar, text="改任务名", command=self._rename_selected).pack(side="left", padx=2)
        tk.Button(bar, text="重新转写", command=self._retranscribe_selected).pack(side="left", padx=2)
        tk.Button(bar, text="刷新", command=self.reload_rows).pack(side="left", padx=2)
        tk.Button(bar, text="打开音频文件夹", command=self._open_folder).pack(side="right", padx=2)

        self.lb_footer = tk.Label(self.root, text="", fg="#666", anchor="w",
                                  font=("Microsoft YaHei UI", 9))
        self.lb_footer.pack(side="bottom", fill="x", padx=12, pady=(0, 8))

        cols = ("date", "time", "task", "dur", "status", "preview")
        self.tree = ttk.Treeview(self.root, columns=cols, show="headings", height=22)
        for c, text, w, stretch in (
                ("date", "日期", 92, False), ("time", "时间", 76, False),
                ("task", "任务名", 170, False), ("dur", "时长", 66, False),
                ("status", "状态", 120, False), ("preview", "文字预览", 520, True)):
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, stretch=stretch, anchor="w")
        vsb = ttk.Scrollbar(self.root, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(12, 0), pady=8)
        vsb.pack(side="right", fill="y", padx=(0, 12), pady=8)
        self.tree.bind("<Double-1>", lambda e: self._view_selected())

        self._update_footer()

    def _update_footer(self):
        if self.hotkey is not None:
            if self.hotkey.ok:
                hk = "F9 全局热键：已启用"
            else:
                hk = "F9 全局热键：未启用(%s)；窗口内 F9 仍可用" % (self.hotkey.err or "注册中…")
        else:
            hk = "F9 热键：窗口内可用"
        self.lb_footer.config(
            text="音频：%s   |   文字：%s   |   %s" % (cfg.AUDIO_DIR, cfg.TEXT_DIR, hk))

    # ---------- 热键 ----------
    def _bind_hotkey(self):
        self.root.bind("<F9>", lambda e: self._toggle_record())
        if cfg.HOTKEY_F9 and os.name == "nt":
            self.hotkey = HotkeyListener(0x78, lambda: self.actions.put("toggle"))
            self.hotkey.start()
            self.root.after(800, self._update_footer)

    def _poll_actions(self):
        try:
            while True:
                act = self.actions.get_nowait()
                if isinstance(act, tuple) and act and act[0] == "split":
                    p = act[1]
                    self.manager.enqueue(p)
                    self.reload_rows()
                    self._log("[自动分段] %s 已入队转写" % os.path.basename(p))
                elif act == "toggle":
                    self._toggle_record()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_actions)

    # ---------- 数据 ----------
    def _all_wavs(self):
        out = []
        if not os.path.isdir(cfg.AUDIO_DIR):
            return out
        for date in sorted(os.listdir(cfg.AUDIO_DIR), reverse=True):
            d = os.path.join(cfg.AUDIO_DIR, date)
            if not os.path.isdir(d):
                continue
            for f in sorted(os.listdir(d), reverse=True):
                if f.lower().endswith(".wav"):
                    out.append(os.path.join(d, f))
        return out

    def reload_rows(self):
        self.tree.delete(*self.tree.get_children())
        self.iid_to_wav.clear()
        self.wav_to_iid.clear()
        self.wav_meta.clear()
        for idx, wav in enumerate(self._all_wavs()):
            iid = "r%d" % idx
            date = os.path.basename(os.path.dirname(wav))
            base = os.path.splitext(os.path.basename(wav))[0]
            t, task = parse_name(base)
            dur = wav_duration(wav)
            self.iid_to_wav[iid] = wav
            self.wav_to_iid[wav] = iid
            self.wav_meta[wav] = {"date": date, "time": t, "task": task, "dur": dur}
            self.tree.insert("", "end", iid=iid,
                             values=(date, t, task, self._fmt_dur(dur), "", ""))
            self._update_row(wav)

    @staticmethod
    def _fmt_dur(sec):
        sec = int(round(sec))
        if sec >= 3600:
            return "%d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)
        return "%02d:%02d" % (sec // 60, sec % 60)

    def _status_for(self, wav):
        if self.recorder.running and self.recorder.wav_path == wav:
            return "● 录音中"
        txt = txt_path_for(wav)
        if os.path.exists(txt):
            try:
                return "✓ 已转写" if os.path.getsize(txt) > 0 else "○ 无声音"
            except OSError:
                return "✓ 已转写"
        st = self.manager.state_of(wav)
        if st == "transcribing":
            p = self.manager.progress()
            if p and p.get("total"):
                pct = int(100 * p["done"] / max(1, p["total"]))
                return "转写中 %d%%" % pct
            return "转写中…"
        if st == "failed":
            return "⚠ 转写失败"
        return "待转写"

    def _preview_for(self, wav):
        txt = txt_path_for(wav)
        if not os.path.exists(txt):
            return ""
        try:
            mt = os.path.getmtime(txt)
            cached = self.preview_cache.get(wav)
            if cached and cached[0] == mt:
                return cached[1]
            with open(txt, encoding="utf-8", errors="replace") as f:
                text = f.read()
            prev = " ".join(text.split())[:60]
            self.preview_cache[wav] = (mt, prev)
            return prev
        except Exception:
            return ""

    def _update_row(self, wav):
        iid = self.wav_to_iid.get(wav)
        if not iid or not self.tree.exists(iid):
            return
        st = self._status_for(wav)
        prev = self._preview_for(wav)
        self.tree.set(iid, "status", st)
        if prev:
            self.tree.set(iid, "preview", prev)
        # 录音中的行实时刷新时长（当前分段）
        if self.recorder.running and self.recorder.wav_path == wav:
            self.tree.set(iid, "dur", self._fmt_dur(self.recorder.segment_elapsed()))

    def _repair_wavs(self):
        """启动时修复未闭合的 wav 头（上次断电/被硬杀留下的）。"""
        fixed = 0
        for wav in self._all_wavs():
            if repair_wav_header(wav):
                fixed += 1
        if fixed:
            self._log("[修复wav头] %d 个未正常关闭的录音已恢复可读" % fixed)

    def _resume_pending(self):
        """重启后补转：有 wav 没 txt 的全部入队（半自动也不丢，进度文件续转）。"""
        n = 0
        for wav in list(self.wav_meta.keys()):
            if not os.path.exists(txt_path_for(wav)) and not os.path.exists(err_path_for(wav)):
                if self.manager.enqueue(wav):
                    n += 1
        if n:
            self._log("[启动补转] %d 个录音待转写，已入队" % n)

    # ---------- 录音 ----------
    def _set_rec_ui(self, recording):
        if recording:
            self.btn_rec.config(text="■ 停止录音 (F9)", bg="#c0392b",
                                activebackground="#d84a3a")
        else:
            self.btn_rec.config(text="● 开始录音 (F9)", bg="#1f8a3b",
                                activebackground="#2aa84a")

    def _toggle_record(self):
        try:
            if self.recorder.running:
                wav = self.recorder.stop()
                self._set_rec_ui(False)
                if wav and os.path.exists(wav):
                    self.manager.enqueue(wav)
                    self.reload_rows()
                    self._log("[录音完成] %s" % os.path.basename(wav))
                return
            task = self.entry_task.get().strip()
            ok, msg = self.recorder.start(task)
            if not ok:
                messagebox.showerror("录音失败", msg)
                return
            self._set_rec_ui(True)
            self.reload_rows()
            self._log("[录音开始] %s" % os.path.basename(msg))
        except Exception as e:
            messagebox.showerror("错误", repr(e))

    # ---------- 行操作 ----------
    def _selected_wavs(self):
        out = []
        for iid in self.tree.selection():
            w = self.iid_to_wav.get(iid)
            if w:
                out.append(w)
        return out

    def _view_selected(self):
        wavs = self._selected_wavs()
        if not wavs:
            return
        wav = wavs[0]
        meta = self.wav_meta.get(wav, {})
        txt = txt_path_for(wav)
        body = "（还没有文字）"
        if os.path.exists(txt):
            try:
                with open(txt, encoding="utf-8", errors="replace") as f:
                    body = f.read() or "（空：本段没有识别到声音）"
            except Exception as e:
                body = "（读取失败：%r）" % (e,)
        win = tk.Toplevel(self.root)
        win.title("全文 — %s %s %s" % (meta.get("date", ""), meta.get("time", ""),
                                       meta.get("task", "")))
        win.geometry("900x620")
        topbar = tk.Frame(win)
        topbar.pack(fill="x", padx=8, pady=6)
        tk.Label(topbar, text="时长 %s ｜ %s" % (
            self._fmt_dur(meta.get("dur", 0)), os.path.basename(wav)),
            fg="#555").pack(side="left")
        box = scrolledtext.ScrolledText(win, wrap="word", font=("Microsoft YaHei UI", 12))
        box.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        box.insert("1.0", body)
        box.config(state="disabled")

    def _rename_selected(self):
        wavs = self._selected_wavs()
        if not wavs:
            return
        wav = wavs[0]
        st = self.manager.state_of(wav)
        if st in ("queued", "transcribing"):
            messagebox.showinfo("稍等", "该录音正在转写/排队，转完后再改任务名")
            return
        meta = self.wav_meta.get(wav, {})
        cur_task = meta.get("task", "")
        new_task = simpledialog.askstring(
            "改任务名", "新的任务名（留空=无任务名）：", initialvalue=cur_task, parent=self.root)
        if new_task is None:
            return
        new_task = new_task.strip()
        if new_task == cur_task:
            return
        date, base = os.path.basename(os.path.dirname(wav)), os.path.splitext(os.path.basename(wav))[0]
        t = meta.get("time", "")
        tfile = t.replace(":", "-")
        safe = safe_name(new_task)
        new_base = tfile + ("_" + safe if safe else "")
        if new_base == base:
            return
        d = os.path.dirname(wav)
        new_wav = os.path.join(d, new_base + ".wav")
        if os.path.exists(new_wav):
            messagebox.showerror("重名", "目标文件已存在：%s" % new_base)
            return
        try:
            os.rename(wav, new_wav)
            for a, b in ((txt_path_for(wav), txt_path_for(new_wav)),
                         (backup_path_for(wav), backup_path_for(new_wav)),
                         (part_path_for(wav), part_path_for(new_wav)),
                         (err_path_for(wav), err_path_for(new_wav))):
                if os.path.exists(a) and not os.path.exists(b):
                    os.rename(a, b)
        except Exception as e:
            messagebox.showerror("改名失败", repr(e))
            return
        self.preview_cache.pop(wav, None)
        self.reload_rows()

    def _retranscribe_selected(self):
        wavs = self._selected_wavs()
        if not wavs:
            messagebox.showinfo("提示", "先在表格里选中要重新转写的一行")
            return
        for wav in wavs:
            self.manager.enqueue(wav, force=True)
            self._log("[重转] %s" % os.path.basename(wav))

    def _open_folder(self):
        try:
            os.startfile(cfg.AUDIO_DIR)
        except Exception:
            pass

    # ---------- 定时刷新 ----------
    def _tick(self):
        try:
            if self.recorder.running:
                el = self.recorder.elapsed()
                self.lb_timer.config(text="%02d:%02d:%02d" % (el // 3600, (el % 3600) // 60, el % 60))
                self.lb_status.config(text="● 录音中 — 再按 F9 或按钮停止")
            else:
                self.lb_timer.config(text="00:00:00")
                p = self.manager.progress()
                if p:
                    if p.get("total"):
                        pct = int(100 * p["done"] / max(1, p["total"]))
                        self.lb_status.config(text="转写中 %s %d%%" % (p.get("base", ""), pct))
                    else:
                        self.lb_status.config(text="转写中 %s…" % p.get("base", ""))
                else:
                    self.lb_status.config(text="就绪 — 按 F9 开始录音")
            for wav in list(self.wav_to_iid.keys()):
                self._update_row(wav)
        except Exception as e:
            self._log("[tick异常] %r" % (e,))
        self.root.after(500, self._tick)

    def _on_close(self):
        if self.recorder.running:
            if not messagebox.askyesno("确认", "正在录音，停止并保存后退出？"):
                return
            wav = self.recorder.stop()
            if wav and os.path.exists(wav):
                self.manager.enqueue(wav)
        self.root.destroy()

    def run(self):
        self.root.mainloop()
