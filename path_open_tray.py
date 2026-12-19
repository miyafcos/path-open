"""path_open の画面の右下 (通知領域) のアイコン (Windows)。path_open.py の serve() から使う。

クリックで設定画面、右クリックでメニューを出す。専用のスレッドで動かす (タスクバーが応答しないときや、
メニューを開いたままのときも、キーの待ち受けを止めないため)。アイコンを出せなくても、キーはそのまま使える。
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes as wt
from typing import Callable

WM_DESTROY, WM_CLOSE, WM_CONTEXTMENU, WM_TIMER, WM_TRAY, WM_STOP = 0x0002, 0x0010, 0x007B, 0x0113, 0x8001, 0x8002
WM_CLIPBOARDUPDATE = 0x031D  # どこかでコピーがあった
NIN_SELECT, NIN_KEYSELECT = 0x0400, 0x0401  # クリック・キーボードで選んだとき (バージョン 4)
NIM_ADD, NIM_DELETE, NIM_SETVERSION = 0, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x80
ICON_ID = 0x504F  # 同じ exe (pythonw など) のほかのアイコンと区別する番号
CLASS_NAME = "PathOpenTray"
RETRY_MS = 3000  # タスクバーがまだ無い・応答しないときに、出し直すまでの時間
VISIBLE_TRIES = 5  # 「∧」から出す設定を、Windows が項目を作るまで試す回数
DOUBLE_CLICK_SECONDS = 1.5  # ダブルクリックで 2 回呼ばない
VISIBLE_KEY = r"Control Panel\NotifyIconSettings"  # Windows 11 の「その他のシステム トレイ アイコン」の設定

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT),
                ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128), ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


def _api():
    """ほかのモジュールの argtypes と混ざらないよう、別に読み込む。"""
    u, s, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shell32"), ctypes.WinDLL("kernel32")
    k.GetModuleHandleW.argtypes, k.GetModuleHandleW.restype = [wt.LPCWSTR], wt.HMODULE
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.CreateWindowExW.restype = wt.HWND
    u.DefWindowProcW.argtypes, u.DefWindowProcW.restype = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM], ctypes.c_ssize_t
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
    u.DestroyWindow.argtypes = u.SetForegroundWindow.argtypes = u.AddClipboardFormatListener.argtypes = [wt.HWND]
    u.SetTimer.argtypes, u.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, wt.LPVOID], [wt.HWND, ctypes.c_size_t]
    u.PrivateExtractIconsW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wt.HICON),
                                       ctypes.POINTER(wt.UINT), wt.UINT, wt.UINT]
    u.CreatePopupMenu.restype = wt.HMENU
    u.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    u.SetMenuDefaultItem.argtypes, u.DestroyMenu.argtypes = [wt.HMENU, wt.UINT, wt.UINT], [wt.HMENU]
    u.TrackPopupMenuEx.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
    s.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    return u, s, k


def keep_visible(exe: str) -> str:
    """Windows 11 は新しいアイコンを「∧」の中に隠すので、はじめの 1 回だけ、タスクバーに出す設定にする。
    使う人が出す・隠すを選んだあと (IsPromoted がある) は変えない。
    "changed" (変えた)・"kept" (もう決まっている)・"none" (まだ項目が無い) を返す。"""
    import winreg

    done = "none"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, VISIBLE_KEY) as top:
            names = [winreg.EnumKey(top, i) for i in range(winreg.QueryInfoKey(top)[0])]
            for name in names:
                with winreg.OpenKey(top, name, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
                    v = {n: d for n, d, _t in (winreg.EnumValue(k, i) for i in range(winreg.QueryInfoKey(k)[1]))}
                    if v.get("UID") != ICON_ID or not _same_path(str(v.get("ExecutablePath", "")), exe):
                        continue
                    if "IsPromoted" in v:
                        done = "kept" if done == "none" else done
                        continue
                    winreg.SetValueEx(k, "IsPromoted", 0, winreg.REG_DWORD, 1)
                    done = "changed"
    except OSError:  # Windows 10 には無い
        pass
    return done


def _same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(a) == os.path.normcase(b) or os.path.samefile(a, b)
    except OSError:
        return False


class Tray:
    """items: メニューの (文, 処理)。文が空なら区切り線。click: アイコンをクリックしたときの処理 (メニューでは太字になる)。
    copied: どこかでコピーがあるたびに呼ぶ処理 (path_open_double.py)。"""

    def __init__(self, tip: str, icon_file: str, exe: str, items: list[tuple[str, Callable[[], None] | None]],
                 click: Callable[[], None], log: Callable[..., None], copied: Callable[[], None] | None = None):
        self.tip, self.icon_file, self.exe, self.items, self.click, self.log = tip, icon_file, exe, items, click, log
        self.copied = copied
        self.hwnd: int | None = None
        self.shown = False
        self._tries = VISIBLE_TRIES
        self._clicked = -DOUBLE_CLICK_SECONDS
        self._up = threading.Event()  # ウィンドウができた (か、作れずに終わった)
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Tray":
        self._thread.start()
        return self

    def stop(self) -> None:
        """アイコンを消して終わる (消さずにプロセスが終わると、マウスを重ねるまで残って見える)。"""
        self._up.wait(2)
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_STOP, 0, 0)
        self._thread.join(2)

    def _run(self) -> None:
        inst = None
        try:
            self.u, self.s, k = _api()
            try:  # 起動したあとに画面の拡大率が変わっても、メニューをアイコンの所に出す (Windows 10 の 1703 より前には無い)
                self.u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except AttributeError:
                pass
            self._created = self.u.RegisterWindowMessageW("TaskbarCreated")  # エクスプローラーが起動し直したときに届く
            self._proc = WNDPROC(self._on_message)  # 回収されないように持っておく
            inst = k.GetModuleHandleW(None)
            self.u.RegisterClassW(ctypes.byref(WNDCLASSW(lpfnWndProc=self._proc, hInstance=inst, lpszClassName=CLASS_NAME)))
            self.hwnd = self.u.CreateWindowExW(0, CLASS_NAME, None, 0x80000000, 0, 0, 0, 0, None, None, inst, None)  # WS_POPUP (見えない)
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            if self.copied and not self.u.AddClipboardFormatListener(self.hwnd):  # ウィンドウを消すと、登録も消える
                self.log("clipboard_listen_failed", error=ctypes.get_last_error())
            icon, n = wt.HICON(), self.u.GetSystemMetrics(49)  # SM_CXSMICON
            self.u.PrivateExtractIconsW(self.icon_file, 0, n, n, ctypes.byref(icon), None, 1, 0)
            self._icon = icon
            self._up.set()  # タスクバーが応答しないときも、stop() を待たせない
            self._show()
            msg = wt.MSG()
            while self.u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self.u.TranslateMessage(ctypes.byref(msg))
                self.u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self.log("tray_failed", error=type(e).__name__)
        finally:
            self.hwnd = None
            self._up.set()
            if inst:
                self.u.UnregisterClassW(CLASS_NAME, inst)

    def _data(self) -> NOTIFYICONDATAW:
        return NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=ICON_ID, uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP,
                               uCallbackMessage=WM_TRAY, hIcon=self._icon, szTip=self.tip[:127], uVersion=4)

    def _show(self) -> None:
        d = self._data()
        self.s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(d))  # 前の分が残っていると、足せない
        self.shown = all(self.s.Shell_NotifyIconW(m, ctypes.byref(d)) for m in (NIM_ADD, NIM_SETVERSION))  # 片方でもだめなら出し直す
        self.u.SetTimer(self.hwnd, 1, RETRY_MS, None)

    def _on_message(self, hwnd, msg, wparam, lparam) -> int:
        try:
            if msg == WM_TRAY:
                event = lparam & 0xFFFF
                if event in (NIN_SELECT, NIN_KEYSELECT):
                    now = time.monotonic()
                    if now - self._clicked >= DOUBLE_CLICK_SECONDS:
                        self._clicked = now
                        self.click()
                elif event == WM_CONTEXTMENU:
                    self._menu(ctypes.c_short(wparam & 0xFFFF).value, ctypes.c_short(wparam >> 16 & 0xFFFF).value)
                return 0
            if msg == WM_CLIPBOARDUPDATE and self.copied:
                self.copied()
                return 0
            if msg == self._created:
                self._show()
                return 0
            if msg == WM_TIMER:
                self.u.KillTimer(hwnd, wparam)
                if not self.shown:
                    self._show()
                elif self._tries > 0:
                    self._tries -= 1
                    got = keep_visible(self.exe)
                    if got == "changed":
                        self.log("tray_promoted")
                    elif got == "none":
                        self.u.SetTimer(hwnd, 1, RETRY_MS, None)
                return 0
            if msg == WM_CLOSE:  # ほかのソフトから届いても、アイコンだけが消えないように
                return 0
            if msg == WM_STOP:
                self.s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data()))
                self.u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self.u.PostQuitMessage(0)
                return 0
        except Exception as e:
            self.log("tray_error", error=type(e).__name__)
            return 0
        return self.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self, x: int, y: int) -> None:
        m = self.u.CreatePopupMenu()
        try:
            for i, (text, act) in enumerate(self.items, 1):
                self.u.AppendMenuW(m, 0 if text else 0x800, i, text or None)  # 0x800: 区切り線
                if act and act == self.click:
                    self.u.SetMenuDefaultItem(m, i, 0)
            self.u.SetForegroundWindow(self.hwnd)  # これが無いと、ほかの所を押してもメニューが閉じない
            got = self.u.TrackPopupMenuEx(m, 0x0100 | 0x0002 | 0x0020, x, y, self.hwnd, None)  # 選ばれた番号を返す・右ボタンでも選べる・上に出す
            self.u.PostMessageW(self.hwnd, 0, 0, 0)
        finally:
            self.u.DestroyMenu(m)
        if got and self.items[got - 1][1]:
            self.items[got - 1][1]()
