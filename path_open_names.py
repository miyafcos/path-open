"""path_open の名前の比べ方: 似ている度合いと、数字・版・拡張子が違うか。ファイルシステムには触らない。"""
from __future__ import annotations

import difflib
import re
import unicodedata

FUZZY_MIN = 0.6
FUZZY_CAP = 0.8  # 数字・版の語・拡張子が違う似た名前は、ここまで (自動では開かない)
WEAK_SCORE = 0.7  # 名前の前の部分だけ一致・最後の名前だけ一致

DIGITS_RE = re.compile(r"\d+")
# 古い物・別の版を表す語 (NFKC・casefold のあと)。片方にだけあれば別のフォルダかもしれない
VERSION_RE = re.compile(r"旧|old|コピー|copy|控え|バックアップ|backup|bak|最終|final|版|(?<![a-z])ver(?:sion)?[\s._]*(?:\d|[a-z](?![a-z]))|v\d"
                        r"|修正[前後済]?|改訂[前後]?|改定|訂正|差し?替え?|確定|[初再三念]校|初稿|draft|下書き|\(新\)|(?:^|[\s_(\-])新(?![しき規])")
LETTER_RE = re.compile(r"(?<![a-z])[a-z](?![a-z])(?!ドライブ)")  # 「A案」「原稿 B」のように 1 文字だけの英字
# 文の中の時刻・日付 (「10:05」「12/18」) と、箇条書きの番号。「:」「/」は名前に使えないので、年度や回とは違う
# 書かれた名前にだけある 1 文字の英字のうち、「資料 B」「資料B」のように種類を表す物 (「数学x」は打ち間違いとみる)
ADDED_LETTER_RE = re.compile(r"(?:^|(?<=[\s_(\-]))[A-Za-z](?![A-Za-z])(?!ドライブ)|(?<![A-Za-z])[A-Z](?![A-Za-z])(?!ドライブ)")
TIME_RE = re.compile(r"(?<!\d)\d{1,2}[:/]\d{1,2}(?:[:/]\d{1,2})?(?!\d)")
MARK_RE = re.compile(r"^(?:[(\[【]?\d{1,3}[)\].】]|[(\[【][a-z][)\]】]|[a-z][.)])(?!\d)")
# 名前の後ろに続く別の物 (「問題集」の後ろの「の解答」「と解答」「 解答」)。「の中」「の件」などは場所を言う文
KIND_RE = re.compile(r"(?:解答|解説|問題|表紙|原稿|図版|素材|資料|台本|動画|音声|校正|見本)(?![はをがのもなあ])|案(?![件内])")
MORE_RE = re.compile(r"[\s。]*(?:の(?!中|下|直下|配下|方|ほう|所|ところ|とこ|場所|件|通り|とおり|フォルダ|階層|担当|先生|者|皆|分|ため|ご|お)|と(?=[一-龥ァ-ヶa-z])(?![思言])"
                     r"|" + KIND_RE.pattern + ")")
SYNC_HEAD_RE = re.compile(r"(?:dropbox|ドロップボックス)\s*[>→⇒›»]")
EXT_RE = re.compile(r"\.(?=[a-z0-9]*[a-z])[a-z0-9]{1,5}$")
DROPPED_EXT_RE = re.compile(r"\.(?=[a-z0-9]*[a-z])[a-z0-9]{1,5}(?![a-z0-9])")


SAME_CHARS = str.maketrans({"〜": "~", "髙": "高", "﨑": "崎", "×": "x"})


def _norm(s: str) -> str:
    """比べるための形。メールなどで化けやすい字 (〜と～・―とー・髙と高・3ヶ月と3か月) もそろえる。"""
    s = unicodedata.normalize("NFKC", s).casefold().translate(SAME_CHARS)
    s = re.sub(r"(?<=[ァ-ヶー])[‐‑‒–—―−]", "ー", s)
    s = re.sub(r"(?<=\d)[ヶケヵカ箇](?=[月所年国])", "か", re.sub(r"[‐‑‒–—―−]", "-", s))
    return re.sub(r"[\s_\-・.,、。()（）\[\]【】「」]", "", s)


def _differs_in_kind(want: str, name: str) -> bool:
    """年度・月・回・版の数字、古い物を表す語、拡張子が違うか (似ていても別の物なので自動では開かない)。"""
    a, b = unicodedata.normalize("NFKC", want).casefold(), unicodedata.normalize("NFKC", name).casefold()
    if [int(x) for x in DIGITS_RE.findall(a)] != [int(x) for x in DIGITS_RE.findall(b)]:
        return True
    ea, eb = EXT_RE.search(a), EXT_RE.search(b)
    if (ea.group() if ea else "") != (eb.group() if eb else ""):
        return True
    if _norm(want) == _norm(name):  # 記号と空白だけの違い (「ver A」と「ver_A」・「Ⅱ・B・C」と「ⅡB・C」)
        return False
    words = [sorted(re.sub(r"[\s._(\-]", "", w) for w in VERSION_RE.findall(x)) for x in (a, b)]
    if words[0] != words[1]:
        return True
    la, lb = sorted(LETTER_RE.findall(a)), sorted(LETTER_RE.findall(b))
    return la != lb if la and lb else bool(la and ADDED_LETTER_RE.search(unicodedata.normalize("NFKC", want)))


def dropped_matters(dropped: str) -> bool:
    """名前から削った文字に、年度・回・版の数字、「B」のような 1 文字の英字、古い物・版を表す語、拡張子、パスの区切りがあるか
    (「13_進行マップ （旧）」の「（旧）」や「2026 提出資料」の「2026」を外して、別の物を自動で開かないため)。"""
    d = TIME_RE.sub("", unicodedata.normalize("NFKC", dropped).casefold())
    d = SYNC_HEAD_RE.sub("", re.sub(r"<([^<>]*)>", r"\1", d))  # 「＜保存先＞」「Dropbox > 」は、省いた階層ではない
    return bool(DIGITS_RE.search(d) or LETTER_RE.search(d) or VERSION_RE.search(d) or DROPPED_EXT_RE.search(d) or re.search(r"[/\\>→⇒›»]", d))


def another_follows(cut: str) -> bool:
    """名前の後ろから削った文字が、別の物の名前の続きか (「の解答」「と英語」)。"""
    return bool(MORE_RE.match(unicodedata.normalize("NFKC", cut).casefold()))


def only_text_before(written: str, real: str) -> bool:
    """written が、実在の名前 real の前に文や記号が付いただけの物か (「数学の資料は 業務関係」「▼業務関係」「(1) 業務関係」)。
    年度や「旧」が付いた物と、区切り無しでつながる物 (「新業務関係」) は違う。"""
    a, b = (unicodedata.normalize("NFKC", x).casefold() for x in (written, real))
    head = a[:-len(b)] if b and a.endswith(b) else ""
    if not head or not re.search(r"[\W_はのにをがでへもと]$", head):
        return False
    return not dropped_matters(MARK_RE.sub("", head.strip()))


def near_names(a: str, b: str) -> bool:
    """似ているが違う名前か。先頭の数字だけが違う物 (「2025年第2回」と「2026年第2回」・「2025」と「2026」) も入れる。"""
    rest = [re.sub(r"^\d+", "", _norm(x)) for x in (a, b)]
    return similarity(a, b) >= FUZZY_MIN or rest == ["", ""] or similarity(*rest) >= FUZZY_MIN


def similarity(want: str, name: str) -> float:
    a, b = _norm(want), _norm(name)
    if not a or not b:
        return 0.0
    cap = FUZZY_CAP if _differs_in_kind(want, name) else 1.0
    if a == b:  # 記号を除くと同じ。「第1-2回」と「第12回」のように数字の並びが違う物は cap まで
        return cap
    da, db = re.match(r"^\d+", a), re.match(r"^\d+", b)
    penalty = 0.5 if (da and db and da.group() != db.group()) else 1.0
    short, long_ = sorted((a, b), key=len)
    if long_.startswith(short) and len(short) >= 2:
        if short == b and MORE_RE.match(a[len(b):]):  # 「問題集の解答」「問題集 解答」と「問題集」
            cap = min(cap, FUZZY_CAP)
        ratio = len(short) / len(long_)
        if short == b and ratio < 0.6:  # 実在の名前の方がずっと短い: 別のフォルダかもしれない
            return min(WEAK_SCORE * penalty, cap)
        return min((0.85 + 0.1 * ratio) * penalty, cap)
    if 2 * len(short) / (len(a) + len(b)) < FUZZY_MIN:  # 長さだけで FUZZY_MIN に届かない (比べるまでもない)
        return 0.0
    m = difflib.SequenceMatcher(None, a, b)
    if any(op == "replace" for op, *_ in m.get_opcodes()):  # 「問題」と「解答」のように別の語に替わっている
        cap = min(cap, FUZZY_CAP)
    return min(m.ratio() * penalty, cap)
