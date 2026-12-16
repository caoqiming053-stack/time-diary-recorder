# -*- coding: utf-8 -*-
"""时间日记录音机 3.1 — 入口。

启动：.venv\\Scripts\\python.exe main.py
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

_MUTEX_HANDLE = None


def enable_dpi():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def acquire_single_instance():
    """单实例锁：防止开两个窗口（两个窗口会抢 F9、同时录音、互相踩文件）。"""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateMutexW(None, False, "Local\\time_audit31_single_instance")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def main():
    enable_dpi()
    if not acquire_single_instance():
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showinfo("时间日记录音机", "程序已经在运行中（看任务栏），不要开两个窗口。")
            r.destroy()
        except Exception:
            pass
        return
    from core.ui import App
    App().run()


if __name__ == "__main__":
    main()
