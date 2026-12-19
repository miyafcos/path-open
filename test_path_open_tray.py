"""path_open の画面の右下のアイコンのテスト。

実行: python -X utf8 test_path_open_tray.py
本物のタスクバーにアイコンは出さない。レジストリは HKEY_CURRENT_USER の試験用のキーだけを使い、終わったら消す。
"""
from __future__ import annotations

import gc
import os
import sys
import unittest
import winreg
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import path_open as po  # noqa: E402
import path_open_settings as st  # noqa: E402
import path_open_tray as tr  # noqa: E402

TEST_KEY = rf"Software\PathOpenTest_{os.getpid()}"


class KeepVisibleTest(unittest.TestCase):
    """「∧」の中に隠れないようにする設定。自分のアイコンの、まだ選ばれていない分だけを変える。"""

    def setUp(self) -> None:
        p = mock.patch.object(tr, "VISIBLE_KEY", TEST_KEY)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._remove)
        self.names: list[str] = []

    def _remove(self) -> None:
        for n in self.names:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{TEST_KEY}\{n}")
        if self.names:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)

    def _add(self, name: str, exe: str, uid: int, promoted: int | None = None) -> None:
        self.names.append(name)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{TEST_KEY}\{name}") as k:
            winreg.SetValueEx(k, "ExecutablePath", 0, winreg.REG_SZ, exe)
            winreg.SetValueEx(k, "UID", 0, winreg.REG_DWORD, uid)
            if promoted is not None:
                winreg.SetValueEx(k, "IsPromoted", 0, winreg.REG_DWORD, promoted)

    def _promoted(self, name: str) -> int | None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{TEST_KEY}\{name}") as k:
            try:
                return winreg.QueryValueEx(k, "IsPromoted")[0]
            except OSError:
                return None

    def test_only_our_untouched_entry(self):
        exe = r"C:\Users\tanaka\AppData\Local\PathOpen\PathOpen.exe"
        self._add("1", exe.upper(), tr.ICON_ID)
        self._add("2", exe, 1)  # 同じ exe の別のアイコン
        self._add("3", r"C:\other\app.exe", tr.ICON_ID)
        self.assertEqual(tr.keep_visible(exe), "changed")
        self.assertEqual([self._promoted(n) for n in "123"], [1, None, None])
        self.assertEqual(tr.keep_visible(exe), "kept")

    def test_user_choice_is_kept(self):
        exe = r"C:\Users\tanaka\AppData\Local\PathOpen\PathOpen.exe"
        self._add("1", exe, tr.ICON_ID, promoted=0)  # 使う人が「∧」の中へ入れた
        self.assertEqual(tr.keep_visible(exe), "kept")
        self.assertEqual(self._promoted("1"), 0)

    def test_no_key(self):  # Windows 10
        self.assertEqual(tr.keep_visible("x"), "none")


class MessageTest(unittest.TestCase):
    """タスクバーから届くメッセージの扱い。"""

    def setUp(self) -> None:
        self.calls: list[str] = []
        self.logged: list[str] = []

        def click() -> None:
            self.calls.append("settings")

        self.t = tr.Tray("説明", "x.ico", "x.exe", [("開く", lambda: self.calls.append("open")), ("設定", click), ("", None),
                                                  ("終了", lambda: self.calls.append("quit"))], click, lambda e, **_k: self.logged.append(e))
        self.t.u, self.t.s, self.t.hwnd, self.t._icon, self.t._created = mock.MagicMock(), mock.MagicMock(), 1, None, 0xC123

    def send(self, event: int, wparam: int = 0) -> None:
        self.t._on_message(1, tr.WM_TRAY, wparam, event | tr.ICON_ID << 16)

    def test_click_once_for_double_click(self):
        with mock.patch.object(tr.time, "monotonic", side_effect=[100.0, 100.2, 102.0]):
            for _ in range(3):
                self.send(tr.NIN_SELECT)
        self.assertEqual(self.calls, ["settings", "settings"])

    def test_menu_choice_and_cancel(self):
        for got, want in ((1, ["open"]), (4, ["quit"]), (0, [])):
            self.calls.clear()
            self.t.u.TrackPopupMenuEx.return_value = got
            self.send(tr.WM_CONTEXTMENU, (0xFFF6) | (20 << 16))  # 左のモニター (x = -10)
            self.assertEqual(self.calls, want)
            self.assertEqual(self.t.u.TrackPopupMenuEx.call_args[0][2:4], (-10, 20))
        self.t.u.SetMenuDefaultItem.assert_called_with(mock.ANY, 2, 0)  # クリックと同じ「設定」を太字にする

    def test_shown_again(self):
        self.t.s.Shell_NotifyIconW.return_value = 0  # ログオンの直後など、タスクバーがまだ無い
        self.t._show()
        self.assertFalse(self.t.shown)
        self.t.s.Shell_NotifyIconW.return_value = 1
        self.t._on_message(1, tr.WM_TIMER, 1, 0)
        self.assertTrue(self.t.shown)
        self.t.s.Shell_NotifyIconW.reset_mock()
        self.t._on_message(1, self.t._created, 0, 0)  # エクスプローラーが起動し直した
        self.assertIn(tr.NIM_ADD, [c[0][0] for c in self.t.s.Shell_NotifyIconW.call_args_list])

    def test_shown_again_when_version_is_not_set(self):
        self.t.s.Shell_NotifyIconW.side_effect = lambda m, _d: m != tr.NIM_SETVERSION  # 出たが、クリックが届かない
        self.t._show()
        self.assertFalse(self.t.shown)

    def test_visible_setting_is_tried_until_found(self):
        self.t.shown = True
        with mock.patch.object(tr, "keep_visible", side_effect=["none", "changed"]) as keep:
            for _ in range(2):
                self.t._on_message(1, tr.WM_TIMER, 1, 0)
        self.assertEqual(keep.call_count, 2)
        self.assertEqual(self.t.u.SetTimer.call_count, 1)  # 見つかったら、もう試さない
        self.assertEqual(self.logged, ["tray_promoted"])

    def test_only_stop_removes_the_icon(self):
        self.t._on_message(1, tr.WM_CLOSE, 0, 0)  # ほかのソフトから
        self.t.u.DestroyWindow.assert_not_called()
        self.t._on_message(1, tr.WM_STOP, 0, 0)
        self.t.u.DestroyWindow.assert_called_once()
        self.assertEqual(self.t.s.Shell_NotifyIconW.call_args[0][0], tr.NIM_DELETE)

    def test_error_in_action_is_logged(self):
        self.t.click = mock.Mock(side_effect=OSError("起動できない"))
        self.send(tr.NIN_SELECT)
        self.assertEqual(self.logged, ["tray_error"])

    def test_failure_does_not_raise(self):
        with mock.patch.object(tr, "_api", side_effect=OSError("使えない")):
            t = tr.Tray("説明", "x.ico", "x.exe", [], lambda: None, lambda e, **_k: self.logged.append(e)).start()
            t.stop()
        self.assertEqual(self.logged, ["tray_failed"])


class AppTest(unittest.TestCase):
    def test_menu_of_the_app(self):
        with mock.patch.object(po, "Tray") as tray:
            po._tray()
        tip, _icon, exe, items, click, _log, copied = tray.call_args[0]
        self.assertIn(po.HOTKEY.label, tip)
        self.assertEqual(exe, sys.executable)
        self.assertIs(click, po.show_settings)
        self.assertIsInstance(copied.__self__, po.dbl.DoubleCopy)  # コピーの知らせを、2 回押しの見分けに渡す
        self.assertIs(copied.__self__.fire, po._fire)
        self.assertEqual([f for _t, f in items], [po._fire, po.show_settings, None, po._ask_quit])

    def test_quit_asks_first(self):
        for answer, want in ((po.IDYES, 1), (7, 0)):
            k32 = mock.Mock()
            with mock.patch.object(po, "message", return_value=answer), mock.patch.object(po, "_k32", return_value=k32):
                po._ask_quit()
            self.assertEqual(k32.SetEvent.call_count, want)
        with mock.patch.object(po, "message") as msg, po._ASKING:  # もう出ている
            po._ask_quit()
        msg.assert_not_called()

    def test_settings_tell_where_the_icon_is(self):
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "", lambda: "", show=False)
        try:
            self.assertTrue(w.icon.width())
            self.assertTrue(w.guide.cget("image"))
            self.assertIn("右下", w.guide.cget("text"))
        finally:
            w.root.destroy()

    def test_settings_do_not_point_to_a_missing_icon(self):
        ready = False  # キーをほかのソフトが使っていて、アイコンも出ていない
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "", lambda: "", note="動いていません", show=False, ready=lambda: ready)
        try:
            self.assertFalse(w.guide.cget("image"))
            self.assertIn("デスクトップ", w.guide.cget("text"))
            w.warning = ""  # 「終了」で止めたあと
            w.try_out()
            self.assertIn("止まっています", w.status.cget("text"))
            ready = True
            w.set_key(st.parse("Ctrl+Alt+P"))
            self.assertTrue(w.guide.cget("image"))
        finally:
            w.root.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
