"""Obsidian のノートにタグを付けるコマンド (スキル vault-tags から呼ぶ)。標準ライブラリだけで書く。

  check   : Obsidian のノートかどうかと、いまのタグを調べる (読み取りだけ)
  suggest : ノートに合いそうな「既存の」タグの候補 (本文・題名に出る語、リンク先・リンク元・同じフォルダのノートのタグ。読み取りだけ)
  list    : Vault の既存のタグと件数 (語で絞れる。読み取りだけ)
  add     : ノートの frontmatter の tags に足す。足せるのは既存のタグだけ。新しいタグは --new で (ユーザーの了承の後に限る)

書くのは、対象のノートと、Vault の .handoff/backup/ (直す前の写し) だけ。タグは足すだけで、消さない・並べ替えない。
既存のタグは、frontmatter の tags と、本文の #タグ の両方から数える (Obsidian が起動していなくても動く)。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import difflib
import os
import re
import shutil
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

SKIP_DIRS = {"node_modules"}  # ドットで始まるフォルダー (.obsidian、.git、.trash、.handoff) も見ない
# ノートではない、Vault 直下のフォルダー (テンプレート、自動生成、ビルド用、図・CAD など)。vault-notes と同じ
NON_NOTE_DIRS = {"00_templates", "03_Dataview", "04_pptx", "11_common_prompt", "70_gantt_csv", "80_script", "90_batch",
                 "Excalidraw", "Analysis", "Parts", "Media"}
PEOPLE_DIR = "05_people"  # 人物ノートは、スキル people で扱う
MAX_SCAN_BYTES = 300_000
MAX_NOTE_BYTES = 5_000_000
LINK_RE = re.compile(r"!?\[\[([^\]|#^]+)")  # [[ノート]]、[[ノート#見出し|表示名]] のリンク先
FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
# 本文の #タグ。空白・行頭・括弧の直後の # から。URL の #、見出し (# の後に空白)、色 (#fff は数えるが件数は少ない) を除くための形
INLINE_TAG_RE = re.compile(r"(?:^|(?<=[\s(\[]))#([^\s#!@$%^&*()=+\[\]{}\\|;:'\",.<>?`~、。,．「」『』（）]+)")
BACKUP_INDEX = "index.tsv"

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


def read_back_text(path: Path, encoding: str = "utf-8") -> str:
    """read_back の文字列版 (read_text と同じく、改行を \\n にそろえる)。"""
    return read_back(path).decode(encoding).replace("\r\n", "\n").replace("\r", "\n")



class TagError(Exception):
    """利用者に見せてよいメッセージ。"""


# ---------------------------------------------------------------------------
# ノートと Vault
# ---------------------------------------------------------------------------

def find_vault(start: Path) -> Path | None:
    for candidate in [start, *start.parents]:
        if (candidate / ".obsidian").is_dir():
            return candidate
    return None


def norm_key(text: str) -> str:
    """照合用: NFKC (全角・半角を揃える) と小文字化 (Obsidian のタグは大文字小文字を区別しない)。"""
    return unicodedata.normalize("NFKC", text).casefold()


def stamp(now: dt.datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M:%S")


def split_front(text: str) -> tuple[str, str] | None:
    """先頭の frontmatter (--- の行から、閉じる --- の行まで。改行を含む) と、残りに分ける。無ければ None。"""
    match = re.match(r"---[ \t]*\r?\n(.*?\r?\n)?---[ \t]*(\r?\n|$)", text, re.S)
    if not match:
        if re.match(r"---[ \t]*\r?\n", text):
            raise TagError("frontmatter が閉じていません (--- の行がありません)。人に直してもらってください")
        return None
    return text[:match.end()], text[match.end():]


def split_note(text: str) -> tuple[str, str]:
    """(frontmatter, 本文)。壊れているときは ("", 全文)。"""
    try:
        parts = split_front(text)
    except TagError:
        return "", text
    return parts if parts else ("", text)


def front_tags(front: str) -> list[str]:
    """frontmatter の tags (`tags:` の下の `- 項目`、`[a, b]`、`a, b` のどれも)。先頭の # は外す。"""
    lines = front.splitlines()
    raw: list[str] = []
    for number, line in enumerate(lines):
        match = re.match(r"tags:[ \t]*(.*)$", line)
        if not match:
            continue
        rest = match.group(1).strip()
        if rest in ("null", "~", "''", '""'):
            rest = ""
        if rest:
            raw = [t for t in re.split(r"[,\s]+", rest.strip("[]")) if t]
        else:
            for following in lines[number + 1:]:
                item = re.match(r"[ \t]*-[ \t]+(.+?)[ \t]*$", following)
                if not item:
                    break
                raw.append(item.group(1))
        break
    tags = [t.strip().strip("'\"").lstrip("#").strip() for t in raw]
    return list(dict.fromkeys(t for t in tags if t))


def inline_tags(body: str) -> list[str]:
    """本文の #タグ。コードブロックと `コード` の中は除く。数字だけのもの (#1 など) はタグではない。"""
    found: list[str] = []
    fenced = False
    for line in body.splitlines():
        if FENCE_RE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = re.sub(r"`[^`]*`", " ", line)
        for match in INLINE_TAG_RE.finditer(line):
            tag = match.group(1).rstrip("-_/")
            if tag and not tag.isdigit() and tag not in found:
                found.append(tag)
    return found


def read_head(path: Path, limit: int = MAX_SCAN_BYTES) -> str:
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace").lstrip("﻿")
    except OSError:
        return ""


@dataclass
class Note:
    path: Path
    vault: Path
    relative: str
    text: str
    front: str
    body: str
    tags: list[str]  # frontmatter の tags
    inline: list[str]  # 本文の #タグ


def load_note(raw: str, cwd: Path) -> Note:
    """Obsidian のノートかを確かめて読む。違えば、理由を書いた TagError。"""
    source = Path(raw)
    source = source if source.is_absolute() else cwd / source
    if not source.is_file():
        raise TagError(f"ノートがありません: {raw}")
    path = source.resolve()
    low = path.name.lower()
    if low.endswith(".excalidraw.md") or low.endswith((".excalidraw", ".canvas", ".base")):
        raise TagError(f"'{path.name}' は図・キャンバス・Base で、タグを付けるノートではありません")
    if not low.endswith(".md"):
        raise TagError(f"'{path.name}' は Obsidian のノート (.md) ではありません。タグを付けられるのは Markdown のノートだけです")
    vault = find_vault(path.parent)
    if vault is None:
        raise TagError(f"'{raw}' は Obsidian の Vault の中のノートではありません (上のフォルダーに .obsidian がありません)")
    relative = path.relative_to(vault).as_posix()
    parts = relative.split("/")
    if any(p.startswith(".") for p in parts):
        raise TagError(f"ドットで始まる場所のファイルは扱いません: {relative}")
    if len(parts) > 1 and parts[0] in NON_NOTE_DIRS:
        raise TagError(f"'{relative}' は、テンプレート・自動生成など、ノートではない場所 ({parts[0]}/) にあります。タグは付けません")
    if len(parts) > 1 and parts[0] == PEOPLE_DIR:
        raise TagError(f"'{relative}' は人物ノートです。人物ノートは、スキル people で扱います (直接は書き換えない)")
    if path.stat().st_size > MAX_NOTE_BYTES:
        raise TagError(f"ノートが大きすぎます ({path.stat().st_size:,} バイト)")
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise TagError(f"'{relative}' は UTF-8 で読めません (文字化けの疑い。スキル mojibake の check で調べる)") from exc
    parts_front = split_front(text)
    front, body = parts_front if parts_front else ("", text)
    if re.search(r"(?m)^excalidraw-plugin:", front):
        raise TagError(f"'{relative}' は Excalidraw の図です。タグを付けるノートではありません")
    return Note(path, vault, relative, text, front, body, front_tags(front), inline_tags(body))


def scan_notes(vault: Path) -> list[Path]:
    """タグを数える対象: Vault の .md のノート。図 (.excalidraw.md) と、ノートではない場所は除く。"""
    paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(vault):
        at_root = Path(dirpath) == vault
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and not (at_root and d in NON_NOTE_DIRS)]
        for name in filenames:
            low = name.lower()
            if low.endswith(".md") and not low.endswith(".excalidraw.md"):
                paths.append(Path(dirpath) / name)
    return sorted(paths)


@dataclass
class VaultTags:
    """Vault の既存のタグ。綴りの違い (大文字小文字・全半角) は 1 つにまとめ、いちばん多い綴りを代表にする。"""
    counts: dict[str, int] = field(default_factory=dict)  # 代表の綴り → タグを持つノートの数
    by_key: dict[str, str] = field(default_factory=dict)  # norm_key → 代表の綴り
    notes: dict[Path, set[str]] = field(default_factory=dict)  # ノート → 代表の綴りの集合
    links: dict[Path, set[str]] = field(default_factory=dict)  # ノート → リンク先の名前 (小文字。拡張子なし)

    def canonical(self, tag: str) -> str | None:
        return self.by_key.get(norm_key(tag))


def collect(vault: Path) -> VaultTags:
    spellings: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    raw_notes: dict[Path, set[str]] = {}
    links: dict[Path, set[str]] = {}
    for path in scan_notes(vault):
        front, body = split_note(read_head(path))
        tags = set(front_tags(front)) | set(inline_tags(body))
        raw_notes[path] = tags
        for tag in tags:
            spellings[norm_key(tag)][tag] += 1
        links[path] = {Path(m.group(1).strip()).name.lower().removesuffix(".md") for m in LINK_RE.finditer(body)}
    result = VaultTags(links=links)
    for key, counter in spellings.items():
        result.by_key[key] = counter.most_common(1)[0][0]
    for path, tags in raw_notes.items():
        result.notes[path] = {result.by_key[norm_key(t)] for t in tags}
    counts: collections.Counter = collections.Counter()
    for tags in result.notes.values():
        counts.update(tags)
    result.counts = dict(counts)
    return result


def similar_tags(tag: str, known: dict[str, int], limit: int = 3) -> list[str]:
    """既存のタグのうち、指定のタグと似たもの (一方がもう一方を含む、または綴りが近い)。件数の多い順。"""
    key = norm_key(tag)
    found = []
    for other, count in known.items():
        other_key = norm_key(other)
        if other_key == key:
            continue
        contains = min(len(key), len(other_key)) >= 2 and (key in other_key or other_key in key)
        if contains or difflib.SequenceMatcher(None, key, other_key).ratio() >= 0.7:
            found.append((count, other))
    found.sort(key=lambda item: (-item[0], item[1]))
    return [f"{name} ({count})" for count, name in found[:limit]]


# ---------------------------------------------------------------------------
# タグを書く
# ---------------------------------------------------------------------------

def parse_tag_list(raw: str | None) -> list[str]:
    tags = [t.strip().lstrip("#").strip() for t in (raw or "").replace("、", ",").split(",") if t.strip()]
    for tag in tags:
        if not tag or re.search(r"[\s/\\:\"'\[\]{}|,#]", tag):
            raise TagError(f"タグに使えない文字があります: {tag!r} (空白・記号と、階層の / は使いません)")
        if tag.isdigit():
            raise TagError(f"数字だけのタグは、Obsidian ではタグになりません: {tag!r}")
        if len(tag) > 60:
            raise TagError(f"タグが長すぎます: {tag!r}")
    return list(dict.fromkeys(tags))


def add_tags_to_text(text: str, new_tags: list[str]) -> str:
    """frontmatter の tags に足す。いまの書き方 (- の並び / [a, b]) を保つ。tags が無ければ作り、frontmatter が無ければ作る。"""
    newline = "\r\n" if "\r\n" in text[:4096] else "\n"
    block = "tags:" + newline + "".join(f"  - {t}{newline}" for t in new_tags)
    parts = split_front(text)
    if parts is None:
        return "---" + newline + block + "---" + newline + text
    front, rest = parts
    lines = front.splitlines(keepends=True)
    for index in range(1, len(lines) - 1):
        match = re.match(r"tags:[ \t]*(.*?)[ \t]*(\r?\n)?$", lines[index])
        if not match:
            continue
        value = match.group(1)
        if value in ("", "null", "~", "''", '""', "[]"):
            end = index + 1
            while end < len(lines) - 1 and re.match(r"[ \t]*-[ \t]+", lines[end]):
                end += 1
            indent = re.match(r"([ \t]*)-", lines[index + 1]).group(1) if end > index + 1 else "  "  # type: ignore[union-attr]
            if value:
                lines[index] = "tags:" + newline
            lines[end:end] = [f"{indent}- {t}{newline}" for t in new_tags]
        elif value.startswith("["):
            if not value.endswith("]"):
                raise TagError("frontmatter の tags が、複数の行にまたがる [ ] の形です。人に直してもらってください")
            inner = value[1:-1].strip()
            lines[index] = "tags: [" + inner + (", " if inner else "") + ", ".join(new_tags) + "]" + newline
        else:
            existing = [t for t in re.split(r"[,\s]+", value) if t]
            lines[index] = "tags:" + newline + "".join(f"  - {t}{newline}" for t in existing + new_tags)
        return "".join(lines) + rest
    lines[-1:-1] = [block]
    return "".join(lines) + rest


def set_front_keys(text: str, values: dict[str, str]) -> str:
    """frontmatter の指定のキーだけを書き換える (無ければ閉じる --- の前に足す)。他の行は変えない。vault-notes と同じ。"""
    newline = "\r\n" if "\r\n" in text[:4096] else "\n"
    parts = split_front(text)
    if parts is None:
        return "---" + newline + "".join(f"{k}: {v}{newline}" for k, v in values.items()) + "---" + newline + text
    front, rest = parts
    closing_at = front.rstrip("\r\n").rfind("---")
    inner, closing = front[:closing_at], front[closing_at:]
    for key, value in values.items():
        pattern = rf"(?m)^{key}:[^\r\n]*"
        if re.search(pattern, inner):
            inner = re.sub(pattern, lambda _m, k=key, v=value: f"{k}: {v}", inner, count=1)
        else:
            inner += f"{key}: {value}{newline}"
    return inner + closing + rest


def backup(note: Note, now: dt.datetime) -> Path:
    """直す前の写しを、Vault の .handoff/backup/ に置く (vault-notes の backup と同じ形。index.tsv に元を記録)。"""
    folder = note.vault / ".handoff" / "backup"
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = f"{now:%Y%m%d-%H%M%S}_{note.path.stem}", note.path.suffix
    target, number = folder / f"{stem}{suffix}", 2
    while target.exists():
        target = folder / f"{stem}_{number}{suffix}"
        number += 1
    shutil.copy2(note.path, target)
    with open(folder / BACKUP_INDEX, "a", encoding="utf-8", newline="\n") as record:
        record.write(f"{target.name}\t{note.relative}\n")
    return target


# ---------------------------------------------------------------------------
# コマンド
# ---------------------------------------------------------------------------

def plain_text(body: str) -> str:
    """本文との照合用: リンク先の名前・URL・埋め込みを外し、表示の文字だけを残す (リンク先のタグは「リンク先」で別に数える)。"""
    text = re.sub(r"!?\[\[[^\]|]*\|([^\]]*)\]\]", r" \1 ", body)  # [[先|表示]] → 表示
    text = re.sub(r"!?\[\[[^\]]*\]\]", " ", text)
    text = re.sub(r"\]\([^)]*\)", "] ", text)  # [文字](先) → [文字]
    return re.sub(r"https?://\S+", " ", text)


def appears_in(key: str, text_key: str) -> bool:
    """タグの語が本文に出るか。英数字のタグは、単語の一部 (mac と machine など) に一致させない。"""
    if len(key) < 2:
        return False
    if re.fullmatch(r"[a-z0-9_-]+", key):
        return re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", text_key) is not None
    return key in text_key


def current_tags_line(note: Note) -> str:
    front = ", ".join(note.tags) or "なし"
    extra = f" / 本文の #タグ: {', '.join(note.inline)}" if note.inline else ""
    return f"いまのタグ: {front}{extra}"


def cmd_check(args: argparse.Namespace, cwd: Path, out: TextIO) -> int:
    note = load_note(args.note, cwd)
    out.write(f"Obsidian のノートです: {note.relative} (Vault: {note.vault})\n")
    out.write(current_tags_line(note) + "\n")
    return 0


def cmd_suggest(args: argparse.Namespace, cwd: Path, out: TextIO) -> int:
    note = load_note(args.note, cwd)
    known = collect(note.vault)
    have = {known.canonical(t) or t for t in note.tags + note.inline}
    text_key = norm_key(note.path.stem + "\n" + plain_text(note.body[:MAX_SCAN_BYTES]))
    me = note.path.stem.lower()
    outgoing = {n for n in known.links.get(note.path, set())}
    scores: dict[str, float] = collections.defaultdict(float)
    reasons: dict[str, list[str]] = collections.defaultdict(list)
    for tag in known.counts:
        if tag not in have and appears_in(norm_key(tag), text_key):
            scores[tag] += 5
            reasons[tag].append("本文・題名に出る")
    tallies: dict[str, collections.Counter] = {"リンク先": collections.Counter(), "リンク元": collections.Counter(), "同じフォルダ": collections.Counter()}
    for path, tags in known.notes.items():
        if path == note.path:
            continue
        kinds = []
        if path.stem.lower() in outgoing:
            kinds.append("リンク先")
        if me in known.links.get(path, set()):
            kinds.append("リンク元")
        if path.parent == note.path.parent:
            kinds.append("同じフォルダ")
        for kind in kinds:
            for tag in tags - have:
                tallies[kind][tag] += 1
    for kind, weight in (("リンク先", 2), ("リンク元", 2), ("同じフォルダ", 1)):
        for tag, count in tallies[kind].items():
            scores[tag] += weight * count
            reasons[tag].append(f"{kind}のノート {count} 個")
    ranked = sorted(scores, key=lambda t: (-scores[t], -known.counts.get(t, 0), t))[: args.limit]
    out.write(f"Obsidian のノートです: {note.relative}\n{current_tags_line(note)}\n")
    out.write(f"Vault の既存のタグ: {len(known.counts)} 種類\n")
    if ranked:
        out.write("既存のタグの候補 (ノートに合うものだけを選ぶ。件数はタグを持つノートの数):\n")
        for tag in ranked:
            out.write(f"  {tag} ({known.counts.get(tag, 0)}) ← {'、'.join(reasons[tag])}\n")
    else:
        out.write("候補はありません (本文に既存のタグの語が無く、リンクや同じフォルダのノートにもタグがありません)\n")
    out.write("ここに無い既存のタグは `list 語` で探す (言い換え・英語・略称も)。それでも合うものが無いときだけ、新しいタグをユーザーに提案する\n")
    return 0


def cmd_list(args: argparse.Namespace, cwd: Path, out: TextIO) -> int:
    vault = find_vault(cwd.resolve())
    if vault is None:
        raise TagError(f"Obsidian の Vault が見つかりません ({cwd} から上に .obsidian がありません)。Vault の中で実行するか、check でノートを確かめる")
    known = collect(vault)
    terms = [norm_key(t) for t in args.terms]
    tags = [t for t in known.counts if not terms or any(term in norm_key(t) for term in terms)]
    tags.sort(key=lambda t: (-known.counts[t], t))
    label = f"「{' / '.join(args.terms)}」を含む" if args.terms else ""
    out.write(f"Vault の既存のタグ ({label}{len(tags)} 種類。件数はタグを持つノートの数):\n")
    for tag in tags[: args.limit]:
        out.write(f"  {tag} ({known.counts[tag]})\n")
    if len(tags) > args.limit:
        out.write(f"  ほか {len(tags) - args.limit} 種類 (--limit で増やす。語で絞る)\n")
    if not tags:
        out.write("  (なし。語を変える: 言い換え・英語・略称・短い語)\n")
    return 0


def cmd_add(args: argparse.Namespace, cwd: Path, out: TextIO, now: dt.datetime) -> int:
    note = load_note(args.note, cwd)
    requested, approved_new = parse_tag_list(args.tags), parse_tag_list(args.new)
    if not requested and not approved_new:
        raise TagError("付けるタグがありません (--tags に既存のタグ、ユーザーが了承した新しいタグは --new)")
    known = collect(note.vault)
    adding: list[str] = []
    remarks: list[str] = []
    unknown: list[str] = []
    for tag in requested:
        canonical = known.canonical(tag)
        if canonical is None:
            unknown.append(tag)
            continue
        if canonical != tag:
            remarks.append(f"'{tag}' は既存の綴り '{canonical}' で付けます")
        adding.append(canonical)
    if unknown:
        lines = []
        for tag in unknown:
            near = similar_tags(tag, known.counts)
            lines.append(f"  {tag}" + (f" (似た既存のタグ: {'、'.join(near)})" if near else " (似た既存のタグも無い)"))
        raise TagError("Vault に無いタグです。何も書いていません:\n" + "\n".join(lines) + "\n"
                       "既存のタグで言い表せないかを先に考える (`list 語`)。それでも新しいタグが要るなら、ユーザーに提案し、"
                       "了承を得てから --new で付ける (了承の前に --new を使わない)")
    created: list[str] = []
    for tag in approved_new:
        canonical = known.canonical(tag)
        if canonical is not None:
            remarks.append(f"'{tag}' は既存のタグ '{canonical}' です (新しいタグではない)")
            adding.append(canonical)
        else:
            adding.append(tag)
            created.append(tag)
    have = {norm_key(t) for t in note.tags + note.inline}
    skipped = [t for t in dict.fromkeys(adding) if norm_key(t) in have]
    adding = [t for t in dict.fromkeys(adding) if norm_key(t) not in have]
    out.write(f"ノート: {note.relative}\n")
    for remark in remarks:
        out.write(f"注意: {remark}\n")
    if skipped:
        out.write(f"すでに付いているタグ: {', '.join(skipped)}\n")
    if not adding:
        out.write("足すタグはありません。何も書いていません\n")
        return 0
    copy = backup(note, now)
    raw = note.path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    updated = add_tags_to_text(note.text, adding)
    updated = set_front_keys(updated, {"ai_edited": stamp(now), "ai_reviewed": "false"})
    after_front, _ = split_note(updated)
    if not all(norm_key(t) in {norm_key(x) for x in front_tags(after_front)} for t in adding):
        raise TagError("タグを書いた後の frontmatter を読み直せませんでした。何も書いていません (frontmatter の形を人に確かめてもらう)")
    note.path.write_bytes(("﻿" if bom else "").encode("utf-8") + updated.encode("utf-8"))
    problems = verify_add(note, raw, copy, adding, now)
    out.write(f"タグを付けました: {', '.join(note.tags) or 'なし'} → {', '.join(front_tags(after_front))}\n")
    if created:
        out.write(f"新しいタグ (ユーザーの了承済み): {', '.join(created)}\n")
    out.write(f"AI が直した印: ai_edited: {stamp(now)} / ai_reviewed: false (人が確かめて ✓ にする)\n")
    out.write(f"バックアップ: {copy.relative_to(note.vault).as_posix()} (戻すときは、人の確認の後に中身を写す)\n")
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する (バックアップから戻せる)\n")
        return VERIFY_FAILED
    out.write("検査: OK — 読み直し、元のタグは残り、足したタグが入り、本文は変わっていない。バックアップは元と同じ\n")
    return 0


VERIFY_FAILED = 6  # 書いた後の検査で、問題が見つかった


def verify_add(note: Note, before: bytes, copy: Path, adding: list[str], now: dt.datetime) -> list[str]:
    """タグを書いたノートを、ファイルから読み直して確かめる。"""
    try:
        raw = read_back(note.path)
        front, body = split_note(raw.decode("utf-8-sig"))
        saved_copy = read_back(copy)
    except (OSError, UnicodeDecodeError) as exc:
        return [f"ノートを読み直せません ({exc})"]
    problems = []
    tags = {norm_key(t) for t in front_tags(front)}
    lost = [t for t in note.tags if norm_key(t) not in tags]
    missing = [t for t in adding if norm_key(t) not in tags]
    if lost:
        problems.append(f"元のタグが消えています ({', '.join(lost)})")
    if missing:
        problems.append(f"足したタグが入っていません ({', '.join(missing)})")
    if body != split_note(before.decode("utf-8-sig"))[1]:
        problems.append("本文が変わっています")
    if raw.startswith(b"\xef\xbb\xbf") != before.startswith(b"\xef\xbb\xbf"):
        problems.append("BOM が変わっています")
    if not re.search(rf"(?m)^ai_edited: {re.escape(stamp(now))}\r?$", front) or not re.search(r"(?m)^ai_reviewed: false\r?$", front):
        problems.append("AI が直した印 (ai_edited・ai_reviewed: false) が入っていません")
    if saved_copy != before:
        problems.append("バックアップの中身が、直す前のノートと違います")
    return problems


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="Obsidian のノートにタグを付ける (既存のタグを優先。新しいタグはユーザーの了承の後)")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Obsidian のノートかどうかと、いまのタグ (読み取りだけ)")
    check.add_argument("note")
    suggest = sub.add_parser("suggest", help="ノートに合いそうな既存のタグの候補 (読み取りだけ)")
    suggest.add_argument("note")
    suggest.add_argument("--limit", type=int, default=20)
    listing = sub.add_parser("list", help="Vault の既存のタグと件数 (語で絞れる。読み取りだけ)")
    listing.add_argument("terms", nargs="*", help="タグに含まれる語 (どれか 1 つを含めば出る)")
    listing.add_argument("--limit", type=int, default=200)
    add = sub.add_parser("add", help="ノートにタグを足す (既存のタグだけ。新しいタグは --new)")
    add.add_argument("note")
    add.add_argument("--tags", help="既存のタグ (カンマ区切り)")
    add.add_argument("--new", help="新しいタグ (カンマ区切り)。ユーザーが了承したものだけ")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None,
         cwd: Path | None = None, now: dt.datetime | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    try:
        if args.command == "check":
            return cmd_check(args, work, out)
        if args.command == "suggest":
            args.limit = max(1, args.limit)
            return cmd_suggest(args, work, out)
        if args.command == "list":
            args.limit = max(1, args.limit)
            return cmd_list(args, work, out)
        return cmd_add(args, work, out, now or dt.datetime.now())
    except TagError as exc:
        err.write(f"エラー: {exc}\n")
        return 2
    except OSError as exc:
        err.write(f"エラー: ファイルを読み書きできません (他のアプリで開いている可能性があります): {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
