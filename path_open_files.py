"""path_open の入れる・外すで使う部品 (Windows): exe の差し替え、ショートカット、「設定 > アプリ」の一覧。path_open.py から使う。"""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

DISPLAY_NAME = "パスを開く"
# 「設定 > アプリ」の一覧に載せる場所 (exe で入れたときだけ)
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PathOpen"
# タスク マネージャーの「スタートアップ アプリ」で無効にされたかどうかが入る場所
STARTUP_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"
COPY_RETRY_SECONDS = 15.0  # 1 本の exe は、止めたあとも展開役が少しのあいだ exe を握っている
CREATE_NO_WINDOW = 0x08000000


# ---------------------------------------------------------------- Windows の API・ログの文字

def _k32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    for name in ("CreateMutexW", "OpenMutexW", "CreateEventW", "OpenEventW"):
        getattr(k32, name).restype = ctypes.c_void_p
    for name in ("SetEvent", "ResetEvent", "CloseHandle"):
        getattr(k32, name).argtypes = [ctypes.c_void_p]
    return k32


def name_exists(opener: str, name: str) -> bool:
    """その名前の Mutex・イベントがあるか (opener は OpenMutexW か OpenEventW)。"""
    k32 = _k32()
    h = getattr(k32, opener)(0x00100000, False, name)  # SYNCHRONIZE
    if h:
        k32.CloseHandle(h)
    return bool(h)


def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _text_digest(text: str) -> dict:
    """ログにはクリップボードの文字を残さない (パスワードの可能性がある)。長さとハッシュの頭だけ。"""
    return {"len": len(text), "sha256": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]}


# ---------------------------------------------------------------- ショートカット

def _powershell(script: str, **env: str) -> str:
    """PowerShell を 1 回動かして出力を返す (パスは環境変数で渡し、引用の崩れを避ける)。失敗は例外にする。"""
    r = subprocess.run([os.environ["SystemRoot"] + r"\System32\WindowsPowerShell\v1.0\powershell.exe",
                        "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script],
                       env=dict(os.environ, **env), check=True, timeout=60, creationflags=CREATE_NO_WINDOW,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return r.stdout.decode("utf-8", "replace")


def desktop_dir() -> Path:
    """デスクトップのフォルダ (OneDrive に移されていれば、その場所)。PATH_OPEN_DESKTOP は試験用の差し替え。"""
    if os.environ.get("PATH_OPEN_DESKTOP"):
        return Path(os.environ["PATH_OPEN_DESKTOP"])
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) != 0 or not buf.value:  # CSIDL_DESKTOPDIRECTORY
        raise OSError("デスクトップの場所が分かりません")
    return Path(buf.value)


def make_shortcut(lnk: Path, target: Path, args: str, workdir: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    icon = Path(__file__).with_name("path_open.ico")  # スクリプトで動かすとき。exe は自分のアイコンが出る
    _powershell("$s = New-Object -ComObject WScript.Shell; $l = $s.CreateShortcut($env:PO_LNK); "
                "$l.TargetPath = $env:PO_TARGET; $l.Arguments = $env:PO_ARGS; $l.WorkingDirectory = $env:PO_WD; "
                "$l.Description = 'PathOpen'; if ($env:PO_ICON) { $l.IconLocation = $env:PO_ICON }; $l.Save()",
                PO_ICON=str(icon) if icon.exists() else "",
                PO_LNK=str(lnk), PO_TARGET=str(target), PO_ARGS=args, PO_WD=str(workdir))


def read_shortcuts(lnks: list[Path]) -> list[tuple[str, str]]:
    """ショートカットの (起動先, 引数)。無い物は空。確かめられなかったときは例外 (無い・違うとは区別する)。"""
    if not any(x.exists() for x in lnks):
        return [("", "")] * len(lnks)
    out = _powershell("$s = New-Object -ComObject WScript.Shell; foreach ($p in $env:PO_LNKS.Split('|')) { "
                      "if (Test-Path -LiteralPath $p) { $l = $s.CreateShortcut($p); "
                      "[Console]::WriteLine($l.TargetPath + '|' + $l.Arguments) } else { [Console]::WriteLine('|') } }",
                      PO_LNKS="|".join(str(x) for x in lnks))
    rows = [ln.partition("|") for ln in out.splitlines()]
    if len(rows) != len(lnks):
        raise OSError("ショートカットを読めませんでした")
    return [(a.strip(), b.strip()) for a, _, b in rows]


def double_click_action(frozen: bool, in_install_dir: bool, installed: bool, same: bool,
                        complete: bool = True) -> str:
    """引数なしで開かれたときにすること: settings / repair (同じ版で入口が欠けている) / install / update。"""
    if not frozen:
        return "install"
    if in_install_dir or (installed and same):
        return "settings" if complete else "repair"
    return "update" if installed else "install"


# ---------------------------------------------------------------- exe の差し替え

def same_file(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return hashlib.sha256(a.read_bytes()).digest() == hashlib.sha256(b.read_bytes()).digest()
    except OSError:
        return False


def _retry(fn, wait: float):
    """古い常駐を止めた直後は展開役が exe を握っているので、PermissionError の間はくり返す。"""
    deadline = time.monotonic() + wait
    while True:
        try:
            return fn()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def _old(dst: Path) -> Path:
    return dst.with_name(dst.name + ".old")


def stage_exe(src: Path, dst: Path, wait: float = COPY_RETRY_SECONDS) -> Path:
    """同じフォルダの別名 (….exe.new) に全部写して、中身を照合する。容量不足などはここで分かり、入っている版は壊れない。
    copyfile はダウンロードの印 (Zone.Identifier) を写さないので、入れた exe で警告が出ない。"""
    tmp = dst.with_name(dst.name + ".new")
    dst.parent.mkdir(parents=True, exist_ok=True)
    _retry(lambda: shutil.copyfile(src, tmp), wait)
    if not same_file(src, tmp):
        raise OSError("写した exe の中身が元と合いません")
    return tmp


def swap_exe(tmp: Path, dst: Path, wait: float = COPY_RETRY_SECONDS) -> bool:
    """写して照合した exe に差し替える。差し替えに失敗したら、前の版を元の名前に戻す。
    前の版は ….exe.old に残し (新しい版が動いたら drop_old で消す)、前の版があったときは True を返す。"""
    def swap() -> bool:
        had = dst.exists()
        if had:
            os.replace(dst, _old(dst))
        try:
            os.replace(tmp, dst)
        except OSError:
            if had:
                os.replace(_old(dst), dst)
            raise
        return had

    return _retry(swap, wait)


def restore_old(dst: Path, wait: float = COPY_RETRY_SECONDS) -> None:
    _retry(lambda: os.replace(_old(dst), dst), wait)


def drop_old(dst: Path) -> None:
    """前の版の控えを消す (まだ使われていて消せないときは、次に常駐が起動したときに消す)。"""
    try:
        _old(dst).unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------- レジストリ (自分のアカウントの所だけ)

def enable_startup_entry(name: str) -> bool:
    """タスク マネージャーで自動起動を無効にされていたら有効に戻す (入れ直したときに立ち上がるように)。戻したら True。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            data, typ = winreg.QueryValueEx(k, name)
            if typ == winreg.REG_BINARY and data and data[0] & 1:  # 先頭が奇数 (03 など) なら無効
                winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, b"\x02" + bytes(11))
                return True
    except OSError:
        pass
    return False


def _uninstall_texts(exe: Path) -> dict[str, str]:
    return {"DisplayName": DISPLAY_NAME, "DisplayIcon": str(exe), "InstallLocation": str(exe.parent),
            "UninstallString": f'"{exe}" --uninstall'}


def register_uninstall(exe: Path) -> None:
    """「設定 > アプリ」の一覧に載せる (そこから外せるように)。"""
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, text in _uninstall_texts(exe).items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, text)
        for name, num in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", max(1, exe.stat().st_size // 1024))):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, num)


def uninstall_registered(exe: Path) -> bool:
    """アプリの一覧に、外すのに要る値が全部そろっているか。"""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            return all(str(winreg.QueryValueEx(k, name)[0]).casefold() == text.casefold()
                       for name, text in _uninstall_texts(exe).items())
    except OSError:
        return False


def unregister_uninstall() -> bool:
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        return True
    except OSError:
        return False
