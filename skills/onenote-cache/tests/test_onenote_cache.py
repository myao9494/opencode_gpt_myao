"""onenote-cache のテスト。実行: python -m unittest discover -s <スキルのフォルダ>/tests -v

OneNote は使わない。書き出しの結果 (hierarchy.xml・pages/*.xml・exported.tsv・result.json) を見本で作り、
同期 (差分更新)・検索・本文の出力・状態の確認を確かめる。32bit PowerShell の書き出しは、
OneNote の無い PC で「分かる文で止まる」ことだけを確かめる (OneNote のある会社の PC では未検証)。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))

import onenote_cache_cli as cli  # noqa: E402

NS = "http://schemas.microsoft.com/office/onenote/2013/onenote"


def page_xml(title: str, outlines: str = "", extra: str = "") -> str:
    return (f'<?xml version="1.0"?><one:Page xmlns:one="{NS}" name="{title}">'
            f'<one:Title><one:OE><one:T><![CDATA[{title}]]></one:T></one:OE></one:Title>{outlines}{extra}</one:Page>')


def outline(*oes: str) -> str:
    return "<one:Outline><one:OEChildren>" + "".join(oes) + "</one:OEChildren></one:Outline>"


def oe(text: str, children: str = "", bullet: bool = False) -> str:
    lst = "<one:List><one:Bullet bullet=\"2\" fontSize=\"11.0\" /></one:List>" if bullet else ""
    kids = f"<one:OEChildren>{children}</one:OEChildren>" if children else ""
    return f"<one:OE>{lst}<one:T><![CDATA[{text}]]></one:T>{kids}</one:OE>"


IMAGE = '<one:Image format="png"><one:Size width="10" height="10" /></one:Image>'
IMAGE_OCR = '<one:Image format="png"><one:OCRData lang="ja-JP"><one:OCRText><![CDATA[ホワイトボードの 工程表]]></one:OCRText></one:OCRData></one:Image>'


class Notebook:
    """書き出しの結果 (32bit PowerShell の onenote_export.ps1 が作るもの) を、見本で作る。"""

    def __init__(self) -> None:
        # page_id -> (notebook, section_path, title, last_modified, xml)
        self.pages: dict[str, tuple[str, str, str, str, str]] = {}
        self.missing_notebooks: set[str] = set()
        self.fail_ids: set[str] = set()
        self.result: dict | None = None
        self.received_known: dict[str, str] = {}
        self.received_full = False
        self.links: dict[str, str] = {}

    def put(self, page_id: str, notebook: str, section: str, title: str, modified: str, xml: str) -> None:
        self.pages[page_id] = (notebook, section, title, modified, xml)

    def hierarchy(self) -> str:
        books: dict[str, dict[str, list[str]]] = {}
        for pid, (nb, sec, title, modified, _) in self.pages.items():
            books.setdefault(nb, {}).setdefault(sec, []).append(
                f'<one:Page ID="{pid}" name="{title}" dateTime="2026-01-01T00:00:00.000Z" lastModifiedTime="{modified}" pageLevel="1" />')
        parts = [f'<?xml version="1.0"?><one:Notebooks xmlns:one="{NS}">']
        for nb, sections in books.items():
            if nb in self.missing_notebooks:
                continue
            parts.append(f'<one:Notebook name="{nb}" nickname="{nb}" ID="nb-{nb}" path="C:\\nb\\{nb}">')
            for sec, pages in sections.items():
                if "/" in sec:
                    group, name = sec.split("/", 1)
                    parts.append(f'<one:SectionGroup name="{group}" ID="g-{group}"><one:Section name="{name}" ID="s-{sec}">{"".join(pages)}</one:Section></one:SectionGroup>')
                else:
                    parts.append(f'<one:Section name="{sec}" ID="s-{sec}">{"".join(pages)}</one:Section>')
            # ごみ箱のページは、同期しない
            parts.append('<one:SectionGroup name="OneNote_RecycleBin" ID="rb" isRecycleBin="true"><one:Section name="削除されたページ" ID="rbs" isInRecycleBin="true">'
                         '<one:Page ID="trash-1" name="消したページ" lastModifiedTime="2026-01-01T00:00:00.000Z" isInRecycleBin="true" /></one:Section></one:SectionGroup>')
            parts.append("</one:Notebook>")
        parts.append("</one:Notebooks>")
        return "".join(parts)

    def export(self, out_dir: Path, known_file: Path, full: bool, timeout: int) -> int:
        """cli.run_export の代わり。本物と同じく、変わったページ (と新しいページ) だけを書き出す。"""
        self.received_full = full
        self.received_known = dict(line.split("\t", 1) for line in known_file.read_text(encoding="utf-8").splitlines() if line)
        (out_dir / "pages").mkdir(parents=True, exist_ok=True)
        if self.result is not None:
            (out_dir / "result.json").write_text(json.dumps(self.result), encoding="utf-8")
            return 3
        (out_dir / "hierarchy.xml").write_text(self.hierarchy(), encoding="utf-8")
        rows, exported, failed = [], 0, 0
        for n, (pid, (nb, _, _, modified, xml)) in enumerate(self.pages.items()):
            if nb in self.missing_notebooks:
                continue
            if not full and self.received_known.get(pid) == modified:
                continue
            if pid in self.fail_ids:
                rows.append(f"{pid}\t\terror\tCOMException 0x80042014")
                failed += 1
                continue
            name = f"{n:05d}.xml"
            (out_dir / "pages" / name).write_text(xml, encoding="utf-8")
            rows.append(f"{pid}\tpages/{name}\tok\t\t{self.links.get(pid, '')}")
            exported += 1
        (out_dir / "exported.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (out_dir / "result.json").write_text(json.dumps({"ok": True, "pages_total": len(self.pages), "exported": exported, "failed": failed, "bits": 32}), encoding="utf-8")
        return 0


class OneNoteTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.work = self.tmp / "work"
        self.work.mkdir()
        env = mock.patch.dict(os.environ, {"USERPROFILE": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OPENCODE_ONENOTE_CACHE", None)
        previous = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, previous)
        self.nb = Notebook()
        self.nb.put("p-1", "業務", "設計/会議", "定例会議 12月", "2026-12-01T01:00:00.000Z",
                    page_xml("定例会議 12月", outline(oe("<span style='font-weight:bold'>決定事項</span>", oe("配管の &amp; 見直し", bullet=True) + oe("担当: 田中<br>期限: 12/20", bullet=True)))))
        self.nb.put("p-2", "業務", "設計/会議", "ホワイトボード", "2026-12-02T01:00:00.000Z", page_xml("ホワイトボード", extra=IMAGE_OCR + IMAGE))
        self.nb.put("p-3", "業務", "メモ", "空のページ", "2026-12-03T01:00:00.000Z", page_xml("空のページ"))
        self.nb.put("p-4", "個人", "雑記", "表のページ", "2026-12-04T01:00:00.000Z",
                    page_xml("表のページ", outline("<one:OE><one:Table><one:Row><one:Cell><one:OEChildren>" + oe("品名") + "</one:OEChildren></one:Cell><one:Cell><one:OEChildren>" + oe("数量") +
                                                  "</one:OEChildren></one:Cell></one:Row><one:Row><one:Cell><one:OEChildren>" + oe("バルブ") + "</one:OEChildren></one:Cell><one:Cell><one:OEChildren>" + oe("3") +
                                                  "</one:OEChildren></one:Cell></one:Row></one:Table></one:OE>")))

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "run_export", self.nb.export), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(args))
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def db(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(cli.db_path()))
        con.row_factory = sqlite3.Row
        self.addCleanup(con.close)
        return con

    def alias(self, page_id: str) -> str:
        return cli.page_alias(page_id)


class PlaceTests(OneNoteTestCase):
    def test_DBは利用者のフォルダのAI_DBに置く(self) -> None:
        self.assertEqual(cli.db_path(), self.tmp / "home" / "AI_DB" / "onenote-cache.sqlite3")

    def test_DBの場所は環境変数で変えられる(self) -> None:
        with mock.patch.dict(os.environ, {"OPENCODE_ONENOTE_CACHE": str(self.tmp / "x.sqlite3")}):
            self.assertEqual(cli.db_path(), self.tmp / "x.sqlite3")

    def test_書き出しは32bitのPowerShellで行う(self) -> None:
        with mock.patch.dict(os.environ, {"WINDIR": r"C:\Windows"}):
            os.environ.pop("OPENCODE_ONENOTE_POWERSHELL", None)
            self.assertEqual(str(cli.powershell32()).lower(), r"c:\windows\syswow64\windowspowershell\v1.0\powershell.exe")

    def test_書き出しのスクリプトはページのリンクも書く(self) -> None:
        script = (SKILL / "scripts" / "onenote_export.ps1").read_text(encoding="ascii")
        self.assertIn("GetHyperlinkToObject", script)

    def test_書き出しのスクリプトはASCIIだけ(self) -> None:
        # Windows PowerShell 5.1 は BOM の無い UTF-8 を、日本語の文字コードとして読むので、日本語を書かない
        (SKILL / "scripts" / "onenote_export.ps1").read_bytes().decode("ascii")


class ParseTests(OneNoteTestCase):
    def test_本文は字下げと箇条書きと改行を保ち_タグを外す(self) -> None:
        page = cli.parse_page(self.nb.pages["p-1"][4])
        self.assertEqual(page["title"], "定例会議 12月")
        self.assertEqual(page["body"], "決定事項\n  - 配管の & 見直し\n  - 担当: 田中\n    期限: 12/20")
        self.assertEqual(page["content_kind"], "text")

    def test_表はMarkdownの表にする(self) -> None:
        page = cli.parse_page(self.nb.pages["p-4"][4])
        self.assertEqual(page["body"], "| 品名 | 数量 |\n| --- | --- |\n| バルブ | 3 |")

    def test_画像だけのページは_本文なしで画像の枚数とOCRの文字を持つ(self) -> None:
        page = cli.parse_page(self.nb.pages["p-2"][4])
        self.assertEqual((page["body"], page["content_kind"], page["image_count"]), ("", "image_only", 2))
        self.assertEqual(page["ocr_text"], "ホワイトボードの 工程表")

    def test_何も無いページは_empty(self) -> None:
        page = cli.parse_page(self.nb.pages["p-3"][4])
        self.assertEqual((page["body"], page["content_kind"], page["image_count"]), ("", "empty", 0))

    def test_手書きや添付だけのページは_other_only(self) -> None:
        xml = page_xml("手書き", extra='<one:InkDrawing><one:Position x="1" y="1" /></one:InkDrawing><one:InsertedFile pathCache="a" preferredName="見積.pdf" />')
        page = cli.parse_page(xml)
        self.assertEqual((page["content_kind"], page["ink_count"], page["attachment_count"]), ("other_only", 1, 1))
        self.assertIn("見積.pdf", page["attachment_names"])

    def test_階層からページの場所を読み_ごみ箱は除く(self) -> None:
        notebooks, pages = cli.parse_hierarchy(self.nb.hierarchy())
        self.assertEqual(sorted(notebooks), ["個人", "業務"])
        self.assertEqual({p["page_id"] for p in pages}, {"p-1", "p-2", "p-3", "p-4"})
        first = next(p for p in pages if p["page_id"] == "p-1")
        self.assertEqual((first["notebook"], first["section"], first["title"]), ("業務", "設計/会議", "定例会議 12月"))
        self.assertEqual(first["last_modified"], "2026-12-01T01:00:00.000Z")


class SyncTests(OneNoteTestCase):
    def test_初回は全部を取り込み_件数を出す(self) -> None:
        code, out, _ = self.run_cli("sync")
        self.assertEqual(code, 0, out)
        self.assertIn("追加 4", out)
        self.assertEqual(self.nb.received_known, {}, "初回は、知っているページが無い")
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM pages").fetchone()[0], 4)

    def test_2回目は_変わったページだけを書き出させる(self) -> None:
        self.run_cli("sync")
        self.nb.put("p-1", "業務", "設計/会議", "定例会議 12月", "2026-12-10T01:00:00.000Z", page_xml("定例会議 12月", outline(oe("決定事項を変更"))))
        code, out, _ = self.run_cli("sync")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.nb.received_known["p-2"], "2026-12-02T01:00:00.000Z", "知っているページと更新日時を、書き出しに渡す")
        self.assertIn("更新 1", out)
        self.assertIn("変わらず 3", out)
        body = self.db().execute("SELECT body FROM pages WHERE page_id = 'p-1'").fetchone()[0]
        self.assertEqual(body, "決定事項を変更")

    def test_新しいページと消えたページを反映する(self) -> None:
        self.run_cli("sync")
        del self.nb.pages["p-3"]
        self.nb.put("p-5", "業務", "メモ", "新しいメモ", "2026-12-11T01:00:00.000Z", page_xml("新しいメモ", outline(oe("ポンプの型番"))))
        code, out, _ = self.run_cli("sync")
        self.assertIn("追加 1", out)
        self.assertIn("削除 1", out)
        ids = {r[0] for r in self.db().execute("SELECT page_id FROM pages")}
        self.assertEqual(ids, {"p-1", "p-2", "p-4", "p-5"})

    def test_開いていないノートブックのページは_消さずに残す(self) -> None:
        self.run_cli("sync")
        self.nb.missing_notebooks.add("個人")
        code, out, _ = self.run_cli("sync")
        self.assertEqual(code, 0)
        self.assertIn("削除 0", out)
        self.assertIn("個人", out)  # 見つからないノートブックとして知らせる
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM pages WHERE page_id = 'p-4'").fetchone()[0], 1)

    def test_移動したページは_場所を直す(self) -> None:
        self.run_cli("sync")
        nb, _, title, modified, xml = self.nb.pages["p-3"]
        self.nb.pages["p-3"] = (nb, "設計/会議", title, modified, xml)
        self.run_cli("sync")
        self.assertEqual(self.db().execute("SELECT section FROM pages WHERE page_id = 'p-3'").fetchone()[0], "設計/会議")

    def test_書き出しに失敗したページは_前の内容を残して古い印を付ける(self) -> None:
        self.run_cli("sync")
        self.nb.put("p-1", "業務", "設計/会議", "定例会議 12月", "2026-12-12T01:00:00.000Z", page_xml("定例会議 12月", outline(oe("新しい内容"))))
        self.nb.fail_ids.add("p-1")
        code, out, _ = self.run_cli("sync")
        self.assertEqual(code, 0)
        self.assertIn("失敗 1", out)
        row = self.db().execute("SELECT body, stale FROM pages WHERE page_id = 'p-1'").fetchone()
        self.assertEqual((row["body"].splitlines()[0], row["stale"]), ("決定事項", 1))
        # 次の同期では、まだ知らない更新として、もう一度書き出させる
        self.nb.fail_ids.clear()
        self.run_cli("sync")
        row = self.db().execute("SELECT body, stale FROM pages WHERE page_id = 'p-1'").fetchone()
        self.assertEqual((row["body"], row["stale"]), ("新しい内容", 0))

    def test_fullは全部を書き出させる(self) -> None:
        self.run_cli("sync")
        code, out, _ = self.run_cli("sync", "--full")
        self.assertTrue(self.nb.received_full)
        self.assertIn("変わらず 4", out)  # 中身が同じなら、変わらずと数える

    def test_OneNoteを開けなければ_DBを変えずに分かる文で止まる(self) -> None:
        self.run_cli("sync")
        self.nb.result = {"ok": False, "error_code": "no_onenote", "message": "Retrieving the COM class factory failed", "bits": 32}
        code, _, err = self.run_cli("sync")
        self.assertEqual(code, 3)
        self.assertIn("OneNote", err)
        self.assertIn("デスクトップ版", err)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM pages").fetchone()[0], 4)

    def test_書き出し済みのフォルダから取り込める(self) -> None:
        export = self.tmp / "export"
        export.mkdir()
        known = export / "known.tsv"
        known.write_text("", encoding="utf-8")
        self.nb.export(export, known, True, 60)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["sync", "--export-dir", str(export)]), 0)
        self.assertIn("追加 4", out.getvalue())


    def test_書き出しの一覧が無くても_落ちずに失敗として数える(self) -> None:
        export = self.tmp / "export"
        export.mkdir()
        (export / "known.tsv").write_text("", encoding="utf-8")
        self.nb.export(export, export / "known.tsv", True, 60)
        (export / "exported.tsv").unlink()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["sync", "--export-dir", str(export)]), 0)
        self.assertIn("失敗 4", out.getvalue())


class SearchTests(OneNoteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.run_cli("sync")

    def test_本文で探す(self) -> None:
        code, out, _ = self.run_cli("search", "配管")
        self.assertEqual(code, 0)
        self.assertIn(self.alias("p-1"), out)
        self.assertIn("業務 / 設計/会議 / 定例会議 12月", out)
        self.assertIn("配管の & 見直し", out)  # 当たった所の前後
        self.assertNotIn(self.alias("p-4"), out)

    def test_全角半角と大文字小文字をそろえて探す(self) -> None:
        _, out, _ = self.run_cli("search", "１２月")
        self.assertIn(self.alias("p-1"), out)

    def test_複数の語は_すべてを含むページ(self) -> None:
        _, out, _ = self.run_cli("search", "田中", "期限")
        self.assertIn(self.alias("p-1"), out)
        _, out, _ = self.run_cli("search", "田中", "バルブ")
        self.assertIn("見つかりません", out)

    def test_ページ名だけで探せる(self) -> None:
        _, out, _ = self.run_cli("search", "会議", "--in", "title")
        self.assertIn(self.alias("p-1"), out)
        _, out, _ = self.run_cli("search", "決定事項", "--in", "title")
        self.assertIn("見つかりません", out)

    def test_画像の文字_OCR_でも当たり_画像だけと分かる(self) -> None:
        _, out, _ = self.run_cli("search", "工程表")
        self.assertIn(self.alias("p-2"), out)
        self.assertIn("画像だけ", out)

    def test_更新日とノートブックで絞る(self) -> None:
        _, out, _ = self.run_cli("search", "--since", "2026-12-03")
        self.assertNotIn(self.alias("p-1"), out)
        self.assertIn(self.alias("p-3"), out)
        self.assertIn(self.alias("p-4"), out)
        _, out, _ = self.run_cli("search", "--since", "2026-12-03", "--notebook", "個人")
        self.assertEqual([line for line in out.splitlines() if line.startswith("[")], [line for line in out.splitlines() if self.alias("p-4") in line and line.startswith("[")])

    def test_本文なしのページを一覧できる(self) -> None:
        _, out, _ = self.run_cli("search", "--kind", "empty")
        self.assertIn(self.alias("p-3"), out)
        self.assertNotIn(self.alias("p-1"), out)

    def test_語も絞り込みも無ければエラー(self) -> None:
        code, _, err = self.run_cli("search")
        self.assertEqual(code, 2)


class ShowTests(OneNoteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.run_cli("sync")

    def test_本文を場所と更新日時といっしょに出す(self) -> None:
        code, out, _ = self.run_cli("show", self.alias("p-1"))
        self.assertEqual(code, 0)
        self.assertIn("# 定例会議 12月", out)
        self.assertIn("場所: 業務 / 設計/会議", out)
        self.assertIn("更新:", out)
        self.assertIn("  - 担当: 田中", out)

    def test_画像だけのページは_本文が無いことと画像の枚数を出す(self) -> None:
        _, out, _ = self.run_cli("show", self.alias("p-2"))
        self.assertIn("本文なし(画像だけのページ。画像 2 枚", out)
        self.assertIn("ホワイトボードの 工程表", out)

    def test_何も無いページは_そう出す(self) -> None:
        _, out, _ = self.run_cli("show", self.alias("p-3"))
        self.assertIn("本文なし(空のページ)", out)

    def test_ページ名でも開ける(self) -> None:
        _, out, _ = self.run_cli("show", "表のページ")
        self.assertIn("| バルブ | 3 |", out)

    def test_長い本文は切って続きの出し方を示す(self) -> None:
        _, out, _ = self.run_cli("show", self.alias("p-1"), "--max-chars", "5")
        self.assertIn("決定事項", out)
        self.assertNotIn("配管", out)
        self.assertIn("--from-char 5", out)

    def test_outはhandoffの中だけに書き_上書きしない(self) -> None:
        code, out, _ = self.run_cli("show", self.alias("p-1"), "--out", ".handoff/onenote/定例.md")
        self.assertEqual(code, 0, out)
        target = self.work / ".handoff" / "onenote" / "定例.md"
        self.assertIn("配管の & 見直し", target.read_text(encoding="utf-8"))
        code, _, err = self.run_cli("show", self.alias("p-1"), "--out", ".handoff/onenote/定例.md")
        self.assertEqual(code, 2)
        code, _, err = self.run_cli("show", self.alias("p-1"), "--out", "../外.md")
        self.assertEqual(code, 2)
        self.assertFalse((self.tmp / "外.md").exists())

    def test_無いページはエラー(self) -> None:
        code, _, err = self.run_cli("show", "p000000")
        self.assertEqual(code, 2)
        self.assertIn("見つかりません", err)


class SearchDocumentsTests(OneNoteTestCase):
    """検索アプリ (Local-fulltext-search) が読む決まった形の窓口 search_documents。"""

    def test_窓口の列と中身(self) -> None:
        self.run_cli("sync")
        con = self.db()
        con.row_factory = None
        cols = [r[1] for r in con.execute("PRAGMA table_info(search_documents)")]
        self.assertEqual(cols, ["doc_id", "kind", "alias", "title", "place", "updated_at", "detail", "body", "link", "content_kind", "search_text"])
        rows = {r[0]: dict(zip(cols, r)) for r in con.execute("SELECT * FROM search_documents")}
        first = rows["p-1"]
        self.assertEqual((first["kind"], first["place"], first["updated_at"], first["content_kind"]), ("onenote", "業務 / 設計/会議", "2026-12-01T01:00:00.000Z", "text"))
        self.assertIn("配管の & 見直し", first["body"])
        self.assertIn("工程表", rows["p-2"]["search_text"])  # 画像の文字 (OCR) でも当たる
        self.assertEqual(rows["p-2"]["content_kind"], "image_only")
        self.assertIn("定例会議 12月", first["detail"] + first["title"])

    def test_ページのリンクを取り込み_窓口とshowに出す(self) -> None:
        self.nb.links["p-1"] = "onenote:https://example/業務/会議.one#定例&page-id={P1}"
        self.run_cli("sync")
        con = self.db()
        self.assertEqual(con.execute("SELECT link FROM search_documents WHERE doc_id = 'p-1'").fetchone()[0], self.nb.links["p-1"])
        _, out, _ = self.run_cli("show", self.alias("p-1"))
        self.assertIn("OneNote で開く: onenote:https://example/", out)

    def test_リンクの無い以前のDBにも列を足す(self) -> None:
        path = cli.db_path()
        path.parent.mkdir(parents=True)
        old = sqlite3.connect(str(path))
        old.executescript(cli._SCHEMA.replace("    link TEXT NOT NULL DEFAULT '',\n", ""))
        old.close()
        code, out, _ = self.run_cli("sync")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM search_documents").fetchone()[0], 4)


class StatusAndChangesTests(OneNoteTestCase):
    def test_同期の前は_同期のしかたを案内する(self) -> None:
        code, out, _ = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("まだ同期していません", out)
        self.assertIn("sync", out)

    def test_状態は_件数と本文なしの内訳と最後の同期を出す(self) -> None:
        self.run_cli("sync")
        _, out, _ = self.run_cli("status")
        self.assertIn("ページ: 4", out)
        self.assertIn("画像だけ: 1", out)
        self.assertIn("空: 1", out)
        self.assertIn("業務: 3", out)
        self.assertIn("最後の同期:", out)
        self.assertIn(str(cli.db_path()), out)

    def test_差分の一覧は_直近の同期で変わったページ(self) -> None:
        self.run_cli("sync")
        self.nb.put("p-5", "業務", "メモ", "新しいメモ", "2026-12-11T01:00:00.000Z", page_xml("新しいメモ", outline(oe("x"))))
        del self.nb.pages["p-3"]
        self.run_cli("sync")
        _, out, _ = self.run_cli("changes")
        self.assertIn("追加", out)
        self.assertIn("新しいメモ", out)
        self.assertIn("削除", out)
        self.assertIn("空のページ", out)
        self.assertNotIn("表のページ", out)


@unittest.skipUnless(platform.system() == "Windows", "32bit PowerShell は Windows だけ")
class RealExportTests(unittest.TestCase):
    """本物の 32bit PowerShell で書き出しのスクリプトを動かす (OneNote の無い PC では、分かる形で止まること)。"""

    def test_OneNoteが無いPCでは_理由を書いて終了コード3(self) -> None:
        if cli.onenote_registered():
            self.skipTest("この PC には OneNote がある (会社の PC で sync を試す)")
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        known = tmp / "known.tsv"
        known.write_text("", encoding="utf-8")
        code = cli.run_export(tmp / "out", known, False, 120)
        self.assertEqual(code, 3)
        result = json.loads((tmp / "out" / "result.json").read_text(encoding="utf-8-sig"))
        self.assertEqual((result["ok"], result["error_code"], result["bits"]), (False, "no_onenote", 32))


if __name__ == "__main__":
    unittest.main()
