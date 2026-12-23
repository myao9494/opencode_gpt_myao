"""文書 (Word / Excel / PowerPoint / PDF / CSV / メール / RTF) を Markdown にするコマンド (スキル doc-convert から呼ぶ)。

  convert : Markdown に変換して、.handoff/converted/ に保存する。画面には、保存先と目次だけを出す
            メールは --attachments で、添付を .handoff/converted/<元の名前>_添付/ に取り出す
  info    : 変換せずに、構成 (ページ数・シート名・スライド数・メールの件名と添付) だけを調べる
  images  : PDF のページに入っている画像 (スキャンしたページ) を、.handoff/converted/<元の名前>_画像/ に取り出す (read で見るため)
  links   : Obsidian のノートが埋め込む・リンクする文書 (Office・PDF・メール)・図・画像の場所と、Web のリンクを調べる
  check   : 設定と、PDF に必要な pypdf の確認

読んでよいファイルは、作業フォルダの中と、設定 (config.local.json) の roots の中だけ。書くのは .handoff/converted/ だけ。
元のファイルは変更しない。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

import convert_core as core  # noqa: E402
import pdf_images  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parents[1]
OUT_SUBDIR = Path(".handoff") / "converted"
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}

READ_BACK_TRIES = 3
READ_BACK_WAIT_SEC = 0.5


def read_back(path: Path) -> bytes:
    """書いた直後のファイルを読み直す。ウイルス対策や OneDrive が一瞬開いていて読めない (使用中) ことがあるので、少し待って 3 回まで試す。"""
    for attempt in range(READ_BACK_TRIES):
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if attempt == READ_BACK_TRIES - 1:
                raise
            time.sleep(READ_BACK_WAIT_SEC)
    raise PermissionError(str(path))




class ScopeError(core.ConvertError):
    pass


def load_roots(config_path: Path | None = None) -> list[str]:
    """読んでよい場所 (作業フォルダのほかに)。doc-convert の設定がなければ、file-finder の設定を使う。"""
    candidates = [config_path] if config_path else [SKILL_DIR / "config.local.json", SKILL_DIR.parent / "file-finder" / "config.local.json"]
    for candidate in candidates:
        if candidate and candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise core.ConvertError(f"設定ファイルを読めません: {candidate}: {exc}") from exc
            roots = data.get("roots", [])
            if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
                raise core.ConvertError(f"設定ファイルの roots は、文字列の配列にしてください: {candidate}")
            return [r for r in roots if r.strip()]
    return []


def norm(path: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def is_within(path: str, root: str) -> bool:
    path, root = norm(path), norm(root)
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def check_input(raw: str, cwd: Path, roots: list[str]) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = cwd / path
    if not path.exists():
        raise core.ConvertError(f"ファイルがありません: {raw}")
    allowed = [str(cwd), *roots]
    if not any(is_within(str(path), root) for root in allowed):
        hint = "スキルのフォルダに cd していたら、作業フォルダに戻り、run.bat (run.sh) をフルパスで実行し直す。" if (cwd / "scripts" / "convert_cli.py").is_file() else ""
        raise ScopeError(f"'{raw}' は、読んでよい場所の外です (作業フォルダ {cwd} と、設定の roots の中だけ)。{hint}利用者が示したファイルなら、スキル local-copy で写し、写しのパスを渡してください。それ以外は、そのまま報告してください")
    return path


def safe_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    cleaned = cleaned[:80].rstrip(" .") or "document"
    if cleaned.split(".")[0].upper() in RESERVED:
        cleaned = "_" + cleaned
    return cleaned


PATH_BUDGET = 245  # Windows のパスの上限 (260 文字) に、_2 などを付ける余裕を残す。OneDrive の下は、フォルダだけで長くなる
ATTACH_RESERVE = 45  # 変換した .md の名前から作る「_添付/」と、その中の添付の名前の分


def fit_stem(directory: Path, stem: str, tail: str, reserve: int = 0) -> str:
    """directory/stem+tail が PATH_BUDGET に収まるように、stem を短くする (reserve: その下に作るものの分)。"""
    room = PATH_BUDGET - len(str(directory.resolve())) - 1 - len(tail) - reserve
    return stem[: max(room, 12)].rstrip(" .") or stem[:12]


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    stem, suffix = filename[: -len(".md")], ".md"
    number = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{number}{suffix}"
        number += 1
    return candidate


def safe_file_name(name: str) -> str:
    """添付の名前を、拡張子を保ったまま安全な名前にする (フォルダの区切り・予約名を除く)。"""
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem or len(ext) > 10:
        stem, ext = base, ""
    stem = stem[:70].rstrip(" .") or "attachment"
    if stem.split(".")[0].upper() in RESERVED:
        stem = "_" + stem
    return f"{stem}.{ext}" if ext else stem


def unique_file(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    stem, dot, ext = filename.rpartition(".")
    if not dot:
        stem, ext = filename, ""
    number = 2
    while candidate.exists():
        candidate = directory / (f"{stem}_{number}.{ext}" if ext else f"{stem}_{number}")
        number += 1
    return candidate


def save_attachments(files: list[tuple[str, bytes]], directory: Path) -> list[tuple[Path, bytes]]:
    number = 2
    base = directory
    while directory.exists():
        directory = base.with_name(f"{base.name}_{number}")
        number += 1
    directory.mkdir(parents=True)
    saved = []
    for name, data in files:
        stem, dot, ext = safe_file_name(name).rpartition(".")
        if not dot:
            stem, ext = ext, ""
        tail = f".{ext}" if ext else ""
        target = unique_file(directory, fit_stem(directory, stem, tail) + tail)
        target.write_bytes(data)
        saved.append((target, data))
    return saved


VERIFY_FAILED = 6  # 書いた後の検査で、問題が見つかった
IMAGE_MAGIC = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def report_check(problems: list[str], ok_text: str, out: TextIO) -> int:
    """書いたファイルを読み直して確かめた結果を、最後の行に書く。問題があれば、終了コード 6。"""
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {ok_text}\n")
    return 0


def check_written(path: Path, expected: bytes, label: str) -> list[str]:
    try:
        return [] if read_back(path) == expected else [f"{label} の中身が、書いたものと違います"]
    except OSError as exc:
        return [f"{label} を読み直せません ({exc})"]


def build_options(args: argparse.Namespace) -> core.Options:
    options = core.Options(max_rows=args.max_rows, include_hidden=args.include_hidden, pages=args.pages)
    if args.sheets:
        options.sheets = [s for s in args.sheets.split(",") if s.strip()]
    return options


def cmd_convert(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    source = check_input(args.file, cwd, roots)
    source_digest = digest(source)
    result = core.convert_file(source, build_options(args))
    directory = cwd / OUT_SUBDIR
    directory.mkdir(parents=True, exist_ok=True)
    target = unique_path(directory, fit_stem(directory, safe_name(source.name), ".md", ATTACH_RESERVE) + ".md")
    header = f"<!-- 変換元: {source} / 変換: doc-convert (自動) / 元のファイルは変更していません -->\n\n"
    text = header + result.markdown
    target.write_text(text, encoding="utf-8", newline="\n")
    shown = target.relative_to(cwd).as_posix()
    meta = getattr(args, "meta", {})
    meta.update({"source": str(source), "markdown": shown, "kind": result.kind, "units": result.units, "unit_label": result.unit_label,
                 "chars": len(text), "attachments": [], "attachment_count": len(result.files), "notes": list(result.notes)})
    out.write(f"変換しました: {shown}\n")
    out.write(f"種類: {result.kind} / {result.units:,} {result.unit_label} / {len(text.splitlines()):,} 行 / {len(text):,} 文字\n")
    headings = core.outline(text)
    if headings:
        out.write("目次 (行番号: 見出し。必要な部分だけ read の offset / limit で読む):\n")
        for number, line in headings:
            out.write(f"  {number}: {line}\n")
    saved: list[tuple[Path, bytes]] = []
    if result.files and args.attachments:
        saved = save_attachments(result.files, directory / (target.name[: -len(".md")] + "_添付"))
        out.write(f"添付を取り出しました ({len(saved)} 個。Office・PDF・メールは convert、画像は read で読む):\n")
        for path, _ in saved:
            out.write(f"  {path.relative_to(cwd).as_posix()}\n")
            meta["attachments"].append(path.relative_to(cwd).as_posix())
    elif result.files:
        out.write(f"添付: {len(result.files)} 個 (取り出すには --attachments)\n")
    for note in result.notes:
        if args.attachments and "--attachments" in note:
            continue  # 取り出したので、案内は要らない
        out.write(f"注意: {note}\n")
    if len(result.markdown.strip()) == 0:
        out.write("注意: 変換結果が空です\n")
        meta["notes"].append("変換結果が空です")
        return 4
    problems = check_written(target, text.encode("utf-8"), "変換した .md")
    for path, data in saved:
        problems += check_written(path, data, f"添付 {path.name}")
    if digest(source) != source_digest:
        problems.append("元のファイルが、変換の間に変わっています")
    extra = f"、添付 {len(saved)} 個も同じ中身" if saved else ""
    return report_check(problems, f"{shown} を読み直して書いた中身と同じ{extra}。元のファイルは変わっていない", out)


def cmd_info(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    source = check_input(args.file, cwd, roots)
    lines = core.inspect_file(source)
    for line in lines:
        out.write(line + "\n")
    meta = getattr(args, "meta", {})
    meta.update({"source": str(source), "kind": source.suffix.lower()[1:], "lines": lines})
    if source.suffix.lower() in (".xlsx", ".xlsm"):
        meta["sheets"] = core.sheet_list(source)
    return 0


IMAGES_MAX_PAGES = 50
READ_LIMIT_BYTES = 20 * 1024 * 1024  # read がモデルに渡せる画像の大きさ (公式の tools ページ)


def new_directory(base: Path) -> Path:
    directory, number = base, 2
    while directory.exists():
        directory = base.with_name(f"{base.name}_{number}")
        number += 1
    directory.mkdir(parents=True)
    return directory


def cmd_images(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    source = check_input(args.file, cwd, roots)
    if source.suffix.lower() in core.OFFICE_MEDIA_PREFIX:
        return office_images(source, cwd, out, getattr(args, "meta", {}))
    if source.suffix.lower() != ".pdf":
        raise core.ConvertError("images は PDF と Word・PowerPoint・Excel だけです (画像のファイルは、そのまま read で見る)")
    meta = getattr(args, "meta", {})
    meta.update({"source": str(source), "images": []})
    reader = core._open_pdf(source)
    total = len(reader.pages)
    pages = core.parse_page_spec(args.pages, total) if args.pages else list(range(1, total + 1))
    if len(pages) > IMAGES_MAX_PAGES:
        out.write(f"注意: {len(pages)} ページのうち、先頭の {IMAGES_MAX_PAGES} ページだけを調べます (続きは --pages {pages[IMAGES_MAX_PAGES]}-{pages[-1]} など)\n")
        pages = pages[:IMAGES_MAX_PAGES]
    result = pdf_images.extract(reader, pages)
    status = 0
    problems: list[str] = []
    if result.images:
        directory = new_directory(cwd / OUT_SUBDIR / (fit_stem(cwd / OUT_SUBDIR, safe_name(source.name), "_画像", 25) + "_画像"))
        counts: dict[int, int] = {}
        out.write(f"画像を取り出しました ({len(result.images)} 枚。1 枚ずつ read で開いて見る。見えたことだけを書く):\n")
        for image in result.images:
            counts[image.page] = counts.get(image.page, 0) + 1
            target = directory / f"p{image.page:03d}_{counts[image.page]}.{image.ext}"
            target.write_bytes(image.data)
            problems += check_written(target, image.data, target.name)
            if not image.data.startswith(IMAGE_MAGIC.get(image.ext, b"")):
                problems.append(f"{target.name} が、{image.ext} の画像の形になっていません")
            size = f"{len(image.data) / 1024:,.0f} KB" if len(image.data) >= 1024 else f"{len(image.data)} バイト"
            warn = " (20 MiB を超えるので read で開けない)" if len(image.data) > READ_LIMIT_BYTES else ""
            out.write(f"  ページ {image.page}: {target.relative_to(cwd).as_posix()} ({image.width}×{image.height}、{image.kind}、{size}){warn}\n")
            meta["images"].append({"path": target.relative_to(cwd).as_posix(), "page": image.page, "width": image.width, "height": image.height})
    else:
        out.write("取り出せる画像はありませんでした\n")
        status = 4
    if result.no_image_pages:
        out.write(f"画像の無いページ: {core._compact(result.no_image_pages)} (文字や線で描かれたページ。文字は convert で読む。線で描かれた図は取り出せない)\n")
    if result.skipped_small:
        out.write(f"小さな画像 {result.skipped_small} 枚 (ロゴ・飾りなど) は飛ばしました\n")
    for page, reason in result.unsupported:
        out.write(f"取り出せなかった: ページ {page}: {reason}\n")
    if result.unsupported:
        out.write("取り出せなかったページは「未確認」とし、要るなら、そのページを画像 (PNG など) にしてもらうよう人に頼む\n")
    if result.images:
        return report_check(problems, f"{len(result.images)} 枚を読み直し、書いた中身と同じで、画像の形 (PNG・JPEG) になっている", out)
    return status


def office_images(source: Path, cwd: Path, out: TextIO, meta: dict) -> int:
    """Word・PowerPoint・Excel の中の画像を、.handoff/converted/<元の名前>_画像/ に取り出す。"""
    digest_before = digest(source)
    images, notes = core.office_images(source)
    meta.update({"source": str(source), "images": [], "notes": notes})
    problems: list[str] = []
    if images:
        directory = new_directory(cwd / OUT_SUBDIR / (fit_stem(cwd / OUT_SUBDIR, safe_name(source.name), "_画像", 25) + "_画像"))
        out.write(f"画像を取り出しました ({len(images)} 枚。1 枚ずつ read で開いて見る。見えたことだけを書く):\n")
        for image in images:
            target = unique_file(directory, safe_file_name(image.name))
            target.write_bytes(image.data)
            problems += check_written(target, image.data, target.name)
            where = f"スライド {image.slide}: " if image.slide else ""
            out.write(f"  {where}{target.relative_to(cwd).as_posix()} ({len(image.data) / 1024:,.0f} KB)\n")
            meta["images"].append({"path": target.relative_to(cwd).as_posix(), "slide": image.slide})
    else:
        out.write("取り出せる画像はありませんでした\n")
    for note in notes:
        out.write(f"注意: {note}\n")
    if digest(source) != digest_before:
        problems.append("元のファイルが、取り出しの間に変わっています")
    if not images and not problems:
        return 4
    return report_check(problems, f"{len(images)} 枚を読み直し、書いた中身と同じ。元のファイルは変わっていない", out)


LINK_WIKI = re.compile(r"!?\[\[([^\]|#^]+?)(?:[#^][^\]|]*)?(?:\|[^\]]*)?\]\]")
LINK_MD = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
DIAGRAM_SUFFIXES = (".excalidraw.md", ".excalidraw", ".drawio.svg", ".dio.svg", ".drawio", ".dio")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")


def link_category(name: str) -> str | None:
    low = name.lower()
    if low.endswith(DIAGRAM_SUFFIXES):
        return "diagram"
    if low.endswith(IMAGE_SUFFIXES):
        return "image"
    if low.endswith("winmail.dat") or Path(low).suffix in core.CONVERTERS:
        return "document"
    if Path(low).suffix in core.LEGACY:
        return "legacy"
    return None


def find_vault(start: Path) -> Path | None:
    for candidate in [start, *start.parents]:
        if (candidate / ".obsidian").is_dir():
            return candidate
    return None


def file_url_path(url: str) -> str:
    """file: の URL → パス。file:///C:/a → C:/a、file://C:/a → C:/a、file:///Users/a → /Users/a、file://server/share → //server/share。"""
    rest = url[len("file:"):]
    if rest.startswith("////"):
        return "//" + rest.lstrip("/")
    if rest.startswith("///"):
        path = rest[3:]
        return path if re.match(r"[A-Za-z]:", path) else "/" + path
    if rest.startswith("//"):
        if re.match(r"//[A-Za-z]:[/\\]", rest):  # file://C:/a (スラッシュが 2 つ)。C: はサーバー名ではなくドライブ
            return rest[2:]
        return rest
    return rest


WEB_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>", re.IGNORECASE)
WEB_BARE = re.compile(r"(?<![(<\[\"'=/])https?://[A-Za-z0-9\-._~:/?#@!$&*+,;=%]+", re.IGNORECASE)  # 日本語の手前で切る
CODE_BLOCK = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


def web_category(url: str) -> str:
    """Web のリンクの種類: ファイル (Office・PDF・メール) を指すなら webfile、それ以外は web。"""
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    return "webfile" if link_category(path.rsplit("/", 1)[-1]) in ("document", "legacy") else "web"


def web_links(text: str) -> list[str]:
    """Markdown のリンク・<URL>・本文にそのまま書かれた URL (http・https)。コードの中は除く。"""
    text = CODE_BLOCK.sub(" ", text)
    urls = [m.group(1).strip("<>") for m in LINK_MD.finditer(text) if re.match(r"(?i)<?https?://", m.group(1))]
    urls += [m.group(1) for m in WEB_AUTOLINK.finditer(text)]
    urls += [m.group(0).rstrip(".,;:!?。、」』）") for m in WEB_BARE.finditer(text)]
    return list(dict.fromkeys(urls))


def note_links(text: str) -> list[tuple[str, str]]:
    """ノートの本文 → [(書かれた名前, 種類)]。wiki リンク、Markdown のリンク (相対パス・file:///)、Web のリンク。"""
    found: list[tuple[str, str]] = []
    for match in LINK_WIKI.finditer(text):
        name = match.group(1).strip()
        if name.lower().endswith(".excalidraw"):
            name += ".md"
        category = link_category(name)
        if category:
            found.append((name, category))
    for match in LINK_MD.finditer(text):
        target = match.group(1).strip("<>")
        if re.match(r"(?i)(https?|mailto|obsidian):", target):
            continue
        target = urllib.parse.unquote(target)
        if target.lower().startswith("file:"):
            target = file_url_path(target)
        category = link_category(target)
        if category:
            found.append((target, category))
    found += [(url, web_category(url)) for url in web_links(text)]
    return list(dict.fromkeys(found))


FENCE = re.compile(r"^\s*(```|~~~)")
FILES_DEFAULT = "http://127.0.0.1:8001"


def local_links(text: str) -> list[tuple[int, str, list[str]]]:
    """リンク切れを調べる対象: [(行番号, 書かれた形, 探す名前の候補)]。ノート・添付・図・画像 (Web と、コードの中は除く)。"""
    found: list[tuple[int, str, list[str]]] = []
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = re.sub(r"`[^`]*`", " ", line)
        for match in LINK_WIKI.finditer(line):
            name = match.group(1).strip()
            if not name:
                continue
            if name.lower().endswith(".excalidraw"):
                name += ".md"
            candidates = [name] if name.lower().endswith(".md") or link_category(name) else [name + ".md", name]
            found.append((number, match.group(0), candidates))
        for match in LINK_MD.finditer(line):
            target = match.group(1).strip("<>")
            if not target or target.startswith("#") or re.match(r"(?i)[a-z][a-z0-9+.-]+:", target) and not target.lower().startswith("file:"):
                continue  # Web・mailto・obsidian: などと、ノートの中の見出しへのリンク
            target = urllib.parse.unquote(target.split("#", 1)[0])
            if target.lower().startswith("file:"):
                target = file_url_path(target)
            if target:
                found.append((number, target, [target] if Path(target).suffix else [target + ".md", target]))
    return found


def files_base_url() -> str:
    """エコシステムのファイルマネージャーの場所 (app-ecosystem の設定。無ければ既定)。この PC の URL だけを使う。"""
    config = SKILL_DIR.parent / "app-ecosystem" / "config.local.json"
    try:
        url = str(json.loads(config.read_text(encoding="utf-8-sig")).get("apps", {}).get("files") or "")
    except (OSError, ValueError, AttributeError):
        url = ""
    return url.rstrip("/") if re.match(r"https?://(127\.0\.0\.1|localhost)(:\d+)?/?$", url) else FILES_DEFAULT


def note_urls(note: Path) -> tuple[str, str]:
    """(ノートを開く URL, ノートのフォルダの URL)。ファイルマネージャーの ?path=&open_file=&open_mode=web。"""
    base = files_base_url()
    folder = urllib.parse.quote(str(note.parent), safe="")
    return (f"{base}/?path={folder}&open_file={urllib.parse.quote(str(note), safe='')}&open_mode=web", f"{base}/?path={folder}")


def resolve_link(name: str, note: Path, vault: Path, index: dict[str, list[Path]] | None) -> list[Path]:
    raw = Path(name)
    if raw.is_absolute() or re.match(r"[A-Za-z]:[\\/]", name) or name.startswith("//"):
        return [raw] if raw.is_file() else []
    for base in (note.parent, vault):
        candidate = base / name
        if candidate.is_file():
            return [candidate]
    if index is None:
        return []
    return index.get(raw.name.lower(), [])


def build_index(vault: Path, names: set[str]) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = {n: [] for n in names}
    for directory, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "node_modules"]
        for filename in filenames:
            if filename.lower() in index:
                index[filename.lower()].append(Path(directory) / filename)
    return index


def cmd_links(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    note = check_input(args.note, cwd, roots)
    if not note.is_file():
        raise core.ConvertError(f"ファイルではありません: {args.note}")
    text = core.decode_text(note.read_bytes())
    links = note_links(text)
    vault = find_vault(note.resolve().parent) or cwd
    checks = local_links(text)
    local = [(n, c) for n, c in links if not c.startswith("web")]
    unresolved = {Path(n).name.lower() for n, _ in local if not resolve_link(n, note, vault, None)}
    unresolved |= {Path(c).name.lower() for _, _, cands in checks for c in cands if not resolve_link(c, note, vault, None)}
    index = build_index(vault, unresolved) if unresolved else {}
    broken = [(number, written) for number, written, cands in checks if not any(resolve_link(c, note, vault, index) for c in cands)]
    if not links and not broken:
        out.write(f"{note.name}: 文書・図・画像の埋め込み・リンクはありません。リンク切れ: なし\n")
        return 0
    groups = {
        "document": "文書 (doc-convert の convert で読む)",
        "diagram": "図 (diagram-reader の describe で読む)",
        "image": "画像 (read で開いて見る)",
        "legacy": "古い形式 (変換できない。Office で新しい形式に保存し直してもらう)",
        "web": "Web のページ (スキル browser-session で open → text で読む。ログインは人に頼む)",
        "webfile": "Web の上のファイル (browser-session の download <URL> で保存し、出たパスを convert で読む)",
    }
    out.write(f"{note.name}: 埋め込み・リンク {len(links)} 個\n")
    for category, title in groups.items():
        items = [n for n, c in links if c == category]
        if not items:
            continue
        out.write(f"{title}:\n")
        if category.startswith("web"):
            out.writelines(f"  {url}\n" for url in items)
            continue
        for name in items:
            hits = resolve_link(name, note, vault, index)
            if not hits:
                out.write(f"  {name}: 見つかりません (リンク切れ)\n")
            for hit in hits[:3]:
                inside = any(is_within(str(hit), root) for root in [str(cwd), *roots])
                shown = hit.resolve().relative_to(cwd).as_posix() if is_within(str(hit), str(cwd)) else str(hit)
                out.write(f"  {name}: {shown}" + ("" if inside else " (読んでよい場所の外。読めない)") + "\n")
            if len(hits) > 3:
                out.write(f"  {name}: ほか {len(hits) - 3} 個 (同じ名前)\n")
    if links:
        out.write("中身は、表示されたパスで読む (文書は run.bat convert <パス>)\n")
    if broken:
        opener, folder = note_urls(note.resolve())
        out.write(f"リンク切れ {len(broken)} 個 (ユーザーに報告する。直すのはユーザーなので、自分では直さない):\n")
        out.writelines(f"  {number} 行目: {written}\n" for number, written in broken)
        out.write(f"  ノートを開く (ファイルマネージャー): {opener}\n")
        out.write(f"  ノートのフォルダ (ファイルマネージャー): {folder}\n")
    else:
        out.write("リンク切れ: なし\n")
    if any(c.startswith("web") for _, c in links):
        out.write("Web のリンクは、ブラウザのログインが要るので、Web を取得する道具 (webfetch など) ではなく、スキル browser-session で読む\n")
    return 0


def cmd_check(cwd: Path, roots: list[str], out: TextIO) -> int:
    out.write(f"Python: {sys.version.split()[0]}\n")
    out.write("読んでよい場所: 作業フォルダ (" + str(cwd) + ")" + "".join(f", {r}" for r in roots) + "\n")
    if not roots:
        out.write("  (roots は未設定: 作業フォルダの外のファイルは読めません。必要なら config.local.json を作る)\n")
    try:
        import pypdf  # noqa: F401
        out.write(f"pypdf: あり ({pypdf.__version__}) → PDF を変換できます\n")
        status = 0
    except ImportError:
        out.write("pypdf: なし → PDF は変換できません (Word / Excel / PowerPoint / CSV は可)\n")
        out.write("  入れ方: ハーネスのフォルダで .venv\\Scripts\\python -m pip install --require-hashes -r requirements.lock\n")
        status = 3
    out.write("対応: " + ", ".join(core.SUPPORTED) + " (メールと RTF は標準ライブラリだけで読む)\n")
    out.write("未対応: " + ", ".join(core.LEGACY) + " (Office で開いて新しい形式に保存し直す)\n")
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="convert_cli", description="文書を Markdown にする (読み取り専用。書くのは .handoff/converted/ だけ)")
    sub = parser.add_subparsers(dest="command", required=True)
    convert = sub.add_parser("convert", help="Markdown にして .handoff/converted/ に保存する")
    convert.add_argument("file")
    convert.add_argument("--pages", help="PDF: 変換するページ (例: 1-5,8)")
    convert.add_argument("--sheets", help="Excel: 変換するシート名 (カンマ区切り)")
    convert.add_argument("--include-hidden", action="store_true", help="Excel: 非表示のシートも変換する")
    convert.add_argument("--max-rows", type=int, default=500, help="表 1 つあたりの最大行数 (既定 500)")
    convert.add_argument("--attachments", action="store_true", help="メール: 添付を .handoff/converted/<元の名前>_添付/ に取り出す")
    convert.add_argument("--json", action="store_true", help="結果を 1 つの JSON で出す (ほかのスクリプトから呼ぶとき)")
    info = sub.add_parser("info", help="構成 (ページ数・シート名・スライド数・メールの件名と添付) だけを調べる")
    info.add_argument("file")
    info.add_argument("--json", action="store_true", help="結果を 1 つの JSON で出す (Excel はシートの一覧つき)")
    images = sub.add_parser("images", help="PDF のページの画像 (スキャンしたページ) と、Word・PowerPoint・Excel の中の画像を .handoff/converted/<元の名前>_画像/ に取り出す")
    images.add_argument("file")
    images.add_argument("--json", action="store_true", help="結果を 1 つの JSON で出す")
    images.add_argument("--pages", help="調べるページ (例: 3-5,8。既定は全部、最大 50 ページ)")
    links = sub.add_parser("links", help="ノートが埋め込む・リンクする文書・図・画像の場所を調べる")
    links.add_argument("note")
    sub.add_parser("check", help="設定と pypdf の確認")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None, config_path: Path | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    if getattr(args, "json", False):
        return run_json(args, work, config_path, out)
    return main_dispatch(args, work, config_path, out, err)


def main_dispatch(args: argparse.Namespace, work: Path, config_path: Path | None, out: TextIO, err: TextIO) -> int:
    try:
        roots = load_roots(config_path)
        if args.command == "convert":
            if args.max_rows < 1 or args.max_rows > 5000:
                raise core.ConvertError("--max-rows は 1〜5000 にしてください")
            return cmd_convert(args, work, roots, out)
        if args.command == "info":
            return cmd_info(args, work, roots, out)
        if args.command == "images":
            return cmd_images(args, work, roots, out)
        if args.command == "links":
            return cmd_links(args, work, roots, out)
        return cmd_check(work, roots, out)
    except core.ConvertError as exc:
        err.write(f"エラー: {exc}\n")
        return 3 if isinstance(exc, ScopeError) else 2
    except OSError as exc:  # 他のアプリ (Word など) が開いていて読めない、書き込めない、など
        err.write(f"エラー: ファイルを読み書きできません (他のアプリで開いている可能性があります): {exc}\n")
        return 2


def run_json(args: argparse.Namespace, work: Path, config_path: Path | None, out: TextIO) -> int:
    """--json: ふだんの画面の出力を "output" に入れ、取り出したもの (保存先・添付・シート・画像) と一緒に、1 つの JSON で出す。
    ほかのスクリプト (Obsidian のスキル mail-to-note など) が、画面の文を解析せずに結果を使うため。エラーも JSON の "error" に入る。"""
    args.json = False
    args.meta = {}
    buffer, errors = io.StringIO(), io.StringIO()
    code = main_dispatch(args, work, config_path, buffer, errors)
    lines = buffer.getvalue().splitlines()
    check = next((line for line in reversed(lines) if line.startswith("検査: ")), "")
    payload = {"command": args.command, "exit_code": code, "error": errors.getvalue().strip(), "check": check, **args.meta, "output": buffer.getvalue()}
    out.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
