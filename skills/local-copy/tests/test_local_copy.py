"""local-copy のテスト。実行: python -m unittest discover -s <スキルのフォルダ>/tests -v

作業フォルダの外 (ネットワークドライブなど) のファイルを、作業フォルダの .handoff/local-copy/ に写し、
元の場所を控えることを確かめる。元のファイルは変えない。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import local_copy_cli as cli  # noqa: E402


class LocalCopyTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.share = self.tmp / "共有 ドライブ" / "設計"
        (self.share / "図面").mkdir(parents=True)
        (self.share / "仕様書.txt").write_text("配管の仕様", encoding="utf-8")
        (self.share / "図面" / "一覧.csv").write_text("品名,数量\nバルブ,3\n", encoding="utf-8")
        (self.share / "図面" / ".env").write_text("KEY=x", encoding="utf-8")
        (self.share / "図面" / "~$一覧.xlsx").write_text("lock", encoding="utf-8")
        (self.share / ".git").mkdir()
        (self.share / ".git" / "config").write_text("x", encoding="utf-8")
        previous = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, previous)

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(args))
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def copies(self) -> Path:
        return self.work / ".handoff" / "local-copy"


class CopyTests(LocalCopyTestCase):
    def test_ファイルを写し_元の場所を控える(self) -> None:
        source = self.share / "仕様書.txt"
        before = source.stat().st_mtime_ns
        code, out, err = self.run_cli("copy", str(source), "--name", "仕様")
        self.assertEqual(code, 0, err)
        copied = self.copies() / "仕様" / "仕様書.txt"
        self.assertEqual(copied.read_text(encoding="utf-8"), "配管の仕様")
        self.assertEqual(source.stat().st_mtime_ns, before, "元のファイルは変えない")
        sources = json.loads((self.copies() / "仕様" / "_sources.json").read_text(encoding="utf-8"))
        self.assertEqual(sources["files"][0]["source"], str(source))
        self.assertEqual(sources["files"][0]["copy"], "仕様書.txt")
        self.assertIn(str(source), out)
        self.assertIn(".handoff", out)
        self.assertIn("元の場所", out)

    def test_フォルダは中身ごと写し_認証情報と一時ファイルと_gitは写さない(self) -> None:
        code, out, err = self.run_cli("copy", str(self.share), "--name", "設計")
        self.assertEqual(code, 0, err)
        root = self.copies() / "設計" / "設計"
        self.assertTrue((root / "仕様書.txt").is_file())
        self.assertTrue((root / "図面" / "一覧.csv").is_file())
        self.assertFalse((root / "図面" / ".env").exists())
        self.assertFalse((root / "図面" / "~$一覧.xlsx").exists())
        self.assertFalse((root / ".git").exists())
        self.assertIn("写さなかった: 3", out)
        self.assertIn("2 個", out)

    def test_同じ名前は番号を付けて分ける(self) -> None:
        other = self.tmp / "別" / "仕様書.txt"
        other.parent.mkdir()
        other.write_text("別の仕様", encoding="utf-8")
        code, _, _ = self.run_cli("copy", str(self.share / "仕様書.txt"), str(other), "--name", "x")
        self.assertEqual(code, 0)
        self.assertEqual((self.copies() / "x" / "仕様書 (2).txt").read_text(encoding="utf-8"), "別の仕様")

    def test_前の写しは上書きせず_別のフォルダにする(self) -> None:
        self.run_cli("copy", str(self.share / "仕様書.txt"), "--name", "x")
        (self.share / "仕様書.txt").write_text("新しい仕様", encoding="utf-8")
        code, out, _ = self.run_cli("copy", str(self.share / "仕様書.txt"), "--name", "x")
        self.assertEqual(code, 0)
        self.assertEqual((self.copies() / "x" / "仕様書.txt").read_text(encoding="utf-8"), "配管の仕様")
        self.assertEqual((self.copies() / "x_2" / "仕様書.txt").read_text(encoding="utf-8"), "新しい仕様")

    def test_名前が無ければ日時のフォルダにする(self) -> None:
        code, out, _ = self.run_cli("copy", str(self.share / "仕様書.txt"))
        self.assertEqual(code, 0)
        folders = [p for p in self.copies().iterdir() if p.is_dir()]
        self.assertEqual(len(folders), 1)
        self.assertRegex(folders[0].name, r"^\d{8}-\d{6}$")

    def test_多すぎるときは何も写さずに止める(self) -> None:
        code, _, err = self.run_cli("copy", str(self.share), "--name", "多い", "--max-files", "1")
        self.assertEqual(code, 2)
        self.assertIn("--max-files", err)
        self.assertFalse((self.copies() / "多い").exists())

    def test_大きすぎるときは何も写さずに止める(self) -> None:
        (self.share / "大きい.bin").write_bytes(b"0" * 2_000_000)
        code, _, err = self.run_cli("copy", str(self.share), "--name", "大", "--max-mb", "1")
        self.assertEqual(code, 2)
        self.assertIn("--max-mb", err)
        self.assertFalse((self.copies() / "大").exists())

    def test_無い場所はエラー(self) -> None:
        code, _, err = self.run_cli("copy", str(self.share / "無い.txt"))
        self.assertEqual(code, 2)
        self.assertIn("見つかりません", err)

    def fail_copy(self, *names: str):  # type: ignore[no-untyped-def]
        """names のファイルだけ写せない (ほかのアプリが使用中・権限が無い) ことにする。"""
        original = shutil.copy2

        def copy2(src, dst, **kwargs):  # type: ignore[no-untyped-def]
            if Path(src).name in names:
                raise PermissionError(13, "使用中です", str(src))
            return original(src, dst, **kwargs)

        return mock.patch.object(cli.shutil, "copy2", copy2)

    def test_写せないファイルがあっても_残りを写して知らせる(self) -> None:
        with self.fail_copy("一覧.csv"):
            code, out, err = self.run_cli("copy", str(self.share), "--name", "設計")
        self.assertEqual(code, 4, err)
        self.assertTrue((self.copies() / "設計" / "設計" / "仕様書.txt").exists())
        self.assertIn("写せなかったもの: 1 個", out)
        self.assertIn(str(self.share / "図面" / "一覧.csv"), out)
        self.assertIn("使用中です", out)
        data = json.loads((self.copies() / "設計" / "_sources.json").read_text(encoding="utf-8"))
        self.assertEqual([f["copy"] for f in data["files"]], ["設計/仕様書.txt"])  # 控えには、写せたものだけを書く

    def test_1つも写せなければエラーにして_空のフォルダを残さない(self) -> None:
        with self.fail_copy("仕様書.txt"):
            code, _, err = self.run_cli("copy", str(self.share / "仕様書.txt"), "--name", "仕様")
        self.assertEqual(code, 2)
        self.assertIn("1 つも写せませんでした", err)
        self.assertIn("使用中です", err)
        self.assertFalse((self.copies() / "仕様").exists())

    def test_認証情報らしいファイルは指定されても写さない(self) -> None:
        code, _, err = self.run_cli("copy", str(self.share / "図面" / ".env"))
        self.assertEqual(code, 2)
        self.assertIn("写しません", err)

    def test_名前に区切りや親の指定は使えない(self) -> None:
        code, _, err = self.run_cli("copy", str(self.share / "仕様書.txt"), "--name", "../外")
        self.assertEqual(code, 2)
        self.assertFalse((self.work / ".handoff" / "外").exists())


class WhereTests(LocalCopyTestCase):
    def test_写しのパスから元の場所を引く(self) -> None:
        self.run_cli("copy", str(self.share), "--name", "設計")
        code, out, _ = self.run_cli("where", r".handoff\local-copy\設計\設計\図面\一覧.csv")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str(self.share / "図面" / "一覧.csv"))

    def test_写しでないものはエラー(self) -> None:
        code, _, err = self.run_cli("where", "README.md")
        self.assertEqual(code, 2)

    def test_写しの一覧(self) -> None:
        self.run_cli("copy", str(self.share / "仕様書.txt"), "--name", "仕様")
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("仕様", out)
        self.assertIn(str(self.share / "仕様書.txt"), out)


if __name__ == "__main__":
    unittest.main()
