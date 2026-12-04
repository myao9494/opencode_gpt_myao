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


class FixVerifyTest(Workspace):
    def test_行が消えたら_検査NG(self) -> None:
        (self.root / "a.txt").write_bytes("1 行目\n2 行目\n3 行目\n".encode("utf-8"))
        real = cli.core.normalize_invisible
        with mock.patch.object(cli.core, "normalize_invisible", lambda text: (lambda r: (r[0].split("\n", 1)[1], r[1]))(real(text))):
            code, out, _ = self.run_cli("fix", "a.txt")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — 行の数が変わっています (3 → 2 行)", out)
