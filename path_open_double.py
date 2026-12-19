"""path_open の「Ctrl + C を 2 回続けて押すと開く」(Windows)。path_open.py の serve() から使う。

ふだんのキー入力は見ない。どこかでコピーがあると Windows から知らせ (WM_CLIPBOARDUPDATE) が届くので、そのあとの WATCH_SECONDS だけ、
C のキーがもう一度押されたかを見る。コピーした文字を読むのは、2 回目が押されたあとだけ。
同じ文字を 2 回コピーする癖の人もいるので、パスに見えない文字のときは何もしない (worth)。
"""
from __future__ import annotations

import ctypes
import re
import threading
import time
from typing import Callable

from path_open_parse import parse_variants

WATCH_SECONDS = 0.6  # 1 回目のコピーから、2 回目の C を待つ時間
SETTLE_SECONDS = 0.2  # 2 回目のコピーを、元のアプリが書き終わるまで待つ時間 (書いている途中に読むと、相手のコピーが失敗することがある)
SETTLE_MAX = 2.0
REST_SECONDS = 0.8  # 開いたあと、3 回目・4 回目を数えない時間
POLL_SECONDS = 0.01
CHATTER_SECONDS = 0.03  # これより短く離れただけなら、キーの接触の乱れとみなす
MAX_TEXT = 1000  # これより長い文は、文書をコピーしただけとみなす (キーを押せば開ける)
VK_SHIFT, VK_CONTROL, VK_ALT, VK_C, VK_X, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x43, 0x58, 0x5B, 0x5C

# はっきりパスと分かる書き方: ドライブ (「A:￥1,000」は金額)・共有サーバー (数式の「1\\2\\3」は違う)・file: や Dropbox の URL・Mac のパス。
# Mac 版 (path_open_mac.js の SURE_RE) と同じにする
SURE_RE = re.compile(
    r"(?:^|[^A-Za-z])[A-Za-z]:(?:[\\/＼／](?![A-Za-z]+\{)|[¥￥](?![0-9０-９]{1,3}[,，][0-9０-９]{3}|[0-9０-９]+(?:円|[\s、。)）」』/／]|$)))"
    r"|(?:^|[^A-Za-z0-9\\{}&$)\]])(?:\\\\|¥¥|￥￥)(?:wsl\$|(?![0-9]+[\\¥￥])[A-Za-z0-9\u3041-\u30ff\u3005\u4e00-\u9fff][A-Za-z0-9\u3041-\u30ff\u3005\u4e00-\u9fff._-]+)[\\¥￥](?![^\\¥￥\n]*[{}])[^\s\\¥￥]"
    r"|(?:^|[^A-Za-z])(?:file|smb|cifs)://"
    r"|https?://(?:www\.)?dropbox\.com/home"
    r"|(?:^|[^A-Za-z0-9._~/\\-])(?:/(?:Users|Volumes)/|~/)\S", re.I | re.M)


def worth(text: str) -> int:
    """2 回コピーされた文字を、パスとして扱ってよいか。0: 何もしない・1: パスかもしれない (「国語/数学」も「数学/13_進行マップ」も入る。
    書かれた階層が 2 つ以上見つかったときだけ出す)・2: はっきりパスと分かる書き方 (見つからないときも知らせる)。"""
    if len(text) > MAX_TEXT:
        return 0
    forms = [p for p in parse_variants(text) if p.pathlike and not p.cut]
    if forms and SURE_RE.search(text):
        return 2
    return int(any(len(p.comps) >= 2 and any(not c.isdigit() for c in p.comps) for p in forms))  # 「2026/12/19」は日付


def _down(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


def _ctrl_only() -> bool:
    return _down(VK_CONTROL) and not any(map(_down, (VK_SHIFT, VK_ALT, VK_LWIN, VK_RWIN)))


def _serial() -> int:
    """クリップボードが書き換わるたびに増える番号。"""
    return ctypes.windll.user32.GetClipboardSequenceNumber()


def take_front() -> None:
    """開いたフォルダや一覧が、ほかの画面の後ろに出ないようにする。登録したキーを押されたときと違い、そのままでは前に出す権利が無い。
    動かないマウスの入力を 1 つ送ると、権利がこのプログラムに移る。"""
    size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28  # INPUT (全部 0: 動かない・何も押さないマウス)
    ctypes.windll.user32.SendInput(1, (ctypes.c_byte * size)(), size)


class DoubleCopy:
    """copied を、コピーの知らせが届くたびに呼ぶ。on: この機能を使う設定か。read: コピーした文字。fire: 開く処理 (文字, worth の値)。"""

    def __init__(self, on: Callable[[], bool], read: Callable[[], str], fire: Callable[[str, int], None], log: Callable[..., None]):
        self.on, self.read, self.fire, self.log = on, read, fire, log
        self._watching = threading.Lock()  # 見ている間・開いた直後は取られている
        self._notice = threading.Event()  # 見ている間に、次の知らせが届いた

    def copied(self) -> None:
        """すぐ戻る (待つのは別のスレッド)。スレッドは同時に 1 本だけ。"""
        self._notice.set()
        if self._watching.acquire(blocking=False):
            try:
                threading.Thread(target=self._run, daemon=True).start()
            except RuntimeError as e:  # スレッドを作れない。次のコピーでまた試す
                self._watching.release()
                self.log("double_error", error=type(e).__name__)

    def _run(self) -> None:
        try:
            if self.pressed_again() and self.on():
                self.settle()
                text = self.read()
                kind = worth(text)
                if kind:
                    self.fire(text, kind)
                time.sleep(REST_SECONDS)
        except Exception as e:
            self.log("double_error", error=type(e).__name__)
        finally:
            self._watching.release()

    def pressed_again(self) -> bool:
        """Ctrl + C でコピーされてから、C が一度離れて、Ctrl といっしょにもう一度押されたか。押しっぱなしは数えない (離れないため)。
        1 回目は、知らせが届いたときに Ctrl が押されている物だけ。選ぶだけでコピーするアプリ・右クリックのコピー・Ctrl + X のあとに
        Ctrl + C を 1 回押しただけのときは、その Ctrl + C を 1 回目として数え直す。"""
        self._notice.set()
        first, up, end = False, None, time.monotonic() + WATCH_SECONDS  # up: C が離れた時刻
        while (now := time.monotonic()) < end:
            c = _down(VK_C)
            if self._notice.is_set():
                self._notice.clear()
                if not first and _ctrl_only() and not _down(VK_X):
                    first, up, end = True, None if c else now - CHATTER_SECONDS, now + WATCH_SECONDS
            if not c:
                up = now if up is None else up
            elif up is not None:
                if first and now - up >= CHATTER_SECONDS and _ctrl_only():
                    return True
                up = None
            time.sleep(POLL_SECONDS)
        return False

    def settle(self) -> None:
        """2 回目のコピーが済むまで待つ (書き換えが SETTLE_SECONDS の間止まるまで)。"""
        start = still = time.monotonic()
        last = _serial()
        while (now := time.monotonic()) - still < SETTLE_SECONDS and now - start < SETTLE_MAX:
            time.sleep(POLL_SECONDS)
            if (n := _serial()) != last:
                last, still = n, time.monotonic()
