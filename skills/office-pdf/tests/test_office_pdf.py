"""office_pdf のテスト。本物の Office は使わず、偽の Word・PowerPoint (COM) で流れを確かめる。

実行: python -m unittest discover -s skills/office-pdf/tests -v   (リポジトリのルートから)
本物の Office での確認は、会社の PC で SKILL.md の「会社の PC で確かめる」の手順で行う。
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import office_pdf as op  # noqa: E402

def make_pdf(text: str = "Report page with enough text") -> bytes:
    """1 ページで文字の取れる、最小の正しい PDF。pypdf が入った環境 (会社の Windows の .venv) でも検査が OK になるように、
    「%PDF-」だけの偽物ではなく、相互参照表 (xref) まで揃えて作る。"""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"]
    content = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii")
    objects.append(f"<< /Length {len(content)} >>\nstream\n".encode("ascii") + content + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    out += b"".join(f"{offset:010d} 00000 n \n".encode("ascii") for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    return bytes(out)

PDF_BYTES = make_pdf()
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeCollection:
    def __init__(self) -> None:
        self.items: list = []

    @property
    def Count(self) -> int:  # noqa: N802 - COM の名前に合わせる
        return len(self.items)


class FakeDoc:
    def __init__(self, app: "FakeWord", path: str) -> None:
        self.app, self.path, self.closed_with = app, path, None

    def ExportAsFixedFormat(self, OutputFileName: str, ExportFormat: int, **kwargs) -> None:  # noqa: N802,N803
        assert ExportFormat == op.WD_EXPORT_PDF
        self.app.export_kwargs = kwargs
        Path(OutputFileName).write_bytes(PDF_BYTES)

    def ComputeStatistics(self, kind: int) -> int:  # noqa: N802
        return 3

    def Close(self, save: int) -> None:  # noqa: N802
        self.closed_with = save
        self.app.Documents.items.remove(self)

    def Save(self) -> None:  # noqa: N802
        raise AssertionError("保存してはいけない")


class FakeDocuments(FakeCollection):
    def __init__(self, app: "FakeWord", fail: str | None) -> None:
        super().__init__()
        self.app, self.fail = app, fail

    def Open(self, FileName: str, **kwargs) -> FakeDoc:  # noqa: N802,N803
        self.app.open_args = {"FileName": FileName, **kwargs}
        if self.fail:
            raise RuntimeError(self.fail)
        doc = FakeDoc(self.app, FileName)
        self.items.append(doc)
        return doc


class FakeWord:
    def __init__(self, fail: str | None = None, others_open: int = 0) -> None:
        self.Documents = FakeDocuments(self, fail)
        self.Documents.items.extend(object() for _ in range(others_open))
        self.quit = False

    def Quit(self) -> None:  # noqa: N802
        self.quit = True


class FakeSlide:
    def __init__(self, number: int) -> None:
        self.number = number

    def Export(self, path: str, kind: str, width: int, height: int) -> None:  # noqa: N802
        assert kind == "PNG" and width == op.SLIDE_PNG_WIDTH and height == 900
        Path(path).write_bytes(PNG_BYTES)


class FakeSlides:
    def __init__(self, count: int) -> None:
        self.Count = count

    def __call__(self, number: int) -> FakeSlide:
        return FakeSlide(number)


class FakePres:
    def __init__(self, app: "FakePowerPoint", slides: int) -> None:
        self.app = app
        self.Slides = FakeSlides(slides)
        self.PageSetup = type("P", (), {"SlideWidth": 960.0, "SlideHeight": 540.0})()

    def SaveAs(self, FileName: str, FileFormat: int) -> None:  # noqa: N802,N803
        assert FileFormat == op.PP_SAVE_AS_PDF
        Path(FileName).write_bytes(PDF_BYTES)

    def Close(self) -> None:  # noqa: N802
        self.app.Presentations.items.remove(self)

    def Save(self) -> None:  # noqa: N802
        raise AssertionError("保存してはいけない")


class FakePresentations(FakeCollection):
    def __init__(self, app: "FakePowerPoint", slides: int) -> None:
        super().__init__()
        self.app, self.slides = app, slides

    def Open(self, FileName: str, **kwargs) -> FakePres:  # noqa: N802,N803
        self.app.open_args = {"FileName": FileName, **kwargs}
        pres = FakePres(self.app, self.slides)
        self.items.append(pres)
        return pres


class FakePowerPoint:
    def __init__(self, slides: int = 2, others_open: int = 0) -> None:
        self.Presentations = FakePresentations(self, slides)
        self.Presentations.items.extend(object() for _ in range(others_open))
        self.quit = False

    def Quit(self) -> None:  # noqa: N802
        self.quit = True


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve() / "work"
        self.work.mkdir()
        (self.work / "報告書.docx").write_bytes(b"PK fake docx")
        (self.work / "工程表.pptx").write_bytes(b"PK fake pptx")
        self.word, self.powerpoint = FakeWord(), FakePowerPoint()
        patcher = mock.patch.object(op, "REQUIRE_WINDOWS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dispatch(self, progid: str):
        return {"Word.Application": self.word, "PowerPoint.Application": self.powerpoint}[progid]

    def in_process(self, copy: Path, pdf: Path, slides_dir, timeout: int) -> dict:
        try:
            return {"ok": True, **op.convert_copy(copy, pdf, slides_dir, self.dispatch)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(op, "run_worker", self.in_process):
            code = op.main(list(argv), stdout=out, stderr=err, cwd=self.work, config_path=self.work / "none.json")
        return code, out.getvalue(), err.getvalue()


class ConvertTests(Base):
    def test_WordをコピーからPDFにし_元は開かず変えない(self) -> None:
        source = self.work / "報告書.docx"
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        code, out, err = self.run_cli("pdf", "報告書.docx")
        self.assertEqual(code, 0, err)
        self.assertIn("PDF にしました: .handoff/pdf/報告書.docx.pdf", out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK"))
        opened = Path(self.word.open_args["FileName"])
        self.assertNotEqual(opened, source)
        self.assertIn("_work", opened.parts)
        self.assertTrue(self.word.open_args["ReadOnly"])
        self.assertEqual(self.word.open_args["PasswordDocument"], op.NO_PASSWORD)  # パスワード付きはダイアログで止めない
        self.assertTrue(self.word.export_kwargs["DocStructureTags"])
        self.assertTrue(self.word.quit)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)
        self.assertEqual((self.work / ".handoff" / "pdf" / "報告書.docx.pdf").read_bytes(), PDF_BYTES)

    def test_2回目は上書きせず_2を付ける(self) -> None:
        self.run_cli("pdf", "報告書.docx")
        code, out, _ = self.run_cli("pdf", "報告書.docx")
        self.assertEqual(code, 0)
        self.assertIn("報告書.docx_2.pdf", out)

    def test_PowerPointはPDFとスライドの画像(self) -> None:
        code, out, err = self.run_cli("pdf", "工程表.pptx", "--slides-png", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["pdf"], ".handoff/pdf/工程表.pptx.pdf")
        self.assertEqual(data["slides"], [".handoff/pdf/工程表.pptx_スライド/slide_001.png", ".handoff/pdf/工程表.pptx_スライド/slide_002.png"])
        self.assertEqual(data["app"], "PowerPoint")
        self.assertTrue(data["check"].startswith("検査: OK"))
        self.assertEqual(self.powerpoint.open_args["ReadOnly"], op.MSO_TRUE)
        self.assertEqual(self.powerpoint.open_args["WithWindow"], op.MSO_FALSE)

    def test_人が開いているPowerPointは閉じない(self) -> None:
        self.powerpoint = FakePowerPoint(others_open=1)
        code, _, _ = self.run_cli("pdf", "工程表.pptx")
        self.assertEqual(code, 0)
        self.assertFalse(self.powerpoint.quit)
        self.assertEqual(self.powerpoint.Presentations.Count, 1)  # 自分の分だけ閉じた

    def test_変換に失敗したら終了コード5で_次の手を案内(self) -> None:
        self.word = FakeWord(fail="パスワードが違います")
        code, out, _ = self.run_cli("pdf", "報告書.docx", "--json")
        self.assertEqual(code, 5)
        data = json.loads(out)
        self.assertIn("パスワードが違います", data["error_detail"])
        self.assertIn("doc-convert で直接読み", data["output"])
        self.assertTrue(self.word.quit)

    def test_slides_pngはPowerPointだけ(self) -> None:
        code, _, err = self.run_cli("pdf", "報告書.docx", "--slides-png")
        self.assertEqual(code, 2)
        self.assertIn("PowerPoint だけ", err)

    def test_Excelと場所の外は拒否(self) -> None:
        (self.work / "見積.xlsx").write_bytes(b"PK")
        code, _, err = self.run_cli("pdf", "見積.xlsx")
        self.assertEqual(code, 2)
        self.assertIn("doc-convert で表として読む", err)
        outside = self.work.parent / "外.docx"
        outside.write_bytes(b"PK")
        code, _, err = self.run_cli("pdf", str(outside))
        self.assertEqual(code, 3)
        self.assertIn("読んでよい場所の外", err)

    def test_Windowsでなければ使えないと言う(self) -> None:
        with mock.patch.object(op, "REQUIRE_WINDOWS", True), mock.patch.object(op.os, "name", "posix"):
            code, out, _ = self.run_cli("pdf", "報告書.docx", "--json")
        self.assertEqual(code, 3)
        self.assertIn("Windows の Office", json.loads(out)["error"])


class WorkerTests(Base):
    def test_時間切れは打ち切って理由を返す(self) -> None:
        with mock.patch.object(op.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            result = op.run_worker(Path("a.docx"), Path("a.pdf"), None, 1)
        self.assertFalse(result["ok"])
        self.assertIn("打ち切りました", result["error"])

    def test_結果の行の前に余計な出力があっても読む_無ければ標準エラーを返す(self) -> None:
        done = subprocess.CompletedProcess([], 0, stdout="ログ\n{\"ok\": true, \"app\": \"Word\"}\n".encode("utf-8"), stderr=b"")
        with mock.patch.object(op.subprocess, "run", return_value=done):
            self.assertEqual(op.run_worker(Path("a"), Path("b"), None, 10), {"ok": True, "app": "Word"})
        broken = subprocess.CompletedProcess([], 1, stdout=b"", stderr="壊れた".encode("utf-8"))
        with mock.patch.object(op.subprocess, "run", return_value=broken):
            result = op.run_worker(Path("a"), Path("b"), None, 10)
        self.assertFalse(result["ok"])
        self.assertIn("壊れた", result["error"])

    def test_workerは例外をJSONで返す(self) -> None:
        out = io.StringIO()
        with mock.patch.object(op, "convert_copy", side_effect=RuntimeError("COM の失敗")):
            code = op.worker_main(["a.docx", "a.pdf", "-"], out)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue()), {"ok": False, "error": "RuntimeError: COM の失敗"})


class SafetyTests(unittest.TestCase):
    def test_保存と送信と削除の呼び出しが無い(self) -> None:
        source = (SKILL_DIR / "scripts" / "office_pdf.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\.(Save|Send|Delete|PrintOut)\s*\(", source))
        self.assertIsNone(re.search(r"^\s*(import|from)\s+(socket|urllib|http|requests|smtplib)", source, re.M))

    def test_run_batはASCIIだけ(self) -> None:
        (SKILL_DIR / "run.bat").read_bytes().decode("ascii")


if __name__ == "__main__":
    unittest.main()
