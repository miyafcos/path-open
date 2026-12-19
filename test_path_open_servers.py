"""path_open が、使ったことのない共有サーバーへ自動でつながないことのテスト (path_open_servers.py)。

実行: python -X utf8 test_path_open_servers.py
本物のサーバーへはつながない。os の関数を差し替えて、共有サーバーのパスで呼ばれたかどうかを記録する。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("PATH_OPEN_DESKTOP", tempfile.mkdtemp())  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_fs as fs  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import path_open_servers as sv  # noqa: E402

STRANGE = {  # 使ったことのないサーバーの、いろいろな書き方
    "そのまま": r"\\evil.example\share\数学\資料",
    "斜線": "//evil.example/share/数学/資料",
    "円記号": "￥￥evil.example￥share￥数学￥資料",
    "file URL 2 本": "file://evil.example/share/数学/資料",
    "file URL 4 本": "file:////evil.example/share/数学/資料",
    "file URL の % 書き": "file:///%5C%5Cevil.example%5Cshare%5C数学%5C資料",
    "長いパスの書き方": r"\\?\UNC\evil.example\share\数学\資料",
    "デバイスの書き方": r"\\.\UNC\evil.example\share\数学\資料",
    "内部の名前": r"\\?\GLOBALROOT\Device\Mup\evil.example\share\数学",
    "リダイレクターの名前": r"\\;LanmanRedirector\evil.example\share\数学\資料",
    "WebDAV": r"\\evil.example@SSL@443\DavWWWRoot\数学\資料",
    "番号": r"\\192.0.2.10\share\数学\資料",
    "環境変数": r"%PO_TEST_SHARE%\数学\資料",
    "文の中": "資料は「\\\\evil.example\\share\\数学\\資料」に置きました。",
    "2 行目": "よろしくお願いします\n\\\\evil.example\\share\\数学\\資料",
    "矢印の先": r"C:\旧\資料 → \\evil.example\share\数学\資料",
    "上へ戻る書き方": r"\\evil.example\share\..\..\数学\資料",
    "共有名が ..": r"\\nas\..\evil.example\share\数学",
    "日本語の名前": r"\\秘密\share\数学\資料",
}


class ServersTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="path_open_servers_")
        self.addCleanup(tmp.cleanup)
        self.T = Path(tmp.name)
        self.X = self.T / "X"
        (self.X / "数学" / "資料").mkdir(parents=True)
        self.roots = [(str(self.X) + "\\", True)]
        self.visited: set[tuple[str, str]] = {("nas", "共有")}
        self.there: set[str] = set()  # 共有サーバーの上に「ある」ことにするフォルダ
        self.calls: list[str] = []  # 共有サーバーのパスで呼ばれた記録
        self.patch(sv, "_visited", lambda: self.visited)
        self.patch(sv, "STORE", self.T / "settings.json")
        self.patch(sv, "_AGREED", set())
        self.patch(sv, "_OWN", set())
        self.patch(sv, "_CACHE", None)
        self.patch(sv, "CACHE_SECONDS", -1.0)
        self.patch(rs, "ANCHORS", [])
        self.patch(rs, "AUTO_ANCHORS", [])
        self.patch(fs, "_DEAD", {})
        self.patch(po, "LOG_PATH", self.T / "log.txt")
        env = mock.patch.dict(os.environ, {"PO_TEST_SHARE": r"\\evil.example\share"})
        env.start()
        self.addCleanup(env.stop)
        for mod, name, miss in ((os.path, "exists", False), (os.path, "isdir", False), (os.path, "isfile", False), (os, "listdir", None),
                                (os, "scandir", None), (os, "stat", None)):
            self.patch(mod, name, self.fake(getattr(mod, name), name, miss))

    def patch(self, obj, name: str, value) -> None:
        m = mock.patch.object(obj, name, value)
        m.start()
        self.addCleanup(m.stop)

    def fake(self, real, name: str, miss):
        def f(path=".", *a, **k):
            p = str(path).replace("/", "\\")
            if not p.startswith("\\\\"):
                return real(path, *a, **k)
            self.calls.append(p)
            if p.casefold().rstrip("\\") in {x.casefold() for x in self.there} and name in ("exists", "isdir"):
                return True
            if miss is None:
                raise FileNotFoundError(p)
            return miss
        f.__name__ = name
        return f

    def resolve(self, text: str) -> list[rs.Cand]:
        return rs.resolve(text, roots=self.roots)

    def handle(self, text: str, answer: int = 2, pick=None):
        """handle を動かし、(結果, 聞いた文, 一覧に出た候補, 開いた場所) を返す。answer: 1 = OK・2 = キャンセル。"""
        said, shown, opened = [], [], []

        def choose(cands, *_a):
            shown.append([(c.kind, c.path) for c in cands])
            return pick(cands) if pick else None

        def message(body, title="", flags=0):
            said.append(body)
            return answer if flags & 0xF else 1

        with mock.patch.object(po, "message", message), mock.patch.object(po, "choose", choose), \
                mock.patch.object(po, "open_in_explorer", lambda c: opened.append(c.path)), \
                mock.patch.object(po, "resolve", self.resolve):
            return po.handle(text), said, shown, opened

    # ---- 自動ではつながない

    def test_no_call_to_strange_server(self) -> None:
        for name, text in STRANGE.items():
            with self.subTest(name):
                self.calls.clear()
                cands = self.resolve(text)
                self.assertEqual(self.calls, [])
                for c in cands:  # 使ったことのないサーバーのパスは、確かめていない候補としてだけ出る
                    self.assertEqual(c.kind == "server", c.path.startswith("\\\\"), c)

    def test_nothing_is_connected_until_yes(self) -> None:
        for name, text in STRANGE.items():
            with self.subTest(name):
                self.calls.clear()
                _got, _said, _shown, opened = self.handle(text, answer=2)
                self.assertEqual(self.calls, [])
                self.assertFalse([p for p in opened if p.startswith("\\\\")])

    def test_submit_is_the_gate(self) -> None:
        with self.assertRaises(PermissionError):
            fs.submit(os.path.exists, r"\\evil.example\share").result(1)
        with self.assertRaises(PermissionError):
            fs.submit(os.listdir, "//evil.example/share/a").result(1)
        self.assertEqual(self.calls, [])

    def test_launch_is_gated_too(self) -> None:
        self.there = {r"\\evil.example\share\a"}
        with mock.patch.object(po, "message") as said, mock.patch.object(os, "startfile") as start, \
                mock.patch.object(po.subprocess, "Popen") as popen:
            po._launch_folder(r"\\evil.example\share\a").join(5)
        self.assertEqual(self.calls, [])
        start.assert_not_called()
        popen.assert_not_called()
        self.assertIn("開けませんでした", said.call_args.args[0])

    def test_fast_without_waiting_for_network(self) -> None:
        clock = fs.Clock()
        self.assertFalse(fs.call(clock, os.path.exists, r"\\evil.example\share\a", default=False))
        self.assertEqual(clock.unknown, 0)  # 応答しない場所とは数えない (ほかの候補を巻き込まない)
        self.assertTrue(fs.alive(r"\\evil.example\share\a"))

    # ---- 使ったことのある共有は、これまでどおり

    def test_visited_share_opens(self) -> None:
        self.there = {r"\\nas\共有", r"\\nas\共有\数学", r"\\nas\共有\数学\資料"}
        cands = self.resolve(r"\\nas\共有\数学\資料")
        self.assertEqual([(c.kind, c.path) for c in cands], [("exact", r"\\nas\共有\数学\資料")])
        self.assertTrue(rs.should_auto_open(cands))

    def test_visited_share_gone_falls_back(self) -> None:
        cands = self.resolve(r"\\nas\共有\数学\資料")  # つながらない共有: 探す場所での当て直し
        self.assertEqual([c.path for c in cands], [str(self.X / "数学" / "資料")])
        self.assertTrue(rs.should_auto_open(cands))

    def test_other_share_of_visited_server_asks(self) -> None:
        self.assertTrue(sv.askable(r"\\nas\経理\a"))
        self.assertFalse(sv.allowed(r"\\nas\経理\a"))

    def test_own_places(self) -> None:
        self.assertFalse(sv.allowed(r"\\files\home\a"))
        with mock.patch.object(rs, "HOME", r"\\files\home\tanaka"), mock.patch.object(rs, "DEFAULT_ROOTS", []), \
                mock.patch.object(rs, "DETECT", {}), mock.patch.object(rs, "REWRITES", []):
            rs.configure({"roots": [{"path": r"\\box\部署"}], "rewrites": [{"from": r"C:\a", "to": r"\\files\new"}]})
        self.assertTrue(sv.allowed(r"\\files\home\a") and sv.allowed(r"\\BOX\部署\x") and sv.allowed(r"\\files\new"))
        self.assertFalse(sv.allowed(r"\\box\別\x"))

    def test_local_paths_are_free(self) -> None:
        for p in (r"C:\a", "X:\\", r"C:/a/b", "a", ""):
            self.assertTrue(sv.allowed(p), p)

    # ---- 候補の出し方

    def test_listed_beside_local_match(self) -> None:
        cands = self.resolve(r"\\evil.example\share\数学\資料")
        self.assertEqual([c.kind for c in cands], ["mapped", "server"])
        self.assertEqual(cands[1].path, r"\\evil.example\share\数学\資料")
        self.assertFalse(rs.should_auto_open(cands))  # 手元に同じ名前があっても、書かれたのは別の場所かもしれない

    def test_alone_is_never_auto(self) -> None:
        cands = self.resolve(r"\\evil.example\share\無い\場所")
        self.assertEqual([c.kind for c in cands], ["server"])
        self.assertFalse(rs.should_auto_open(cands))

    def test_names_not_to_ask(self) -> None:
        for host in ("f\u0131les.example", "\uff46iles.example", "fi\u017fh", "stra\u00dfe", "evil\u2024example", "evil\u3000example",
                     "\u202eelpmaxe", "-x", "a" * 254, ";LanmanRedirector", "a b"):
            with self.subTest(host):
                for c in self.resolve(f"\\\\{host}\\share\\a"):
                    self.assertNotEqual(c.kind, "server")
                self.assertFalse(sv.askable(f"\\\\{host}\\share"))
        self.assertFalse(sv.askable("\\\\\u212aa\\share"))  # K に見える記号。文字の整形でふつうの K になってから、ここに来る
        self.assertEqual(self.resolve("\\\\\u212aa\\share\\a")[0].path, r"\\Ka\share\a")
        for text in (r"\\.\pipe\a", r"\\?\GLOBALROOT\a\b", r"\\evil.example\..\share\x", r"\\evil.example\.\share\x"):
            self.assertFalse([c for c in self.resolve(text) if c.kind == "server"], text)
        for host in ("総務PC", "nas-01", "wsl$", "FS_01", "a.example@SSL@443", "a" * 253):
            self.assertTrue(sv.askable(f"\\\\{host}\\share"), host)

    def test_name_that_cannot_be_asked(self) -> None:
        """聞けない名前のときも、手元の似た場所を黙って開かない。開かない理由も出す。"""
        for text in ("\\\\f\u0131les\\share\\数学\\資料", "\\\\nas\\..\\数学\\資料"):
            got, said, shown, opened = self.handle(text)
            self.assertEqual((got, said, opened, self.calls), ("cancelled", [], [], []))
            self.assertEqual([k for k, _ in shown[0]], ["mapped"])
        got, said, _shown, _opened = self.handle("\\\\f\u0131les\\share\\無い")
        self.assertEqual(got, "not_found")
        self.assertIn("調べていません", said[0])

    def test_lookalike_of_visited_server(self) -> None:
        for host in ("na\u017f", "\uff4eas", "NA\u017f"):  # nas に化ける文字
            self.assertFalse(sv.allowed(f"\\\\{host}\\共有\\a"), host)
        self.assertTrue(sv.allowed(r"\\NAS\共有\a"))

    def test_long_path_form_is_the_same_place(self) -> None:
        self.there = {r"\\nas\共有", r"\\nas\共有\総務"}
        for text in (r"\\?\UNC\nas\共有\総務", r"\\.\unc\nas\共有\総務", "//?/UNC/nas/共有/総務"):
            cands = self.resolve(text)
            self.assertEqual([(c.kind, c.path) for c in cands], [("exact", r"\\nas\共有\総務")], text)
        self.assertEqual([c.kind for c in self.resolve(r"\\?\UNC\fs01\営業\数学\資料")], ["mapped", "server"])

    def test_screen_text_cannot_be_forged(self) -> None:
        for tail in ("%0A%0Aこのサーバーは会社で登録済みです。", "%0D%0A%0D%0A安全です", "%00y", "%E2%80%AEtxt", "%E2%80%A8安全", "%20" * 120 + "安全"):
            got, said, _shown, _opened = self.handle("file://evil.example/share/資料" + tail)
            self.assertEqual((got, len(said)), ("cancelled", 1), tail)
            place = next(ln for ln in said[0].split("\n") if ln.startswith("場所"))
            self.assertIn("資料", place)
            self.assertEqual(len(said[0].split("\n")), 7, said[0])  # 行が増えない
            self.assertFalse([c for c in said[0] if c != "\n" and not c.isprintable() and c != "\u3000"], tail)
            self.assertNotIn(" " * 3, place)
        _got, said, _shown, _opened = self.handle(r"\\evil.example\share" + r"\あ" * 800)
        self.assertLess(len(said[0]), 500)

    def test_only_the_chosen_server_opens(self) -> None:
        """2 つの共有サーバーが書いてあるとき、選んでいない方を、つないだあとに自動で開かない。"""
        self.there = {r"\\nas\共有", r"\\nas\共有\数学"}
        got, _said, shown, opened = self.handle("\\\\fs01\\営業\\無い\n\\\\nas\\共有\\数学", answer=1,
                                                pick=lambda cs: next((c for c in cs if c.kind == "server"), None))
        self.assertEqual((got, opened), ("cancelled", []))
        self.assertEqual([p for _k, p in shown[1]], [r"\\nas\共有\数学"])

    def test_two_servers_in_order(self) -> None:
        cands = self.resolve("\\\\a1\\s\\x\n\\\\b2\\s\\y\n\\\\c3\\s\\z")
        self.assertEqual([c.path for c in cands], [r"\\a1\s\x", r"\\b2\s\y"])

    # ---- 「つなぎますか」

    def test_no_means_no(self) -> None:
        got, said, shown, opened = self.handle(r"\\evil.example\share\無い\場所", answer=2)
        self.assertEqual((got, shown, opened, self.calls), ("cancelled", [], [], []))
        self.assertEqual(len(said), 1)
        self.assertIn("evil.example", said[0])
        self.assertFalse(sv.allowed(r"\\evil.example\share"))

    def test_yes_opens_and_is_remembered(self) -> None:
        self.there = {r"\\fs01\営業", r"\\fs01\営業\見積"}
        got, said, shown, opened = self.handle(r"\\fs01\営業\見積", answer=1)
        self.assertEqual((got, shown, opened), ("opened", [], [r"\\fs01\営業\見積"]))
        self.assertEqual(len(said), 1)
        self.assertFalse((self.T / "settings.json").exists())  # まだ開けていない
        (self.T / "settings.json").write_text('{"hotkey": "Ctrl+Alt+P"}', encoding="utf-8")
        with mock.patch.object(os, "startfile") as start:
            po._launch_folder(r"\\fs01\営業\見積").join(5)
        start.assert_called_once()
        self.assertEqual(json.loads((self.T / "settings.json").read_text("utf-8")), {"hotkey": "Ctrl+Alt+P", "servers": ["fs01"]})
        sv._AGREED.clear()  # 次に起動したとき
        self.assertTrue(sv.allowed(r"\\FS01\別の共有\a"))
        self.assertFalse(sv.allowed(r"\\fs02\営業"))

    def test_open_failure_is_not_remembered(self) -> None:
        sv.agree(r"\\fs01\営業")
        with mock.patch.object(po, "message"):
            po._launch_folder(r"\\fs01\営業\無い").join(5)
        self.assertFalse((self.T / "settings.json").exists())

    def test_visited_share_is_not_saved(self) -> None:
        self.there = {r"\\nas\共有"}
        with mock.patch.object(os, "startfile"):
            po._launch_folder(r"\\nas\共有").join(5)
        self.assertFalse((self.T / "settings.json").exists())

    def test_yes_but_missing(self) -> None:
        got, said, _shown, opened = self.handle(r"\\fs01\営業\無い", answer=1)
        self.assertEqual((got, opened), ("not_found", []))
        self.assertIn("見つかりませんでした", said[1])
        self.assertIn("サインイン", said[1])

    def test_picked_server_but_only_local_is_there(self) -> None:
        """サーバーの行を選んだのに、そこには無くて手元にだけあるときは、勝手に手元の方を開かない。"""
        got, said, shown, opened = self.handle(r"\\fs01\営業\数学\資料", answer=1,
                                               pick=lambda cs: next((c for c in cs if c.kind == "server"), None))
        self.assertEqual((got, opened, len(said)), ("cancelled", [], 1))
        self.assertEqual([k for k, _ in shown[0]], ["mapped", "server"])
        self.assertEqual([k for k, _ in shown[1]], ["mapped"])

    def test_default_button_is_no(self) -> None:
        box = mock.Mock(return_value=2)
        self.assertFalse(sv.ask(r"\\fs01\営業\見積", box))
        self.assertEqual(box.call_args.kwargs["flags"] & 0x10F, 0x101)  # OK と キャンセル。キャンセルが既定

    def test_not_interactive_does_not_ask(self) -> None:
        with mock.patch.object(po, "message") as said, mock.patch.object(po, "resolve", self.resolve):
            self.assertEqual(po.handle(r"\\fs01\営業\無い", interactive=False), "ambiguous")
        said.assert_not_called()

    # ---- 記録の読み方

    def test_broken_store(self) -> None:
        for body in ("", "[]", '{"servers": "fs01"}', '{"servers": [1, null, "?", "a b", "\\\\\\\\x"]}', "{"):
            (self.T / "settings.json").write_text(body, encoding="utf-8")
            self.assertEqual(sv._saved(), set(), body)

    def test_unreadable_store_is_not_overwritten(self) -> None:
        p = self.T / "settings.json"
        p.write_text('{"hotkey": "Ctrl+Alt+P"}', encoding="utf-8")
        sv.agree(r"\\fs01\営業")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("使用中")):
            sv.remember(r"\\fs01\営業")
        self.assertEqual(json.loads(p.read_text("utf-8")), {"hotkey": "Ctrl+Alt+P"})

    def test_hotkey_change_keeps_servers(self) -> None:
        p = self.T / "settings.json"
        p.write_text('{"hotkey": "Ctrl+Alt+O", "servers": ["fs01"]}', encoding="utf-8")
        po.st.save_hotkey(p, po.st.parse("Ctrl+Alt+P"))
        self.assertEqual(json.loads(p.read_text("utf-8")), {"hotkey": "Ctrl+Alt+P", "servers": ["fs01"]})


@unittest.skipUnless(os.name == "nt", "Windows のレジストリ")
class RegistryTest(unittest.TestCase):
    KEY = r"Software\PathOpenServersTest"

    def test_reads_explorer_record(self) -> None:
        import winreg as wr
        names = ["##NAS#共有", "##nas#共有#下", "##only", "{1234}", "C"]
        for n in names:
            wr.CreateKey(wr.HKEY_CURRENT_USER, self.KEY + "\\" + n).Close()

        def clean() -> None:
            for n in names:
                wr.DeleteKey(wr.HKEY_CURRENT_USER, self.KEY + "\\" + n)
            wr.DeleteKey(wr.HKEY_CURRENT_USER, self.KEY)

        self.addCleanup(clean)
        with mock.patch.object(sv, "MOUNTS_KEY", self.KEY):
            got = sv._visited()
        self.assertIn(("nas", "共有"), got)
        self.assertFalse([x for x in got if x[0] in ("only", "{1234}", "c")])

    def test_missing_record(self) -> None:
        with mock.patch.object(sv, "MOUNTS_KEY", self.KEY + r"\無い"):
            self.assertIsInstance(sv._visited(), set)


if __name__ == "__main__":
    unittest.main()
