"""agent_check のテスト。実行: python -m unittest discover -s skills/create-subagent/tests -v   (リポジトリのルートから)"""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import agent_check as cli  # noqa: E402

BLOCK = (SKILL_DIR / "handoff-block.md").read_text(encoding="utf-8")
GOOD = """---
description: 図面のフォルダを調べて、版の違いを返す
mode: subagent
steps: 20
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: edit
    resource: ".handoff/**"
    effect: allow
  - action: shell
    resource: "*"
    effect: deny
  - action: shell
    resource: "git status *"
    effect: allow
---

あなたは、図面の版を調べる担当です。

## 手順

1. 依頼のフォルダを読む。
2. 版の違いを返す。

## 守ること

- 書き換えない。

""" + BLOCK


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "work" / ".opencode" / "agents"
        self.folder.mkdir(parents=True)

    def check(self, text: str, name: str = "drawing-diff.md") -> tuple[int, str]:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["check", str(path)], stdout=out, stderr=err)
        return code, out.getvalue() + err.getvalue()

    def test_決まりどおりなら_検査OK(self) -> None:
        code, out = self.check(GOOD)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK"))

    def test_誤りを1つずつ見つける(self) -> None:
        cases = {
            "steps (繰り返しの上限) がありません": GOOD.replace("steps: 20\n", ""),
            "steps は 1〜60": GOOD.replace("steps: 20", "steps: 200"),
            "mode: subagent がありません": GOOD.replace("mode: subagent", "mode: primary"),
            "bash: は V1 の旧名": GOOD.replace("permissions:", "bash:\n  \"*\": deny\npermissions:"),
            "許可 (.handoff/**) より後ろにあり": GOOD.replace('''  - action: edit
    resource: "*"
    effect: deny
  - action: edit
    resource: ".handoff/**"
    effect: allow''', '''  - action: edit
    resource: ".handoff/**"
    effect: allow
  - action: edit
    resource: "*"
    effect: deny'''),
            "edit をすべて許可しています": GOOD.replace('resource: "*"\n    effect: deny\n  - action: edit', 'resource: "*"\n    effect: allow\n  - action: edit', 1),
            "返し方の約束": GOOD.replace("確信度: 高/中/低", "確信度: 高/低"),
            "「守ること」の節がありません": GOOD.replace("## 守ること", "## 注意"),
        }
        for expected, text in cases.items():
            code, out = self.check(text)
            self.assertEqual(code, cli.VERIFY_FAILED, expected)
            self.assertIn(expected, out)

    def test_名前と置き場所(self) -> None:
        code, out = self.check(GOOD, name="DrawingDiff.md")
        self.assertIn("ファイル名は 英小文字とハイフン.md", out)
        shared = self.folder.parent.parent / ".config" / "opencode" / "agents"
        shared.mkdir(parents=True)
        path = shared / "x.md"
        path.write_text(GOOD, encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(cli.main(["check", str(path)], stdout=out, stderr=io.StringIO()), cli.VERIFY_FAILED)
        self.assertIn("共通の設定のフォルダ", out.getvalue())

    def test_OpenCodeの内蔵の名前は使えない(self) -> None:
        """1.21.5: 子 `browser` が内蔵スキル `browser` と取り違えられた。内蔵のエージェントとも、名前を重ねない。"""
        for name in ("browser", "explore", "general", "build", "plan"):
            code, out = self.check(GOOD, name=f"{name}.md")
            self.assertEqual(code, cli.VERIFY_FAILED, name)
            self.assertIn("OpenCode の内蔵と同じ名前", out)

    def test_ハーネスのエージェントは全部通る(self) -> None:
        for path in sorted((SKILL_DIR.parent.parent / "agents").glob("*.md")):
            out = io.StringIO()
            self.assertEqual(cli.main(["check", str(path)], stdout=out, stderr=io.StringIO()), 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
