"""LLM wiki (コンフィグの ~/.config/opencode/wiki/) を、決まった形で育てる補助コマンド (スキル llm-wiki から呼ぶ)。

wiki は、どの作業フォルダから呼んでも同じ 1 つ (1.9.0。以前は Vault の 20_wiki/)。置き場所は環境変数 OPENCODE_WIKI_DIR で変えられる。
原典は絶対パスで出典に残す (どのフォルダから点検しても、たどれるように)。Vault の中で呼んだときだけ、[[ノート]] を Vault から探して絶対パスに直す。

Karpathy の LLM Wiki と、Anthropic の「The components of agent memory」(2026-11-06) の考え方に合わせた。
原典 (ノート・資料) は読むだけで、AI が wiki のページ (原典への地図) を書き、目次と記録を保つ。

  init     : wiki のフォルダに目次 (index.md) と記録 (log.md) を作る (あれば何もしない)。--purpose で目的を書く
  show     : 目次と、最近の記録を見せる (質問に答える前に読む)。--title でページの中身を見せる (読み取りだけ)
  search   : wiki のページを語で探す (名前・要約・本文。読み取りだけ)
  draft    : 既存のページの本文を、直すための下書き (.handoff/wiki/) に書き出す
  put      : 下書きから、ページを作る・直す (--update)。目次を作り直し、記録に 1 件足す (--dry-run は確かめるだけ)
  retire   : 重複したページを、残すページへの案内に置き換える (削除はしない)
  log      : 記録に 1 件足す (整理・質問の答えなど)
  lint     : wiki を点検する (古い・切れたリンク・引用の食い違い・重複・大きすぎ・孤立。読み取りだけ)
  reindex  : 目次の一覧を、ページから作り直す

書くのは wiki のフォルダ (前の版は その中の .backup/) と、作業フォルダの .handoff/wiki/ だけ。原典・人物ノート・知識ノートは書き換えない。削除はしない。
書いた後に読み直し、最後の行に「検査: OK / NG」を出す (NG は終了コード 6)。標準ライブラリだけで動く。
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import os
import re
import shutil
import sys
import time
import unicodedata
from pathlib import Path
from typing import TextIO

WIKI_ENV = "OPENCODE_WIKI_DIR"
BACKUP_DIR = ".backup"
PEOPLE_ENV = "OPENCODE_PEOPLE_DIR"  # 1.13.0: 人物ノートはコンフィグの people/ (スキル people と同じ決め方)
KNOWLEDGE_DIR = "99_knowledge"
SUMMARY_DIR = "10_summary"
INDEX, LOG = "index.md", "log.md"
TYPES = {"テーマ": "案件・製品・設備・用語・手順など、1 つの話題", "資料": "条件・数値の多い 1 つの重要な資料", "まとめ": "比較・分析・質問の答え",
         "教わったこと": "資料に無く、利用者に教わった用語・略称・社内の決まり・案件の事情 (出典は利用者)"}
TAUGHT = "教わったこと"  # 1.13.0: 知識ノート (99_knowledge/) をまとめた。出典は「利用者 (日付)」。聞かずに入れ、根拠にしてよい
USER_SOURCE_RE = re.compile(r"^\s*[-*]\s+利用者(?:\s*[(（]\s*(\d{4}-\d{2}-\d{2})[^)）]*[)）])?")
RETIRED = "統合済み"
MARKER = "<!-- ここから下は、スキル llm-wiki のスクリプトが作り直す。手で直さない -->"
PURPOSE_PLACEHOLDER = "(この wiki で何を大事にするか。人が書き換えてよい。例: 契約の条件と数値は、原文どおりに引く)"
MAX_PAGE_CHARS = 6000  # 1 ページの本文の上限。原典より大きい wiki は、何も抽象化していない (Anthropic の記事の「地図」の話)
SMALL_PAGE_CHARS = 1500  # これより小さいページは、原典より大きくても知らせない (短い原典の要点と出典で、すぐ越えるため)
MAX_SUMMARY_CHARS = 80
MAX_BODY_BYTES = 2_000_000
MAX_SCAN_BYTES = 2_000_000
TEXT_SUFFIXES = {".md", ".txt", ".csv", ".tsv", ".json", ".log"}
SKIP_DIRS = {"node_modules"}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
LINK_RE = re.compile(r"!?\[\[([^\]|#^]+)")
QUOTE_RE = re.compile(r"「([^「」\n]{3,120})」")
LOG_HEAD_RE = re.compile(r"(?m)^## \[(\d{4}-\d{2}-\d{2})\] (\S+) \| (.+)$")
SOURCES_HEAD_RE = re.compile(r"(?m)^## 出典[ \t]*$")
VERIFY_FAILED = 6
READ_BACK_TRIES = 3
READ_BACK_WAIT_SEC = 0.5


class WikiError(Exception):
    """利用者に見せてよいメッセージ。"""


# ---------------------------------------------------------------- ファイルの読み書き

def read_back_text(path: Path) -> str:
    """書いた直後のファイルを読み直す (ウイルス対策や OneDrive が一瞬開いていることがあるので、3 回まで試す)。"""
    for attempt in range(READ_BACK_TRIES):
        try:
            return path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        except PermissionError:
            if attempt == READ_BACK_TRIES - 1:
                raise
            time.sleep(READ_BACK_WAIT_SEC)
    raise PermissionError(str(path))


def read_text(path: Path, limit: int = MAX_SCAN_BYTES) -> str:
    try:
        return path.read_bytes()[:limit].decode("utf-8", "replace").lstrip("﻿").replace("\r\n", "\n")
    except OSError:
        return ""


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def stamp(now: dt.datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M:%S")


def parse_stamp(value: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.strptime((value or "").strip().strip("'\""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def is_within(path: Path, root: Path) -> bool:
    path_s, root_s = os.path.normcase(str(path)), os.path.normcase(str(root))
    return path_s == root_s or path_s.startswith(root_s.rstrip("\\/") + os.sep)


def find_vault(start: Path) -> Path | None:
    """いまのフォルダから上へたどった Vault (.obsidian のある場所)。無ければ None (wiki は Vault が無くても使える)。"""
    for candidate in [start, *start.parents]:
        if (candidate / ".obsidian").is_dir():
            return candidate
    return None


def config_home() -> Path:
    """OpenCode のコンフィグの親 (OpenCode と同じく XDG_CONFIG_HOME、無ければ ~/.config)。"""
    raw = os.environ.get("XDG_CONFIG_HOME")
    return Path(os.path.expanduser(raw)) if raw else Path.home() / ".config"


def people_root() -> Path:
    override = os.environ.get(PEOPLE_ENV)
    if override:
        return Path(os.path.expanduser(override)).resolve()
    return (config_home() / "opencode" / "people").resolve()


def person_note(name: str) -> Path | None:
    """同じ名前の人物ノート (空白などを除いて比べる)。無ければ None。"""
    folder = people_root()
    if not folder.is_dir():
        return None
    key = norm(name)
    return next((p for p in sorted(folder.glob("*.md")) if norm(p.stem) == key), None)


def wiki_root() -> Path:
    override = os.environ.get(WIKI_ENV)
    if override:
        return Path(os.path.expanduser(override)).resolve()
    return (config_home() / "opencode" / "wiki").resolve()


def safe_title(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f#^\[\]]', "_", title).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].rstrip(" .")
    if not cleaned:
        raise WikiError("題名が空です")
    if cleaned.split(".")[0].upper() in RESERVED:
        cleaned = "_" + cleaned
    if cleaned.lower() in ("index", "log"):
        raise WikiError(f"題名 '{cleaned}' は、目次・記録の名前なので使えません")
    return cleaned


def norm(text: str) -> str:
    return re.sub(r"[\s_\-・、,，()（）]", "", unicodedata.normalize("NFKC", text)).lower()


def squash(text: str) -> str:
    """引用の照合用: NFKC、空白と読点・カンマ・中黒を除く (表記の揺れで誤って知らせないため)。"""
    return re.sub(r"[\s、,，・]", "", unicodedata.normalize("NFKC", text))


# ---------------------------------------------------------------- frontmatter

def split_front(text: str) -> tuple[dict[str, str], str]:
    """(frontmatter の 1 行の値, 本文)。frontmatter が無ければ ({}, 全文)。"""
    match = re.match(r"---[ \t]*\n(.*?\n)?---[ \t]*(\n|$)", text, re.S)
    if not match:
        return {}, text
    values = {m.group(1): m.group(2).strip() for m in re.finditer(r"(?m)^([A-Za-z_][A-Za-z0-9_]*):[ \t]*(.*)$", match.group(1) or "")}
    return values, text[match.end():]


def unquote(value: str | None) -> str:
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].replace('\\"', '"')
    return value


def yaml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_page(created: str, updated: str, kind: str, summary: str, body: str, status: str = "") -> str:
    lines = ["---", f"created: {created}", f"updated: {updated}", f"wiki_type: {kind}", f"summary: {yaml_str(summary)}"]
    if status:
        lines.append(f"wiki_status: {status}")
    lines += ["ai_generated: opencode", "ai_reviewed: false", "tags:", "---", "", body.strip("\n"), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- Vault の中のノート

class Vault:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._index: dict[str, list[Path]] | None = None

    def index(self) -> dict[str, list[Path]]:
        """Vault のファイル名 (小文字。.md は拡張子なしも) → パス。ドットで始まるフォルダーは見ない。"""
        if self._index is None:
            found: dict[str, list[Path]] = {}
            for dirpath, dirnames, filenames in os.walk(self.root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
                for name in sorted(filenames):
                    low, path = name.lower(), Path(dirpath) / name
                    found.setdefault(low, []).append(path)
                    if low.endswith(".md"):
                        found.setdefault(low[:-3], []).append(path)
            self._index = found
        return self._index

    def resolve(self, target: str) -> Path | None:
        """[[リンク]] の文字 → Vault のファイル。フォルダつき (01_data/a/ノート) なら、そのパスに合うものを選ぶ。"""
        cleaned = target.strip().replace("\\", "/")
        base = cleaned.rsplit("/", 1)[-1].lower()
        candidates = self.index().get(base, [])
        if "/" in cleaned:
            tail = cleaned.lower().removesuffix(".md")
            candidates = [p for p in candidates if p.relative_to(self.root).as_posix().lower().removesuffix(".md").endswith(tail)]
        return candidates[0] if candidates else None

    def top(self, path: Path) -> str:
        try:
            parts = path.resolve().relative_to(self.root).parts
        except ValueError:
            return ""
        return parts[0] if parts else ""

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def stem_in(self, folder: str, stem: str) -> Path | None:
        directory = self.root / folder
        if not directory.is_dir():
            return None
        key = norm(stem)
        for path in directory.rglob("*.md"):
            if norm(path.stem) == key:
                return path
        return None


class Store:
    """wiki のフォルダ (どこから呼んでも同じ) と、いまの作業フォルダ・Vault (あれば)。"""

    def __init__(self, wiki: Path, cwd: Path, vault: Vault | None) -> None:
        self.wiki = wiki
        self.cwd = cwd
        self.vault = vault

    def pages(self) -> list[Path]:
        if not self.wiki.is_dir():
            return []
        return sorted(p for p in self.wiki.glob("*.md") if p.name not in (INDEX, LOG))

    def page(self, target: str) -> Path | None:
        """[[リンク]] の文字 → wiki のページ (大文字小文字は区別しない)。"""
        name = target.strip().replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".md").lower()
        for path in self.pages():
            if path.stem.lower() == name:
                return path
        return None

    def in_wiki(self, path: Path) -> bool:
        return is_within(path.resolve(), self.wiki)

    def show(self, path: Path) -> str:
        """表示用のパス。wiki の中は wiki からの相対、ほかは絶対パス (/ 区切り)。"""
        resolved = path.resolve()
        if self.in_wiki(resolved):
            return "wiki/" + resolved.relative_to(self.wiki).as_posix()
        return resolved.as_posix()


def ai_unreviewed(path: Path) -> bool:
    """未レビューの AI のまとめか (ai_generated があり ai_reviewed が true でない、または 10_summary/)。99_knowledge/ は人の知識。"""
    parts = {p.lower() for p in path.resolve().parts}
    if KNOWLEDGE_DIR in parts or path.suffix.lower() != ".md":
        return False
    front, _ = split_front(read_text(path, 4096))
    reviewed = (front.get("ai_reviewed") or "").lower() in ("true", "yes")
    return (SUMMARY_DIR in parts or bool(front.get("ai_generated"))) and not reviewed


# ---------------------------------------------------------------- 本文の読み取り

def split_sources(body: str) -> tuple[str, str]:
    """(出典の節より前, 出典の節)。"""
    match = SOURCES_HEAD_RE.search(body)
    if not match:
        return body, ""
    rest = body[match.end():]
    end = re.search(r"(?m)^## ", rest)
    return body[: match.start()] + (rest[end.start():] if end else ""), rest[: end.start()] if end else rest


def source_items(section: str) -> list[str]:
    """出典の節の箇条書き 1 つずつの、指す先 ([[ノート]] の名前、`パス`、または そのままのパス)。"""
    items = []
    for line in section.splitlines():
        match = re.match(r"^\s*[-*]\s+(.+)$", line)
        if not match:
            continue
        text = match.group(1).strip()
        code = re.search(r"`([^`]+)`", text)
        link = LINK_RE.search(text)
        if link and not (code and code.start() < link.start()):
            items.append("[[" + link.group(1).strip() + "]]")
            continue
        target = code.group(1) if code else re.split(r"\s+[—–-]\s+|\s+\(", text)[0]
        if target.strip():
            items.append(target.strip())
    return list(dict.fromkeys(items))


def link_targets(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(1).strip() for m in LINK_RE.finditer(text) if m.group(1).strip()))


def resolve_source(item: str, store: Store) -> tuple[Path | None, str]:
    """出典の 1 つ → (ファイル, 問題)。問題が空なら使ってよい。"""
    if item.startswith("[["):
        name = item[2:-2]
        if store.page(name) is not None:
            return store.page(name), f"{item} は wiki のページです (出典は原典にする。wiki のページは本文で [[ ]] にする)"
        if store.vault is None:
            return None, f"{item} は Vault の中でしか探せません (原典は絶対パスで `C:/…/ノート.md` のように書く)"
        path = store.vault.resolve(name)
        if path is None:
            return None, f"{item} が Vault にありません"
    else:
        raw = Path(os.path.expanduser(item.strip().strip('"')))
        if raw.is_absolute():
            path = raw
        elif store.vault is not None and (store.vault.root / raw).exists():
            path = store.vault.root / raw
        else:
            path = store.cwd / raw
        if not path.exists():
            return None, f"{item} がありません"
    path = path.resolve()
    if store.in_wiki(path):
        return path, f"{item} は wiki のページです (出典は原典にする。wiki のページは本文で [[ ]] にする)"
    if ai_unreviewed(path):
        return path, f"{item} は未レビューの AI のまとめです (原典を読んで、原典を出典にする)"
    return path, ""


def with_sources(body: str, files: list[Path], users: list[str] | None = None) -> str:
    """出典の節を、絶対パスの箇条書きに直す (どのフォルダから点検しても、たどれるように)。利用者の出典は先頭に残す。"""
    main, _ = split_sources(body)
    lines = [f"- {u}" for u in users or []] + [f"- `{p.as_posix()}`" for p in dict.fromkeys(files)]
    return main.rstrip("\n") + "\n\n## 出典\n\n" + "\n".join(lines)


def page_info(path: Path) -> dict[str, str]:
    front, body = split_front(read_text(path))
    return {
        "name": path.stem, "type": front.get("wiki_type", ""), "summary": unquote(front.get("summary")),
        "status": front.get("wiki_status", ""), "created": front.get("created", ""), "updated": front.get("updated", ""),
        "reviewed": (front.get("ai_reviewed") or "").lower(), "body": body,
    }


# ---------------------------------------------------------------- 目次と記録

def index_list(store: Store) -> str:
    groups: dict[str, list[str]] = {kind: [] for kind in [*TYPES, RETIRED]}
    for path in store.pages():
        info = page_info(path)
        kind = RETIRED if info["status"] == "retired" else (info["type"] if info["type"] in TYPES else "テーマ")
        _, sources = split_sources(info["body"])
        day = info["updated"][:10] or "不明"
        groups[kind].append(f"- [[{info['name']}]] — {info['summary'] or '(要約なし)'} (出典 {len(source_items(sources))}・更新 {day})")
    parts = [MARKER, ""]
    for kind, lines in groups.items():
        if kind == RETIRED and not lines:
            continue
        parts += [f"## {kind} ({len(lines)})", "", *(lines or ["- (まだ無い)"]), ""]
    return "\n".join(parts)


def head_of_index(text: str) -> str:
    """目次の、人が書く部分 (印より前)。印が消えていれば、生成した見出しより前。"""
    if MARKER in text:
        return text[: text.index(MARKER)].rstrip("\n")
    match = re.search(r"(?m)^## (テーマ|資料|まとめ|教わったこと|統合済み) \(", text)
    return (text[: match.start()] if match else text).rstrip("\n")


def new_index(now: dt.datetime, purpose: str | None) -> str:
    return "\n".join(["---", f"created: {stamp(now)}", "ai_generated: opencode", "ai_reviewed: false", "tags:", "---", "",
                      "# LLM wiki の目次", "", "原典への地図。答えの根拠にはしない (ページの「出典」から原典を読んで確かめる)。", "",
                      "## 目的", "", purpose or PURPOSE_PLACEHOLDER, ""])


def new_log(now: dt.datetime) -> str:
    return "\n".join(["---", f"created: {stamp(now)}", "ai_generated: opencode", "ai_reviewed: false", "tags:", "---", "",
                      "# LLM wiki の記録", "", "追記だけ。見出しは `## [日付] 種類 | 題名` (種類: init / ingest / query / lint / retire)。", ""])


def ensure_wiki(store: Store, now: dt.datetime, purpose: str | None = None) -> list[str]:
    created = []
    store.wiki.mkdir(parents=True, exist_ok=True)
    if not (store.wiki / INDEX).exists():
        write_text(store.wiki / INDEX, new_index(now, purpose) + "\n" + index_list(store))
        created.append(INDEX)
    if not (store.wiki / LOG).exists():
        write_text(store.wiki / LOG, new_log(now))
        created.append(LOG)
    return created


def rebuild_index(store: Store) -> str:
    path = store.wiki / INDEX
    text = head_of_index(read_text(path)) + "\n\n" + index_list(store)
    write_text(path, text)
    return text


def append_log(store: Store, now: dt.datetime, op: str, title: str, lines: list[str]) -> str:
    entry = "\n".join([f"## [{now:%Y-%m-%d}] {op} | {title}", *[f"- {line}" for line in lines if line], ""])
    path = store.wiki / LOG
    current = read_text(path)
    write_text(path, current.rstrip("\n") + "\n\n" + entry)
    return entry


def report_check(problems: list[str], ok_text: str, out: TextIO) -> int:
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {ok_text}\n")
    return 0


# ---------------------------------------------------------------- コマンド

def cmd_init(store: Store, now: dt.datetime, purpose: str | None, out: TextIO) -> int:
    created = ensure_wiki(store, now, purpose)
    if not created:
        out.write(f"wiki ({store.wiki.as_posix()}) はもうあります (何も変えていません)。目的を変えるときは {store.show(store.wiki / INDEX)} の「目的」を edit で直す\n")
        return 0
    if INDEX in created and LOG in created:
        append_log(store, now, "init", "wiki を作った", [f"目的: {purpose}" if purpose else "目的: (未記入)"])
    out.write(f"作りました: {', '.join(store.show(store.wiki / c) for c in created)} (場所: {store.wiki.as_posix()})\n")
    problems = [f"{c} がありません" for c in (INDEX, LOG) if not (store.wiki / c).is_file()]
    if purpose and purpose not in read_text(store.wiki / INDEX):
        problems.append("目的が目次にありません")
    return report_check(problems, "目次と記録を読み直した", out)


def last_logs(store: Store, count: int) -> list[tuple[str, str, str]]:
    return LOG_HEAD_RE.findall(read_text(store.wiki / LOG))[-count:]


PROPOSE = (
    "答えの最後に(コーディング以外の依頼で、原典を読んで答えたとき。質問・調査・要約・照合のどれでも):\n"
    "  原典で分かった事実・条件・数値・経緯が wiki に無い(または食い違う)なら、次の形で 1 つ聞いて止める。書くのは了承の後。\n"
    "  **wiki に入れます:** [[ページ名]](新規 / 更新)\n"
    "  - 要点(条件・数値は原文どおり「」で)\n"
    "  出典: `原典のパス`\n"
    "  この内容で入れてよいですか?\n"
    "  聞かないのは: 原典を読んでいない・ささいな事・その場かぎり・wiki に同じことがある・この会話で断られた、のときだけ\n"
    "資料に無く利用者に教わったこと(用語・略称・社内の決まり・案件の事情)は、聞かずに --type 教わったこと(出典は - 利用者)で入れて報告する。根拠にしてよい\n"
)


def cmd_show(store: Store, now: dt.datetime, count: int, out: TextIO) -> int:
    if not (store.wiki / INDEX).is_file():
        out.write(f"LLM wiki はまだありません ({store.wiki.as_posix()}/{INDEX} が無い)。今回は file-finder の原典で答える。"
                  "wiki に何も無いので、原典で分かったことは、どれも入れる候補になる(了承されたら put が wiki を作る)\n\n")
        out.write(PROPOSE)
        return 0
    _, body = split_front(read_text(store.wiki / INDEX))
    out.write(f"場所: {store.wiki.as_posix()} (どのフォルダから呼んでも同じ wiki。ページの中身は show --title \"題名\" で読む)\n\n")
    out.write(body.replace(MARKER + "\n", "").strip("\n") + "\n")
    logs = last_logs(store, count)
    if logs:
        out.write(f"\n## 最近の記録 ({len(logs)} 件)\n")
        out.write("".join(f"- [{d}] {op} | {title}\n" for d, op, title in logs))
    lints = [d for d, op, _ in LOG_HEAD_RE.findall(read_text(store.wiki / LOG)) if op == "lint"]
    pages = len(store.pages())
    if pages >= 5:
        days = (now.date() - dt.date.fromisoformat(lints[-1])).days if lints else None
        if days is None or days >= 30:
            out.write(f"\nメモ: 最後の整理 (lint) から {'一度も整理していない' if days is None else f'{days} 日'}。頼まれたら、または答えた後に一言「整理できます」と伝える\n")
    out.write("\n使い方: 関係するページを show --title \"題名\" で読み、ページの「出典」から原典を読んで確かめてから答える (wiki は根拠にしない)\n\n")
    out.write(PROPOSE)
    return 0


def cmd_show_page(store: Store, titles: list[str], out: TextIO) -> int:
    """ページの中身。会社の設定では、作業フォルダの外 (コンフィグの wiki/) を read で開けないので、ここで出す。"""
    for number, title in enumerate(titles):
        info = page_info(find_page(store, title))
        kind = RETIRED if info["status"] == "retired" else info["type"]
        out.write(("\n" if number else "") + f"# [[{info['name']}]]\n種類: {kind} / 更新: {info['updated'] or info['created']} / 要約: {info['summary']}\n\n")
        out.write(info["body"].strip("\n") + "\n")
        if info["type"] != TAUGHT:
            out.write("\n(AI のまとめ。根拠にせず、出典の原典を読んで確かめてから答える)\n")
    return 0


def cmd_search(store: Store, terms: list[str], limit: int, out: TextIO) -> int:
    keys = [norm(t) for t in terms if norm(t)]
    if not keys:
        raise WikiError("探す語を指定してください")
    scored = []
    for path in store.pages():
        info = page_info(path)
        fields = {"名前": norm(info["name"]), "要約": norm(info["summary"]), "本文": norm(info["body"])}
        score, hits = 0, []
        for key in keys:
            for field, weight in (("名前", 3), ("要約", 2), ("本文", 1)):
                if key in fields[field]:
                    score += weight
                    hits.append(f"{key}({field})")
                    break
        if score:
            scored.append((score, info, hits))
    scored.sort(key=lambda item: (-item[0], item[1]["name"]))
    if not scored:
        out.write(f"wiki に当てはまるページはありません (探した語: {'、'.join(terms)})。言い換え・略称でも探す。"
                  "それでも無ければ、wiki に無い話題なので、原典で答えた後に「**wiki に入れます:**」の形で入れるかを聞く\n")
        return 0
    out.write("| ページ | 種類 | 要約 | 点数 | 一致 |\n|---|---|---|---|---|\n")
    for score, info, hits in scored[:limit]:
        kind = RETIRED if info["status"] == "retired" else info["type"]
        out.write(f"| [[{info['name']}]] | {kind} | {info['summary']} | {score} | {' '.join(hits)} |\n")
    out.write(f"({len(scored)} 件中 {min(len(scored), limit)} 件。点数は 名前 3・要約 2・本文 1。中身は show --title \"題名\")\n")
    return 0


def find_page(store: Store, title: str) -> Path:
    name = safe_title(title)
    path = store.wiki / f"{name}.md"
    if not path.is_file():
        near = difflib.get_close_matches(name, [p.stem for p in store.pages()], n=3, cutoff=0.5)
        raise WikiError(f"wiki のページ '{name}' がありません" + (f" (近い名前: {'、'.join(near)})" if near else ""))
    return path


def cmd_draft(store: Store, title: str, out: TextIO) -> int:
    path = find_page(store, title)
    info = page_info(path)
    target = store.cwd / ".handoff" / "wiki" / f"{path.stem}.md"
    write_text(target, info["body"].strip("\n") + "\n")
    out.write(f"下書きに書き出しました: .handoff/wiki/{path.stem}.md\n  種類: {info['type']} / 要約: {info['summary']}\n"
              f"edit で直し、put --title \"{path.stem}\" --type {info['type'] or 'テーマ'} --summary \"…\" --body-file .handoff/wiki/{path.stem}.md --update で戻す\n")
    problems = [] if read_back_text(target).strip("\n") == info["body"].strip("\n") else ["下書きが、ページの本文と違います"]
    return report_check(problems, "下書きを読み直した", out)


def user_sources(section: str, now: dt.datetime) -> list[str]:
    """出典の「- 利用者 (日付)」の行 (日付が無ければ今日)。"""
    return list(dict.fromkeys(f"利用者 ({m.group(1) or now.date().isoformat()})" for m in map(USER_SOURCE_RE.match, section.splitlines()) if m))


def check_body(store: Store, body: str, name: str, kind: str = "テーマ", now: dt.datetime | None = None) -> tuple[list[str], list[str], list[Path], list[str]]:
    """(書けない理由, 注意, 出典のファイル, 利用者の出典)。"""
    errors, notes, files = [], [], []
    main, section = split_sources(body)
    users = user_sources(section, now or dt.datetime.now())
    if not section:
        errors.append("本文に「## 出典」の節がありません (原典を 1 つ以上、- `絶対パス` で並べる。Vault の中なら - [[ノート]] でもよい。"
                      "利用者に教わったことなら --type 教わったこと で - 利用者)")
    items = [i for i in source_items(section) if not i.startswith("利用者")]
    if kind == TAUGHT and not users:
        errors.append("教わったことの「## 出典」には「- 利用者」(教わった日があれば「- 利用者 (2026-12-01)」) が要る")
    if kind != TAUGHT and users:
        errors.append("出典が利用者です。利用者に教わったことは --type 教わったこと にする (資料から分かったことなら、原典を出典にする)")
    if section and not items and not users:
        errors.append("「## 出典」に原典がありません")
    for item in items:
        path, problem = resolve_source(item, store)
        if problem:
            errors.append("出典: " + problem)
        elif path is not None:
            files.append(path)
    if len(body) > MAX_PAGE_CHARS:
        errors.append(f"本文が {len(body):,} 文字で、上限 {MAX_PAGE_CHARS:,} を超えています (要点に絞るか、ページを分ける。原典を写さない)")
    others = [t for t in link_targets(main) if store.page(t) is None and t != name]
    outside = [t for t in others if store.vault is not None and store.vault.resolve(t) is not None]
    missing = [t for t in others if t not in outside]
    if outside:
        notes.append(f"注意: Vault のノートへのリンクが {len(outside)} 個: " + "、".join(f"[[{m}]]" for m in outside)
                     + " (wiki は Vault の外にあるので開けない。原典なら「## 出典」に入れ、人は名前だけを書く)")
    if missing:
        notes.append(f"注意: 見つからないリンクが {len(missing)} 個: " + "、".join(f"[[{m}]]" for m in missing)
                     + " ([[ ]] は wiki のページだけ。まだ無いページなら、後で作るか [[ ]] を外す)")
    quotes = list(dict.fromkeys(m.group(1) for m in QUOTE_RE.finditer(main)))
    texts = [p for p in files if p.suffix.lower() in TEXT_SUFFIXES and p.is_file()]
    if quotes and texts:
        corpus = "\n".join(squash(read_text(p)) for p in texts)
        loose = [q for q in quotes if squash(q) not in corpus]
        others = len(files) - len(texts)
        if loose and not others:
            notes.append(f"注意: 「」の引用 {len(loose)} 個が、出典に原文のまま見つかりません: " + "、".join(f"「{q}」" for q in loose[:6])
                         + " (原文どおりに直す。言い換えなら「」を外す)")
        elif loose:
            notes.append(f"注意: 「」の引用 {len(loose)} 個が、テキストの出典に見つかりません (Office・PDF の出典は照合していない。原文どおりかを確かめる)")
    if re.search(r"(?m)^#{1,3} .*(人物|担当者一覧)", main):
        notes.append("注意: 人のことは人物ノート (スキル people) に書き、wiki では名前を書くだけにする")
    return errors, notes, files, users


def cmd_put(store: Store, now: dt.datetime, title: str, kind: str, summary: str, body_file: str, update: bool, op: str,
            note: str | None, out: TextIO, dry_run: bool = False) -> int:
    name = safe_title(title)
    summary = re.sub(r"\s+", " ", summary).strip()
    if not summary:
        raise WikiError("--summary (目次に載る 1 行の要約) が空です")
    if len(summary) > MAX_SUMMARY_CHARS:
        raise WikiError(f"--summary が {len(summary)} 文字です ({MAX_SUMMARY_CHARS} 文字以内の 1 行にする)")
    same = person_note(name)
    if same:  # 知識ノート (99_knowledge/) は 1.13.0 で wiki の「教わったこと」にまとめたので、重なりは見ない
        raise WikiError(f"同じ名前の人物ノートがあります: {same.as_posix()}。人のことは people で直し、wiki には書かない")
    source = Path(body_file)
    source = source if source.is_absolute() else store.cwd / source
    if not source.is_file():
        raise WikiError(f"本文のファイルがありません: {body_file}")
    if source.stat().st_size > MAX_BODY_BYTES:
        raise WikiError("本文のファイルが大きすぎます")
    body = source.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip("\n")
    if not body.strip():
        raise WikiError("本文が空です")
    if body.lstrip().startswith("---"):
        raise WikiError("本文が --- で始まっています (frontmatter は自動で付けます。本文から外してください)")
    target = store.wiki / f"{name}.md"
    existed = target.is_file()
    if existed and not update:
        raise WikiError(f"wiki のページ '{name}' はもうあります。直すなら、draft で本文を書き出して直し、--update を付ける (別の話題なら題名を変える)")
    if update and not existed:
        raise WikiError(f"wiki のページ '{name}' がありません (新しく作るなら --update を外す)")
    errors, notes, files, users = check_body(store, body, name, kind, now)
    if errors:
        out.write("書いていません。直してから、もう一度 put する:\n" + "".join(f"- {e}\n" for e in errors))
        return 2
    body = with_sources(body, files, users)
    if dry_run:
        out.write(f"[試行] {'直す' if existed else '作る'}ページ: wiki/{name}.md ({kind}。本文 {len(body):,} 文字、出典 {len(files)} 件)。書けます\n")
        out.write("".join(n + "\n" for n in notes))
        out.write("実際には何も書いていません (提案して了承を得たら、--dry-run を外して put する)\n")
        return 0
    created, backup, was_reviewed = stamp(now), None, False
    if existed:
        old = page_info(target)
        created = old["created"] or created
        was_reviewed = old["reviewed"] in ("true", "yes")
        backup = store.wiki / BACKUP_DIR / f"{now:%Y%m%d-%H%M%S}_{name}.md"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)
    ensure_wiki(store, now)
    write_text(target, build_page(created, stamp(now), kind, summary, body))
    rebuild_index(store)
    lines = ["出典: " + "、".join(users + [store.show(p) for p in files]), f"メモ: {note}" if note else ""]
    entry = append_log(store, now, op, name, lines)
    out.write(f"{'直しました' if existed else '作りました'}: wiki/{name}.md ({kind}。本文 {len(body):,} 文字、出典 {len(files)} 件)\n")
    if backup:
        out.write(f"  前の版: {store.show(backup)}\n")
    if was_reviewed:
        out.write("  人がレビュー済みのページだったので、未レビュー (ai_reviewed: false) に戻しました。報告に書く\n")
    out.write("".join(n + "\n" for n in notes))
    problems = []
    info = page_info(target)
    if info["body"].strip("\n") != body:
        problems.append("ページの本文が、渡した本文と違います")
    if info["type"] != kind or info["summary"] != summary or info["updated"] != stamp(now):
        problems.append("ページの種類・要約・更新日時が違います")
    if f"[[{name}]]" not in read_text(store.wiki / INDEX):
        problems.append("目次にページがありません")
    if not read_text(store.wiki / LOG).rstrip("\n").endswith(entry.rstrip("\n")):
        problems.append("記録の最後に、この件がありません")
    return report_check(problems, "ページ・目次・記録を読み直した", out)


def cmd_retire(store: Store, now: dt.datetime, title: str, into: str, out: TextIO) -> int:
    path = find_page(store, title)
    keep = find_page(store, into)
    if path == keep:
        raise WikiError("統合する先が、同じページです")
    old = page_info(path)
    backup = store.wiki / BACKUP_DIR / f"{now:%Y%m%d-%H%M%S}_{path.stem}.md"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    body = f"このページは [[{keep.stem}]] に統合した ({now:%Y-%m-%d})。内容は統合先を読む。\n\n## 出典\n\n- (統合先を見る)"
    write_text(path, build_page(old["created"] or stamp(now), stamp(now), old["type"] or "テーマ", f"[[{keep.stem}]] に統合した", body, "retired"))
    rebuild_index(store)
    entry = append_log(store, now, "retire", path.stem, [f"統合先: [[{keep.stem}]]"])
    out.write(f"統合済みにしました: wiki/{path.stem}.md → [[{keep.stem}]] (削除はしていない。前の版: {store.show(backup)})\n"
              "  統合先に、このページの大事な内容が入っているかを確かめる。要らなくなったファイルを消すかは、人が決める\n")
    problems = []
    if page_info(path)["status"] != "retired":
        problems.append("統合済みの印がありません")
    if not read_text(store.wiki / LOG).rstrip("\n").endswith(entry.rstrip("\n")):
        problems.append("記録の最後に、この件がありません")
    return report_check(problems, "ページ・目次・記録を読み直した", out)


def cmd_log(store: Store, now: dt.datetime, op: str, title: str, text: str | None, out: TextIO) -> int:
    if not (store.wiki / LOG).is_file():
        raise WikiError(f"{store.show(store.wiki / LOG)} がありません (まだ wiki が無い)")
    title = re.sub(r"\s+", " ", title).strip()
    if not title:
        raise WikiError("--title が空です")
    lines = [line.strip().lstrip("-").strip() for line in (text or "").replace("\\n", "\n").splitlines() if line.strip()]
    entry = append_log(store, now, op, title, lines)
    out.write(f"記録に足しました: {entry.splitlines()[0]}\n")
    ok = read_text(store.wiki / LOG).rstrip("\n").endswith(entry.rstrip("\n"))
    return report_check([] if ok else ["記録の最後に、この件がありません"], "記録を読み直した", out)


def cmd_reindex(store: Store, out: TextIO) -> int:
    if not (store.wiki / INDEX).is_file():
        raise WikiError(f"{store.show(store.wiki / INDEX)} がありません (init で作る)")
    rebuild_index(store)
    pages = store.pages()
    out.write(f"目次を作り直しました ({len(pages)} ページ。「目的」は変えていない)\n")
    text = read_text(store.wiki / INDEX)
    missing = [p.stem for p in pages if f"[[{p.stem}]]" not in text]
    return report_check([f"目次に無いページ: {'、'.join(missing)}"] if missing else [], "目次を読み直した", out)


def cmd_lint(store: Store, out: TextIO) -> int:
    pages = store.pages()
    if not pages:
        out.write("wiki のページがありません (点検するものが無い)\n")
        return 0
    found: dict[str, list[str]] = {key: [] for key in (
        "出典が無い・使えない", "原典がページより新しい (古い恐れ)", "引用が原典に無い", "切れたリンク", "大きすぎる・原典より大きい",
        "重複の疑い", "人物ノートと重なる", "孤立 (ほかのページからリンクが無い)", "目次が古い")}
    inbound: dict[str, int] = {p.stem: 0 for p in pages}
    broken: dict[str, list[str]] = {}
    infos = {p.stem: page_info(p) for p in pages}
    source_sets: dict[str, tuple[str, ...]] = {}
    names = list(infos)
    for path in pages:
        info = infos[path.stem]
        if info["status"] == "retired":
            continue
        main, section = split_sources(info["body"])
        users = [m for m in map(USER_SOURCE_RE.match, section.splitlines()) if m]
        items = [i for i in source_items(section) if not i.startswith("利用者")]
        files: list[Path] = []
        if not items and not users:
            found["出典が無い・使えない"].append(f"[[{path.stem}]]: 出典がありません")
        for item in items:
            file, problem = resolve_source(item, store)
            if problem:
                found["出典が無い・使えない"].append(f"[[{path.stem}]]: {problem}")
            elif file is not None:
                files.append(file)
        source_sets[path.stem] = tuple(sorted(f.as_posix() for f in files))
        updated = parse_stamp(info["updated"])
        for file in files:
            try:
                changed = dt.datetime.fromtimestamp(file.stat().st_mtime)
            except OSError:
                continue
            if updated and changed > updated + dt.timedelta(minutes=1):
                found["原典がページより新しい (古い恐れ)"].append(f"[[{path.stem}]]: {file.as_posix()} が {changed:%Y-%m-%d %H:%M} に更新 (ページは {updated:%Y-%m-%d %H:%M})")
        texts = [f for f in files if f.suffix.lower() in TEXT_SUFFIXES and f.is_file()]
        quotes = list(dict.fromkeys(m.group(1) for m in QUOTE_RE.finditer(main)))
        if quotes and texts and len(texts) == len(files):
            corpus = "\n".join(squash(read_text(f)) for f in texts)
            loose = [q for q in quotes if squash(q) not in corpus]
            if loose:
                found["引用が原典に無い"].append(f"[[{path.stem}]]: " + "、".join(f"「{q}」" for q in loose[:5]))
        if len(info["body"]) > MAX_PAGE_CHARS:
            found["大きすぎる・原典より大きい"].append(f"[[{path.stem}]]: 本文 {len(info['body']):,} 文字 (上限 {MAX_PAGE_CHARS:,})")
        elif texts and len(texts) == len(files):
            size = sum(len(read_text(f)) for f in texts)
            if len(info["body"]) > max(size, SMALL_PAGE_CHARS):
                found["大きすぎる・原典より大きい"].append(f"[[{path.stem}]]: 本文 {len(info['body']):,} 文字が、原典の合計 {size:,} 文字より大きい (要点に絞る)")
        for target in link_targets(main):
            resolved = store.page(target)
            if resolved is None:
                broken.setdefault(target, []).append(path.stem)
            elif resolved.stem in inbound and resolved.stem != path.stem:
                inbound[resolved.stem] += 1
        same = person_note(path.stem)
        if same:
            found["人物ノートと重なる"].append(f"[[{path.stem}]]: 同じ名前の人物ノート {same.as_posix()} がある (人のことはそちらへ。wiki には書かない)")
    for target, where in sorted(broken.items(), key=lambda item: (-len(item[1]), item[0])):
        near = difflib.get_close_matches(target, names, n=1, cutoff=0.6)
        hint = f" → 候補: [[{near[0]}]] に張り替える" if near else (" → 2 か所以上から指されているので、ページを作る候補" if len(where) >= 2 else "")
        found["切れたリンク"].append(f"[[{target}]] ({len(where)} か所: {'、'.join(f'[[{w}]]' for w in where[:4])}){hint}")
    active = [n for n in names if infos[n]["status"] != "retired"]
    for i, first in enumerate(active):
        for second in active[i + 1:]:
            same_sources = source_sets.get(first) and source_sets.get(first) == source_sets.get(second) and infos[first]["type"] == infos[second]["type"]
            if difflib.SequenceMatcher(None, norm(first), norm(second)).ratio() >= 0.8 or same_sources:
                found["重複の疑い"].append(f"[[{first}]] と [[{second}]]" + (" (出典が同じ)" if same_sources else " (名前が近い)"))
    if len(active) >= 3:
        found["孤立 (ほかのページからリンクが無い)"] += [f"[[{n}]]" for n in active if inbound.get(n, 0) == 0]
    index_text = read_text(store.wiki / INDEX)
    if not index_text:
        found["目次が古い"].append(f"{store.show(store.wiki / INDEX)} がありません (init で作る)")
    elif index_list(store).strip() not in index_text:
        found["目次が古い"].append("ページと目次が合っていません (reindex で作り直す)")
    total = 0
    out.write(f"# LLM wiki の点検 ({len(active)} ページ、統合済み {len(names) - len(active)})\n")
    for key, lines in found.items():
        if not lines:
            continue
        total += len(lines)
        out.write(f"\n## {key} ({len(lines)})\n" + "".join(f"- {line}\n" for line in lines))
    out.write(f"\n問題: {total} 件" + ("。直したら log --op lint で記録する\n" if total else "。整理したことを log --op lint で記録する\n"))
    return 0


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wiki_cli", description="LLM wiki (~/.config/opencode/wiki/。OPENCODE_WIKI_DIR で変えられる) を育てる補助 (原典は書き換えない。削除はしない)")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="目次と記録を作る (あれば何もしない)")
    init.add_argument("--purpose", help="この wiki で何を大事にするか (目次の「目的」)")
    show = sub.add_parser("show", help="目次と最近の記録 (読み取りだけ)")
    show.add_argument("--log", type=int, default=5, help="見せる記録の件数")
    show.add_argument("--title", nargs="+", help="目次の代わりに、このページの中身を見せる (複数可)")
    search = sub.add_parser("search", help="wiki のページを語で探す (読み取りだけ)")
    search.add_argument("terms", nargs="+")
    search.add_argument("--limit", type=int, default=10)
    draft = sub.add_parser("draft", help="既存のページの本文を .handoff/wiki/ に書き出す")
    draft.add_argument("--title", required=True)
    put = sub.add_parser("put", help="下書きからページを作る・直す (--update)")
    put.add_argument("--title", required=True, help="ページの題名 (ファイル名になる)")
    put.add_argument("--type", required=True, choices=list(TYPES), help="テーマ / 資料 / まとめ / 教わったこと (出典は - 利用者)")
    put.add_argument("--summary", required=True, help=f"目次に載る 1 行の要約 ({MAX_SUMMARY_CHARS} 文字以内)")
    put.add_argument("--body-file", required=True, help="本文 (frontmatter なし。「## 出典」の節が要る)")
    put.add_argument("--update", action="store_true", help="既存のページを直す (前の版は wiki の .backup/ に残る)")
    put.add_argument("--op", default="ingest", choices=["ingest", "query", "lint", "teach"], help="記録の種類 (取り込み / 質問の答え / 整理)")
    put.add_argument("--note", help="記録に残す 1 行 (取り込んだ資料の名前など)")
    put.add_argument("--dry-run", action="store_true", help="書かずに、書けるかと注意だけを確かめる (提案の前に)")
    retire = sub.add_parser("retire", help="重複したページを、統合先への案内にする (削除はしない)")
    retire.add_argument("--title", required=True)
    retire.add_argument("--into", required=True)
    log = sub.add_parser("log", help="記録に 1 件足す")
    log.add_argument("--op", required=True, choices=["ingest", "query", "lint", "teach"])
    log.add_argument("--title", required=True)
    log.add_argument("--text", help="中身 (改行で複数行)")
    sub.add_parser("lint", help="wiki を点検する (読み取りだけ)")
    sub.add_parser("reindex", help="目次の一覧を作り直す")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None,
         now: dt.datetime | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    moment = (now or dt.datetime.now()).replace(microsecond=0)
    try:
        found_vault = find_vault(work)
        store = Store(wiki_root(), work, Vault(found_vault) if found_vault else None)
        if args.command == "init":
            return cmd_init(store, moment, args.purpose, out)
        if args.command == "show" and args.title:
            return cmd_show_page(store, args.title, out)
        if args.command == "show":
            return cmd_show(store, moment, max(1, args.log), out)
        if args.command == "search":
            return cmd_search(store, args.terms, max(1, args.limit), out)
        if args.command == "draft":
            return cmd_draft(store, args.title, out)
        if args.command == "put":
            return cmd_put(store, moment, args.title, args.type, args.summary, args.body_file, args.update, args.op, args.note, out, args.dry_run)
        if args.command == "retire":
            return cmd_retire(store, moment, args.title, args.into, out)
        if args.command == "log":
            return cmd_log(store, moment, args.op, args.title, args.text, out)
        if args.command == "lint":
            return cmd_lint(store, out)
        return cmd_reindex(store, out)
    except WikiError as exc:
        err.write(f"エラー: {exc}\n")
        return 2
    except OSError as exc:
        err.write(f"エラー: ファイルを読み書きできません (他のアプリで開いている可能性があります): {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
