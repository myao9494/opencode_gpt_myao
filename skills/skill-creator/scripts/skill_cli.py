"""スキル (SKILL.md のフォルダ) を作る・点検する・試すコマンド (スキル skill-creator から呼ぶ)。

  where : 置き場所の候補 (ローカル / 大元) と、分け方の目安を出す (読み取り専用)
  init  : 雛形を置く。--scope local|global (または --dir) が要る。期待する動き evals/evals.json も先に置く
          (同名があれば止まる。上書きしない)。最後に読み直して「検査: OK / NG」(NG は終了コード 6)
  check : 点検する (読み取り専用)。長さの上限・分け方・evals・run.bat などの形。エラーがあれば終了コード 1
  test  : check と、スキルの tests/ の単体テストをまとめて動かし、「検査: OK / NG」を出す
  trial : `opencode run --format json` で evals の依頼を 1 つずつ実際に送り、スキルが使われたかを数える
          (試しは毎回、一時フォルダの写しで動かす。結果は .handoff/skill_<名前>/trial/ に残す)

標準ライブラリだけで動く。ファイルを消す機能は無い (一時フォルダの後片付けを除く)。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_MAX = 64
BUILTIN_SKILLS = {"browser"}  # OpenCode が内蔵するスキル。同じ名前だと取り違えられる (1.21.5)
VERIFY_FAILED = 6
DESCRIPTION_MAX = 1024  # Agent Skills の仕様の上限
DESCRIPTION_SOFT = 120  # これを超えたら注意 (説明文は毎回すべての会話で読まれる)
# 本文の上限 (社内 LLM は窓が小さい。日本語は 1 文字 = 1〜2 トークン)。
# 2026-12-10 の時点で、ハーネスの一番長いスキル (outlook-mail・app-ecosystem) が 197 行・8,000 文字弱。
# 仕様 (agentskills.io) の目安は 500 行・5,000 トークン未満。これより増やすときは references/ に分ける。
BODY_LINES_MAX = 200
BODY_CHARS_MAX = 8000
BODY_LINES_SOFT = 120
BODY_CHARS_SOFT = 5000
REFERENCE_TOC_LINES = 100  # これを超える references/ のファイルには、先頭に目次
TRIGGERS_MIN = 3  # 使われるべき依頼・使われてはいけない依頼の、それぞれの最低数
EVALS_MIN = 1
KNOWN_KEYS = {"name", "description", "license", "compatibility", "metadata"}
PLACEHOLDER = "(ここに"  # 雛形の書きかけの印
WHEN_WORDS = ("とき", "時に", "使う", "頼まれ", "言われ", "when", "When")
EXTRA_DOCS = ("README.md", "CHANGELOG.md", "INSTALLATION_GUIDE.md", "QUICK_REFERENCE.md")
HTTP_RE = re.compile(r"^\s*(?:import requests|from requests\b|import httpx|from httpx\b|import urllib\.request|from urllib\.request|from urllib import request|import http\.client|from http\.client)", re.M)
WINDOWS_AUTH_RE = re.compile(r"windows_http|HttpNegotiateAuth|requests_negotiate_sspi")
LOCAL_DIRS = (".opencode", ".agents", ".claude")

SKILL_TEMPLATE = """---
name: {name}
description: (ここに: 何をするか。いつ使うか(「〜して」と頼まれたとき。言いそうな言葉を 2〜3 個)。80 文字くらいまで)
---

## 前提

{run_line}- (ここに: 使う道具・フォルダ・設定。無ければこの行を消す)

## 守ること

- (ここに: してはいけないこと。理由を短く添える)

## 手順

1. (ここに: 最初にすること。コマンドは、そのまま使える例で書く)
2. (ここに: 次にすること)
3. 報告する: (ここに: 報告に書くこと)

## うまくいかないとき

- (ここに: 出るエラーの文と、そのときにすること。探し回らず、止めて報告する、など)
"""

RUN_LINE = "- 実行: 作業フォルダのまま `<スキルのフォルダ>\\run.bat 引数`(Mac・Linux は `run.sh`)。`cd` しない。使い方は `run.bat --help`。\n"

RUN_BAT = """@echo off
rem Run {module}.py. It needs only the standard library, so it works without the venv too.
rem This file must stay ASCII only (cmd.exe on Japanese Windows may misread other characters).
setlocal
rem Python on Japanese Windows writes Shift-JIS by default. opencode reads UTF-8.
set "PYTHONUTF8=1"
set "PY=%~dp0..\\..\\.venv\\Scripts\\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0scripts\\{module}.py" %*
exit /b %ERRORLEVEL%
"""

RUN_SH = """#!/bin/sh
# Run {module}.py (Mac / Linux). The Windows version is run.bat. Same arguments.
# It needs only the standard library, so it works without the venv too.
# This file must stay ASCII only, with LF line endings.
here=$(cd "$(dirname "$0")" && pwd -P)  # resolve links: the .venv is next to the real skills folder
PY="$here/../../.venv/bin/python"
if [ ! -x "$PY" ]; then
  # No venv: pick a Python 3.10 or later (macOS /usr/bin/python3 is often 3.9, which the scripts do not support)
  PY=
  for c in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /usr/local/bin/python3 "$HOME/.local/bin/python3"; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY=$c; break; fi
  done
  if [ -z "$PY" ]; then
    echo "Error: Python 3.10 or later was not found. Stop and report this to the user (do not search for Python yourself)." >&2
    exit 1
  fi
fi
export PYTHONUTF8=1
exec "$PY" "$here/scripts/{module}.py" "$@"
"""

CLI_TEMPLATE = '''"""{name} のコマンド (スキル {name} から呼ぶ)。標準ライブラリだけで書く。"""
from __future__ import annotations

import argparse
import sys



def cmd_hello(args: argparse.Namespace) -> int:
    # (ここに: 処理を書く。雛形の例なので、要らなければ消す)
    print(f"こんにちは、{{args.who}}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="{name}")
    sub = parser.add_subparsers(dest="command", required=True)
    hello = sub.add_parser("hello", help="例のコマンド")
    hello.add_argument("who")
    hello.set_defaults(func=cmd_hello)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # 引数の誤りの文 (標準エラー) も UTF-8 にする
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
'''

TEST_TEMPLATE = '''"""{module} のテスト。実行: python -m unittest discover -s <スキルのフォルダ>/tests -v
先に、期待する動きをテストに書き、それから scripts/ を直す (テスト駆動)。"""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import {module} as cli  # noqa: E402


class HelloTests(unittest.TestCase):
    def test_hello(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["hello", "世界"]), 0)
        self.assertIn("世界", out.getvalue())


if __name__ == "__main__":
    unittest.main()
'''


def evals_template(name: str, scope: str) -> str:
    data = {
        "skill_name": name,
        "scope": scope,
        "triggers": {
            "should": [f"(ここに: このスキルを使うべき依頼 {i}。ファイル名・数値の入った、実際に言いそうな言い方)" for i in (1, 2, 3)],
            "should_not": [{"prompt": f"(ここに: 似ているが、ほかのスキルの出番の依頼 {i})", "instead": "(ここに: 代わりに使うスキル・子の名前)"} for i in (1, 2, 3)],
        },
        "evals": [{
            "id": "basic",
            "prompt": "(ここに: 試す依頼。使うファイルは evals/files/ に置き、evals/files/〜 と書く)",
            "files": [],
            "expected_output": "(ここに: 期待する結果を、人の言葉で)",
            "expect": {"commands": [], "output_contains": []},
        }],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


class SkillError(Exception):
    pass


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


# ---------------------------------------------------------------- 置き場所

def is_harness(folder: Path) -> bool:
    """ハーネスのリポジトリ (skills/ と agents/ と AGENTS.md がある)。"""
    return (folder / "skills").is_dir() and (folder / "agents").is_dir() and (folder / "AGENTS.md").is_file()


def is_dev_repo(folder: Path) -> bool:
    """開発用のリポジトリか (GitHub などのリモートがある)。会社の写しにも、ブリッジのアプリが .git を作るが、リモートは無い。"""
    git = folder / ".git"
    if git.is_file():  # git worktree
        return True
    try:
        return '[remote "' in (git / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def harness_root() -> Path:
    """大元 (OpenCode のハーネス) の場所。環境変数 OPENCODE_HARNESS_DIR、無ければこのスクリプトから 3 つ上 (リンクはたどる)。"""
    env = os.environ.get("OPENCODE_HARNESS_DIR")
    return Path(env).expanduser().resolve() if env else Path(__file__).resolve().parents[3]


def local_parent(work: Path) -> Path | None:
    """ローカルのスキルの置き場所。Vault のように .agents/skills/ があれば、そこ。無ければ .opencode/skills/。ハーネスの中では無し。"""
    if is_harness(work):
        return None
    agents = work / ".agents" / "skills"
    return agents if agents.is_dir() else work / ".opencode" / "skills"


def global_parent(work: Path) -> tuple[Path, str]:
    """大元のスキルの置き場所と、置き方 (direct: そのまま置く / draft: 下書きに置き、人がハーネスへ写す)。"""
    if is_harness(work):
        return work / "skills", "direct"
    root = harness_root()
    if is_harness(root) and is_dev_repo(root):
        return root / "skills", "direct"
    return work / ".handoff" / "skill-global", "draft"


def skill_names(parent: Path | None) -> list[str]:
    if not parent or not parent.is_dir():
        return []
    return sorted(p.name for p in parent.iterdir() if (p / "SKILL.md").is_file())


def cmd_where(args: argparse.Namespace, out: TextIO) -> int:
    work = Path.cwd().resolve()
    local = local_parent(work)
    glob, mode = global_parent(work)
    print(f"作業フォルダ: {work}", file=out)
    if local:
        names = skill_names(local)
        print(f"ローカル(このフォルダの中の作業だけで使う): {local}" + (f"  既存: {', '.join(names)}" if names else ""), file=out)
    else:
        print("ローカル: 作れません(ここはハーネスのリポジトリ。AI_work の雛形などは --dir で場所を指定)", file=out)
    names = skill_names(harness_root() / "skills")
    print(f"大元(どのフォルダの作業でも使う): {harness_root() / 'skills'}" + (f"  既存: {', '.join(names)}" if names else ""), file=out)
    if mode == "direct":
        print(f"  大元に作るときは、ここへそのまま置く: {glob}", file=out)
    else:
        print(f"  大元は運ばれた写しなので直接は書かない。大元に作るときは下書き {glob} に置き、仕上がったら人がハーネスのリポジトリへ写す", file=out)
    print("分け方の目安:", file=out)
    print("- ローカル: このフォルダの決まり(フォルダ構成・ノートの書式・タグ)に依存する部分。大元の部品を順に呼んでまとめる部分", file=out)
    print("- 大元: ファイル形式の変換・Outlook・Office・社内システムなど、ほかのフォルダでも同じに使える部分", file=out)
    print("- 両方が要るなら、汎用の部分を大元、つなぎをローカルに分ける(手本: Vault の mail-to-note が、大元の outlook-mail・doc-convert・office-pdf を呼ぶ)", file=out)
    print("次に: 部品ごとの分け方の案(ローカル / 大元 と理由)をユーザーに見せ、ユーザーに確認を取ってから、init --scope で作る。", file=out)
    return 0


# ---------------------------------------------------------------- init

def module_name(name: str) -> str:
    return name.replace("-", "_") + "_cli"


def write_new(path: Path, text: str, *, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": 既にあれば失敗 (上書きしない)
        f.write(text)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def cmd_init(args: argparse.Namespace, out: TextIO) -> int:
    name = args.name
    if not NAME_RE.match(name) or len(name) > NAME_MAX:
        raise SkillError(f"名前「{name}」は使えません。英小文字・数字・ハイフンで、{NAME_MAX} 文字まで(例: cost-report)")
    if name in BUILTIN_SKILLS:
        raise SkillError(f"名前「{name}」は、OpenCode の内蔵スキルと同じ名前なので使えません(取り違えられる。別の名前にする)")
    if not args.scope and not args.dir:
        print("エラー: 置き場所を --scope local か --scope global で指定してください(先に where で候補を見て、ユーザーに確認を取る)", file=out)
        raise SystemExit(2)
    work = Path.cwd().resolve()
    local = local_parent(work)
    glob, mode = global_parent(work)
    if args.dir:
        parent, mode = Path(args.dir).resolve(), "dir"
    elif args.scope == "local":
        if local is None:
            raise SkillError("ここはハーネスのリポジトリなので、ローカルのスキルは作れません。大元なら --scope global にする(AI_work の雛形などは --dir で場所を指定)")
        parent, mode = local, "local"
    else:
        parent = glob
    folder = parent / name
    if folder.exists():
        raise SkillError(f"すでにあります: {folder}(上書きしません。別の名前にするか、既存のスキルを直してください)")
    for other in {local, glob, harness_root() / "skills"} - {None, parent}:
        if (other / name).exists():
            raise SkillError(f"同じ名前のスキルが {other / name} にあります(同じ名前だと、どちらか一方しか使われない。別の名前にするか、そのスキルを直す)")
    module = module_name(name)
    files = [
        (folder / "SKILL.md", SKILL_TEMPLATE.format(name=name, run_line=RUN_LINE if args.script else ""), False),
        (folder / "evals" / "evals.json", evals_template(name, args.scope or "dir"), False),
    ]
    if args.script:
        files += [
            (folder / "run.bat", RUN_BAT.format(module=module), False),
            (folder / "run.sh", RUN_SH.format(module=module), True),
            (folder / "scripts" / f"{module}.py", CLI_TEMPLATE.format(name=name), False),
            (folder / "tests" / f"test_{name.replace('-', '_')}.py", TEST_TEMPLATE.format(module=module), False),
        ]
    for path, text, executable in files:
        write_new(path, text, executable=executable)
    print(f"作成: {folder}", file=out)
    for path, _, _ in files:
        print(f"  {path.relative_to(folder).as_posix()}", file=out)
    if mode == "local":
        print("置き場所: ローカル(この作業フォルダの中だけで使える)", file=out)
    elif mode == "direct":
        print("置き場所: 大元(ハーネスのリポジトリ)。ハーネスの決まり: README のスキルの表・CHANGELOG に書き、python run_tests.py を通す", file=out)
    elif mode == "draft":
        print(f"置き場所: 大元の下書き。大元 {harness_root()} は運ばれた写しなので直接は書かない(運び直しで消える)。"
              "仕上がったら、人がハーネスのリポジトリの skills/ へ写す", file=out)
    print("次に: 先に evals/evals.json(使われるべき依頼・使われてはいけない依頼・確かめる例)を書き、"
          "次に SKILL.md の「(ここに」をすべて書き換え、test で点検する。", file=out)
    problems = verify_init(folder, name, files)
    if problems:
        print("検査: NG — " + " / ".join(problems) + "。ここで止めて、そのまま人に報告する", file=out)
        return VERIFY_FAILED
    print(f"検査: OK — 読み直し、{len(files)} 個のファイルが雛形どおりで、SKILL.md の name は {name}", file=out)
    return 0


def verify_init(folder: Path, name: str, files: list[tuple[Path, str, bool]]) -> list[str]:
    """置いた雛形を読み直し、書いた中身と同じか、name が合っているか、run.sh が実行できるかを確かめる。"""
    problems: list[str] = []
    for path, text, executable in files:
        rel = path.relative_to(folder).as_posix()
        try:
            written = read_back_text(path)
        except (OSError, UnicodeError):
            problems.append(f"{rel} を読み直せません")
            continue
        if written != text:
            problems.append(f"{rel} の中身が、雛形と違います")
        if executable and os.name != "nt" and not os.access(path, os.X_OK):
            problems.append(f"{rel} に実行の権限がありません")
        if path.name == "run.bat" and not path.read_bytes().isascii():
            problems.append("run.bat に ASCII 以外の文字があります (cmd.exe で文字化けする)")
    front, _ = split_frontmatter((folder / "SKILL.md").read_text(encoding="utf-8")) if (folder / "SKILL.md").is_file() else (None, "")
    if top_level_keys(front or "").get("name") != name:
        problems.append(f"SKILL.md の name が {name} ではありません")
    return problems


# ---------------------------------------------------------------- check

def split_frontmatter(text: str) -> tuple[str | None, str]:
    text = text.lstrip("﻿")
    if not text.startswith("---"):
        return None, text
    lines = text.splitlines()
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1 :])
    return None, text


def top_level_keys(front: str) -> dict[str, str]:
    keys: dict[str, str] = {}
    for line in front.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            keys[m.group(1)] = m.group(2).strip().strip("\"'")
    return keys


def is_ascii(data: bytes) -> bool:
    try:
        data.decode("ascii")
        return True
    except UnicodeDecodeError:
        return False


def size_problems(body: str) -> tuple[list[str], list[str]]:
    """本文の長さ (社内 LLM の小さい窓に合わせた上限)。ハーネスの整合性テストもこれを使う。"""
    errors: list[str] = []
    notes: list[str] = []
    lines = len(body.splitlines())
    chars = len(body)
    if lines > BODY_LINES_MAX:
        errors.append(f"本文が {lines} 行です(上限 {BODY_LINES_MAX} 行。細部を references/ に分け、本文から「〜のときだけ読む」で指す)")
    elif lines > BODY_LINES_SOFT:
        notes.append(f"本文が {lines} 行です。{BODY_LINES_SOFT} 行を超えたら、毎回は要らない細部を references/ に分けることを考える")
    if chars > BODY_CHARS_MAX:
        errors.append(f"本文が {chars:,} 文字です(上限 {BODY_CHARS_MAX:,} 文字。社内 LLM の窓は小さい。細部を references/ に分ける)")
    elif chars > BODY_CHARS_SOFT:
        notes.append(f"本文が {chars:,} 文字です。{BODY_CHARS_SOFT:,} 文字を超えたら、細部を references/ に分けることを考える")
    return errors, notes


def check_folder(folder: Path, require_evals: bool = True) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    skill = folder / "SKILL.md"
    if not folder.is_dir():
        return [f"フォルダがありません: {folder}"], notes
    if not skill.is_file():
        return ["SKILL.md がありません(スキルのフォルダには必須)"], notes
    text = skill.read_text(encoding="utf-8")
    front, body = split_frontmatter(text)
    if front is None:
        errors.append("SKILL.md の先頭に frontmatter(--- で挟んだ name と description)がありません")
        front = ""
    keys = top_level_keys(front)
    name = keys.get("name", "")
    description = keys.get("description", "")
    if not name:
        errors.append("frontmatter に name がありません")
    elif not NAME_RE.match(name) or len(name) > NAME_MAX:
        errors.append(f"name「{name}」は使えません(英小文字・数字・ハイフン、{NAME_MAX} 文字まで)")
    elif name in BUILTIN_SKILLS:
        errors.append(f"name「{name}」は、OpenCode の内蔵スキルと同じ名前です(取り違えられる。別の名前にする)")
    elif name != folder.name:
        errors.append(f"name「{name}」がフォルダ名「{folder.name}」と違います(同じにする)")
    if not description:
        errors.append("frontmatter に description がありません(いつ使うかを書く。モデルはこれを見て使うかを決める)")
    elif len(description) > DESCRIPTION_MAX:
        errors.append(f"description が {len(description)} 文字です(上限 {DESCRIPTION_MAX})")
    else:
        if len(description) > DESCRIPTION_SOFT:
            notes.append(f"description が {len(description)} 文字です。毎回すべての会話で読まれるので、{DESCRIPTION_SOFT} 文字くらいまでに縮める")
        if PLACEHOLDER not in description and not any(word in description for word in WHEN_WORDS):
            notes.append("description に、いつ使うか(「〜して」と頼まれたとき)がありません。本文は使うと決めた後にしか読まれない")
    for key in sorted(set(keys) - KNOWN_KEYS):
        notes.append(f"frontmatter の「{key}」は、OpenCode では使われません")
    if PLACEHOLDER in text:
        errors.append(f"雛形の「{PLACEHOLDER}…)」が {text.count(PLACEHOLDER)} か所残っています(書き換えるか、行を消す)")
    if not body.strip():
        errors.append("本文がありません(手順を書く)")
    else:
        size_errors, size_notes = size_problems(body)
        errors += size_errors
        notes += size_notes
    for ref in sorted(set(re.findall(r"(?<![\w./-])((?:references|scripts|assets)/[\w./-]+\.\w+)", body))):
        if "<" in ref or "*" in ref:
            continue
        if not (folder / ref).exists():
            errors.append(f"本文が指す {ref} がありません")
    for extra in EXTRA_DOCS:
        if (folder / extra).exists():
            notes.append(f"スキルのフォルダに {extra} は要りません(モデルが使う情報は SKILL.md と references/ に書く)")
    notes += check_references(folder)
    errors_run, notes_run = check_run_files(folder, body)
    errors += errors_run
    notes += notes_run
    errors_py, notes_py = check_scripts(folder)
    errors += errors_py
    notes += notes_py
    notes += check_shadow(folder)
    if require_evals:
        errors += check_evals(folder, folder.name)
    return errors, notes


def check_references(folder: Path) -> list[str]:
    notes: list[str] = []
    refs = folder / "references"
    if not refs.is_dir():
        return notes
    for path in sorted(refs.glob("*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(folder).as_posix()
        nested = [r for r in re.findall(r"references/[\w./-]+\.\w+", text) if r != rel]
        if nested:
            notes.append(f"{rel} が {nested[0]} を指しています(参照は SKILL.md から 1 段まで。モデルは 2 段目を読み落とす)")
        if len(text.splitlines()) > REFERENCE_TOC_LINES and "目次" not in text[:2000] and "Contents" not in text[:2000]:
            notes.append(f"{rel} は {REFERENCE_TOC_LINES} 行を超えるので、先頭に目次を置く(部分だけ読まれても全体が分かるように)")
    return notes


def check_scripts(folder: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    scripts = sorted((folder / "scripts").glob("*.py")) if (folder / "scripts").is_dir() else []
    if scripts and not any((folder / "tests").glob("test*.py")):
        errors.append("scripts/ があるのに tests/ にテストがありません(先に期待する動きをテストに書く)")
    for path in scripts:
        text = path.read_text(encoding="utf-8", errors="replace")
        if HTTP_RE.search(text) and not WINDOWS_AUTH_RE.search(text):
            notes.append(f"scripts/{path.name} が HTTP で通信しています。社内のサーバーなら、スキル python-coding の「社内への HTTP 通信」(Windows 認証)の形にする")
    return errors, notes


def check_shadow(folder: Path) -> list[str]:
    """ローカルのスキルが、大元のスキルと同じ名前か (同じ名前だと、一方しか使われない)。"""
    parent = folder.resolve().parent
    if parent.name != "skills" or parent.parent.name not in LOCAL_DIRS:
        return []
    other = harness_root() / "skills" / folder.name
    if other.is_dir() and other.resolve() != folder.resolve():
        return [f"大元のスキルと同じ名前です: {other}(OpenCode は .opencode/skills のものを優先し、.agents/skills・.claude/skills のものは大元に負ける。別の名前にする)"]
    return []


def load_evals(folder: Path) -> tuple[dict[str, Any] | None, list[str]]:
    path = folder / "evals" / "evals.json"
    if not path.is_file():
        return None, ["evals/evals.json がありません(先に、使われるべき依頼・使われてはいけない依頼・確かめる例を書く。init が雛形を置く)"]
    raw = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, [f"evals/evals.json が JSON として読めません: {exc}"]
    if not isinstance(data, dict):
        return None, ["evals/evals.json の中身は {…} の形にする"]
    errors = []
    if PLACEHOLDER in raw:
        errors.append(f"evals/evals.json に雛形の「{PLACEHOLDER}…)」が {raw.count(PLACEHOLDER)} か所残っています")
    return data, errors


def trigger_items(data: dict[str, Any]) -> tuple[list[str], list[dict[str, str]]]:
    triggers = data.get("triggers") or {}
    should = [p for p in triggers.get("should") or [] if isinstance(p, str) and p.strip()]
    should_not = []
    for item in triggers.get("should_not") or []:
        if isinstance(item, str) and item.strip():
            should_not.append({"prompt": item, "instead": ""})
        elif isinstance(item, dict) and str(item.get("prompt", "")).strip():
            should_not.append({"prompt": str(item["prompt"]), "instead": str(item.get("instead", ""))})
    return should, should_not


def check_evals(folder: Path, name: str) -> list[str]:
    data, errors = load_evals(folder)
    if data is None:
        return errors
    if data.get("skill_name") != name:
        errors.append(f"evals/evals.json の skill_name「{data.get('skill_name')}」がフォルダ名「{name}」と違います")
    should, should_not = trigger_items(data)
    if len(should) < TRIGGERS_MIN:
        errors.append(f"evals/evals.json の使われるべき依頼が {len(should)} 個です({TRIGGERS_MIN} 個以上。言い方を変えて)")
    if len(should_not) < TRIGGERS_MIN:
        errors.append(f"evals/evals.json の使われてはいけない依頼が {len(should_not)} 個です({TRIGGERS_MIN} 個以上。似ているが、ほかのスキルの出番の依頼)")
    evals = [e for e in data.get("evals") or [] if isinstance(e, dict)]
    if len(evals) < EVALS_MIN:
        errors.append(f"evals/evals.json の evals が {len(evals)} 個です({EVALS_MIN} 個以上。試す依頼と、確かめること expect)")
    for item in evals:
        label = item.get("id", "?")
        if not str(item.get("prompt", "")).strip():
            errors.append(f"evals/evals.json の evals「{label}」に prompt がありません")
        for rel in item.get("files") or []:
            if not (folder / rel).exists():
                errors.append(f"evals/evals.json の evals「{label}」が使う {rel} がありません")
    return errors


def check_run_files(folder: Path, body: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    bat, sh = folder / "run.bat", folder / "run.sh"
    scripts: dict[str, str] = {}
    for path in (bat, sh):
        if not path.exists():
            continue
        raw = path.read_bytes()
        if not is_ascii(raw):
            errors.append(f"{path.name} に ASCII 以外の文字があります(日本語の Windows の cmd.exe が読み違える。コメントも英語にする)")
        if b"PYTHONUTF8=1" not in raw:
            notes.append(f"{path.name} に PYTHONUTF8=1 がありません(日本語の Windows では、Python の出力が Shift-JIS になり、OpenCode で化ける)")
        m = re.search(r"scripts[\\/]([\w-]+\.py)", raw.decode("utf-8", "replace"))
        if m:
            scripts[path.name] = m.group(1)
            if not (folder / "scripts" / m.group(1)).is_file():
                errors.append(f"{path.name} が呼ぶ scripts/{m.group(1)} がありません")
        else:
            errors.append(f"{path.name} が scripts/ の Python を呼んでいません")
    if sh.exists():
        raw = sh.read_bytes()
        if b"\r\n" in raw:
            errors.append("run.sh の改行が CRLF です(LF にする。CRLF だと Mac・Linux で動かない)")
        if b"exec " not in raw:
            notes.append("run.sh が exec で呼んでいません(終了コードが伝わらないことがある)")
        if os.name == "posix" and not os.access(sh, os.X_OK):
            errors.append("run.sh に実行権限がありません(chmod +x run.sh)")
        if "run.sh" not in body:
            notes.append("本文に run.sh の案内がありません(「Mac・Linux は run.sh」と書く)")
    if bat.exists() and not sh.exists():
        notes.append("run.bat だけで run.sh がありません(Windows 専用なら、そのままでよい)")
    if sh.exists() and not bat.exists():
        errors.append("run.sh だけで run.bat がありません(会社の Windows で使えない)")
    if len(set(scripts.values())) > 1:
        errors.append(f"run.bat と run.sh が違うスクリプトを呼んでいます: {scripts}")
    if (folder / "scripts").is_dir() and not bat.exists():
        notes.append("scripts/ があるのに run.bat がありません(入口を run.bat・run.sh にすると、許可と手順が揃う)")
    return errors, notes


def cmd_check(args: argparse.Namespace, out: TextIO) -> int:
    folder = Path(args.folder).resolve()
    errors, notes = check_folder(folder, require_evals=not args.no_evals)
    print(f"点検: {folder}", file=out)
    for message in errors:
        print(f"エラー: {message}", file=out)
    for message in notes:
        print(f"注意: {message}", file=out)
    if not errors and not notes:
        print("問題なし", file=out)
    else:
        print(f"エラー {len(errors)} 件、注意 {len(notes)} 件", file=out)
    return 1 if errors else 0


# ---------------------------------------------------------------- test

def cmd_test(args: argparse.Namespace, out: TextIO) -> int:
    folder = Path(args.folder).resolve()
    errors, notes = check_folder(folder, require_evals=not args.no_evals)
    print(f"点検: エラー {len(errors)} 件、注意 {len(notes)} 件", file=out)
    for message in errors:
        print(f"エラー: {message}", file=out)
    for message in notes:
        print(f"注意: {message}", file=out)
    problems = [f"点検のエラー {len(errors)} 件"] if errors else []
    tests = folder / "tests"
    unit = "単体テスト: なし(scripts/ が無い)"
    if any(tests.glob("test*.py")):
        result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(tests)], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"}, timeout=args.timeout)
        ran = next((line for line in reversed(result.stderr.splitlines()) if line.startswith("Ran ")), "")
        if result.returncode == 0:
            unit = f"単体テスト: OK({ran})"
        else:
            unit = f"単体テスト: NG({ran})"
            problems.append("単体テストが失敗")
            print(result.stderr[-3000:], file=out)
    print(unit, file=out)
    if problems:
        print("検査: NG — " + " / ".join(problems) + "。上のエラーを直してから、もう一度 test", file=out)
        return 1
    print(f"検査: OK — 点検のエラー 0 件。{unit}", file=out)
    return 0


# ---------------------------------------------------------------- trial

@dataclass
class Run:
    skills: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    text: str = ""
    errors: list[str] = field(default_factory=list)


def strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_in(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings_in(v)]
    return []


def parse_events(output: str) -> Run:
    """`opencode run --format json` の出力 (1 行に 1 つの JSON) から、読み込んだスキル・実行したコマンド・答え・エラーを拾う。"""
    run = Run()
    texts: list[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        part = event.get("part") or {}
        if kind == "tool_use":
            state = part.get("state") or {}
            tool_input = state.get("input") or {}
            if part.get("tool") == "skill":
                skill = tool_input.get("id") or tool_input.get("name")
                if skill:
                    run.skills.append(str(skill))
            else:
                run.commands.append(" ".join(strings_in(tool_input)))
        elif kind == "text":
            texts.append(str(part.get("text", "")))
        elif kind == "error":
            error = event.get("error") or {}
            run.errors.append(str(error.get("message") or error.get("type") or error) if isinstance(error, dict) else str(error))
    run.text = "\n".join(texts)
    return run


def find_opencode(value: str | None) -> list[str]:
    value = value or os.environ.get("OPENCODE_BIN") or "opencode"
    path = Path(value)
    if not path.is_file():
        found = shutil.which(value)
        if not found:
            raise SkillError(f"opencode が見つかりません: {value}(--opencode で opencode のパスを渡す。探し回らず、止めて報告する)")
        path = Path(found)
    if path.suffix == ".py":
        return [sys.executable, str(path)]
    return [str(path)]


def prepare_workdir(folder: Path, name: str) -> Path:
    """試しのフォルダ (一時フォルダ) を作り、スキルを .opencode/skills/<名前>/ に、evals/files/ を同じ相対パスに写す。"""
    work = Path(tempfile.mkdtemp(prefix=f"skilltrial_{name}_"))
    ignore = shutil.ignore_patterns("__pycache__", ".handoff", "*.pyc")
    shutil.copytree(folder, work / ".opencode" / "skills" / name, ignore=ignore)
    files = folder / "evals" / "files"
    if files.is_dir():
        shutil.copytree(files, work / "evals" / "files", ignore=ignore)
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=work, capture_output=True)
    return work


@dataclass
class Case:
    kind: str  # should / should_not / eval
    prompt: str
    instead: str = ""
    expect: dict[str, Any] = field(default_factory=dict)
    hits: int = 0
    runs: int = 0
    seen: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def judge_eval(case: Case, run: Run, name: str) -> tuple[bool, list[str]]:
    missing = []
    if name not in run.skills:
        missing.append(f"スキル {name} を読み込んでいない")
    commands = "\n".join(run.commands)
    for command in case.expect.get("commands") or []:
        if command not in commands:
            missing.append(f"コマンド {command}")
    for word in case.expect.get("output_contains") or []:
        if word not in run.text:
            missing.append(f"答えの「{word}」")
    return not missing, missing


def cmd_trial(args: argparse.Namespace, out: TextIO) -> int:
    folder = Path(args.folder).resolve()
    name = folder.name
    data, errors = load_evals(folder)
    if data is not None:
        errors = check_evals(folder, name)
    if errors:
        for message in errors:
            print(f"エラー: {message}", file=out)
        print("検査: NG — evals/evals.json を直してから試す", file=out)
        return 1
    base = find_opencode(args.opencode)
    should, should_not = trigger_items(data or {})
    cases: list[Case] = []
    if args.only in ("all", "triggers"):
        cases += [Case("should", p) for p in should] + [Case("should_not", i["prompt"], i["instead"]) for i in should_not]
    if args.only in ("all", "evals"):
        cases += [Case("eval", str(e["prompt"]), expect=e.get("expect") or {}) for e in (data or {}).get("evals") or [] if isinstance(e, dict)]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = Path.cwd().resolve() / ".handoff" / f"skill_{name}" / "trial" / stamp
    (out_dir / "runs").mkdir(parents=True, exist_ok=True)
    command_base = [*base, "run", "--format", "json", "--archived", "--standalone"]
    if args.model:
        command_base += ["-m", args.model]
    if args.agent:
        command_base += ["--agent", args.agent]
    where = args.workdir or "毎回、一時フォルダの写し"
    print(f"試し: {name}(opencode run、{args.repeat} 回ずつ、作業フォルダ: {where})", file=out)
    fatal = ""
    index = 0
    for case in cases:
        for _ in range(args.repeat):
            index += 1
            work = Path(args.workdir).resolve() if args.workdir else prepare_workdir(folder, name)
            try:
                # opencode は作業フォルダを PWD の環境変数で決める (v2.2.6 で確かめた)。cwd だけだと、本物のフォルダで動く
                env = {**os.environ, "PWD": str(work)}
                done = subprocess.run([*command_base, case.prompt], cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=args.timeout)
                stdout = done.stdout.decode("utf-8", "replace")
                stderr = done.stderr.decode("utf-8", "replace")
            except subprocess.TimeoutExpired:
                fatal = f"時間切れ({args.timeout} 秒): {case.prompt}。--timeout を延ばすか、依頼を確かめる"
                break
            finally:
                if not args.workdir:
                    shutil.rmtree(work, ignore_errors=True)
            (out_dir / "runs" / f"{index:03d}.jsonl").write_text(stdout, encoding="utf-8")
            run = parse_events(stdout)
            if run.errors:
                fatal = f"opencode のエラー: {run.errors[0]}(モデル・設定を確かめる。使われなかったとは数えない)"
                break
            if done.returncode != 0 and not stdout.strip():
                fatal = f"opencode が失敗しました(終了コード {done.returncode}): {stderr.strip()[-500:]}"
                break
            case.runs += 1
            case.seen += [s for s in run.skills if s not in case.seen]
            if case.kind == "eval":
                ok, missing = judge_eval(case, run, name)
                case.hits += ok
                case.missing = missing or case.missing
            else:
                case.hits += name in run.skills
        if fatal:
            break
    lines, passed_all = report_cases(cases, args.threshold, name)
    for line in lines:
        print(line, file=out)
    result = {
        "skill": name, "passed": passed_all and not fatal, "fatal": fatal, "command": command_base, "repeat": args.repeat,
        "threshold": args.threshold,
        "cases": [{"kind": c.kind, "prompt": c.prompt, "instead": c.instead, "hits": c.hits, "runs": c.runs, "skills_seen": c.seen, "missing": c.missing} for c in cases],
    }
    (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"結果: {out_dir / 'result.json'}(opencode の出力は runs/)", file=out)
    if fatal:
        print(f"検査: NG — {fatal}", file=out)
        return 1
    if not passed_all:
        print("直し方: 使われるべきなのに使われない → description に、その言い方(ユーザーの言葉)を足す。"
              "使われてはいけないのに使われる → description に、何には使わないか(代わりのスキル)を書く。直したら、もう一度 trial", file=out)
        print("検査: NG — 上の NG の依頼を直す", file=out)
        return 1
    print("検査: OK — すべての依頼が期待どおり", file=out)
    return 0


def report_cases(cases: list[Case], threshold: float, name: str) -> tuple[list[str], bool]:
    lines: list[str] = []
    totals: dict[str, list[int]] = {"should": [0, 0], "should_not": [0, 0], "eval": [0, 0]}
    labels = {"should": "使われるべき", "should_not": "使われてはいけない", "eval": "evals"}
    for case in cases:
        if not case.runs:
            continue
        rate = case.hits / case.runs
        ok = rate < threshold if case.kind == "should_not" else rate >= threshold
        totals[case.kind][0] += ok
        totals[case.kind][1] += 1
        extra = ""
        if case.kind == "should_not" and case.seen:
            extra = f"、読み込んだスキル: {', '.join(case.seen)}" + (f"、代わりに使うはず: {case.instead}" if case.instead else "")
        elif case.kind == "should" and not ok:
            extra = f"、読み込んだスキル: {', '.join(case.seen) or 'なし'}"
        elif case.kind == "eval" and not ok:
            extra = f"、足りない: {', '.join(case.missing)}"
        lines.append(f"{'OK' if ok else 'NG'} {labels[case.kind]}: {case.prompt}({case.hits}/{case.runs}{extra})")
    summary = {"should": "使われるべき依頼", "should_not": "使われてはいけない依頼", "eval": "evals"}
    passed_all = True
    for kind, (good, total) in totals.items():
        if total:
            lines.append(f"{summary[kind]}: {good}/{total}")
            passed_all = passed_all and good == total
    return lines, passed_all


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="スキルを作る (where・init)・点検する (check・test)・opencode で試す (trial)")
    sub = parser.add_subparsers(dest="command", required=True)
    where = sub.add_parser("where", help="置き場所の候補 (ローカル / 大元) と分け方の目安を出す")
    where.set_defaults(func=cmd_where)
    init = sub.add_parser("init", help="新しいスキルの雛形と evals/evals.json を置く (上書きしない)")
    init.add_argument("name", help="スキルの名前 (英小文字・数字・ハイフン。例: cost-report)")
    init.add_argument("--scope", choices=["local", "global"], help="local: 作業フォルダの中だけ / global: 大元 (ユーザーに確認してから決める)")
    init.add_argument("--script", action="store_true", help="run.bat・run.sh・scripts/・tests/ も置く")
    init.add_argument("--dir", help="置く場所を直接指定する (AI_work の雛形など)")
    init.set_defaults(func=cmd_init)
    check = sub.add_parser("check", help="スキルのフォルダを点検する (読み取り専用)")
    check.add_argument("folder", help="スキルのフォルダ (SKILL.md がある場所)")
    check.add_argument("--no-evals", action="store_true", help="evals/evals.json を見ない (前からあるスキルの形だけを見るとき)")
    check.set_defaults(func=cmd_check)
    test = sub.add_parser("test", help="点検と tests/ の単体テストをまとめて動かす")
    test.add_argument("folder")
    test.add_argument("--no-evals", action="store_true", help="evals/evals.json を見ない (evals を付ける前からあるスキルを直したとき)")
    test.add_argument("--timeout", type=int, default=600, help="単体テストの時間の上限 (秒)")
    test.set_defaults(func=cmd_test)
    trial = sub.add_parser("trial", help="opencode run で evals の依頼を送り、スキルが使われるかを数える")
    trial.add_argument("folder")
    trial.add_argument("--only", choices=["all", "triggers", "evals"], default="all", help="triggers: 使われるか / evals: 結果まで (既定: 両方)")
    trial.add_argument("--repeat", type=int, default=1, help="1 つの依頼を何回送るか (既定 1。モデルの揺れを見るなら 3)")
    trial.add_argument("--threshold", type=float, default=0.5, help="使われた割合がこれ以上なら「使われた」(既定 0.5)")
    trial.add_argument("-m", "--model", help="opencode のモデル (例: azure/gpt-5.4-mini)。省略すると設定の既定")
    trial.add_argument("--agent", help="opencode のエージェント (省略すると既定)")
    trial.add_argument("--opencode", help="opencode のパス (既定: 環境変数 OPENCODE_BIN、無ければ PATH の opencode)")
    trial.add_argument("--timeout", type=int, default=600, help="1 回の上限 (秒。既定 600)")
    trial.add_argument("--workdir", help="写しではなく、このフォルダで動かす (本物のファイルに触れるので、試し用のフォルダだけ)")
    trial.set_defaults(func=cmd_trial)
    return parser


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # 引数の誤りの文 (標準エラー) も UTF-8 にする
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        return args.func(args, out)
    except SkillError as exc:
        print(f"エラー: {exc}", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
