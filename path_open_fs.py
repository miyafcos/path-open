"""path_open のファイルシステムの呼び出し: 1 回ごとの時間の上限と、応答しない所を休む仕組み。

呼び出しは全部 daemon スレッドで動かし、時間内に返らなければ「あるか無いかが分からない」(Clock.unknown) に数える。
応答しないドライブは DEAD_SECONDS のあいだ外す。Windows とホームのドライブは外さず、応答しなかったフォルダ (か一覧) だけを休む。
使ったことのない共有サーバー (\\\\サーバー名\\…) への呼び出しは出さない (path_open_servers.py)。
"""
from __future__ import annotations

import concurrent.futures as cf
import os
import threading
import time
import unicodedata

import path_open_servers as servers

HOME = os.path.expanduser("~")

CALL_TIMEOUT = 3.0  # 1 回のファイルシステム呼び出しの上限
PROBE_TIMEOUT = 1.5  # ROOTS が応答するかの確認の上限
DEAD_SECONDS = 60.0  # 応答しなかったドライブを外しておく時間
DEAD_MIN_WAIT = 1.0  # これ未満しか待てなかった時間切れでは、ドライブを外さない
TOTAL_TIMEOUT = 10.0  # 1 回の解決全体の上限
MAX_CALLS = 400  # 1 回の解決で出すファイルシステム呼び出しの上限
MAX_PENDING = 256  # 終わっていないファイルシステム呼び出しのスレッドの上限 (応答しない所で増え続けないように)

_DEAD: dict[str, float] = {}  # ドライブ → この時刻 (monotonic) まで探す先から外す
# Windows・ホームのドライブの中で応答しなかったフォルダ (Dropbox のオンラインだけのフォルダなど) → この時刻まで呼ばない
_DEAD_PATHS: dict[str, float] = {}
# 一覧 (listdir) だけが応答しなかったフォルダ。下のフォルダは名前を指定すれば見られることがあるので、一覧だけを休む
_DEAD_LISTS: dict[str, float] = {}


def volume(path: str) -> str:
    if path.startswith("\\\\"):
        parts = [x for x in path[2:].split("\\") if x]
        return ("\\\\" + "\\".join(parts[:2])).casefold()
    return path[:2].upper()


def dead_path(path: str) -> bool:
    if not _DEAD_PATHS:
        return False
    now, k = time.monotonic(), path.casefold().rstrip("\\") + "\\"
    return any(until > now and k.startswith(p) for p, until in list(_DEAD_PATHS.items()))


def alive(path: str) -> bool:
    return _DEAD.get(volume(path), 0.0) <= time.monotonic() and not dead_path(path)


# Windows とホームのドライブは外さない (主な探す場所が全部ここにあり、一時の遅れで 60 秒探せなくなるため)。
# その代わり、応答しなかったフォルダだけを外す
NEVER_DEAD = {volume(HOME), (os.environ.get("SystemDrive") or "C:")[:2].upper()}


def mark_dead(path: str, folder_too: bool = True) -> None:
    v = volume(path)
    if v not in NEVER_DEAD:
        _DEAD[v] = time.monotonic() + DEAD_SECONDS
    elif folder_too:
        _DEAD_PATHS[path.casefold().rstrip("\\") + "\\"] = time.monotonic() + DEAD_SECONDS


def mark_list_dead(path: str) -> None:
    if volume(path) in NEVER_DEAD:
        _DEAD_LISTS[path.casefold().rstrip("\\")] = time.monotonic() + DEAD_SECONDS
    else:
        mark_dead(path)


def list_dead(path: str) -> bool:
    return _DEAD_LISTS.get(path.casefold().rstrip("\\"), 0.0) > time.monotonic()


def dead_volumes() -> list[str]:
    now = time.monotonic()
    return sorted(v for v, until in _DEAD.items() if until > now)


class Clock:
    def __init__(self, total: float = TOTAL_TIMEOUT):
        self.deadline = time.monotonic() + total
        self.calls = 0
        self.index: dict[str, dict[str, str] | None] | None = None  # 探す場所ごとの直下の名前 (root_index)
        self.truncated = False  # 名前が多すぎて、途中までしか比べていないフォルダがあった
        self.main: set[str] = set()  # 主な探す場所 (会社の Dropbox など) のドライブ
        self.dead_main = 0  # 応答しないので外している、主な探す場所を見なかった数
        self.memo: dict[tuple[str, str], object] = {}  # 1 回の解決の中で、同じ所を 2 回見ない (呼び出し → 答え)
        self.unknown = 0  # 時間切れ・応答しないフォルダで、あるか無いかが分からなかった数 (1 以上なら自動で開かない)

    def skip(self, path: str) -> bool:
        """応答しないので呼ばない場所か。フォルダ単位で外した所は「分からない」に数える
        (ドライブごと外した所は、主な探す場所のあるドライブだけ数える。抜いた USB などは数えない)。"""
        if _DEAD.get(volume(path), 0.0) > time.monotonic():
            self.dead_main += volume(path) in self.main
            return True
        if dead_path(path):
            self.unknown += 1
            return True
        return False

    def left(self) -> float:
        return min(CALL_TIMEOUT, self.deadline - time.monotonic())

    def take(self, k: int = 1) -> int:
        n = max(0, min(k, MAX_CALLS - self.calls))
        self.calls += n
        return n


class _Busy(Exception):
    """終わっていない呼び出しが多すぎて、新しい呼び出しを出さなかった。"""


_PENDING = 0
_PENDING_LOCK = threading.Lock()


def submit(fn, *args) -> cf.Future:
    """呼び出しごとに daemon スレッドで動かす。終わっていない物が MAX_PENDING 本あれば出さずに _Busy にする。
    fn の最初の引数はパス。使ったことのない共有サーバーなら呼ばない (あるかを見るだけで、サインインの情報が送られるため)。
    注: 応答しない所ではスレッドが残るが、その所は DEAD_SECONDS のあいだ呼ばず、総数も MAX_PENDING で止まる。"""
    global _PENDING
    fut: cf.Future = cf.Future()
    if not servers.allowed(args[0]):
        fut.set_exception(PermissionError("使ったことのない共有サーバー"))
        return fut
    with _PENDING_LOCK:
        if _PENDING >= MAX_PENDING:
            fut.set_exception(_Busy())
            return fut
        _PENDING += 1

    def run() -> None:
        global _PENDING
        try:
            fut.set_result(fn(*args))
        except BaseException as e:  # noqa: BLE001 - 呼び出し側で default に落とす
            fut.set_exception(e)
        finally:
            with _PENDING_LOCK:
                _PENDING -= 1

    threading.Thread(target=run, daemon=True).start()
    return fut


def call(clock: Clock, fn, path: str, default=None):
    memo = (fn.__name__, path)
    if memo in clock.memo:
        return clock.memo[memo]
    left = clock.left()
    if left <= 0 or clock.skip(path) or not clock.take():
        return default
    if fn is os.listdir and list_dead(path):
        clock.unknown += 1
        return default
    fut = submit(fn, path)
    try:
        clock.memo[memo] = fut.result(timeout=left)
        return clock.memo[memo]
    except cf.TimeoutError:
        clock.unknown += 1
        if left >= DEAD_MIN_WAIT:
            (mark_list_dead if fn is os.listdir else mark_dead)(path)
        return default
    except _Busy:
        clock.unknown += 1
        return default
    except Exception:
        return default


def many_exists(clock: Clock, paths: list[str]) -> dict[str, bool]:
    out = {p: False for p in paths}
    left = clock.left()
    todo = [p for p in dict.fromkeys(paths) if not clock.skip(p)]
    if left <= 0 or not todo:
        return out
    todo = todo[: clock.take(len(todo))]
    futs = {submit(os.path.exists, p): p for p in todo}
    done, not_done = cf.wait(futs, timeout=left)
    for f in done:
        try:
            out[futs[f]] = bool(f.result())
        except _Busy:
            clock.unknown += 1
        except Exception:
            pass
    clock.unknown += len(not_done)
    if left >= DEAD_MIN_WAIT:
        for f in not_done:
            mark_dead(futs[f])
    return out


def key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def root_index(clock: Clock, roots: list[tuple[str, bool]]) -> dict[str, dict[str, str] | None]:
    """探す場所ごとに 1 回だけ直下を listdir し、名前 (NFC・casefold) → 実際の名前 の表を作る。
    1 回の解決の中で使い回すので、探す場所が多くても呼び出しは 1 か所 1 回で済む。
    一覧が取れなかった場所は None (存在確認に戻す)。"""
    if clock.index is not None:
        return clock.index
    idx: dict[str, dict[str, str] | None] = {r: None for r, _ in roots}
    todo = [r for r in dict.fromkeys(r for r, _ in roots) if not clock.skip(r) and not list_dead(r)]
    left = clock.left()
    if left > 0 and todo:
        todo = todo[: clock.take(len(todo))]
        futs = {submit(os.listdir, r): r for r in todo}
        done, not_done = cf.wait(futs, timeout=left)
        for f in done:
            try:
                idx[futs[f]] = {key(n): n for n in f.result()}
            except _Busy:
                clock.unknown += 1
            except Exception:
                pass
        clock.unknown += len(not_done)
        if left >= DEAD_MIN_WAIT:
            for f in not_done:
                mark_list_dead(futs[f])
    clock.index = idx
    return idx


def first_hits(clock: Clock, roots: list[tuple[str, bool]], names: list[str]) -> dict[tuple[str, str], str]:
    """(探す場所, 名前) → 直下に実在する実際の名前。一覧の表で照合し、表が無い場所だけ存在確認をする。"""
    idx = root_index(clock, roots)
    out: dict[tuple[str, str], str] = {}
    ask: list[tuple[str, str]] = []
    for r, _ in roots:
        table = idx.get(r)
        for nm in names:
            if table is None:
                ask.append((r, nm))
            elif key(nm) in table:
                out[(r, nm)] = table[key(nm)]
    got = many_exists(clock, [join(r, [nm]) for r, nm in ask])
    for r, nm in ask:
        if got.get(join(r, [nm])):
            out[(r, nm)] = nm
    return out


_PROBING: dict[str, cf.Future] = {}  # 前の確認がまだ返っていない場所 (押すたびに同じ所を待たないように)


def probe(paths: list[str]) -> None:
    """ROOTS が応答するかを並べて確かめ、応答しないドライブを外す。"""
    for p in [p for p, f in _PROBING.items() if f.done()]:
        del _PROBING[p]
    todo = [p for p in dict.fromkeys(paths) if alive(p) and p not in _PROBING]
    futs = {submit(os.path.exists, p): p for p in todo}
    _done, not_done = cf.wait(futs, timeout=PROBE_TIMEOUT)
    for f in not_done:
        _PROBING[futs[f]] = f
        mark_dead(futs[f], folder_too=False)  # 一度の遅れで主な探す場所を 60 秒外さない (外すのはドライブだけ)


def join(base: str, comps: list[str]) -> str:
    if not comps:
        return base
    return base.rstrip("\\") + "\\" + "\\".join(comps)
