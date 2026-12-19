"""path_open のテスト (探す場所の見つけ方・文字の整形・常駐)。常駐の起動・キーの登録・画面・レジストリの書き込みはしない。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_files as pf  # noqa: E402
import path_open_fs as fs  # noqa: E402
import path_open_parse as parse  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_settings as st  # noqa: E402

TEAM = "サンプル・カンパニー山田\u3000太郎"
COMPANY = "サンプル・カンパニー合同会社 Dropbox"


class _SyncThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.T = Path(tmp.name)

    def patch(self, obj, name, val, **kw):
        p = mock.patch.object(obj, name, val, **kw)
        p.start()
        self.addCleanup(p.stop)
        return val


class PcBase(Base):
    """公式アプリの PC に見立てた場所 (公式 Dropbox の info.json・個人用の Dropbox) で解決する。"""

    def setUp(self):
        super().setUp()
        self.H = self.T / "H"
        self.B, self.P = self.H / COMPANY / TEAM, self.H / "Dropbox (Personal)"
        self.H.mkdir()
        env = mock.patch.dict(os.environ, {"APPDATA": "", "LOCALAPPDATA": str(self.T / "L")})
        env.start()
        self.addCleanup(env.stop)
        self.patch(rs, "HOME", str(self.H))
        self.patch(rs, "ANCHORS", [])
        self.patch(rs, "AUTO_ANCHORS", [])
        self.patch(rs, "_logical_drives", lambda: [])
        rs.configure({})
        self.addCleanup(rs.configure, {})
        self.addCleanup(rs.DROPBOX_KIND.clear)
        self.addCleanup(fs._DEAD_LISTS.clear)
        self.addCleanup(fs._DEAD_PATHS.clear)

    def info(self, **paths: Path) -> None:
        d = self.T / "L" / "Dropbox"
        d.mkdir(parents=True, exist_ok=True)
        (d / "info.json").write_text(json.dumps({k: {"path": str(v)} for k, v in paths.items()}), encoding="utf-8")
        rs.configure({})

    def mk(self, *paths: Path) -> None:
        for p in paths:
            p.mkdir(parents=True, exist_ok=True)

    def auto(self, text: str) -> str | None:
        got = rs.resolve(text)
        return got[0].path.rstrip("\\") if rs.should_auto_open(got) else None

    def paths(self, text: str) -> list[str]:
        got = rs.resolve(text)
        self.assertFalse(rs.should_auto_open(got), f"自動で開いてしまう: {got}")
        return [c.path.rstrip("\\") for c in got]


class PcTest(PcBase):
    def test_a1_firm_path_never_auto_opens_personal_copy(self):
        self.mk(self.P / "業務関係" / "数学" / "13_進行マップ")
        self.info(personal=self.P)  # 会社の Dropbox が無い PC
        for head in (f"Q:/Users/tanaka/{COMPANY}/{TEAM}/", "/Users/t/Library/CloudStorage/Dropbox-サンプル・カンパニー合同会社/"):
            self.assertIn(str(self.P / "業務関係" / "数学" / "13_進行マップ"), self.paths(head + "業務関係/数学/13_進行マップ"))

    def test_a2_fuzzy_match_in_other_branch_or_personal_is_listed(self):
        self.mk(self.B / "業務関係" / "数学", self.B / "記録ノート" / "数学" / "13_進行マップ案")
        self.info(business=self.B)
        got = self.paths("業務関係/数学/13_進行マップ")
        self.assertIn(str(self.B / "業務関係" / "数学"), got)

    def test_a3_team_folder_copy_in_personal_is_not_the_team(self):
        for base in (self.B, self.P / TEAM):
            self.mk(base / "業務関係" / "数学")
        self.info(personal=self.P, business=self.B)
        self.assertEqual(self.auto(f"D:/{TEAM}/業務関係/数学"), str(self.B / "業務関係" / "数学"))

    def test_a4_old_copy_in_home_is_listed_with_current_parent(self):
        new = self.T / "sync" / TEAM
        self.mk(new / "業務関係" / "数学", self.B / "業務関係" / "数学" / "提出用")
        self.info(business=new)
        got = self.paths(f"Q:/Users/tanaka/{COMPANY}/{TEAM}/業務関係/数学/提出用")
        self.assertIn(str(new / "業務関係" / "数学"), got)

    def test_a5_lost_business_folder_is_searched_in_home(self):
        self.mk(self.B / "業務関係" / "数学", self.P)
        self.info(business=self.T / "missing", personal=self.P)
        self.assertEqual(self.auto(f"Q:/x/{TEAM}/業務関係/数学"), str(self.B / "業務関係" / "数学"))

    def test_a6_full_match_is_not_held_by_same_parent_elsewhere(self):
        self.mk(self.B / "業務関係" / "数学" / "資料", self.P / "業務関係" / "数学")
        self.info(business=self.B, personal=self.P)
        self.assertEqual(self.auto("業務関係/数学/資料"), str(self.B / "業務関係" / "数学" / "資料"))

    def test_a7_single_name_in_home_and_firm_is_listed(self):
        self.mk(self.B / "業務関係" / "資料", self.H / "資料")
        self.info(business=self.B)
        self.assertEqual(len(self.paths("資料")), 2)

    def test_a8_slow_firm_dropbox_holds_personal_match(self):
        self.mk(self.B, self.P / "業務関係" / "数学" / "13")
        self.info(business=self.B, personal=self.P)
        real = os.path.isdir
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(p):
            if rs._same(str(p), str(self.B)):
                gate.wait(5)
            return real(p)

        with mock.patch.object(rs.os.path, "isdir", slow):
            self.assertEqual(self.paths("数学/13"), [str(self.P / "業務関係" / "数学" / "13")])

    def test_a9_home_listing_timeout_keeps_children_reachable(self):
        self.mk(self.B / "業務関係" / "数学")
        self.info(business=self.B)
        fs.mark_list_dead(str(self.H))
        self.assertEqual(self.auto(str(self.B / "業務関係" / "数学")), str(self.B / "業務関係" / "数学"))


class ParseTest(Base):
    def first(self, text: str) -> tuple[str, list[str]]:
        p = parse.parse_variants(text)[0]
        return p.drive, p.comps

    def test_b1_localhost_is_never_a_share(self):
        self.assertEqual(self.first("file://localhost//Users/hanako/業務関係/数学"), ("", ["Users", "hanako", "業務関係", "数学"]))
        self.assertEqual(self.first("file://localhost/C:/a/b"), ("C:", ["a", "b"]))
        self.assertEqual(self.first("file://nas/共有/資料")[0], "\\\\nas\\共有")

    def test_b2_long_text_tail_does_not_repeat_lines(self):
        text = "文" * 3500 + "\n業務関係/旧\n" + "無い/a\n無い/b\n" + "文" * 500 + "\n業務関係/新"
        srcs = [p.src for p in parse.parse_variants(text) if p.comps[-1] in ("旧", "新") and not p.dropped]
        self.assertEqual(len(set(srcs)), 2)

    def test_b3_absolute_name_with_arrow_is_kept(self):
        a, b = self.T / "成果物→案", self.T / "成果物" / "案"
        a.mkdir()
        b.mkdir(parents=True)
        got = rs.resolve(str(a), roots=[(str(self.T) + "\\", False)])
        self.assertTrue(rs.should_auto_open(got))
        self.assertEqual(got[0].path, str(a))

    def test_b4_many_names_still_find_width_difference(self):
        clock = fs.Clock()
        names = [f"x{i}" for i in range(rs.MAX_FUZZY_NAMES + 5)] + ["13_進行マップ"]
        self.assertEqual(rs._best_names(clock, "13_進行ﾏｯﾌﾟ", names)[0], (1.0, "13_進行マップ"))
        self.assertFalse(clock.truncated)


class AppTest(Base):
    def setUp(self):
        super().setUp()
        for name, val in (("LOG_PATH", self.T / "log.txt"), ("STATUS_PATH", self.T / "status.json"),
                          ("SETTINGS_PATH", self.T / "settings.json"), ("INSTALL_DIR", self.T / "inst"),
                          ("SETUP_MUTEX_NAME", f"Local\\PathOpenTest_{os.getpid()}_S"), ("LOG_PATHS", False),
                          ("startup_lnk", lambda: self.T / "a.lnk"), ("menu_lnk", lambda: self.T / "b.lnk"),
                          ("FROZEN", True)):
            self.patch(po, name, val)
        self.popen = self.patch(po.subprocess, "Popen", mock.Mock())
        (self.T / "inst").mkdir()
        self.exe = self.T / "inst" / po.EXE_NAME
        self.exe.write_bytes(b"OLD")

    def logged(self) -> str:
        return (self.T / "log.txt").read_text(encoding="utf-8")

    def test_c1_resident_gets_its_own_unpacked_files(self):
        # 設定画面から起動した常駐が設定画面の展開先を使うと、設定画面を閉じたときに Tcl/Tk が消える
        (self.T / "a.lnk").write_bytes(b"x")  # 入っている
        with mock.patch.object(po, "is_ready", lambda: True):
            self.assertEqual(po.launch_resident(), "ready")
        cmd, kw = self.popen.call_args[0][0], self.popen.call_args[1]
        self.assertEqual(cmd, f'"{self.exe}" --serve')
        self.assertEqual(kw["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(kw["env"][po.LAUNCHED_ENV], "1")

    def test_c2_entries_need_right_arguments(self):
        for x in ("a.lnk", "b.lnk"):
            (self.T / x).write_bytes(b"x")
        self.patch(po, "uninstall_registered", lambda _e: True)
        good = [(str(self.exe), "--serve"), (str(self.exe), "--settings")]
        with mock.patch.object(po, "read_shortcuts", lambda _l: good):
            self.assertTrue(po._entries_complete(self.exe))
        for bad in ("", "--settings"):
            with mock.patch.object(po, "read_shortcuts", lambda _l: [(str(self.exe), bad), good[1]]):
                self.assertFalse(po._entries_complete(self.exe))

    def test_c3_unreadable_shortcut_still_opens_settings(self):
        (self.T / "a.lnk").write_bytes(b"x")
        opened = self.patch(po, "open_settings", mock.Mock(return_value=0))
        self.patch(po, "load_config", dict)
        self.patch(po, "apply_config", lambda _c: None)
        self.patch(po, "same_file", lambda _a, _b: True)
        self.patch(po, "_entries_complete", mock.Mock(side_effect=OSError("PowerShell を起動できない")))
        self.assertEqual(po.main([]), 0)
        opened.assert_called_once()

    def _put(self, **extra) -> str:
        self.patch(po, "stage_exe", lambda _s, dst: self._new(dst))
        for k, v in {"is_running": lambda: True, "quit_running": lambda: True, "make_shortcut": mock.Mock(),
                     "register_uninstall": mock.Mock(), "enable_startup_entry": lambda _n: False, **extra}.items():
            self.patch(po, k, v)
        return po._put_in_place(self.exe, True)

    def _new(self, dst: Path) -> Path:
        tmp = dst.with_name(dst.name + ".new")
        tmp.write_bytes(b"NEW")
        return tmp

    def test_c4_new_version_that_never_starts_is_rolled_back(self):
        starts = mock.Mock(side_effect=["timeout", "ready"])
        self.assertEqual(self._put(launch_resident=starts), "rolled_back")
        self.assertEqual(self.exe.read_bytes(), b"OLD")
        self.assertEqual(starts.call_count, 2)

    def test_c5_register_failure_is_rolled_back(self):
        starts = mock.Mock(return_value="ready")
        with self.assertRaises(OSError):
            self._put(launch_resident=starts, register_uninstall=mock.Mock(side_effect=OSError("登録できない")))
        self.assertEqual(self.exe.read_bytes(), b"OLD")
        starts.assert_called_once()

    def test_c6_good_update_drops_old_copy(self):
        self.assertEqual(self._put(launch_resident=mock.Mock(return_value="ready")), "ready")
        self.assertEqual(self.exe.read_bytes(), b"NEW")
        self.assertFalse(self.exe.with_name(po.EXE_NAME + ".old").exists())

    def test_c7_second_setup_waits_its_turn(self):
        quit_ = self.patch(po, "quit_running", mock.Mock(return_value=True))
        with po._setup_lock():
            with self.assertRaises(po.SetupBusy):
                po._remove_entries()
            self.assertIn("途中です", po._uninstall_from_window())
        quit_.assert_not_called()
        with po._setup_lock():  # 終わったら、また使える
            pass

    def test_c8_log_has_no_paths_by_default(self):
        d = self.T / "氏名の入った案件"
        d.mkdir()
        self.patch(po.threading, "Thread", _SyncThread)
        self.patch(po.os, "startfile", mock.Mock(), create=True)
        self.patch(po, "resolve", lambda _t: [rs.Cand(str(d), "exact", is_dir=True)])
        self.patch(po, "user32", mock.Mock())
        self.assertEqual(po.handle(str(d)), "opened")
        self.patch(po, "message", mock.Mock())
        po._launch_folder(str(self.T / "氏名の入った消えた案件"))
        text = self.logged()
        self.assertIn('"launched"', text)
        self.assertIn('"open_failed"', text)
        self.assertNotIn("氏名", text)
        with mock.patch.object(po, "LOG_PATHS", True):
            po._launch_folder(str(d))
        self.assertIn("氏名", self.logged())

    def test_c9_hotkey_goes_back_when_restart_raises(self):
        self.patch(st, "try_register", lambda _hk: True)
        self.patch(po, "HOTKEY", st.DEFAULT_HOTKEY)
        self.patch(po, "quit_running", lambda: True)
        self.patch(po, "launch_resident", mock.Mock(side_effect=[OSError("起動できない"), "ready"]))
        (self.T / "a.lnk").write_bytes(b"x")  # 入っている
        msg = po._apply_hotkey(st.parse("Ctrl+Alt+P"))
        self.assertIn("戻しました", msg)
        self.assertEqual(po.HOTKEY, st.DEFAULT_HOTKEY)
        self.assertEqual(st.load_hotkey(po.SETTINGS_PATH), st.DEFAULT_HOTKEY)

    def test_d1_launched_resident_does_not_open_a_second_window(self):
        tag = f"Local\\PathOpenTest_{os.getpid()}_"
        u32 = mock.Mock()
        u32.RegisterHotKey.return_value = 0
        opened = self.patch(po, "open_settings", mock.Mock(return_value=0))
        for name, val in (("MUTEX_NAME", tag + "M"), ("QUIT_EVENT_NAME", tag + "Q"), ("READY_EVENT_NAME", tag + "R"),
                          ("user32", u32), ("_MUTEX", None), ("_QUIT", None), ("_READY", None)):
            self.patch(po, name, val)
        with mock.patch.dict(os.environ, {po.LAUNCHED_ENV: "1"}):
            self.assertEqual(po.serve(), 1)
        opened.assert_not_called()
        self.assertEqual(po._read_status().get("state"), "key_busy")


class ShareTest(Base):
    def test_d3_single_name_on_missing_share_is_listed(self):
        root = self.T / "会社"
        (root / "資料").mkdir(parents=True)
        (root / "資料" / "年度").mkdir()
        used, new = {("no-such-host.invalid", "共有")}, set()  # 使ったことのある共有・ない共有 (ない共有は、いつも一覧)
        for name, want, seen in (("資料", False, used), (r"資料\年度", True, used), (r"資料\年度", False, new)):
            self.patch(rs.servers, "_visited", lambda seen=seen: seen)
            self.patch(rs.servers, "_CACHE", None)
            text = "\\\\no-such-host.invalid\\共有\\" + name
            cands = rs.resolve(text, roots=[(str(root), True)])
            self.assertTrue(cands, text)
            self.assertEqual(rs.should_auto_open(cands), want, text)


class ShortcutTest(Base):
    def test_d2_real_shortcut_round_trip(self):
        lnk, exe = self.T / "試し の設定.lnk", self.T / po.EXE_NAME
        exe.write_bytes(b"MZ")
        pf.make_shortcut(lnk, exe, "--serve", exe.parent)
        got = pf.read_shortcuts([lnk, self.T / "無い.lnk"])
        self.assertEqual(os.path.normcase(got[0][0]), os.path.normcase(str(exe)))
        self.assertEqual((got[0][1], got[1]), ("--serve", ("", "")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
