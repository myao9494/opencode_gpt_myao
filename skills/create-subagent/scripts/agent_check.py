"""作ったサブエージェント (agents/名前.md) を、機械的に点検する (スキル create-subagent から呼ぶ)。

  check <ファイル>   : 名前・置き場所・frontmatter (description、mode、steps、permissions)・本文の節・返し方の約束を確かめる

最後の行に「検査: OK / NG」を出す (NG は終了コード 6)。読み取りだけで、何も書き換えない。標準ライブラリだけで動く。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import TextIO

SKILL_DIR = Path(__file__).resolve().parents[1]
HANDOFF_BLOCK = SKILL_DIR / "handoff-block.md"
MAX_STEPS = 60  # 大きすぎると、迷走したときに止まらない (ハーネスの整合性テストと同じ上限)
VERIFY_FAILED = 6
BUILTIN_NAMES = {"build", "plan", "general", "explore", "browser"}  # OpenCode の内蔵のエージェントとスキル。同じ名前だと取り違えられる (1.21.5)
ACTIONS = {"read", "edit", "shell", "skill", "subagent", "webfetch", "websearch", "external_directory", "question", "todowrite", "doom_loop", "task"}


def split_frontmatter(text: str) -> tuple[str, str] | None:
    match = re.match(r"---\n(.*?)\n---\n(.*)", text.replace("\r\n", "\n"), re.DOTALL)
    return (match.group(1), match.group(2)) if match else None


def top_level_keys(front: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"^([A-Za-z_][A-Za-z0-9_-]*):[ \t]*(.*)$", front, re.MULTILINE)}


def permission_rules(front: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """permissions の (action, resource, effect) の並びと、書き方の誤り。順序は変えない (最後に一致したものが勝つ)。"""
    rules: list[tuple[str, str, str]] = []
    problems: list[str] = []
    lines = front.split("\n")
    try:
        start = next(i for i, line in enumerate(lines) if re.match(r"^permissions:\s*$", line))
    except StopIteration:
        return rules, ["permissions がありません (最小の権限を書く)"]
    action = resource = None
    for line in lines[start + 1:]:
        if line.strip() and not line.startswith((" ", "-")):
            break
        if not line.strip():
            continue
        if m := re.match(r'^\s*-\s*action:\s*"?([^"\s]+)"?\s*$', line):
            if action is not None:
                problems.append(f"action '{action}' の resource か effect が抜けています")
            action, resource = m.group(1), None
        elif m := re.match(r'^\s*resource:\s*(?:"(.*)"|\'(.*)\')\s*$', line):
            resource = m.group(1) if m.group(1) is not None else m.group(2)
        elif m := re.match(r"^\s*effect:\s*(\S+)\s*$", line):
            if action is None or resource is None:
                problems.append(f"permissions の書き方が崩れています: {line.strip()}")
            elif m.group(1) not in ("allow", "ask", "deny"):
                problems.append(f"effect は allow・ask・deny のどれか ({m.group(1)})")
            else:
                rules.append((action, resource, m.group(1)))
            action = resource = None
        else:
            problems.append(f"permissions の中の、読めない行: {line.strip()} (resource は \" で囲む)")
    if action is not None:
        problems.append(f"action '{action}' の resource か effect が抜けています")
    return rules, problems


def check_rules(rules: list[tuple[str, str, str]]) -> list[str]:
    problems = []
    for index, (action, resource, effect) in enumerate(rules):
        if action not in ACTIONS:
            problems.append(f"知らない action '{action}'")
        if resource == "*" and effect in ("deny", "ask"):
            earlier = [r for a, r, e in rules[:index] if a == action and e == "allow"]
            if earlier:
                problems.append(f"{action} の「すべて {effect}」が、許可 ({earlier[0]}) より後ろにあり、許可を打ち消す (広いルールを先に書く)")
    for action in ("shell", "edit"):
        allows = [r for a, r, e in rules if a == action and e == "allow"]
        if allows and not any(a == action and r == "*" and e == "deny" for a, r, e in rules):
            problems.append(f"{action} を許可するなら、先に「{action} すべて拒否」を書き、必要なものだけ許可する")
    if any(a == "edit" and r == "*" and e == "allow" for a, r, e in rules):
        problems.append("edit をすべて許可しています (書き換えるのは .handoff/** だけにする)")
    if any(a == "shell" and r == "*" and e == "allow" for a, r, e in rules):
        problems.append("shell をすべて許可しています (使うコマンドだけを許可する)")
    return problems


def check_file(path: Path) -> list[str]:
    problems: list[str] = []
    if not re.fullmatch(r"[a-z][a-z0-9-]*\.md", path.name):
        problems.append(f"ファイル名は 英小文字とハイフン.md ({path.name})")
    if path.stem in BUILTIN_NAMES:
        problems.append(f"OpenCode の内蔵と同じ名前です ({path.stem})。取り違えられるので、別の名前にする")
    parts = [p.lower() for p in path.resolve().parts]
    if ".config" in parts and "opencode" in parts:
        problems.append("共通の設定のフォルダ (.config/opencode) に置いています。作業フォルダの .opencode/agents/ に置く (本番へは人が写す)")
    elif not (len(parts) >= 2 and parts[-2] == "agents"):
        problems.append("置き場所は .opencode/agents/ (ハーネスのリポジトリでは agents/)")
    text = path.read_text(encoding="utf-8-sig")
    parts_ = split_frontmatter(text)
    if parts_ is None:
        return problems + ["frontmatter (--- で囲んだ先頭) がありません"]
    front, body = parts_
    keys = top_level_keys(front)
    if not keys.get("description"):
        problems.append("description がありません (いつ呼ぶか・何を返すか)")
    if keys.get("mode") != "subagent":
        problems.append("mode: subagent がありません")
    steps = keys.get("steps", "")
    if not re.fullmatch(r"\d+", steps):
        problems.append("steps (繰り返しの上限) がありません")
    elif not 1 <= int(steps) <= MAX_STEPS:
        problems.append(f"steps は 1〜{MAX_STEPS} ({steps})")
    for old in ("permission", "tools", "bash", "maxSteps"):
        if old in keys:
            problems.append(f"{old}: は V1 の旧名。使わない (permissions と steps)")
    rules, rule_problems = permission_rules(front)
    problems += rule_problems + check_rules(rules)
    if not re.search(r"(?m)^#{1,3} *手順", body) or not re.search(r"(?m)^\d+\. ", body):
        problems.append("本文に、番号つきの「手順」の節がありません")
    if not re.search(r"(?m)^#{1,3} *守ること", body):
        problems.append("本文に「守ること」の節がありません")
    block = HANDOFF_BLOCK.read_text(encoding="utf-8").strip()
    if block not in body.replace("\r\n", "\n"):
        problems.append("返し方の約束 (handoff-block.md) が、そのまま写されていません")
    return problems


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    parser = argparse.ArgumentParser(prog="run.bat", description="作ったサブエージェントのファイルを点検する (読み取りだけ)")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="名前・置き場所・frontmatter・権限・本文の節・返し方の約束を確かめる")
    check.add_argument("file", help="エージェントのファイル (.opencode/agents/名前.md)")
    args = parser.parse_args(argv)
    path = Path(args.file)
    if not path.is_file():
        err.write(f"エラー: ファイルがありません: {args.file}\n")
        return 2
    problems = check_file(path)
    out.write(f"点検: {path}\n")
    if problems:
        out.write("".join(f"- {p}\n" for p in problems))
        out.write(f"検査: NG — {len(problems)} 件。上の一覧を直して、もう一度 check する\n")
        return VERIFY_FAILED
    out.write("検査: OK — 名前・置き場所・description・mode・steps・権限の順序・本文の節・返し方の約束が、決まりどおり\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
