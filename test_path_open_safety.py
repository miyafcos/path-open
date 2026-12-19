"""path_open で、違う場所を自動で開かないことのテスト。

実行: python -X utf8 test_path_open_safety.py
一時フォルダに会社の Dropbox に見立てたフォルダを作り、探す場所を直接渡す。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open_fs as fs  # noqa: E402
import path_open_resolver as rs  # noqa: E402
from path_open_parse import parse_variants  # noqa: E402

TEAM = "サンプル・カンパニー山田\u3000太郎"
FULL = "業務関係/数学/13_進行マップ"


class SafetyTest(unittest.TestCase):
    def setUp(self) -> None:
        fs._DEAD.clear()
        getattr(rs, "_DEAD_PATHS", {}).clear()
        self._tmp = tempfile.TemporaryDirectory(prefix="path_open_safety_")
        self.addCleanup(self._tmp.cleanup)
        self.T = Path(self._tmp.name)
        self.B = self.T / "B"  # 会社の Dropbox のチームのフォルダ (強い場所)
        self.H = self.T / "H"  # ホーム (弱い場所)
        self.B.mkdir()
        self.H.mkdir()
        p = mock.patch.object(rs, "ANCHORS", [])
        p.start()
        self.addCleanup(p.stop)
        rs.configure({})
        self.addCleanup(rs.configure, {})

    def dirs(self, *paths: str) -> None:
        for p in paths:
            (self.B / p).mkdir(parents=True, exist_ok=True)

    def roots(self) -> list[tuple[str, bool]]:
        # 実際の探す場所と同じく、チームのフォルダの直下のフォルダも強い場所に入れる
        kids = [(str(c) + "\\", True) for c in sorted(self.B.iterdir()) if c.is_dir()]
        return [(str(self.B) + "\\", True)] + kids + [(str(self.H) + "\\", False)]

    def r(self, text: str) -> list:
        return rs.resolve(text, roots=self.roots())

    def paths(self, cands) -> list[str]:
        return [os.path.normcase(c.path) for c in cands]

    def want(self, rel: str) -> str:
        return os.path.normcase(str(self.B / rel))

    def assertOpens(self, text: str, rel: str) -> None:
        cands = self.r(text)
        self.assertTrue(cands and rs.should_auto_open(cands), f"自動で開かない: {text!r} -> {cands}")
        self.assertEqual(self.paths(cands)[0], self.want(rel))

    def assertListed(self, text: str, *rels: str) -> None:
        cands = self.r(text)
        self.assertFalse(rs.should_auto_open(cands), f"自動で開いてしまう: {text!r} -> {cands}")
        for rel in rels:
            self.assertIn(self.want(rel), self.paths(cands), (text, cands))

    # --- 数字・版・拡張子だけが違う似た名前は、自動で開かない
    def test_70_digits_version_extension_differ(self):
        self.dirs("業務関係/数学/13_進行マップ2025", "業務関係/数学/2025年12月/教材",
                  "業務関係/数学/13_進行マップ（旧）")
        (self.B / "業務関係/数学/同意書_v1.docx").write_bytes(b"x")
        (self.B / "業務関係/数学/配布.xlsm").write_bytes(b"x")
        self.assertListed("業務関係/数学/13_進行マップ2026", "業務関係/数学/13_進行マップ2025")
        self.assertListed("業務関係/数学/2025年11月/教材", "業務関係/数学/2025年12月/教材")
        self.assertListed("業務関係/数学/同意書_v2.docx", "業務関係/数学/同意書_v1.docx")
        self.assertListed("業務関係/数学/配布.xlsx", "業務関係/数学/配布.xlsm")
        self.assertListed("業務関係/数学/13_進行マップ", "業務関係/数学/13_進行マップ（旧）")
        # 半角カナ・全角英数の違いは、今までどおり同じ名前として開く
        self.dirs(FULL)
        self.assertOpens("業務関係/数学/13_進行ﾏｯﾌﾟ", FULL)

    def test_71_dropped_version_word(self):
        """空白の後ろの「（旧）」「2026」を外した形で、今の物を自動で開かない。"""
        self.dirs(FULL)
        self.assertListed("業務関係/数学/13_進行マップ （旧）", FULL)
        self.assertListed("業務関係/数学/13_進行マップ 2026", FULL)
        self.assertOpens("業務関係/数学/13_進行マップ を確認してください。", FULL)

    # --- 書かれた親が実在し、別の枝で同じ末尾が見つかった
    def test_72_other_branch_is_listed_with_written_parent(self):
        self.dirs("業務関係/数学", "記録ノート/" + "数学/13_進行マップ")
        for text in (FULL, r"Q:\業務関係\数学\13_進行マップ"):
            self.assertListed(text, "記録ノート/数学/13_進行マップ", "業務関係/数学")

    # --- 会社のパスなのに、個人用の Dropbox にだけある
    def test_73_personal_dropbox_is_not_auto(self):
        home = self.T / "home"
        top = home / "サンプル・カンパニー合同会社 Dropbox"
        (top / TEAM / "記録ノート").mkdir(parents=True)
        (home / "Dropbox (Personal)" / "業務関係" / "数学" / "13_進行マップ").mkdir(parents=True)
        (self.T / "local" / "Dropbox").mkdir(parents=True)
        info = {"business": {"path": str(top / TEAM), "is_team": True},
                "personal": {"path": str(home / "Dropbox (Personal)"), "is_team": False}}
        (self.T / "local" / "Dropbox" / "info.json").write_text(json.dumps(info), encoding="utf-8")
        env = {"APPDATA": str(self.T / "none"), "LOCALAPPDATA": str(self.T / "local")}
        with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, env), \
                mock.patch.object(rs, "_logical_drives", lambda: []):
            rs.configure({})
            roots = rs.detect_roots()
            # 会社のフォルダは会社用の場所にだけ結び付ける
            self.assertEqual([os.path.normcase(a) for _, a in rs.AUTO_ANCHORS],
                             [os.path.normcase(str(top / TEAM) + "\\")])
            text = rf"C:\Users\tanaka\サンプル・カンパニー合同会社 Dropbox\{TEAM}\業務関係\数学\13_進行マップ"
            cands = rs.resolve(text, roots=roots)
            self.assertTrue(cands, text)
            self.assertFalse(rs.should_auto_open(cands), cands)

    def test_74_personal_only_dropbox_is_not_team_anchor(self):
        """個人用の Dropbox しか無い PC で、会社のフォルダの名前をその根に結び付けない。"""
        home = self.T / "home"
        (home / "Dropbox" / "業務関係").mkdir(parents=True)
        (self.T / "local" / "Dropbox").mkdir(parents=True)
        info = {"personal": {"path": str(home / "Dropbox"), "is_team": False}}
        (self.T / "local" / "Dropbox" / "info.json").write_text(json.dumps(info), encoding="utf-8")
        env = {"APPDATA": str(self.T / "none"), "LOCALAPPDATA": str(self.T / "local")}
        with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, env), \
                mock.patch.object(rs, "_logical_drives", lambda: []):
            rs.configure({})
            rs.detect_roots()
            self.assertEqual(rs.AUTO_ANCHORS, [])

    # --- 12 階層より深いパス
    def test_75_deep_path(self):
        deep = "/".join(f"d{i:02d}" for i in range(14))
        self.dirs(deep)
        self.assertOpens("Q:\\" + deep.replace("/", "\\"), deep)

    # --- 別々の行・引用に別の場所
    def test_76_two_paths_on_separate_lines(self):
        self.dirs(FULL, "業務関係/旧/控え")
        self.assertListed("業務関係/旧/控え\n" + FULL, "業務関係/旧/控え", FULL)
        self.assertListed("旧：業務関係/旧/控え\n新：" + FULL, "業務関係/旧/控え", FULL)
        self.assertListed(f"「{FULL}」と「業務関係/旧/控え」", "業務関係/旧/控え", FULL)
        # 同じ場所を 2 回書いただけなら開く。パスでない行があっても開く
        self.assertOpens(FULL + "\n" + FULL.replace("/", "\\"), FULL)
        self.assertOpens("お世話になっております。\n" + FULL + "\nよろしくお願いします。", FULL)

    # --- 4,000 文字を超える文
    def test_77_long_text(self):
        self.dirs(FULL + "/参考")
        text = "あ" * (3999 - len(FULL)) + "\n" + FULL + "/参考"
        self.assertOpens(text, FULL + "/参考")
        # 4,000 文字目で途中まで切れた行を、完全なパスとして開かない (末尾の行も長すぎて見ない)
        text = "あ" * (3999 - len(FULL)) + "\n" + FULL + "/参考" + "い" * 1200
        cands = self.r(text)
        self.assertFalse(rs.should_auto_open(cands) and self.paths(cands)[0] == self.want(FULL), cands)

    # --- 名前 1 つだけ
    def test_78_single_name(self):
        (self.H / "納品").mkdir()
        cands = self.r("納品")
        self.assertTrue(cands)
        self.assertFalse(rs.should_auto_open(cands), cands)
        self.dirs("記録ノート")
        self.assertOpens("記録ノート", "記録ノート")

    # --- 応答しない場所があったとき
    def test_79_unknown_folder_blocks_auto_open(self):
        self.dirs("数学/13_進行マップ")
        slow = self.T / "SLOW"
        (slow / "数学").mkdir(parents=True)
        real_exists, real_listdir = os.path.exists, os.listdir
        pre = str(slow).casefold()

        def wait(real):
            def f(path, *a, **k):
                if str(path).casefold().startswith(pre):
                    time.sleep(5)
                return real(path, *a, **k)
            return f

        roots = [(str(slow) + "\\", True), (str(self.B) + "\\", True)]
        with mock.patch.object(os.path, "exists", wait(real_exists)), \
                mock.patch.object(os, "listdir", wait(real_listdir)), \
                mock.patch.object(fs, "CALL_TIMEOUT", 0.5), mock.patch.object(fs, "PROBE_TIMEOUT", 0.3):
            cands = rs.resolve("数学/13_進行マップ", roots=roots)
        self.assertTrue(cands)
        self.assertEqual(os.path.normcase(cands[0].path), self.want("数学/13_進行マップ"))
        self.assertFalse(rs.should_auto_open(cands), cands)

    def test_80_thread_limit_and_name_limit(self):
        clock = fs.Clock(10)
        with mock.patch.object(fs, "MAX_PENDING", 0):
            self.assertFalse(fs.call(clock, os.path.exists, str(self.B), default=False))
        self.assertEqual(clock.unknown, 1)
        clock = fs.Clock(10)
        names = [f"n{i}" for i in range(rs.MAX_FUZZY_NAMES + 5)]
        self.assertEqual(len(rs._best_names(clock, "n1x", names)), rs.MAX_FUZZY_NAMES)
        self.assertEqual(clock.unknown, 1)

    # --- 読み方 (parse)
    def test_81_parse_forms(self):
        def comps(text):
            return [(v.drive, v.comps) for v in parse_variants(text)]
        self.assertIn(("", ["Users", "hanako", "a"]), comps("file:///Users/hanako/a"))
        self.assertIn(("\\\\nas\\共有", ["資料"]), comps("file://nas/共有/資料"))
        self.assertIn(("", ["Users", "x", "y"]), comps("file://localhost/Users/x/y"))
        self.assertIn(("", ["業務関係", "数学 A", "資料"]),
                      comps("https://www.dropbox.com/home/業務関係/数学 A/資料"))
        self.assertEqual(comps("業務関係/数学 > 13_進行マップ")[0], ("", ["業務関係", "数学", "13_進行マップ"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
