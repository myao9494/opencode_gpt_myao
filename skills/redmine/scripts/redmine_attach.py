"""チケットの添付を読む (redmine_cli の attachments / read-attachments から使う)。標準ライブラリだけ。

- 添付は redmine_cli.fetch_attachment で取る (API キー + Windows 認証、同じサーバーの URL だけ、大きさの上限、読み直し)
- 取ったファイルは、ハーネスの隣のスキルを --json で呼んで読む (Outlook のメールからノートを作るときと同じ渡し方):
    PDF・Excel・CSV・メール → doc-convert convert
    Word・PowerPoint       → Windows なら office-pdf pdf で PDF にしてから doc-convert、できなければ文書から直接 doc-convert
    画像                   → そのまま (read で見る)
- 元のファイルは変えない (変換の前後で SHA-256 を比べる)。作業物は .handoff/ だけ (redmine/・converted/・pdf/)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
KINDS: list[tuple[str, tuple[str, ...]]] = [
    ("mail", (".msg", ".eml", ".oft")),
    ("word", (".docx", ".docm", ".doc", ".rtf")),
    ("powerpoint", (".pptx", ".pptm", ".ppt")),
    ("excel", (".xlsx", ".xlsm")),
    ("pdf", (".pdf",)),
    ("image", IMAGE_SUFFIXES),
    ("table", (".csv", ".tsv")),
]
OLD_FORMATS = (".doc", ".ppt")
SKILL_SCRIPTS = {"doc-convert": "convert_cli.py", "office-pdf": "office_pdf.py"}
TIMEOUTS = {"doc-convert": 300, "office-pdf": 900}  # office-pdf は 1 文書 300 秒で打ち切るので、その上に余裕
PDF_TEXT_MIN_CHARS_PER_PAGE = 30  # これより文字が少ない PDF は「文字が残っていない」とみなし、文書から直接読む (mail-to-note と同じ)
PARTIAL = re.compile(r"切り詰め|未確認|変換していません|文字がほとんど|文字化け")


def kind_of(name: str) -> str:
    low = name.lower()
    for kind, suffixes in KINDS:
        if low.endswith(suffixes):
            return kind
    if low.endswith(".xls"):
        return "old_excel"
    return "other"


def route_plan(name: str, office: bool) -> str:
    """一覧に出す読み方 (取りに行く前の予定)。"""
    kind = kind_of(name)
    if kind in ("pdf", "excel", "table", "mail"):
        return "doc-convert"
    if kind in ("word", "powerpoint"):
        if office:
            return "office-pdf で PDF → doc-convert"
        if name.lower().endswith(OLD_FORMATS):
            return "読めない (古い形式は Windows の Office が要る)"
        return "doc-convert (文書から直接。Windows なら office-pdf で PDF にしてから)"
    if kind == "image":
        return "画像 (read で見る)"
    if kind == "old_excel":
        return "読めない (古い Excel。.xlsx に保存し直してもらう)"
    return "読まない (種類が分からない)"


def skills_dir() -> Path:
    """ハーネスのスキルの場所。環境変数 OPENCODE_SKILLS_DIR、無ければこのスキルの隣 (skills/)。"""
    raw = os.environ.get("OPENCODE_SKILLS_DIR")
    return Path(raw).expanduser().resolve() if raw else Path(__file__).resolve().parents[2]


def harness_python(skills: Path) -> str:
    """ハーネスの .venv の Python (pypdf・pywin32 が入っている)。無ければ、いま動いている Python。"""
    venv = skills.parent / ".venv"
    for candidate in (venv / "Scripts" / "python.exe", venv / "bin" / "python"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def call_skill(skills: Path, skill: str, args: list[str], cwd: Path) -> dict[str, Any]:
    """隣のスキルのスクリプトを --json で呼び、結果の JSON を返す。失敗しても例外にせず、exit_code と error に入れる。"""
    script = skills / skill / "scripts" / SKILL_SCRIPTS[skill]
    if not script.is_file():
        return {"exit_code": None, "error": f"スキル {skill} が見つかりません ({script})"}
    argv = [harness_python(skills), "-I", "-X", "utf8", str(script), *args, "--json"]  # -I: 作業フォルダ (添付がある) を import の場所にしない
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=TIMEOUTS[skill], env=env)
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "error": f"{skill} が {TIMEOUTS[skill]} 秒で終わらないので打ち切った"}
    except OSError as exc:
        return {"exit_code": None, "error": f"{skill} を実行できない: {exc}"}
    stdout = done.stdout.decode("utf-8", errors="replace")
    stderr = done.stderr.decode("utf-8", errors="replace")
    for line in reversed(stdout.strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            data.setdefault("exit_code", done.returncode)
            return data
    return {"exit_code": done.returncode, "error": (stderr.strip() or stdout.strip() or "結果の JSON がありません")[-500:]}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def rel(path: Path | str, cwd: Path) -> str:
    path = Path(path)
    path = path if path.is_absolute() else cwd / path
    try:
        return Path(os.path.relpath(path, cwd)).as_posix()
    except ValueError:  # Windows でドライブが違う
        return str(path)


class Reader:
    """保存した添付を 1 つずつ、種類に合う隣のスキルに渡して読む。"""

    def __init__(self, skills: Path, cwd: Path, office: bool, call: Callable[..., dict[str, Any]] = call_skill) -> None:
        self.skills, self.cwd, self.office, self.call = skills, cwd, office, call

    def doc(self, path: str) -> dict[str, Any]:
        return self.call(self.skills, "doc-convert", ["convert", path], self.cwd)

    def converted(self, entry: dict[str, Any], result: dict[str, Any], route: str) -> bool:
        entry["route"] = route
        entry["notes"] += [n for n in result.get("notes") or [] if n not in entry["notes"]]
        if result.get("exit_code") == 0 and result.get("markdown"):
            entry["markdown"] = rel(result["markdown"], self.cwd)
            entry["status"] = "一部だけ読めた" if any(PARTIAL.search(n) for n in entry["notes"]) else "読めた"
            return True
        entry["status"] = "読めなかった"
        entry["reason"] = result.get("error") or "変換に失敗しました"
        return False

    def read(self, entry: dict[str, Any]) -> None:
        kind = entry["kind"]
        path = entry["saved"]
        if kind in ("pdf", "excel", "table", "mail"):
            self.converted(entry, self.doc(path), "doc-convert")
        elif kind in ("word", "powerpoint"):
            self.read_office(entry, path, slides=kind == "powerpoint")
        elif kind == "image":
            entry.update(route="画像", status="画像")
            entry["images"].append(path)
        elif kind == "old_excel":
            entry.update(route="読まない", status="読めなかった", reason="古い Excel (.xls) は読めない。Excel で .xlsx に保存し直してもらう")
        else:
            entry.update(route="読まない", status="読まない", reason="種類が分からない (必要なら、人に形式を聞く)")

    def read_office(self, entry: dict[str, Any], path: str, slides: bool) -> None:
        """Word・PowerPoint: 本命は Office で PDF にしてから読む (図の位置・表が残りやすい)。できないときだけ文書から直接。"""
        if not self.office:
            reason = "Windows でないので PDF にしていない (Office が使えない)"
        else:
            pdf = self.call(self.skills, "office-pdf", ["pdf", path] + (["--slides-png"] if slides else []), self.cwd)
            if pdf.get("exit_code") == 0 and pdf.get("pdf"):
                entry["pdf"] = rel(pdf["pdf"], self.cwd)
                entry["images"] += [rel(s, self.cwd) for s in pdf.get("slides") or []]
                pages, chars = pdf.get("pages") or 0, pdf.get("text_chars")
                if chars is not None and pages and chars < PDF_TEXT_MIN_CHARS_PER_PAGE * pages:
                    reason = f"PDF に文字がほとんど残っていない ({pages} ページで {chars} 文字)"
                elif self.converted(entry, self.doc(entry["pdf"]), f"office-pdf ({pdf.get('app') or 'Office'} で PDF) → doc-convert"):
                    if pdf.get("empty_pages"):
                        entry["notes"].append(f"文字がほとんど無いページ: {', '.join(map(str, pdf['empty_pages'][:20]))} (図・写真。画像で見る)")
                    return
                else:
                    reason = "PDF は作れたが、PDF の文字を読めなかった"
            else:
                reason = f"PDF にできなかった ({pdf.get('error') or '理由は不明'})"
        if path.lower().endswith(OLD_FORMATS):
            entry.update(route="読まない", status="読めなかった", reason=f"{reason}。古い形式は Office が無いと読めない")
            return
        if self.converted(entry, self.doc(path), "doc-convert (文書から直接)"):
            entry["notes"].insert(0, f"{reason}。文書から文字だけを読んだ (図・レイアウトは反映していない)")
        else:
            entry["reason"] = f"{reason}。{entry.get('reason', '')}"


def summary_line(entry: dict[str, Any]) -> list[str]:
    head = f"[ID {entry['id']}] {entry['filename']} → "
    status = entry["status"]
    if status in ("読めた", "一部だけ読めた"):
        lines = [f"{head}{status}: {entry['markdown']} ({entry['route']})"]
    elif status == "画像":
        lines = [f"{head}画像: {entry['images'][0]} (read で見る)"]
    else:
        lines = [f"{head}{status}: {entry.get('reason', '')}"]
    if entry.get("pdf"):
        lines.append(f"  PDF: {entry['pdf']}")
    for image in entry["images"][1:] if status == "画像" else entry["images"]:
        lines.append(f"  画像: {image}")
    lines += [f"  注意: {note}" for note in entry["notes"]]
    return lines
