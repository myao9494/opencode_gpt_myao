"""feedback_rules_cli のテスト。実行: python -m unittest discover -s skills/feedback-rules/tests -v
一時フォルダの中の SKILL.md だけを書き換える。"""
from __future__ import annotations

import datetime as dt
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import feedback_rules_cli as cli  # noqa: E402

NOW = dt.datetime(2026, 12, 13, 9, 5, 3)
SKILL = """---
name: report-writer
description: 週報を書く。「週報を書いて」と頼まれたときに使う
---

## 前提

- 週報は `.handoff/週報.md` に書く。

## 手順

1. 週報を書く。

## うまくいかないとき

- 作業が見つからなければ、聞く。
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.skill = self.root / "skills" / "report-writer"
        self.write("skills/report-writer/SKILL.md", SKILL)

    def write(self, rel: str, text: str, newline: str = "\n") -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.replace("\n", newline).encode("utf-8"))
        return p

    def text(self) -> str:
        return (self.skill / "SKILL.md").read_bytes().decode("utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.root, now=NOW)
        return code, out.getvalue(), err.getvalue()


class AddTests(Base):
    def test_節を作って足し_写しを取る(self) -> None:
        code, out, _ = self.run_cli("add", "skills/report-writer", "金額には、いつ時点かを同じ文に書く。", "--source", "週報")
        self.assertEqual(code, 0, out)
        self.assertIn("検査: OK", out)
        text = self.text()
        self.assertLess(text.index("## 指摘から足した注意点"), text.index("## うまくいかないとき"))
        self.assertIn("- 金額には、いつ時点かを同じ文に書く。(2026-12-13、週報の指摘から)\n", text)
        backup = self.root / ".handoff/feedback-rules/backup/20261213-090503/report-writer/SKILL.md"
        self.assertEqual(backup.read_text(encoding="utf-8"), SKILL)

    def test_同じ注意点は足さない_2つ目は同じ節に足す(self) -> None:
        self.run_cli("add", "skills/report-writer/SKILL.md", "金額には、いつ時点かを同じ文に書く。")
        code, out, _ = self.run_cli("add", "skills/report-writer", "金額には いつ時点かを同じ文に書く")
        self.assertEqual(code, 0)
        self.assertIn("もうあります", out)
        self.run_cli("add", "skills/report-writer", "表の中で別名のリンクを使わない。")
        text = self.text()
        self.assertEqual(text.count("## 指摘から足した注意点"), 1)
        self.assertEqual(text.count("\n- "), 4)  # 前提 1 + 注意点 2 + うまくいかないとき 1

    def test_節が無ければ最後に作る_見出しを変えられる(self) -> None:
        self.write("skills/report-writer/SKILL.md", "---\nname: report-writer\ndescription: x\n---\n\n## 手順\n\n1. 書く。\n")
        code, _, _ = self.run_cli("add", "skills/report-writer", "結論を先に書く。", "--heading", "## 書き方の注意")
        self.assertEqual(code, 0)
        self.assertTrue(self.text().endswith("## 書き方の注意\n\n- 結論を先に書く。(2026-12-13 の指摘から)\n"))

    def test_CRLFを保つ(self) -> None:
        self.write("skills/report-writer/SKILL.md", SKILL, newline="\r\n")
        code, _, _ = self.run_cli("add", "skills/report-writer", "結論を先に書く。")
        self.assertEqual(code, 0)
        raw = (self.skill / "SKILL.md").read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

    def test_上限を超えるなら書かない(self) -> None:
        long_body = SKILL + "".join(f"- 行 {i}\n" for i in range(200))
        self.write("skills/report-writer/SKILL.md", long_body)
        code, _, err = self.run_cli("add", "skills/report-writer", "結論を先に書く。")
        self.assertEqual(code, 2)
        self.assertIn("references/", err)
        self.assertEqual(self.text(), long_body)

    def test_断るもの(self) -> None:
        cases = [
            (("add", "skills/report-writer", "- 印から始まる"), "1 文"),
            (("add", "skills/report-writer", "1 行目\n2 行目"), "1 文"),
            (("add", "skills/無い", "文。"), "SKILL.md がありません"),
        ]
        for argv, message in cases:
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(message, err)
        self.write("skills/bad/SKILL.md", "名前の無い手順書\n")
        code, _, err = self.run_cli("add", "skills/bad", "文。")
        self.assertEqual(code, 2)
        self.assertIn("name", err)

    def test_運ばれたハーネスの写しには書かない(self) -> None:
        self.write("sample_opencode.json", "{}")
        self.write("AGENTS.md", "共通ルール")
        code, _, err = self.run_cli("add", "skills/report-writer", "結論を先に書く。")
        self.assertEqual(code, 2)
        self.assertIn("運ばれた写し", err)
        self.assertEqual(self.text(), SKILL)
        self.write(".git/config", "[core]\n\tbare = false\n")  # 会社の PC で、ブリッジのアプリが作った Git の管理 (リモートが無い)
        code, _, err = self.run_cli("add", "skills/report-writer", "結論を先に書く。")
        self.assertEqual(code, 2)
        self.assertIn("運ばれた写し", err)
        self.write(".git/config", '[core]\n\tbare = false\n[remote "origin"]\n\turl = https://example.com/h.git\n')  # 開発用のリポジトリなら書ける
        self.assertEqual(self.run_cli("add", "skills/report-writer", "結論を先に書く。")[0], 0)

    def test_SKILL_md以外の手順書のmdも渡せる(self) -> None:
        self.write("見本/report-writer.md", SKILL)
        code, out, _ = self.run_cli("add", "見本/report-writer.md", "結論を先に書く。")
        self.assertEqual(code, 0, out)
        self.assertIn("- 結論を先に書く。", (self.root / "見本/report-writer.md").read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("add", "見本/無い.md", "文。")[0], 2)


class ShowTests(Base):
    def test_注意点と大きさと検査の候補(self) -> None:
        self.write("skills/report-writer/scripts/report_cli.py", "sub.add_parser(\"check\")\n")
        self.write("skills/report-writer/tests/test_report.py", "def test_a(): pass\n")
        self.run_cli("add", "skills/report-writer", "結論を先に書く。")
        code, out, _ = self.run_cli("show", "skills/report-writer")
        self.assertEqual(code, 0)
        self.assertIn("スキル: report-writer", out)
        self.assertRegex(out, r"本文: \d+ 行・\d+ 文字 \(上限 200 行・8,000 文字\)")
        self.assertIn("注意点 (1 件)", out)
        self.assertIn("- 結論を先に書く。(2026-12-13 の指摘から)", out)
        self.assertIn("scripts/report_cli.py (check がある)", out)
        self.assertIn("tests/test_report.py", out)

    def test_検査が無ければそう書く(self) -> None:
        code, out, _ = self.run_cli("show", "skills/report-writer")
        self.assertEqual(code, 0)
        self.assertIn("注意点 (0 件)", out)
        self.assertIn("検査のスクリプト: 無し", out)


if __name__ == "__main__":
    unittest.main()
