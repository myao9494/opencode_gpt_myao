"""memory_cli のテスト。実行: python -m unittest discover -s skills/memory/tests -v   (リポジトリのルートから)"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import memory_cli as cli  # noqa: E402

PROFILE = "# 利用者のプロフィール\n\n## 環境\n\n- PC は Windows 11。\n\n## 書き方の好み\n\n- 表を多めに。\n"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "memory" / "profile.md"
        env = mock.patch.dict(os.environ, {"OPENCODE_MEMORY_FILE": str(self.path)})
        env.start()
        self.addCleanup(env.stop)

    def write(self, text: str = PROFILE) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")


class AddTests(Base):
    def test_節の最後に足し_最後の行は検査OK(self) -> None:
        self.write()
        code, out, err = self.run_cli("add", "--section", "環境", "--text", "シェルは PowerShell。")
        self.assertEqual(code, 0, err)
        self.assertIn("## 環境\n\n- PC は Windows 11。\n- シェルは PowerShell。\n\n## 書き方の好み", self.text())
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK — 読み直し、足した行があり"), out)

    def test_無い節は末尾に作る_頭の記号は取る(self) -> None:
        self.write()
        self.run_cli("add", "--section", "よく使う場所", "--text", "・案件のフォルダは D:\\projects")
        self.assertTrue(self.text().endswith("## よく使う場所\n\n- 案件のフォルダは D:\\projects\n"))

    def test_プロフィールが無ければ雛形から作る(self) -> None:
        code, _, err = self.run_cli("add", "--section", "立場", "--text", "所属は設計部。")
        self.assertEqual(code, 0, err)
        self.assertIn("# 利用者のプロフィール", self.text())
        self.assertIn("- 所属は設計部。", self.text())

    def test_同じ行は足さない(self) -> None:
        self.write()
        code, out, _ = self.run_cli("add", "--section", "環境", "--text", "PC は Windows 11。")
        self.assertEqual(code, 0)
        self.assertIn("同じ行が、もうあります", out)
        self.assertEqual(self.text(), PROFILE)

    def test_パスワード_キー_連絡先は書かない(self) -> None:
        self.write()
        for text in ("パスワードは hunter2", "API キー: sk-abcdefghijklmnop1234", "メールは taro@example.com", "電話 090-1234-5678",
                     "token=Zm9vYmFyYmF6cXV4cXV1eHF1dXhxdXV4cXV1eA"):
            code, _, err = self.run_cli("add", "--section", "環境", "--text", text)
            self.assertEqual(code, 2, text)
            self.assertIn("書けない内容です", err)
        self.assertEqual(self.text(), PROFILE)
        code, _, err = self.run_cli("add", "--section", "よく使う場所", "--text", "資料は https://intranet.example.co.jp/sites/project-design-documents-archive/")
        self.assertEqual(code, 0, err)  # 長い URL やフォルダの名前は、キーと見なさない

    def test_上限を超えるなら書かない(self) -> None:
        self.write(PROFILE + "- " + "あ" * (cli.MAX_CHARS - len(PROFILE) - 10) + "\n")
        before = self.text()
        code, _, err = self.run_cli("add", "--section", "環境", "--text", "長い行" * 10)
        self.assertEqual(code, 2)
        self.assertIn("上限 2,000 文字を超えます", err)
        self.assertEqual(self.text(), before)


class ReplaceRemoveTests(Base):
    def test_直す_消す(self) -> None:
        self.write()
        code, out, _ = self.run_cli("replace", "--old", "Windows", "--text", "PC は Windows 11 (64bit)。")
        self.assertEqual(code, 0, out)
        self.assertIn("- PC は Windows 11 (64bit)。", self.text())
        self.assertIn("検査: OK", out)
        code, out, _ = self.run_cli("remove", "--old", "表を多め")
        self.assertEqual(code, 0, out)
        self.assertNotIn("表を多め", self.text())
        self.assertIn("検査: OK — 読み直し、消した行は無い", out)

    def test_語が複数の行に当たれば止める(self) -> None:
        self.write(PROFILE + "- 表は横長に。\n")
        code, _, err = self.run_cli("remove", "--old", "表")
        self.assertEqual(code, 2)
        self.assertIn("2 行あります", err)


class VerifyTests(Base):
    def test_書いた中身が違ったら_検査NG(self) -> None:
        self.write()
        with mock.patch.object(cli, "write_profile", lambda path, text: path.write_text(text[:30], encoding="utf-8")):
            code, out, _ = self.run_cli("add", "--section", "環境", "--text", "シェルは PowerShell。")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — ファイルの中身が、書いたものと違います", out)
        self.assertIn("足した行が見つかりません", out)


class CheckTests(Base):
    def test_点検(self) -> None:
        self.write(PROFILE + "- PC は Windows 11。\n- 所属: 【部署】\n")
        code, out, _ = self.run_cli("check")
        self.assertEqual(code, 0)
        self.assertIn("同じ", out)
        self.assertIn("雛形の【 】が残っています", out)

    def test_雛形は上限の内で_そのまま点検できる(self) -> None:
        self.assertLessEqual(len(cli.TEMPLATE.read_text(encoding="utf-8")), cli.MAX_CHARS)


if __name__ == "__main__":
    unittest.main()
