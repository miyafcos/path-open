"""クリップボードの崩れたパスを直してエクスプローラーで開く (はじめのキーは Ctrl+Alt+O・設定画面で変えられる)。

使い方:
  PathOpen.exe                 ダブルクリック: 入っていなければ入れる (確認あり)・新しい版なら入れ替える・
                               同じ版が入っていれば設定画面を開く
  PathOpen.exe --settings      設定画面 (いまのキー・キーを変える・はじめのキーに戻す・この PC から外す)
  PathOpen.exe --install       入れる (%LOCALAPPDATA%\\PathOpen に写し、自動起動・スタートメニューとデスクトップの「パスを開く の設定」・
                               「設定 > アプリ」の一覧に載せて起動)。--yes で確認を省く
  PathOpen.exe --uninstall     常駐を止め、自動起動・スタートメニュー・デスクトップ・アプリの一覧から外す (入れたフォルダは残す)。--yes で確認を省く
  PathOpen.exe --quit          動いている常駐を止める
  PathOpen.exe --serve         常駐してホットキーと、Ctrl + C の 2 回押しを待つ (画面の右下にアイコンを出す。クリックで設定画面)
  PathOpen.exe --resolve TEXT [--out FILE]   候補を JSON で出す (開かない)
  PathOpen.exe --open TEXT     1 回だけ直して開く
  (Python から動かすときは pythonw -X utf8 path_open.py <同じ引数>)

設定ファイル path_open.json を exe (または このスクリプト) と同じフォルダに置くと、探す場所などを足せる (無くても動く):
  {"roots": [{"path": "X:\\\\", "strong": true}], "anchors": [{"name": "…", "path": "X:\\\\"}],
   "rewrites": [{"from": "…", "to": "X:"}], "detect": {"dropbox": true, "google_drive": true, "fixed_drives": true},
   "log": "%LOCALAPPDATA%\\\\PathOpen\\\\path_open.log", "log_paths": false}

キーは %LOCALAPPDATA%\\PathOpen\\settings.json に保存する (設定画面と画面の部品は path_open_settings.py)。
使ったことのない共有サーバー (\\\\サーバー名\\…) には、使う人が「OK」を押すまでつながない (path_open_servers.py)。
パスを直す処理は path_open_resolver.py にある。ここは常駐・クリップボード・画面・ログ・入れる/外す。
フォルダと確かめられた物だけを os.startfile で開き、それ以外は explorer /select で場所を見せる (ファイルを実行しない)。
ログにはクリップボードの文字も開いたパスも残さない (長さとハッシュの頭・件数・種類だけ。log_paths が true の PC だけパスも残す)。
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from contextlib import contextmanager, suppress
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import path_open_double as dbl
import path_open_resolver as rs
import path_open_servers as servers
import path_open_settings as st
from path_open_files import (_is_admin, _k32, _text_digest, desktop_dir, double_click_action, drop_old, enable_startup_entry,
                             make_shortcut, name_exists, read_shortcuts, register_uninstall, restore_old, same_file, stage_exe, swap_exe,
                             uninstall_registered, unregister_uninstall)
from path_open_pick import choose, close_notices, message, read_clipboard, short as _short
from path_open_resolver import Cand, dead_volumes, resolve, should_auto_open
from path_open_tray import Tray

APP_NAME = "PathOpen"
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable if FROZEN else __file__).resolve().parent
CONFIG_NAME = "path_open.json"
EXE_NAME = "PathOpen.exe"
LNK_NAME = "PathOpen Hotkey.lnk"
MENU_LNK_NAME = "パスを開く の設定.lnk"  # スタートメニューとデスクトップの入口
KEY_HINT = "\n\n(キーを変えるときは、画面の右下の「パスを開く」のアイコンを押してください。見当たらないときは「∧」の中にあります)"
MUTEX_NAME = "Local\\PathOpenHotkey"
SETUP_MUTEX_NAME = "Local\\PathOpenSetup"  # 入れる・外すの途中
QUIT_EVENT_NAME = "Local\\PathOpenQuit"
READY_EVENT_NAME = "Local\\PathOpenReady"  # キーを登録して待ち受けている間だけある
INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA") or rs.HOME) / APP_NAME
SETTINGS_PATH = INSTALL_DIR / "settings.json"  # キー (設定画面で変える) と、つないでよい共有サーバー
LOG_PATH = INSTALL_DIR / "path_open.log"  # 設定の log で変えられる
STATUS_PATH = INSTALL_DIR / "status.json"  # 常駐が起動したときの結果 (ready・key_busy) と時刻
LOG_MAX_BYTES = 1_000_000
DETACHED_PROCESS = 0x00000008
LAUNCH_WAIT_SECONDS = 20.0
UPDATE_WAIT_SECONDS = 60.0  # 入れ替えた直後 (初めての exe はウイルス検査で遅いことがある)。過ぎたら前の版に戻す
LAUNCHED_ENV = "PATH_OPEN_LAUNCHED"  # 設定画面などから起動した常駐の目印 (キーが使えないときの画面は起動した側が出す)
MB_YESNO, MB_ICONERROR, MB_ICONQUESTION, MB_ICONWARNING, MB_DEFBUTTON2, IDYES = 0x4, 0x10, 0x20, 0x30, 0x100, 6

user32 = ctypes.windll.user32 if os.name == "nt" else None
kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None
_MUTEX = None  # 常駐の二重起動を防ぐハンドル (プロセスが終わるまで持つ)
_QUIT = None  # --quit から止めるためのイベント
_READY = None  # 待ち受けている間だけ持つイベント (入れる側・設定画面が「動いている」を確かめる)
_BUSY = threading.Lock()  # 1 回分の処理 (解決・一覧) が動いている間は取られている
_ASKING = threading.Lock()  # 「終了しますか？」を出している間は取られている
_RAISE = threading.Event()  # 処理中にもう一度押されたら、一覧を前に出す
_QUIET, _NEXT = threading.Event(), threading.Event()  # 2 回押しの分を、まだ画面を出さずに探している間・その間にキーが押された
LOG_PATHS = False  # 設定の log_paths が true なら、開いたパスもログに残す (ふだんは残さない)
HOTKEY: st.Hotkey = st.DEFAULT_HOTKEY  # main で settings.json から読む


# ---------------------------------------------------------------- 設定・ログ

def load_config() -> dict:
    p = APP_DIR / CONFIG_NAME
    if not p.exists():
        return {}
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))
        return cfg if isinstance(cfg, dict) else {}
    except Exception as e:
        log("config_error", error=type(e).__name__)
        return {}


def apply_config(cfg: dict) -> None:
    global LOG_PATH, LOG_PATHS
    LOG_PATHS = cfg.get("log_paths") is True
    try:
        rs.configure(cfg)
    except Exception as e:
        log("config_error", error=type(e).__name__)
        rs.configure({})
    if isinstance(cfg.get("log"), str):
        LOG_PATH = Path(os.path.expandvars(os.path.expanduser(cfg["log"])))


def _paths(**kw) -> dict:
    """ログに入れるパス。案件名や氏名が入るので、設定で log_paths を true にした PC だけ残す。"""
    return kw if LOG_PATHS else {}


def _trace(n: int = 2000) -> str:
    """例外の場所。例外の文にはパスが入ることがあるので、log_paths が true でなければ種類と番号だけにする。"""
    if LOG_PATHS:
        return traceback.format_exc()[-n:]
    typ, e, tb = sys.exc_info()
    where = " < ".join(f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_tb(tb)))
    return f"{typ.__name__ if typ else ''} {getattr(e, 'winerror', None) or getattr(e, 'errno', None) or ''} {where}"[:n]


def log(event: str, **kw) -> None:
    with suppress(Exception):
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX_BYTES:
            os.replace(LOG_PATH, LOG_PATH.with_suffix(".log.1"))
        row = {"at": datetime.now().isoformat(timespec="seconds"), "event": event, **kw}
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- クリップボード・開く・画面

_LAST_LAUNCH: threading.Thread | None = None  # 1 回だけ動かす --open が、開き終わる前に終わらないように待つ


def _launch_folder(path: str, as_dir: bool = True) -> threading.Thread:
    """フォルダを開く (as_dir でなければ、実行せずに場所を見せる)。止まりかけのドライブで常駐が待たされないよう、別スレッドで呼ぶ。
    開く直前にもう一度確かめる (一覧を出している間に、同期で同じ名前のファイルに変わった・動いた物のため)。
    開けなかったときは、理由とやり直し方を 1 回だけ画面に出す。結果のログはここだけで書く。"""
    def run() -> None:
        try:
            if not servers.allowed(path):
                raise PermissionError("使ったことのない共有サーバーです。")
            if as_dir and os.path.isdir(path):
                os.startfile(path)
            elif os.path.exists(path):
                subprocess.Popen(f'"{os.environ["SystemRoot"]}\\explorer.exe" /select,"{path}"')  # Windows のパスに " は入らない
            else:
                raise FileNotFoundError("見つかりません。移動したか、名前が変わったかもしれません。")
            log("launched", **_paths(path=path))
            servers.remember(path)
        except Exception as e:
            log("open_failed", trace=_trace(800), **_paths(path=path))
            message(f"開けませんでした。\n\n{path}\n\n{_short(str(e), 200)}\n\n"
                    f"パスをもう一度コピーして、{HOTKEY.label} を押すと、探し直します。", flags=MB_ICONWARNING)
    global _LAST_LAUNCH
    _LAST_LAUNCH = threading.Thread(target=run, daemon=True)
    _LAST_LAUNCH.start()
    return _LAST_LAUNCH


def open_in_explorer(c: Cand) -> None:
    with suppress(Exception):
        user32.AllowSetForegroundWindow(-1)
    _launch_folder(c.path, c.is_dir)


def handle(text: str, interactive: bool = True, agreed: str = "", quick: int = 0) -> str:
    """1 回分の処理。agreed: つなぐと選ばれて探し直すときの、そのサーバー名 (ほかの場所で見つかった物は一覧で確かめる)。
    quick: Ctrl + C を 2 回で呼ばれたときの dbl.worth の値。1 (パスかもしれない) なら、書かれた階層が 2 つ以上見つかったときだけ画面を出す。"""
    t0 = time.monotonic()
    digest = _text_digest(text)
    if not text.strip():
        if interactive:
            message("コピーした文字がありません。\n\n"
                    f"開きたいパスを選んでコピーしてから、{HOTKEY.label} を押してください。" + KEY_HINT)
        log("empty")
        return "empty"
    cands = resolve(text)
    elapsed = round(time.monotonic() - t0, 2)
    found = {"text": digest, "n": len(cands), "kinds": [f"{c.kind}:{c.score}" for c in cands], "elapsed": elapsed,
             **_paths(cands=[c.path for c in cands])}
    dead = dead_volumes()
    auto = bool(cands) and should_auto_open(cands) and (not agreed or servers.host_of(cands[0].path) == agreed)
    silent = not interactive or (quick == 1 and not any(c.depth >= 2 and c.kind not in ("partial", "server") for c in cands))
    if quick and (auto or not silent):
        dbl.take_front()
        _QUIET.clear()
    if not cands:
        log("not_found", text=digest, n_dead=len(dead), elapsed=elapsed, **_paths(dead=dead))
        if not silent:
            extra = f"\n\n応答しなかったため探していないドライブ: {', '.join(dead)}" if dead else ""
            extra += servers.SIGN_IN_HINT if agreed else servers.REFUSED_HINT if rs.strange(rs.parse_variants(text)) else ""
            message("このパスは見つかりませんでした。\n\n" + _short(text, 300) + extra + KEY_HINT)
        return "not_found"
    if auto:
        log("auto", **found)  # 開けたかどうかは launched・open_failed に出る
        open_in_explorer(cands[0])
        return "opened"
    if silent:
        log("ambiguous", **found)
        return "ambiguous"
    c = cands[0] if len(cands) == 1 and cands[0].kind == "server" else choose(cands, text, _RAISE, show_settings)
    if c and c.kind == "server":
        yes = servers.ask(c.path, message)
        log("server_asked", yes=yes, **found)
        return handle(text, agreed=servers.host_of(c.path)) if yes else "cancelled"
    if c:
        log("picked", at_row=cands.index(c), **found)
        open_in_explorer(c)
        return "picked"
    log("cancelled", **found)
    return "cancelled"


# ---------------------------------------------------------------- 常駐

def _worker(text: str | None = None, quick: int = 0) -> None:
    gc.disable()  # 一覧の画面の部品は、作ったこのスレッドで片付ける (ほかのスレッドの GC が片付けると、Tcl が常駐ごと落とす)
    try:
        handle(read_clipboard() if text is None else text, quick=quick)
    except Exception:
        log("error", trace=_trace())
    finally:
        gc.collect()
        gc.enable()
        again = quick and _QUIET.is_set() and _NEXT.is_set()
        _QUIET.clear()
        _BUSY.release()
    if again:  # 2 回押しでは黙って終わったので、キーの分をあらためて探す
        _fire()


def is_running() -> bool:
    return name_exists("OpenMutexW", MUTEX_NAME)


def is_ready() -> bool:
    """常駐がキーを登録して待ち受けているか。"""
    return name_exists("OpenEventW", READY_EVENT_NAME)


def _write_status(state: str) -> None:
    with suppress(Exception):
        STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATUS_PATH.write_text(json.dumps({"state": state, "at": time.time(), "pid": os.getpid(),
                                           "hotkey": HOTKEY.text()}) + "\n", encoding="utf-8")


def _read_status() -> dict:
    try:
        d = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def quit_running(timeout: float = 5.0) -> bool:
    """動いている常駐に止まるよう知らせ、止まるのを待つ。止まった (か、動いていなかった) なら True。"""
    k32 = _k32()
    h = k32.OpenEventW(0x0002, False, QUIT_EVENT_NAME)  # EVENT_MODIFY_STATE
    if not h:
        return not is_running()
    try:
        k32.SetEvent(h)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not is_running():
                return True
            time.sleep(0.1)
        return False
    finally:
        k32.CloseHandle(h)


def _busy_note() -> str:
    return (f"{HOTKEY.label} をほかのソフトが使っているため、パスを開く機能が動いていません。\n"
            "［キーを変える］を押して、別のキーにしてください。")


def _fire(text: str | None = None, quick: int = 0) -> None:
    """キーを押されたとき・右下のアイコンのメニューで選ばれたとき・Ctrl + C を 2 回押されたとき (text と quick がある)。"""
    with suppress(Exception):
        user32.AllowSetForegroundWindow(-1)
    # 「見つかりませんでした」などが出たままなら、閉じて次を探す。パスか分からない文字の 2 回押し (1) では、出ている画面に触らない
    if _BUSY.acquire(timeout=1 if quick != 1 and close_notices() else 0):
        _RAISE.clear()
        _NEXT.clear()
        (_QUIET.set if quick else _QUIET.clear)()
        threading.Thread(target=_worker, args=(text, quick), daemon=True).start()
    elif quick != 1:
        (_NEXT if _QUIET.is_set() else _RAISE).set()  # 一覧が出ていれば前に出す


def _ask_quit() -> None:
    if not _ASKING.acquire(blocking=False):
        return
    try:
        if message(f"パスを開く機能を終了しますか？\n\n終了すると、{HOTKEY.label} を押しても、フォルダが開かなくなります。\n"
                   "次に PC を起動するか、スタートメニューの「パスを開く の設定」を開くと、また使えるようになります。",
                   flags=MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2) == IDYES:
            _k32().SetEvent(_QUIT)
    finally:
        _ASKING.release()


def _tray() -> Tray:
    """画面の右下のアイコン。閉じたあとに、設定画面をどこから出すか迷わないように。"""
    icon = sys.executable if FROZEN else str(Path(__file__).with_name("path_open.ico"))
    return Tray(f"パスを開く ({HOTKEY.label})\nクリックすると設定が開きます", icon, sys.executable,
                [(f"コピーしたパスを開く ({HOTKEY.label})", _fire), ("キーを変える・設定…", show_settings), ("", None), ("終了", _ask_quit)],
                show_settings, log, dbl.DoubleCopy(lambda: st.load_double(SETTINGS_PATH), read_clipboard, _fire, log).copied).start()


def serve() -> int:
    from ctypes import wintypes as wt

    global _MUTEX, _QUIT, _READY
    launched = bool(os.environ.pop(LAUNCHED_ENV, ""))
    k32 = _k32()
    _MUTEX = k32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: もう 1 つ動いている
        return 0
    _QUIT = k32.CreateEventW(None, True, False, QUIT_EVENT_NAME)
    k32.ResetEvent(_QUIT)
    with suppress(Exception):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
    if not user32.RegisterHotKey(None, 1, HOTKEY.mods | st.MOD_NOREPEAT, HOTKEY.vk):
        log("register_failed", hotkey=HOTKEY.text(), error=kernel32.GetLastError())
        # 動いていない扱いにしてから (入れる側が「入れました」と出さないように)、その場でキーを変えられる設定画面を出す
        for h in (_QUIT, _MUTEX):
            k32.CloseHandle(h)
        _QUIT = _MUTEX = None
        _write_status("key_busy")
        if not launched:  # 設定画面などから起動されたときは、そちらが知らせる (画面を 2 つ出さない)
            open_settings(note=_busy_note(), launch=False)
        return 1
    _READY = k32.CreateEventW(None, True, True, READY_EVENT_NAME)
    _write_status("ready")
    if FROZEN:  # 入れ替えた直後は使われていて消せなかった、前の版の控え
        drop_old(INSTALL_DIR / EXE_NAME)
    roots = [r for r, _ in rs.current_roots()]
    log("start", pid=os.getpid(), hotkey=HOTKEY.text(), n_roots=len(roots), **_paths(exe=str(sys.executable), roots=roots))
    tray = _tray()
    msg = wt.MSG()
    handles = (ctypes.c_void_p * 1)(_QUIT)
    user32.MsgWaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.POINTER(ctypes.c_void_p), wt.BOOL, wt.DWORD, wt.DWORD]
    user32.MsgWaitForMultipleObjects.restype = wt.DWORD
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    try:
        while True:
            r = user32.MsgWaitForMultipleObjects(1, handles, False, 0xFFFFFFFF, 0x04FF)  # QS_ALLINPUT
            if r == 0:  # WAIT_OBJECT_0: --quit から止められた
                log("quit", pid=os.getpid())
                return 0
            if r == 0xFFFFFFFF:
                log("wait_failed", error=kernel32.GetLastError())
                return 1
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                if msg.message == WM_QUIT:
                    return 0
                if msg.message == WM_HOTKEY:
                    _fire()
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        user32.UnregisterHotKey(None, 1)
        tray.stop()


# ---------------------------------------------------------------- 入れる・外す

def _programs_dir() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def startup_lnk() -> Path:
    return _programs_dir() / "Startup" / LNK_NAME


def menu_lnk() -> Path:
    return _programs_dir() / MENU_LNK_NAME


def desktop_lnk() -> Path:
    return desktop_dir() / MENU_LNK_NAME


def _shortcut_target(lnk: Path) -> str:
    """今あるショートカットの起動先 (無ければ空)。"""
    return read_shortcuts([lnk])[0][0]


def _guarded(what: str, confirm: bool, fn) -> int:
    """入れる・外すの途中の失敗を、英語のエラー画面ではなく日本語の知らせとログにする。"""
    try:
        return fn()
    except SetupBusy as e:
        log(f"{what}_busy")
        if confirm:
            message(str(e), flags=MB_ICONWARNING)
        return 1
    except Exception as e:
        log(f"{what}_failed", trace=_trace())
        if confirm:
            verb = "入れる" if what == "install" else "外す"
            message(f"{verb}途中でうまくいきませんでした。\n\nPC を再起動してから、もう一度やり直してください。\n\n"
                    f"({type(e).__name__}: {_short(str(e), 200)})", flags=MB_ICONERROR)
        return 1


def _launch_target(mode: str = "--serve") -> tuple[Path, str, Path]:
    """起動する物・引数・作業フォルダ (exe なら入れた先の exe、スクリプトなら pythonw)。"""
    if FROZEN:
        return INSTALL_DIR / EXE_NAME, mode, INSTALL_DIR
    return Path(sys.executable).with_name("pythonw.exe"), f'-X utf8 "{Path(__file__).resolve()}" {mode}', APP_DIR


def _installed() -> bool:
    """入っているか。外したあとも exe は残るので、ショートカットもどちらか 1 つはあることを見る
    (開いたままの設定画面から、外した物を起動し直さないため)。"""
    if not FROZEN:
        return startup_lnk().exists()
    return (INSTALL_DIR / EXE_NAME).exists() and (startup_lnk().exists() or menu_lnk().exists())


def launch_resident(wait: float = LAUNCH_WAIT_SECONDS) -> str:
    """常駐を起動し、キーの登録まで済むのを待つ。"ready" (待ち受け中)・"key_busy" (キーをほかのソフトが使っている)・
    "timeout"・"none" (入っていない) のどれかを返す。ショートカットは通さない (引数が壊れていても起動できるように)。
    PYINSTALLER_RESET_ENVIRONMENT: これが無いと、設定画面から起動した常駐が設定画面の展開先を使い、設定画面を閉じたときに
    画面の部品 (Tcl/Tk) ごと消されて、一覧を出せなくなる。"""
    if not _installed():
        return "none"
    target, args, workdir = _launch_target("--serve")
    t0 = time.time()
    subprocess.Popen(f'"{target}" {args}', cwd=str(workdir), close_fds=True, creationflags=DETACHED_PROCESS,
                     env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", **{LAUNCHED_ENV: "1"}))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if is_ready():
            return "ready"
        got = _read_status()
        if got.get("state") == "key_busy" and float(got.get("at") or 0) >= t0:
            return "key_busy"
        time.sleep(0.1)
    return "ready" if is_ready() else "timeout"


def show_settings() -> None:
    """設定画面を別のプロセスで出す (右下のアイコン・常駐の一覧の［キーを変える］から)。"""
    try:
        user32.AllowSetForegroundWindow(-1)  # 設定画面が前に出られるように
    except Exception:
        pass
    target, args, workdir = _launch_target("--settings")
    subprocess.Popen(f'"{target}" {args}', cwd=str(workdir), close_fds=True, creationflags=DETACHED_PROCESS,
                     env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def restart_resident() -> bool:
    """常駐を起動し直す。待ち受けまで進んだら True (途中の例外も、進まなかったのと同じに扱う)。"""
    try:
        return quit_running() and launch_resident() == "ready"
    except Exception:
        log("restart_failed", trace=_trace(800))
        return False


class SetupBusy(Exception):
    pass


@contextmanager
def _setup_lock():
    """入れる・外すを同時に 2 つ動かさない (写しかけの exe を、もう 1 つが使わないように)。"""
    k32 = _k32()
    h = k32.CreateMutexW(None, False, SETUP_MUTEX_NAME)
    busy = ctypes.get_last_error() == 183
    try:
        if busy:
            raise SetupBusy("ほかの画面で、入れる・外す操作をしている途中です。終わってから、もう一度やり直してください。")
        yield
    finally:
        if h:
            k32.CloseHandle(h)


def _entries_complete(exe: Path) -> bool:
    """自動起動・スタートメニュー・アプリの一覧がそろい、入れた exe を正しい引数で指しているか (欠けていれば入れ直す)。"""
    lnks = [startup_lnk(), menu_lnk()]
    if not all(x.exists() for x in lnks):
        return False
    for (target, args), mode in zip(read_shortcuts(lnks), ("--serve", "--settings")):
        if os.path.normcase(target) != os.path.normcase(str(exe)) or args != _launch_target(mode)[1]:
            return False
    return not FROZEN or uninstall_registered(exe)


def install(confirm: bool, launch: bool = True, update: bool = False, repair: bool = False) -> int:
    """exe なら INSTALL_DIR に写し、自動起動・スタートメニュー・アプリの一覧を作り、起動する。
    スクリプトなら pythonw で同じことをする (アプリの一覧には載せない)。確認ありで入れたら、最後に設定画面を開く。"""
    return _guarded("install", confirm, lambda: _install(confirm, launch, update, repair))


def _install(confirm: bool, launch: bool, update: bool, repair: bool = False) -> int:
    question = ("パスを開く機能の一部が欠けています。入れ直しますか？" if repair else
                "新しい版のパスを開く機能に入れ替えますか？" if update else
                "パスを開く機能を、この PC に入れますか？\n\n"
                f"パスをコピーして {HOTKEY.label} を押すと、そのフォルダが開くようになります。\n"
                "PC を起動したときも自動で立ち上がります。")
    if confirm and message(question, flags=MB_YESNO | MB_ICONQUESTION) != IDYES:
        return 0
    if confirm and _is_admin() and message(
            "管理者として実行されています。\n\n"
            "このまま入れると、ふだん使っているアカウントでは動かないことがあります。"
            "PathOpen.exe を右クリックせずに、そのままダブルクリックして入れ直すことをおすすめします。\n\n"
            "このまま続けますか？", flags=MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) != IDYES:
        return 0
    target = _launch_target()[0]
    old = _shortcut_target(startup_lnk())
    if old and os.path.normcase(old) != os.path.normcase(str(target)):
        log("replace_other", **_paths(old=old, new=str(target)))
        if confirm and message(
                "この PC には、別の場所から動くパスを開く機能がすでに入っています。\n\n"
                f"今のもの: {old}\n\n"
                "新しいものに置き換えますか？ (今のものの設定は引き継ぎません)",
                flags=MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) != IDYES:
            return 0
    with _setup_lock():
        status = _put_in_place(target, launch)
    log("installed", status=status, update=update, repair=repair)
    if confirm:
        if status == "ready":
            open_settings(header="入れました。")
        elif status == "key_busy":
            open_settings(header="入れました。", note=_busy_note(), launch=False)
        elif status != "done":
            message({"stuck": "動いているパスを開く機能を止められませんでした。PC を再起動してから、もう一度入れてください。",
                     "rolled_back": "新しい版が動かなかったため、前の版に戻しました。\n\n"
                                    "PC を再起動してから、もう一度入れてください。",
                     "not_back": "新しい版が動かず、前の版にも戻せませんでした。\n\nPC を再起動してから、"
                                 "配られた PathOpen.exe をもう一度ダブルクリックしてください。",
                     "failed": "入れましたが、起動できませんでした。セキュリティソフトに止められたのかもしれません。\n\n"
                               "この画面の文を、渡してくれた人に伝えてください。",
                     "none": "入れましたが、入れた物が見つかりません。セキュリティソフトに消されたのかもしれません。\n\n"
                             "この画面の文を、渡してくれた人に伝えてください。",
                     }.get(status, "入れましたが、起動を確かめられませんでした。PC を再起動すると立ち上がります。"),
                    flags=MB_ICONWARNING)
    return 0 if status in ("ready", "done") else 1


def _put_in_place(target: Path, launch: bool) -> str:
    """写す・差し替える・登録する・起動する。launch_resident の値か "stuck" (今の常駐を止められない)・"done" (起動しない指定)・
    "failed" (起動できない)・"rolled_back" (新しい版が動かず、前の版に戻した)・"not_back" (戻せなかった) を返す。
    前の版の控え (….exe.old) は、新しい版が動いたのを確かめるまで消さない。"""
    staged = None
    if FROZEN and Path(sys.executable).resolve() != target.resolve():
        staged = stage_exe(Path(sys.executable), target)  # 止める前に写して照合 (失敗しても今の版は動いたまま)
    was_running = is_running()
    first = not (startup_lnk().exists() or menu_lnk().exists())
    if not quit_running():
        return "stuck"
    swapped = False  # 前の版の控えがあり、戻せる
    try:
        if FROZEN:
            if staged:
                swapped = swap_exe(staged, target)
            cfg_src, cfg_dst = APP_DIR / CONFIG_NAME, INSTALL_DIR / CONFIG_NAME
            if cfg_src.exists() and not cfg_dst.exists():  # 入れた先で直した設定は上書きしない
                shutil.copyfile(cfg_src, cfg_dst)
        for lnk, mode in ((startup_lnk(), "--serve"), (menu_lnk(), "--settings")):
            make_shortcut(lnk, *_launch_target(mode))
        if FROZEN:
            register_uninstall(target)
    except Exception:
        _go_back(target, swapped, was_running)
        raise
    try:
        if first or desktop_lnk().exists():  # 使う人が消したデスクトップのアイコンは、入れ替えのたびに作り直さない (残っていれば、今の版に向ける)
            make_shortcut(desktop_lnk(), *_launch_target("--settings"))
    except Exception:
        log("desktop_icon_failed", trace=_trace(800))
    log("entries", re_enabled=enable_startup_entry(LNK_NAME))
    if not launch:
        drop_old(target)
        return "done"
    try:
        status = launch_resident(UPDATE_WAIT_SECONDS if swapped else LAUNCH_WAIT_SECONDS)
    except Exception:
        log("launch_failed", trace=_trace(800))
        status = "failed"
    if status in ("ready", "key_busy"):
        drop_old(target)
    elif swapped:
        status = _go_back(target, swapped, True)
    return status


def _go_back(target: Path, swapped: bool, relaunch: bool) -> str:
    """入れ替えの途中でだめだったとき: 前の版に戻し、止めた常駐を起動し直す。戻せたら "rolled_back"、戻せないが
    起動し直したら新しい版が動いた (起動が遅かっただけ) ならその状態、どちらもだめなら "not_back"。"""
    back, status = True, ""
    try:
        if swapped:
            quit_running()
            restore_old(target)
    except Exception:
        log("go_back_failed", trace=_trace(800))
        back = False
    try:
        status = launch_resident() if relaunch else ""
        log("went_back", restored=swapped and back, status=status)
    except Exception:
        log("relaunch_failed", trace=_trace(800))
    return "rolled_back" if back else status if status in ("ready", "key_busy") else "not_back"


def uninstall(confirm: bool) -> int:
    return _guarded("uninstall", confirm, lambda: _uninstall(confirm))


def _remove_entries() -> bool:
    """常駐を止め、自動起動・スタートメニュー・デスクトップ・アプリの一覧から外す (入れたフォルダは残す)。止まったら True。"""
    with _setup_lock():
        stopped = quit_running()
        for lnk in (startup_lnk, menu_lnk, desktop_lnk):
            try:
                lnk().unlink(missing_ok=True)
            except OSError:
                if lnk is not desktop_lnk:  # デスクトップのアイコンだけが残っても、外せたことにする
                    raise
        if FROZEN:
            unregister_uninstall()
    log("uninstalled", stopped=stopped)
    return stopped


def _done_text(stopped: bool) -> str:
    if stopped:
        return f"外しました。もう {HOTKEY.label} を押しても、フォルダは開きません。"
    return "外しましたが、動いているものを止められませんでした。PC を再起動すると止まります。"


def _uninstall(confirm: bool) -> int:
    if confirm and message("パスを開く機能を、この PC から外しますか？", flags=MB_YESNO | MB_ICONQUESTION) != IDYES:
        return 0
    stopped = _remove_entries()
    if confirm:
        message(_done_text(stopped), flags=0x40 if stopped else MB_ICONWARNING)
    return 0 if stopped else 1


# ---------------------------------------------------------------- 設定画面

def _apply_hotkey(hk: st.Hotkey) -> str:
    """設定画面でキーを変えたとき。うまくいけば空、だめなら画面に出す文 (保存した値と動いている常駐を、前のキーに戻す)。"""
    global HOTKEY
    if not st.try_register(hk):
        return f"{hk.label} は、ほかのソフトが使っています。別のキーにしてください。"
    old = HOTKEY
    try:
        st.save_hotkey(SETTINGS_PATH, hk)
    except Exception as e:
        log("hotkey_save_failed", new=hk.text(), trace=_trace(800))
        return f"設定を保存できなかったため、キーを変えられませんでした ({type(e).__name__})。{old.label} のままです。"
    HOTKEY = hk
    log("hotkey_changed", old=old.text(), new=hk.text())
    if not _installed() or restart_resident():
        return ""
    HOTKEY = old  # 新しいキーで待ち受けられなかった
    try:
        st.save_hotkey(SETTINGS_PATH, old)
    except Exception:
        log("hotkey_save_failed", new=old.text(), trace=_trace(800))
        HOTKEY = st.load_hotkey(SETTINGS_PATH)  # 画面には、実際に保存されているキーを出す
        return (f"{hk.label} で起動できず、設定も元に戻せませんでした。"
                "PC を再起動してから、もう一度この画面でキーを変えてください。")
    back = restart_resident()
    log("hotkey_reverted", new=hk.text(), old=old.text(), back=back)
    if back:
        return f"{hk.label} で起動できなかったため、{old.label} に戻しました。もう一度試してください。"
    return f"{hk.label} で起動できず、{old.label} に戻しましたが動いていません。PC を再起動してください。"


def _uninstall_from_window() -> str:
    try:
        return _done_text(_remove_entries())
    except SetupBusy as e:
        return str(e)
    except Exception as e:
        log("uninstall_failed", trace=_trace())
        return f"外す途中でうまくいきませんでした。PC を再起動してから、もう一度やり直してください。({type(e).__name__})"


def open_settings(header: str = "", note: str = "", launch: bool = True) -> int:
    """設定画面を開く。常駐が止まっていれば起動し直す (launch=False のときはしない)。"""
    global HOTKEY
    if launch and not is_running():
        try:
            status = launch_resident()
        except Exception:
            log("launch_failed", trace=_trace(800))
            status = "timeout"
        note = {"ready": note, "key_busy": _busy_note(),
                "none": "パスを開く機能が入っていません。配られた PathOpen.exe をダブルクリックして入れてください。",
                }.get(status, "パスを開く機能が動いていません。PC を再起動してください。")
    with suppress(Exception):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    release = st.take_screen(replace=bool(header or note))
    if release:
        HOTKEY = st.load_hotkey(SETTINGS_PATH)
        st.SettingsWindow(HOTKEY, _apply_hotkey, _uninstall_from_window, header=header, note=note, ready=is_ready,
                          double=st.load_double(SETTINGS_PATH), set_double=lambda on: st.save_value(SETTINGS_PATH, "double_copy", on)).run()
        release()
    return 0


# ---------------------------------------------------------------- 入口

def main(argv: list[str] | None = None) -> int:
    if sys.stdout is None:  # 窓なしの exe では標準出力が無い
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if kernel32 is not None:  # 空のカード読み取り装置などで「ディスクを挿入してください」を出さない
        kernel32.SetErrorMode(0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--serve", action="store_true")
    g.add_argument("--settings", action="store_true")
    g.add_argument("--install", action="store_true")
    g.add_argument("--uninstall", action="store_true")
    g.add_argument("--quit", action="store_true")
    g.add_argument("--resolve", metavar="TEXT")
    g.add_argument("--open", metavar="TEXT")
    ap.add_argument("--out", metavar="FILE", help="--resolve の結果を書くファイル")
    ap.add_argument("--no-launch", action="store_true", help="--install で起動まではしない")
    ap.add_argument("--yes", action="store_true", help="--install・--uninstall で確認の画面を出さない")
    a = ap.parse_args(argv)
    global HOTKEY
    apply_config(load_config())
    HOTKEY, servers.STORE = st.load_hotkey(SETTINGS_PATH), SETTINGS_PATH
    if a.serve:
        return serve()
    if a.settings:
        return open_settings()
    if a.install:
        return install(confirm=not a.yes, launch=not a.no_launch)
    if a.uninstall:
        return uninstall(confirm=not a.yes)
    if a.quit:
        return 0 if quit_running() else 1
    if a.resolve is not None:
        t0 = time.monotonic()
        cands = resolve(a.resolve)
        body = json.dumps({"elapsed": round(time.monotonic() - t0, 2),
                           "auto_open": should_auto_open(cands),
                           "dead": dead_volumes(),
                           "roots": [r for r, _ in rs.current_roots()],
                           "candidates": [asdict(c) for c in cands]}, ensure_ascii=False, indent=1)
        if a.out:
            Path(a.out).write_text(body + "\n", encoding="utf-8")
        else:
            print(body)
        return 0 if cands else 4
    if a.open is not None:
        ok = handle(a.open, interactive=True) in ("opened", "picked")
        if _LAST_LAUNCH:
            _LAST_LAUNCH.join(30)
        return 0 if ok else 4
    # 引数なし (exe をダブルクリック)
    installed_exe = INSTALL_DIR / EXE_NAME
    installed = installed_exe.exists() and startup_lnk().exists()
    in_dir = APP_DIR.resolve() == INSTALL_DIR.resolve()
    same = installed and same_file(Path(sys.executable), installed_exe)
    try:
        complete = (in_dir or same) and installed and _entries_complete(installed_exe)
    except Exception:  # 確かめられなかった: 欠けているとは言えないので、設定画面は開けるようにする
        log("entries_check_failed", trace=_trace(800))
        complete = True
    action = double_click_action(FROZEN, in_dir, installed, same, complete)
    if action == "settings":
        return open_settings()
    return install(confirm=True, update=action in ("update", "repair"), repair=action == "repair")


if __name__ == "__main__":
    sys.exit(main())
