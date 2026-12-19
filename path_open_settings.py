"""path_open のキーの設定と設定画面 (Windows)。

キーは %LOCALAPPDATA%\\PathOpen\\settings.json に {"hotkey": "Ctrl+Alt+O"} の形で保存する
(同じファイルの "double_copy" は、Ctrl + C を 2 回続けて押しても開くか。無ければ開く。"servers" は、つないでよいと選ばれた
共有サーバー。path_open_servers.py)。
設定画面は、いまのキーを大きく見せ、「キーを変える」を押したあとに押されたキーの組み合わせをそのまま拾う。
使えるキー: Ctrl・Alt・Shift・Win のうち 2 つ以上 (Ctrl か Alt を含む) + 英字・数字・F1〜F12。
Ctrl+C のような 1 つだけの組み合わせは、コピーなどの普段の操作を奪うので使わせない。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DEFAULT_HOTKEY_TEXT = "Ctrl+Alt+O"
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
MOD_NAMES = (("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT), ("Win", MOD_WIN))
VK_MODIFIERS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
VK_ESCAPE = 0x1B
TEST_HOTKEY_ID = 0x7FFE
FONT = "Yu Gothic UI"
BG = "#ffffff"
TITLE = "パスを開く の設定"
SCREEN_MUTEX_NAME = "Local\\PathOpenSettings"  # 設定画面を出している間だけある


@dataclass(frozen=True)
class Hotkey:
    mods: int
    vk: int

    def text(self) -> str:
        """保存する形 (Ctrl+Alt+O)。"""
        return "+".join([n for n, m in MOD_NAMES if self.mods & m] + [key_name(self.vk)])

    @property
    def label(self) -> str:
        """画面に出す形 (Ctrl + Alt + O)。"""
        return self.text().replace("+", " + ")


def key_name(vk: int) -> str:
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x7B:
        return f"F{vk - 0x6F}"
    return ""


def _vk_of(name: str) -> int | None:
    name = name.strip().upper()
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name)
    if name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 12:
        return 0x6F + int(name[1:])
    return None


def check(mods: int, vk: int | None) -> str:
    """使ってよい組み合わせなら空、だめなら理由 (画面にそのまま出す)。"""
    if vk is None or not key_name(vk):
        return "英字・数字・F1〜F12 のどれかのキーと組み合わせてください。"
    count = sum(1 for _n, m in MOD_NAMES if mods & m)
    if count < 2 or not mods & (MOD_CONTROL | MOD_ALT):
        return "Ctrl と Alt のように、2 つ以上のキーといっしょに押してください。(例: Ctrl + Alt + P)"
    return ""


def parse(text: str) -> Hotkey | None:
    parts = [p.strip() for p in str(text).split("+") if p.strip()]
    if not parts:
        return None
    names = {n.casefold(): m for n, m in MOD_NAMES}
    mods = 0
    for p in parts[:-1]:
        if p.casefold() not in names:
            return None
        mods |= names[p.casefold()]
    vk = _vk_of(parts[-1])
    return Hotkey(mods, vk) if vk is not None and not check(mods, vk) else None


DEFAULT_HOTKEY = parse(DEFAULT_HOTKEY_TEXT)


def load_double(path: Path) -> bool:
    """Ctrl + C を 2 回続けて押しても開くか (はじめは開く)。"""
    for _ in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig")).get("double_copy") is not False
        except (FileNotFoundError, ValueError, AttributeError):  # 無い・中身が壊れている
            return True
        except OSError:  # 設定画面が書き換えている途中
            time.sleep(0.05)
    return False  # 切ってあるかもしれないのに、開かない


def load_hotkey(path: Path) -> Hotkey:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return parse(data.get("hotkey", "")) or DEFAULT_HOTKEY
    except Exception:
        return DEFAULT_HOTKEY


def save_hotkey(path: Path, hk: Hotkey) -> None:
    save_value(path, "hotkey", hk.text())


def save_value(path: Path, name: str, value) -> None:
    """settings.json の 1 項目だけを書き換える (ほかの項目は残す)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):  # 無い・中身が壊れている。読めなかっただけのときは、ほかの項目を消さないように書かない
        data = {}
    data = data if isinstance(data, dict) else {}
    data[name] = value
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for left in range(9, -1, -1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # 常駐が読んでいる途中
            if not left:
                raise
            time.sleep(0.05)


def try_register(hk: Hotkey) -> bool:
    """そのキーを今この PC で登録できるか (ほかのソフトが使っていないか)。確かめたらすぐ外す。"""
    user32 = ctypes.windll.user32
    if not user32.RegisterHotKey(None, TEST_HOTKEY_ID, hk.mods | MOD_NOREPEAT, hk.vk):
        return False
    user32.UnregisterHotKey(None, TEST_HOTKEY_ID)
    return True


def pressed_mods() -> int:
    """いま押されている Ctrl・Alt・Shift・Win。"""
    state = ctypes.windll.user32.GetAsyncKeyState
    mods = 0
    for vks, m in (((0x11,), MOD_CONTROL), ((0x12,), MOD_ALT), ((0x10,), MOD_SHIFT), ((0x5B, 0x5C), MOD_WIN)):
        if any(state(v) & 0x8000 for v in vks):
            mods |= m
    return mods


def captured(vk: int, mods: int) -> tuple[Hotkey | None, str]:
    """キーを変える中に押されたキー → (決まったキー, 画面に出す文)。Ctrl などだけのときは (None, "") で待つ。"""
    if vk in VK_MODIFIERS:
        return None, ""
    reason = check(mods, vk)
    if reason:
        return None, reason
    return Hotkey(mods, vk), ""


# ---------------------------------------------------------------- 設定画面

def take_screen(replace: bool, wait: float = 15.0) -> Callable[[], None] | None:
    """設定画面を 1 枚だけにする (2 枚あると、片方が古いキーを見せる)。出してよければ、閉じたときに呼ぶ処理を返す。
    すでに出ていれば、前に出して None (replace なら、前の画面を閉じてから出す)。起動の途中なら、画面が出るまで待つ。"""
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = u.FindWindowW.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    end = time.monotonic() + wait
    while True:
        h = k.CreateMutexW(None, False, SCREEN_MUTEX_NAME)
        if ctypes.get_last_error() != 183 or time.monotonic() > end:  # 183: ERROR_ALREADY_EXISTS
            return lambda: k.CloseHandle(h)
        k.CloseHandle(h)
        w = u.FindWindowW("TkTopLevel", TITLE)
        if w and replace:
            u.PostMessageW(w, 0x0010, None, None)  # WM_CLOSE
        elif w:
            u.ShowWindow(w, 9)  # SW_RESTORE
            u.SetForegroundWindow(w)
            return None
        time.sleep(0.2)


def set_icon(root) -> None:
    """ウィンドウのアイコン (exe なら自分のアイコン、スクリプトなら隣の path_open.ico)。付けられなくても画面は出す。"""
    try:
        root.iconbitmap(default=sys.executable if getattr(sys, "frozen", False) else str(Path(__file__).with_name("path_open.ico")))
    except Exception:
        pass


def sample_path() -> str:
    """「試してみる」でコピーするパス (どの PC にもあるフォルダ)。"""
    docs = Path.home() / "Documents"
    return str(docs if docs.is_dir() else Path.home())


def write_clipboard(text: str) -> bool:
    """文字をコピーする。tkinter のコピーは、画面を閉じると中身が消えるので使わない。"""
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    for f in (k.GlobalAlloc, k.GlobalLock, u.SetClipboardData):
        f.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = k.GlobalFree.argtypes = u.OpenClipboard.argtypes = [ctypes.c_void_p]
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    data = ctypes.create_unicode_buffer(text)
    for _ in range(20):  # ほかのソフトが使っている間は開けない
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    h = k.GlobalAlloc(0x0002, ctypes.sizeof(data))  # GMEM_MOVEABLE
    try:
        ptr = k.GlobalLock(h) if h else None
        if not ptr:
            return False
        ctypes.memmove(ptr, data, ctypes.sizeof(data))
        k.GlobalUnlock(h)
        if u.EmptyClipboard() and u.SetClipboardData(13, h):  # CF_UNICODETEXT。渡せたら、あとは Windows が持つ
            h = None
            return True
        return False
    finally:
        if h:
            k.GlobalFree(h)
        u.CloseClipboard()


class SettingsWindow:
    """いまのキー・Ctrl + C を 2 回・キーを変える・はじめのキーに戻す・試してみる・この PC から外す・閉じる。"""

    def __init__(self, current: Hotkey, apply: Callable[[Hotkey], str], uninstall: Callable[[], str],
                 header: str = "", note: str = "", show: bool = True, ready: Callable[[], bool] = lambda: True,
                 double: bool = True, set_double: Callable[[bool], None] = lambda on: None):
        import tkinter as tk

        self.tk = tk
        self.current = current
        self.apply = apply
        self.uninstall = uninstall
        self.ready = ready  # いまのキーが使える状態か
        self.warning = note
        self.capturing = False
        self.root = root = tk.Tk()
        if not show:
            root.withdraw()
        root.title(TITLE)
        set_icon(root)
        root.resizable(False, False)
        root.configure(bg=BG)
        pad = {"padx": 24}
        if header:
            tk.Label(root, text=header, font=(FONT, 14, "bold"), fg="#1b6e2a", bg=BG).pack(
                anchor="w", pady=(20, 0), **pad)
        tk.Label(root, text="いまのキー", font=(FONT, 11), bg=BG).pack(anchor="w", pady=(16, 0), **pad)
        self.key_label = tk.Label(root, text=current.label, font=(FONT, 22, "bold"), bg=BG)
        self.key_label.pack(anchor="w", **pad)
        tk.Label(root, text="パスをコピーして、このキーを押すと、そのフォルダが開きます。",
                 font=(FONT, 11), bg=BG, justify="left").pack(anchor="w", pady=(4, 0), **pad)
        self.set_double, self.double = set_double, tk.BooleanVar(root, double)
        tk.Checkbutton(root, text="Ctrl を押したまま C を 2 回押しても開く (コピーを続けて 2 回)", font=(FONT, 11), bg=BG,
                       activebackground=BG, variable=self.double, command=self.change_double).pack(anchor="w", pady=(4, 12), padx=20)
        row = tk.Frame(root, bg=BG)
        row.pack(anchor="w", **pad)
        self.change_btn = tk.Button(row, text="キーを変える", font=(FONT, 11), width=14, command=self.start_capture)
        self.change_btn.pack(side="left")
        self.reset_btn = tk.Button(row, text=f"はじめのキー ({DEFAULT_HOTKEY.label}) に戻す", font=(FONT, 11),
                                   command=lambda: self.set_key(DEFAULT_HOTKEY))
        self.reset_btn.pack(side="left", padx=(8, 0))
        self.try_btn = tk.Button(row, text="試してみる", font=(FONT, 11), command=self.try_out)
        self.try_btn.pack(side="left", padx=(8, 0))
        welcome = bool(header) and not note
        if welcome:
            note = "「試してみる」を押すと、使い方をためせます。"
        # 案内の高さを固定する (文が変わってもウィンドウが動かないように)。幅はポイントで決め、画面の拡大率が変わっても同じ所で折り返す
        self.status = tk.Label(root, text=note, font=(FONT, 11), fg="#1b6e2a" if welcome else "#b00020", bg=BG, justify="left",
                               anchor="nw", wraplength="400p", height=3)
        self.status.pack(anchor="w", fill="x", pady=(12, 0), **pad)
        self.guide = tk.Label(root, font=(FONT, 11), bg="#eef4ff", justify="left", anchor="w", padx=12, pady=8, compound="left")
        try:
            self.icon = tk.PhotoImage(master=root, file=str(Path(__file__).with_name("path_open_icon.png")))  # 回収されないように持っておく
        except tk.TclError:
            self.icon = ""  # 絵が無くても、文だけで出す
        self.guide.pack(fill="x", pady=(8, 0), **pad)
        self.show_guide()
        bottom = tk.Frame(root, bg=BG)
        bottom.pack(fill="x", pady=(20, 20), **pad)
        tk.Button(bottom, text="この PC から外す", font=(FONT, 10), command=self.on_uninstall).pack(side="left")
        tk.Button(bottom, text="閉じる", font=(FONT, 11), width=10, command=root.destroy).pack(side="right")
        root.bind("<KeyPress>", self.on_key)
        root.minsize(580, 0)
        if show:
            root.attributes("-topmost", True)
            root.after(300, lambda: root.attributes("-topmost", False))
            root.after(50, root.focus_force)

    def show_guide(self) -> None:
        """この画面を次に出す方法。キーが動いていない間は、右下のアイコンも出ていない。"""
        if self.ready():
            self.guide.config(image=self.icon, text="  この画面は、パソコンの画面の右下にある、このアイコンを押すと出せます。\n"
                                                    "  見当たらないときは、時計の左のほうの「∧」を押すと出てきます。")
        else:
            self.guide.config(image="", text="この画面は、デスクトップかスタートメニューの「パスを開く の設定」から出せます。\n"
                                             "キーが動き出すと、画面の右下のアイコンからも出せるようになります。")

    def say(self, text: str, ok: bool = False) -> None:
        self.status.config(text=text, fg="#1b6e2a" if ok else "#b00020")

    def change_double(self) -> None:
        on = self.double.get()
        if self.capturing:
            self.stop_capture()
        try:
            self.set_double(on)
        except Exception as e:
            self.double.set(not on)
            self.say(f"設定を保存できませんでした ({type(e).__name__})。もう一度やり直してください。")
            return
        self.say("Ctrl + C を 2 回続けて押しても開くようにしました。" if on else
                 f"Ctrl + C を 2 回押しても開かないようにしました。{self.current.label} では、これまでどおり開きます。", ok=True)

    def start_capture(self) -> None:
        self.capturing = True
        self.key_label.config(text="(新しいキーを押してください)", fg="#555555")
        self.say("新しく使いたいキーを、いっしょに押してください。(例: Ctrl + Alt + P)\nやめるときは Esc を押します。",
                 ok=True)
        if self.root.winfo_viewable():  # 隠したまま組み立てたとき (テスト) はフォーカスを取らない
            self.root.focus_force()

    def stop_capture(self) -> None:
        self.capturing = False
        self.key_label.config(text=self.current.label, fg="#000000")

    def on_key(self, event) -> str | None:
        if not self.capturing:
            return None
        if event.keycode == VK_ESCAPE:
            self.stop_capture()
            self.say("")
            return "break"
        hk, msg = captured(event.keycode, pressed_mods())
        if hk is None:
            if msg:
                self.say(msg)
            return "break"
        self.stop_capture()
        self.set_key(hk)
        return "break"

    def set_key(self, hk: Hotkey) -> None:
        if self.capturing:  # キーを待っている間に「はじめのキーに戻す」を押されたとき
            self.stop_capture()
        if hk == self.current and self.ready():
            self.say(f"いまのキーと同じです ({hk.label})。", ok=True)
            return
        self.say("変えています…", ok=True)
        self.root.update_idletasks()
        try:
            err = self.apply(hk)
        except Exception as e:  # 保存先に書けないなど。前のキーのまま、もう一度試せる状態に戻す
            err = f"キーを変えられませんでした ({type(e).__name__})。{self.current.label} のままです。"
        if err:
            self.say(err)
            return
        self.current, self.warning = hk, ""
        self.key_label.config(text=hk.label, fg="#000000")
        self.say(f"{hk.label} に変えました。パスをコピーして、このキーを押してみてください。", ok=True)
        self.show_guide()

    def try_out(self) -> None:
        """ためしのパスをコピーして、キーを押してもらう。"""
        if self.capturing:
            self.stop_capture()
        if not self.ready():
            self.say(self.warning or "パスを開く機能が止まっています。この画面を閉じて、デスクトップかスタートメニューの"
                                     "「パスを開く の設定」を開くと、また動きます。")
            self.show_guide()
            return
        path = sample_path()
        if not write_clipboard(path):
            self.say("コピーできませんでした。もう一度「試してみる」を押してください。")
            return
        self.say(f"ためしのパス「{path}」をコピーしました。\n{self.current.label} を押してください。フォルダが開けば成功です。", ok=True)

    def on_uninstall(self) -> None:
        from tkinter import messagebox

        if not messagebox.askyesno("パスを開く", "パスを開く機能を、この PC から外しますか？", parent=self.root):
            return
        done = self.uninstall()
        messagebox.showinfo("パスを開く", done, parent=self.root)
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
