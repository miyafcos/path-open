"""path_open の常駐・入れる・設定画面のテスト。

実行: python -X utf8 test_path_open_resident.py
この PC で動いている常駐・本物のスタートアップ・レジストリには触らない (名前と置き場所を試験用に差し替える)。
"""
from __future__ import annotations

import gc
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_files as pf  # noqa: E402
import path_open_settings as st  # noqa: E402


class _SyncThread:
    """threading.Thread の代わり: start() でその場で動かす (別スレッドの結果をテストで待たないため)。"""

    def __init__(self, target=None, daemon=None, **_kw):
        self.target = target

    def start(self) -> None:
        self.target()


class ResidentTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="path_open_resident_")
        self.addCleanup(self._tmp.cleanup)
        self.T = Path(self._tmp.name)
        for name, val in (("LOG_PATH", self.T / "log.txt"), ("STATUS_PATH", self.T / "status.json"),
                          ("SETTINGS_PATH", self.T / "settings.json")):
            p = mock.patch.object(po, name, val)
            p.start()
            self.addCleanup(p.stop)

    def logged(self) -> str:
        return (self.T / "log.txt").read_text(encoding="utf-8") if (self.T / "log.txt").exists() else ""

    # --- 開く直前にもう一度確かめる・開けなければ知らせる
    def test_90_launch_folder_rechecks_and_reports(self):
        d, f = self.T / "フォルダ", self.T / "同じ名前のファイル"
        d.mkdir()
        f.write_bytes(b"x")
        with mock.patch.object(po.threading, "Thread", _SyncThread), \
                mock.patch.object(po.os, "startfile", create=True) as start, \
                mock.patch.object(po.subprocess, "Popen") as popen, mock.patch.object(po, "message") as msg:
            po._launch_folder(str(d))
            start.assert_called_once_with(str(d))
            po._launch_folder(str(f))  # 一覧を出したあとにファイルに変わった
            self.assertEqual(start.call_count, 1)
            self.assertIn("/select,", popen.call_args[0][0])
            po._launch_folder(str(self.T / "消えた"))
            self.assertIn("開けませんでした", msg.call_args[0][0])
        self.assertIn("open_failed", self.logged())

    # --- exe を別名に写して照合してから差し替える
    def test_91_stage_failure_keeps_old_exe(self):
        src, dst = self.T / "new.exe", self.T / "PathOpen.exe"
        src.write_bytes(b"NEW" * 100)
        dst.write_bytes(b"OLD")

        def half(a, b):
            Path(b).write_bytes(b"NE")
            raise OSError(28, "ディスクの空き容量が足りません")

        with mock.patch.object(pf.shutil, "copyfile", half):
            with self.assertRaises(OSError):
                pf.swap_exe(pf.stage_exe(src, dst, wait=0.3), dst)
        self.assertEqual(dst.read_bytes(), b"OLD")

    def test_92_swap_failure_restores_old_exe(self):
        src, dst = self.T / "new.exe", self.T / "PathOpen.exe"
        src.write_bytes(b"NEW")
        dst.write_bytes(b"OLD")
        tmp = pf.stage_exe(src, dst)
        real = os.replace

        def fail_new(a, b):
            if Path(a) == tmp:
                raise OSError("差し替えられない")
            return real(a, b)

        with mock.patch.object(pf.os, "replace", fail_new):
            with self.assertRaises(OSError):
                pf.swap_exe(tmp, dst, wait=0.3)
        self.assertEqual(dst.read_bytes(), b"OLD")
        self.assertTrue(pf.swap_exe(tmp, dst))
        self.assertEqual(dst.read_bytes(), b"NEW")
        self.assertEqual((self.T / "PathOpen.exe.old").read_bytes(), b"OLD")  # 新しい版が動くまで、戻せるように残す
        pf.drop_old(dst)
        self.assertFalse((self.T / "PathOpen.exe.old").exists())

    def _install_patches(self, **extra):
        base = {"startup_lnk": lambda: self.T / po.LNK_NAME, "menu_lnk": lambda: self.T / po.MENU_LNK_NAME,
                "INSTALL_DIR": self.T / "inst", "FROZEN": True, "_shortcut_target": lambda _p: "",
                "register_uninstall": mock.Mock(), "enable_startup_entry": lambda _n: False}
        base.update(extra)
        return [mock.patch.object(po, k, v) for k, v in base.items()]

    def test_93_copy_before_stopping_and_relaunch_on_failure(self):
        quit_ = mock.Mock(return_value=True)
        ps = self._install_patches(stage_exe=mock.Mock(side_effect=OSError(28, "容量不足")), quit_running=quit_)
        for p in ps:
            p.start()
        try:
            self.assertEqual(po.install(confirm=False, launch=False), 1)
        finally:
            for p in ps:
                p.stop()
        quit_.assert_not_called()  # 写せなければ、動いている常駐を止めない
        relaunch = mock.Mock(return_value="ready")
        ps = self._install_patches(stage_exe=mock.Mock(return_value=self.T / "x.new"),
                                   swap_exe=mock.Mock(side_effect=OSError("差し替えられない")),
                                   quit_running=lambda: True, is_running=lambda: True, launch_resident=relaunch)
        for p in ps:
            p.start()
        try:
            self.assertEqual(po.install(confirm=False, launch=False), 1)
        finally:
            for p in ps:
                p.stop()
        relaunch.assert_called_once()  # 止めた常駐を起動し直した
        self.assertIn("went_back", self.logged())

    # --- 準備完了とキー登録の失敗を分ける
    def test_94_launch_resident_status(self):
        lnk = self.T / "a.lnk"
        lnk.write_bytes(b"x")
        with mock.patch.object(po, "startup_lnk", lambda: lnk), mock.patch.object(po, "LAUNCH_WAIT_SECONDS", 1.0), \
                mock.patch.object(po.subprocess, "Popen"), mock.patch.object(po, "FROZEN", False):
            with mock.patch.object(po, "is_ready", lambda: True):
                self.assertEqual(po.launch_resident(), "ready")
            with mock.patch.object(po, "is_ready", lambda: False):
                po.STATUS_PATH.write_text('{"state": "key_busy", "at": %f}' % (time.time() - 60), encoding="utf-8")
                self.assertEqual(po.launch_resident(wait=1.0), "timeout")  # 前の起動の結果は使わない
                po.STATUS_PATH.write_text('{"state": "key_busy", "at": %f}' % (time.time() + 1), encoding="utf-8")
                self.assertEqual(po.launch_resident(), "key_busy")
        with mock.patch.object(po, "startup_lnk", lambda: self.T / "none.lnk"), mock.patch.object(po, "FROZEN", False):
            self.assertEqual(po.launch_resident(), "none")

    def test_95_serve_register_failure_releases_and_opens_settings(self):
        tag = f"Local\\PathOpenTest_{os.getpid()}_"
        u32 = mock.Mock()
        u32.RegisterHotKey.return_value = 0
        opened = mock.Mock(return_value=0)
        with mock.patch.object(po, "MUTEX_NAME", tag + "M"), mock.patch.object(po, "QUIT_EVENT_NAME", tag + "Q"), \
                mock.patch.object(po, "READY_EVENT_NAME", tag + "R"), mock.patch.object(po, "user32", u32), \
                mock.patch.object(po, "open_settings", opened), mock.patch.object(po, "_MUTEX", None), \
                mock.patch.object(po, "_QUIT", None), mock.patch.object(po, "_READY", None):
            self.assertEqual(po.serve(), 1)
            k32 = po._k32()
            h = k32.OpenMutexW(0x00100000, False, tag + "M")
            self.assertFalse(h, "キーを登録できないのに、動いている扱いのまま")
            self.assertFalse(po.is_ready())
        self.assertEqual(po._read_status().get("state"), "key_busy")
        self.assertIn("キーを変える", opened.call_args.kwargs["note"])
        self.assertFalse(opened.call_args.kwargs["launch"])

    # --- キーを変えられなかったら、保存と動いている物を前のキーに戻す
    def test_96_apply_hotkey_reverts_on_failure(self):
        sp = po.SETTINGS_PATH
        sp.write_text("{}", encoding="utf-8")
        new = st.parse("Ctrl+Alt+P")
        restart = mock.Mock(side_effect=[False, True])
        with mock.patch.object(po, "HOTKEY", st.DEFAULT_HOTKEY), mock.patch.object(po, "restart_resident", restart), \
                mock.patch.object(po, "_installed", lambda: True), mock.patch.object(st, "try_register", lambda hk: True):
            msg = po._apply_hotkey(new)
            self.assertIn("戻しました", msg)
            self.assertEqual(po.HOTKEY, st.DEFAULT_HOTKEY)
            self.assertEqual(st.load_hotkey(sp), st.DEFAULT_HOTKEY)
            with mock.patch.object(st, "save_hotkey", mock.Mock(side_effect=PermissionError("読み取り専用"))):
                msg = po._apply_hotkey(new)
            self.assertIn("保存できなかった", msg)
            self.assertEqual(po.HOTKEY, st.DEFAULT_HOTKEY)

    # --- 入口が欠けていれば、同じ版でも入れ直す
    def test_97_repair_when_entries_missing(self):
        self.assertEqual(po.double_click_action(True, True, True, True, False), "repair")
        self.assertEqual(po.double_click_action(True, False, True, True, False), "repair")
        self.assertEqual(po.double_click_action(True, False, True, False, False), "update")
        exe = self.T / "PathOpen.exe"
        lnk, menu = self.T / "a.lnk", self.T / "b.lnk"
        lnk.write_bytes(b"x")
        with mock.patch.object(po, "startup_lnk", lambda: lnk), mock.patch.object(po, "menu_lnk", lambda: menu), \
                mock.patch.object(po, "read_shortcuts", lambda _p: [(str(exe), po._launch_target(m)[1]) for m in ("--serve", "--settings")]), \
                mock.patch.object(po, "FROZEN", False):
            self.assertFalse(po._entries_complete(exe))  # スタートメニューが無い
            menu.write_bytes(b"x")
            self.assertTrue(po._entries_complete(exe))
            with mock.patch.object(po, "read_shortcuts", lambda _p: [(r"C:\other\PathOpen.exe", "--serve")] * 2):
                self.assertFalse(po._entries_complete(exe))

    # --- 設定画面
    def test_98_settings_reset_during_capture_and_apply_error(self):
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "", lambda: "", show=False)
        try:
            w.start_capture()
            w.reset_btn.invoke()  # キーを待っている間に「はじめのキーに戻す」
            self.assertFalse(w.capturing)
            self.assertEqual(w.key_label.cget("text"), st.DEFAULT_HOTKEY.label)
        finally:
            w.root.destroy()

        def broken(_hk):
            raise PermissionError("書けない")

        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, broken, lambda: "", show=False)
        try:
            w.set_key(st.parse("Ctrl+Alt+P"))
            self.assertIn("変えられませんでした", w.status.cget("text"))
            self.assertEqual(w.current, st.DEFAULT_HOTKEY)
        finally:
            w.root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
