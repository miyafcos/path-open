"""path_open の解決処理のテスト (一時フォルダに X:・ホーム・G: に見立てたフォルダを作る)。

実行: python -X utf8 test_path_open.py
遅いドライブ・応答しないネットワークの場所は、os.path の関数を差し替えて再現する。
"""
from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_fs as fs  # noqa: E402
import path_open_files as pf  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_settings as st  # noqa: E402
from path_open_parse import parse_variants  # noqa: E402

REAL_EXISTS, REAL_ISDIR, REAL_ISFILE, REAL_LISTDIR = os.path.exists, os.path.isdir, os.path.isfile, os.listdir


def _slowed(prefixes: list[str], only: tuple[str, ...] = ("exists", "isdir", "isfile", "listdir"), counter=None):
    """prefixes で始まるパスへの呼び出しを 30 秒止める差し替えを返す。"""
    pre = [p.casefold() for p in prefixes]

    def wrap(name, real):
        def f(path, *a, **k):
            if counter is not None:
                counter.append(name)
            if name in only and any(str(path).casefold().startswith(p) for p in pre):
                time.sleep(30)
            return real(path, *a, **k)
        return f

    return [
        mock.patch.object(os.path, "exists", wrap("exists", REAL_EXISTS)),
        mock.patch.object(os.path, "isdir", wrap("isdir", REAL_ISDIR)),
        mock.patch.object(os.path, "isfile", wrap("isfile", REAL_ISFILE)),
        mock.patch.object(os, "listdir", wrap("listdir", REAL_LISTDIR)),
    ]


class ResolveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="path_open_test_")
        t = Path(cls._tmp.name)
        cls.X, cls.H, cls.G, cls.S = t / "X", t / "H", t / "G", t / "SLOW"
        dirs = [
            cls.X / "業務関係" / "数学" / "13_進行マップ",
            cls.X / "業務関係" / "ACMEBOOK" / "03_戻し(先方)",
            cls.X / "業務関係" / "ACMEBOOK" / "04_戻し",
            cls.X / "業務関係" / "見積／請求",
            cls.X / "業務関係" / "$OS" / "資料",
            cls.X / "共通" / "a",
            cls.X / "ガイド" / "資料",
            cls.H / "_docs" / "foo",
            cls.H / "共通" / "a",
            cls.H / "納品" / "2024",
            cls.G / "マイドライブ" / "1_保管用" / "資料",
            cls.S / "業務関係",
        ]
        for d in dirs:
            d.mkdir(parents=True)
        mp = cls.X / "業務関係" / "数学" / "13_進行マップ"
        (mp / "見積.pdf").write_bytes(b"%PDF")
        (mp / "見積.xlsm").write_bytes(b"PK")
        cls.roots = [(str(cls.X) + "\\", True), (str(cls.H) + "\\", False), (str(cls.H / "_docs") + "\\", False),
                     (str(cls.G / "マイドライブ") + "\\", True), (str(cls.G) + "\\", False)]
        cls.target = str(mp)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        fs._DEAD.clear()
        p = mock.patch.object(rs, "ANCHORS", [("サンプル・カンパニー山田\u3000太郎", str(self.X) + "\\")])
        p.start()
        self.addCleanup(p.stop)

    def r(self, text: str, roots=None) -> list[rs.Cand]:
        return rs.resolve(text, roots=roots or self.roots)

    def assertOpens(self, text: str, path: str, kind: str | None = None, roots=None) -> rs.Cand:
        cands = self.r(text, roots)
        self.assertTrue(cands, f"候補なし: {text!r}")
        self.assertTrue(rs.should_auto_open(cands), f"自動で開かない: {text!r} -> {cands}")
        self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(path))
        if kind:
            self.assertEqual(cands[0].kind, kind)
        return cands[0]

    def assertListed(self, text: str, path: str) -> list[rs.Cand]:
        """自動では開かず、一覧に path が出る。"""
        cands = self.r(text)
        self.assertFalse(rs.should_auto_open(cands), f"自動で開いてしまう: {text!r} -> {cands}")
        self.assertIn(os.path.normcase(path), [os.path.normcase(c.path) for c in cands])
        return cands

    # --- 01-08 そのまま・途中から・他人の PC・Mac・URL
    def test_01_relative(self):
        self.assertOpens("業務関係/数学/13_進行マップ", self.target, "mapped")

    def test_02_absolute_exact(self):
        c = self.assertOpens(self.target, self.target, "exact")
        self.assertTrue(c.is_dir)

    def test_03_other_users_dropbox(self):
        text = r"C:\Users\tanaka\サンプル・カンパニー合同会社 Dropbox\サンプル・カンパニー山田　太郎\業務関係\数学\13_進行マップ"
        self.assertOpens(text, self.target, "mapped")

    def test_04_mac_path(self):
        text = "/Users/tanaka/Library/CloudStorage/Dropbox-サンプル・カンパニー合同会社/サンプル・カンパニー山田　太郎/業務関係/数学/13_進行マップ"
        self.assertOpens(text, self.target, "mapped")

    def test_05_dropbox_web_url_with_preview(self):
        q = urllib.parse.quote("業務関係")
        c = self.assertOpens(f"https://www.dropbox.com/home/{q}/数学/13_進行マップ?preview=見積.pdf",
                             self.target + "\\見積.pdf", "mapped")
        self.assertTrue(c.is_file)
        self.assertFalse(c.is_dir)

    def test_06_file_url(self):
        url = "file:///" + urllib.parse.quote(self.target.replace("\\", "/"), safe="/:")
        self.assertOpens(url, self.target, "exact")

    def test_07_fullwidth_yen_separators(self):
        self.assertOpens("業務関係￥数学￥13_進行マップ", self.target, "mapped")

    def test_08_fullwidth_slash_inside_real_name(self):
        self.assertOpens("業務関係/見積／請求", str(self.X / "業務関係" / "見積／請求"), "mapped")

    # --- 09-14 文の中・ゴミ付き・ラベル付き
    def test_09_wrapped_and_trailing_words(self):
        self.assertOpens("「業務関係\\数学\\13_進行マップ」に置きました。", self.target)

    def test_10_bullet_and_backticks(self):
        self.assertOpens("- `業務関係/数学/13_進行マップ`", self.target, "mapped")

    def test_11_multiline_message(self):
        self.assertOpens("お疲れ様です。\n下記に置きました\n業務関係/数学/13_進行マップ\nよろしくお願いします。",
                         self.target, "mapped")

    def test_12_label_prefix(self):
        self.assertOpens("場所：業務関係/数学/13_進行マップ", self.target, "mapped")

    def test_13_file_inside_folder(self):
        c = self.assertOpens("業務関係/数学/13_進行マップ/見積.pdf", self.target + "\\見積.pdf", "mapped")
        self.assertTrue(c.is_file)

    def test_14_quoted_absolute(self):
        self.assertOpens(f'"{self.target}"', self.target, "exact")

    # --- 15-17 名前が少し違う
    def test_15_halfwidth_kana(self):
        self.assertOpens("業務関係/数学/13_進行ﾏｯﾌﾟ", self.target, "fuzzy")

    def test_16_number_prefix_kept(self):
        self.assertOpens("業務関係/ACMEBOOK/03_戻し", str(self.X / "業務関係" / "ACMEBOOK" / "03_戻し(先方)"), "fuzzy")

    def test_17_typo_in_middle(self):
        self.assertOpens("業務関係/数学x/13_進行マップ", self.target, "fuzzy")

    # --- 18-20 選ばせる・見つからない
    def test_18_ambiguous_two_roots(self):
        cands = self.r("共通/a")
        self.assertFalse(rs.should_auto_open(cands))
        self.assertEqual({os.path.normcase(c.path) for c in cands},
                         {os.path.normcase(str(self.X / "共通" / "a")), os.path.normcase(str(self.H / "共通" / "a"))})

    def test_19_partial(self):
        cands = self.r("業務関係/数学/ないフォルダXYZ987")
        self.assertFalse(rs.should_auto_open(cands))
        self.assertEqual(cands[0].kind, "partial")
        self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(str(self.X / "業務関係" / "数学")))

    def test_20_not_found(self):
        self.assertEqual(self.r("存在しない階層QQ/どこにもないZZ"), [])

    # --- 21-24 遅いドライブ・時間切れ
    def test_21_slow_root_does_not_block_x(self):
        roots = self.roots + [(str(self.S) + "\\", True)]
        patches = _slowed([str(self.S)])
        with mock.patch.object(fs, "volume", lambda p: "SLOW" if p.casefold().startswith(str(self.S).casefold()) else "FAST"):
            for p in patches:
                p.start()
            try:
                t0 = time.monotonic()
                self.assertOpens("業務関係/数学/13_進行マップ", self.target, "mapped", roots=roots)
                self.assertOpens("/Users/tanaka/Dropbox/業務関係/数学/13_進行マップ", self.target, "mapped", roots=roots)
                self.assertLess(time.monotonic() - t0, fs.PROBE_TIMEOUT + 2.0)
                self.assertIn("SLOW", fs.dead_volumes())
            finally:
                for p in patches:
                    p.stop()

    def test_22_timeout_on_type_check_never_startfiles(self):
        xlsm = self.target + "\\見積.xlsm"
        patches = _slowed([xlsm], only=("isdir", "isfile"))
        for p in patches:
            p.start()
        try:
            cands = self.r("業務関係/数学/13_進行マップ/見積.xlsm")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(xlsm))
        self.assertFalse(cands[0].is_dir)
        with mock.patch.object(po, "_launch_folder") as launch, mock.patch.object(po.subprocess, "Popen") as popen:
            po.open_in_explorer(cands[0])
        launch.assert_called_once_with(xlsm, False)  # フォルダと確かめられない物は、場所を見せるだけ

    def test_23_folder_uses_launch_folder(self):
        c = rs.Cand(self.target, "exact", is_dir=True)
        with mock.patch.object(po, "_launch_folder") as launch, mock.patch.object(po.subprocess, "Popen") as popen:
            po.open_in_explorer(c)
        launch.assert_called_once_with(self.target, True)
        popen.assert_not_called()

    def test_24_unresponsive_unc_falls_back_to_roots(self):
        patches = _slowed(["\\\\nas01"]) + [mock.patch.object(fs.servers, "_visited", lambda: {("nas01", "share")}),
                                           mock.patch.object(fs.servers, "_CACHE", None)]  # 使ったことのある共有
        for p in patches:
            p.start()
        try:
            t0 = time.monotonic()
            self.assertOpens(r"\\nas01\share\業務関係\数学\13_進行マップ", self.target, "mapped")
            self.assertLess(time.monotonic() - t0, fs.CALL_TIMEOUT + 2.0)
        finally:
            for p in patches:
                p.stop()

    # --- 25-29 前後に文字が付く・かっこ・行の位置
    def test_25_leading_sentence_and_trailing_sentence(self):
        self.assertOpens("資料は業務関係/数学/13_進行マップに置きました", self.target)

    def test_26_list_number(self):
        self.assertOpens("1. 業務関係/数学/13_進行マップ", self.target)

    def test_27_label_with_space(self):
        self.assertOpens("場所 業務関係/数学/13_進行マップ", self.target)

    def test_28_balanced_brackets(self):
        for text in ("（業務関係/数学/13_進行マップ）", "(業務関係/数学/13_進行マップ)", "【業務関係/数学/13_進行マップ】"):
            with self.subTest(text=text):
                self.assertOpens(text, self.target, "mapped")

    def test_29_path_on_sixth_line(self):
        text = "お疲れ様です。\n1 行目\n2 行目\n3 行目\n4 行目\n" + self.target
        self.assertOpens(text, self.target, "exact")

    # --- 30-34 間違ったフォルダを自動で開かない・数を抑える
    def test_30_much_shorter_real_name_is_not_auto(self):
        cands = self.r(str(self.X / "業務関係" / "数学_2024年度_第3回模試_最終"))
        self.assertFalse(rs.should_auto_open(cands))

    def test_31_many_separators_are_capped(self):
        calls: list[str] = []
        patches = _slowed([], counter=calls)
        for p in patches:
            p.start()
        try:
            self.r("a/" * 300 + "b\n" + "c/" * 150 + "d")
        finally:
            for p in patches:
                p.stop()
        self.assertLessEqual(len(calls), fs.MAX_CALLS + len(self.roots) + 2 * rs.MAX_CANDIDATES)

    def test_32_last_component_only_is_listed(self):
        self.assertListed("/Users/tanaka/Library/CloudStorage/Dropbox-x/サンプル/業務関係", str(self.X / "業務関係"))

    def test_33_useless_partial_is_dropped(self):
        self.assertOpens("~/Library/CloudStorage/x/業務関係/数学/13_進行ﾏｯﾌﾟ", self.target, "fuzzy")

    def test_34_two_level_match_under_weak_root_is_listed(self):
        self.assertListed(r"C:\Users\tanaka\Desktop\納品\2024", str(self.H / "納品" / "2024"))

    # --- 35-39 文字の形・区切り・環境変数・ログ
    def test_35_nfd_from_mac(self):
        self.assertOpens(unicodedata.normalize("NFD", "ガイド/資料"), str(self.X / "ガイド" / "資料"), "mapped")

    def test_36_arrow_separators(self):
        for text in ("業務関係 > 数学 > 13_進行マップ", "業務関係→数学→13_進行マップ"):
            with self.subTest(text=text):
                self.assertOpens(text, self.target, "mapped")

    def test_37_decoded_dropbox_url_with_fullwidth_space(self):
        self.assertOpens("https://www.dropbox.com/home/サンプル・カンパニー山田　太郎/業務関係/数学",
                         str(self.X / "業務関係" / "数学"), "mapped")

    def test_38_dollar_name_is_not_expanded(self):
        self.assertOpens("業務関係/$OS/資料", str(self.X / "業務関係" / "$OS" / "資料"), "mapped")

    def test_39_log_does_not_keep_clipboard_text(self):
        with tempfile.TemporaryDirectory() as d:
            logp = Path(d) / "path_open.log"
            with mock.patch.object(po, "LOG_PATH", logp), mock.patch.object(rs, "current_roots", lambda: self.roots):
                self.assertEqual(po.handle("password-QQ-123456", interactive=False), "not_found")
            body = logp.read_text(encoding="utf-8")
        self.assertNotIn("password-QQ-123456", body)
        self.assertIn("sha256", body)

    # --- 40 X: の根にあたる名前の階層
    def test_40_anchor_member_folder(self):
        for text in ("/Users/tanaka/Library/CloudStorage/Dropbox-サンプル/サンプル・カンパニー山田　太郎/業務関係",
                     r"\サンプル・カンパニー合同会社 Dropbox\サンプル・カンパニー山田 太郎\業務関係",
                     r"D:\Dropbox\サンプル・カンパニー山田　太郎\業務関係"):
            with self.subTest(text=text):
                self.assertOpens(text, str(self.X / "業務関係"), "mapped")

    # --- 41-45 ほかの PC 向け: 設定ファイル・場所の自動探索・入れる
    def test_41_configure_roots_and_resolve_without_roots_arg(self):
        cfg = {"roots": [{"path": str(self.X), "strong": True}],
               "anchors": [{"name": "チームX", "path": str(self.X)}],
               "detect": {"dropbox": False, "google_drive": False, "fixed_drives": False}}
        try:
            rs.configure(cfg)
            self.assertEqual(rs.current_roots()[0], (str(self.X) + "\\", True))
            cands = rs.resolve("業務関係/数学/13_進行マップ")
            self.assertTrue(rs.should_auto_open(cands))
            self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(self.target))
            cands = rs.resolve("/Users/a/Dropbox/チームX/業務関係/ACMEBOOK")
            self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(str(self.X / "業務関係" / "ACMEBOOK")))
        finally:
            rs.configure({})

    def test_42_detect_dropbox_and_google_drive(self):
        with tempfile.TemporaryDirectory() as d:
            home, appdata, biz = Path(d) / "home", Path(d) / "appdata", Path(d) / "biz"
            (home / "会社 Dropbox" / "チームA" / "業務関係").mkdir(parents=True)
            (home / "My Drive" / "資料").mkdir(parents=True)
            (biz / "チームB").mkdir(parents=True)
            (appdata / "Dropbox").mkdir(parents=True)
            (appdata / "Dropbox" / "info.json").write_text(
                '{"business": {"path": "%s", "is_team": true}}' % str(biz).replace("\\", "\\\\"), encoding="utf-8")
            env = {"APPDATA": str(appdata), "LOCALAPPDATA": str(Path(d) / "none")}
            with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, env), \
                    mock.patch.object(rs, "_logical_drives", lambda: []):
                rs.configure({})
                roots = rs.detect_roots()
        got = {(os.path.normcase(r), s) for r, s in roots}
        for want, strong in [(biz, True), (biz / "チームB", True), (home / "My Drive", True), (home, False)]:
            self.assertIn((os.path.normcase(str(want) + "\\"), strong), got)
        # info.json があれば、ホームの名前だけで拾ったフォルダ (古い残りかもしれない) は使わない
        paths = {os.path.normcase(r) for r, _ in roots}
        self.assertNotIn(os.path.normcase(str(home / "会社 Dropbox") + "\\"), paths)
        self.assertNotIn(os.path.normcase(str(home / "会社 Dropbox" / "チームA") + "\\"), paths)

    def test_43_detect_skips_junction_children(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            dbx = home / "会社 Dropbox"
            (dbx / "本物").mkdir(parents=True)
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dbx / "リンク"), str(self.X)],
                               capture_output=True)
            if r.returncode != 0:
                self.skipTest("ジャンクションを作れない")
            with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}), \
                    mock.patch.object(rs, "_logical_drives", lambda: []):
                rs.configure({})
                names = [Path(p.rstrip("\\")).name for p, _ in rs.detect_roots()]
            os.rmdir(dbx / "リンク")  # ジャンクションだけを外す (リンク先は消えない)
        self.assertIn("本物", names)
        self.assertNotIn("リンク", names)

    def test_44_install_script_mode_makes_shortcut(self):
        with tempfile.TemporaryDirectory() as d:
            lnk = Path(d) / "Startup" / po.LNK_NAME
            menu = Path(d) / po.MENU_LNK_NAME
            with mock.patch.object(po, "startup_lnk", lambda: lnk), mock.patch.object(po, "quit_running", lambda: True), \
                    mock.patch.object(po, "menu_lnk", lambda: menu), \
                    mock.patch.object(po, "LOG_PATH", Path(d) / "log.txt"), \
                    mock.patch.object(pf, "STARTUP_APPROVED_KEY", r"Software\PathOpenTest_none"):
                self.assertEqual(po.install(confirm=False, launch=False), 0)
            self.assertTrue(lnk.exists())
            self.assertTrue(menu.exists())
            ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=New-Object -ComObject WScript.Shell; "
                  "foreach ($p in @($env:L, $env:M)) { $l=$s.CreateShortcut($p); $l.TargetPath; $l.Arguments }")
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                                 env=dict(os.environ, L=str(lnk), M=str(menu)),
                                 capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertIn("pythonw.exe", lines[0].lower())
        self.assertIn("path_open.py", lines[1])
        self.assertIn("--serve", lines[1])
        self.assertIn("--settings", lines[3])

    def test_45_config_file_errors_do_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(po, "APP_DIR", Path(d)), mock.patch.object(po, "LOG_PATH", Path(d) / "log.txt"):
                (Path(d) / po.CONFIG_NAME).write_text("{ こわれた", encoding="utf-8")
                self.assertEqual(po.load_config(), {})
                po.apply_config({"roots": [{"no_path": 1}]})  # 形の違う設定
                self.assertEqual(rs.DEFAULT_ROOTS, [])
        rs.configure({})

    # --- 46-56 ログ・設定・入れる/外す・探す場所が多い PC
    def test_46_detect_dropbox_by_name_without_info_json(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            (home / "会社 Dropbox" / "チームA").mkdir(parents=True)
            env = {"APPDATA": str(Path(d) / "none"), "LOCALAPPDATA": str(Path(d) / "none")}
            with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, env), \
                    mock.patch.object(rs, "_logical_drives", lambda: []):
                rs.configure({})
                got = {(os.path.normcase(r), s) for r, s in rs.detect_roots()}
        self.assertIn((os.path.normcase(str(home / "会社 Dropbox") + "\\"), True), got)
        self.assertIn((os.path.normcase(str(home / "会社 Dropbox" / "チームA") + "\\"), True), got)

    def test_47_many_roots_do_not_use_up_calls(self):
        """探す場所が 60 か所あっても、深いパスと前後に文の付いたパスを自動で開く。"""
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            deep = base / "home" / "a1" / "a2" / "a3" / "a4" / "a5" / "a6" / "a7" / "a8" / "a9"
            deep.mkdir(parents=True)
            many = []
            for i in range(60):
                (base / "dbx" / f"チーム{i:02d}").mkdir(parents=True)
                many.append((str(base / "dbx" / f"チーム{i:02d}") + "\\", True))
            roots = many + [(str(base / "home") + "\\", False)]
            cands = rs.resolve(r"C:\Users\tanaka\a1\a2\a3\a4\a5\a6\a7\a8\a9", roots=roots)
            self.assertTrue(rs.should_auto_open(cands), cands)
            self.assertEqual(os.path.normcase(cands[0].path), os.path.normcase(str(deep)))
            cands = rs.resolve(r"資料は a1\a2\a3\a4\a5\a6\a7\a8\a9 に置きました", roots=roots)
            self.assertTrue(rs.should_auto_open(cands), cands)

    def test_48_copy_exe_drops_zone_identifier_and_retries(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "src.exe", Path(d) / "dst.exe"
            src.write_bytes(b"MZ")
            with open(str(src) + ":Zone.Identifier", "w", encoding="ascii") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
            real = shutil.copyfile
            fails = [PermissionError("使用中"), PermissionError("使用中")]

            def flaky(a, b):
                if fails:
                    raise fails.pop()
                return real(a, b)

            with mock.patch.object(pf.shutil, "copyfile", flaky):
                pf.swap_exe(pf.stage_exe(src, dst, wait=5), dst)
            self.assertEqual(dst.read_bytes(), b"MZ")
            self.assertFalse(os.path.exists(str(dst) + ":Zone.Identifier"))
            with mock.patch.object(pf.shutil, "copyfile", mock.Mock(side_effect=PermissionError("使用中"))):
                with self.assertRaises(PermissionError):
                    pf.stage_exe(src, dst, wait=0.3)

    def test_49_enable_startup_entry(self):
        import winreg

        key = rf"Software\PathOpenTest_{os.getpid()}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, "off.lnk", 0, winreg.REG_BINARY, b"\x03" + bytes(11))
            winreg.SetValueEx(k, "on.lnk", 0, winreg.REG_BINARY, b"\x02" + bytes(11))
        try:
            with mock.patch.object(pf, "STARTUP_APPROVED_KEY", key):
                self.assertTrue(pf.enable_startup_entry("off.lnk"))
                self.assertFalse(pf.enable_startup_entry("on.lnk"))
                self.assertFalse(pf.enable_startup_entry("none.lnk"))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                self.assertEqual(winreg.QueryValueEx(k, "off.lnk")[0][0], 2)
        finally:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)  # このテストで作ったキーだけ

    def test_50_install_asks_before_replacing_other_version(self):
        with tempfile.TemporaryDirectory() as d:
            lnk = Path(d) / po.LNK_NAME
            msg = mock.Mock(side_effect=[po.IDYES, 7])  # 入れる: はい / 置き換える: いいえ
            quit_ = mock.Mock(return_value=True)
            with mock.patch.object(po, "startup_lnk", lambda: lnk), mock.patch.object(po, "message", msg), \
                    mock.patch.object(po, "menu_lnk", lambda: Path(d) / po.MENU_LNK_NAME), \
                    mock.patch.object(po, "_shortcut_target", lambda _p: r"C:\other\PathOpen.exe"), \
                    mock.patch.object(po, "_is_admin", lambda: False), mock.patch.object(po, "quit_running", quit_), \
                    mock.patch.object(po, "LOG_PATH", Path(d) / "log.txt"):
                self.assertEqual(po.install(confirm=True, launch=False), 0)
            self.assertIn("置き換えますか", msg.call_args_list[1][0][0])
            quit_.assert_not_called()
            self.assertFalse(lnk.exists())

    def test_51_install_failure_is_logged_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            logp = Path(d) / "log.txt"
            with mock.patch.object(po, "startup_lnk", lambda: Path(d) / po.LNK_NAME), \
                    mock.patch.object(po, "menu_lnk", lambda: Path(d) / po.MENU_LNK_NAME), \
                    mock.patch.object(po, "quit_running", lambda: True), mock.patch.object(po, "LOG_PATH", logp), \
                    mock.patch.object(po, "make_shortcut", mock.Mock(side_effect=OSError("書けない"))):
                self.assertEqual(po.install(confirm=False, launch=False), 1)
            self.assertIn("install_failed", logp.read_text(encoding="utf-8"))

    def test_52_home_and_system_drive_are_never_marked_dead(self):
        fs.mark_dead(rs.HOME + "\\x")
        fs.mark_dead((os.environ.get("SystemDrive") or "C:") + "\\x")
        self.assertEqual(fs.dead_volumes(), [])
        fs.mark_dead("Q:\\x")
        self.assertEqual(fs.dead_volumes(), ["Q:"])

    def test_53_my_drive_kept_on_english_pc_and_aliased_on_japanese_pc(self):
        with tempfile.TemporaryDirectory() as d:
            en = Path(d) / "My Drive" / "資料"
            en.mkdir(parents=True)
            self.assertOpens(str(en), str(en), "exact")
        self.assertOpens(r"G:\My Drive\1_保管用\資料", str(self.G / "マイドライブ" / "1_保管用" / "資料"))

    def test_54_stale_detection_refreshes_in_background(self):
        def slow_detect():
            time.sleep(1.5)
            return [("Z:\\new\\", True)]

        try:
            rs.configure({})
            rs._DETECTED = (time.monotonic() - rs.DETECT_TTL - 1, [("Z:\\old\\", True)])
            with mock.patch.object(rs, "detect_roots", slow_detect):
                t0 = time.monotonic()
                self.assertEqual(rs.current_roots(), [("Z:\\old\\", True)])
                self.assertLess(time.monotonic() - t0, 0.5)
                for _ in range(40):
                    if rs._DETECTED[1] == [("Z:\\new\\", True)]:
                        break
                    time.sleep(0.1)
                self.assertEqual(rs.current_roots(), [("Z:\\new\\", True)])
        finally:
            rs.configure({})

    def test_55_google_drive_under_home_is_not_a_drive_letter(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            (home / "マイドライブ").mkdir(parents=True)
            with mock.patch.object(rs, "HOME", str(home)), \
                    mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}), \
                    mock.patch.object(rs, "_logical_drives", lambda: ["Q", "R"]), \
                    mock.patch.object(rs, "_drive_type", lambda L: 3):
                rs.configure({})
                roots = [r for r, _ in rs.detect_roots()]
        drive = str(home)[0].upper() + ":\\"
        self.assertNotIn(drive, roots)  # ホームの下のマイドライブで、ホームのドライブを足さない
        self.assertEqual(roots[-2:], ["Q:\\", "R:\\"])
        rs.configure({})

    def test_56_network_drive_is_not_probed_for_google_drive(self):
        seen: list[str] = []
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(rs, "HOME", d), mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": ""}), \
                    mock.patch.object(rs, "_logical_drives", lambda: ["Q", "N"]), \
                    mock.patch.object(rs, "_drive_type", lambda L: 4 if L == "N" else 3), \
                    mock.patch.object(rs, "_isdirs", lambda ps, timeout=1.5: seen.extend(ps) or []):
                rs.configure({})
                rs.detect_roots()
        self.assertTrue(any(p.startswith("Q:") for p in seen))
        self.assertFalse(any(p.startswith("N:") for p in seen))
        rs.configure({})

    # --- 57-66 キーを変える・設定画面・アプリの一覧 (PC に慣れていない人向け)
    def test_57_hotkey_parse_and_label(self):
        hk = st.parse("Ctrl+Alt+O")
        self.assertEqual((hk.mods, hk.vk), (st.MOD_CONTROL | st.MOD_ALT, 0x4F))
        self.assertEqual(hk.label, "Ctrl + Alt + O")
        self.assertEqual(st.parse(" alt + ctrl + f5 ").text(), "Ctrl+Alt+F5")
        self.assertEqual(st.parse("Ctrl+Shift+7").label, "Ctrl + Shift + 7")
        for bad in ("", "O", "Ctrl+C", "Alt+F4", "Shift+Win+A", "Ctrl+Alt+Esc", "Ctrl+Alt+F13", "Ctrl+Hyper+O", "Ctrl+Alt+あ"):
            with self.subTest(bad=bad):
                self.assertIsNone(st.parse(bad))
        self.assertEqual(st.DEFAULT_HOTKEY, hk)

    def test_58_captured_key_rules(self):
        ca = st.MOD_CONTROL | st.MOD_ALT
        self.assertEqual(st.captured(0x11, st.MOD_CONTROL), (None, ""))  # Ctrl だけ: 待つ
        self.assertEqual(st.captured(0x50, ca), (st.Hotkey(ca, 0x50), ""))
        hk, msg = st.captured(0x43, st.MOD_CONTROL)  # Ctrl+C はコピーを奪うので断る
        self.assertIsNone(hk)
        self.assertIn("2 つ以上", msg)
        hk, msg = st.captured(0x20, ca)  # 空白キー
        self.assertIsNone(hk)
        self.assertIn("英字", msg)

    def test_59_hotkey_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "settings.json"
            self.assertEqual(st.load_hotkey(p), st.DEFAULT_HOTKEY)
            st.save_hotkey(p, st.parse("Ctrl+Alt+P"))
            self.assertEqual(st.load_hotkey(p).text(), "Ctrl+Alt+P")
            p.write_text("{ こわれた", encoding="utf-8")
            self.assertEqual(st.load_hotkey(p), st.DEFAULT_HOTKEY)
            p.write_text('{"hotkey": "Ctrl+C"}', encoding="utf-8")
            self.assertEqual(st.load_hotkey(p), st.DEFAULT_HOTKEY)

    def test_60_try_register_releases_the_key(self):
        hk = st.parse("Ctrl+Alt+Shift+F11")
        self.assertTrue(st.try_register(hk))
        self.assertTrue(st.try_register(hk))  # 1 回目で外していれば 2 回目も取れる

    def test_61_apply_hotkey(self):
        with tempfile.TemporaryDirectory() as d:
            sp = Path(d) / "settings.json"
            restart = mock.Mock(return_value=True)
            with mock.patch.object(po, "SETTINGS_PATH", sp), mock.patch.object(po, "LOG_PATH", Path(d) / "log.txt"), \
                    mock.patch.object(po, "HOTKEY", st.DEFAULT_HOTKEY), mock.patch.object(po, "restart_resident", restart), \
                    mock.patch.object(po, "startup_lnk", lambda: sp):  # 入っている扱い (存在するファイル)
                sp.write_text("{}", encoding="utf-8")
                with mock.patch.object(st, "try_register", lambda hk: False):
                    self.assertIn("ほかのソフト", po._apply_hotkey(st.parse("Ctrl+Alt+P")))
                restart.assert_not_called()
                with mock.patch.object(st, "try_register", lambda hk: True):
                    self.assertEqual(po._apply_hotkey(st.parse("Ctrl+Alt+P")), "")
                restart.assert_called_once()
                self.assertEqual(po.HOTKEY.text(), "Ctrl+Alt+P")
                self.assertEqual(st.load_hotkey(sp).text(), "Ctrl+Alt+P")

    def test_62_double_click_action(self):
        self.assertEqual(po.double_click_action(False, False, False, False), "install")
        self.assertEqual(po.double_click_action(True, False, False, False), "install")
        self.assertEqual(po.double_click_action(True, False, True, False), "update")
        self.assertEqual(po.double_click_action(True, False, True, True), "settings")
        self.assertEqual(po.double_click_action(True, True, True, True), "settings")

    def test_63_uninstall_registry(self):
        import winreg

        key = rf"Software\PathOpenTest_uninst_{os.getpid()}"
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "PathOpen.exe"
            exe.write_bytes(b"MZ" * 1000)
            with mock.patch.object(pf, "UNINSTALL_KEY", key):
                try:
                    self.assertFalse(pf.uninstall_registered(exe))
                    pf.register_uninstall(exe)
                    self.assertTrue(pf.uninstall_registered(exe))
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                        self.assertEqual(winreg.QueryValueEx(k, "DisplayName")[0], "パスを開く")
                        self.assertEqual(winreg.QueryValueEx(k, "UninstallString")[0], f'"{exe}" --uninstall')
                    self.assertTrue(pf.unregister_uninstall())
                    self.assertFalse(pf.unregister_uninstall())
                finally:
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)  # このテストで作ったキーだけ
                    except OSError:
                        pass

    def test_64_remove_entries_removes_both_shortcuts(self):
        with tempfile.TemporaryDirectory() as d:
            lnk, menu = Path(d) / "a.lnk", Path(d) / "b.lnk"
            lnk.write_bytes(b"x")
            menu.write_bytes(b"x")
            with mock.patch.object(po, "startup_lnk", lambda: lnk), mock.patch.object(po, "menu_lnk", lambda: menu), \
                    mock.patch.object(po, "quit_running", lambda: True), mock.patch.object(po, "LOG_PATH", Path(d) / "l"):
                self.assertTrue(po._remove_entries())
            self.assertFalse(lnk.exists())
            self.assertFalse(menu.exists())

    def test_65_settings_window_builds_without_showing(self):
        applied: list[st.Hotkey] = []
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: applied.append(hk) or "", lambda: "外しました。",
                              header="入れました。", show=False)
        try:
            self.assertEqual(w.key_label.cget("text"), "Ctrl + Alt + O")
            w.set_key(st.parse("Ctrl+Alt+P"))
            self.assertEqual(applied, [st.parse("Ctrl+Alt+P")])
            self.assertEqual(w.key_label.cget("text"), "Ctrl + Alt + P")
            w.set_key(st.parse("Ctrl+Alt+P"))  # 同じキー: もう一度は変えない
            self.assertEqual(len(applied), 1)
            w.start_capture()
            self.assertTrue(w.capturing)
            w.on_key(type("E", (), {"keycode": st.VK_ESCAPE})())
            self.assertFalse(w.capturing)
            self.assertEqual(w.key_label.cget("text"), "Ctrl + Alt + P")
        finally:
            w.root.destroy()

    def test_66_settings_window_shows_error_and_keeps_key(self):
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "Ctrl + Alt + P は、ほかのソフトが使っています。",
                              lambda: "", show=False)
        try:
            w.set_key(st.parse("Ctrl+Alt+P"))
            self.assertEqual(w.key_label.cget("text"), "Ctrl + Alt + O")
            self.assertIn("ほかのソフト", w.status.cget("text"))
        finally:
            w.root.destroy()

    # --- 部品
    def test_similarity_number_penalty(self):
        self.assertLess(rs.similarity("03_戻し", "04_戻し"), rs.FUZZY_MIN)
        self.assertEqual(rs.similarity("13_進行ﾏｯﾌﾟ", "13_進行マップ"), 1.0)
        self.assertLess(rs.similarity("数学_2024年度_第3回模試_最終", "数学"), rs.AUTO_OPEN_SCORE)

    def test_rewrite_old_dropbox_to_x(self):
        old = rs.HOME + "\\サンプル・カンパニー合同会社 Dropbox\\サンプル・カンパニー山田\u3000太郎\\業務関係"
        try:
            rs.configure({"rewrites": [{"from": "~\\サンプル・カンパニー合同会社 Dropbox\\サンプル・カンパニー山田\u3000太郎",
                                        "to": "X:"}]})
            self.assertEqual(rs._rewrite(old), "X:\\業務関係")
            self.assertEqual(rs._rewrite("D:\\a"), "D:\\a")
        finally:
            rs.configure({})

    def test_url_other_than_dropbox_is_ignored(self):
        self.assertEqual(self.r("https://example.com/業務関係/数学"), [])

    def test_67_official_dropbox_team_folder_without_config(self):
        """設定ファイルの無い PC (公式の Dropbox アプリ)。info.json がチームのフォルダを指す形と、
        「… Dropbox」の根を指す形の両方で、途中 2 階層と半角の空白に崩れたチームのフォルダ名が自動で開く。"""
        team = "サンプル・カンパニー山田\u3000太郎"
        for points_team in (True, False):
            with self.subTest(points_team=points_team), tempfile.TemporaryDirectory() as d:
                home = Path(d) / "home"
                top = home / "サンプル・カンパニー合同会社 Dropbox"
                (top / team / "業務関係" / "数学" / "13_進行マップ").mkdir(parents=True)
                (top / "田中 太郎").mkdir()
                (Path(d) / "local" / "Dropbox").mkdir(parents=True)
                info = {"business": {"path": str(top / team if points_team else top), "is_team": True}}
                (Path(d) / "local" / "Dropbox" / "info.json").write_text(json.dumps(info), encoding="utf-8")
                env = {"APPDATA": str(Path(d) / "none"), "LOCALAPPDATA": str(Path(d) / "local")}
                want = os.path.normcase(str(top / team / "業務関係" / "数学" / "13_進行マップ"))
                with mock.patch.object(rs, "HOME", str(home)), mock.patch.dict(os.environ, env), \
                        mock.patch.object(rs, "_logical_drives", lambda: []):
                    rs.configure({})
                    roots = rs.detect_roots()
                    self.assertEqual([os.path.normcase(a) for _, a in rs.AUTO_ANCHORS],
                                     [os.path.normcase(str(top / team) + "\\")])
                    for text in ("数学/13_進行マップ", r"Q:\業務関係\数学\13_進行マップ",
                                 "サンプル・カンパニー山田 太郎/業務関係/数学/13_進行マップ"):
                        cands = rs.resolve(text, roots=roots)
                        self.assertTrue(rs.should_auto_open(cands), (text, cands))
                        self.assertEqual(os.path.normcase(cands[0].path), want)
                    cands = rs.resolve("サンプル・カンパニー山田 太郎/業務関係", roots=roots)
                    self.assertTrue(rs.should_auto_open(cands), cands)
        rs.configure({})

    def test_68_arrow_after_drive_path(self):
        comps = [v.comps for v in parse_variants(r"Q:\業務関係 > 数学 > 13_進行マップ")]
        self.assertIn(["業務関係", "数学", "13_進行マップ"], comps)
        # 矢印の後ろにもパスがある物は 2 つのパスなので、つなげない
        comps = [v.comps for v in parse_variants(r"X:\旧 → X:\新")]
        self.assertNotIn(["旧", "X:", "新"], comps)


if __name__ == "__main__":
    unittest.main(verbosity=2)
