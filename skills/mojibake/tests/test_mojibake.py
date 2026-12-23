"""mojibake_core / mojibake_cli のテスト。化けた文字列は、テストの中で「正しい文字コードのバイト列を、別の文字コードで読む」ことで作る。

実行: python -m unittest discover -s skills/mojibake/tests -v   (リポジトリのルートから)
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import mojibake_cli as cli  # noqa: E402
import mojibake_core as core  # noqa: E402

JA = "見積りの件、ご確認ください。納期は 1 月 15 日です"


def garble(text: str, right: str, wrong: str) -> str:
    """right のバイト列を wrong で読んだ文字列 (読めないバイトは、ブラウザと同じく C1 の制御文字にする)。"""
    raw = text.encode(right)
    if wrong == "cp1252":
        return "".join(bytes([b]).decode("cp1252", errors="ignore") or chr(b) for b in raw)
    return raw.decode(wrong, errors="replace")


class RepairTest(unittest.TestCase):
    def test_よくある化け方を戻す(self) -> None:
        for right, wrong, word in (("cp932", "cp1252", "欧文"), ("utf-8", "cp1252", "UTF-8"), ("cp932", "latin-1", "欧文"),
                                   ("utf-8", "latin-1", "欧文"), ("utf-8", "cp437", "cp437"), ("cp932", "cp437", "cp437")):
            garbled = garble(JA, right, wrong)
            fixed, method = core.repair_text(garbled)
            self.assertEqual(fixed, JA, (right, wrong, garbled))
            self.assertIn(word, method)

    def test_UTF8をShiftJISで読んだもの(self) -> None:
        text = "こんにちは、世界。資料をお送りします"
        garbled = text.encode("utf-8").decode("cp932", errors="replace")
        if "�" not in garbled:  # 偶数の長さなら、元に戻せる
            self.assertEqual(core.repair_text(garbled)[0], text)
        self.assertEqual(core.repair_text("縺薙ｓ縺ｫ縺｡縺ｯ縲∽ｸ也阜")[0], "こんにちは、世界")

    def test_一部だけ化けた行(self) -> None:
        line = "件名: " + garble("見積の件", "cp932", "cp1252") + " (再送)"
        fixed, method = core.repair_text(line)
        self.assertEqual(fixed, "件名: 見積の件 (再送)")
        self.assertTrue(method)

    def test_正しい文と_戻せないものはそのまま(self) -> None:
        for text in (JA, "Hello, café", "ｱｲｳ 半角カナ", "東京都千代田区"):
            self.assertEqual(core.repair_text(text), (text, ""), text)
        self.assertEqual(core.repair_candidates("ã“ã‚“ã«ã¡ã¯"), [])  # 0x81 などが抜けた、戻せない化け

    def test_普通の記号が入った行も戻す(self) -> None:
        """「±」「°」「…」「“ ”」「²」は、寸法や普通の文に出る。これがあるだけで戻せない・別の文字になる、を起こさない。"""
        for text in ("寸法は 10±0.1 mm、角度は 45° です。", "確認中…。後ほど連絡します。", "“重要” と書いてください。", "面積は 20 mm² です。"):
            for right, wrong in (("utf-8", "cp932"), ("cp932", "cp1252"), ("utf-8", "cp1252")):
                try:
                    garbled = garble(text, right, wrong)
                except UnicodeEncodeError:
                    continue  # ² は Shift-JIS に無い
                if "�" in garbled:
                    continue  # 元に戻せない化け
                self.assertEqual(core.repair_text(garbled)[0], text, (right, wrong, garbled))

    def test_UTF8として読める並びを優先する(self) -> None:
        """UTF-8 として正しく読める並びは、偶然にはまず出ない。日本語が入っていない行や短い行も、これで戻す。"""
        for text, wrong in (("It’s John’s book", "cp1252"), ("10–20 mm", "cp1252"), ("Müller さんへ", "cp1252"), ("A社とB社", "cp932")):
            garbled = garble(text, "utf-8", wrong)
            self.assertEqual(core.repair_text(garbled)[0], text, garbled)

    def test_正しい文を_化けたものとして書き換えない(self) -> None:
        for text in ("It’s John’s book", "It’s John’s and Mary’s book", "“A” and “B”", "寸法は 10±0.1 mm、角度は 45° とする。", "10–20 mm — 注意 • 項目",
                     "モーメントは 5 kN·m、面積は 20 mm²", "¥1,000 と €100", "Müller と São Paulo の café"):
            self.assertEqual(core.repair_text(text), (text, ""), text)
            self.assertEqual([i.kind for i in core.find_issues(text)[0]], [], text)
        for name in ("5–10月_報告.xlsx", "φ20±0.1.pdf", "面積 20mm².xlsx", "Müller社_見積.pdf"):
            self.assertFalse([p for p in core.scan_name(name) if "文字化け" in p], name)

    def test_戻しきれなかった化けは_疑いとして知らせる(self) -> None:
        self.assertIn("文字化けの疑い (戻せない)", [i.kind for i in core.find_issues("ƒeƒX\x83")[0]])  # 最後のバイトが失われた「テスト」
        self.assertIn("文字化けの疑い (戻せない)", [i.kind for i in core.find_issues("10\x81}0.1")[0]])  # 1 文字だけの「±」

    def test_失われた文字がある行は_戻せる所だけ戻し_失われた所は印のまま(self) -> None:
        """UTF-8 を Shift-JIS で読むと「。」「は」などのバイトが失われ、「�」(Windows の変換では 2 バイトが「・」) になる。以前は、その語をまるごと
        化けたまま残して「直した」と数えていた。小さいモデルは、残った「縺ｨ縺吶ｋ縲�」を「となる。」と作って報告した (元は「とする。」)。"""
        cases = [(garble(text, "utf-8", "cp932"), expected) for text, expected in (
            ("締付トルクは 25 N・m とする。", "締付トルクは 25 N・m とする�"), ("点検は毎月 1 回。", "点検�毎月 1 回�"), ("これはテストです。", "これは�ストです�"),
            ("検査は山田、記録は田中が行う。", "検査は山田、記録は田中が行う�"), ("はい", "は�"))]
        cases += [  # Windows の変換 (MultiByteToWideChar) の、実際の結果
            ("\u90b1\uf8f0\u8389\u5025\u30e8\u7e5d\uff6b\u7e67\uff6f\u7e3a\uff6f 25 N\u7e5d\uff7bm \u7e3a\uff68\u7e3a\u5436\uff4b\u7e32\u30fb", "締付トルクは 25 N・m とする�"),
            ("\u8f64\uff79\u8b80\u61ca\u30fb\u8c48\u53d6\u6026 1 \u8757\u69ed\x80\u30fb", "点検�毎月 1 回�"),
            ("\u7e3a\u8599\uff4c\u7e3a\uff6f\u7e5d\u30fb\u305b\u7e5d\u533b\u3012\u7e3a\u5436\x80\u30fb", "これは��トです�"),  # 「テ」の終わりと「ス」の頭。失われた文字の数だけ「�」
            ("備考: \u7e3a\uff68\u7e3a\u5436\uff4b\u7e32\u30fb (正常な文)", "備考: とする� (正常な文)"),
        ]
        for garbled, expected in cases:
            fixed, method = core.repair_text(garbled)
            self.assertEqual(fixed, expected, ascii(garbled))
            self.assertIn("失われた文字は「�」のまま", method, ascii(garbled))
            self.assertFalse(core.garbled_line(fixed.replace("�", "")), fixed)

    def test_漢字だけの語の化けも戻す(self) -> None:
        """CSV の見出し (品名,数量,単価) や「3 時間 20 分」は、仮名が無いので、化けた目印の文字が出ず、化けたまま「問題なし」になっていた。"""
        for text, expected in (("品名,数量,単価", "品名,数�,単価"), ("31 時間 56 分", "31 時間 56 �"), ("品名", "品名"), ("├─ [純粋]", "├─ [純粋]"), ("総合計", "総合�"),
                               ("- 納期→ 来週", "- 納期� 来週"), ("図面番号|材質|数量", "図面番号|材質|数�")):
            garbled = garble(text, "utf-8", "cp932")
            self.assertEqual(core.repair_text(garbled)[0], expected, ascii(garbled))
            self.assertTrue(any("文字化け" in i.kind for i in core.find_issues(garbled)[0]), text)
        windows = "\u9666\uff68\u9049\uff7a\u8700\u30fb\uff6e\uff79"  # Windows の変換の「表示内容」。前は、別の化け方と取り違えて、外字と半角カナにしていた
        self.assertEqual(core.repair_text(windows)[0], "表示��")  # 「内」の終わりと「容」の頭が失われている

    def test_漢字が1文字だけの語を_別の化け方と取り違えない(self) -> None:
        """前は、「200人」が化けた「200莠ｺ」を EUC-JP の化けと見て、「200霈室」と書き出していた。"""
        for text in ("200人", "20代", "AI用", "`件`", "図_test", "sample_印"):
            self.assertEqual(core.repair_text(garble(text, "utf-8", "cp932"))[0], text)
        for garbled in (garble("β版", "utf-8", "cp932"), "ﾎｲ迚\u30fb"):  # 日本語が残らないほど失われたものは、変えない
            self.assertEqual(core.repair_text(garbled), (garbled, ""))

    def test_人名などの旧字体を_化けたものとして扱わない(self) -> None:
        for text in ("渡邊ｻﾝ", "高価､､､", "渡邊 様", "渡邊・齋藤", "渡邉邦彦、髙橋、濵田", "蠅と蟻", "蛋白質・澱粉", "讃岐・饂飩", "鑿と鉋", "齟齬・瑕疵・罹災", "籠・簾・簪", "繋ぎ・纏め・纜"):
            self.assertEqual(core.repair_text(text), (text, ""), text)
            self.assertEqual([i.kind for i in core.find_issues(text)[0]], [], text)

    def test_中点や旧字体のある正しい文を_失われたものとして書き換えない(self) -> None:
        for text in ("讀賣新聞・朝日新聞の記事", "驕り・高ぶり", "鈴木菫・田中", "ボルト・ナット・座金", "縦・横・高さは 10±0.1 mm", "荷・菫・螟", "読めな�", "A・B 読邨・確認"):
            self.assertEqual(core.repair_text(text), (text, ""), text)

    def test_仮名のある行に残った化けも_疑いとして知らせる(self) -> None:
        """「縺」「繧」「繝」は、仮名が化けたときにだけ出る。ほかに正しい仮名がある行でも、残っていれば知らせる。"""
        self.assertIn("文字化けの疑い (戻せない)", [i.kind for i in core.find_issues("トルクは 縺縺 です")[0]])
        self.assertTrue(core.garbled_line("リアルトレード ➄ 24譌･ 髴 邨ｦ"))  # 仮名の無い語の残りも

    def test_見えない化け(self) -> None:
        text, counts = core.normalize_invisible("項⽬ 受⼊ がいと​う")
        self.assertEqual(text, "項目 受入 がいとう")
        self.assertEqual(counts, {"部首の文字": 2, "分かれた濁点": 1, "ゼロ幅の文字": 1})

    def test_ShiftJISに無い文字(self) -> None:
        data, lost = core.to_cp932("1\u301c3 \u2212 5 😀")
        self.assertEqual(data.decode("cp932"), "1～3 － 5 ?")
        self.assertEqual(lost, ["😀"])


class DecodeTest(unittest.TestCase):
    def test_文字コードの推定(self) -> None:
        cases = [(JA.encode("utf-8"), "UTF-8"), (b"\xef\xbb\xbf" + JA.encode("utf-8"), "UTF-8 (BOM つき)"),
                 (JA.encode("cp932"), "Shift-JIS (cp932)"), (JA.encode("euc_jp"), "EUC-JP"),
                 (JA.encode("iso2022_jp"), "ISO-2022-JP (JIS)"), (JA.encode("utf-16"), "UTF-16 (BOM つき)"),
                 (JA.encode("utf-16-le"), "UTF-16-LE")]
        for data, label in cases:
            decoded = core.decode_bytes(data)
            self.assertEqual((decoded.text, decoded.encoding), (JA, label), label)

    def test_改行(self) -> None:
        self.assertEqual(core.newline_style("a\r\nb\r\n"), "CRLF (Windows)")
        self.assertEqual(core.newline_style("a\r\nb\n"), "CRLF (Windows) と LF (Mac・Linux) が混在")


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))
        self.addCleanup(self.tmp.cleanup)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.root)
        return code, out.getvalue(), err.getvalue()


class CliTest(Workspace):
    def test_checkとfix(self) -> None:
        bad = garble("見積の件です", "cp932", "cp1252")
        content = f"1 行目は正常\r\n{bad}\r\n項⽬ と が\r\n"
        (self.root / "メモ.txt").write_bytes(content.encode("utf-8"))
        code, out, err = self.run_cli("check", "メモ.txt")
        self.assertEqual(code, 0, err)
        self.assertIn("文字コード: UTF-8 / 改行: CRLF (Windows)", out)
        self.assertIn("2 行目: 文字化け (Shift-JIS の文字を欧文 (cp1252・Latin-1) として読んだもの)", out)
        self.assertIn("→ 見積の件です", out)
        self.assertIn("3 行目: 部首の文字", out)
        self.assertNotIn("1 行目", out)
        code, out, err = self.run_cli("fix", "メモ.txt")
        self.assertEqual(code, 0, err)
        written = self.root / ".handoff" / "mojibake" / "メモ.txt"
        self.assertEqual(written.read_bytes().decode("utf-8"), "1 行目は正常\r\n見積の件です\r\n項目 と が\r\n")
        self.assertEqual((self.root / "メモ.txt").read_bytes(), content.encode("utf-8"))  # 元は変えない
        self.assertIn("直した行: 1 行", out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK"), out)
        self.run_cli("fix", "メモ.txt", "--to", "utf-8-bom", "--newline", "lf")
        self.assertTrue((self.root / ".handoff/mojibake/メモ_2.txt").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_ShiftJISのファイルとcp932への書き出し(self) -> None:
        (self.root / "a.csv").write_bytes("品名,数量\r\nボルト,10\r\n".encode("cp932"))
        _, out, _ = self.run_cli("check", "a.csv")
        self.assertIn("Shift-JIS (cp932)", out)
        self.assertIn("なし", out)
        (self.root / "b.txt").write_text("期間 1\u301c3 日 \U00020bb7野家 😀", encoding="utf-8")  # 〜 (WAVE DASH)、𠮷、絵文字
        _, out, _ = self.run_cli("check", "b.txt")
        self.assertIn("Shift-JIS (cp932) に無い文字: \U00020bb7😀", out)
        _, out, _ = self.run_cli("fix", "b.txt", "--to", "cp932")
        self.assertEqual((self.root / ".handoff/mojibake/b.txt").read_bytes().decode("cp932"), "期間 1～3 日 ?野家 ?")
        self.assertIn("Shift-JIS に無いので「?」にした文字: \U00020bb7😀", out)

    def test_化けていないファイルに_疑いを出さない(self) -> None:
        """check が「なし」と言うファイルに、fix が「直せなかった文字化けの疑い」と言わない (どちらも同じ見分け方)。"""
        (self.root / "寸法.txt").write_text("寸法は 10±0.1 mm、角度は 45° とする。\n考え中…。引用は “正しい” と書く。\n体積は 3 m³ である…\n", encoding="utf-8")
        _, out, _ = self.run_cli("check", "寸法.txt")
        self.assertIn("文字化け・見えない化け: なし", out)
        self.assertIn("Shift-JIS (cp932) に無い文字: ³", out)  # 「…」のある行も、Shift-JIS に無い文字を調べる
        code, out, _ = self.run_cli("fix", "寸法.txt")
        self.assertEqual(code, 0, out)
        self.assertNotIn("疑い", out)
        self.assertIn("直した行: 0 行", out)

    def test_失われた文字があるときは_推測で補わないよう知らせる(self) -> None:
        bad = [garble(text, "utf-8", "cp932") for text in ("締付トルクは 25 N・m とする。\n", "点検は毎月 1 回。\n")]
        (self.root / "メモ.txt").write_text("".join(bad) + "3 行目は正常\n", encoding="utf-8", newline="\n")
        _, out, _ = self.run_cli("check", "メモ.txt")
        self.assertIn("→ 締付トルクは 25 N・m とする�", out)
        self.assertIn("失われた文字は「�」のまま", out)
        code, out, err = self.run_cli("fix", "メモ.txt")
        self.assertEqual(code, 0, err)
        written = (self.root / ".handoff/mojibake/メモ.txt").read_text(encoding="utf-8")
        self.assertEqual(written, "締付トルクは 25 N・m とする�\n点検�毎月 1 回�\n3 行目は正常\n")
        self.assertIn("直した行: 2 行", out)
        self.assertRegex(out, r"注意: 元の文字が失われて「�」のままの行が 2 行あります \(例: \[1, 2\] 行目\)。推測で補わず")
        self.assertNotIn("直せなかった文字化けの疑い", out)
        _, out, _ = self.run_cli("text", bad[0].strip())
        self.assertIn("締付トルクは 25 N・m とする�", out)
        self.assertIn("失われた文字は「�」のまま", out)

    def test_text(self) -> None:
        _, out, _ = self.run_cli("text", garble("資料を送ります", "utf-8", "cp1252"))
        self.assertIn("資料を送ります", out)
        _, out, _ = self.run_cli("text", "普通の文")
        self.assertIn("見つかりませんでした", out)
        _, out, _ = self.run_cli("text", "読めな�")
        self.assertIn("戻せません", out)

    def test_names(self) -> None:
        folder = self.root / "取込"
        folder.mkdir()
        for name in ("正常.txt", "がいよう.md", garble("報告書", "utf-8", "cp437") + ".pdf", "絵文字😀.txt"):
            (folder / name).write_text("x", encoding="utf-8")
        (self.root / "取込" / ".git").mkdir()
        _, out, _ = self.run_cli("names", "取込")
        self.assertIn("濁点が分かれている (Mac 由来)。正しくは「がいよう.md」", out)
        self.assertIn("→ 「報告書.pdf」", out)
        self.assertIn("Shift-JIS に無い文字 😀", out)
        self.assertNotIn("正常.txt", out)
        self.assertIn("問題: 3 個", out)
        self.assertTrue((folder / "がいよう.md").exists())  # 名前は変えない

    def test_読んでよい場所と_テキスト以外(self) -> None:
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        outside = Path(other.name) / "x.txt"
        outside.write_text("x", encoding="utf-8")
        code, _, err = self.run_cli("check", str(outside))
        self.assertEqual(code, 3)
        self.assertIn("読んでよい場所の外", err)
        (self.root / "a.xlsx").write_bytes(b"PK\x03\x04\x00\x00\x00binary")
        code, _, err = self.run_cli("check", "a.xlsx")
        self.assertEqual(code, 2)
        self.assertIn("doc-convert", err)

    def test_env(self) -> None:
        code, out, _ = self.run_cli("env")
        self.assertEqual(code, 0)
        self.assertIn("Python の既定の文字コード", out)
        self.assertIn("対処:", out)


if __name__ == "__main__":
    unittest.main()


class Utf8CommandTest(Workspace):
    """OpenCode の編集の道具 (edit・patch) は、どのファイルも UTF-8 として読み、全体を UTF-8 で書き直す。Shift-JIS のファイルをそのまま直すと、
    日本語が全部「�」になる。直す前に、元の写しを残して UTF-8 に変える (2026-12-24、利用者「すべての文字は UTF-8 に。特に Windows の Shift-JIS には気をつけて」)。"""

    TABLE = "品名,数量\r\nボルト,二十\r\n①〜,髙橋\r\n".replace("〜", "～")

    def copies(self) -> list[Path]:
        folder = self.root / ".handoff" / "backup"
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def test_ShiftJISのCSVを_元の写しを残してUTF8に変える(self) -> None:
        original = self.TABLE.encode("cp932")
        (self.root / "部品.csv").write_bytes(original)
        code, out, err = self.run_cli("utf8", "部品.csv")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.root / "部品.csv").read_bytes(), b"\xef\xbb\xbf" + self.TABLE.encode("utf-8"))  # Excel は、BOM が無いと Shift-JIS として読む
        self.assertEqual([p.read_bytes() for p in self.copies()], [original])
        self.assertRegex(self.copies()[0].name, r"^部品_\d{8}_\d{6}\.csv$")
        self.assertIn(f"元の写し: .handoff/backup/{self.copies()[0].name}", out)
        self.assertIn("Shift-JIS (cp932) → UTF-8 (BOM つき)", out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK"), out)
        code, out, _ = self.run_cli("utf8", "部品.csv")  # 2 回目は、何もしない
        self.assertEqual(code, 0)
        self.assertIn("もう UTF-8 です", out)
        self.assertEqual(len(self.copies()), 1)

    def test_文章はBOMなし_PowerShellのスクリプトはBOMつき(self) -> None:
        (self.root / "メモ.txt").write_bytes("締付トルク\n".encode("cp932"))
        (self.root / "集計.ps1").write_bytes("Write-Output '締付'\r\n".encode("cp932"))  # Windows PowerShell 5.1 は、BOM が無いと Shift-JIS として読む
        code, _, err = self.run_cli("utf8", "メモ.txt", "集計.ps1")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.root / "メモ.txt").read_bytes(), "締付トルク\n".encode("utf-8"))
        self.assertEqual((self.root / "集計.ps1").read_bytes(), b"\xef\xbb\xbf" + "Write-Output '締付'\r\n".encode("utf-8"))
        self.assertEqual(len(self.copies()), 2)

    def test_UTF16のファイルも変える(self) -> None:
        (self.root / "出力.txt").write_bytes("締付\r\n".encode("utf-16"))  # Windows PowerShell 5.1 の「>」で書いたもの
        self.assertEqual(self.run_cli("utf8", "出力.txt")[0], 0)
        self.assertEqual((self.root / "出力.txt").read_bytes(), "締付\r\n".encode("utf-8"))

    def test_WindowsやOfficeがShiftJISで読むファイルは_変えずに手順を示す(self) -> None:
        for name in ("起動.bat", "集計.bas", "処理.vbs"):
            original = "rem 締付\r\n".encode("cp932")
            (self.root / name).write_bytes(original)
            code, out, err = self.run_cli("utf8", name)
            self.assertEqual(code, 1, out + err)
            self.assertIn("変えません", out)
            self.assertIn("--to cp932", out)
            self.assertEqual((self.root / name).read_bytes(), original)
        self.assertEqual(self.copies(), [])

    def test_読めないバイトがあれば_変えない(self) -> None:
        original = "締付トルク".encode("cp932") + b"\x81\x00\xff\xfd\x82"
        (self.root / "壊れ.txt").write_bytes(original.replace(b"\x00", b"\x20"))
        before = (self.root / "壊れ.txt").read_bytes()
        code, out, _ = self.run_cli("utf8", "壊れ.txt")
        self.assertEqual(code, 1, out)
        self.assertIn("読めないバイト", out)
        self.assertEqual((self.root / "壊れ.txt").read_bytes(), before)
        self.assertEqual(self.copies(), [])

    def test_英数字だけなら_何もしない(self) -> None:
        (self.root / "a.txt").write_bytes(b"abc\r\n")
        self.assertIn("もう UTF-8 です", self.run_cli("utf8", "a.txt")[1])
        self.assertEqual(self.copies(), [])

    def test_続けて変えても_前の写しを上書きしない(self) -> None:
        for text in ("一", "二"):
            (self.root / "メモ.txt").write_bytes(text.encode("cp932"))
            self.assertEqual(self.run_cli("utf8", "メモ.txt")[0], 0)
        self.assertEqual(sorted(p.read_bytes().decode("cp932") for p in self.copies()), ["一", "二"])

    def test_書いた中身が違えば_検査NG(self) -> None:
        (self.root / "メモ.txt").write_bytes("締付".encode("cp932"))
        with mock.patch.object(cli, "read_back", return_value="別の中身".encode("utf-8")):
            code, out, _ = self.run_cli("utf8", "メモ.txt")
        self.assertEqual(code, 6)
        self.assertIn("検査: NG", out)

    def test_checkは_UTF8でないファイルに_先に変えるよう知らせる(self) -> None:
        (self.root / "部品.csv").write_bytes(self.TABLE.encode("cp932"))
        (self.root / "メモ.txt").write_text("締付\n", encoding="utf-8")
        self.assertRegex(self.run_cli("check", "部品.csv")[1], r"注意: UTF-8 ではないので、このまま直すと日本語が壊れます。先に utf8 で変える")
        self.assertNotIn("先に utf8", self.run_cli("check", "メモ.txt")[1])


class FixVerifyTest(Workspace):
    def test_行が消えたら_検査NG(self) -> None:
        (self.root / "a.txt").write_bytes("1 行目\n2 行目\n3 行目\n".encode("utf-8"))
        real = cli.core.normalize_invisible
        with mock.patch.object(cli.core, "normalize_invisible", lambda text: (lambda r: (r[0].split("\n", 1)[1], r[1]))(real(text))):
            code, out, _ = self.run_cli("fix", "a.txt")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — 行の数が変わっています (3 → 2 行)", out)
