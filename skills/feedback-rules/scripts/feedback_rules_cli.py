"""出力への指摘から作った注意点を、書く側のスキル (SKILL.md) に足す (スキル feedback-rules から呼ぶ)。標準ライブラリだけ。

  run.bat show <スキルのフォルダか SKILL.md>                 足した注意点、本文の大きさ、検査のスクリプトとテスト
  run.bat add  <スキル> "注意点の文" [--source 指摘の元] [--heading "## 指摘から足した注意点"]

- add は、了承された文だけに使う。同じ文 (空白・句読点の違いだけ) は足さない。
- 「## 指摘から足した注意点」の節に 1 行で足す。節が無ければ「## うまくいかないとき」(無ければ「## してはいけないこと」)の前、
  どちらも無ければ最後に作る。改行 (CRLF) と BOM は保つ。
- 足す前の写しを、作業フォルダの .handoff/feedback-rules/backup/<日時>/<スキル名>/SKILL.md に置く。
- 本文が上限 (200 行・8,000 文字。skill-creator の check と同じ) を超えるなら書かない (終了コード 2)。
- 運ばれたハーネスの写し (sample_opencode.json があり、Git でない) のスキルには書かない (運び直すと消えるため)。
- 書いた後に読み直し、最後の行に「検査: OK / NG」。NG は終了コード 6。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path
from typing import TextIO

DEFAULT_HEADING = "## 指摘から足した注意点"
BEFORE_HEADINGS = ("## うまくいかないとき", "## してはいけないこと")
# skills/skill-creator/scripts/skill_cli.py の BODY_* と同じ値 (ほかのスキルのソースは読み込まない決まりなので写す)
BODY_LINES_MAX, BODY_CHARS_MAX = 200, 8000
BODY_LINES_SOFT, BODY_CHARS_SOFT = 120, 5000
VERIFY_FAILED = 6


class Refused(Exception):
    """扱えない入力 (終了コード 2)。"""


def skill_file(raw: str, cwd: Path) -> Path:
    path = Path(raw).expanduser()
    path = (path if path.is_absolute() else cwd / path).resolve()
    if path.is_dir():
        path = path / "SKILL.md"
    if path.suffix.lower() != ".md" or not path.is_file():  # SKILL.md のほか、手順書の .md (見本など) も渡せる
        raise Refused(f"SKILL.md がありません: {path}")
    return path


def split_front(text: str) -> tuple[str, str]:
    m = re.match(r"﻿?---\r?\n.*?\r?\n---[ \t]*\r?\n", text, re.S)
    if not m:
        raise Refused("先頭に name と description の frontmatter がありません (スキルの SKILL.md ではない)")
    return text[: m.end()], text[m.end():]


def skill_name(text: str) -> str:
    front, _ = split_front(text)
    m = re.search(r"(?m)^name:[ \t]*(\S+)", front)
    if not m:
        raise Refused("frontmatter に name がありません (スキルの SKILL.md ではない)")
    return m.group(1).strip("\"'")


def is_dev_repo(folder: Path) -> bool:
    """開発用のリポジトリか (GitHub などのリモートがある)。会社の写しにも、ブリッジのアプリが .git を作るが、リモートは無い。"""
    git = folder / ".git"
    if git.is_file():  # git worktree
        return True
    try:
        return '[remote "' in (git / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def shipped_copy(path: Path) -> Path | None:
    """運ばれたハーネスの写し (ZIP やブリッジのアプリで置いたもの) の中なら、そのハーネスのフォルダ。"""
    for parent in path.parents:
        if (parent / "sample_opencode.json").is_file() and (parent / "AGENTS.md").is_file():
            return None if is_dev_repo(parent) else parent
    return None


def section_bounds(lines: list[str], heading: str) -> tuple[int, int] | None:
    """見出しの行と、節の終わり (次の ## の行か最後) の行番号。"""
    start = next((i for i, l in enumerate(lines) if l.rstrip() == heading), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return start, end


def rules_in(text: str, heading: str) -> list[str]:
    lines = text.replace("\r\n", "\n").split("\n")
    bounds = section_bounds(lines, heading)
    if not bounds:
        return []
    return [l[2:].strip() for l in lines[bounds[0] + 1: bounds[1]] if l.startswith("- ")]


def norm(text: str) -> str:
    text = re.sub(r"[((][^()()]*の指摘から[))]$", "", text.strip())
    return re.sub(r"[\s、。,.「」『』`]", "", text).lower()


def body_size(text: str) -> tuple[int, int]:
    _, body = split_front(text.replace("\r\n", "\n"))
    return len(body.splitlines()), len(body)


def insert_rule(text: str, line: str, heading: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    bounds = section_bounds(lines, heading)
    if bounds:
        start, end = bounds
        last = max((i for i in range(start + 1, end) if lines[i].startswith("- ")), default=start + 1)
        lines.insert(last + 1, line)
    else:
        block = [heading, "", line, ""]
        at = next((i for h in BEFORE_HEADINGS for i, l in enumerate(lines) if l.rstrip() == h), None)
        if at is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", *block]
        else:
            lines[at:at] = block
    return "\n".join(lines).replace("\n", newline)


def cmd_show(args: argparse.Namespace, cwd: Path, out: TextIO, now: dt.datetime) -> int:
    path = skill_file(args.skill, cwd)
    text = path.read_text(encoding="utf-8")
    n_lines, n_chars = body_size(text)
    rules = rules_in(text, args.heading)
    out.write(f"スキル: {skill_name(text)} ({path})\n")
    out.write(f"本文: {n_lines} 行・{n_chars} 文字 (上限 {BODY_LINES_MAX} 行・{BODY_CHARS_MAX:,} 文字)\n")
    out.write(f"注意点 ({len(rules)} 件) {args.heading}\n" + "".join(f"- {r}\n" for r in rules))
    folder = path.parent
    scripts = sorted(folder.glob("scripts/*.py"))
    checks = [p for p in scripts if re.search(r"add_parser\(\s*[\"']check[\"']|def (?:cmd_)?check\b", p.read_text(encoding="utf-8", errors="ignore"))]
    out.write("検査のスクリプト: " + (", ".join(f"{p.relative_to(folder).as_posix()} (check がある)" for p in checks) or "無し") + "\n")
    tests = sorted(folder.glob("tests/test_*.py"))
    out.write("テスト: " + (", ".join(p.relative_to(folder).as_posix() for p in tests) or "無し") + "\n")
    return 0


def cmd_add(args: argparse.Namespace, cwd: Path, out: TextIO, now: dt.datetime) -> int:
    rule = args.text.strip()
    if not rule or "\n" in rule or rule.startswith(("-", "#", "*")):
        raise Refused("注意点は 1 文 (1 行) で渡す。先頭に - や # を付けない")
    if not args.heading.startswith("## "):
        raise Refused("--heading は「## 」で始める")
    path = skill_file(args.skill, cwd)
    harness = shipped_copy(path)
    if harness:
        raise Refused(f"ハーネスの運ばれた写し ({harness}) のスキルには書きません (運び直すと消えるため)。"
                      "足す文を報告に書き、人がハーネスのリポジトリで足す")
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    name = skill_name(text)
    for r in rules_in(text, args.heading):
        if norm(r) == norm(rule):
            out.write(f"もうあります (足しませんでした): {r}\n")
            return 0
    date = now.strftime("%Y-%m-%d")
    line = f"- {rule}({date}、{args.source}の指摘から)" if args.source else f"- {rule}({date} の指摘から)"
    updated = insert_rule(text, line, args.heading)
    n_lines, n_chars = body_size(updated)
    if n_lines > BODY_LINES_MAX or n_chars > BODY_CHARS_MAX:
        raise Refused(f"足すと本文が {n_lines} 行・{n_chars} 文字になり、上限 ({BODY_LINES_MAX} 行・{BODY_CHARS_MAX:,} 文字) を超えます。"
                      "書いていません。毎回は要らない細部を references/ に移してから、もう一度足す")
    backup = cwd / ".handoff" / "feedback-rules" / "backup" / now.strftime("%Y%m%d-%H%M%S") / name / "SKILL.md"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup)
    path.write_bytes(updated.encode("utf-8"))
    out.write(f"足しました: {line}\n写し: {backup}\n本文: {n_lines} 行・{n_chars} 文字\n")
    if n_lines > BODY_LINES_SOFT or n_chars > BODY_CHARS_SOFT:
        out.write(f"注意: 本文が {BODY_LINES_SOFT} 行・{BODY_CHARS_SOFT:,} 文字を超えました。細部を references/ に分けることを考える\n")
    after = path.read_bytes().decode("utf-8")
    if line[2:] in rules_in(after, args.heading) and after.replace(line + ("\r\n" if "\r\n" in after else "\n"), "", 1).count(line) == 0:
        out.write("検査: OK\n")
        return 0
    out.write(f"検査: NG (足した行を読み直せません。写しから戻せます: {backup})\n")
    return VERIFY_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="指摘から作った注意点を、書く側のスキル (SKILL.md) に足す")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("show", help="足した注意点・本文の大きさ・検査のスクリプトとテスト (読み取り専用)")
    p.add_argument("skill", help="スキルのフォルダか SKILL.md")
    p.add_argument("--heading", default=DEFAULT_HEADING)
    p = sub.add_parser("add", help="了承された注意点を 1 つ足す")
    p.add_argument("skill", help="スキルのフォルダか SKILL.md")
    p.add_argument("text", help="注意点の 1 文")
    p.add_argument("--source", default="", help="どの指摘か (例: 週報、ノート名)")
    p.add_argument("--heading", default=DEFAULT_HEADING, help=f"足す節の見出し (既定「{DEFAULT_HEADING}」)")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None,
         cwd: Path | None = None, now: dt.datetime | None = None) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    cwd = (cwd or Path.cwd()).resolve()
    now = now or dt.datetime.now()
    try:
        return {"show": cmd_show, "add": cmd_add}[args.command](args, cwd, out, now)
    except Refused as exc:
        err.write(f"エラー: {exc}\n")
        return 2
    except (OSError, UnicodeDecodeError) as exc:
        err.write(f"エラー: 読み書きできません: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
