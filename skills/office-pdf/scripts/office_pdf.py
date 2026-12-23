"""Word・PowerPoint の文書を、会社の PC の Office (Word・PowerPoint) で PDF にする (スキル office-pdf から呼ぶ。Windows 専用)。

  pdf   : PDF にして .handoff/pdf/ に保存する。PowerPoint は --slides-png で、スライドを 1 枚ずつ PNG にもする
  check : この PC で使えるか (Windows、pywin32、Word・PowerPoint が入っているか) を調べる。Office は起動しない

元のファイルは開かない。作業用のコピー (.handoff/pdf/_work/) を読み取り専用で開き、PDF に書き出して、保存せずに閉じる。
Office がダイアログで止まっても全体が止まらないよう、変換は別のプロセスで動かし、時間切れなら打ち切る。
書くのは .handoff/pdf/ だけ。外へは送らない (Office の PDF 出力だけを使う)。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TextIO

SKILL_DIR = Path(__file__).resolve().parents[1]
OUT_SUBDIR = Path(".handoff") / "pdf"
WORD_SUFFIXES = (".docx", ".docm", ".doc", ".rtf")
POWERPOINT_SUFFIXES = (".pptx", ".pptm", ".ppt")
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
TIMEOUT_SEC = 300  # 1 つの文書の変換の上限 (大きな PowerPoint でも数十秒。ダイアログで止まったら打ち切る)
SLIDE_PNG_WIDTH = 1600  # スライドの画像の幅 (高さは、スライドの縦横比に合わせる)
SLIDES_MAX = 200
VERIFY_FAILED = 6
REQUIRE_WINDOWS = True  # テストでは False にして、偽の Office で流れを確かめる
NO_PASSWORD = "__office_pdf_no_password__"  # パスワード付きの Word を、入力のダイアログで止めずにエラーにするための、偽のパスワード

# Office の定数
WD_EXPORT_PDF = 17  # WdExportFormat.wdExportFormatPDF
WD_EXPORT_HEADING_BOOKMARKS = 1  # WdExportCreateBookmarks.wdExportCreateHeadingBookmarks
WD_DO_NOT_SAVE = 0
WD_ALERTS_NONE = 0
PP_SAVE_AS_PDF = 32  # PpSaveAsFileType.ppSaveAsPDF
PP_ALERTS_NONE = 1  # PpAlertLevel.ppAlertsNone
MSO_TRUE, MSO_FALSE = -1, 0
MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3  # マクロを動かさない


class OfficePdfError(Exception):
    """利用者に見せてよいメッセージ。"""


class ScopeError(OfficePdfError):
    pass


# ---------------------------------------------------------------------------
# 場所と名前
# ---------------------------------------------------------------------------

def load_roots(config_path: Path | None = None) -> list[str]:
    """読んでよい場所 (作業フォルダのほかに)。doc-convert、file-finder の設定 (config.local.json の roots) を順に使う。"""
    candidates = [config_path] if config_path else [SKILL_DIR / "config.local.json", SKILL_DIR.parent / "doc-convert" / "config.local.json", SKILL_DIR.parent / "file-finder" / "config.local.json"]
    for candidate in candidates:
        if candidate and candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise OfficePdfError(f"設定ファイルを読めません: {candidate}: {exc}") from exc
            roots = data.get("roots", [])
            if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
                raise OfficePdfError(f"設定ファイルの roots は、文字列の配列にしてください: {candidate}")
            return [r for r in roots if r.strip()]
    return []


def is_within(path: str, root: str) -> bool:
    path, root = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def check_input(raw: str, cwd: Path, roots: list[str]) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = cwd / path
    if not path.is_file():
        raise OfficePdfError(f"ファイルがありません: {raw}")
    if not any(is_within(str(path), root) for root in [str(cwd), *roots]):
        raise ScopeError(f"'{raw}' は、読んでよい場所の外です (作業フォルダ {cwd} と、設定の roots の中だけ)。利用者が示したファイルなら、スキル local-copy で写し、写しのパスを渡してください。それ以外は、そのまま報告してください")
    suffix = path.suffix.lower()
    if suffix not in WORD_SUFFIXES + POWERPOINT_SUFFIXES:
        raise OfficePdfError(f"PDF にできるのは Word ({' '.join(WORD_SUFFIXES)}) と PowerPoint ({' '.join(POWERPOINT_SUFFIXES)}) だけです: '{path.name}'。"
                             "Excel は、スキル doc-convert で表として読む")
    return path


def safe_stem(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    cleaned = cleaned[:70].rstrip(" .") or "document"
    if cleaned.split(".")[0].upper() in RESERVED:
        cleaned = "_" + cleaned
    return cleaned


def unique(path: Path) -> Path:
    """同じ名前があれば _2、_3 を付ける (上書きしない)。"""
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{number}{path.suffix}")
        number += 1
    return candidate


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# 変換 (別のプロセスの中で動く)
# ---------------------------------------------------------------------------

def default_dispatch(progid: str) -> Any:
    try:
        import pythoncom  # noqa: F401
        import win32com.client
    except ImportError as exc:
        raise OfficePdfError("pywin32 がありません。ハーネスの .venv に requirements.lock を入れる必要があります (報告する)") from exc
    return win32com.client.DispatchEx(progid)


def _quit_if_ours(app: Any, collection: str) -> None:
    """Office を閉じる。ただし、人が開いている文書が残っていれば閉じない (PowerPoint は 1 つのプロセスを共有するため)。"""
    try:
        if int(getattr(app, collection).Count) == 0:
            app.Quit()
    except Exception:  # noqa: BLE001 - 閉じられなくても、変換の結果には影響しない
        pass


def word_to_pdf(copy: Path, pdf: Path, dispatch: Callable[[str], Any]) -> dict[str, Any]:
    app = dispatch("Word.Application")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = WD_ALERTS_NONE
        try:
            app.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
        except Exception:  # noqa: BLE001
            pass
        # PasswordDocument に偽のパスワードを渡す: パスワード付きなら、入力のダイアログで止まらずエラーになる (付いていなければ無視される)
        doc = app.Documents.Open(FileName=str(copy), ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False,
                                 PasswordDocument=NO_PASSWORD, WritePasswordDocument=NO_PASSWORD, Visible=False, NoEncodingDialog=True)
        doc.ExportAsFixedFormat(OutputFileName=str(pdf), ExportFormat=WD_EXPORT_PDF, OpenAfterExport=False,
                                CreateBookmarks=WD_EXPORT_HEADING_BOOKMARKS, DocStructureTags=True)  # 文書の構造のタグ: 文字を拾いやすい
        pages = None
        try:
            pages = int(doc.ComputeStatistics(2))  # wdStatisticPages
        except Exception:  # noqa: BLE001
            pass
        return {"app": "Word", "pages": pages, "slides": []}
    finally:
        if doc is not None:
            try:
                doc.Close(WD_DO_NOT_SAVE)
            except Exception:  # noqa: BLE001
                pass
        _quit_if_ours(app, "Documents")


def powerpoint_to_pdf(copy: Path, pdf: Path, slides_dir: Path | None, dispatch: Callable[[str], Any]) -> dict[str, Any]:
    app = dispatch("PowerPoint.Application")
    pres = None
    try:
        try:
            app.DisplayAlerts = PP_ALERTS_NONE
            app.AutomationSecurity = MSO_AUTOMATION_SECURITY_FORCE_DISABLE
        except Exception:  # noqa: BLE001
            pass
        # パスワード付きはダイアログで止まる。そのときは、呼び出し側の時間切れで打ち切る
        pres = app.Presentations.Open(FileName=str(copy), ReadOnly=MSO_TRUE, Untitled=MSO_FALSE, WithWindow=MSO_FALSE)
        pres.SaveAs(FileName=str(pdf), FileFormat=PP_SAVE_AS_PDF)  # PowerPoint の「PDF として保存」(試しで、文字が最もよく残った経路)
        count = int(pres.Slides.Count)
        slides: list[str] = []
        if slides_dir is not None:
            slides_dir.mkdir(parents=True, exist_ok=True)
            width = float(pres.PageSetup.SlideWidth) or 960.0
            height = float(pres.PageSetup.SlideHeight) or 540.0
            px_h = max(1, round(SLIDE_PNG_WIDTH * height / width))
            for number in range(1, min(count, SLIDES_MAX) + 1):
                target = slides_dir / f"slide_{number:03d}.png"
                pres.Slides(number).Export(str(target), "PNG", SLIDE_PNG_WIDTH, px_h)
                slides.append(str(target))
        return {"app": "PowerPoint", "pages": count, "slides": slides}
    finally:
        if pres is not None:
            try:
                pres.Close()
            except Exception:  # noqa: BLE001
                pass
        _quit_if_ours(app, "Presentations")


def convert_copy(copy: Path, pdf: Path, slides_dir: Path | None, dispatch: Callable[[str], Any] = default_dispatch) -> dict[str, Any]:
    """作業用のコピーを PDF にする (この関数は、別のプロセスで動かす)。"""
    if copy.suffix.lower() in WORD_SUFFIXES:
        return word_to_pdf(copy, pdf, dispatch)
    return powerpoint_to_pdf(copy, pdf, slides_dir, dispatch)


def worker_main(argv: list[str], out: TextIO) -> int:
    """_worker <コピー> <PDF> <スライドのフォルダ or -> : 結果を 1 行の JSON で出す。"""
    copy, pdf, slides = Path(argv[0]), Path(argv[1]), (None if argv[2] == "-" else Path(argv[2]))
    try:
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except ImportError:
            pass
        result = convert_copy(copy, pdf, slides)
        out.write(json.dumps({"ok": True, **result}, ensure_ascii=False) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001 - COM のエラーは型が多様
        out.write(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False) + "\n")
        return 1


def run_worker(copy: Path, pdf: Path, slides_dir: Path | None, timeout: int) -> dict[str, Any]:
    """別のプロセスで変換する。時間切れなら打ち切る (Office のダイアログで止まったとき)。出力は UTF-8 で全部受け取る。"""
    command = [sys.executable, str(Path(__file__).resolve()), "_worker", str(copy), str(pdf), str(slides_dir) if slides_dir else "-"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{timeout} 秒たっても終わらないので打ち切りました (Office がダイアログで止まった可能性。Office が残っていたら、人がタスクマネージャーで閉じる)"}
    text = done.stdout.decode("utf-8", errors="replace").strip()
    for line in reversed(text.splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    stderr = done.stderr.decode("utf-8", errors="replace").strip()
    return {"ok": False, "error": f"変換のプロセスが結果を返しませんでした (終了コード {done.returncode})。{stderr[-800:]}"}


# ---------------------------------------------------------------------------
# PDF の確かめ
# ---------------------------------------------------------------------------

def pdf_facts(pdf: Path) -> dict[str, Any]:
    """PDF の形・ページ数・取れる文字の量。pypdf が無ければ、形だけを見る。"""
    data = pdf.read_bytes()
    facts: dict[str, Any] = {"bytes": len(data), "is_pdf": data.startswith(b"%PDF-"), "pages": None, "text_chars": None, "empty_pages": []}
    try:
        from pypdf import PdfReader
    except ImportError:
        return facts
    try:
        reader = PdfReader(io.BytesIO(data))
        facts["pages"] = len(reader.pages)
        total = 0
        for number, page in enumerate(reader.pages, start=1):
            chars = len((page.extract_text() or "").strip())
            total += chars
            if chars < 10:
                facts["empty_pages"].append(number)
        facts["text_chars"] = total
    except Exception as exc:  # noqa: BLE001
        facts["read_error"] = f"{type(exc).__name__}: {exc}"
    return facts


# ---------------------------------------------------------------------------
# コマンド
# ---------------------------------------------------------------------------

def report_check(problems: list[str], ok_text: str, out: TextIO) -> int:
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {ok_text}\n")
    return 0


def cmd_pdf(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO, meta: dict[str, Any]) -> int:
    if os.name != "nt" and REQUIRE_WINDOWS:
        raise OfficePdfError("このスキルは Windows の Office (Word・PowerPoint) が要ります。この PC では使えません。文字だけなら、スキル doc-convert で直接読む")
    source = check_input(args.file, cwd, roots)
    before = digest(source)
    is_ppt = source.suffix.lower() in POWERPOINT_SUFFIXES
    if args.slides_png and not is_ppt:
        raise OfficePdfError("--slides-png は PowerPoint だけです")
    out_dir = cwd / OUT_SUBDIR
    work = out_dir / "_work" / uuid.uuid4().hex[:12]
    work.mkdir(parents=True)
    copy = work / f"source{source.suffix.lower()}"  # Office には、元のファイルでなく、このコピーを開かせる (元の隣にロックのファイルも作らない)
    shutil.copy2(source, copy)
    stem = safe_stem(source.name)
    pdf = unique(out_dir / f"{stem}.pdf")
    slides_dir = unique(out_dir / f"{stem}_スライド") if args.slides_png else None
    meta.update({"source": str(source), "pdf": "", "slides": [], "app": "Word" if not is_ppt else "PowerPoint"})
    started = time.monotonic()
    result = run_worker(copy, pdf, slides_dir, args.timeout)
    seconds = time.monotonic() - started
    if not result.get("ok"):
        meta["error_detail"] = result.get("error", "")
        problems = []
        if digest(source) != before:
            problems.append("元のファイルが、変換の間に変わっています")
        out.write(f"PDF にできませんでした: {result.get('error', '')}\n")
        out.write("ほかの文書の変換は続けてよい。この文書は、スキル doc-convert で直接読み、「PDF にできなかった」と書く\n")
        if problems:
            report_check(problems, "", out)
        return 5
    shown = pdf.relative_to(cwd).as_posix()
    meta["pdf"] = shown
    out.write(f"PDF にしました: {shown} ({result.get('app')}、{seconds:.0f} 秒)\n")
    problems: list[str] = []
    if not pdf.is_file():
        problems.append("PDF のファイルができていません")
        return report_check(problems, "", out)
    facts = pdf_facts(pdf)
    meta.update({"pages": facts["pages"], "text_chars": facts["text_chars"], "empty_pages": facts["empty_pages"]})
    if facts["pages"] is not None:
        out.write(f"ページ: {facts['pages']} / 取れる文字: {facts['text_chars']:,} 文字\n")
    else:
        out.write("ページ数と文字の量は未確認 (pypdf がない)\n")
    if not facts["is_pdf"]:
        problems.append("できたファイルが PDF の形ではありません")
    if facts.get("read_error"):
        problems.append(f"PDF を読み直せません ({facts['read_error']})")
    if facts["pages"] and facts["empty_pages"]:
        shown_pages = ", ".join(str(n) for n in facts["empty_pages"][:20])
        note = f"文字がほとんど取れないページ: {shown_pages} (図・写真だけのページか、画像だけの PDF。その部分は画像で見る)"
        meta.setdefault("notes", []).append(note)
        out.write(f"注意: {note}\n")
    if slides_dir is not None:
        slides = sorted(slides_dir.glob("slide_*.png"))
        meta["slides"] = [p.relative_to(cwd).as_posix() for p in slides]
        out.write(f"スライドの画像: {len(slides)} 枚 ({slides_dir.relative_to(cwd).as_posix()}/。read で見る)\n")
        bad = [p.name for p in slides if not p.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")]
        if bad:
            problems.append(f"PNG の形でない画像: {', '.join(bad[:5])}")
        if result.get("pages") and len(slides) < min(int(result["pages"]), SLIDES_MAX):
            problems.append(f"スライドの画像が {len(slides)} 枚しかありません (スライドは {result['pages']} 枚)")
    if digest(source) != before:
        problems.append("元のファイルが、変換の間に変わっています")
    return report_check(problems, f"{shown} は PDF の形で、元のファイルは変わっていない", out)


def cmd_check(out: TextIO) -> int:
    if os.name != "nt":
        out.write("この PC は Windows ではありません。office-pdf は使えません (Word・PowerPoint の COM が要る)\n")
        return 3
    status = 0
    try:
        import win32com.client  # noqa: F401
        out.write("pywin32: あり\n")
    except ImportError:
        out.write("pywin32: なし (ハーネスの .venv に requirements.lock を入れる)\n")
        status = 3
    try:
        import winreg
        for progid in ("Word.Application", "PowerPoint.Application"):
            try:
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid))
                out.write(f"{progid}: あり\n")
            except OSError:
                out.write(f"{progid}: なし (その Office が入っていない)\n")
                status = 3
    except ImportError:
        status = 3
    try:
        from pypdf import PdfReader  # noqa: F401
        out.write("pypdf: あり (PDF のページ数と文字の量を確かめる)\n")
    except ImportError:
        out.write("pypdf: なし (PDF の形だけを確かめる)\n")
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="office_pdf", description="Word・PowerPoint を、Office で PDF にする (Windows 専用。書くのは .handoff/pdf/ だけ)")
    sub = parser.add_subparsers(dest="command", required=True)
    pdf = sub.add_parser("pdf", help="PDF にして .handoff/pdf/ に保存する")
    pdf.add_argument("file")
    pdf.add_argument("--slides-png", action="store_true", help="PowerPoint: スライドを 1 枚ずつ PNG にもする (.handoff/pdf/<名前>_スライド/)")
    pdf.add_argument("--timeout", type=int, default=TIMEOUT_SEC, help=f"1 つの文書の上限の秒数 (既定 {TIMEOUT_SEC})")
    pdf.add_argument("--json", action="store_true", help="結果を 1 つの JSON で出す (ほかのスクリプトから呼ぶとき)")
    sub.add_parser("check", help="この PC で使えるか (Windows・pywin32・Word・PowerPoint) を調べる")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None, config_path: Path | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_worker"]:
        return worker_main(argv[1:], out)
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    if args.command == "check":
        return cmd_check(out)
    meta: dict[str, Any] = {}
    target, errors = (io.StringIO(), io.StringIO()) if args.json else (out, err)
    try:
        if args.timeout < 10 or args.timeout > 3600:
            raise OfficePdfError("--timeout は 10〜3600 にしてください")
        code = cmd_pdf(args, work, load_roots(config_path), target, meta)
    except OfficePdfError as exc:
        errors.write(f"エラー: {exc}\n")
        code = 3 if isinstance(exc, ScopeError) or "Windows" in str(exc) else 2
    except OSError as exc:
        errors.write(f"エラー: ファイルを読み書きできません (他のアプリで開いている可能性があります): {exc}\n")
        code = 2
    if args.json:
        text = target.getvalue()
        check = next((line for line in reversed(text.splitlines()) if line.startswith("検査: ")), "")
        out.write(json.dumps({"command": "pdf", "exit_code": code, "error": errors.getvalue().strip(), "check": check, **meta, "output": text}, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
