"""path_open の「Ctrl + C を 2 回続けて押すと開く」のテスト (path_open_double.py)。

実行: python -X utf8 test_path_open_double.py
キー入力・クリップボード・マウスには触らない。キーの状態と時計を差し替えて、押した時刻の並びを再現する。
"""
from __future__ import annotations

import gc
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PATH_OPEN_DESKTOP", tempfile.mkdtemp())  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_double as db  # noqa: E402
import path_open_settings as st  # noqa: E402
import path_open_tray as tr  # noqa: E402
from path_open_resolver import Cand  # noqa: E402

C, X, CTRL, ALT, SHIFT, WIN = db.VK_C, db.VK_X, db.VK_CONTROL, db.VK_ALT, db.VK_SHIFT, db.VK_LWIN


class Keys:
    """時刻 0 = 1 回目のコピーの知らせが届いたとき。held: キー → [(押した時刻, 離した時刻)]。"""

    def __init__(self, held: dict[int, list[tuple[float, float]]], notices: tuple[float, ...] = ()):
        self.now, self.held, self.left, self.on_notice = 0.0, held, list(notices), lambda: None

    def down(self, vk: int) -> bool:
        return any(a <= self.now < b for a, b in self.held.get(vk, []))

    def sleep(self, sec: float) -> None:
        self.now += max(sec, 0.001)
        while self.left and self.left[0] <= self.now:
            self.left.pop(0)
            self.on_notice()

    def serial(self) -> int:
        return -len(self.left)


class Base(unittest.TestCase):
    def patch(self, obj, name: str, value) -> None:
        m = mock.patch.object(obj, name, value)
        m.start()
        self.addCleanup(m.stop)

    def run_keys(self, held, text: str = r"C:\資料\a", on: bool = True, notices: tuple[float, ...] = ()):
        """(開く処理に渡した物, 読んだ回数)。notices: 1 回目のあとに、コピーの知らせが届く時刻"""
        keys, fired, read = Keys(held, notices), [], mock.Mock(return_value=text)
        self.patch(db, "_down", keys.down)
        self.patch(db, "_serial", keys.serial)
        self.patch(db, "time", mock.Mock(monotonic=lambda: keys.now, sleep=keys.sleep))
        d = db.DoubleCopy(lambda: on, read, lambda t, k: fired.append((t, k, round(keys.now, 2))), lambda e, **_k: self.fail(e))
        keys.on_notice = d._notice.set
        d._watching.acquire()
        d._run()
        self.assertFalse(d._watching.locked())
        return fired, read.call_count


class KeyTest(Base):
    HOLD = {CTRL: [(-0.1, 9)]}  # Ctrl は押したまま

    def test_double_tap(self):
        for name, held in {
            "Ctrl を押したまま C を 2 回": {**self.HOLD, C: [(-0.03, 0.05), (0.2, 0.28)]},
            "コピーの前に C が離れた": {**self.HOLD, C: [(-0.09, -0.02), (0.12, 0.2)]},
            "Ctrl ごと 2 回": {CTRL: [(-0.1, 0.08), (0.25, 0.5)], C: [(-0.03, 0.05), (0.32, 0.4)]},
            "ゆっくり": {**self.HOLD, C: [(-0.03, 0.1), (0.55, 0.7)]},
        }.items():
            with self.subTest(name):
                fired, reads = self.run_keys(held)
                self.assertEqual([(t, k) for t, k, _at in fired], [(r"C:\資料\a", 2)])
                self.assertEqual(reads, 1)
                second = held[C][1][0]
                self.assertGreaterEqual(fired[0][2], second + db.SETTLE_SECONDS)  # 元のアプリの 2 回目のコピーを待ってから読む

    def test_not_double_tap(self):
        for name, held in {
            "1 回だけ": {**self.HOLD, C: [(-0.03, 0.05)]},
            "押しっぱなし": {**self.HOLD, C: [(-0.03, 5)]},
            "間が空いた": {**self.HOLD, C: [(-0.03, 0.05), (0.8, 0.9)]},
            "2 回目は C だけ (文字の入力)": {CTRL: [(-0.1, 0.1)], C: [(-0.03, 0.05), (0.3, 0.4)]},
            "2 回目は Ctrl + Alt + C (登録したキー)": {**self.HOLD, ALT: [(0.1, 9)], C: [(-0.03, 0.05), (0.3, 0.4)]},
            "2 回目は Win つき": {**self.HOLD, WIN: [(0.1, 9)], C: [(-0.03, 0.05), (0.3, 0.4)]},
            "2 回目は Ctrl + Shift + C": {**self.HOLD, SHIFT: [(0.1, 9)], C: [(-0.03, 0.05), (0.3, 0.4)]},
            "キーの接触の乱れ": {**self.HOLD, C: [(-0.03, 0.05), (0.07, 0.15)]},
            "マウスのメニューからコピー": {},
            "選ぶだけでコピーするアプリのあとに 1 回 (端末の中断)": {CTRL: [(0.3, 0.6)], C: [(0.35, 0.43)]},
            "Ctrl + X のあとに 1 回": {**self.HOLD, X: [(-0.05, 0.04)], C: [(0.4, 0.48)]},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.run_keys(held), ([], 0))  # コピーした文字を読むこともしない

    def test_first_one_must_be_ctrl_c(self):
        """選ぶだけ・右クリックでコピーしたあとの Ctrl + C は、1 回目として数え直す。"""
        tap = {CTRL: [(0.3, 2)], C: [(0.35, 0.43)]}
        self.assertEqual(self.run_keys(tap, notices=(0.37,)), ([], 0))
        fired, _reads = self.run_keys({CTRL: [(0.3, 2)], C: [(0.35, 0.43), (0.6, 0.68)]}, notices=(0.37, 0.62))
        self.assertEqual([(t, k) for t, k, _at in fired], [(r"C:\資料\a", 2)])

    def test_waits_until_the_copy_is_written(self):
        fired, _reads = self.run_keys({**self.HOLD, C: [(-0.03, 0.05), (0.2, 0.28)]}, notices=(0.35, 0.5))
        self.assertGreaterEqual(fired[0][2], 0.5 + db.SETTLE_SECONDS)
        self.assertEqual(len(fired), 1)
        busy = tuple(0.21 + i * 0.1 for i in range(100))  # 書き換え続けるアプリがあっても、いつまでも待たない
        fired, _reads = self.run_keys({**self.HOLD, C: [(-0.03, 0.05), (0.2, 0.28)]}, notices=busy)
        self.assertLess(fired[0][2], 0.3 + db.SETTLE_MAX)

    def test_no_thread(self):
        """スレッドを作れなかったら、次のコピーでまた試す。"""
        logged = []
        d = db.DoubleCopy(lambda: True, str, lambda *_a: None, lambda e, **_k: logged.append(e))
        with mock.patch.object(db.threading.Thread, "start", side_effect=RuntimeError("x")):
            d.copied()
        self.assertEqual((logged, d._watching.locked()), (["double_error"], False))

    def test_turned_off(self):
        self.assertEqual(self.run_keys({**self.HOLD, C: [(-0.03, 0.05), (0.2, 0.28)]}, on=False), ([], 0))

    def test_not_a_path_does_nothing(self):
        fired, reads = self.run_keys({**self.HOLD, C: [(-0.03, 0.05), (0.2, 0.28)]}, text="よろしくお願いします。")
        self.assertEqual((fired, reads), ([], 1))

    def test_many_notices_are_one_copy(self):
        """1 回のコピーで何度も知らせを出すアプリがあっても、見ているのは 1 本だけ。"""
        gate, started = threading.Event(), []
        d = db.DoubleCopy(lambda: True, str, lambda *_a: None, lambda *_a, **_k: None)
        self.patch(d, "pressed_again", lambda: started.append(1) or gate.wait(5) and False)
        for _ in range(5):
            d.copied()
        gate.set()
        for _ in range(100):
            if not d._watching.locked():
                break
            threading.Event().wait(0.02)
        self.assertEqual(len(started), 1)
        self.assertFalse(d._watching.locked())

    def test_error_does_not_stop_the_next_one(self):
        logged = []
        d = db.DoubleCopy(lambda: True, str, lambda *_a: None, lambda e, **_k: logged.append(e))
        self.patch(d, "pressed_again", mock.Mock(side_effect=OSError("x")))
        d._watching.acquire()
        d._run()
        self.assertEqual((logged, d._watching.locked()), (["double_error"], False))


class WorthTest(unittest.TestCase):
    def test_worth(self):
        """Mac 版と同じ表 (golden_cases.json の worth) で見る。"""
        rows = json.loads(Path(__file__).with_name("golden_cases.json").read_text(encoding="utf-8"))["worth"]
        self.assertGreaterEqual(len(rows), 20)
        for text, want in rows:
            with self.subTest(text[:40]):
                self.assertEqual(db.worth(text), want)
        for text in (r"\begin{array}{c}1\\2\\3\end{array}", r"x &= a \\y&=b\cdot c", r"a \\b\cdot c", r"A \\B\C", r"'\\d+\w'"):
            with self.subTest(text):
                self.assertLess(db.worth(text), 2)  # 数式の改行やプログラムの文字は、共有サーバーの書き方ではない


class HandleTest(Base):
    def go(self, cands, quick: int):
        said, shown, opened = [], [], []
        self.patch(po, "resolve", lambda _t: cands)
        self.patch(po, "message", lambda t, *_a, **_k: said.append(t))
        self.patch(po, "choose", lambda cs, *_a: shown.append(len(cs)))
        self.patch(po, "open_in_explorer", lambda c: opened.append(c.path))
        self.patch(po, "log", lambda *_a, **_k: None)
        self.patch(db, "take_front", lambda: None)
        return po.handle("と/または", quick=quick), len(said), len(shown), opened

    def test_quiet_when_unsure(self):
        hit, part, weak = Cand("C:\\a", "exact"), Cand("C:\\a", "partial", score=0.4, depth=3), Cand("C:\\b", "fuzzy", score=0.7, depth=2)
        last, server = Cand("C:\\数学", "mapped", score=0.7, depth=1), Cand(r"\\2\3", "server", score=0.5, cautious=True)
        self.assertEqual(self.go([], 1), ("not_found", 0, 0, []))  # 「と/または」を 2 回コピーしただけ
        self.assertEqual(self.go([part], 1), ("ambiguous", 0, 0, []))
        self.assertEqual(self.go([last], 1), ("ambiguous", 0, 0, []))  # 「国語/数学」の最後の名前だけが合った
        self.assertEqual(self.go([server], 1), ("ambiguous", 0, 0, []))  # 数式の「1\\\\2\\\\3」で、つなぐかを聞かない
        self.assertEqual(self.go([weak, last], 1), ("cancelled", 0, 1, []))
        self.assertEqual(self.go([hit], 1), ("opened", 0, 0, ["C:\\a"]))
        for quick in (0, 2):  # キーを押したとき・はっきりしたパスのときは知らせる
            self.assertEqual(self.go([], quick), ("not_found", 1, 0, []))
            self.assertEqual(self.go([part], quick), ("cancelled", 0, 1, []))

    def test_key_during_a_quiet_search(self):
        """2 回押しの分を黙って探している間にキーを押されたら、済んだあとに探し直す。画面には触らない。"""
        got, gate, closed = [], threading.Event(), []
        self.patch(po, "user32", mock.Mock())
        self.patch(po, "read_clipboard", lambda: "いまの文字")
        self.patch(po, "close_notices", lambda: closed.append(1) and False)
        self.patch(po, "handle", lambda t, quick: got.append((t, quick)) or (quick and gate.wait(5)) and "")
        po._RAISE.clear()
        po._fire("と/または", 1)
        po._fire("ほか/の文字", 1)  # 動いている間の 2 回押しは捨てる
        self.assertFalse(po._NEXT.is_set() or po._RAISE.is_set() or closed)
        po._fire()
        gate.set()
        for _ in range(250):
            if len(got) > 1:
                break
            threading.Event().wait(0.02)
        self.assertTrue(po._BUSY.acquire(timeout=5))
        po._BUSY.release()
        self.assertEqual(got, [("と/または", 1), ("いまの文字", 0)])
        self.assertFalse(po._RAISE.is_set())

    def test_widgets_die_in_their_own_thread(self):
        """一覧の画面の部品 (参照が輪になって残る) は、作ったスレッドで片付ける。ほかのスレッドで片付くと、常駐ごと落ちる。"""
        made, died = [], []

        class Widget:
            def __init__(self):
                self.me = self
                made.append(threading.get_ident())

            def __del__(self):
                died.append(threading.get_ident())

        for fail in (False, True):
            def handle(_t, quick):
                w = Widget()
                self.assertFalse(gc.isenabled())
                if fail:
                    raise OSError(id(w))
                return ""
            with mock.patch.object(po, "handle", handle), mock.patch.object(po, "log", lambda *_a, **_k: None):
                po._BUSY.acquire()
                t = threading.Thread(target=po._worker, args=("x",))
                t.start()
                t.join(10)
            self.assertTrue(gc.isenabled())
        self.assertEqual(len(died), 2)
        self.assertEqual(made, died)

    def test_text_is_handed_over(self):
        got = []
        self.patch(po, "handle", lambda t, quick: got.append((t, quick)))
        self.patch(po, "read_clipboard", lambda: "いまの文字")
        self.patch(po, "close_notices", lambda: False)
        self.patch(po, "user32", mock.Mock())
        for args in ((), (r"C:\a", 2)):
            po._fire(*args)
            self.assertTrue(po._BUSY.acquire(timeout=5))
            po._BUSY.release()
        self.assertEqual(got, [("いまの文字", 0), (r"C:\a", 2)])


class WiringTest(Base):
    def test_tray_tells_about_copies(self):
        calls = []
        for copied in (lambda: calls.append(1), None):
            t = tr.Tray("説明", "x.ico", "x.exe", [], lambda: None, lambda *_a, **_k: None, copied)
            t.u, t._created = mock.MagicMock(), 0xC123
            t._on_message(1, tr.WM_CLIPBOARDUPDATE, 0, 0)
        self.assertEqual(calls, [1])

    def test_setting(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            self.assertTrue(st.load_double(p))  # はじめは使う
            p.write_text('{"hotkey": "Ctrl+Alt+P", "servers": ["fs01"]}', encoding="utf-8")
            st.save_value(p, "double_copy", False)
            self.assertFalse(st.load_double(p))
            self.assertEqual(json.loads(p.read_text("utf-8")), {"hotkey": "Ctrl+Alt+P", "servers": ["fs01"], "double_copy": False})
            st.save_hotkey(p, st.parse("Ctrl+Alt+O"))
            self.assertFalse(st.load_double(p))
            p.write_text("こわれた", encoding="utf-8")
            self.assertTrue(st.load_double(p))
            with mock.patch.object(Path, "read_text", side_effect=PermissionError("x")), mock.patch.object(st.time, "sleep"):
                self.assertFalse(st.load_double(p))  # 切ってあるかもしれないときは、開かない

    def test_save_waits_for_the_reader(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(st.time, "sleep"):
            p, real = Path(d) / "settings.json", os.replace
            with mock.patch.object(st.os, "replace", side_effect=[PermissionError("x"), PermissionError("x"), None]) as r:
                st.save_value(p, "double_copy", False)
                self.assertEqual(r.call_count, 3)
            with mock.patch.object(st.os, "replace", side_effect=PermissionError("x")):
                self.assertRaises(PermissionError, st.save_value, p, "double_copy", False)
            self.assertIs(os.replace, real)

    def test_check_box(self):
        saved = []
        self.addCleanup(gc.collect)  # 画面の部品を、作ったスレッドで片付ける
        w = st.SettingsWindow(st.DEFAULT_HOTKEY, lambda hk: "", lambda: "", show=False, double=True, set_double=saved.append)
        try:
            self.assertTrue(w.double.get())
            w.double.set(False)
            w.change_double()
            self.assertEqual(saved, [False])  # 下でもう 1 回押す
            self.assertIn("開かないように", w.status.cget("text"))
            w.start_capture()
            w.change_double()
            self.assertFalse(w.capturing)  # 案内が消えたまま、キーを待ち続けない
            w.set_double = mock.Mock(side_effect=PermissionError("x"))
            w.double.set(True)
            w.change_double()
            self.assertFalse(w.double.get())  # 保存できなかったら、印を元に戻す
            self.assertIn("保存できません", w.status.cget("text"))
        finally:
            w.root.destroy()


if __name__ == "__main__":
    unittest.main()
