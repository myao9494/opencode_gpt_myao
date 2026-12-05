"""利用者のプロフィール (毎回読まれる memory/profile.md) を、決まった形で覚える・直す・忘れる (スキル memory から呼ぶ)。

  show                         : 中身を行番号つきで出す (文字数も)
  add --section 節 --text 行    : 節の最後に 1 行足す (節が無ければ、末尾に節を作る)
  replace --old 語 --text 行    : 語を含む 1 行を、新しい行にする
  remove --old 語               : 語を含む 1 行を消す
  check                        : 文字数の上限・書いてはいけないもの・形を点検する (読み取りだけ)

書いた後に、ファイルを読み直して確かめ、最後の行に「検査: OK / NG」を出す (NG は終了コード 6)。
文字数は Python の len() で数える (バイト数ではない)。標準ライブラリだけで動く。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import TextIO

SKILL_DIR = Path(__file__).resolve().parents[1]
MAX_CHARS = 2000
VERIFY_FAILED = 6
TEMPLATE = SKILL_DIR.parent.parent / "templates" / "memory" / "profile.md"  # skills/ と templates/ は並んでいる

# 書いてはいけないもの (パスワード・キー・トークン・私的な連絡先)。見つけたら書かずに止める
FORBIDDEN = [
    (re.compile(r"(?i)(password|passwd|パスワード|暗証番号|api[ _-]?key|apiキー|secret|token|トークン)\s*[:：=は]\s*\S+"), "パスワード・キー・トークンの値"),
    (re.compile(r"(?i)\b(sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{12,}"), "API キーやトークンのような文字列"),
    (re.compile(r"(?<![A-Za-z0-9+_\-])(?=[A-Za-z0-9+_\-]*\d)(?=[A-Za-z0-9+_\-]*[A-Za-z])[A-Za-z0-9+_\-]{32,}={0,2}(?![A-Za-z0-9])"),
     "キーのような長い文字列"),  # 英字と数字が混ざった 32 文字以上 (フォルダの名前や URL の語の並びは除く)
    (re.compile(r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)|(?<!\d)0[789]0\d{8}(?!\d)"), "電話番号"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "メールアドレス (連絡先は書かない。人物は people へ)"),
]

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



class MemoryError_(Exception):
    pass


def profile_path() -> Path:
    override = os.environ.get("OPENCODE_MEMORY_FILE")
    if override:
        return Path(override)
    return Path.home() / ".config" / "opencode" / "memory" / "profile.md"


def read_profile(path: Path, create: bool) -> str:
    if not path.is_file():
        if not create:
            raise MemoryError_(f"プロフィールがありません: {path} (add で、雛形から作られる)")
        if not TEMPLATE.is_file():
            raise MemoryError_(f"雛形がありません: {TEMPLATE}")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TEMPLATE, path)
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def write_profile(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def clean_line(raw: str) -> str:
    text = re.sub(r"\s+", " ", raw or "").strip()
    text = re.sub(r"^[-*・]\s*", "", text)
    if not text:
        raise MemoryError_("書く行が空です")
    if "\n" in (raw or "").strip():
        raise MemoryError_("1 行 1 事実にする (改行を含めない)")
    return text


def forbidden(text: str) -> list[str]:
    return [label for pattern, label in FORBIDDEN if pattern.search(text)]


def sections(lines: list[str]) -> list[tuple[str, int]]:
    """(節の名前, 見出しの行の番号 0 始まり)。"""
    return [(line[3:].strip(), i) for i, line in enumerate(lines) if line.startswith("## ")]


def section_end(lines: list[str], start: int) -> int:
    """節の最後の、中身のある行の次の番号。"""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def find_one(lines: list[str], needle: str) -> int:
    hits = [i for i, line in enumerate(lines) if needle and needle in line and line.lstrip().startswith(("-", "*"))]
    if not hits:
        raise MemoryError_(f"'{needle}' を含む行がありません (show で確かめる)")
    if len(hits) > 1:
        raise MemoryError_(f"'{needle}' を含む行が {len(hits)} 行あります。1 行に絞れる語にする: " + " / ".join(lines[i].strip()[:40] for i in hits[:5]))
    return hits[0]


def report(problems: list[str], ok_text: str, out: TextIO) -> int:
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {ok_text}\n")
    return 0


def verify(path: Path, expected: str, must_have: str | None, must_not_have: str | None) -> list[str]:
    """書いたファイルを読み直す: 書いた中身と同じか、足した行がある (消した行が無い) か、上限の内か。"""
    try:
        saved = read_back_text(path)
    except OSError as exc:
        return [f"プロフィールを読み直せません ({exc})"]
    problems = []
    if saved != expected:
        problems.append("ファイルの中身が、書いたものと違います")
    lines = [line.strip() for line in saved.split("\n")]
    if must_have is not None and f"- {must_have}" not in lines:
        problems.append("足した行が見つかりません")
    if must_not_have is not None and must_not_have in lines:
        problems.append("消したはずの行が残っています")
    if len(saved) > MAX_CHARS:
        problems.append(f"{len(saved):,} 文字で、上限 {MAX_CHARS:,} 文字を超えています")
    return problems


def guard(text: str, new_line: str) -> None:
    found = forbidden(new_line)
    if found:
        raise MemoryError_(f"書けない内容です ({'、'.join(found)})。何も書いていません。パスワード・キー・私的な連絡先は覚えない")
    if len(text) > MAX_CHARS:
        raise MemoryError_(f"書くと {len(text):,} 文字になり、上限 {MAX_CHARS:,} 文字を超えます。何も書いていません。"
                           "古い行や重複を remove・replace で消す・まとめてから、もう一度 add する")


def cmd_show(path: Path, out: TextIO) -> int:
    text = read_profile(path, create=False)
    out.write(f"プロフィール: {path} ({len(text):,} / {MAX_CHARS:,} 文字)\n")
    for number, line in enumerate(text.split("\n"), start=1):
        out.write(f"{number:>3}: {line}\n")
    return 0


def cmd_add(path: Path, section: str, raw: str, out: TextIO) -> int:
    text = read_profile(path, create=True)
    line = clean_line(raw)
    lines = text.rstrip("\n").split("\n")
    if any(existing.strip() == f"- {line}" for existing in lines):
        out.write(f"同じ行が、もうあります: - {line} (何も書いていません)\n")
        return 0
    name = section.strip().lstrip("#").strip()
    if not name:
        raise MemoryError_("--section (節の名前) が空です")
    found = [i for title, i in sections(lines) if title == name]
    if found:
        end = section_end(lines, found[0])
        lines.insert(end, f"- {line}")
        if end == found[0] + 1:
            lines.insert(end, "")  # 見出しの直後に空行
    else:
        lines += ["", f"## {name}", "", f"- {line}"]
    updated = "\n".join(lines) + "\n"
    guard(updated, line)
    write_profile(path, updated)
    out.write(f"足しました (節「{name}」{'' if found else '。新しい節'}): - {line}\n文字数: {len(text):,} → {len(updated):,} / {MAX_CHARS:,}\n")
    out.write("次のセッションから効きます (いまの会話には、すでに伝わっています)\n")
    return report(verify(path, updated, line, None), f"読み直し、足した行があり、{len(updated):,} 文字 (上限の内)", out)


def cmd_replace(path: Path, old: str, raw: str, out: TextIO) -> int:
    text = read_profile(path, create=False)
    lines = text.rstrip("\n").split("\n")
    index = find_one(lines, old)
    line = clean_line(raw)
    before = lines[index].strip()
    lines[index] = f"- {line}"
    updated = "\n".join(lines) + "\n"
    guard(updated, line)
    write_profile(path, updated)
    out.write(f"直しました:\n  {before}\n→ - {line}\n文字数: {len(text):,} → {len(updated):,} / {MAX_CHARS:,}\n")
    return report(verify(path, updated, line, before if before != f"- {line}" else None), "読み直し、新しい行があり、元の行は無い", out)


def cmd_remove(path: Path, old: str, out: TextIO) -> int:
    text = read_profile(path, create=False)
    lines = text.rstrip("\n").split("\n")
    index = find_one(lines, old)
    removed = lines.pop(index).strip()
    updated = "\n".join(lines) + "\n"
    write_profile(path, updated)
    out.write(f"消しました: {removed}\n文字数: {len(text):,} → {len(updated):,} / {MAX_CHARS:,}\n")
    return report(verify(path, updated, None, removed), "読み直し、消した行は無い", out)


def cmd_check(path: Path, out: TextIO) -> int:
    text = read_profile(path, create=False)
    problems = []
    if len(text) > MAX_CHARS:
        problems.append(f"{len(text):,} 文字で、上限 {MAX_CHARS:,} 文字を超えています (古い行や重複を消す)")
    for number, line in enumerate(text.split("\n"), start=1):
        found = forbidden(line)
        if found:
            problems.append(f"{number} 行目: 書いてはいけないもの ({'、'.join(found)})")
    seen: dict[str, int] = {}
    for number, line in enumerate(text.split("\n"), start=1):
        if line.strip().startswith("- "):
            if line.strip() in seen:
                problems.append(f"{number} 行目: {seen[line.strip()]} 行目と同じ")
            seen.setdefault(line.strip(), number)
    if "【" in text:
        problems.append("雛形の【 】が残っています (書き換えるか、行を消す)")
    out.write(f"プロフィール: {path} ({len(text):,} / {MAX_CHARS:,} 文字)\n")
    out.write("".join(f"- {p}\n" for p in problems) or "問題はありません\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="利用者のプロフィール (memory/profile.md) を覚える・直す・忘れる")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="中身を行番号つきで出す")
    add = sub.add_parser("add", help="節の最後に 1 行足す")
    add.add_argument("--section", required=True, help="節の名前 (環境・立場・書き方の好み・よく使う場所。合わなければ新しい名前)")
    add.add_argument("--text", required=True, help="1 行 1 事実。言い切りで")
    replace = sub.add_parser("replace", help="語を含む 1 行を、新しい行にする")
    replace.add_argument("--old", required=True, help="直す行に含まれる語 (1 行に絞れる語)")
    replace.add_argument("--text", required=True, help="新しい行")
    remove = sub.add_parser("remove", help="語を含む 1 行を消す")
    remove.add_argument("--old", required=True, help="消す行に含まれる語 (1 行に絞れる語)")
    sub.add_parser("check", help="文字数・書いてはいけないもの・重複・雛形の残りを点検する (読み取りだけ)")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    path = profile_path()
    try:
        if args.command == "show":
            return cmd_show(path, out)
        if args.command == "add":
            return cmd_add(path, args.section, args.text, out)
        if args.command == "replace":
            return cmd_replace(path, args.old, args.text, out)
        if args.command == "remove":
            return cmd_remove(path, args.old, out)
        return cmd_check(path, out)
    except MemoryError_ as exc:
        err.write(f"エラー: {exc}\n")
        return 2
    except OSError as exc:
        err.write(f"エラー: プロフィールを読み書きできません: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
