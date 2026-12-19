"""path_open のクリップボードの読み取りと、候補の一覧の画面 (Windows)。path_open.py から使う。"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from typing import Callable

from path_open_resolver import MAX_CANDIDATES, Cand
from path_open_settings import set_icon

user32 = ctypes.windll.user32 if os.name == "nt" else None
kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None


def read_clipboard() -> str:
    """コピーした文字。自分のウィンドウの名前で開く (名前なしで開くと、ほかのアプリが名前なしで書いている途中に割り込み、相手のコピーが消える)。"""
    user32.CreateWindowExW.restype = ctypes.c_void_p
    user32.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint] + [ctypes.c_int] * 4 + [ctypes.c_void_p] * 4
    owner = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)  # HWND_MESSAGE: 画面に出ない
    try:
        return _read_text(owner)
    finally:
        user32.DestroyWindow(ctypes.c_void_p(owner))


def _read_text(owner: int | None) -> str:
    CF_UNICODETEXT = 13
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(20):
        if user32.OpenClipboard(owner):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def message(text: str, title: str = "パスを開く", flags: int = 0x40) -> int:
    return user32.MessageBoxW(None, text, title, flags | 0x50000)  # MB_TOPMOST | MB_SETFOREGROUND


def close_notices() -> bool:
    """このプロセスが出したままの知らせ (「見つかりませんでした」など) を閉じる。1 つでもあれば True。"""
    found: list[int] = []
    pid, name = ctypes.c_ulong(), ctypes.create_unicode_buffer(16)

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    def visit(h, _):
        user32.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(pid))
        user32.GetClassNameW(ctypes.c_void_p(h), name, 16)
        if pid.value == os.getpid() and name.value == "#32770":  # MessageBox
            found.append(h)
        return 1

    user32.EnumWindows(visit, None)
    for h in found:
        user32.PostMessageW(ctypes.c_void_p(h), 0x0010, None, None)  # WM_CLOSE
    return bool(found)


def short(s: str, n: int = 160) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def choose(cands: list[Cand], raw: str, raise_event: threading.Event, settings: Callable[[], None] | None = None) -> Cand | None:
    """候補の一覧を出し、選ばれた物を返す (閉じたら None)。raise_event が立ったら一覧を前に出す。settings: 設定画面を出す処理。"""
    import tkinter as tk

    picked: list[Cand] = []
    root = tk.Tk()
    root.title("パスを開く")
    set_icon(root)
    root.attributes("-topmost", True)
    font = ("Yu Gothic UI", 10)
    tk.Label(root, text="コピーした文字: " + short(raw), font=font, anchor="w",
             justify="left", wraplength="600p").pack(fill="x", padx=12, pady=(12, 4))
    tk.Label(root, text="どれを開きますか？ (数字キー・ダブルクリック・Enter で開く / Esc で閉じる)",
             font=font, anchor="w").pack(fill="x", padx=12)
    lb = tk.Listbox(root, width=120, height=min(len(cands), MAX_CANDIDATES), font=font,
                    activestyle="dotbox", selectmode="browse")
    for i, c in enumerate(cands, 1):
        tag = "  [ファイル]" if c.is_file else ""
        note = f"  ({c.note})" if c.note else ""
        lb.insert("end", f"{i}. {c.path}{tag}{note}")
    lb.pack(fill="both", expand=True, padx=12, pady=(4, 8))
    bottom = tk.Frame(root)
    bottom.pack(fill="x", padx=12, pady=(0, 12))
    lb.selection_set(0)
    lb.activate(0)

    def done(idx: int | None) -> None:
        if idx is not None and 0 <= idx < len(cands):
            picked.append(cands[idx])
        root.destroy()

    def on_enter(_e=None):
        sel = lb.curselection()
        done(sel[0] if sel else 0)

    def to_settings() -> None:
        done(None)
        settings()

    tk.Button(bottom, text="開く", font=font, width=10, command=on_enter).pack(side="right")
    tk.Button(bottom, text="閉じる", font=font, width=10, command=lambda: done(None)).pack(side="right", padx=8)
    if settings:
        tk.Button(bottom, text="キーを変える…", font=font, command=to_settings).pack(side="left")

    def bring_front() -> None:
        root.deiconify()
        root.lift()
        root.focus_force()
        lb.focus_set()

    def poll() -> None:
        if raise_event.is_set():
            raise_event.clear()
            bring_front()
        root.after(200, poll)

    lb.bind("<Double-Button-1>", on_enter)
    root.bind("<Return>", on_enter)
    root.bind("<Escape>", lambda _e: done(None))
    for k in range(1, min(len(cands), 9) + 1):
        root.bind(f"<KeyPress-{k}>", lambda _e, k=k: done(k - 1))
    root.after(30, bring_front)
    root.after(200, poll)
    root.mainloop()
    return picked[0] if picked else None
