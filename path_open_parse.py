"""path_open の文字の整形: クリップボードの文字から、試す順に分解したパス (Parsed) を作る。

引用符・かっこ・句読点・file:///・Dropbox の Web URL・全角の区切り・「>」「→」区切りを整え、
最初の階層の前・最後の階層の後ろに付いた文 (「資料は」「に置きました」) を外した形も作る。
ファイルシステムには触らない。探す処理は path_open_resolver.py にある。
"""
from __future__ import annotations

import os
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field, replace

from path_open_names import another_follows, dropped_matters

HOME = os.path.expanduser("~")
ALIASES = {"my drive": "マイドライブ", "shared drives": "共有ドライブ"}
MAX_VARIANTS = 24
MAX_LINES = 5
MAX_SCAN_LINES = 200
MAX_TEXT = 4000
MAX_TAIL = 1000  # 上限を超える長い文では、最後のこの文字数の中の切れていない行も見る (本文の末尾に貼ったパス)


@dataclass
class Parsed:
    drive: str  # "X:" / "\\\\server\\share" / ""
    comps: list[str] = field(default_factory=list)
    src: str = ""  # どこから作ったか ("行:"、引用なら "行:q0"、矢印の左右なら "行:s0")。別々に書かれたパスを見分ける
    pathlike: bool = True  # 区切り・ドライブ・URL のある行から作ったか (ただの文ではない)
    dropped: str = ""  # 名前の前後から削った文字 (「13_進行マップ （旧）」の「（旧）」など。助詞でつながる文は入れない)
    literal: bool = False  # 「→」「>」を区切りに読み替える前の、書かれたままの形
    url: bool = False  # Dropbox の URL から作った (本当は Dropbox の先頭からの完全な指定)
    more: bool = False  # 後ろから削った文字が、別の物の名前の続き (「問題集の解答」の「の解答」)
    cut: bool = False  # 前後の文を外した形


@dataclass
class Form:
    text: str
    sub: str = ""  # 引用なら "q0"・"q1"…、矢印の左右なら "s0"・"s1"…、行全体なら ""
    dropped: str = ""
    literal: bool = False
    url: bool = False
    more: bool = False
    cut: bool = False


ASCII_SEPS = str.maketrans({"/": "\\", "¥": "\\"})
WIDE_SEPS = str.maketrans({"/": "\\", "¥": "\\", "／": "\\", "＼": "\\", "￥": "\\"})
SEP_CHARS_RE = re.compile(r"[\\/￥＼／]")
DRIVE_RE = re.compile(r"(?<![A-Za-z])([A-Za-z]):[\\/¥￥＼／]")
# パスの部分は改行で切る。画面に出る形の URL は名前の空白がそのまま入るので、空白では切らない
# (後ろに続く文を外した形は _dropbox_forms が作る)
DROPBOX_RE = re.compile(r"https?://(?:www\.)?dropbox\.com/home(/[^\r\n?#]*)?(\?[^\r\n#]*)?", re.I)
GT_RE = re.compile(r"\s*[>＞›»]\s*")  # 「業務関係 > 数学」の区切り。名前の中によくある「→」は入れない
NAME_TAIL_RE = re.compile(r"[_＿]|[（(]\s*(?:旧|新|控|old|copy|コピー)", re.I)  # 文ではなく、名前の続きと分かる文字
PERCENT_RE = re.compile(r"%[0-9a-f]{2}", re.I)  # URL の書き方の文字 (「100%完了」の % は違う)
URL_RE = re.compile(r"[a-z][a-z0-9+.-]*://", re.I)
FILE_URL_RE = re.compile(r"(?<![A-Za-z])file:(/{2,})", re.I)
QUOTED_RE = re.compile(r"[「『“\"`]([^「」『』“”\"`\n]{3,})[」』”\"`]")
ARROW_RE = re.compile(r"\s*(?:→|⇒|>|＞|›|»)\s*")
ARROW_LINE_RE = re.compile(r"[^\s→⇒>＞›»]\s*(?:→|⇒|>|＞|›|»)\s*[^\s→⇒>＞›»]")  # 両側に文字がある矢印
# 矢印の後ろが別の絶対パスの始まり (「X:\旧 → X:\新」は 2 つのパス)
ARROW_ABS_RE = re.compile(r"\s*(?:→|⇒|>|＞|›|»)\s*(?=[「『\"]?(?:[A-Za-z]:[\\/¥￥＼／]|\\\\|/Users/|/Volumes/|~/|[a-z]{3,5}://))",
                          re.I)
UNC_LONG_RE = re.compile(r"^\\\\[?.]\\UNC\\", re.I)  # 長いパスの書き方 (\\?\UNC\サーバー名\…)。ふつうの書き方に直す
ENV_HEAD_RE = re.compile(r"^%([A-Za-z_][A-Za-z0-9_]*)%")
# 箇条書きの番号 (「1. 」「(1) 」「【1】」「A. 」) と、頭の記号 (「▼」「※」「#」)
LIST_MARK_RE = re.compile(r"^(?:[(（\[【]?\d{1,3}[.)．）\]】](?!\d)|[(（\[【][A-Za-zＡ-Ｚ][)）\]】]|[A-Za-zＡ-Ｚ][.．)）]|[①-⑳]"
                          r"|[^\w\s「『（(【\[<＜{%~.]+)\s*")
QUOTES = "\"'`“”‘’"
PAIRS = {"(": ")", "（": "）", "[": "]", "【": "】", "「": "」", "『": "』", "<": ">", "＜": "＞", "{": "}"}
CLOSERS = {v: k for k, v in PAIRS.items()}
TRAIL_PUNCT = "。、，．,.;；:：!！?？"
LEAD_BULLETS = "-*・>→▶●■◆ \t\u3000"
PARTICLES = "はのにをがでへもと"
HEAD_CUT_MARKS = set(" \u3000:：、。)）」』】]>＞→") | set(PARTICLES)
TAIL_CUT_MARKS = set(" \u3000:：、。") | set(PARTICLES)
SENTENCE_MARKS = set("はにをがでへも、。:：")  # ここで名前につながっていれば、名前の一部ではなく文


def _balanced(s: str) -> bool:
    stack: list[str] = []
    for ch in s:
        if ch in PAIRS:
            stack.append(ch)
        elif ch in CLOSERS:
            if not stack or stack[-1] != CLOSERS[ch]:
                return False
            stack.pop()
    return not stack


def _strip_wrappers(s: str) -> str:
    prev = None
    while s != prev:
        prev = s
        s = s.strip(" \t\u3000")
        s = s.strip(QUOTES)
        s = s.lstrip(LEAD_BULLETS)
        s = s.rstrip(TRAIL_PUNCT)
        # 全体を囲むかっこ (中の対応が取れているときだけ)
        if len(s) >= 2 and s[0] in PAIRS and s.endswith(PAIRS[s[0]]) and _balanced(s[1:-1]):
            s = s[1:-1]
            continue
        for op, cl in PAIRS.items():
            if s.startswith(op) and s.count(op) > s.count(cl):
                s = s[len(op):]
            if s.endswith(cl) and s.count(cl) > s.count(op):
                s = s[: -len(cl)]
    return s


def _cut_line(line: str) -> str | None:
    """1 行からパスらしい部分を切り出す。パスにならない URL は None。"""
    line = line.strip()
    if not line:
        return None
    m = FILE_URL_RE.search(line)
    if m:
        rest = urllib.parse.unquote(line[m.end():])
        slashes = len(m.group(1))
        if slashes == 2 and re.match(r"localhost[\\/]", rest, re.I):  # 手元の場所 (file:/// と同じ)
            rest, slashes = rest[len("localhost"):].lstrip("\\/"), 3
        elif slashes == 3 and not rest.startswith("\\\\"):  # 区切りが重なっていても、共有の名前 (\\…) にしない
            rest = rest.lstrip("\\/")
        if DRIVE_RE.match(rest):  # file:///C:/…
            pass
        elif slashes == 2 or (slashes >= 4 and not rest.casefold().startswith(("users/", "volumes/"))):
            rest = "\\\\" + rest  # file://server/share・file:////server/share (Windows の共有の書き方)
        else:  # file:///Users/… (Mac などの手元のパス)。共有の名前にしない (知らない相手へつながないため)
            rest = "/" + rest
        return _strip_wrappers(rest)
    m = DRIVE_RE.search(line)
    if m:
        return _strip_wrappers(line[m.start():])
    if URL_RE.search(line):
        return None
    i = line.find("\\\\")
    if i >= 0:
        return _strip_wrappers(line[i:])
    for mark in ("/Users/", "/Volumes/", "~/"):
        i = line.find(mark)
        if i >= 0:
            return _strip_wrappers(line[i:])
    return _strip_wrappers(line)


def _split(s: str, table: dict) -> Parsed:
    m = ENV_HEAD_RE.match(s)  # 先頭の %VAR% だけを広げる (名前の中の $X・%X% は触らない)
    if m and os.environ.get(m.group(1)):
        s = os.environ[m.group(1)] + s[m.end():]
    if s.startswith("~"):
        s = HOME + s[1:]
    s = UNC_LONG_RE.sub(r"\\\\", s.translate(table))
    drive = ""
    if s.startswith("\\\\"):
        parts = [p for p in s[2:].split("\\") if p]
        if len(parts) >= 2:
            drive = "\\\\" + parts[0] + "\\" + parts[1]
            rest = parts[2:]
        else:
            rest = parts
    else:
        m = re.match(r"^([A-Za-z]):", s)
        if m:
            drive = m.group(1).upper() + ":"
            s = s[2:]
        rest = s.split("\\")
    comps: list[str] = []
    for c in rest:
        c = c.strip(" \t\u3000")
        if c in ("", "."):
            continue
        if c == "..":
            if comps:
                comps.pop()
            continue
        comps.append(c)
    return Parsed(drive, comps)


def _aliased(p: Parsed) -> Parsed | None:
    """My Drive → マイドライブ のように読み替えた形 (元の形のあとに試す。英語表示の PC では元の形が実在する)。"""
    comps = [ALIASES.get(c.casefold(), c) for c in p.comps]
    return replace(p, comps=comps) if comps != p.comps else None


def _label_stripped(s: str) -> str | None:
    """「場所：業務関係/数学」の「場所：」を外した形 (区切りの前にあるときだけ)。"""
    m = re.match(r"^([^\\/／＼￥:：]{1,12})[:：]\s*(.+)$", s)
    if m and not re.match(r"^[A-Za-z]$", m.group(1)):
        return m.group(2)
    return None


def _head_cuts(name: str, known: frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    """最初の階層の前に付いた文字 (「資料は」「1. 」「場所 」) を外した形と、外した文字。
    探す場所の直下にある名前 (known) になる物を先に、あとは長い順に、3 つまで。
    箇条書きの番号と、助詞・コロンでつながる文は、名前の一部ではないので外した文字を空にする。"""
    out: dict[str, str] = {}
    m = LIST_MARK_RE.match(name)
    if m:
        out[name[m.end():].strip(" \u3000")] = ""
    for i, ch in enumerate(name):
        if ch in HEAD_CUT_MARKS:
            cut = name[:i + 1].strip(" \u3000")
            plain = cut[-1:] in SENTENCE_MARKS or cut[-1:] in "」』" or not cut.strip(">＞→・-* \u3000")  # 「進行中（旧） >」は残す
            plain = plain and not ARROW_LINE_RE.search(cut)  # 「業務関係 > 数学、記録ノート」の左は、別のパス
            out.setdefault(name[i + 1:].strip(" \u3000"), "" if plain else cut)
    got = [(x, d) for x, d in out.items() if len(x) >= 2 and x != name]
    return sorted(got, key=lambda t: (unicodedata.normalize("NFC", t[0]).casefold() not in known, -len(t[0])))[:3]


def _tail_cuts(name: str, longest: int = 0) -> list[str]:
    """最後の階層の後ろに付いた文 (「に置きました」) を外した形。名前の中より文の中に切れ目が多いので、短い方から 4 つと
    長い方から 2 つまでを、長い順に返す (longest を渡すと、長い方からその数だけ)。"""
    out = [name[:i].strip(" \u3000") for i, ch in enumerate(name) if ch in TAIL_CUT_MARKS and i >= 2]
    out = sorted(x for x in dict.fromkeys(out) if len(x) >= 2 and x != name)
    out.sort(key=len, reverse=True)
    return out[:longest] if longest else out if len(out) <= 6 else out[:2] + out[-4:]


def _after(cut: str) -> str:
    """名前の後ろから削った文字。「…に置きました」のように助詞でつながる文なら空。
    「。_v9」や、「先方に送付_v2」の「に送付_v2」のように、名前の続きで版が付く物は残す。"""
    head = cut.strip(" \u3000")[:1]
    named = dropped_matters(cut) and (head in "、。:：" or NAME_TAIL_RE.search(cut))
    return "" if head in SENTENCE_MARKS and not named else cut


def _cut_variants(p: Parsed, known: frozenset[str] = frozenset()) -> list[Parsed]:
    if not p.comps:
        return []
    first, last = p.comps[0], p.comps[-1]
    heads = [] if p.drive else _head_cuts(first, known)
    tails = _tail_cuts(last)
    out: list[Parsed] = []

    def mk(comps: list[str], tail: str = "", head: str = "") -> Parsed:
        cut = _after(last[len(tail):]) if tail else ""
        return replace(p, comps=comps, dropped=" ".join(x for x in (head, cut, p.dropped) if x), more=p.more or another_follows(cut), cut=True)

    if len(p.comps) == 1:  # 区切りの無い 1 行は、長い方からだけ (「数学の資料は 共有資料 に置きました」で「数学」を開かない)
        return [mk([x], head=d) for x, d in heads] + [mk([x], x) for x in _tail_cuts(last, 3)]
    mid = p.comps[1:-1]
    out += [mk([h] + mid + [last], head=d) for h, d in heads]
    out += [mk([first] + mid + [t], t) for t in tails]
    return out + [mk([h] + mid + [t], t, d) for h, d in heads for t in tails]


def _url_part(s: str) -> str:
    """% で書かれた URL の終わりまで。生の空白で終わり、全角の空白は、その先に % が無いときだけ終わりとみなす
    (前の方の名前だけが、% にならずに入っていることがある)。"""
    s = re.split(r"[ \t]", s, maxsplit=1)[0]
    got = re.match(r".*%[0-9a-f]{2}[^\u3000]*", s, re.I)
    return got.group() if got else s


def _dropbox_forms(m: re.Match) -> list[Form]:
    """Dropbox の URL から作る形。画面に出る形の URL は名前の空白がそのまま入るので、全部を先に、空白で切った形をあとに試す。
    % で書かれた URL に生の空白は入らないので、そこで終わり。"""
    raw, query = m.group(1) or "", m.group(2) or ""
    if PERCENT_RE.search(raw) and _url_part(raw) != raw:
        raw, query = _url_part(raw), ""
    path = urllib.parse.unquote(raw).strip("/ \u3000")
    got = re.search(r"[?&]preview=([^&]*)", query, re.I)  # ほかの値の % に左右されないよう、この値だけを読む
    preview = got.group(1) if got else ""
    if PERCENT_RE.search(preview):
        preview = _url_part(preview.strip())
    if not re.search(r"[ \t]", preview.strip()):  # 生の空白が無ければ URL の書き方で、「+」は空白のこと
        preview = preview.replace("+", " ")
    preview = urllib.parse.unquote(preview).strip()
    if not path and not preview:
        return []
    head, tail = (path + "/", preview) if preview else ("", path)
    cuts = [x.start() for x in re.finditer(r"\s+", tail)][-4:]
    return [Form((head + tail).strip("/"), url=True)] + [
        Form((head + tail[:i]).strip("/"), url=True, dropped=_after(tail[i:]), more=another_follows(tail[i:]), cut=True) for i in reversed(cuts)]


def _plain_forms(ln: str, sub: str = "") -> list[Form]:
    """引用を見ずに、1 つのまとまりから作る形。"""
    m = DROPBOX_RE.search(ln)
    if m:
        return [replace(f, sub=sub) for f in _dropbox_forms(m)]
    s = _cut_line(ln)
    if not s:
        return []
    out: list[Form] = []
    if ARROW_LINE_RE.search(s):
        # 「業務関係 > 数学」のほか「X:\業務関係 > 数学\13_…」(区切りと「>」が混ざった物) も区切りとして読み、元の形より先に試す
        # (元の形だと「数学 > 13_…」の前だけが似た名前で当たるため)。「業務関係/数学 → 業務関係/英語」のような
        # 2 つのパスのこともあるので、矢印の左右も別のパスとして試す (片方だけでは、自動で開く理由にしない)
        out.append(Form(ARROW_RE.sub("\\\\", s), sub))
        halves = [h for h in ARROW_RE.split(s) if SEP_CHARS_RE.search(h)]
        if len(halves) > 1 and not sub:
            out += [Form(h, f"s{k}", dropped=" > " + " > ".join(halves[:k] + halves[k + 1:])) for k, h in enumerate(halves)]
        out.append(Form(s, sub, literal=True))
        if GT_RE.search(s) and re.search("[→⇒]", s):  # 「業務関係 > 甲社様→乙社」は、「→」を名前の一部とも読む
            out.append(Form(GT_RE.sub("\\\\", s), sub, literal=True))
    else:
        out.append(Form(s, sub))
    lab = _label_stripped(s)
    if lab:
        out.append(Form(lab, sub))
    return out


def _forms_of_line(ln: str) -> list[Form]:
    """1 行から試す形を作る。"""
    forms: list[Form] = []
    # 「…」や `…` の中に区切り (か矢印) があれば、その中身を先に試す
    for k, m in enumerate(QUOTED_RE.finditer(ln)):
        if SEP_CHARS_RE.search(m.group(1)) or ARROW_LINE_RE.search(m.group(1)):
            forms += _plain_forms(m.group(1), f"q{k}")
    if forms and not SEP_CHARS_RE.search(QUOTED_RE.sub("", ln)) and not ARROW_LINE_RE.search(QUOTED_RE.sub("", ln)):
        return forms  # 「…」の外にはパスが無い。行全体を 1 つのパスとして読むと、別の場所に当たることがある
    parts = [x for x in ARROW_ABS_RE.split(ln) if SEP_CHARS_RE.search(x)]
    if len(parts) > 1:  # 「X:\旧 → X:\新」
        return forms + [f for k, x in enumerate(parts) for f in _plain_forms(x, f"s{k}")]
    return forms + _plain_forms(ln)


def _line_rank(ln: str) -> int:
    if DRIVE_RE.search(ln) or "\\\\" in ln or DROPBOX_RE.search(ln) or FILE_URL_RE.search(ln):
        return 0
    if SEP_CHARS_RE.search(ln) or ARROW_LINE_RE.search(ln):
        return 1
    return 2


def parse_variants(text: str, known: frozenset[str] = frozenset()) -> list[Parsed]:
    """クリップボードの文字から、試す順に分解したパスを返す (元の形がすべて先・削った形があと)。
    known: 探す場所の直下にある名前 (NFC・casefold)。前に付いた文を外すときに、どこで切るかの手がかりにする。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")[:MAX_SCAN_LINES]
    if len(text) > MAX_TEXT:
        # 上限で切った最後の行は途中で切れたパスかもしれない (親を完全な指定として開かないよう、捨てる)。
        # その代わり、本文の最後の切れていない行 (MAX_TAIL 文字の中) も見る
        cut = text.rfind("\n", 0, MAX_TEXT)
        head = text[:cut] if cut > 0 else ""
        start = max(len(text) - MAX_TAIL, cut + 1)  # 前の部分と重ねない (同じ行が行数の上限を使わないように)
        if start > 0 and text[start - 1] != "\n":
            start = text.find("\n", start) + 1 or len(text)
        tail = text[start:]
        lines = (head.split("\n") if head else [])[:MAX_SCAN_LINES] + (tail.split("\n") if tail else [])
    numbered = [(i, unicodedata.normalize("NFC", ln)) for i, ln in enumerate(x.strip() for x in lines) if ln]
    numbered = sorted(numbered, key=lambda t: _line_rank(t[1]))[:MAX_LINES]  # パスらしい行を前へ (同じ順位は元の順)
    out: list[Parsed] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()

    def add(p: Parsed) -> None:
        key = (p.drive.casefold(), tuple(c.casefold() for c in p.comps))
        if (p.drive or p.comps) and key not in seen:
            seen.add(key)
            out.append(p)

    for i, ln in numbered:
        rank = _line_rank(ln)
        for f in _forms_of_line(ln):
            for table in (ASCII_SEPS, WIDE_SEPS):
                sp = replace(_split(f.text, table), src=f"{i}:{f.sub}", pathlike=bool(f.sub) or rank <= 1,
                             dropped=f.dropped, literal=f.literal, url=f.url, more=f.more, cut=f.cut)
                add(sp)
                al = _aliased(sp)
                if al:
                    add(al)
    for p in list(out):
        for v in _cut_variants(p, known):
            add(v)
    return out[:MAX_VARIANTS]
