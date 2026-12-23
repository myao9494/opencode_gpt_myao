"""OneNote のキャッシュ (スキル onenote-cache から呼ぶ)。標準ライブラリだけで書く。Windows 専用。

OneNote を直接操作せず、32bit PowerShell (onenote_export.ps1) で書き出した結果を、SQLite (正本) に取り込んで、
検索・本文の出力・状態の確認・差分の一覧を行う。

- sync:    書き出し → 取り込み。差分更新が基本 (DB が知っているページと更新日時を書き出しに渡し、変わったページだけを書き出させる)。
           --full で全部を書き出し直す。--export-dir で、書き出し済みのフォルダだけを取り込む。
- search:  ページ名・本文・画像の文字 (OCR)・更新日時・ノートブック・セクション・本文の種類で探す。
- show:    1 ページの本文 (場所・更新日時つき)。--out で .handoff/ の中に保存する。
- status:  DB の場所・件数・本文なしの内訳・最後の同期。
- changes: 直近 (または指定日以降) の同期で、追加・更新・移動・削除されたページ。

本文の種類 (content_kind): text (文字あり) / image_only (文字なし・画像あり。OCR の文字は ocr_text) /
other_only (文字・画像なし・手書きか添付あり) / empty (何も無い)。本文なしのページも、ページ名と更新日時では探せる。

DB: %USERPROFILE%\\AI_DB\\onenote-cache.sqlite3 (環境変数 OPENCODE_ONENOTE_CACHE で変えられる)。
書き出しの作業フォルダ: DB と同じフォルダの onenote-export\\ (毎回作り直す)。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NS = {"one": "http://schemas.microsoft.com/office/onenote/2013/onenote"}
ONE = "{" + NS["one"] + "}"
SCRIPTS = Path(__file__).resolve().parent
EXPORT_SCRIPT = SCRIPTS / "onenote_export.ps1"
EXPORT_MARKER = ".onenote-export"  # 書き出しの作業フォルダの印 (印のあるフォルダだけを作り直す)
DEFAULT_TIMEOUT_SEC = 1800
SHOW_MAX_CHARS = 6000
SNIPPET_CHARS = 60

KIND_LABEL = {"text": "文字あり", "image_only": "画像だけ", "other_only": "手書き・添付だけ", "empty": "空"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    page_id TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    notebook TEXT NOT NULL,
    section TEXT NOT NULL,
    title TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT '',
    last_modified TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    ocr_text TEXT NOT NULL DEFAULT '',
    content_kind TEXT NOT NULL DEFAULT 'empty',
    image_count INTEGER NOT NULL DEFAULT 0,
    ink_count INTEGER NOT NULL DEFAULT 0,
    attachment_count INTEGER NOT NULL DEFAULT 0,
    attachment_names TEXT NOT NULL DEFAULT '[]',
    link TEXT NOT NULL DEFAULT '',
    norm_title TEXT NOT NULL DEFAULT '',
    norm_body TEXT NOT NULL DEFAULT '',
    norm_ocr TEXT NOT NULL DEFAULT '',
    stale INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pages_alias ON pages(alias);
CREATE INDEX IF NOT EXISTS pages_modified ON pages(last_modified);
CREATE TABLE IF NOT EXISTS sync_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started TEXT NOT NULL,
    finished TEXT NOT NULL,
    mode TEXT NOT NULL,
    added INTEGER NOT NULL, updated INTEGER NOT NULL, moved INTEGER NOT NULL,
    deleted INTEGER NOT NULL, unchanged INTEGER NOT NULL, failed INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS changes (
    run_id INTEGER NOT NULL,
    page_id TEXT NOT NULL,
    change TEXT NOT NULL,
    notebook TEXT NOT NULL,
    section TEXT NOT NULL,
    title TEXT NOT NULL,
    last_modified TEXT NOT NULL
);
"""


# 検索アプリ (Local-fulltext-search) が読む、決まった形の窓口。列の名前と意味は変えない (docs/onenote.md)。
# 形を変えるときは SEARCH_VIEW_VERSION を上げる (開いたときに作り直す)。updated_at は UTC (末尾 Z)。
SEARCH_VIEW_VERSION = "1"
_SEARCH_VIEW = """
CREATE VIEW search_documents AS SELECT
    page_id AS doc_id, 'onenote' AS kind, alias, title,
    notebook || ' / ' || section AS place,
    last_modified AS updated_at,
    CASE content_kind WHEN 'image_only' THEN '本文なし(画像だけのページ。画像 ' || image_count || ' 枚)'
        WHEN 'other_only' THEN '本文なし(手書き・添付だけのページ)' WHEN 'empty' THEN '本文なし(空のページ)' ELSE '' END AS detail,
    body || CASE WHEN ocr_text <> '' THEN char(10) || char(10) || '[画像の文字(OCR)]' || char(10) || ocr_text ELSE '' END AS body,
    link, content_kind,
    norm_title || char(10) || norm_body || char(10) || norm_ocr AS search_text
FROM pages
"""


class CliError(Exception):
    """利用者に見せるエラー (終了コード 2)。"""


class ExportError(Exception):
    """OneNote からの書き出しの失敗 (終了コード 3)。DB は変えない。"""


# ---------------------------------------------------------------------------
# 場所
# ---------------------------------------------------------------------------

def ai_db_dir() -> Path:
    """ハーネスの DB を全部置くフォルダ (%USERPROFILE%\\AI_DB)。"""
    base = os.environ.get("USERPROFILE")
    return (Path(base) if base else Path.home()) / "AI_DB"


def db_path() -> Path:
    override = os.environ.get("OPENCODE_ONENOTE_CACHE")
    return Path(override) if override else ai_db_dir() / "onenote-cache.sqlite3"


def export_dir() -> Path:
    return db_path().parent / "onenote-export"


def powershell32() -> Path:
    """32bit の Windows PowerShell。64bit の Windows では SysWOW64 の下にある。"""
    override = os.environ.get("OPENCODE_ONENOTE_POWERSHELL")
    if override:
        return Path(override)
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    wow = Path(windir) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    native = Path(windir) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return native if not wow.exists() and native.exists() else wow  # 32bit の Windows には SysWOW64 が無い (System32 が 32bit)


def onenote_registered() -> bool:
    """OneNote の COM (OneNote.Application) が登録されているか。"""
    if sys.platform != "win32":
        return False
    import winreg  # noqa: PLC0415 (Windows だけにある)
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"OneNote.Application\CLSID"))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 文字のそろえ方・日時
# ---------------------------------------------------------------------------

def norm(text: str) -> str:
    """検索用にそろえる (全角・半角、大文字・小文字の違いを無くす)。"""
    return unicodedata.normalize("NFKC", text or "").casefold()


def page_alias(page_id: str) -> str:
    """短い ID (p + 6 桁)。表示と show の指定に使う。"""
    return "p" + hashlib.sha1(page_id.encode("utf-8")).hexdigest()[:6]


def parse_time(value: str) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def local_time(value: str) -> str:
    stamp = parse_time(value)
    return stamp.astimezone().strftime("%Y-%m-%d %H:%M") if stamp else "不明"


def since_utc(day: str) -> str:
    """--since の日付 (その日の 0 時、PC の時刻帯) を、DB と比べられる UTC の文字列にする。"""
    try:
        start = datetime.strptime(day, "%Y-%m-%d").astimezone()
    except ValueError as exc:
        raise CliError(f"日付は YYYY-MM-DD で書いてください: {day}") from exc
    return start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


# ---------------------------------------------------------------------------
# 書き出しの XML を読む
# ---------------------------------------------------------------------------

_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")


def html_text(fragment: str) -> str:
    """one:T の中身 (HTML の断片) を、文字だけにする。<br> は改行。"""
    return html.unescape(_TAG.sub("", _BR.sub("\n", fragment or ""))).replace("\xa0", " ")


def _oe_text(oe: ET.Element) -> str:
    return "".join(html_text(t.text or "") for t in oe.findall("one:T", NS))


def _cell_text(cell: ET.Element) -> str:
    parts = [_oe_text(oe) for oe in cell.iter(ONE + "OE")]
    return " ".join(p.replace("\n", " ").strip() for p in parts if p.strip())


def _table_lines(table: ET.Element, indent: str) -> list[str]:
    rows = [[_cell_text(c).replace("|", "\\|") for c in row.findall("one:Cell", NS)] for row in table.findall("one:Row", NS)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = [indent + "| " + " | ".join(rows[0]) + " |", indent + "| " + " | ".join(["---"] * width) + " |"]
    lines += [indent + "| " + " | ".join(r) + " |" for r in rows[1:]]
    return lines


def _children_lines(children: ET.Element, depth: int) -> list[str]:
    lines: list[str] = []
    for oe in children.findall("one:OE", NS):
        indent = "  " * depth
        marker = ""
        lst = oe.find("one:List", NS)
        if lst is not None:
            number = lst.find("one:Number", NS)
            marker = (number.get("text") or "1.") + " " if number is not None else "- "
        text = _oe_text(oe).strip("\n")
        if text.strip():
            first, *rest = text.split("\n")
            lines.append(indent + marker + first.rstrip())
            lines += [indent + " " * len(marker) + r.rstrip() for r in rest]
        for table in oe.findall("one:Table", NS):
            lines += _table_lines(table, indent)
        sub = oe.find("one:OEChildren", NS)
        if sub is not None:
            lines += _children_lines(sub, depth + 1)
    return lines


def parse_page(xml_text: str) -> dict[str, Any]:
    """GetPageContent の XML から、ページ名・本文・画像の文字・画像と手書きと添付の数を読む。"""
    root = ET.fromstring(xml_text)
    title_el = root.find("one:Title", NS)
    title = " ".join(_oe_text(oe).strip() for oe in title_el.iter(ONE + "OE")) if title_el is not None else ""
    title = title.strip() or (root.get("name") or "").strip()
    lines: list[str] = []
    for outline in root.findall("one:Outline", NS):
        children = outline.find("one:OEChildren", NS)
        if children is not None:
            block = _children_lines(children, 0)
            if block and lines:
                lines.append("")
            lines += block
    body = "\n".join(lines).strip("\n")
    images = list(root.iter(ONE + "Image"))
    ocr = [html_text(t.text or "").strip() for img in images for t in img.iter(ONE + "OCRText")]
    ink = len(list(root.iter(ONE + "InkDrawing"))) + len([w for w in root.iter(ONE + "InkWord") if not (w.text or "").strip()])
    files = list(root.iter(ONE + "InsertedFile")) + list(root.iter(ONE + "MediaFile"))
    names = [f.get("preferredName") or Path(f.get("pathSource") or f.get("pathCache") or "").name for f in files]
    if body.strip():
        kind = "text"
    elif images:
        kind = "image_only"
    elif ink or files:
        kind = "other_only"
    else:
        kind = "empty"
    return {"title": title, "body": body, "ocr_text": "\n".join(o for o in ocr if o), "content_kind": kind,
            "image_count": len(images), "ink_count": ink, "attachment_count": len(files), "attachment_names": names}


def parse_hierarchy(xml_text: str) -> tuple[list[str], list[dict[str, str]]]:
    """GetHierarchy (ページまで) の XML から、ノートブックの名前と、ページの場所・更新日時を読む。ごみ箱は除く。"""
    root = ET.fromstring(xml_text)
    notebooks: list[str] = []
    pages: list[dict[str, str]] = []

    def walk(node: ET.Element, notebook: str, path: list[str]) -> None:
        for child in node:
            tag = child.tag.replace(ONE, "")
            if child.get("isRecycleBin") == "true" or child.get("isInRecycleBin") == "true":
                continue
            if tag in ("SectionGroup", "Section"):
                walk(child, notebook, path + [child.get("name") or ""])
            elif tag == "Page":
                pages.append({"page_id": child.get("ID") or "", "notebook": notebook, "section": "/".join(path),
                              "title": (child.get("name") or "").strip(), "created": child.get("dateTime") or "",
                              "last_modified": child.get("lastModifiedTime") or ""})

    for book in root.iter(ONE + "Notebook"):
        name = book.get("nickname") or book.get("name") or ""
        notebooks.append(name)
        walk(book, name, [])
    return notebooks, [p for p in pages if p["page_id"]]


# ---------------------------------------------------------------------------
# DB
# ---------------------------------------------------------------------------

def open_db(create: bool = True) -> sqlite3.Connection | None:
    path = db_path()
    if not path.exists() and not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(_SCHEMA)
        cols = {str(row[1]) for row in con.execute("PRAGMA table_info(pages)")}
        if "link" not in cols:
            con.execute("ALTER TABLE pages ADD COLUMN link TEXT NOT NULL DEFAULT ''")
        version = con.execute("SELECT value FROM meta WHERE key = 'search_view'").fetchone()
        if version is None or version[0] != SEARCH_VIEW_VERSION:
            con.execute("DROP VIEW IF EXISTS search_documents")
            con.execute(_SEARCH_VIEW)
            con.execute("INSERT INTO meta (key, value) VALUES ('search_view', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SEARCH_VIEW_VERSION,))
        con.commit()
    except sqlite3.Error:
        con.close()
        raise
    return con


def known_pages(con: sqlite3.Connection) -> dict[str, str]:
    """DB が知っているページと更新日時。古い印 (stale) のページは、書き出し直させるため渡さない。"""
    return {r["page_id"]: r["last_modified"] for r in con.execute("SELECT page_id, last_modified FROM pages WHERE stale = 0")}


# ---------------------------------------------------------------------------
# 書き出し (32bit PowerShell)
# ---------------------------------------------------------------------------

def run_export(out_dir: Path, known_file: Path, full: bool, timeout: int) -> int:
    """onenote_export.ps1 を 32bit PowerShell で動かす。終了コードを返す (結果は out_dir/result.json)。"""
    cmd = [str(powershell32()), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(EXPORT_SCRIPT),
           "-OutDir", str(out_dir), "-KnownFile", str(known_file)]
    if full:
        cmd.append("-Full")
    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)  # noqa: S603 (決まった引数。シェルは使わない)
    except FileNotFoundError as exc:
        raise ExportError(f"32bit の PowerShell が見つかりません: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExportError(f"書き出しが {timeout} 秒で終わりませんでした(--timeout で延ばせる。DB は変えていません)") from exc
    if done.returncode != 0 and not (out_dir / "result.json").exists():
        tail = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()[-400:]
        raise ExportError(f"書き出しのスクリプトが終了コード {done.returncode} で止まりました: {tail}")
    return done.returncode


_EXPORT_ERRORS = {
    "no_onenote": "OneNote を開けません。デスクトップ版の OneNote(Microsoft 365 / Office に入っているもの)が要ります。Windows 10/11 の「OneNote for Windows 10」やWeb版では書き出せません",
    "hierarchy_failed": "OneNote からノートブックの一覧を取れませんでした(OneNote を一度開き、ノートブックが同期されているか確かめる)",
}


def read_result(out_dir: Path) -> dict[str, Any]:
    path = out_dir / "result.json"
    if not path.is_file():
        raise ExportError(f"書き出しの結果がありません: {path}")
    result = json.loads(path.read_text(encoding="utf-8-sig"))
    if not result.get("ok"):
        code = str(result.get("error_code") or "")
        message = _EXPORT_ERRORS.get(code, "OneNote からの書き出しに失敗しました")
        raise ExportError(f"{message}。詳細: {result.get('message', '')}(PowerShell {result.get('bits', '?')}bit。DB は変えていません)")
    return result


def prepare_export_dir(folder: Path) -> None:
    """書き出しの作業フォルダを空にして作る。印の無いフォルダは消さない (別のものを消さないように)。"""
    if folder.exists():
        if not (folder / EXPORT_MARKER).exists():
            raise CliError(f"書き出しの作業フォルダに、知らないものがあります: {folder}(中を確かめてから、名前を変えるか片付けてください)")
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / EXPORT_MARKER).write_text("onenote-cache の書き出しの作業フォルダ。同期のたびに作り直す\n", encoding="utf-8")


def read_exported(out_dir: Path) -> tuple[dict[str, Path], dict[str, str], dict[str, str]]:
    """exported.tsv (ページ ID・ファイル・ok|error・理由・リンク) を読む。リンクは 5 列目 (無ければ空)。"""
    ok: dict[str, Path] = {}
    failed: dict[str, str] = {}
    links: dict[str, str] = {}
    listing = out_dir / "exported.tsv"
    if not listing.is_file():
        return ok, failed, links
    for line in listing.read_text(encoding="utf-8-sig").splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[0]:
            continue
        if parts[2] == "ok" and parts[1]:
            ok[parts[0]] = out_dir / parts[1]
            if len(parts) > 4 and parts[4].strip():
                links[parts[0]] = parts[4].strip()
        else:
            failed[parts[0]] = parts[3] if len(parts) > 3 else ""
    return ok, failed, links


# ---------------------------------------------------------------------------
# 取り込み (差分更新)
# ---------------------------------------------------------------------------

def import_export(con: sqlite3.Connection, out_dir: Path, mode: str, started: str) -> dict[str, Any]:
    hierarchy = out_dir / "hierarchy.xml"
    if not hierarchy.is_file():
        raise ExportError(f"ノートブックの一覧 (hierarchy.xml) がありません: {out_dir}")
    notebooks, pages = parse_hierarchy(hierarchy.read_text(encoding="utf-8-sig"))
    exported, failed_ids, links = read_exported(out_dir)
    old = {r["page_id"]: r for r in con.execute("SELECT * FROM pages")}
    counts = {"added": 0, "updated": 0, "moved": 0, "deleted": 0, "unchanged": 0, "failed": 0}
    log: list[tuple[str, str, str, str, str, str]] = []
    stamp = now_utc()
    seen: set[str] = set()
    for meta in pages:
        pid = meta["page_id"]
        seen.add(pid)
        before = old.get(pid)
        if pid in exported:
            try:
                content = parse_page(exported[pid].read_text(encoding="utf-8-sig"))
            except (OSError, ET.ParseError) as exc:
                failed_ids[pid] = f"読めませんでした: {exc}"
            else:
                title = meta["title"] or content["title"]
                same = before is not None and before["body"] == content["body"] and before["ocr_text"] == content["ocr_text"] and before["title"] == title
                con.execute(
                    "INSERT INTO pages (page_id, alias, notebook, section, title, created, last_modified, body, ocr_text, content_kind, image_count, ink_count,"
                    " attachment_count, attachment_names, link, norm_title, norm_body, norm_ocr, stale, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)"
                    " ON CONFLICT(page_id) DO UPDATE SET notebook=excluded.notebook, section=excluded.section, title=excluded.title, created=excluded.created,"
                    " last_modified=excluded.last_modified, body=excluded.body, ocr_text=excluded.ocr_text, content_kind=excluded.content_kind,"
                    " image_count=excluded.image_count, ink_count=excluded.ink_count, attachment_count=excluded.attachment_count,"
                    " attachment_names=excluded.attachment_names, link=CASE WHEN excluded.link <> '' THEN excluded.link ELSE pages.link END, norm_title=excluded.norm_title, norm_body=excluded.norm_body,"
                    " norm_ocr=excluded.norm_ocr, stale=0, synced_at=excluded.synced_at",
                    (pid, page_alias(pid), meta["notebook"], meta["section"], title, meta["created"], meta["last_modified"], content["body"],
                     content["ocr_text"], content["content_kind"], content["image_count"], content["ink_count"], content["attachment_count"],
                     json.dumps(content["attachment_names"], ensure_ascii=False), links.get(pid, ""), norm(title), norm(content["body"]), norm(content["ocr_text"]), stamp))
                if before is None:
                    change = "added"
                elif same and (before["notebook"], before["section"]) == (meta["notebook"], meta["section"]):
                    change = "unchanged"
                elif same:
                    change = "moved"
                else:
                    change = "updated"
                counts[change] += 1
                if change != "unchanged":
                    log.append((pid, change, meta["notebook"], meta["section"], title, meta["last_modified"]))
                continue
        if before is not None and before["last_modified"] == meta["last_modified"] and pid not in failed_ids:
            # 変わっていない。場所 (移動) とページ名だけ直す
            if (before["notebook"], before["section"]) != (meta["notebook"], meta["section"]):
                con.execute("UPDATE pages SET notebook = ?, section = ? WHERE page_id = ?", (meta["notebook"], meta["section"], pid))
                counts["moved"] += 1
                log.append((pid, "moved", meta["notebook"], meta["section"], before["title"], meta["last_modified"]))
            else:
                counts["unchanged"] += 1
            continue
        # 書き出せなかった (または書き出しに含まれなかった) 新しい内容。前の内容を残し、古い印を付ける
        counts["failed"] += 1
        if before is not None:
            con.execute("UPDATE pages SET stale = 1, notebook = ?, section = ? WHERE page_id = ?", (meta["notebook"], meta["section"], pid))
        else:
            con.execute(
                "INSERT INTO pages (page_id, alias, notebook, section, title, created, last_modified, norm_title, stale, synced_at)"
                " VALUES (?,?,?,?,?,?,?,?,1,?)",
                (pid, page_alias(pid), meta["notebook"], meta["section"], meta["title"], meta["created"], "", norm(meta["title"]), stamp))
        log.append((pid, "failed", meta["notebook"], meta["section"], meta["title"], meta["last_modified"]))
    present = set(notebooks)
    missing_books = sorted({r["notebook"] for pid, r in old.items() if pid not in seen and r["notebook"] not in present})
    for pid, row in old.items():
        if pid in seen or row["notebook"] not in present:
            continue  # 開いていないノートブックのページは、消さずに残す
        con.execute("DELETE FROM pages WHERE page_id = ?", (pid,))
        counts["deleted"] += 1
        log.append((pid, "deleted", row["notebook"], row["section"], row["title"], row["last_modified"]))
    note = f"見つからないノートブック: {', '.join(missing_books)}" if missing_books else ""
    run_id = con.execute(
        "INSERT INTO sync_runs (started, finished, mode, added, updated, moved, deleted, unchanged, failed, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (started, now_utc(), mode, counts["added"], counts["updated"], counts["moved"], counts["deleted"], counts["unchanged"], counts["failed"], note)).lastrowid
    con.executemany("INSERT INTO changes (run_id, page_id, change, notebook, section, title, last_modified) VALUES (?,?,?,?,?,?,?)",
                    [(run_id, *entry) for entry in log])
    con.commit()
    return {"counts": counts, "missing_books": missing_books, "failed": failed_ids, "notebooks": notebooks}


def cmd_sync(args: argparse.Namespace) -> int:
    started = now_utc()
    con = open_db()
    assert con is not None
    try:
        if args.export_dir:
            out_dir = Path(args.export_dir).resolve()
            mode = "取り込みだけ"
        else:
            out_dir = export_dir()
            prepare_export_dir(out_dir)
            known_file = out_dir / "known.tsv"
            known = {} if args.full else known_pages(con)
            known_file.write_text("".join(f"{pid}\t{modified}\n" for pid, modified in known.items()), encoding="utf-8")
            mode = "全部" if args.full else "差分"
            print(f"OneNote から書き出しています({mode}。知っているページ {len(known)} 件は、変わっていなければ飛ばす)…", flush=True)
            run_export(out_dir, known_file, args.full, args.timeout)
        read_result(out_dir)
        summary = import_export(con, out_dir, mode, started)
    finally:
        con.close()
    c = summary["counts"]
    print(f"同期しました({mode}): 追加 {c['added']}、更新 {c['updated']}、移動 {c['moved']}、削除 {c['deleted']}、変わらず {c['unchanged']}、失敗 {c['failed']}")
    print(f"ノートブック: {', '.join(summary['notebooks']) or 'なし'}")
    if summary["missing_books"]:
        print(f"見つからないノートブック(OneNote で開いていない。ページは消さずに残しています): {', '.join(summary['missing_books'])}")
    if summary["failed"]:
        print("書き出せなかったページ(前の内容を残し、古い印を付けました。次の sync で書き出し直します):")
        for pid, reason in list(summary["failed"].items())[:10]:
            print(f"  {page_alias(pid)}  {reason}")
    print(f"DB: {db_path()}")
    return 0


# ---------------------------------------------------------------------------
# 検索・本文・状態・差分
# ---------------------------------------------------------------------------

def _like(word: str) -> str:
    return "%" + norm(word).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _snippet(row: sqlite3.Row, words: list[str]) -> str:
    for column, source in (("norm_body", "body"), ("norm_ocr", "ocr_text")):
        normed = row[column]
        hits = [normed.find(norm(w)) for w in words if norm(w) and norm(w) in normed]
        if hits and len(normed) == len(row[source]):
            start = max(0, min(hits) - SNIPPET_CHARS // 3)
            text = row[source][start:start + SNIPPET_CHARS].replace("\n", " ")
            return ("…" if start else "") + text + ("…" if start + SNIPPET_CHARS < len(row[source]) else "")
        if hits:
            return row[source][:SNIPPET_CHARS].replace("\n", " ")
    return ""


def row_place(row: sqlite3.Row) -> str:
    return f"{row['notebook']} / {row['section']} / {row['title']}"


def cmd_search(args: argparse.Namespace) -> int:
    words = [w for w in args.words if w.strip()]
    if not words and not (args.since or args.notebook or args.section or args.kind):
        raise CliError("探す語か、絞り込み(--since・--notebook・--section・--kind)を指定してください")
    con = open_db(create=False)
    if con is None:
        print("まだ同期していません。先に sync を実行してください")
        return 0
    columns = {"title": ["norm_title"], "body": ["norm_body", "norm_ocr"], "all": ["norm_title", "norm_body", "norm_ocr"]}[args.field]
    where, params = [], []
    for word in words:
        where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in columns) + ")")
        params += [_like(word)] * len(columns)
    if args.since:
        where.append("last_modified >= ?")
        params.append(since_utc(args.since))
    if args.notebook:
        where.append("notebook LIKE ? ESCAPE '\\'")
        params.append(_like(args.notebook))
    if args.section:
        where.append("section LIKE ? ESCAPE '\\'")
        params.append(_like(args.section))
    if args.kind:
        where.append("content_kind = ?")
        params.append(args.kind)
    sql = "SELECT * FROM pages" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY last_modified DESC LIMIT ?"
    try:
        rows = con.execute(sql, [*params, args.limit + 1]).fetchall()
    finally:
        con.close()
    if not rows:
        print("見つかりません(sync で新しくする・語を減らす・--in all にする)")
        return 0
    for row in rows[:args.limit]:
        flags = "" if row["content_kind"] == "text" else f" ({KIND_LABEL[row['content_kind']]})"
        flags += " (古い: 前回の書き出しに失敗)" if row["stale"] else ""
        print(f"[{row['alias']}] {local_time(row['last_modified'])} {row_place(row)}{flags}")
        snippet = _snippet(row, words)
        if snippet:
            print(f"    {snippet}")
    if len(rows) > args.limit:
        print(f"(ほかにもあります。--limit で増やすか、語・絞り込みを足す)")
    print("本文は: show <ID>")
    return 0


def find_page(con: sqlite3.Connection, ref: str) -> sqlite3.Row:
    ref = ref.strip()
    rows = con.execute("SELECT * FROM pages WHERE alias = ?", (ref,)).fetchall()
    if not rows:
        rows = con.execute("SELECT * FROM pages WHERE title = ?", (ref,)).fetchall()
    if not rows:
        raise CliError(f"ページが見つかりません: {ref}(search で ID を確かめる)")
    if len(rows) > 1:
        listing = "\n".join(f"  [{r['alias']}] {row_place(r)}" for r in rows[:10])
        raise CliError(f"同じ指定のページが {len(rows)} 件あります。ID で指定してください:\n{listing}")
    return rows[0]


def page_text(row: sqlite3.Row, start: int, max_chars: int) -> tuple[str, bool]:
    head = [f"# {row['title']}", f"場所: {row['notebook']} / {row['section']}", f"更新: {local_time(row['last_modified'])}　ID: {row['alias']}"]
    if row["stale"]:
        head.append("注意: 前回の書き出しに失敗したため、古い内容です(次の sync で直る)")
    if row["link"]:
        head.append(f"OneNote で開く: {row['link']}")
    names = json.loads(row["attachment_names"] or "[]")
    if names:
        head.append(f"添付: {', '.join(names)}")
    kind = row["content_kind"]
    if kind == "image_only":
        head.append(f"本文なし(画像だけのページ。画像 {row['image_count']} 枚。中身は OneNote で見るか、画像を人に頼む)")
    elif kind == "other_only":
        head.append(f"本文なし(手書き {row['ink_count']}・添付 {row['attachment_count']} だけのページ。OneNote で見る)")
    elif kind == "empty":
        head.append("本文なし(空のページ)")
    if row["ocr_text"]:
        head.append(f"画像の文字(OneNote の OCR。読み違いがある):\n{row['ocr_text']}")
    body = row["body"]
    part = body[start:start + max_chars]
    more = start + max_chars < len(body)
    text = "\n".join(head) + ("\n\n" + part if part else "")
    return text, more


def safe_out(path_text: str) -> Path:
    base = (Path.cwd() / ".handoff").resolve()
    target = (Path.cwd() / path_text).resolve()
    if base != target and base not in target.parents:
        raise CliError(f"--out は作業フォルダの .handoff/ の中だけです: {path_text}")
    if target.exists():
        raise CliError(f"すでにあります(上書きしません): {path_text}")
    return target


def cmd_show(args: argparse.Namespace) -> int:
    con = open_db(create=False)
    if con is None:
        raise CliError("まだ同期していません。先に sync を実行してください")
    try:
        row = find_page(con, args.page)
    finally:
        con.close()
    if args.out:
        target = safe_out(args.out)
        text, _ = page_text(row, 0, len(row["body"]) + 1)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text + "\n", encoding="utf-8")
        print(f"保存しました: {target}({len(row['body'])} 文字)")
        return 0
    text, more = page_text(row, args.from_char, args.max_chars)
    print(text)
    if more:
        print(f"\n(続きあり: 全 {len(row['body'])} 文字。続きは show {row['alias']} --from-char {args.from_char + args.max_chars})")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = db_path()
    print(f"DB: {path}")
    con = open_db(create=False)
    if con is None:
        print("まだ同期していません。最初に sync を実行してください(32bit PowerShell で OneNote から書き出して取り込む)")
        return 0
    try:
        total = con.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        kinds = dict(con.execute("SELECT content_kind, COUNT(*) FROM pages GROUP BY content_kind").fetchall())
        books = con.execute("SELECT notebook, COUNT(*) AS n, MAX(last_modified) AS newest FROM pages GROUP BY notebook ORDER BY notebook").fetchall()
        stale = con.execute("SELECT COUNT(*) FROM pages WHERE stale = 1").fetchone()[0]
        last = con.execute("SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT 1").fetchone()
    finally:
        con.close()
    print(f"ページ: {total}(" + "、".join(f"{KIND_LABEL[k]}: {kinds.get(k, 0)}" for k in KIND_LABEL) + ")")
    if stale:
        print(f"古い印のページ: {stale}(書き出しに失敗。次の sync で書き出し直す)")
    for book in books:
        print(f"  {book['notebook']}: {book['n']}(最新の更新 {local_time(book['newest'])})")
    if last is None:
        print("最後の同期: なし")
    else:
        print(f"最後の同期: {local_time(last['finished'])}({last['mode']}。追加 {last['added']}、更新 {last['updated']}、移動 {last['moved']}、"
              f"削除 {last['deleted']}、変わらず {last['unchanged']}、失敗 {last['failed']})")
        if last["note"]:
            print(f"  {last['note']}")
    return 0


CHANGE_LABEL = {"added": "追加", "updated": "更新", "moved": "移動", "deleted": "削除", "failed": "失敗"}


def cmd_changes(args: argparse.Namespace) -> int:
    con = open_db(create=False)
    if con is None:
        print("まだ同期していません。先に sync を実行してください")
        return 0
    try:
        if args.since:
            runs = con.execute("SELECT run_id FROM sync_runs WHERE finished >= ?", (since_utc(args.since),)).fetchall()
        else:
            runs = con.execute("SELECT run_id FROM sync_runs ORDER BY run_id DESC LIMIT 1").fetchall()
        ids = [r[0] for r in runs]
        rows = con.execute(f"SELECT * FROM changes WHERE run_id IN ({','.join('?' * len(ids))}) ORDER BY run_id DESC, change, title LIMIT ?",
                           [*ids, args.limit]).fetchall() if ids else []
    finally:
        con.close()
    if not rows:
        print("変わったページはありません" + ("" if ids else "(まだ同期していない)"))
        return 0
    for row in rows:
        alias = page_alias(row["page_id"])
        print(f"{CHANGE_LABEL.get(row['change'], row['change'])}  [{alias}] {local_time(row['last_modified'])} {row['notebook']} / {row['section']} / {row['title']}")
    return 0


# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="OneNote のキャッシュ (SQLite) の同期・検索・本文の出力")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="OneNote から書き出して取り込む (差分更新。--full で全部)")
    sync.add_argument("--full", action="store_true", help="知っているページも全部書き出し直す")
    sync.add_argument("--export-dir", help="書き出し済みのフォルダを取り込むだけ (OneNote を動かさない)")
    sync.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help=f"書き出しの上限の秒数 (既定 {DEFAULT_TIMEOUT_SEC})")
    sync.set_defaults(func=cmd_sync)
    search = sub.add_parser("search", help="ページ名・本文・画像の文字で探す (語はすべてを含むもの)")
    search.add_argument("words", nargs="*")
    search.add_argument("--in", dest="field", choices=["all", "title", "body"], default="all", help="探す所 (既定 all。body は本文と画像の文字)")
    search.add_argument("--since", help="この日 (YYYY-MM-DD) 以降に更新されたページ")
    search.add_argument("--notebook", help="ノートブックの名前 (一部でよい)")
    search.add_argument("--section", help="セクションの名前 (一部でよい。グループは / で区切る)")
    search.add_argument("--kind", choices=list(KIND_LABEL), help="本文の種類 (image_only: 画像だけ、empty: 空 など)")
    search.add_argument("--limit", type=int, default=20)
    search.set_defaults(func=cmd_search)
    show = sub.add_parser("show", help="1 ページの本文 (ID かページ名)")
    show.add_argument("page")
    show.add_argument("--max-chars", type=int, default=SHOW_MAX_CHARS)
    show.add_argument("--from-char", type=int, default=0)
    show.add_argument("--out", help=".handoff/ の中のファイルに保存する (上書きしない)")
    show.set_defaults(func=cmd_show)
    status = sub.add_parser("status", help="DB の場所・件数・本文なしの内訳・最後の同期")
    status.set_defaults(func=cmd_status)
    changes = sub.add_parser("changes", help="直近 (または --since 以降) の同期で変わったページ")
    changes.add_argument("--since", help="この日 (YYYY-MM-DD) 以降の同期")
    changes.add_argument("--limit", type=int, default=100)
    changes.set_defaults(func=cmd_changes)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except CliError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    except ExportError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 3
    except sqlite3.Error as exc:
        print(f"エラー: DB を読めません({db_path()}): {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
