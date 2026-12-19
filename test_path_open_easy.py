"""使いやすさの部分のテスト (デスクトップの入口・試してみる・一覧からの設定)。画面は隠したまま作り、クリップボードには書かない。"""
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
import path_open_files as pf  # noqa: E402
import path_open_pick as pick  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_settings as st  # noqa: E402


class Desktop(unittest.TestCase):
    """入れる・外すのうち、デスクトップのアイコンの部分。ショートカットは空のファイルで代える。"""

    def setUp(self):
        self.T = Path(tempfile.mkdtemp())
        (self.T / "desk").mkdir()
        fakes = {"startup_lnk": lambda: self.T / "a.lnk", "menu_lnk": lambda: self.T / "b.lnk", "log": mock.Mock(),
                 "quit_running": lambda: True, "is_running": lambda: False, "enable_startup_entry": lambda n: False,
                 "launch_resident": lambda w=0: "ready", "make_shortcut": lambda lnk, *a: lnk.write_text(a[1])}
        for k, v in fakes.items():
            p = mock.patch.object(po, k, v)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"PATH_OPEN_DESKTOP": str(self.T / "desk")})
        p.start()
        self.addCleanup(p.stop)
        self.icon = self.T / "desk" / po.MENU_LNK_NAME

    def test_first_install_makes_icon_and_uninstall_removes_it(self):
        self.assertEqual(po._put_in_place(Path("x"), True), "ready")
        self.assertTrue(self.icon.read_text().endswith("--settings"))
        self.icon.unlink()  # 使う人が消したら、入れ替えでは作り直さない
        po._put_in_place(Path("x"), True)
        self.assertFalse(self.icon.exists())
        self.icon.write_text("")
        po._remove_entries()
        self.assertEqual([p.name for p in (self.T / "desk").iterdir()], [])
        po._put_in_place(Path("x"), True)  # 外してから入れ直したときは、また作る
        self.assertTrue(self.icon.exists())

    def test_desktop_trouble_does_not_stop_install_or_uninstall(self):
        with mock.patch.object(po, "desktop_lnk", mock.Mock(side_effect=OSError("場所が分からない"))):
            self.assertEqual(po._put_in_place(Path("x"), True), "ready")
            self.assertTrue(po._remove_entries())
        self.assertFalse(po.startup_lnk().exists())

    def test_real_desktop_folder_is_found(self):
        with mock.patch.dict(os.environ):
            del os.environ["PATH_OPEN_DESKTOP"]
            self.assertTrue(pf.desktop_dir().is_dir())


class Window(unittest.TestCase):
    def window(self, **kw):
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "", lambda: "", show=False, **kw)
        self.addCleanup(w.root.destroy)
        return w

    def test_try_out_copies_a_folder_that_opens(self):
        w = self.window(header="入れました。")
        self.assertIn("試してみる", w.status.cget("text"))
        with mock.patch.object(st, "write_clipboard", mock.Mock(return_value=True)) as put:
            w.start_capture()
            w.try_out()
        self.assertFalse(w.capturing)
        path = put.call_args[0][0]
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(rs.should_auto_open(rs.resolve(path)))
        self.assertIn(path, w.status.cget("text"))

    def test_try_out_while_the_key_does_not_work(self):
        w = self.window(header="入れました。", note="ほかのソフトが使っています", ready=lambda: False)
        with mock.patch.object(st, "write_clipboard", mock.Mock(return_value=True)) as put:
            w.try_out()
        self.assertFalse(put.called)
        self.assertEqual((w.status.cget("text"), w.status.cget("fg")), ("ほかのソフトが使っています", "#b00020"))

    def test_guide_fits_at_any_screen_scale(self):
        import tkinter as tk

        real = tk.Tk
        for pct in (100, 125, 150, 175, 200):
            def scaled():
                root = real()
                root.tk.call("tk", "scaling", 96 * pct / 100 / 72)
                return root

            with mock.patch.object(tk, "Tk", scaled):
                w = self.window()
            for text in (f"ためしのパス「C:\\Users\\taro.yamada\\Documents」をコピーしました。\n{po.HOTKEY.label} を押してください。フォルダが開けば成功です。",
                         po._busy_note(), "新しく使いたいキーを、いっしょに押してください。(例: Ctrl + Alt + P)\nやめるときは Esc を押します。"):
                need = tk.Label(w.root, text=text, font=w.status.cget("font"), justify="left", wraplength=w.status.cget("wraplength"))
                self.assertLessEqual(need.winfo_reqheight(), w.status.winfo_reqheight(), (pct, text))

    def test_only_one_settings_window(self):
        with mock.patch.object(st, "SCREEN_MUTEX_NAME", "Local\\PathOpenTestScreen"), mock.patch.object(st, "TITLE", "無い画面"):
            release = st.take_screen(False)
            t0 = time.monotonic()
            st.take_screen(False, wait=0.5)()  # 画面が出てこなければ、待ってから自分で出す
            self.assertGreater(time.monotonic() - t0, 0.4)
            release()
            t0 = time.monotonic()
            st.take_screen(False, wait=5)()  # 閉じたあとは、すぐ出せる
            self.assertLess(time.monotonic() - t0, 0.4)

    def test_warning_is_not_hidden_by_the_welcome_text(self):
        w = self.window(header="入れました。", note="キーが使えません")
        self.assertEqual((w.status.cget("text"), w.status.cget("fg")), ("キーが使えません", "#b00020"))

    def test_settings_button_in_the_list(self):
        import tkinter as tk

        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        called, real = [], tk.Tk

        def hidden():
            root = real()
            root.withdraw()
            root.deiconify = root.lift = root.focus_force = lambda: None
            root.after(100, lambda: press(root))
            return root

        def press(root):
            for f in root.winfo_children():
                for b in f.winfo_children() if isinstance(f, tk.Frame) else []:
                    if isinstance(b, tk.Button) and b.cget("text").startswith("キーを変える"):
                        return b.invoke()
            root.destroy()

        c = rs.Cand(path="C:\\x", kind="fuzzy", is_file=False, is_dir=True, score=0.7)
        with mock.patch.object(tk, "Tk", hidden):
            self.assertIsNone(pick.choose([c], "x", threading.Event(), lambda: called.append(1)))
        self.assertEqual(called, [1])


if __name__ == "__main__":
    unittest.main()
