"""path_open のテスト (似た名前・年度や版の違い・応答しない場所)。常駐の起動・キーの登録・画面・レジストリの書き込みはしない。"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_parse as parse  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_settings as st  # noqa: E402
import test_path_open_round2 as r2  # noqa: E402

COMPANY, TEAM = r2.COMPANY, r2.TEAM
URL = "https://www.dropbox.com/home/"
OTHER = f"Q:/Users/tanaka/{COMPANY}/{TEAM}/"


class WrongPlaceTest(r2.PcBase):
    """違う場所を自動で開かない。同じ並びで、正しい場所なら自動で開く。"""

    def firm(self, *rels: str) -> None:
        self.mk(*(self.B / r for r in rels))
        self.info(business=self.B)

    def test_a1_match_inside_another_top_folder(self):
        self.firm("業務関係/数学/教材2026", "記録ノート/業務関係/数学/教材2025", "記録ノート/印刷Dropbox資料/英語/原稿")
        for head in (URL, "", "Q:/", OTHER, URL + TEAM + "/"):
            self.assertIn(str(self.B / "業務関係" / "数学"), self.paths(head + "業務関係/数学/教材2025"), head)
            self.assertEqual(self.auto(head + "業務関係/数学/教材2026"), str(self.B / "業務関係" / "数学" / "教材2026"), head)

    def test_a2_firm_name_dropped_before_personal_match(self):
        self.mk(self.B / "記録ノート" / "英語" / "原稿", self.P / "業務関係" / "数学" / "13_進行マップ")
        self.info(business=self.B, personal=self.P)
        for head in (COMPANY + "/", URL + COMPANY + "/"):
            self.assertTrue(self.paths(head + "業務関係/数学/13_進行マップ"), head)

    def test_a3_old_folder_after_move(self):
        new = self.T / "sync" / COMPANY / TEAM
        self.mk(new, self.B / "業務関係" / "数学" / "提出用")
        self.info(business=new)
        for head in (OTHER, f"Q:/Users/tanaka/{COMPANY}/"):
            self.assertTrue(self.paths(head + "業務関係/数学/提出用"), head)
        self.mk(new / "業務関係" / "数学" / "提出用")
        rs.configure({})
        self.assertEqual(self.auto(OTHER + "業務関係/数学/提出用"), str(new / "業務関係" / "数学" / "提出用"))

    def test_a4_slow_listing_of_firm_folder(self):
        full = Path("業務関係") / "数学" / "13_進行マップ"
        self.mk(self.B / full, self.P / full)
        self.info(business=self.B, personal=self.P)
        real, gate = rs._scan_children, threading.Event()
        self.addCleanup(gate.set)

        def slow(p):
            if rs._same(str(p), str(self.B)):
                gate.wait(5)
            return real(p)

        with mock.patch.object(rs, "_scan_children", slow):
            self.assertTrue(self.paths("数学/13_進行マップ"))
        gate.set()
        rs.configure({})
        self.assertEqual(len(self.paths("数学/13_進行マップ")), 2)

    def test_a5_path_in_note_after_url(self):
        self.firm("業務関係/数学", "記録ノート/英語/旧版", "記録ノート/国語/資料案")
        math = str(self.B / "業務関係" / "数学")
        for note in (OTHER + "記録ノート/英語/旧版", "記録ノート/国語/資料", "記録ノート/英語/旧版"):
            self.assertIn(math, self.paths(URL + "業務関係/数学 ※旧版は " + note), note)
        self.assertEqual(self.auto(URL + "業務関係/数学 に置きました"), math)

    def test_a6_preview_value_is_read_alone(self):
        self.firm("業務関係/数学/資料")
        pdf = self.B / "業務関係" / "数学" / "資料 A.pdf"
        pdf.write_bytes(b"x")
        for q in ("資料 A.pdf", "資料 A.pdf&from=%E6%95%B0%E5%AD%A6", "資料%20A.pdf&from=%E6%95%B0", "資料%20A.pdf を見てください"):
            self.assertEqual(self.auto(URL + "業務関係/数学?preview=" + q), str(pdf), q)
        got = rs.resolve(URL + "業務関係/数学?preview=資料 A.pdf 100%完了")
        self.assertIn(str(pdf), [c.path for c in got])
        self.assertFalse(rs.should_auto_open(got) and got[0].path != str(pdf))
        self.mk(self.B / "業務関係" / "資料 B")
        self.assertEqual(self.auto(URL + TEAM + "/業務関係/資料%20B"), str(self.B / "業務関係" / "資料 B"))

    def test_a7_left_half_of_mixed_separators(self):
        self.firm("業務関係/数学/教材2025", "記録ノート/数学/教材2025")
        got = self.paths("Q:\\業務関係 > 数学\\未同期XYZ9876")
        self.assertEqual(got[0], str(self.B / "業務関係" / "数学"))
        self.assertNotIn(str(self.B / "業務関係"), got)
        got = self.paths("Q:\\業務関係 > 数学\\教材2026")
        self.assertIn(str(self.B / "業務関係" / "数学" / "教材2025"), got)
        self.assertNotIn(str(self.B / "業務関係"), got)
        self.assertEqual(self.auto("Q:\\業務関係 > 数学\\教材2025"), str(self.B / "業務関係" / "数学" / "教材2025"))

    def test_a8_other_line_that_needs_a_look(self):
        self.firm("記録ノート/英語/旧版", "業務関係/数学/教材2025")
        old, new = "旧：記録ノート/英語/旧版", "新：業務関係/数学/"
        for text in (f"{old}\n{new}教材2026", f"{new}教材2026\n{old}"):
            got = self.paths(text)
            self.assertIn(str(self.B / "記録ノート" / "英語" / "旧版"), got)
            self.assertIn(str(self.B / "業務関係" / "数学" / "教材2025"), got)
        self.assertIn(str(self.B / "業務関係" / "数学"), self.paths(f"{old}\n{new}まだ無いQZ"))

    def test_a9_year_or_old_before_first_folder(self):
        self.firm("提出資料/国語/原稿")
        here = str(self.B / "提出資料" / "国語" / "原稿")
        for head in ("2026 提出資料", "旧 提出資料", "Q:/旧 提出資料", "提出資料2026"):
            self.assertEqual(self.paths(head + "/国語/原稿"), [here], head)
        for head in ("提出資料", "資料は提出資料", "Q:/提出資料", "Q:/共有/提出資料", "Q:/社内2/提出資料"):
            self.assertEqual(self.auto(head + "/国語/原稿"), here, head)

    def test_b1_version_letter_after_space_and_replaced_word(self):
        self.firm("業務関係/数学/企画案ver B", "業務関係/英語/第1回春の実力模試_英語_問題", "業務関係/国語/校正データ原稿 A")
        self.assertTrue(self.paths("業務関係/数学/企画案ver A"))
        self.assertTrue(self.paths("業務関係/数学/企画案ver. A"))
        self.assertTrue(self.paths("業務関係/英語/第1回春の実力模試_英語_解答"))
        self.assertTrue(self.paths("業務関係/国語/校正データ原稿 B"))
        self.assertTrue(self.paths("業務関係/英語/第1回春の実力模試_英語 解答"))

    def test_b2_rounding_does_not_pass_the_limit(self):
        self.mk(self.P / "業務関係" / "数学用" / "案件管理共通フォルダまとめ", self.B / "記録ノート")
        self.info(business=self.B, personal=self.P)
        self.assertTrue(self.paths(f"Q:/Users/t/{COMPANY}/業務関係/数学/案件管理共通フォルダ"))

    def test_b3_drive_only_text(self):
        self.firm("業務関係/数学")
        self.assertEqual(rs.resolve("Q:/"), [])
        self.assertEqual(self.auto("Q:/\n業務関係/数学"), str(self.B / "業務関係" / "数学"))
        self.assertEqual(self.auto(str(self.T)[:3]), str(self.T)[:3].rstrip("\\"))

    def test_b4_real_name_with_arrow(self):
        self.firm("業務関係/成果物→案", "業務関係/成果物/案")
        self.assertEqual(len(self.paths("業務関係/成果物→案")), 2)
        self.assertEqual(self.auto(str(self.B / "業務関係" / "成果物→案")), str(self.B / "業務関係" / "成果物→案"))

    def test_b4b_arrow_in_names_is_usual(self):
        want = str(self.B / "業務関係" / "甲社様→乙" / "第1回")
        self.firm("業務関係/甲社様→乙/第1回")
        for text in ("業務関係/甲社様→乙/第1回", OTHER + "業務関係\\甲社様→乙\\第1回", "業務関係 > 甲社様→乙 > 第1回", "甲社様→乙/第1回"):
            self.assertEqual(self.auto(text), want, text)

    def test_b4c_text_around_path_is_removed_before_a_shorter_match(self):
        want = str(self.B / "記録ノート" / "共有物" / "第1回" / "中身")
        self.firm("記録ノート/共有物/第1回/中身", "業務関係")
        self.mk(self.H / "共有物" / "第1回" / "中身")
        for text in ("資料は 記録ノート/共有物/第1回/中身 に置きました", "今回の資料は 記録ノート/共有物/第1回/中身 です。",
                     "校正は「記録ノート/共有物/第1回/中身」の中に入れてください"):
            self.assertEqual(self.auto(text), want, text)
        self.assertEqual(set(self.paths("2026 記録ノート/共有物/第1回/中身")), {want, str(self.H / "共有物" / "第1回" / "中身")})

    def test_b4d_parent_that_differs_only_in_year_or_version(self):
        self.firm("2026年第2回 (控え)/作成用資料/過去問", "進行中/甲高校", "2026/国語/第1回")
        for text in ("2025年第2回 (控え)/作成用資料/過去問", OTHER + "2025年第2回 (控え)\\作成用資料\\過去問", "進行中（旧） > 甲高校",
                     "進行中_v9 > 甲高校", "2025/国語/第1回"):
            self.assertTrue(self.paths(text), text)  # 自動では開かず、一覧に出る
        self.assertEqual(self.auto("進行中 > 甲高校"), str(self.B / "進行中" / "甲高校"))

    def test_b5_file_url_never_becomes_a_share(self):
        for text in ("file://localhost/\\Users/hanako/業務関係/数学", "file:///%2FUsers/hanako/業務関係/数学", "file://localhost//Users/hanako/数学"):
            self.assertFalse([p.drive for p in parse.parse_variants(text) if p.drive], text)
        self.assertEqual(parse.parse_variants("file://nas/共有/資料")[0].drive, "\\\\nas\\共有")
        self.assertEqual(parse.parse_variants("file:///\\\\nas\\共有\\資料")[0].drive, "\\\\nas\\共有")

    def test_b6_home_mark_is_not_a_written_parent(self):
        out = self.T / "sync" / TEAM
        self.mk(out / "業務関係" / "数学" / "13_進行マップ", self.H)
        self.info(business=out)
        with mock.patch.object(parse, "HOME", str(self.H)):
            self.assertEqual(self.auto("~/Library/CloudStorage/x/業務関係/数学/13_進行ﾏｯﾌﾟ"),
                             str(out / "業務関係" / "数学" / "13_進行マップ"))

    def test_b7_deadline_in_long_listing_is_not_sure(self):
        self.firm("業務関係")
        names = ["提出 用"] + [f"x{i}" for i in range(rs.MAX_FUZZY_NAMES + 1)] + ["提出_用"]
        clock = rs.fs.Clock(-1)
        rs._best_names(clock, "提出用", names)
        self.assertTrue(clock.unknown and clock.truncated)


class SetupTest(r2.Base):
    def put(self, launch) -> tuple[str, Path]:
        d = self.T / "inst"
        d.mkdir(exist_ok=True)
        new, dst = self.T / "new.exe", d / po.EXE_NAME
        new.write_bytes(b"NEW")
        dst.write_bytes(b"OLD")
        self.patch(po, "FROZEN", True)
        self.patch(po, "INSTALL_DIR", d)
        self.patch(po.sys, "executable", str(new))
        self.patch(po, "is_running", lambda: True)
        self.patch(po, "quit_running", lambda: True)
        for name in ("make_shortcut", "register_uninstall"):
            self.patch(po, name, mock.Mock())
        self.patch(po, "enable_startup_entry", lambda _n: False)
        self.patch(po, "launch_resident", launch)
        self.patch(po, "LOG_PATH", self.T / "x.log")
        return po._put_in_place(dst, True), dst

    def test_c1_launch_error_goes_back(self):
        got, dst = self.put(mock.Mock(side_effect=[OSError("起動できない"), "ready"]))
        self.assertEqual((got, dst.read_bytes()), ("rolled_back", b"OLD"))

    def test_c2_new_exe_gone_goes_back(self):
        calls = []

        def launch(*_a):
            calls.append(1)
            if len(calls) == 1:
                (self.T / "inst" / po.EXE_NAME).unlink()
                return "none"
            return "ready"
        got, dst = self.put(launch)
        self.assertEqual((got, dst.read_bytes()), ("rolled_back", b"OLD"))

    def test_c3_backup_is_kept_when_going_back_fails(self):
        self.patch(po, "restore_old", mock.Mock(side_effect=OSError("使用中")))
        got, dst = self.put(mock.Mock(side_effect=OSError("起動できない")))
        self.assertEqual(got, "not_back")
        self.assertEqual(dst.with_name(dst.name + ".old").read_bytes(), b"OLD")

    def test_c4_removed_app_is_not_started_by_a_left_window(self):
        d = self.T / "inst"
        d.mkdir()
        (d / po.EXE_NAME).write_bytes(b"MZ")
        self.patch(po, "FROZEN", True)
        self.patch(po, "INSTALL_DIR", d)
        self.patch(po, "startup_lnk", lambda: self.T / "a.lnk")
        self.patch(po, "menu_lnk", lambda: self.T / "b.lnk")
        self.assertFalse(po._installed())
        (self.T / "b.lnk").write_bytes(b"x")
        self.assertTrue(po._installed())

    def test_c5_unanswered_share_name_is_not_logged(self):
        self.patch(po, "LOG_PATH", self.T / "x.log")
        self.patch(po, "LOG_PATHS", False)
        self.patch(po, "resolve", lambda _t: [])
        self.patch(po, "dead_volumes", lambda: ["\\\\nas\\氏名入り案件"])
        po.handle("x/y", interactive=False)
        self.assertNotIn("氏名", (self.T / "x.log").read_text(encoding="utf-8"))

    def test_c6_single_run_waits_for_the_folder(self):
        done = []
        self.patch(po, "handle", lambda _t, interactive: po._launch_folder(str(self.T)) and "opened")
        self.patch(po.os, "startfile", lambda p: (threading.Event().wait(0.3), done.append(p)), create=True)
        self.patch(po, "LOG_PATH", self.T / "x.log")
        self.patch(po, "apply_config", lambda _c: None)
        self.assertEqual(po.main(["--open", str(self.T)]), 0)
        self.assertEqual(done, [str(self.T)])

    def test_c7_window_shows_the_saved_key_after_double_failure(self):
        self.patch(po, "SETTINGS_PATH", self.T / "settings.json")
        self.patch(po, "LOG_PATH", self.T / "x.log")
        self.patch(st, "try_register", lambda _hk: True)
        self.patch(po, "HOTKEY", st.DEFAULT_HOTKEY)
        self.patch(po, "_installed", lambda: True)
        self.patch(po, "restart_resident", lambda: False)
        new, real = st.parse("Ctrl+Alt+P"), st.save_hotkey
        self.patch(st, "save_hotkey", lambda p, hk: real(p, hk) if hk == new else (_ for _ in ()).throw(OSError("書けない")))
        self.assertIn("元に戻せませんでした", po._apply_hotkey(new))
        self.assertEqual(po.HOTKEY, new)


if __name__ == "__main__":
    unittest.main(verbosity=2)
