"""path_open のテスト (前後の文・区切りの記号・同期先の外)。常駐の起動・画面・レジストリの書き込みはしない。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PATH_OPEN_DESKTOP"] = tempfile.mkdtemp()  # 本物のデスクトップに触らない
import path_open as po  # noqa: E402
import path_open_names as nm  # noqa: E402
import path_open_resolver as rs  # noqa: E402
import test_path_open_round2 as r2  # noqa: E402

COMPANY, TEAM = r2.COMPANY, r2.TEAM
URL = "https://www.dropbox.com/home/"
P = "業務関係/数学/13_進行マップ"


class Round4Test(r2.PcBase):
    def setUp(self):
        super().setUp()
        self.mk(*(self.B / r for r in (P + "/01_原稿", "業務関係/英語/提出用", "記録ノート/英語/旧版", "共有資料/国語")))
        self.info(business=self.B)
        self.want = str(self.B / "業務関係" / "数学" / "13_進行マップ")

    def test_a1_sentence_or_mark_before_the_path(self):
        """前に文・記号・番号・日付が付いただけなら、自動で開く。"""
        for text in (f"数学の資料は {P} に置きました", f"数学の資料を{P}に置きました", f"お疲れさまです。資料を {P} に格納しました。",
                     f"今日の分は、{P} に入れています。ご確認ください。", f"会社の Dropbox の {P} です", f"Xドライブの{P}", f"{P} （Xドライブ）",
                     *(m + P for m in "▼※★◇□○✔#"), f"(1) {P}", f"(1){P}", f"【1】{P}", f"A. {P}", f"12/18 {P}", f"田中 10:05 {P}"):
            self.assertEqual(self.auto(text), self.want, text)
        self.assertEqual(self.auto("田中さんの資料は業務関係/英語/提出用にあります。"), str(self.B / "業務関係" / "英語" / "提出用"))

    def test_a2_another_name_before_the_path_is_listed(self):
        """年度や「旧」が付いた物・続けて書かれた物は、別の名前かもしれないので一覧にする。"""
        for head in ("2026年度 ", "(旧) ", "新", "第2回 ", "B "):
            self.assertIn(self.want, self.paths(head + P), head)

    def test_a3_name_that_continues_after_a_real_one_is_listed(self):
        """「提出用の解答」を、実在する「提出用」として自動で開かない。"""
        base = "業務関係/英語/提出用"
        for tail in ("の解答", " 解答", "の解答に置きました", "と数学の分に置きました", "の教材 です", "_v9", "（旧）", "案", " - コピー", " B", " 解答 に置きました"):
            self.assertTrue(self.paths(base + tail), tail)
            self.assertTrue(self.paths(P + tail), tail)  # 名前が長いと、似た名前として点が高くなる
        for tail in ("の中です", "の件", "に置きました", " を確認", "はこちら", "へ", "の中に入れてください", "✔"):
            self.assertEqual(self.auto(base + tail), str(self.B / "業務関係" / "英語" / "提出用"), tail)
            self.assertEqual(self.auto(P + tail), self.want, tail)

    def test_a5_words_added_to_the_first_folder(self):
        """最初の階層に言葉を足した物は、文を外した形でも、その階層を省いて自動で開かない。"""
        for tail in ("の解答", " 解答", " - コピー", "（旧）", "_v9", " B"):
            self.assertTrue(self.paths(f"業務関係{tail}/数学/13_進行マップ"), tail)
            self.assertTrue(self.paths(f"資料は 業務関係{tail}/数学/13_進行マップ に置きました"), tail)
        self.mk(self.B / "業務関係" / "第1回 試験_1本目", self.B / "業務関係" / "第1回 試験_2本目")
        want = str(self.B / "業務関係" / "第1回 試験_1本目")
        self.assertEqual(self.auto("資料は 業務関係/第1回 試験_1本目 に置きました"), want)  # 隣の似た名前は並べない

    def test_a4_folder_name_alone_in_a_sentence(self):
        for text in ("数学の資料は 共有資料 に置きました", "英語の資料は 記録ノート に置きました"):
            self.paths(text)  # 「数学」「英語」の中を自動で開かない

    def test_b1_top_folder_of_the_same_name_elsewhere(self):
        """書かれた 2 階層がそろうのが 1 か所だけなら、1 階層だけ同じ場所があっても自動で開く。"""
        self.mk(self.P / "数学" / "宿題")
        self.info(business=self.B, personal=self.P)
        self.assertEqual(self.auto("数学/13_進行マップ"), self.want)
        self.mk(self.B / "数学" / "別の物")  # 会社の一番上に「数学」があれば、書かれたのはそちらかもしれない
        self.assertIn(self.want, self.paths("数学/13_進行マップ"))

    def test_c1_two_paths_with_arrow_and_quotes(self):
        for text in ("「Q:\\業務関係\\数学」 → Q:\\業務関係\\英語", "旧「業務関係/数学」 → 新 業務関係/英語", f"{P} → 「Q:\\記録ノート\\英語\\旧版」",
                     f"\"{P}\" → 記録ノート/英語/旧版", f"（{P}） → 記録ノート/英語/旧版", f"（{P}） → （記録ノート/英語/旧版）"):
            self.assertGreaterEqual(len(self.paths(text)), 2, text)
        for text in ("記録ノート > 英語 > 旧版、" + P, "業務関係 > 数学 > 13_進行マップ ※旧版は 記録ノート/英語/旧版"):
            self.assertTrue(self.paths(text), text)
        self.assertEqual(self.auto("業務関係/数学 > 13_進行マップ/01_原稿"), str(self.B / P / "01_原稿").replace("/", "\\"))

    def test_c2_second_path_after_a_weak_match(self):
        self.info(business=self.B.parent)  # 会社用の場所がチームのフォルダの 1 つ上の PC
        text = f"「C:\\Users\\tanaka\\{COMPANY}\\{TEAM}\\業務関係\\数学\\13_進行マップ」を 記録ノート > 英語 > 旧版 へ移動"
        self.assertIn(str(self.B / "記録ノート" / "英語" / "旧版"), self.paths(text))

    def test_c3_new_folder_not_made_yet_next_to_the_old_one(self):
        got = self.paths(f"旧：{P}\n新：業務関係/数学/14_新しい案件")
        self.assertEqual(set(got), {self.want, str(self.B / "業務関係" / "数学")})

    def test_d1_company_name_inside_google_drive(self):
        drive = self.H / "共有ドライブ"
        want = drive / "サンプル・カンパニー合同会社_総務" / "規程" / "最新"
        self.mk(want)
        rs.configure({"roots": [{"path": str(self.H), "strong": True}]})
        self.assertEqual(self.auto("Q:/共有ドライブ/サンプル・カンパニー合同会社_総務/規程/最新"), str(want))

    def test_d2_missing_path_under_my_home(self):
        out = self.T / "D" / "sync"
        self.mk(out / "提出資料" / "国語" / "原稿", out / "記録ノート" / "英語" / "旧版")
        self.info(business=out)
        for text in (str(self.H / "作業" / "国語" / "原稿"), str(self.H / "作業" / "英語" / "旧版")):
            self.assertTrue(self.paths(text), text)
        self.info(business=self.B)  # Dropbox がホームの中にある PC (公式アプリの標準の置き場所) でも同じ
        self.assertTrue(self.paths(str(self.H / "作業" / "英語" / "旧版")))
        self.assertEqual(self.auto(str(self.H / "昔の Dropbox" / P)), self.want)  # 同期先の名前だけが違う

    def test_d3_other_pc_with_a_similar_user_name(self):
        home = self.T / "yamad"
        self.mk(home / "_docs" / "foo" / "bar")
        self.patch(rs, "HOME", str(home))
        rs.configure({})
        for text in ("C:/Users/yamadataro/_docs/foo/bar", "/Users/yamadataro/_docs/foo/bar"):
            self.assertEqual(self.auto(text), str(home / "_docs" / "foo" / "bar"), text)

    def test_e1_unreadable_personal_dropbox_does_not_stop_the_firm(self):
        self.mk(self.P)
        self.info(business=self.B, personal=self.P)
        real = rs._scan_children
        self.patch(rs, "_scan_children", lambda p: (_ for _ in ()).throw(PermissionError(p)) if "Personal" in str(p) else real(p))
        rs.configure({})
        self.assertEqual(self.auto(URL + P), self.want)

    def test_e2_wide_space_after_percent_url(self):
        from urllib.parse import quote
        self.assertEqual(self.auto(URL + quote(P) + "\u3000※12/18 更新"), self.want)
        self.assertEqual(self.auto(URL + TEAM + "/" + quote(P)), self.want)  # チーム名の全角の空白では切らない


class NameTest(unittest.TestCase):
    def test_same_characters(self):
        """メールなどで化けやすい字・記号と空白だけの違いは、同じ名前とみなす。"""
        for a, b in (("4月〜6月", "4月～6月"), ("データ―一覧", "データー一覧"), ("資料—案", "資料―案"), ("髙橋", "高橋"), ("3ヶ月", "3か月"), ("A×B", "AxB"),
                     ("数学ⅡB・C 問題集", "数学Ⅱ・B・C 問題集"), ("企画案 ver A", "企画案_ver_A"), ("Server Data", "Server_Data")):
            self.assertGreaterEqual(nm.similarity(a, b), 0.999, (a, b))

    def test_different_names_stay_listed(self):
        for a, b in (("問題", "解答"), ("2025年第2回", "2026年第2回"), ("企画案 ver A", "企画案 ver B"), ("原稿 A", "原稿 B"), ("一覧.pdf", "一覧.docx"),
                     ("教材 v2", "教材 v3"), ("第1-2回", "第12回"), ("問題集 解答", "問題集"), ("教材_old", "教材"),
                     ("新教材", "教材"), ("教材案", "教材"), ("教材 B", "教材"), ("教材B", "教材"), ("13_進行マップの解答", "13_進行マップ")):
            self.assertLessEqual(nm.similarity(a, b), 0.8, (a, b))


class InstallTest(r2.Base):
    def test_slow_new_version_counts_as_running(self):
        """時間切れのあと、前の版に戻せなくても、起動し直した新しい版が動いていれば「戻せませんでした」と出さない。"""
        target = self.T / "PathOpen.exe"
        self.patch(po, "quit_running", lambda: True)
        self.patch(po, "log", lambda *a, **k: None)
        self.patch(po, "restore_old", lambda _t: (_ for _ in ()).throw(PermissionError("使用中")))
        for started, want in (("ready", "ready"), ("key_busy", "key_busy"), ("unknown", "not_back")):
            self.patch(po, "launch_resident", lambda *_a, s=started: s)
            self.assertEqual(po._go_back(target, True, True), want)
        self.patch(po, "restore_old", lambda _t: None)
        self.assertEqual(po._go_back(target, True, True), "rolled_back")


if __name__ == "__main__":
    unittest.main(verbosity=2)
