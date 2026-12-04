"""obsidian_tidy のテスト。本物の Obsidian は使わず、obsidian コマンドの偽物 (subprocess.run の差し替え) で確かめる。

実行: python -m unittest discover -s skills/obsidian-cli/tests -v   (リポジトリのルートから)
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import obsidian_tidy as cli  # noqa: E402


class FakeObsidian:
    """obsidian コマンドの偽物。Vault のファイルを実際に動かし、出力は本物と同じ形 (Moved: 元 -> 先)。"""

    def __init__(self, vault: Path) -> None:
        self.vault = vault
        self.unresolved = 3
        self.calls: list[list[str]] = []
        self.copy_instead = False      # 動かしたと答えるが、元に残る (検査の試験)
        self.break_links = 0           # 動かすと、切れたリンクが増える (検査の試験)
        self.not_found_once = False    # まだ開いていない Vault の最初のコマンド

    def find(self, args: dict[str, str]) -> Path | None:
        if "path" in args:
            return self.vault / args["path"]
        hits = [p for p in self.vault.rglob("*.md") if p.stem == args["file"]]
        return hits[0] if len(hits) == 1 else None

    def __call__(self, argv: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append(argv[1:])
        command, args = argv[1], dict(a.split("=", 1) for a in argv[2:] if "=" in a)
        if self.not_found_once:
            self.not_found_once = False
            return self.done(f'Error: Command "{command}" not found')
        if command == "unresolved":
            return self.done(str(self.unresolved))
        if command == "file":
            return self.done(f"path\t{args['path']}" if (self.vault / args["path"]).exists() else f'Error: File "{args["path"]}" not found.')
        source = self.find(args)
        if source is None or not source.exists():
            return self.done(f'Error: File "{args.get("file") or args.get("path")}" not found.')
        if command == "move":
            target = self.vault / args["to"]
            target = target / source.name if target.suffix == "" else target
        else:
            target = source.with_name(args["name"] + ("" if args["name"].endswith(source.suffix) else source.suffix))
        if not target.parent.is_dir():
            return self.done("Error: Destination folder not found.")
        (shutil.copy2 if self.copy_instead else shutil.move)(source, target)
        self.unresolved += self.break_links
        old, new = source.relative_to(self.vault).as_posix(), target.relative_to(self.vault).as_posix()
        return self.done(f"{'Moved' if command == 'move' else 'Renamed'}: {old} -> {new}")

    @staticmethod
    def done(text: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], 0, stdout=text + "\n", stderr="")


class TidyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name).resolve() / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        (self.vault / ".obsidian" / "app.json").write_text(json.dumps({"alwaysUpdateLinks": True}), encoding="utf-8")
        (self.vault / "01_data").mkdir()
        (self.vault / "01_data" / "見積の件.md").write_text("本文", encoding="utf-8")
        self.fake = FakeObsidian(self.vault)
        for patcher in (mock.patch.object(cli.subprocess, "run", self.fake), mock.patch.object(cli.shutil, "which", lambda name: "/usr/bin/obsidian")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.vault)
        return code, out.getvalue() + err.getvalue()

    def test_移動先のフォルダを作って動かし_検査OK(self) -> None:
        code, out = self.run_cli("move", "--file", "見積の件", "--to", "01_data/案件A")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.vault / "01_data/案件A/見積の件.md").exists())
        self.assertIn("移動: 01_data/見積の件.md → 01_data/案件A/見積の件.md", out)
        self.assertIn("切れたリンクの数: 3 → 3", out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK"))

    def test_名前の変更と_最初のnot_foundは1回だけやり直す(self) -> None:
        self.fake.not_found_once = True
        code, out = self.run_cli("rename", "--path", "01_data/見積の件.md", "--name", "見積_足場")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.vault / "01_data/見積_足場.md").exists())

    def test_リンクの自動更新がオフなら_動かさない(self) -> None:
        (self.vault / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")
        code, out = self.run_cli("move", "--file", "見積の件", "--to", "02")
        self.assertEqual(code, 2)
        self.assertIn("何も動かしていません", out)
        self.assertTrue((self.vault / "01_data/見積の件.md").exists())
        self.assertFalse(any(c[0] == "move" for c in self.fake.calls))

    def test_切れたリンクが増えたら_検査NG(self) -> None:
        self.fake.break_links = 2
        code, out = self.run_cli("move", "--file", "見積の件", "--to", "02")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — 切れたリンクが 2 個増えています", out)

    def test_元の場所に残ったら_検査NG(self) -> None:
        self.fake.copy_instead = True
        code, out = self.run_cli("move", "--file", "見積の件", "--to", "02")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("元の場所 01_data/見積の件.md に残っています", out)

    def test_無い名前は止める(self) -> None:
        code, out = self.run_cli("move", "--file", "無いノート", "--to", "02")
        self.assertEqual(code, 2)
        self.assertIn("動かせませんでした: Error: File", out)

    def test_消すコマンドは無い(self) -> None:
        source = (SKILL_DIR / "scripts" / "obsidian_tidy.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r'"delete"|\bdelete\b\s*[,)]|unlink\(|rmtree')


if __name__ == "__main__":
    unittest.main()
