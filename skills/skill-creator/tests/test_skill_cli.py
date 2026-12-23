"""skill_cli のテスト。実行: python -m unittest discover -s skills/skill-creator/tests -v   (リポジトリのルートから)

先に「期待する動き」を書き、それに合わせて skill_cli.py を作った (テスト駆動)。
本物の opencode は使わない (trial は、tests/fake_opencode.py を --opencode で渡して試す)。
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
FAKE_OPENCODE = Path(__file__).resolve().parent / "fake_opencode.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import skill_cli as cli  # noqa: E402

GOOD_EVALS = {
    "skill_name": "demo",
    "scope": "local",
    "triggers": {
        "should": ["見積.xlsx の費用をまとめて", "先月の費用の合計を出して", "費用の集計表を作って"],
        "should_not": [
            {"prompt": "見積.xlsx を Markdown にして", "instead": "doc-convert"},
            {"prompt": "今日の予定は?", "instead": "outlook"},
            {"prompt": "この文を読みやすくして", "instead": "yomiyasu"},
        ],
    },
    "evals": [
        {"id": "sum", "prompt": "evals/files/cost.csv の費用をまとめて", "expected_output": "合計が出る",
         "expect": {"commands": ["run.bat sum"], "output_contains": ["合計"]}},
    ],
}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.work = Path(self._tmp.name).resolve() / "work"
        self.work.mkdir()
        self._cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, self._cwd)
        # 大元 (ハーネス) は、偽のフォルダにする (本物の ~/.config/opencode に書かない)
        self.harness = Path(self._tmp.name).resolve() / "harness"
        for sub in ("skills", "agents"):
            (self.harness / sub).mkdir(parents=True)
        (self.harness / "AGENTS.md").write_text("x", encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {"OPENCODE_HARNESS_DIR": str(self.harness)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        code = cli.main(list(argv), out)
        return code, out.getvalue()

    def fill(self, folder: Path, evals: dict | None = None) -> None:
        """雛形の書きかけを埋める (人やモデルが書いた後の状態にする)。"""
        path = folder / "SKILL.md"
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("description:"):
                line = "description: 見積の費用を集計する。「費用をまとめて」と頼まれたとき"
            lines.append(line.replace(cli.PLACEHOLDER, "(").replace("(:", "(例:"))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        data = dict(evals or GOOD_EVALS)
        data["skill_name"] = folder.name
        (folder / "evals" / "evals.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def make(self, front: str, body: str = "## 手順\n\n1. する\n", name: str = "demo", evals: dict | None | bool = True) -> Path:
        folder = self.work / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(f"---\n{front}\n---\n\n{body}", encoding="utf-8")
        if evals:
            (folder / "evals").mkdir(exist_ok=True)
            data = dict(GOOD_EVALS if evals is True else evals)
            data.setdefault("skill_name", name)
            (folder / "evals" / "evals.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return folder


class WhereTests(Base):
    def test_置き場所の候補を2つ出し_確認を求める(self) -> None:
        code, out = self.run_cli("where")
        self.assertEqual(code, 0, out)
        self.assertIn(str(self.work / ".opencode" / "skills"), out)
        self.assertIn(str(self.harness / "skills"), out)
        self.assertIn("ローカル", out)
        self.assertIn("大元", out)
        self.assertIn("ユーザーに確認", out)

    def test_Vaultのagents_skillsがあれば_そこをローカルにする(self) -> None:
        (self.work / ".agents" / "skills").mkdir(parents=True)
        _, out = self.run_cli("where")
        self.assertIn(str(self.work / ".agents" / "skills"), out)


class InitTests(Base):
    def test_置き場所を決めずには作らない(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_cli("init", "cost-report")
        self.assertFalse((self.work / ".opencode").exists())

    def test_ローカルは作業フォルダのopencode_skills_期待する動きを先に置く(self) -> None:
        code, out = self.run_cli("init", "cost-report", "--scope", "local")
        self.assertEqual(code, 0, out)
        folder = self.work / ".opencode" / "skills" / "cost-report"
        self.assertTrue((folder / "SKILL.md").is_file())
        evals = json.loads((folder / "evals" / "evals.json").read_text(encoding="utf-8"))
        self.assertEqual(evals["skill_name"], "cost-report")
        self.assertEqual(evals["scope"], "local")
        self.assertFalse((folder / "run.bat").exists())
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK — 読み直し、2 個のファイルが雛形どおりで、SKILL.md の name は cost-report"), out)

    def test_ローカルはVaultのagents_skillsがあればそこ(self) -> None:
        (self.work / ".agents" / "skills").mkdir(parents=True)
        code, out = self.run_cli("init", "cost-report", "--scope", "local")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.work / ".agents" / "skills" / "cost-report" / "SKILL.md").is_file())

    def test_大元はGitのハーネスのskillsへ(self) -> None:
        self.git_config('[core]\n\tbare = false\n[remote "origin"]\n\turl = https://example.com/h.git\n')
        code, out = self.run_cli("init", "cost-report", "--scope", "global")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.harness / "skills" / "cost-report" / "SKILL.md").is_file())
        self.assertIn("README", out)  # ハーネスの決まり: README の表と CHANGELOG に書く

    def git_config(self, text: str) -> None:
        (self.harness / ".git").mkdir()
        (self.harness / ".git" / "config").write_text(text, encoding="utf-8")

    def test_リモートの無いGitは_運ばれた写しとして扱う(self) -> None:
        """会社の PC では、ブリッジのアプリが写しに Git の管理を作る (リモートは無い)。直接置くと、次のパッチとぶつかる。"""
        self.git_config("[core]\n\tbare = false\n")
        code, out = self.run_cli("init", "cost-report", "--scope", "global")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.work / ".handoff" / "skill-global" / "cost-report" / "SKILL.md").is_file())
        self.assertFalse((self.harness / "skills" / "cost-report").exists())

    def test_大元が運ばれた写しなら_下書きの場所に置き_写し方を伝える(self) -> None:
        code, out = self.run_cli("init", "cost-report", "--scope", "global")
        self.assertEqual(code, 0, out)
        draft = self.work / ".handoff" / "skill-global" / "cost-report"
        self.assertTrue((draft / "SKILL.md").is_file())
        self.assertFalse((self.harness / "skills" / "cost-report").exists())
        self.assertIn("写し", out)

    def test_ハーネスのリポジトリの中では_ローカルは作れない(self) -> None:
        os.chdir(self.harness)
        code, out = self.run_cli("init", "cost-report", "--scope", "local")
        self.assertEqual(code, 1)
        self.assertIn("--scope global", out)

    def test_ハーネスのリポジトリの中の大元はskills(self) -> None:
        os.chdir(self.harness)
        code, out = self.run_cli("init", "cost-report", "--scope", "global")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.harness / "skills" / "cost-report" / "SKILL.md").is_file())

    def test_もう一方の置き場所に同じ名前があれば止まる(self) -> None:
        (self.harness / "skills" / "cost-report").mkdir()
        code, out = self.run_cli("init", "cost-report", "--scope", "local")
        self.assertEqual(code, 1)
        self.assertIn("同じ名前", out)
        self.assertFalse((self.work / ".opencode" / "skills" / "cost-report").exists())

    def test_雛形が途中で切れていたら_検査NG(self) -> None:
        def broken(path: Path, text: str, *, executable: bool = False) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text[:5], encoding="utf-8")
        with mock.patch.object(cli, "write_new", broken):
            code, out = self.run_cli("init", "cost-report", "--scope", "local", "--script")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — SKILL.md の中身が、雛形と違います", out)
        self.assertIn("SKILL.md の name が cost-report ではありません", out)
        if os.name != "nt":
            self.assertIn("run.sh に実行の権限がありません", out)

    def test_同名があれば上書きしない(self) -> None:
        self.run_cli("init", "cost-report", "--scope", "local")
        skill = self.work / ".opencode" / "skills" / "cost-report" / "SKILL.md"
        skill.write_text("人が書いた", encoding="utf-8")
        code, out = self.run_cli("init", "cost-report", "--scope", "local", "--script")
        self.assertEqual(code, 1)
        self.assertIn("すでにあります", out)
        self.assertEqual(skill.read_text(encoding="utf-8"), "人が書いた")

    def test_使えない名前は止まる(self) -> None:
        for name in ["Cost", "cost_report", "a-", "a--b", "見積"]:
            code, out = self.run_cli("init", name, "--scope", "local")
            self.assertEqual(code, 1, name)
            self.assertIn("使えません", out)
        self.assertFalse((self.work / ".opencode").exists())

    def test_OpenCodeの内蔵スキルと同じ名前は使えない(self) -> None:
        code, out = self.run_cli("init", "browser", "--scope", "local")
        self.assertEqual(code, 1)
        self.assertIn("OpenCode の内蔵スキルと同じ名前", out)
        code, out = self.run_cli("check", str(self.make("name: browser\ndescription: 例。「例」のとき", name="browser")))
        self.assertEqual(code, 1)
        self.assertIn("OpenCode の内蔵スキルと同じ名前", out)

    def test_scriptつきの雛形は_書き終えると点検とテストを通る(self) -> None:
        code, _ = self.run_cli("init", "cost-report", "--script", "--dir", "s")
        self.assertEqual(code, 0)
        folder = self.work / "s" / "cost-report"
        for rel in ["run.bat", "run.sh", "scripts/cost_report_cli.py", "tests/test_cost_report.py", "evals/evals.json"]:
            self.assertTrue((folder / rel).is_file(), rel)
        self.assertTrue((folder / "run.bat").read_bytes().isascii())
        self.assertIn('set "PYTHONUTF8=1"', (folder / "run.bat").read_text(encoding="ascii"))  # 日本語の Windows の既定は Shift-JIS で、出力が化ける
        self.assertIn("export PYTHONUTF8=1", (folder / "run.sh").read_text(encoding="ascii"))
        self.assertIn("sys.stderr", (folder / "scripts/cost_report_cli.py").read_text(encoding="utf-8"))  # 引数の誤りの文も UTF-8
        self.assertNotIn(b"\r\n", (folder / "run.sh").read_bytes())
        if os.name == "posix":
            self.assertTrue(os.access(folder / "run.sh", os.X_OK))
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)  # 書きかけのままでは、エラー
        self.assertIn("雛形", out)
        self.assertIn("evals/evals.json", out)
        self.fill(folder)
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("問題なし", out)
        code, out = self.run_cli("test", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("検査: OK", out)
        if os.name == "posix":
            result = subprocess.run([str(folder / "run.sh"), "hello", "a"], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)


class CheckTests(Base):
    def test_正しいスキルは問題なし(self) -> None:
        folder = self.make("name: demo\ndescription: 例を示す。「例を見せて」と頼まれたとき")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("問題なし", out)

    def test_名前と説明の誤り(self) -> None:
        cases = [
            ("description: 説明", "name がありません"),
            ("name: other\ndescription: 説明", "フォルダ名「demo」と違います"),
            ("name: Demo\ndescription: 説明", "使えません"),
            ("name: demo", "description がありません"),
            ("name: demo\ndescription: " + "あ" * 1100, "上限"),
        ]
        for front, expected in cases:
            code, out = self.run_cli("check", str(self.make(front)))
            self.assertEqual(code, 1, front)
            self.assertIn(expected, out, front)

    def test_長い説明_知らないキー_いつ使うかが無い説明は注意(self) -> None:
        folder = self.make("name: demo\ndescription: " + "あ" * 200 + "\nallowed-tools: x")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("注意: description が 200 文字", out)
        self.assertIn("allowed-tools", out)
        self.assertIn("いつ使うか", out)

    def test_frontmatterが無い_本文が無い(self) -> None:
        folder = self.work / "demo"
        folder.mkdir()
        (folder / "SKILL.md").write_text("# 見出しだけ\n", encoding="utf-8")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("frontmatter", out)
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 説明", body="")))
        self.assertIn("本文がありません", out)

    def test_本文の長さの上限は社内LLM向け(self) -> None:
        long_lines = "\n".join(f"{i}. する" for i in range(cli.BODY_LINES_MAX + 5))
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 例。「例」のとき", body=long_lines)))
        self.assertEqual(code, 1)
        self.assertIn(f"上限 {cli.BODY_LINES_MAX} 行", out)
        wide = "あ" * (cli.BODY_CHARS_MAX + 10)
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 例。「例」のとき", body=wide)))
        self.assertEqual(code, 1)
        self.assertIn(f"上限 {cli.BODY_CHARS_MAX:,} 文字", out)
        middle = "\n".join(f"{i}. する" for i in range(cli.BODY_LINES_SOFT + 5))
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 例。「例」のとき", body=middle)))
        self.assertEqual(code, 0, out)
        self.assertIn("references/", out)

    def test_期待する動きが無い_足りない_書きかけ(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき", evals=False)
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("evals/evals.json がありません", out)
        few = {**GOOD_EVALS, "triggers": {"should": ["a"], "should_not": []}, "evals": []}
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 例。「例」のとき", evals=few)))
        self.assertEqual(code, 1)
        self.assertIn("使われるべき依頼が 1 個", out)
        self.assertIn("使われてはいけない依頼が 0 個", out)
        self.assertIn("evals が 0 個", out)
        draft = {**GOOD_EVALS, "triggers": {**GOOD_EVALS["triggers"], "should": ["(ここに: 依頼)", "b", "c"]}}
        code, out = self.run_cli("check", str(self.make("name: demo\ndescription: 例。「例」のとき", evals=draft)))
        self.assertEqual(code, 1)
        self.assertIn("evals/evals.json に雛形", out)
        folder = self.make("name: demo\ndescription: 例。「例」のとき")
        (folder / "evals" / "evals.json").write_text("{壊れた", encoding="utf-8")
        code, out = self.run_cli("check", str(folder))
        self.assertIn("JSON として読めません", out)
        code, out = self.run_cli("check", str(folder), "--no-evals")
        self.assertEqual(code, 0, out)

    def test_スクリプトにはテストが要る(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき", body="実行は run.bat(Mac・Linux は run.sh)。\n")
        (folder / "scripts").mkdir()
        (folder / "scripts" / "a.py").write_text("print(1)\n", encoding="utf-8")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("tests/ にテストがありません", out)

    def test_社内へのHTTPはWindows認証の決まりを指す(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき")
        (folder / "scripts").mkdir()
        (folder / "tests").mkdir()
        (folder / "tests" / "test_a.py").write_text("", encoding="utf-8")
        (folder / "scripts" / "a.py").write_text("import requests\nrequests.get('http://intra')\n", encoding="utf-8")
        _, out = self.run_cli("check", str(folder))
        self.assertIn("Windows 認証", out)
        (folder / "scripts" / "a.py").write_text("from windows_http import open_session\n", encoding="utf-8")
        _, out = self.run_cli("check", str(folder))
        self.assertNotIn("Windows 認証", out)

    def test_参照は1段まで_長い参照には目次_要らないファイルは注意(self) -> None:
        body = "詳しくは `references/a.md` を読む。\n"
        folder = self.make("name: demo\ndescription: 例。「例」のとき", body=body)
        (folder / "references").mkdir()
        (folder / "references" / "a.md").write_text("続きは `references/b.md`\n" + "行\n" * 150, encoding="utf-8")
        (folder / "references" / "b.md").write_text("x", encoding="utf-8")
        (folder / "README.md").write_text("x", encoding="utf-8")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("1 段", out)
        self.assertIn("目次", out)
        self.assertIn("README.md", out)

    def test_本文が指すファイルが無い(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき", body="詳しくは `references/detail.md` を読む。`references/<名前>.md` は例。\n")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("references/detail.md がありません", out)
        self.assertNotIn("<名前>", out)
        (folder / "references").mkdir()
        (folder / "references" / "detail.md").write_text("x", encoding="utf-8")
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 0, out)

    def test_run_batとrun_shの誤り(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき", body="実行は run.bat。\n")
        (folder / "scripts").mkdir()
        (folder / "tests").mkdir()
        (folder / "tests" / "test_a.py").write_text("", encoding="utf-8")
        (folder / "scripts" / "a.py").write_text("print(1)\n", encoding="utf-8")
        (folder / "run.bat").write_text('@echo off\nrem 日本語\n"python" "%~dp0scripts\\a.py" %*\n', encoding="utf-8")
        (folder / "run.sh").write_bytes(b'#!/bin/sh\r\nexec python3 "$here/scripts/b.py" "$@"\r\n')
        code, out = self.run_cli("check", str(folder))
        self.assertEqual(code, 1)
        for expected in ["run.bat に ASCII 以外", "CRLF", "scripts/b.py がありません", "違うスクリプト", "run.sh の案内がありません", "run.bat に PYTHONUTF8=1 がありません"]:
            self.assertIn(expected, out)
        if os.name == "posix":
            self.assertIn("実行権限", out)

    def test_ローカルのスキルが大元と同じ名前なら注意(self) -> None:
        (self.harness / "skills" / "demo").mkdir()
        local = self.work / ".opencode" / "skills"
        local.mkdir(parents=True)
        folder = self.make("name: demo\ndescription: 例。「例」のとき", name=".opencode/skills/demo")
        code, out = self.run_cli("check", str(folder))
        self.assertIn("大元のスキルと同じ名前", out)

    def test_フォルダやSKILL_mdが無い(self) -> None:
        code, out = self.run_cli("check", str(self.work / "nothing"))
        self.assertEqual(code, 1)
        self.assertIn("フォルダがありません", out)
        (self.work / "empty").mkdir()
        code, out = self.run_cli("check", str(self.work / "empty"))
        self.assertIn("SKILL.md がありません", out)


class TestCommandTests(Base):
    def test_単体テストが落ちたら_検査NG(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき", body="実行は run.bat(Mac・Linux は run.sh)。\n")
        (folder / "tests").mkdir()
        (folder / "tests" / "test_x.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n", encoding="utf-8")
        code, out = self.run_cli("test", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("検査: NG", out)
        self.assertIn("単体テスト", out)

    def test_前からあるスキルは_evalsを見ずに試せる(self) -> None:
        """evals を付ける前に作ったスキルに注意点・検査を足したとき、evals が無いことを NG にしない。"""
        folder = self.make("name: demo\ndescription: 例。「例」のとき", evals=False)
        self.assertEqual(self.run_cli("test", str(folder))[0], 1)
        code, out = self.run_cli("test", str(folder), "--no-evals")
        self.assertEqual(code, 0, out)
        self.assertIn("検査: OK", out)

    def test_スクリプトの無いスキルは点検だけで_OK(self) -> None:
        folder = self.make("name: demo\ndescription: 例。「例」のとき")
        code, out = self.run_cli("test", str(folder))
        self.assertEqual(code, 0, out)
        self.assertIn("検査: OK", out)


class ParseTests(unittest.TestCase):
    def test_opencodeのjsonの行から_読み込んだスキルとコマンドと答え(self) -> None:
        # v2.2.6 の `opencode run --format json` の実際の行の形 (2026-12 の試験の記録から)
        lines = [
            '{"type":"step_start","timestamp":1,"sessionID":"s"}',
            '{"type":"text","timestamp":2,"sessionID":"s","part":{"type":"text","text":"スキルを読みます"}}',
            '{"type":"tool_use","timestamp":3,"sessionID":"s","part":{"type":"tool","tool":"skill","state":{"status":"completed","input":{"id":"llm-wiki"},"output":"..."}}}',
            '{"type":"tool_use","timestamp":4,"sessionID":"s","part":{"type":"tool","tool":"shell","state":{"status":"completed","input":{"command":"skills\\\\llm-wiki\\\\run.bat show"}}}}',
            "壊れた行",
            '{"type":"error","timestamp":5,"sessionID":"s","error":{"type":"provider.no-route","message":"Model unavailable: x"}}',
        ]
        run = cli.parse_events("\n".join(lines))
        self.assertEqual(run.skills, ["llm-wiki"])
        self.assertIn("run.bat show", run.commands[0])
        self.assertIn("スキルを読みます", run.text)
        self.assertEqual(run.errors, ["Model unavailable: x"])


class TrialTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.folder = self.make("name: demo\ndescription: 費用を集計する。「費用をまとめて」と頼まれたとき")
        (self.folder / "evals" / "files").mkdir()
        (self.folder / "evals" / "files" / "cost.csv").write_text("a,100\n", encoding="utf-8")
        self.log = Path(self._tmp.name) / "fake.log"
        patcher = mock.patch.dict(os.environ, {"FAKE_OPENCODE_LOG": str(self.log), "FAKE_OPENCODE_SKILL": "demo", "FAKE_OPENCODE_WORD": "費用"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def trial(self, *extra: str) -> tuple[int, str]:
        return self.run_cli("trial", str(self.folder), "--opencode", str(FAKE_OPENCODE), *extra)

    def calls(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def test_使われるべき依頼と_使われてはいけない依頼を数える(self) -> None:
        code, out = self.trial("--only", "triggers")
        self.assertEqual(code, 0, out)
        self.assertIn("使われるべき依頼: 3/3", out)
        self.assertIn("使われてはいけない依頼: 3/3", out)
        self.assertIn("検査: OK", out)
        calls = self.calls()
        self.assertEqual(len(calls), 6)
        for call in calls:
            self.assertEqual(call["argv"][:3], ["run", "--format", "json"])
            self.assertTrue(call["stdin_empty"], "標準入力を渡さない (渡すと依頼に足される)")
            # 試しは、本物の作業フォルダではなく、写しのフォルダで動かす
            self.assertNotEqual(Path(call["cwd"]).resolve(), self.work)
            self.assertTrue(call["skill_copied"], "試しのフォルダの .opencode/skills/ にスキルを写す")
            # opencode v2.2.6 は、作業フォルダを PWD の環境変数で決める (2026-12-10 に本物で確かめた)。PWD も写しに向ける
            self.assertEqual(Path(call["pwd"]).resolve(), Path(call["cwd"]).resolve())
        results = sorted((self.work / ".handoff" / "skill_demo" / "trial").glob("*/result.json"))
        self.assertEqual(len(results), 1)
        saved = json.loads(results[0].read_text(encoding="utf-8"))
        self.assertTrue(saved["passed"])

    def test_使われなかった依頼と_使われてしまった依頼を名指しする(self) -> None:
        evals = json.loads((self.folder / "evals" / "evals.json").read_text(encoding="utf-8"))
        evals["triggers"]["should"][2] = "集計表を作って"  # 偽の opencode は「費用」が無いと使わない
        evals["triggers"]["should_not"][0]["prompt"] = "費用の資料を Markdown にして"
        (self.folder / "evals" / "evals.json").write_text(json.dumps(evals, ensure_ascii=False), encoding="utf-8")
        code, out = self.trial("--only", "triggers")
        self.assertEqual(code, 1)
        self.assertIn("NG 使われるべき: 集計表を作って", out)
        self.assertIn("NG 使われてはいけない: 費用の資料を Markdown にして", out)
        self.assertIn("description", out)
        self.assertIn("検査: NG", out)

    def test_evalsはコマンドと答えを確かめ_ファイルを写す(self) -> None:
        code, out = self.trial("--only", "evals")
        self.assertEqual(code, 0, out)
        self.assertIn("evals: 1/1", out)
        call = self.calls()[0]
        self.assertTrue(call["files"], "evals/files のファイルを試しのフォルダに写す")
        with mock.patch.dict(os.environ, {"FAKE_OPENCODE_COMMAND": "run.bat other"}):
            code, out = self.trial("--only", "evals")
        self.assertEqual(code, 1)
        self.assertIn("run.bat sum", out)

    def test_モデルとエージェントと回数を渡す(self) -> None:
        code, out = self.trial("--only", "triggers", "-m", "company/gpt", "--agent", "build", "--repeat", "2")
        self.assertEqual(code, 0, out)
        calls = self.calls()
        self.assertEqual(len(calls), 12)
        self.assertIn("-m", calls[0]["argv"])
        self.assertIn("company/gpt", calls[0]["argv"])
        self.assertIn("build", calls[0]["argv"])

    def test_モデルのエラーは_使われなかったと数えず_エラーで止める(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_OPENCODE_ERROR": "Model unavailable: company/gpt"}):
            code, out = self.trial("--only", "triggers")
        self.assertEqual(code, 1)
        self.assertIn("Model unavailable", out)
        self.assertIn("検査: NG", out)
        self.assertEqual(len(self.calls()), 1, "エラーが出たら、残りを動かさずに止める")

    def test_時間切れは打ち切る(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_OPENCODE_SLEEP": "5"}):
            code, out = self.trial("--only", "triggers", "--timeout", "1")
        self.assertEqual(code, 1)
        self.assertIn("時間切れ", out)

    def test_opencodeが無ければ止まる(self) -> None:
        code, out = self.run_cli("trial", str(self.folder), "--opencode", str(self.work / "none.exe"))
        self.assertEqual(code, 1)
        self.assertIn("opencode が見つかりません", out)


class SelfTests(unittest.TestCase):
    def test_このスキル自身が点検を通る(self) -> None:
        errors, _ = cli.check_folder(SKILL_DIR)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
