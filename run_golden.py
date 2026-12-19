"""golden_cases.json を Windows 版の解決処理 (path_open_resolver.py) で流して、合否を出す。

実行: python -X utf8 run_golden.py   (終了値 0 = 全件合格)
Mac 版は osascript -l JavaScript mac/path_open_mac.js --golden golden_cases.json <一時フォルダ> で同じ JSON を流す。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import path_open_double as dbl  # noqa: E402
import path_open_fs as fs  # noqa: E402
import path_open_resolver as rs  # noqa: E402


def _rel(root: Path, p: str) -> str:
    return os.path.relpath(p, root).replace("\\", "/")


def check(case: dict, cands: list, root: Path) -> str | None:
    """不合格なら理由、合格なら None。"""
    exp = case["expect"]
    rels = [_rel(root, c.path) for c in cands]
    norm = [r.casefold() for r in rels]
    if exp.get("empty"):
        return None if not cands else f"候補なしのはずが {rels}"
    if "auto" in exp:
        if not rs.should_auto_open(cands):
            return f"自動で開かない: {rels}"
        if norm[0] != exp["auto"].casefold():
            return f"開く場所が違う: {rels[0]} (期待 {exp['auto']})"
        if "is_file" in exp and cands[0].is_file != exp["is_file"]:
            return f"is_file が {cands[0].is_file}"
        return None
    if exp.get("not_auto"):
        return None if not rs.should_auto_open(cands) else f"自動で開いてしまう: {rels}"
    if "listed" in exp:
        if rs.should_auto_open(cands):
            return f"自動で開いてしまう: {rels}"
        missing = [x for x in exp["listed"] if x.casefold() not in norm]
        if missing:
            return f"一覧に無い: {missing} (一覧 {rels})"
        if exp.get("first_kind") and cands[0].kind != exp["first_kind"]:
            return f"1 件目の種類が {cands[0].kind}"
        return None
    return "expect の形が分からない"


def main() -> int:
    data = json.loads((HERE / "golden_cases.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="path_open_golden_") as d:
        root = Path(d)
        for rel in data["tree"]["dirs"]:
            (root / rel).mkdir(parents=True, exist_ok=True)
        for rel in data["tree"]["files"]:
            (root / rel).write_bytes(b"x")
        roots = [(str(root / r["path"]) + "\\", r["strong"]) for r in data["roots"]]
        anchors = [(a["name"], str(root / a["path"]) + "\\") for a in data["anchors"]]
        failed = 0
        with mock.patch.object(rs, "ANCHORS", anchors), mock.patch.object(rs, "REWRITES", []):
            for case in data["cases"]:
                fs._DEAD.clear()
                why = check(case, rs.resolve(case["text"], roots=roots), root)
                print(("NG " if why else "ok ") + case["id"] + (f"  {why}" if why else ""))
                failed += bool(why)
    for text, want in data["worth"]:  # コピーの 2 回押しで、パスとして扱うか
        if dbl.worth(text) != want:
            print(f"NG worth {text[:40]!r} が {dbl.worth(text)} (期待 {want})")
            failed += 1
    total = len(data["cases"]) + len(data["worth"])
    print(f"{total - failed}/{total} 件合格")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
