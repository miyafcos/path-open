"""path_open の共有サーバー (\\\\サーバー名\\…) のうち、自動でつないでよい物の見分け (Windows)。

Windows は、共有サーバーのパスがあるかを確かめるだけで、そのサーバーへサインインの情報 (NTLM のハッシュ) を送ることがある。
知らない相手に送らないよう、次のどれかに当たる物のほかは、ファイルシステムの呼び出しを出さない (止めるのは path_open_fs.submit)。
  - この PC のエクスプローラーで開いたことのある共有・ネットワークドライブの共有 (レジストリの記録。サーバー名と共有名の組で見る)
  - ユーザーのフォルダや、設定ファイルの探す場所がある共有
  - 使う人が「つなぐ」を選んだサーバー (開けたら settings.json の "servers" に残し、次からは聞かない)
コピーした文字は他人から届いた物のことがあるので、確認の画面に出す前に、紛らわしい文字を外す (shown・HOST_RE)。
"""
from __future__ import annotations

import json
import os
import re
import string
import time
import unicodedata
from pathlib import Path

from path_open_settings import save_value

CACHE_SECONDS = 2.0  # レジストリの記録を使い回す秒数 (1 回の解決で何百回も読まない)
# 使う人に「つなぎますか」と聞いてよいサーバー名: 英数字 (ASCII だけ) と、ひらがな・カタカナ・漢字 (「総務PC」など)。
# ほかの文字は、別の名前に見せかけられる (点の無い i・全角の英字など) ので聞かない
_CH = "A-Za-z0-9\u3041-\u3096\u30a1-\u30fa\u30fc\u3005\u4e00-\u9fff"
HOST_RE = re.compile(rf"(?=.{{1,253}}\Z)(?:[{_CH}](?:[{_CH}._-]*[{_CH}])?(?:@(?:[Ss][Ss][Ll]|[0-9]{{1,5}})){{0,2}}|wsl\$)")
MOUNTS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\MountPoints2"
# 大文字小文字は ASCII だけをそろえる (casefold は ſ→s・ß→ss のように、別の名前を同じにしてしまう)
_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
SIGN_IN_HINT = ("\n\n共有サーバーにサインインが要るときは、先にエクスプローラーのアドレス欄にサーバーの場所 (\\\\サーバー名\\共有名) を入れて"
                "サインインしてから、もう一度開いてください。")
REFUSED_HINT = ("\n\nサーバー名に使えない文字があるため、共有サーバーの中は調べていません。"
                "知っているサーバーのときは、エクスプローラーで開いてください。")

STORE: Path | None = None  # つないでよいサーバーを残すファイル (path_open.py が settings.json を入れる)
_OWN: set[tuple[str, str]] = set()  # ユーザーのフォルダ・設定ファイルの探す場所がある共有
_AGREED: set[str] = set()  # 「つなぐ」を選ばれたサーバー (このプログラムが動いている間)
_CACHE: tuple[float, set[tuple[str, str]], set[str]] | None = None


def _parts(path: str) -> list[str]:
    """\\\\サーバー\\共有\\… の [サーバー名, 共有名, …] (書かれたまま)。共有サーバーのパスでなければ空。"""
    p = path.replace("/", "\\")
    return [x for x in p[2:].split("\\") if x] + ["", ""] if p.startswith("\\\\") else []


def share_of(path: str) -> tuple[str, str] | None:
    """見比べるための (サーバー名, 共有名)。共有サーバーのパスでなければ None。"""
    got = _parts(path)
    return (got[0].translate(_LOWER), got[1].translate(_LOWER)) if got else None


def host_of(path: str) -> str:
    """見比べるためのサーバー名。共有サーバーのパスでなければ空。"""
    return (share_of(path) or ("", ""))[0]


def _odd(share: tuple[str, str]) -> bool:
    """\\\\?\\…・\\\\.\\… や、共有名が「..」の物。見分けをすり抜けるおそれがあるので、いつも使わない。"""
    return share[0] in ("?", ".", "..", "") or share[1] in (".", "..")


def own(paths: list[str]) -> None:
    """ユーザーのフォルダ・設定ファイルの探す場所。"""
    _OWN.clear()
    _OWN.update(s for s in map(share_of, paths) if s)


def _visited() -> set[tuple[str, str]]:
    """エクスプローラーで開いたことのある共有と、ネットワークドライブの共有 (レジストリを読むだけで、つながない)。"""
    if os.name != "nt":
        return set()
    import winreg as wr

    def names(key) -> list[str]:
        return [wr.EnumKey(key, i) for i in range(wr.QueryInfoKey(key)[0])]

    found: list[str] = []
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, MOUNTS_KEY) as k:  # ##サーバー名#共有名
            found += [n.replace("#", "\\") for n in names(k) if n.startswith("##") and n.count("#") >= 3]
    except OSError:
        pass
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, "Network") as k:
            for n in names(k):  # ドライブ文字
                try:
                    with wr.OpenKey(k, n) as d:
                        found.append(str(wr.QueryValueEx(d, "RemotePath")[0]))
                except OSError:
                    pass
    except OSError:
        pass
    return {s for s in map(share_of, found) if s}


def _saved() -> set[str]:
    try:
        got = json.loads(STORE.read_text(encoding="utf-8-sig"))["servers"]
        return {s.translate(_LOWER) for s in got if isinstance(s, str) and HOST_RE.fullmatch(s)} if isinstance(got, list) else set()
    except Exception:  # ファイルが無い・読めない・中身が違う: 残した物は無いとみなす
        return set()


def allowed(path: str) -> bool:
    """このパスへの呼び出しを出してよいか。共有サーバーでなければ、いつでもよい。"""
    global _CACHE
    share = share_of(path)
    if share is None:
        return True
    if _odd(share):
        return False
    if _CACHE is None or time.monotonic() - _CACHE[0] > CACHE_SECONDS:
        _CACHE = (time.monotonic(), _visited(), _saved())
    return share in _OWN or share in _CACHE[1] or share[0] in _AGREED or share[0] in _CACHE[2]


def askable(path: str) -> bool:
    """自動ではつながないが、使う人に「つなぎますか」と聞いてよい共有か。"""
    got = _parts(path)
    return bool(got and got[1] and HOST_RE.fullmatch(got[0])) and not _odd(share_of(path)) and not allowed(path)


def agree(path: str) -> None:
    """使う人が「つなぐ」を選んだ。"""
    _AGREED.add(host_of(path))


def remember(path: str) -> None:
    """開けたサーバーを残す (次に PC を起動したときも聞かないように)。残せなくても、開いた結果には響かせない。"""
    host = host_of(path)
    if host in _AGREED and STORE is not None:
        try:
            save_value(STORE, "servers", sorted(_saved() | {host}))
        except Exception:
            pass


def shown(path: str, n: int = 160) -> str:
    """画面に出す形。改行・文字の向きを変える文字・見えない文字は「?」にし、続く空白は 1 つにする
    (アプリの説明のような文を、パスの中に紛れ込ませないため)。"""
    s = "".join("?" if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") else c for c in path)
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 1] + "…"


def ask(path: str, message) -> bool:
    """初めての共有サーバーへつないでよいかを聞く。message: path_open.message (文, flags)。
    「はい」「いいえ」だと、文字を打っている途中に出たときに Y のキーだけで進むので、「OK」「キャンセル」にする。"""
    yes = message("このアプリで初めて開く共有サーバーです。つなぎますか？\n\n"
                  f"サーバー名:  {_parts(path)[0]}\n場所:  {shown(path)}\n\n"
                  "つなぐと、Windows のサインインの情報 (暗号化されたもの) が、このサーバーに送られることがあります。\n"
                  "会社などでふだん使っている、知っているサーバーのときだけ「OK」を押してください。",
                  flags=0x1 | 0x30 | 0x100) == 1  # MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2 (キャンセルが既定)、IDOK
    if yes:
        agree(path)
    return yes
