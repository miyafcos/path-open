"""path_open のパスを直して探す処理 (Windows の画面・クリップボードを使わない部分)。

直し方 (ルールのみ・AI は使わない):
  1. 引用符・かっこ・句読点・file:///・Dropbox の Web URL・全角の区切り・「>」「→」区切りを整える
  2. 絶対パスで実在すれば開く
  3. チームのフォルダ名 (ANCHORS) の階層があれば、その後ろを決めた場所の下に当てる
  4. 先頭を 1 階層ずつ削り、ROOTS の各フォルダの下で実在するかを見る
     (他人の PC のパス・Mac のパス・途中から始まるパスをここで当てる)
  5. 実在する一番深いフォルダから、残りの階層を似た名前で補う (1 階層ずつ listdir)
  6. 最初の階層の前・最後の階層の後ろに付いた文 (「資料は」「に置きました」) を外した形も試す
1 と 6 の文字の整形は path_open_parse.py、名前の比べ方は path_open_names.py にある。ここは 2〜5 (ファイルシステムを見る部分) と、探す場所の自動探索。
クラウドのドライブ (X:・G: など) は 1 階層の listdir と存在確認だけにし、再帰では読まない。
探す場所の直下は 1 回の解決で 1 回だけ listdir し、名前の照合はメモリでする (探す場所が多くても呼び出しが増えない)。
応答しないドライブは fs.DEAD_SECONDS のあいだ探す先から外す (Windows とホームのドライブは外さない)。
使ったことのない共有サーバーのパスは、あるかを確かめずに kind="server" の候補として並べる (つなぐかは使う人が選ぶ)。
"""
from __future__ import annotations

import concurrent.futures as cf
import ctypes
import json
import math
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass

import path_open_fs as fs
import path_open_servers as servers
from path_open_fs import dead_volumes  # noqa: F401 - path_open.py が使う
from path_open_names import (FUZZY_CAP, FUZZY_MIN, WEAK_SCORE, _norm, dropped_matters,  # noqa: F401
                             near_names, only_text_before, similarity)
from path_open_parse import Parsed, _cut_variants, parse_variants

HOME = os.path.expanduser("~")
# 探す場所は (場所, 強い当たりか)。強い所は、先頭を削って後ろの 2 階層だけ一致したときも自動で開く。
# 設定ファイルの roots (DEFAULT_ROOTS) を先に、その PC で見つけた場所 (detect_roots) をあとに使う
DEFAULT_ROOTS: list[tuple[str, bool]] = []
# この名前の階層があれば、その後ろを右の場所の下に当てる (Slack・Mac・他人の PC の Dropbox のパス)
ANCHORS: list[tuple[str, str]] = []
# 会社の Dropbox のチームのフォルダ名 (Mac 版の ANCHOR_NAMES と同じ)。公式の Dropbox アプリの中にこの名前の
# フォルダがあれば、自動で ANCHORS と同じ扱いにし、その 1 階層下も探す場所にする (設定ファイルの無い PC 向け)。
# 下の 2 つは見本の名前。自分の会社の Dropbox に合わせて書き換える (Mac 版・テスト・golden_cases.json も同じ名前にする)
ANCHOR_NAMES = ("サンプル・カンパニー山田\u3000太郎",)
COMPANY_NAMES = ("サンプル・カンパニー合同会社",)  # 会社の Dropbox の名前。この階層があれば会社のパスと分かる
AUTO_ANCHORS: list[tuple[str, str]] = []  # detect_roots が見つけて入れる
LATE_DROPBOX: list[str] = []  # info.json にあるが、応答しなくて探す場所に入れられなかった Dropbox の場所
DROPBOX_KIND: dict[str, str] = {}  # Dropbox の場所 (casefold) → info.json の種類 ("business"・"personal"。名前で見つけた物は "")
FIRM_NOW: list[str] = []  # info.json の会社用 (business) のうち、今ある場所 (応答が遅い物を含む)
# 見せるときに書き換える頭 (シンボリックリンクの元の場所 → リンク先 など)
REWRITES: list[tuple[str, str]] = []
DETECT = {"dropbox": True, "google_drive": True, "fixed_drives": True}
GDRIVE_FOLDERS = ("マイドライブ", "My Drive", "共有ドライブ", "Shared drives")
DETECT_TTL = 300.0  # 見つけた場所を使い回す秒数 (ログオン直後は Google ドライブがまだ無いことがある)
DETECT_TIMEOUT = 1.5
LATE_TTL = 20.0  # 応答しない Dropbox があったときに、探し直すまでの秒数
MAX_DROPBOX_CHILDREN = 50

FINISH_TIMEOUT = 2.0  # 候補がフォルダかファイルかを確かめる上限
CLOUD_RE = re.compile(r"dropbox|googledrive|onedrive|マイドライブ|my drive", re.I)
# 同期先の一番上のフォルダの名前 (「印刷Dropbox資料」のように途中に入っているだけの物は違う)
SYNC_ROOT_RE = re.compile(r"(?:.*\s)?dropbox(?:\s?\(.*\))?|dropbox-.+|(?:google\s?drive|onedrive)(?:\s?-.+)?"
                          r"|マイドライブ|my drive|共有ドライブ|shared drives|cloudstorage", re.I)
MAX_SUFFIX = 12  # 先頭を削って当てるときに使う、後ろからの階層の数
MAX_CANDIDATES = 9
MAX_BASES = 4  # 似た名前で補う出発点の数
MAX_PARTIALS = 3
AUTO_OPEN_SCORE = 0.85
MAX_FUZZY_NAMES = 20000  # 似た名前を比べる 1 フォルダの名前の数の上限
UNSURE_NOTE = "応答の遅い場所があったため、確かめてから開きます"
WEAK_SUFFIX_SCORE = 0.8  # 弱い ROOTS で後ろの 2 階層だけ一致


@dataclass
class Cand:
    path: str
    kind: str  # exact | mapped | fuzzy | partial | server (使ったことのない共有サーバー。あるかは確かめていない)
    is_file: bool = False
    is_dir: bool = False
    score: float = 1.0
    note: str = ""
    depth: int = 0  # 実在を確かめた階層の数 (途中まで同士を比べる)
    firm: bool = False  # 書かれたパスそのもの・会社のフォルダの名前からの当て方で見つけた (時間切れがあっても確か)
    cautious: bool = False  # 当たったが、指定の親と違う・個人用などの理由で自動では開かない
    src: str = ""  # 文字のどこから作ったか (Parsed.src)
    full: bool = False  # 書かれた階層が、個人用でない強い場所で全部そろった


def _add_note(c: Cand, note: str) -> None:
    c.note = f"{c.note} / {note}" if c.note else note


def _hold(c: Cand, note: str) -> None:
    """自動では開かず、一覧で確かめてもらう。"""
    c.score = min(c.score, FUZZY_CAP)
    c.cautious = True
    _add_note(c, note)


def _under(path: str, base: str) -> bool:
    a, b = path.casefold().rstrip("\\"), base.casefold().rstrip("\\")
    return a == b or a.startswith(b + "\\")


# ---------------------------------------------------------------- 探す場所 (設定と自動の探索)

_DETECTED: tuple[float, list[tuple[str, bool]]] | None = None


def _dirpath(p: str) -> str:
    p = os.path.expandvars(os.path.expanduser(p))
    return p.rstrip("\\/") + "\\"


def configure(cfg: dict) -> None:
    """設定ファイル (path_open.json) の中身を当てる。無い項目は空・自動探索はすべて有効。"""
    global DEFAULT_ROOTS, ANCHORS, REWRITES, DETECT, _DETECTED
    DEFAULT_ROOTS = [(_dirpath(r["path"]), bool(r.get("strong", False))) for r in cfg.get("roots", [])]
    ANCHORS = [(a["name"], _dirpath(a["path"])) for a in cfg.get("anchors", [])]
    REWRITES = [(_dirpath(w["from"]).rstrip("\\"), _dirpath(w["to"]).rstrip("\\")) for w in cfg.get("rewrites", [])]
    DETECT = {k: bool(cfg.get("detect", {}).get(k, True)) for k in ("dropbox", "google_drive", "fixed_drives")}
    servers.own([HOME, *(r for r, _ in DEFAULT_ROOTS), *(a for _, a in ANCHORS), *(to for _, to in REWRITES)])
    _DETECTED = None
    LATE_DROPBOX.clear()
    FIRM_NOW.clear()


def _logical_drives() -> list[str]:
    """ある ドライブ文字 (I/O をしない)。"""
    if os.name != "nt":
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [chr(65 + i) for i in range(26) if mask >> i & 1]


def _drive_type(letter: str) -> int:
    return ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") if os.name == "nt" else 0


def _isdirs(paths: list[str], timeout: float = DETECT_TIMEOUT, late: list[str] | None = None) -> list[str]:
    """並べて isdir を見て、時間内に True と返った物だけ (元の順)。時間内に返らなかった物は late に足す。"""
    futs = {p: fs.submit(os.path.isdir, p) for p in dict.fromkeys(paths)}
    cf.wait(list(futs.values()), timeout=timeout)
    if late is not None:
        late += [p for p, f in futs.items() if not f.done()]
    return [p for p, f in futs.items() if f.done() and not f.exception() and f.result()]


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _dropbox_dirs() -> list[str]:
    """公式の Dropbox アプリの場所。info.json に書かれた場所があればそれだけを使う
    (ホームに残った古い「… Dropbox」フォルダを強い場所にしないため)。無いとき・会社用の場所が無くなっているとき
    (個人用だけが生きている) は、ホームの「… Dropbox」フォルダも見る。"""
    official: list[str] = []
    kinds: dict[str, str] = {}
    for base in (os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        try:
            with open(os.path.join(base, "Dropbox", "info.json"), encoding="utf-8") as f:
                info = json.load(f)
        except Exception:
            continue
        for kind, acct in info.items() if isinstance(info, dict) else []:
            if isinstance(acct, dict) and isinstance(acct.get("path"), str):
                official.append(acct["path"])
                kinds[acct["path"].rstrip("\\").casefold()] = str(kind)
    late: list[str] = []
    found = [p.rstrip("\\") for p in _isdirs(official, late=late)] if official else []
    LATE_DROPBOX[:] = late
    DROPBOX_KIND.clear()
    DROPBOX_KIND.update(kinds)
    out: list[str] = []
    for p in found:
        if not any(_same(p, q) for q in out):
            out.append(p)
    alive = {p.casefold() for p in out} | {p.rstrip("\\").casefold() for p in late}
    FIRM_NOW[:] = [p for p, k in kinds.items() if k == "business" and p in alive]
    firm_lost = "business" in kinds.values() and not FIRM_NOW
    if out and not firm_lost:
        return out
    by_name: list[str] = []
    try:
        for name in os.listdir(HOME):
            if name == "Dropbox" or name.startswith("Dropbox (") or name.endswith(" Dropbox"):
                by_name.append(os.path.join(HOME, name))
    except Exception:
        pass
    for p in _isdirs(by_name):
        if not any(_same(p, q) for q in out):
            out.append(p)
            if re.search(r"\((?:個人|personal)\)", p, re.I):
                DROPBOX_KIND[p.casefold()] = "personal"
    return out


def _scan_children(path: str) -> list[str]:
    return [e.path for e in os.scandir(path) if e.is_dir(follow_symlinks=False) and not e.is_symlink()
            and not getattr(e, "is_junction", lambda: False)()]


def _children_many(paths: list[str], late: list[str] | None = None) -> dict[str, list[str]]:
    """各フォルダの 1 階層下のフォルダを並べて取る (シンボリックリンク・ジャンクションは除く。
    リンク先のドライブが止まると巻き込まれるため)。時間内に返らなかった物・読めなかった物は空にし、late に足す。"""
    futs = {p: fs.submit(_scan_children, p) for p in dict.fromkeys(paths)}
    cf.wait(list(futs.values()), timeout=DETECT_TIMEOUT)
    out: dict[str, list[str]] = {}
    for p, f in futs.items():
        ok = f.done() and not f.exception()
        out[p] = sorted(f.result())[:MAX_DROPBOX_CHILDREN] if ok else []
        if not ok and late is not None:
            late.append(p)
    return out


def _children(path: str) -> list[str]:
    return _children_many([path])[path]


def detect_roots() -> list[tuple[str, bool]]:
    """この PC で探す場所を見つける: Dropbox (と 1 階層下)・Google ドライブ・ホーム・固定ドライブ。
    Dropbox の中に会社のチームのフォルダ (ANCHOR_NAMES) があれば AUTO_ANCHORS に入れ、その 1 階層下も探す場所にする。"""
    global AUTO_ANCHORS
    roots: list[tuple[str, bool]] = []
    auto: list[tuple[str, str]] = []
    drives = _logical_drives()
    fixed_all = [L for L in drives if _drive_type(L) == 3]  # 3 = 固定ディスク (ネットワーク・取り外しできる物は見ない)
    if DETECT["dropbox"]:
        dirs = _dropbox_dirs()
        kids = _children_many(dirs, LATE_DROPBOX)
        for d in dirs:
            roots.append((d + "\\", True))
            roots += [(c + "\\", True) for c in kids.get(d, [])]
        firm_dirs = [d for d in dirs if DROPBOX_KIND.get(d.casefold()) != "personal"]  # 個人用の中の同じ名前の控えは使わない
        for name in ANCHOR_NAMES:
            hit = [c for d in firm_dirs for c in kids.get(d, []) if _norm(os.path.basename(c)) == _norm(name)]
            # 無ければ、Dropbox の場所そのものがチームのフォルダの形 (info.json がチームのフォルダを指す)。
            # 結び付けるのは、名前がチームのフォルダと同じ場所か、会社用 (business) の場所だけ (個人用には結び付けない)
            named = [d for d in firm_dirs if _norm(os.path.basename(d)) == _norm(name)]
            selves = [d for d in dirs if DROPBOX_KIND.get(d.casefold()) == "business"]
            auto += [(name, d + "\\") for d in named + hit or selves]
            grand = _children_many(hit, LATE_DROPBOX)  # チームのフォルダが 1 階層下にあるときは、その下 (業務関係 など) も探す
            for h in hit:
                roots += [(c + "\\", True) for c in grand.get(h, [])]
    AUTO_ANCHORS = auto
    gdrive_letters: list[str] = []
    if DETECT["google_drive"]:
        cands = [f"{L}:\\{n}" for L in fixed_all for n in GDRIVE_FOLDERS]
        cands += [os.path.join(HOME, n) for n in GDRIVE_FOLDERS]
        for p in _isdirs(cands):
            roots.append((p + "\\", True))
            at_drive_top = len(p) > 3 and p[1:3] == ":\\" and "\\" not in p[3:]  # G:\マイドライブ (ホームの下は違う)
            if at_drive_top and p[0] not in gdrive_letters:
                gdrive_letters.append(p[0])
    roots.append((HOME.rstrip("\\") + "\\", False))
    roots += [(f"{L}:\\", False) for L in gdrive_letters]
    if DETECT["fixed_drives"]:
        fixed = [L for L in fixed_all if L not in gdrive_letters]
        roots += [(f"{L}:\\", False) for L in sorted(fixed, key=lambda L: L == "C")]  # C: は最後
    return roots


_REFRESH_LOCK = threading.Lock()
_REFRESHING = False


def _refresh_detected() -> None:
    global _DETECTED, _REFRESHING
    try:
        _DETECTED = (time.monotonic(), detect_roots())
    except Exception:
        pass
    finally:
        with _REFRESH_LOCK:
            _REFRESHING = False


def current_roots() -> list[tuple[str, bool]]:
    """設定の roots と見つけた場所を合わせる (同じ場所は先の物だけ)。
    見つけた場所は DETECT_TTL 秒使い回し、古くなったら別スレッドで探し直す (ホットキーを押した人を待たせない)。"""
    global _DETECTED, _REFRESHING
    det = _DETECTED
    if det is None:
        det = _DETECTED = (time.monotonic(), detect_roots())
    elif time.monotonic() - det[0] > (LATE_TTL if LATE_DROPBOX else DETECT_TTL):
        with _REFRESH_LOCK:
            start = not _REFRESHING
            _REFRESHING = True
        if start:
            threading.Thread(target=_refresh_detected, daemon=True).start()
    out: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for r, strong in DEFAULT_ROOTS + det[1]:
        if r.casefold() not in seen:
            seen.add(r.casefold())
            out.append((r, strong))
    return out


# ---------------------------------------------------------------- 似た名前

def _best_names(clock: fs.Clock, want: str, names: list[str]) -> list[tuple[float, str]]:
    """names を want と比べて点の高い順に並べる。名前がとても多いフォルダでも持ち時間を越えないよう、
    MAX_FUZZY_NAMES までにし、256 件ごとに期限を見る (打ち切ったら「分からない」に数える)。"""
    if len(names) > MAX_FUZZY_NAMES:  # 多すぎるときは、幅・濁点・記号だけの違いを先に全部の名前から拾う
        key, same, whole = _norm(want), [], True
        for k, n in enumerate(names):
            if k % 1024 == 1023 and time.monotonic() > clock.deadline:
                whole = False
                break
            if _norm(n) == key:
                same.append((similarity(want, n), n))
        if not (same and whole):
            clock.unknown += 1
            clock.truncated = True
        if same:
            return sorted(same, reverse=True)
    scored: list[tuple[float, str]] = []
    for k, n in enumerate(names[:MAX_FUZZY_NAMES]):
        if k % 256 == 255 and time.monotonic() > clock.deadline:
            clock.unknown += 1
            break
        scored.append((similarity(want, n), n))
    return sorted(scored, reverse=True)


def _fuzzy_descend(clock: fs.Clock, base: str, rest: list[str], depth_done: int) -> list[Cand]:
    """base の下を rest の名前で 1 階層ずつ補う。幅 3 のビームで探す。"""
    beam: list[tuple[str, float]] = [(base, 1.0)]
    for i, want in enumerate(rest):
        nxt: list[tuple[str, float]] = []
        for cur, sc in beam:
            names = fs.call(clock, os.listdir, cur, default=None)
            if not names:
                continue
            scored = _best_names(clock, want, names)
            if not scored or scored[0][0] < FUZZY_MIN:
                continue
            best = scored[0][0]
            floor = 0.999 if best >= 0.999 else max(FUZZY_MIN, best - 0.15)
            for s, n in scored[:3]:
                if s >= floor:
                    nxt.append((fs.join(cur, [n]), sc * s))
        if not nxt:
            if i == 0 and depth_done == 0:
                return []
            left = "\\".join(rest[i:])
            return [Cand(cur, "partial", score=sc * 0.5, depth=depth_done + i,
                         note="途中まで。見つからない残り: " + left) for cur, sc in beam]
        nxt.sort(key=lambda x: -x[1])
        beam = nxt[:3]
    return [Cand(p, "fuzzy", score=sc, note="名前を少し補った", depth=depth_done + len(rest))
            for p, sc in beam]


# ---------------------------------------------------------------- 解決

def resolve_parsed(p: Parsed, roots: list[tuple[str, bool]], clock: fs.Clock) -> list[Cand]:
    comps = p.comps
    n = len(comps)
    if not n:  # 「Q:/」だけ
        return [Cand(p.drive + "\\", "exact", firm=True)] if fs.call(clock, os.path.isdir, p.drive + "\\", default=False) else []
    bases: list[tuple[int, str, list[str]]] = []  # (一致した深さ, 実在する所, 残り)

    # 1) 絶対パスがそのまま実在する
    if p.drive:
        top = p.drive if p.drive.startswith("\\\\") else p.drive + "\\"
        unknown0 = clock.unknown
        full = fs.join(top, comps)
        if fs.call(clock, os.path.exists, full, default=False):
            return [Cand(full, "exact", depth=n, firm=True)]
        for k in range(n - 1, -1, -1):  # 実在する一番深い親 (応答しなければ打ち切る)
            if not fs.alive(top):
                break
            anc = fs.join(top, comps[:k])
            if fs.call(clock, os.path.isdir, anc, default=False):
                bases.append((k, anc, comps[k:]))
                break
        if fs.volume(top) not in fs.NEVER_DEAD:
            # 書かれたドライブ・共有がこの PC で応答しないのは「ここでは使えない場所」。探す場所での当て直しに任せる
            clock.unknown = unknown0

    # 書かれた親が実在し、その先だけが無い所。別の枝で同じ末尾が見つかっても、そちらは自動では開かない
    # (年度違い・別の案件・移転前の控えのことがあるため)
    held = [(k, b) for k, b, _ in bases if k >= 2
            and os.path.basename(b).casefold() not in ("library", "cloudstorage")  # Mac のパスの決まった階層
            and not (_under(HOME, b) and (_synced(comps[k]) or comps[k].casefold() == "library"))]  # 「~/… Dropbox/…」

    # 2a) チームのフォルダ名の階層があれば、その後ろを決めた場所の下に当てる (設定の物が先・次に自動で見つけた物)
    for j in range(n - 1, -1, -1):
        spots = [a for name, a in ANCHORS + AUTO_ANCHORS if _norm(comps[j]) == _norm(name)]
        full = [x for x in (fs.join(a, comps[j + 1:]) for a in spots) if fs.call(clock, os.path.exists, x, default=False)]
        if full:
            return [Cand(x, "mapped", depth=n - j, firm=True) for x in dict.fromkeys(full)]
        for a in spots:
            k = 0
            while j + 1 + k < n and fs.call(clock, os.path.exists, fs.join(a, comps[j + 1:j + 2 + k]), default=False):
                k += 1
            if k:
                bases.append((k + 1, fs.join(a, comps[j + 1:j + 1 + k]), comps[j + 1 + k:]))
            held.append((k + 1, fs.join(a, comps[j + 1:j + 1 + k]).rstrip("\\") if k else a.rstrip("\\")))

    # 2) 先頭を削って ROOTS の下に当てる (後ろから MAX_SUFFIX 階層まで。深いパスは全体も一度試す)
    lo = max(0, n - MAX_SUFFIX)
    starts = [i for i in range(lo, n) if n - i >= 2] or ([0] if n == 1 else [])
    if lo > 0:  # とても深いパス: 全体と、Dropbox などの階層のすぐ後ろからも試す
        starts = sorted({0, *starts, *(i + 1 for i in range(lo) if CLOUD_RE.search(comps[i]))})
    first = fs.first_hits(clock, roots, [comps[i] for i in starts])
    nearby: list[tuple[int, str]] = []  # 途中まで同じ階層がある、ほかの探す場所 (held より弱い手がかり)
    hits: dict[int, list[Cand]] = {}
    # 書かれた階層を省かずに、強い場所で全部そろった (他人の PC の Dropbox の場所までは、省いたうちに入れない)。「業務関係」などの
    # 子の場所で当たったときは、その上の一番上の場所に同じ名前で始まる階層が無いときだけ (あれば、書かれたのはそちら)
    whole = False
    found: list[str] = []
    partly: list[str] = []
    lead = {0, *(i + 1 for i in range(n) if SYNC_ROOT_RE.fullmatch(_plain(comps[i]))),
            *([2] if comps[0].casefold() == "users" else [])}
    top = _top_roots(roots)
    for i in starts:
        for r, strong in roots:
            real = first.get((r, comps[i]))
            if real is None:
                continue
            tail = [real] + comps[i + 1:]  # 最初の階層は実際の名前 (NFD・大文字小文字の違いをそろえる)
            k = 1
            while i + k < n and fs.call(clock, os.path.exists, fs.join(r, tail[:k + 1]), default=False):
                k += 1
            if i + k == n:
                found += [r] if i in lead and strong else []
                weak = i > 0 and n - i == 2 and not strong
                single = n == 1 and not strong  # 名前 1 つだけがホームなどの弱い場所に当たった (別の物かもしれない)
                hits.setdefault(i, []).append(Cand(
                    fs.join(r, tail), "mapped", depth=n - i,
                    score=WEAK_SUFFIX_SCORE if weak else WEAK_SCORE if single else 1.0,
                    note="後ろの 2 階層だけ一致" if weak else "名前 1 つだけ一致" if single else ""))
                if i and not _known_head(comps[:i]) and _other_name(comps[:i], os.path.basename(r.rstrip("\\"))):
                    _hold(hits[i][-1], f"書かれた「{comps[i - 1]}」とは名前が違う")
            else:
                bases.append((k, fs.join(r, tail[:k]), comps[i + k:]))
                if strong and (k >= 2 or (i in lead and r in top)):
                    nearby.append((k, fs.join(r, tail[:k])))
                    partly += [r] if i in lead and r in top else []
        if i in hits:
            whole = any(r in top or not any(_under(r, t) for t in partly) for r in found)
            break
    if hits:
        got = hits[min(hits)]
        if len({c.path.casefold() for c in got}) > 1:  # 弱い場所の物も、隠さずに並べる
            for c in got:
                _hold(c, "同じ名前の場所がほかにもある")
        if n == 1 and p.drive.startswith("\\\\"):  # 共有の直下の名前 1 つだけ。別の共有の物かもしれない
            for c in got:
                _hold(c, "書かれた共有とは別の場所で見つかった")
        return _caution(got, held, nearby, whole, comps)

    # 3) 実在する一番深い所から、残りを似た名前で補う
    cands: list[Cand] = []
    if n >= 2 or p.drive:
        # 深い順に MAX_BASES か所まで。そのままのパスの親 (C:\Users\yamad\Library など) は
        # 意味の無い階層で深くなることがあるので、深さでは絞らない
        bases.sort(key=lambda b: -b[0])
        seen: set[str] = set()
        for depth, base, rest in bases:
            if base.casefold() in seen:
                continue
            seen.add(base.casefold())
            cands.extend(_fuzzy_descend(clock, base, rest, depth))
            if len(seen) >= MAX_BASES:
                break

    # 4) 何も補えなければ、最後の名前だけを強い ROOTS の直下で探す (自動では開かない)
    if n >= 2 and not any(c.kind != "partial" for c in cands):
        strong_roots = [(r, s) for r, s in roots if s]
        got = fs.first_hits(clock, strong_roots, [comps[-1]])
        for r, _ in strong_roots:
            real = got.get((r, comps[-1]))
            if real is not None:
                cands.append(Cand(fs.join(r, [real]), "mapped", score=WEAK_SCORE, depth=1,
                                  note="最後の名前だけ一致"))
    sure = [c for c in cands if c.kind != "partial" and c.score >= AUTO_OPEN_SCORE]
    if sure:  # 似た名前で見つけた物も、書かれた親と違う枝・個人用なら自動では開かない
        _caution(sure, held, nearby, False, comps, cands)
    return cands


def _plain(name: str) -> str:
    return unicodedata.normalize("NFKC", name)


def _top_roots(roots: list[tuple[str, bool]]) -> set[str]:
    """探す場所のうち、ほかの強い場所の中にある子 (業務関係 など) を除いた物。会社のチームのフォルダは一番上とみなす。"""
    strong = [r for r, s in roots if s]
    spots = {a.casefold() for _, a in ANCHORS + AUTO_ANCHORS}
    return {r for r in strong if r.casefold() in spots
            or not any(q.casefold() != r.casefold() and _under(r, q) for q in strong)}


def _other_name(skipped: list[str], real: str) -> bool:
    """書かれた階層 (skipped の最後) を省いて、すぐ下から先が real の中で見つかったとき、その 2 つが「似ているが違う名前」か。
    「2026 提出資料/国語」で「提出資料」の中の「国語」を自動で開かないため。文や記号が前に付いただけなら違わない。"""
    written = skipped[-1]
    a, b = _norm(written), _norm(real)
    if only_text_before(written, real) or only_text_before("/".join(skipped[-2:]), real):  # 「12/18 業務関係」は日付
        return False
    if not b or a == b or _from_firm([written, real]) or any(SYNC_ROOT_RE.fullmatch(_plain(x)) for x in (written, real)):
        return False
    return (len(b) >= 2 and b in a) or (len(a) >= 2 and a in b) or near_names(written, real)


def _synced(name: str) -> bool:
    """同期先の一番上のフォルダの名前か (会社の Dropbox・チームのフォルダも)。"""
    return _from_firm([name]) or bool(SYNC_ROOT_RE.fullmatch(_plain(name)))


def _from_firm(comps: list[str]) -> bool:
    """会社の Dropbox のパスとして書かれているか (この PC に会社の Dropbox があるかどうかとは関係なく決める)。"""
    teams = {_norm(nm) for nm, _ in ANCHORS + AUTO_ANCHORS} | {_norm(nm) for nm in ANCHOR_NAMES}
    return any(_norm(c) in teams or any(_norm(x) in _norm(c) for x in COMPANY_NAMES) for c in comps)


def _caution(hits: list[Cand], held: list[tuple[int, str]], nearby: list[tuple[int, str]], whole: bool,
             comps: list[str], out: list[Cand] | None = None) -> list[Cand]:
    """当たった候補のうち、書かれた親と違う枝の物・会社のパスなのに個人用の Dropbox の物を、自動では開かない。
    書かれた階層が全部そろった物 (whole) は、ほかの場所に同じ親があるだけでは止めない (個人用の物は止める)。"""
    out = list(hits) if out is None else out
    personal = [d for d, kind in DROPBOX_KIND.items() if kind == "personal"]
    mine = [h for h in hits if any(_under(h.path, d) for d in personal)]
    parents = held + (nearby if mine or not whole else [])
    if whole:
        for h in hits:
            h.full = h not in mine and h.score >= AUTO_OPEN_SCORE
    # ホームの中の無い場所を書いたときは、ホームの中の Dropbox で見つかっても、書かれた場所とは別
    apart = [(k, b) for k, b in parents if _under(HOME, b) or not any(_under(h.path, b) for h in hits)]
    if apart:
        for h in hits:
            _hold(h, "書かれた場所とは別の場所で見つかった")
        k, b = max(apart)
        out.append(Cand(b, "mapped", score=0.6, depth=k, cautious=True,
                        note="書かれた場所 (ここから先が見つからない)"))
    if mine and _from_firm(comps):
        for h in mine:
            _hold(h, "個人用の Dropbox")
    return out


def _dup(a: Cand, b: Cand) -> bool:
    """同じ所を指す候補か。同じ行から作った形どうしなら親子も同じとみなす (別の行・別の引用の親子は、別々に書かれた物)。"""
    if a.path.casefold() == b.path.casefold():
        return True
    (la, _, qa), (lb, _, qb) = a.src.partition(":"), b.src.partition(":")
    separate = la != lb or (qa and qb and qa != qb)
    return not separate and (_under(a.path, b.path) or _under(b.path, a.path))


def _old_firm(path: str) -> bool:
    """会社の Dropbox の名前の付いた場所だが、今の会社用 (FIRM_NOW) の中ではないか (移転前の控え)。"""
    now = [os.path.dirname(d) if _from_firm([os.path.basename(os.path.dirname(d))]) else d for d in FIRM_NOW]
    teams = {_norm(nm) for nm in ANCHOR_NAMES}  # Google ドライブの「会社名_総務」などは、Dropbox の控えではない
    named = any(_from_firm([c]) and ("dropbox" in _norm(c) or _norm(c) in teams) for c in path.split("\\"))
    return bool(now) and named and not any(_under(path, d) for d in now)


def _tag(got: list[Cand], p: Parsed, firm: bool) -> list[Cand]:
    """どの探し方で見つけた物にも当てる、自動で開いてよいかの確かめ。書かれた内容と合わない物は一覧に回す。
    firm: もとの文字のどこかに会社の Dropbox の名前がある (名前を外した形で個人用に当たっても、会社の物ではない)。"""
    personal = [d for d, kind in DROPBOX_KIND.items() if kind == "personal"]
    for c in got:
        c.src = p.src
        # 文字を外したうえに、名前も少し違う物は、2 つの推測が重なっているので一覧に回す
        if p.more or dropped_matters(p.dropped) or (p.dropped.strip() and c.kind == "fuzzy" and c.score < 0.999):
            _hold(c, f"「{p.dropped.strip()}」を外して見つけた")
        elif p.cut and c.kind == "fuzzy" and c.score < 0.999:
            c.score = min(c.score, FUZZY_CAP)  # 文を外したときも同じ。あとの形でぴったり当たれば、そちらを開く
        if c.kind in ("exact", "partial"):
            continue
        if firm and not c.cautious and any(_under(c.path, d) for d in personal):
            _hold(c, "個人用の Dropbox")
        if _old_firm(c.path):
            _hold(c, "今の会社用の Dropbox とは別の場所")
        skipped = p.comps[:len(p.comps) - c.depth]
        if c.kind == "fuzzy" and not _known_head(skipped):
            c.score = min(c.score, FUZZY_CAP)  # 上の階層を省いたうえに、名前も少し違う。あとの形でぴったり当たれば、そちらを開く
        if p.url and not all(_from_firm([x]) or SYNC_ROOT_RE.fullmatch(_plain(x)) for x in skipped):
            _hold(c, "URL の指す場所とは違うかもしれない")  # URL は先頭からの完全な指定。途中からの一致は、後ろの文のことがある
    return got


def _known_head(skipped: list[str]) -> bool:
    """省いた上の階層が、他人の PC の同期先までの部分か (C:\\Users\\(名前)\\… Dropbox など。案件の階層は省いていない)。"""
    return not skipped or _synced(skipped[-1]) or (
        len(skipped) >= 2 and _plain(skipped[-2]).casefold() == "cloudstorage") or (
        len(skipped) == 2 and skipped[0].casefold() == "users")


def _half_of(v: str, whole: str) -> bool:
    """src の v が、whole (行全体) を矢印で分けた片方か。引用の外の別のパスのことがあるので、引用の中 (q…) とは比べない。"""
    (lv, _, sv), (lw, _, sw) = v.partition(":"), whole.partition(":")
    return lv == lw and sv.startswith("s") and not sw


def _from_other_lines(p: Parsed, variants: list[Parsed], roots: list[tuple[str, bool]], clock: fs.Clock,
                      sure: list[Cand], firm: bool) -> list[Cand]:
    """別の行 (や別の引用) にある、別の場所を指すパス。「旧: …」「新: …」をまとめてコピーしたときに、
    先の行だけを開かないため。各行の形を元の形から順に、当たるまで 4 つまで試す。確かめが要る候補も並べる。
    末端が見つからない行は、途中までの場所を並べる (新しい方がまだ無いときに、古い方だけを開かないため)。"""
    by_src: dict[str, list[Parsed]] = {}
    all_read = all(_as_written(p, c) for c in sure)  # 行全体を、階層を省かずに読めた (矢印は区切り。左右は別のパスではない)
    for v in variants:
        if v.src != p.src and v.pathlike and not (all_read and _half_of(v.src, p.src)):
            by_src.setdefault(v.src, []).append(v)
    extra: list[Cand] = []
    for forms in by_src.values():
        short: list[Cand] = []
        for v in forms[:4]:
            if clock.deadline <= time.monotonic():
                return extra
            got = _tag(resolve_parsed(v, roots, clock), v, firm)
            short += [c for c in got if c.kind == "partial" and c.depth >= 2]
            got = [c for c in got if c.kind == "fuzzy" or c.kind != "partial"
                   and (c.score >= AUTO_OPEN_SCORE or c.cautious or c.depth >= 2)]
            new = [c for c in got if not any(_dup(c, s) for s in sure + extra)]
            extra += new
            if new or any(c.score >= AUTO_OPEN_SCORE for c in got):  # 似た名前で同じ所に当たっただけなら、次の形も見る
                break
        else:
            for c in sorted(short, key=lambda c: -c.depth)[:1]:
                if not any(s.path.casefold() == c.path.casefold() for s in sure + extra):
                    c.kind, c.score = "mapped", 0.6
                    extra.append(c)
    return extra


def _arrow_names(p: Parsed, variants: list[Parsed], roots: list[tuple[str, bool]], clock: fs.Clock, sure: list[Cand]) -> list[Cand]:
    """「成果物→案」を 2 階層に読んだ場所と、その文字のままの名前の場所が両方あれば、両方を並べる。"""
    if p.literal and any(c.kind == "exact" for c in sure):  # 手元の絶対パスの、書かれたとおりの場所
        return []
    got = [c for v in variants if v.literal != p.literal and v.src == p.src and not v.dropped and not p.dropped
           for c in resolve_parsed(v, roots, clock) if _as_written(v, c)]
    return [c for c in got if not any(c.path.casefold() == s.path.casefold() for s in sure)]


def _top_names(clock: fs.Clock, roots: list[tuple[str, bool]]) -> frozenset[str]:
    """探す場所の直下にある名前 (NFC・casefold)。"""
    return frozenset(k for table in fs.root_index(clock, roots).values() if table for k in table)


def _as_written(p: Parsed, c: Cand) -> bool:
    """書かれた階層を省かず (他人の PC の同期先までは除く)、名前も補わずに当たったか。"""
    return c.kind in ("exact", "mapped") and c.score >= AUTO_OPEN_SCORE and _known_head(p.comps[:len(p.comps) - c.depth])


def _fuller(p: Parsed, sure: list[Cand], roots: list[tuple[str, bool]], clock: fs.Clock, firm: bool,
            pool: list[Cand]) -> tuple[Parsed, list[Cand]]:
    """「資料は A/B/C に置きました」が、A を省いた B/C で当たったとき、前後の文を外した A/B/C でも当たるかを見る。
    当たればそちらを採り、確かめの要る物なら pool に足して一覧にする。"""
    if p.url or all(_as_written(p, c) for c in sure):
        return p, sure
    depth = max(c.depth for c in sure)
    for v in _cut_variants(p, _top_names(clock, roots)):
        got = [c for c in _tag(resolve_parsed(v, roots, clock), v, firm) if c.kind != "partial" and c.depth >= depth]
        now = [c for c in got if _as_written(v, c) and not c.cautious]
        # 名前が似ているだけの候補は、後ろの文 (「です。」など) を外してぴったり合った物に絞る
        same = not v.dropped.strip() and {c.path.casefold() for c in now} <= {c.path.casefold() for c in sure}
        if now and (max(c.depth for c in now) > depth or same):
            return v, now
        for c in got:
            if c.depth > depth:
                _hold(c, "前後の文を外して見つけた")
                pool.append(c)
    return p, sure


def _rewrite(path: str) -> str:
    for src, dst in REWRITES:
        if path.casefold() == src.casefold() or path.casefold().startswith(src.casefold() + "\\"):
            return dst + "\\" + path[len(src):].lstrip("\\")
    return path


def _finish(cands: list[Cand]) -> list[Cand]:
    if any(c.kind != "partial" for c in cands):
        cands = [c for c in cands if c.kind != "partial"]
    else:  # 途中までしか無ければ、深い順に MAX_PARTIALS 件
        cands = sorted(cands, key=lambda c: -c.depth)[:MAX_PARTIALS]
    order = {"exact": 0, "mapped": 1, "fuzzy": 2, "partial": 3}
    uniq: dict[str, Cand] = {}
    for c in sorted(cands, key=lambda c: (-c.score, order[c.kind])):
        c.path = _rewrite(c.path)
        uniq.setdefault(c.path.casefold(), c)
    out = list(uniq.values())[:MAX_CANDIDATES]
    clock = fs.Clock(FINISH_TIMEOUT)  # 解決とは別の持ち時間で、フォルダかファイルかを確かめる
    for c in out:
        c.is_dir = bool(fs.call(clock, os.path.isdir, c.path, default=False))
        c.is_file = (not c.is_dir) and bool(fs.call(clock, os.path.isfile, c.path, default=False))
        c.score = math.floor(c.score * 1000 + 1e-6) / 1000  # 切り上げない (0.8497 を 0.85 にして自動で開かない)
    return out


def strange(variants: list[Parsed]) -> list[Parsed]:
    """使ったことのない共有サーバーのパス (書かれた順・共有ごとに 1 つ)。"""
    got: dict[str, Parsed] = {}
    for p in variants:
        if p.drive and not p.cut and not servers.allowed(p.drive):
            got.setdefault(p.drive, p)
    return list(got.values())


def resolve(text: str, roots: list[tuple[str, bool]] | None = None, total: float = fs.TOTAL_TIMEOUT) -> list[Cand]:
    variants = parse_variants(text)
    if not variants:
        return []
    got, new = _resolve(text, roots or current_roots(), total), strange(variants)
    for c in got if new else []:  # 書かれたサーバーの中は見ていないので、ほかで見つかっても自動では開かない
        _hold(c, "共有サーバーのパスも書いてある")
    ask = [Cand(servers.shown(fs.join(p.drive, p.comps), 400), "server", score=0.5, cautious=True, src=p.src,
                note="初めての共有サーバー。つなぐ前に確かめます") for p in new if servers.askable(p.drive)][:2]
    return got[:MAX_CANDIDATES - len(ask)] + ask


def _resolve(text: str, roots: list[tuple[str, bool]], total: float) -> list[Cand]:
    clock = fs.Clock(total)
    clock.main = {fs.volume(r) for r, strong in roots if strong}
    # 応答しない Dropbox にあるかもしれない (個人用の一覧が読めないだけなら、会社用の物は止めない)
    clock.dead_main += sum(DROPBOX_KIND.get(d.rstrip("\\").casefold()) != "personal" for d in LATE_DROPBOX)
    fs.probe([r for r, _ in roots])
    variants = parse_variants(text, _top_names(clock, roots))
    firm = any(_from_firm(v.comps) for v in variants)
    named = firm or any(v.url for v in variants)  # 会社の Dropbox と分かる書き方
    pool: list[Cand] = []
    # 「→」の入った名前 (「甲社様→乙社」) は、書かれたままの形が実在すれば、区切りに読み替えない
    asis = [p for p in variants if p.literal and not p.dropped
            and any(_as_written(p, c) for c in resolve_parsed(p, roots, clock))]
    for p in asis + [v for v in variants if v not in asis]:
        got = _tag(resolve_parsed(p, roots, clock), p, firm)
        for c in got:  # 同じ行の先の形で、自動で開かない理由があった場所は、文を外した形でも上の階層を省いているなら開かない
            old = next((h for h in pool if h.cautious and h.src == c.src and h.path.casefold() == c.path.casefold()), None)
            if old and c.score >= AUTO_OPEN_SCORE and not _as_written(p, c):
                _hold(c, old.note)
        sure = [c for c in got if c.kind != "partial" and c.score >= AUTO_OPEN_SCORE]
        if sure:
            p, sure = _fuller(p, sure, roots, clock, firm, pool)
            for c in sure if not p.pathlike and any(v.pathlike for v in variants) else []:  # 「担当/期限」の下の行の「数学」など
                _hold(c, "パスらしい行は、ほかにある")
            extra = _from_other_lines(p, variants, roots, clock, sure, firm)
            for c in extra + sure if extra else []:
                _hold(c, "別の行にも別の場所が書いてある")
            arrow = _arrow_names(p, variants, roots, clock, sure)
            for c in arrow + sure if arrow else []:
                _hold(c, "矢印の入った名前の場所もある")
            extra += arrow
            # 先に試した (元の形に近い) 形で、自動で開かない理由のある候補が出ていれば、それも並べる
            held = [c for c in pool if c.cautious and not any(_dup(c, x) for x in sure)]
            if not p.dropped.strip() and all(_as_written(p, c) for c in sure):
                # 「資料は A/B/C」の A を省いて見つけた B/C は、文を外した A/B/C がぴったり当たれば並べない
                held = [c for c in held if c.src != p.src or c.depth >= max(x.depth for x in sure)]
            if held:
                for c in sure:
                    _hold(c, "ほかにも候補がある")
            return _unsure(_finish(sure + extra + held), clock, named)
        pool.extend(got)
        if clock.deadline <= time.monotonic():
            break
    # 矢印の左だけの場所より、全体を読んで途中まで当たった場所の方が深ければ、左だけの方は出さない
    pool = [c for c in pool if not any(_half_of(c.src, d.src) and d.path.casefold() != c.path.casefold()
                                       and _under(d.path, c.path) for d in pool)]
    return _unsure(_finish(pool), clock, named)


def _unsure(cands: list[Cand], clock: fs.Clock, named: bool) -> list[Cand]:
    """時間切れや応答しないフォルダで、あるか無いかが分からなかった所があれば、末尾や似た名前で当てた候補は
    自動では開かない (書かれたパスそのもの・会社のフォルダの名前で当てた物は確かなので、そのまま。主な探す場所の
    ドライブが応答しないだけなら、書かれた階層が全部そろった物もそのまま。ただし、会社の Dropbox と分かる書き方 (named) で、
    ほかのサービスの控えに当たったのかもしれないときは一覧にする)。"""
    if clock.unknown or clock.dead_main:
        firm_dirs = FIRM_NOW + [a for _, a in ANCHORS + AUTO_ANCHORS]
        for c in cands:
            sure = c.full and (not named or any(_under(c.path, d) for d in firm_dirs))  # 会社用の一番上から全部そろった
            if not c.firm and (clock.unknown or not sure) and c.score >= AUTO_OPEN_SCORE:
                c.score = FUZZY_CAP
                _add_note(c, UNSURE_NOTE)
    if clock.truncated:
        for c in cands:
            _add_note(c, "名前が多く、途中までしか調べていない")
    return cands


def should_auto_open(cands: list[Cand]) -> bool:
    if len(cands) != 1:
        return False
    c = cands[0]
    return c.kind != "partial" and c.score >= AUTO_OPEN_SCORE
