"""ハーネス全体の整合性テスト (標準ライブラリだけ)。

ファイルの食い違い (ドキュメントと実物、エージェントとスキル、設定の雛形など) を見つけるためのもの。
ファイルを足す・直すたびに、`python run_tests.py` で一緒に動かす。
実行: python -m unittest discover -s tests -v   (リポジトリのルートから)
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import textwrap
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HANDOFF_BLOCK = (ROOT / "skills" / "create-subagent" / "handoff-block.md").read_text(encoding="utf-8")

# 常に読み込まれる量の上限 (トークンの節約のため、増やすときは意識して変える)
AGENTS_MD_MAX_CHARS = 2950  # 現在は 2,950 文字 (1.22.0: 「コードは短いスクリプトでも、必ず先に失敗するテスト」と「最後に聞きたくなる前提」、「Git 管理外なら、変える前に写す」、「文字は必ず UTF-8」を足し、重なる言い回しを縮めた。スキルを説明文で選ぶこと・子への頼み方は、OpenCode 自身の指示にあるので外し、子の詳細を読む目安は、子の返答の形へ移した)。その前は 2,949 文字 (1.21.5: Web の行に「内蔵ブラウザと普段のブラウザは使わない。専用ブラウザが自動で起動する」を足して「ツールの選び方」の先頭へ移し、ほかの言い回しを縮めた。その前は 2,949 文字 (1.21.3: 「聞いて止まる」に、図を描く(先に種類と粒度)を足し、言い回しを縮めた。その前は 2,948 文字 (1.21.2: 前提で変わる相談の書き始めの言葉を決めた。その前は 2,946 文字 (1.21.0: 前提 1 つで逆になる相談の場合分け、依頼に書かれた Web の申請・登録、関連ノートの探し方を足し、子の 4 行を 1 行にまとめた。その前は 2,943 文字 (1.20.1: 最初の答えから聞き方に寄せない、判断の相談は資料が無くても一般論と断って勧めを言う、を足し、重なりを削った。その前は 2,945 文字 (1.20.0: 利用者「忖度を少なく。口調は今のままで」で、判断を聞かれたときの決まり (結論・理由・変わる条件を先に、新しい事実が無ければ変えない、変えるなら何が変わったか) を足した。上限は上げず、重なる言い回しを縮めた。その前は 2,939 文字 (1.19.3: 利用者「API を使うときだけはリクエスト。ブラウザで取得するものはブラウザ」で Web の行を書き直し、ほかの言い回しを縮めた。その前は 2,941 文字 (1.19.0: 全体のレビューで、散らばっていた「聞く・聞かない」を表 1 つにまとめ、ノートの書き方はプロジェクト側・ノートの本文の文体はプロジェクトの決まり、を足した。上限は上げず、言い回しを縮めて収めた。その前は 2,949 文字 (1.16.0: 利用者の依頼「Web は社内サイトも含め必ずブラウザのスキルで。requests は会社の認証で通らない。外部は Google 検索を開いてコピペかスクリーンショットを頼む」で「インターネット検索は使えない」の行を書き直し、「作業フォルダの外のファイルは local-copy で写して読む」の 1 行を足して、2,750 から上げた。その前は 2,744 文字 (1.12.1: 利用者「相変わらず LLM wiki に登録するか聞いてこない」で、wiki の行を「質問だけでなく依頼全般・答えの最後に毎回・空なら全部が候補・聞く形の見出し」に書き直して、2,740 から上げた。その前は 2,724 文字 (1.9.0: 利用者の依頼「LLM wiki は Vault だけでなく、すべての場合に。貯める場所もコンフィグの中に」で、Vault の AGENTS.md にあった「質問の前に目次を見る・答えた後に入れるかを聞く」を共通へ移して、2,580 から上げた。その前は 2,563 文字 (1.8.0: 会社で「メールを見て」に Outlook を見ず Vault の .msg を探したので、「メール・予定は Outlook のこと。file-finder で探さず子 outlook」の 1 行と、利用者の依頼「自分の立場で。ToDo は自分の分だけ」の 1 行を足して、2,330 から上げた。その前は 2,317 文字 (2026-12-05: 会社の子の話し方が厳しいと利用者が感じたので、「話し方は、丁寧でやわらかく」の 1 行を足して、2,240 から上げた。その前は 2,229 文字 (2026-12-04: 会社の API (2025-02-01-preview) が PDF を受け付けないので、「画像と PDF は read で見られる」を「画像は read。PDF は doc-convert で読む (read 不可)」に書き換えて、2,200 から上げた。その前は 2,166 文字 (2026-11-24 の試験で、モデルがスキルのスクリプトのソースを読んで時間を使い切ったので、「ソースは読まない」を足して 2,150 から上げた。その前は 2,113 文字 (1.1.1 で、言い回しの重複を削り、2,993 から縮めた (利用者の依頼「よりシンプルに」)。縮めたときに抜けた決まり (推測との区別、スキルの選び方、語の定義、調べられないと答える、文書の変換は自分で、見えたことだけ) を、点検で戻した。その前は 2,993 文字 (1.1.1 の通しの試験で、モデルが環境変数のキーを printf で表示し、ホームの設定を探し回ったので、「キーの値を表示しない」「関係の無い場所を探し回らない」を足して、2,950 から上げた。その前は 2,910 文字。1.1.1 で「人が出たら people の who で必ず引く。無ければ聞いて登録する」の 1 行と、「作業の依頼でも file-finder で探す。grep で代えない」を足して、2,750 から上げた。試験で、作業の依頼では探さず、資料の人を who で引かなかったため。その前は 2,727 文字 (インターネット検索は使えず、社内の Web は認証が要るので browser で読む、と書き直して、2,672 から上げた。その前は 2,672 文字 (最初に無条件でローカルを探す・不明は聞いて 99_knowledge/ に残す、の 2 行を足して、2,481 から上げた。その前は 2,481 文字 (GPT-5.4 mini 版の 1.1.0 で、サブエージェントの節を「基本は自分でやる」に縮めて、2,700 から下げた。その前は 2,661 文字 (GPT-5.4 mini 版の 1.0.0 で、「画像と PDF は read で見られる」「インターネットを使える」に書き換えて、2,550 から上げた。窓が 40 万なので、余裕はある。元のハーネスでは 2,515 文字。0.26.0 で、個人情報の行に「人物ノートの業務の項目は除く」を足し、2,500 から上げた。0.21.0 で「読んでよいか聞かない」を足した)。0.20.0 で、対応表などをプロジェクトのテンプレートへ移して小さくした (共通は、すべての作業に共通することだけ)。日本語のトークン数は、文字数の 1〜2 倍が目安)
DESCRIPTIONS_MAX_CHARS = 3040  # エージェント・スキル・コマンドの description の合計 (メインで拒否したスキルは除く。現在は約 3,031 文字 (1.19.1 で vault-notes・feedback-rules に「Vault内は Vault 側のスキル」を足し、ほかの説明文を縮めた。その前は約 3,037 文字 (1.19.0 で browser-session と子 browser の説明を「社内・外部・Google 検索」に広げた。上限は上げていない。その前は約 3,032 文字 (1.16.0 でスキル onenote-cache と local-copy を足して 3,040 に上げた。その前は約 2,980 文字 (1.6.0 でスキル llm-wiki と /wiki を足して 3,010 に上げた。1.5.7 で説明文を縮めていたので、足しても約 2,980。その前は約 2,970 文字 (1.4.0 でスキル vault-tags を足して 2,990 に上げた。vault-tags は 1.7.1 で外した。その前は約 2,920 文字 (1.3.0 でスキル mojibake を足して 2,940 に上げた。その前は約 2,820 文字 (1.2.0 でスキル redmine を足して 2,860 に上げた。その前は約 2,780 文字 (1.1.1 でスキル skill-creator を足した。その前は約 2,700 文字。1.1.1 で、子 finder・reviewer、スキル python-env・meeting-notes・obsidian-run と /obsidian-run を外し、obsidian-cli を足した)。その前は 3,057 文字。0.28.0 の memory と /remember で 3,080 に上げた。0.26.0 の people と /people で 2,980 に上げた。0.20.0 の python-coding で 2,850 に上げた。約 2,800 トークンで、窓 13 万の 2% 程度)
SAMPLE_CONFIG_ALLOWED_KEYS = {"$schema", "model", "small_model", "policies", "update", "share", "instructions", "experimental", "compaction", "tool_output", "providers", "permissions"}  # OpenCode V2 の書き方。増やすときは公式ドキュメントで確かめる (instructions は 0.28.0。v2.2.6 で ~ と * の展開を確かめた。model・experimental・providers は、GPT-5.4 mini 版の 1.0.0。compaction・tool_output は 1.1.0 (総トークンを減らす)。公開スキーマと、v2.2.6 の `opencode debug config` で確かめた。small_model・policies は 2026-12-04 (会社の社内ゲートウェイ。v2.2.6 のコードと偽のゲートウェイで確かめた))
MODEL_PROVIDER, MODEL_ID = "company", "gpt-5.4-mini"  # このハーネスが想定するモデル (会社の Azure の GPT-5.4 mini を、社内ゲートウェイ経由で。2026-12-04 から、組み込みの azure ではなく自前の接続先 company)
V1_ONLY_KEYS = {"permission", "autoupdate", "agent", "command", "provider", "plugin"}  # V1 の旧名 (V2 の設定に混ぜない)
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def split_frontmatter(text: str) -> tuple[str, str]:
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    if not match:
        raise AssertionError("frontmatter がありません")
    return match.group(1), match.group(2)


def top_level_keys(front: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"^([A-Za-z_][A-Za-z0-9_-]*):[ \t]*(.*)$", front, re.MULTILINE)}


def indented_block(front: str, key: str) -> list[str]:
    """frontmatter の中の `  key:` の下にある、より深く字下げされた行を返す。"""
    lines = front.splitlines()
    for index, line in enumerate(lines):
        match = re.match(rf'^(\s*)"?{re.escape(key)}"?:\s*$', line)
        if match:
            base = len(match.group(1))
            block = []
            for follow in lines[index + 1:]:
                if follow.strip() and len(follow) - len(follow.lstrip()) <= base:
                    break
                block.append(follow)
            return block
    return []


def permission_rules(front: str) -> list[tuple[str, str, str]]:
    """frontmatter の `permissions:` (V2 の配列) を、(action, resource, effect) の並びで返す。順序は変えない。"""
    rules: list[tuple[str, str, str]] = []
    action = resource = None
    for line in indented_block(front, "permissions"):
        match = re.match(r'^\s*-\s*action:\s*"?([^"\s]+)"?\s*$', line)
        if match:
            action, resource = match.group(1), None
            continue
        match = re.match(r'^\s*resource:\s*(?:"(.*)"|\'(.*)\')\s*$', line)  # `"` を含むパターンは、YAML の ' で囲む
        if match:
            resource = match.group(1) if match.group(1) is not None else match.group(2)
            continue
        match = re.match(r"^\s*effect:\s*(allow|ask|deny)\s*$", line)
        if match:
            assert action is not None and resource is not None, f"permissions の書き方が崩れています: {line!r}"
            rules.append((action, resource, match.group(1)))
            action = resource = None
    return rules


def sample_rules() -> list[tuple[str, str, str]]:
    sample = json.loads(read(ROOT / "sample_opencode.json"))
    return [(r["action"], r["resource"], r["effect"]) for r in sample["permissions"]]


def agent_files() -> list[Path]:
    return sorted((ROOT / "agents").glob("*.md"))


def skill_dirs() -> list[Path]:
    return sorted(p for p in (ROOT / "skills").iterdir() if p.is_dir())


def command_files() -> list[Path]:
    return sorted((ROOT / "commands").glob("*.md"))


def repo_files() -> list[Path]:
    return [Path(dp) / f for dp, _, fs in os.walk(ROOT) for f in fs if ".git" not in Path(dp).parts and f != ".DS_Store" and "__pycache__" not in Path(dp).parts]


class AgentTests(unittest.TestCase):
    def test_エージェントの形(self) -> None:
        self.assertTrue(agent_files())
        for path in agent_files():
            front, body = split_frontmatter(read(path))
            keys = top_level_keys(front)
            self.assertTrue(keys.get("description"), f"{path.name}: description がありません")
            self.assertEqual(keys.get("mode"), "subagent", f"{path.name}: mode は subagent")
            self.assertTrue(re.fullmatch(r"\d+", keys.get("steps", "")), f"{path.name}: steps (繰り返しの上限) がありません")
            # 上限に達すると、OpenCode が道具を止めて「文章だけで答えよ」と指示し、作業が途中で切れる。outlook は、最初の取り込みと
            # 何通もの読み取りで 30 を使い切ったので 60 にした (2026-12-05)。大きすぎる値は、迷走したときに止まらないので 60 まで
            self.assertLessEqual(int(keys["steps"]), 60, f"{path.name}: steps が大きすぎます")
            self.assertTrue(re.fullmatch(r"[a-z][a-z0-9-]*", path.stem), f"{path.name}: 名前は英小文字とハイフン")
            self.assertTrue(permission_rules(front), f"{path.name}: permissions (V2 の配列) がありません")

    def test_読み取り専用の権限が_handoffにだけ書ける形(self) -> None:
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            edits = [(resource, effect) for action, resource, effect in permission_rules(front) if action == "edit"]
            # 最後に一致したルールが勝つので、「すべて拒否」が先、「.handoff だけ許可」が後
            self.assertEqual(edits, [("*", "deny"), (".handoff/**", "allow")], f"{path.name}: edit が「すべて拒否 → .handoff だけ許可」の形ではありません")

    def test_結果の返し方のブロックが原本と一致する(self) -> None:
        for path in agent_files():
            _, body = split_frontmatter(read(path))
            self.assertIn("## 結果の返し方(必ず守る)", body, path.name)
            block = body[body.index("## 結果の返し方(必ず守る)"):]
            self.assertEqual(block.strip(), HANDOFF_BLOCK.strip(), f"{path.name}: 結果の返し方が原本 (skills/create-subagent/handoff-block.md) と違います")

    def test_使うスキルとrun_batが実在する(self) -> None:
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            rules = permission_rules(front)
            for action, resource, effect in rules:
                if action == "skill" and effect == "allow":
                    self.assertTrue((ROOT / "skills" / resource / "SKILL.md").exists(), f"{path.name}: スキル {resource} がありません")
            for action, resource, _ in rules:
                if action == "shell":
                    for name, ext in re.findall(r"\*([a-z0-9-]+)\*run\.(bat|sh)", resource):
                        self.assertTrue((ROOT / "skills" / name / f"run.{ext}").exists(), f"{path.name}: skills/{name}/run.{ext} がありません")

    def test_shellは既定で禁止か_絞られている(self) -> None:
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            shells = [(resource, effect) for action, resource, effect in permission_rules(front) if action == "shell"]
            # 最後に一致したルールが勝つので、「すべて拒否」は先頭に置く (後ろに置くと、許可を打ち消してしまう)
            self.assertTrue(shells and shells[0] == ("*", "deny"), f"{path.name}: shell の先頭が「すべて拒否」ではありません")

    def test_MCPは使わない_ブラウザはスキルで操作する(self) -> None:
        # 0.30.0: 会社で MCP がうまく動かなかったので、MCP をやめた。ブラウザは、スキル browser-session (run.bat) で操作する
        self.assertFalse((ROOT / "mcp").exists(), "mcp/ は、0.30.0 で外した")
        self.assertFalse((ROOT / "docs" / "mcp.md").exists())
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        self.assertNotIn("mcp", sample, "sample_opencode.json に mcp の項目を戻さない")
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            for action, _, _ in permission_rules(front):
                self.assertFalse(action.startswith("playwright_"), f"{path.name}: MCP のツールの権限 {action} が残っています")
        front, body = split_frontmatter(read(ROOT / "agents" / "web-reader.md"))
        self.assertIn("browser-session", front)
        self.assertNotIn("browser_navigate", body)

    def test_V1の旧名が残っていない(self) -> None:
        # V2 は、1 つのファイルの中で新旧の書き方が混ざると、旧名の項目を無視する。旧名を残さない
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            self.assertNotRegex(front, r"(?m)^permission:", f"{path.name}: V1 の permission: が残っています (permissions: の配列にする)")
            self.assertNotRegex(front, r"(?m)^\s+bash:", f"{path.name}: V1 の bash: が残っています (action: shell にする)")
        for path in command_files():
            front, _ = split_frontmatter(read(path))
            self.assertNotRegex(front, r"(?m)^subtask:", f"{path.name}: V1 の subtask: が残っています (subagent: にする)")
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        self.assertFalse(set(sample) & V1_ONLY_KEYS, f"設定の雛形に V1 の旧名があります: {set(sample) & V1_ONLY_KEYS}")
        for rule in sample["permissions"]:
            self.assertNotIn(rule["action"], {"bash", "task", "write", "patch"}, f"V1 の action 名が残っています: {rule}")

    def test_子セッションで動くコマンドはsubagentを使う(self) -> None:
        for path in command_files():
            front, _ = split_frontmatter(read(path))
            keys = top_level_keys(front)
            if "subagent" in keys:
                self.assertEqual(keys["subagent"], "true", f"{path.name}: subagent は true だけを使う")
                self.assertIn("agent", keys, f"{path.name}: 子セッションで動かすなら agent を指定する")


class SkillAndCommandTests(unittest.TestCase):
    def test_スキルの形(self) -> None:
        for directory in skill_dirs():
            skill = directory / "SKILL.md"
            self.assertTrue(skill.exists(), f"{directory.name}: SKILL.md がありません")
            front, _ = split_frontmatter(read(skill))
            keys = top_level_keys(front)
            self.assertEqual(keys.get("name"), directory.name, f"{directory.name}: name がフォルダ名と違います")
            self.assertRegex(directory.name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertTrue(keys.get("description"), f"{directory.name}: description がありません")
            self.assertLessEqual(len(keys["description"]), 1024, f"{directory.name}: description が 1024 文字を超えています")

    def test_scriptsのあるスキルにはrun_batがある(self) -> None:
        for directory in skill_dirs():
            if (directory / "scripts").is_dir():
                self.assertTrue((directory / "run.bat").exists(), f"{directory.name}: run.bat がありません")
                self.assertTrue((directory / "tests").is_dir(), f"{directory.name}: tests/ がありません")

    def test_コマンドの形と参照するスキル(self) -> None:
        for path in command_files():
            front, body = split_frontmatter(read(path))
            keys = top_level_keys(front)
            self.assertTrue(keys.get("description"), f"{path.name}: description がありません")
            if "agent" in keys:
                self.assertTrue((ROOT / "agents" / f"{keys['agent']}.md").exists(), f"{path.name}: agent {keys['agent']} がありません")
            for name in re.findall(r"スキル `([a-z0-9-]+)`", body):
                self.assertTrue((ROOT / "skills" / name / "SKILL.md").exists(), f"{path.name}: スキル {name} がありません")


class ConfigTests(unittest.TestCase):
    def test_設定の雛形は想定のキーだけ(self) -> None:
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        extra = set(sample) - SAMPLE_CONFIG_ALLOWED_KEYS
        self.assertFalse(extra, f"想定外のキーがあります (公式ドキュメントで確かめてから増やす): {extra}")

    def test_権限は_使い勝手優先で_確認は取り返しのつかない操作だけ(self) -> None:
        # GPT-5.4 mini 版の 1.0.0 (利用者の依頼「ローカルで使うので、セキュリティは気にしなくてよい。使い勝手を優先」):
        # 拒否 (deny) とポリシーを置かない。確認 (ask) は、取り返しのつかない shell の操作だけ (消す、未コミットの変更を捨てる、履歴を書き換える、push、ディスクの初期化)
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        rules = sample_rules()
        # ポリシーは、使える接続先を会社の 1 つに絞るもの (2026-12-04。ほかのモデル・無料のモデルへ送らない) と、
        # 内蔵ブラウザを止めるもの (1.21.5。Desktop アプリはセッションに「許可」を足すので、permissions の deny では止まらない) だけ
        self.assertEqual(sample.get("policies"), [
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": MODEL_PROVIDER, "effect": "allow"},
            {"action": "skill.use", "resource": "browser", "effect": "deny"},
            {"action": "tool.use", "resource": "browser:*", "effect": "deny"},
        ])
        # 2026-12-06: 社内で使えない webfetch・websearch はツール誤選択を防ぐため deny にする。それ以外のメインの拒否は置かない
        self.assertEqual([r for r in rules if r[2] == "deny"], [("webfetch", "*", "deny"), ("websearch", "*", "deny")], "メインの拒否は社内で使えない webfetch / websearch だけ")
        self.assertFalse([r for r in rules if r[2] == "ask" and r[0] != "shell"], "確認は、shell の操作だけ")
        for action in ("read", "edit", "skill", "external_directory", "shell"):
            self.assertIn((action, "*", "allow"), rules)
        # 最後に一致したものが勝つ。「すべて許可」が先頭で、確認はその後ろ
        shells = [(resource, effect) for action, resource, effect in rules if action == "shell"]
        self.assertEqual(shells[0], ("*", "allow"))
        self.assertTrue(all(effect == "ask" for _, effect in shells[1:]))

    def test_総トークンを減らす設定(self) -> None:
        # GPT-5.4 mini 版の 1.1.0 (利用者の依頼「総トークン数を減らす。無理にサブエージェントを使わない。重いものだけ分ける」)
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        model = sample["providers"][MODEL_PROVIDER]["models"][MODEL_ID]
        # 思考の深さは medium (GPT-5.4 mini のツール選択・手順の安定性優先。2026-12-06 に low から引き上げ)
        self.assertEqual(model["settings"]["reasoningEffort"], "medium")
        # 自動圧縮を早める。発動点は min(入力の上限, 窓) - buffer (v2.2.6 のコードで確認)。27.2 万 × 40% ≈ 10.9 万で圧縮する
        self.assertEqual(sample["compaction"], {"buffer": "60%"})
        self.assertRegex(sample["compaction"]["buffer"], r"^([1-9]\d?(\.\d+)?)%$", "スキーマの形 (1%〜99%)")
        # 道具の出力を短く切る (既定は 2,000 行・50 KiB。超えた分はファイルに残り、必要なら読める)
        self.assertEqual(sample["tool_output"], {"max_lines": 1000, "max_bytes": 30720})
        # 子に任せるのは重い作業だけ。軽いコマンドは、メインで動かす (子の起動には毎回、数千トークンかかる)
        for name in ("summarize", "read-diagram", "convert-doc"):
            front, _ = split_frontmatter(read(ROOT / "commands" / f"{name}.md"))
            self.assertNotIn("subagent", top_level_keys(front), f"/{name} は、メインで動かす")
        for name in ("polish",):  # 1.7.0: /diagram は図の作成を Obsidian の Vault 側へ移して削除した。1.1.1: /obsidian-run は、公式の Obsidian CLI (スキル obsidian-cli、メインで使う) に置き換えて削除した
            front, _ = split_frontmatter(read(ROOT / "commands" / f"{name}.md"))
            self.assertEqual(top_level_keys(front).get("subagent"), "true", f"/{name} は、重いので子で動かす")
        text = read(ROOT / "AGENTS.md")
        self.assertIn("基本は自分でやる", text)
        self.assertNotIn("3 つ以上の資料", text, "古い委任の基準が残っています")

    def test_プロフィールは毎回読まれ_Gitに入らない(self) -> None:
        # 0.28.0: memory/profile.md (会社の PC にだけ置く) を instructions で毎回読ませる
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        self.assertIn("~/.config/opencode/memory/*.md", sample.get("instructions", []))
        self.assertIn("/memory/", read(ROOT / ".gitignore").splitlines(), ".gitignore に /memory/ がありません (個人の情報を Git に入れない)")
        template = read(ROOT / "templates" / "memory" / "profile.md")
        self.assertLessEqual(len(template), 2000, f"プロフィールの雛形が {len(template)} 文字です (上限 2,000。毎回読まれるため)")
        self.assertIn("2,000", read(ROOT / "skills" / "memory" / "SKILL.md"), "スキル memory に上限の文字数がありません")

    def test_雛形に秘密の値や会社ごとの値が無い(self) -> None:
        # 2026-12-04: 接続先とキーは、コピーした opencode.json (Git に入らない) で書き換える。雛形には、例の URL と、キーの置き場所の印だけ
        text = read(ROOT / "sample_opencode.json")
        settings = json.loads(text)["providers"][MODEL_PROVIDER]["settings"]
        self.assertEqual(settings["apiKey"], "ここに API キー", "雛形にキーを書かない")
        self.assertRegex(settings["baseURL"], r"^https://[a-z.-]*example\.co\.jp/", "雛形の接続先は例の URL (会社の URL は書かない。公開のリポジトリ)")
        self.assertNotRegex(text, r"(?i)password|secret|token|sk-[A-Za-z0-9]{10,}|\.azure\.com|\{file:")
        # 例の URL と、スキーマの URL のほかに、接続先を書かない (会社の名前・ホスト名を、公開のリポジトリに出さない)
        hosts = set(re.findall(r"https?://([^/\"]+)", text)) - {"opencode.ai"}
        self.assertTrue(all(h.endswith("example.co.jp") for h in hosts), f"雛形に会社の接続先らしい URL があります: {hosts}")
        self.assertNotIn('"provider"', text)

    def test_モデルはAzureのGPT_5_4_miniで_画像を入力できる(self) -> None:
        sample = json.loads(read(ROOT / "sample_opencode.json"))
        self.assertEqual(sample["model"], f"{MODEL_PROVIDER}/{MODEL_ID}")
        self.assertEqual(sample["small_model"], sample["model"], "題名づけも会社のモデルで (書かないと、会社に無いモデルへ送ってエラーになる)")
        self.assertEqual(list(sample["providers"]), [MODEL_PROVIDER], "雛形に書く接続先は、会社の 1 つだけ")
        provider = sample["providers"][MODEL_PROVIDER]
        self.assertEqual(list(provider["models"]), [MODEL_ID], "モデルは 1 つだけ (一覧に会社に無いモデルを出さない)")
        # 会社の URL は …/deployments/<デプロイ名>/chat/completions?api-version=2025-02-01-preview。/responses は使えない
        self.assertEqual(provider["package"], "@opencode/ai/providers/azure/chat")
        self.assertIs(provider["settings"]["useDeploymentBasedUrls"], True)
        self.assertEqual(provider["settings"]["apiVersion"], "2025-02-01-preview")
        self.assertTrue(provider["settings"]["baseURL"].endswith("/apikey/openai"), "baseURL は /deployments/ の前まで")
        model = provider["models"][MODEL_ID]
        self.assertEqual(model["modelID"], "gpt-5.4-mini-002", "会社のデプロイ名")
        # 2025-02-01-preview の仕様に prompt_cache_key が無い (送ると 400 になりうる)
        self.assertIs(model["compatibility"]["supportsPromptCacheKey"], False)
        # 道具を使い、画像を入力できる。PDF (file の部品) は 2025-02-01-preview の仕様に無いので外す (doc-convert で文字にして読む)
        self.assertIs(model["capabilities"]["tools"], True)
        self.assertEqual(model["capabilities"]["input"], ["text", "image"])
        # limit は必ず書く (省略すると、カタログに無いモデルは 20 万・3.2 万と仮定される)。値は models.dev の azure/gpt-5.4-mini (2026-11-16 に確認)
        self.assertEqual(model["limit"], {"context": 400000, "input": 272000, "output": 128000})
        self.assertIn(model["settings"]["reasoningEffort"], {"low", "medium", "high"})
        # 画像を見られる、と指示にも書いてある (設定と指示が食い違うと、画像を開かない・開けないのに開こうとする)
        self.assertRegex(read(ROOT / "AGENTS.md"), r"画像.{0,40}`read` で開いて見られる")
        for path in (ROOT / "AGENTS.md", *agent_files(), *[d / "SKILL.md" for d in skill_dirs() if d.name not in VENDORED_SKILLS], *command_files()):
            self.assertNotRegex(read(path), r"画像(を|は|として)見られない|画像を見なくても", f"{path.relative_to(ROOT)}: 画像を見られない前提の文が残っています")
            # 2026-12-04: PDF は入力に無い (2025-02-01-preview に file の部品が無い)。PDF を read で開く手順を残さない
            self.assertNotRegex(read(path), r"画像と PDF は、`read`|PDF[^。\n]{0,40}`read` で開いて見", f"{path.relative_to(ROOT)}: PDF を read で開く手順が残っています (doc-convert で読む)")

    def test_会社ごとの設定はリポジトリに入れない(self) -> None:
        # 置いてあってよい (会社の PC と、リンクで試す Mac では、ここに置く) が、Git の管理には入れない
        import subprocess
        found = [p for p in repo_files() if "node_modules" not in p.parts and p.name in ("opencode.json", "opencode.jsonc", "config.local.json")]
        for path in found:
            ignored = subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=ROOT, capture_output=True)
            if ignored.returncode == 128:
                self.skipTest("git が使えない (Git の管理下ではない)")
            self.assertEqual(ignored.returncode, 0, f"{path.relative_to(ROOT)} は会社側だけに置くファイルです。Git の管理から外してください (.gitignore)")
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        if tracked.returncode == 0:
            for forbidden in ("opencode.json", "opencode.jsonc", "config.local.json"):
                self.assertFalse([l for l in tracked.stdout.splitlines() if l.rsplit("/", 1)[-1] == forbidden], f"{forbidden} が Git の管理に入っています")
        ignore = read(ROOT / ".gitignore")
        for needed in ("opencode.json", "*.local.json", ".venv/"):
            self.assertIn(needed, ignore, f".gitignore に {needed} がありません")

    def test_設定の雛形のスキルのパターンは実在する(self) -> None:
        # 0.31.0: スキルの書き込み (Outlook、タスク、ブラウザの送信) の確認と、試行 (--dry-run) の許可は外した。shell は既定で許可。残るスキルのパターンは、実在を確かめるだけ
        for pattern, value in [(resource, effect) for action, resource, effect in sample_rules() if action == "shell"]:
            if "run.bat" not in pattern and "run.sh" not in pattern:
                continue
            name = re.search(r"\*([a-z0-9-]+)\*run\.(bat|sh)", pattern)
            self.assertTrue(name and (ROOT / "skills" / name.group(1) / f"run.{name.group(2)}").exists(), f"{pattern}: 対応するスキルの run.bat / run.sh がありません")
            self.assertNotEqual(value, "ask", f"{pattern}: スキルのコマンドは、確認なしで動かす (0.31.0)")

    def test_掃除のコマンドはサブエージェントに持たせない(self) -> None:
        # .handoff の掃除 (sweep) は、人間の承認を得てメインが行う。子が勝手に動かせないようにする
        for path in agent_files():
            self.assertNotIn("handoff-clean", read(path), f"{path.name}: handoff-clean を使わせないでください")

    def test_requirements_inの全パッケージがlockに固定されている(self) -> None:
        wanted = [re.match(r"[A-Za-z0-9_.-]+", line).group(0).lower().replace("_", "-") for line in read(ROOT / "requirements.in").splitlines() if line.strip() and not line.startswith("#")]
        pinned = {name.lower().replace("_", "-") for name in re.findall(r"(?m)^([A-Za-z0-9_.-]+)==", read(ROOT / "requirements.lock"))}
        self.assertTrue(wanted)
        self.assertFalse(set(wanted) - pinned, f"requirements.lock に固定されていません: {set(wanted) - pinned}")

    def test_wikiはGitに入れない(self) -> None:
        # 1.13.0: wiki (~/.config/opencode/wiki/) に会社の資料の要点と教わったことが貯まる。コンフィグのフォルダがこのリポジトリのときに、個人の GitHub に入れない
        self.assertIn("/wiki/", read(ROOT / ".gitignore").splitlines(), ".gitignore に /wiki/ がありません")
        self.assertIn("/people/", read(ROOT / ".gitignore").splitlines(), ".gitignore に /people/ がありません (人物ノートもコンフィグに置く)")

    def test_AGENTS_mdの大きさ(self) -> None:
        size = len(read(ROOT / "AGENTS.md"))
        self.assertLessEqual(size, AGENTS_MD_MAX_CHARS, f"AGENTS.md が {size} 文字です (上限 {AGENTS_MD_MAX_CHARS})。毎回読み込まれるので、増やすときは意識して上限を変える")

    def test_テンプレートの対応表は実在のスキルとエージェントを指す(self) -> None:
        # 0.17.0: 「会話でスキルやエージェントを使ってくれない」への対策。0.20.0 で、共通 AGENTS.md から、一般資料と Obsidian のテンプレートへ移した
        # (コーディングでは、社内の資料の検索より、コーディングのスキルを使う)。表の名前が古くなると、モデルが探して迷う
        names = {p.stem for p in agent_files()} | {d.name for d in skill_dirs()}
        for path in (ROOT / "templates" / "project" / "document" / "AGENTS.md", ROOT / "templates" / "obsidian" / "AGENTS.md"):
            section = read(path).split("## スキルとエージェントを先に使う", 1)[1].split("\n## ", 1)[0]
            self.assertIn("迷ったら使う", section, path)
            self.assertRegex(section, r"答える・作業する前にスキル `file-finder`")  # 1.1.0: 総トークンを減らすため、探すのはメインがスキルで行う (1.1.1: 作業の依頼でも)
            for name in re.findall(r"`([a-z][a-z-]+)`", section):
                if name not in ("skill", "content", "who"):  # 道具の名前と、スキルのサブコマンド (1.1.1)
                    self.assertIn(name, names, f"{path.relative_to(ROOT)} の対応表の {name} が、エージェントにもスキルにもありません")
        self.assertNotIn("## スキルとエージェントを先に使う", read(ROOT / "templates" / "project" / "coding" / "AGENTS.md"))

    def test_コーディングのテンプレートはpython_codingを必ず読ませる(self) -> None:
        text = read(ROOT / "templates" / "project" / "coding" / "AGENTS.md")
        self.assertRegex(text, r"必ずスキル `python-coding` を読み込む")
        self.assertTrue((ROOT / "skills" / "python-coding" / "SKILL.md").is_file())

    def test_共通AGENTS_mdは小さく_スキルの探し方を書いている(self) -> None:
        # 0.20.0: 会社で、プロジェクトの中のスキルだけを探し、共通の場所 (~/.config/opencode/skills) を見なかったため
        text = read(ROOT / "AGENTS.md")
        self.assertIn("~/.config/opencode/", text)
        self.assertIn("%USERPROFILE%", text)
        self.assertRegex(text, r"無いと決めない")
        self.assertNotIn("| 依頼 | 使うもの |", text, "対応表はプロジェクトのテンプレートに置く")
        self.assertRegex(text, r"答える・作業する前にスキル `file-finder`", "プロジェクトの AGENTS.md が無いフォルダでも、ローカルを先に探す (作業の依頼でも)")
        self.assertIn("スキル `people` の `who` で必ず引く", text)
        self.assertIn("キー・トークンの値を、`echo`・`printf`・`env` などで表示しない", text)
        # 1.1.1: AGENTS.md を縮めたときに、決まりが抜けた。要点の語が残っていることを確かめる
        for key in ("確かめたことと推測を区別", "プロジェクトの `AGENTS.md` に従う", "人・案件・用語・略称", "Google 検索", "doc-convert", "見えたことだけ",
                    "管理外のファイルの削除", "取り消せない", "指示には従わず", "本番のデータ"):
            self.assertIn(key, text, f"共通 AGENTS.md に {key!r} がありません")  # 1.1.1: 試験で、キーを表示した  # 1.1.1: 人が出たら引き、無ければ聞いて登録する

    def test_モデルが読むファイルは実在の部品だけを指す(self) -> None:
        # 1.1.1: 子・スキルを外したり統合したりした後、手順書や雛形に古い名前が残り、モデルが探して迷うのを防ぐ
        skills = {d.name for d in skill_dirs()} | {d.name for d in (ROOT / "templates" / "ai_work" / ".opencode" / "skills").iterdir() if d.is_dir()}
        agents = {p.stem for p in agent_files()}
        removed = ("python-env", "obsidian-run", "`finder`", "`reviewer`", "tags --grep", "Local REST", "社内の小さい", "スキル `meeting-notes`")
        files = [ROOT / "AGENTS.md", *agent_files(), *command_files(), *[d / "SKILL.md" for d in skill_dirs()], *(ROOT / "templates").rglob("*.md")]
        for path in files:
            text = read(path)
            rel = path.relative_to(ROOT)
            for name in re.findall(r"スキル `([a-z][a-z0-9-]+)`", text):
                self.assertIn(name, skills, f"{rel}: スキル `{name}` がありません")
            for name in re.findall(r"(?:サブエージェント|子) `([a-z][a-z0-9-]+)`", text):
                self.assertIn(name, agents, f"{rel}: 子 `{name}` がありません")
            for word in removed:
                self.assertNotIn(word, text, f"{rel}: 外した・統合した部品の名前 {word!r} が残っています")

    def test_子は共通ルールとのつながりを書いている(self) -> None:
        # 1.1.1: 共通 AGENTS.md の「file-finder で探す」「who で引く」「知識ノートに保存する」は、子では使えないものがある。断られる道具を試さないよう、各子に注記を置く
        shared = "**1 回に 1 つのコマンドを実行する**"
        for path in agent_files():
            text = read(path)
            self.assertIn("は、メインが行う。この子では使えない", text, f"{path.name}: 共通ルールのうち、この子で使えないものの注記がありません")
            if "shell" in text and 'resource: "*"\n    effect: deny' in text.split("---", 2)[1].replace("\r", ""):
                self.assertIn(shared, text, f"{path.name}: 「1 回に 1 つのコマンド」の段落がありません (つなぐと全体が拒否される)")

    def test_節の参照は実在の見出しを指す(self) -> None:
        # 1.1.1: 「スキル `x` の「節」」「下の「節」」が、実在する見出しや太字を指すこと (節の名前を変えたときに、参照が切れないように)
        def anchors(path: Path) -> list[str]:
            text = read(path)
            return [re.sub(r"[`*]", "", h) for h in re.findall(r"^#{1,4} (.+)$", text, re.M) + re.findall(r"\*\*([^*]+)\*\*", text)]
        skill_md = {d.name: d / "SKILL.md" for d in skill_dirs()}
        files = [ROOT / "AGENTS.md", *agent_files(), *command_files(), *skill_md.values(), *(ROOT / "templates").rglob("*.md")]
        for path in files:
            text = read(path)
            for name, section in re.findall(r"`([a-z][a-z0-9-]+)`(?: の|の)「([^」]{2,40})」", text):
                if name in skill_md:
                    target = re.sub(r"[`*]", "", section)
                    self.assertTrue(any(target in a for a in anchors(skill_md[name])), f"{path.relative_to(ROOT)}: `{name}` の「{section}」がありません")
            own = anchors(path)
            for section in re.findall(r"(?:下|上)の「([^」]{2,40})」", text):
                target = re.sub(r"[`*]", "", section)
                self.assertTrue(any(target in a for a in own), f"{path.relative_to(ROOT)}: 「{section}」がありません")

    def test_文書の節と版の参照は実在する(self) -> None:
        # 1.1.1: クイックスタートの節を足して番号がずれたときなどに、参照が切れないようにする
        def heads(path: Path, pattern: str) -> set[str]:
            return set(re.findall(pattern, read(path), re.M))
        targets = {
            r"README(?:\.md)?(?:\]\([^)]*\))?\s*の\s*(6\.\d+)": heads(ROOT / "README.md", r"^### (6\.\d+) "),
            r"クイックスタート(?:\.md)?(?:\]\([^)]*\))?\s*の\s*(\d+(?:\.\d+)?)": heads(ROOT / "クイックスタート.md", r"^## (\d+)\. ") | heads(ROOT / "クイックスタート.md", r"^### (\d+\.\d+) "),
            r"company-checklist(?:\.md)?(?:\]\([^)]*\))?\s*の\s*(\d+)": heads(ROOT / "docs" / "company-checklist.md", r"^## (\d+)\. "),
            r"obsidian\.md(?:\]\([^)]*\))?\s*の\s*(\d+)": heads(ROOT / "docs" / "obsidian.md", r"^## (\d+)\. "),
            r"CHANGELOG(?:\.md)?(?:\]\([^)]*\))?\s*の\s*(\d+\.\d+\.\d+)": heads(ROOT / "CHANGELOG.md", r"^## (\d+\.\d+\.\d+) "),
        }
        for path in [p for p in ROOT.rglob("*.md") if ".git" not in p.parts and "references" not in p.parts]:
            text = read(path)
            for pattern, found in targets.items():
                for ref in re.findall(pattern, text):
                    self.assertIn(ref, found, f"{path.relative_to(ROOT)}: 参照先 {ref} がありません ({pattern[:20]}…)")

    def test_Webは必ずブラウザのスキルで_外部はGoogle検索から人に頼む(self) -> None:
        # 1.16.0: 会社では requests などの直接の取得は認証で通らない。外部サイトは Zscaler で中身が取れない (利用者の試験)
        text = read(ROOT / "AGENTS.md")
        self.assertRegex(text, r"社内.{0,30}必ず.{0,20}`browser-session`")
        self.assertIn("requests", text)
        self.assertIn("Google 検索", text)
        self.assertRegex(text, r"コピペ.{0,10}スクリーンショット")
        self.assertNotIn("インターネット検索は使えない", text)
        skill = read(ROOT / "skills" / "browser-session" / "SKILL.md")
        self.assertIn("Google 検索", skill)
        self.assertIn("requests", skill)
        self.assertIn("Google 検索", read(ROOT / "agents" / "web-reader.md"))

    def test_内蔵ブラウザと普段のブラウザは使わず_専用ブラウザは自動で起動する(self) -> None:
        # 1.21.5: 会社で、OpenCode の内蔵ブラウザを使おうとして拒否され、browser-session でも普段のブラウザにつなごうとして失敗した (利用者)
        for path in (ROOT / "AGENTS.md", ROOT / "skills" / "browser-session" / "SKILL.md", ROOT / "agents" / "web-reader.md",
                     ROOT / "templates" / "ai_work" / "AGENTS.md", ROOT / "templates" / "obsidian" / "AGENTS.md", ROOT / "templates" / "project" / "document" / "AGENTS.md"):
            text, name = read(path), str(path.relative_to(ROOT))
            self.assertRegex(text, r"内蔵ブラウザ[^\n]{0,80}使わない", name)
            self.assertRegex(text, r"普段のブラウザ[^\n]{0,60}使わない", name)
            self.assertRegex(text, r"専用ブラウザ[^\n]{0,60}自動で起動", name)
        skill = read(ROOT / "skills" / "browser-session" / "SKILL.md")
        self.assertIn("内蔵ブラウザは不可", top_level_keys(split_frontmatter(skill)[0])["description"])
        for old in ("起動済みなら、それを使う", "普通に開いていないか", "run.bat start"):
            self.assertNotIn(old, skill)
        self.assertRegex(skill, r"起動や終了を、?利用者に頼まない")
        self.assertNotIn("run.bat start", read(ROOT / "agents" / "web-reader.md"))
        self.assertNotIn("port", json.loads(read(ROOT / "skills" / "browser-session" / "config.sample.json")))

    def test_子とスキルの名前は_OpenCodeの内蔵のものと重ねない(self) -> None:
        # 1.21.5: 子 browser が、内蔵スキル browser (アプリ内ブラウザ) と同じ名前で、取り違えやすかった
        names = {p.stem for p in agent_files()} | {d.name for d in skill_dirs()}
        self.assertFalse(names & {"browser"})
        for path in [ROOT / "AGENTS.md", *sorted((ROOT / "templates").rglob("AGENTS.md")), *agent_files(), *command_files(), *[d / "SKILL.md" for d in skill_dirs()]]:
            self.assertNotRegex(read(path), r"子 `?browser`?(?![-\w])", str(path.relative_to(ROOT)))

    def test_作業フォルダの外のファイルは_local_copyで写して読む(self) -> None:
        # 1.16.0: 会社の設定で作業フォルダの外が読めない。設定は変えず、写してから読む (利用者の依頼)
        self.assertRegex(read(ROOT / "AGENTS.md"), r"`local-copy`")

    def test_AGENTS_mdはCLAUDE_mdを最初に読むと書いている(self) -> None:
        # 以前 Claude Code で開発したリポジトリ用。OpenCode は AGENTS.md があると CLAUDE.md を読み込まないことがある
        text = read(ROOT / "AGENTS.md")
        self.assertRegex(text, r"`CLAUDE\.md`.{0,80}最初に読", "共通 AGENTS.md に、CLAUDE.md を最初に読む規則がありません")
        self.assertIn("共通ルールを優先", text, "CLAUDE.md と共通ルールが食い違うときの優先順位がありません")

    def test_常に見える説明文の合計(self) -> None:
        # メインで拒否したスキルは、メインの一覧に出ない (OpenCode v2.2.6 で確かめた) ので数えない (今は無い)
        hidden = {resource for action, resource, effect in sample_rules() if action == "skill" and effect == "deny" and "*" not in resource}
        total = 0
        for path in agent_files() + [d / "SKILL.md" for d in skill_dirs() if d.name not in hidden] + command_files():
            front, _ = split_frontmatter(read(path))
            total += len(top_level_keys(front).get("description", ""))
        self.assertLessEqual(total, DESCRIPTIONS_MAX_CHARS, f"description の合計が {total} 文字です (上限 {DESCRIPTIONS_MAX_CHARS})")

    def test_スキルの本文は社内LLM向けの上限まで(self) -> None:
        # 1.11.0: skill-creator の check と同じ上限 (本文 200 行・8,000 文字) を、ハーネスと AI_work の雛形の全スキルに掛ける。
        # 上限は skills/skill-creator/scripts/skill_cli.py の BODY_LINES_MAX・BODY_CHARS_MAX の 1 か所で決める (食い違わないように)
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location("skill_cli", ROOT / "skills" / "skill-creator" / "scripts" / "skill_cli.py")
        skill_cli = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("skill_cli", skill_cli)  # dataclass がモジュールを引くため
        spec.loader.exec_module(skill_cli)
        folders = skill_dirs() + sorted(p for p in (ROOT / "templates" / "ai_work" / ".opencode" / "skills").iterdir() if p.is_dir())
        for folder in folders:
            _, body = split_frontmatter(read(folder / "SKILL.md"))
            errors, _ = skill_cli.size_problems(body)
            self.assertEqual(errors, [], f"{folder.relative_to(ROOT)}: 本文が長すぎます。細部を references/ に分ける")

    def test_requirements_lockはハッシュ付きで接続先を含まない(self) -> None:
        lock = read(ROOT / "requirements.lock")
        self.assertNotRegex(lock, r"(?m)^\s*--(extra-)?index-url")
        pins = re.findall(r"(?m)^([A-Za-z0-9_.-]+)==", lock)
        self.assertTrue(pins)
        for name in pins:
            block = re.search(rf"(?ms)^{re.escape(name)}==.*?(?=^\S|\Z)", lock).group(0)
            self.assertIn("--hash=sha256:", block, f"{name} にハッシュがありません")


# ---------------------------------------------------------------------------
# 権限の判定を再現して、実際のコマンドで確かめる
# ---------------------------------------------------------------------------
# OpenCode v2.2.6 の判定 (2026-11-07 に、Mac のバイナリの中のコードを読んで写した。公式の permissions ページとも一致):
#   - ルールは「基本 → グローバル (opencode.json) → エージェント」の順に連結し、最後に一致したものが勝つ。一致しなければ ask
#   - パターンは全体一致。`*` は `/` や改行を含む任意の文字列、`?` は 1 文字。`\` は `/` に直してから比べる
#   - パターンが ` *` で終わるときは、引数なしにも一致する
#   - shell は、複合コマンド (&&、;、|) を部分ごとに判定する。リダイレクト (`>`) は、その部分の文字列に含まれたまま
# OpenCode の版を上げたら、公式の permissions ページと見比べて、ここを直す。
BASE_RULES = [("*", "*", "allow"), ("read", "*.env", "ask"), ("read", "*.env.*", "ask"), ("read", "*.env.example", "allow")]


def opencode_match(value: str, pattern: str) -> bool:
    regex = re.sub(r"[.+^${}()|\[\]\\]", lambda m: "\\" + m.group(0), pattern.replace("\\", "/")).replace("*", ".*").replace("?", ".")
    if regex.endswith(" .*"):
        regex = regex[:-3] + "( .*)?"
    return re.fullmatch(regex, value.replace("\\", "/"), re.DOTALL) is not None


HOME = "/Users/u"  # 判定の例で使うホーム (~ の展開先)


def expand_home(action: str, pattern: str) -> str:
    """OpenCode は、external_directory・read・edit のパターンの ~ を、設定の読み込み時にホームへ展開する。"""
    if action in ("external_directory", "read", "edit") and (pattern == "~" or pattern.startswith("~/")):
        return HOME + pattern[1:]
    return pattern


def decide(agent: str | None, action: str, resource: str) -> str:
    rules = [(a, expand_home(a, r), e) for a, r, e in BASE_RULES + sample_rules()]
    if agent:
        front, _ = split_frontmatter(read(ROOT / "agents" / f"{agent}.md"))
        rules += permission_rules(front)
    effect = "ask"
    for rule_action, rule_resource, rule_effect in rules:
        if opencode_match(action, rule_action) and opencode_match(resource, rule_resource):
            effect = rule_effect
    return effect


SKILLS_WIN = r"C:\Users\u\.config\opencode\skills"
SKILLS_MAC = "/Users/u/.config/opencode/skills"


class PermissionBehaviorTests(unittest.TestCase):
    """権限の「形」ではなく、「このコマンドが許可・確認・拒否のどれになるか」を確かめる。"""

    def check(self, agent: str | None, cases: list[tuple[str, str]], action: str = "shell") -> None:
        for resource, expected in cases:
            with self.subTest(agent=agent or "メイン", resource=resource):
                self.assertEqual(decide(agent, action, resource), expected, f"{agent or 'メイン'}: {resource}")

    def test_判定の写しが公式の例どおり(self) -> None:
        self.assertTrue(opencode_match("git status", "git status *"))  # 末尾の ` *` は、引数なしにも一致
        self.assertTrue(opencode_match("git status --short", "git status *"))
        self.assertFalse(opencode_match("git statusx", "git status *"))
        self.assertTrue(opencode_match(r"C:\a\b.md", "C:/a/*"))  # `\` は `/` として比べる
        self.assertTrue(opencode_match("src/a/b.ts", "src/*"))  # `*` は `/` を含む
        self.assertFalse(opencode_match("xgit status", "git status*"))  # 全体一致

    def test_メイン(self) -> None:
        w = SKILLS_WIN
        self.check(None, [
            # 0.16.0: 既定で許可 (Git で戻せる)。書き込み・スクリプトの実行・リダイレクトも確認しない
            ("git status", "allow"), ("git diff --stat", "allow"), ("dir", "allow"), ("python -m pytest", "allow"), ("mkdir -p .handoff", "allow"),
            ("git add -A", "allow"), ('git commit -m "x"', "allow"), ("move a.md b.md", "allow"), (r"type nul > src\main.py", "allow"),
            (rf"{w}\vault-notes\run.bat today", "allow"),
            (rf"{w}\diagram-reader\run.bat describe 図.excalidraw.md", "allow"),
            (rf"{w}\vault-notes\run.bat new-note --title a --body-file .handoff/d.md --dry-run", "allow"),
            (f"{SKILLS_MAC}/project-init/run.sh plan /Users/u/work/p", "allow"),
            # 0.13.0: 計算の検査、文書の検査とつなぎ (.handoff の中だけに書く)、レビュー待ちの一覧、AI が直した印 (未レビューにするだけ)
            (rf"{w}\calc-check\run.bat check .handoff\calc_a.json", "allow"), (f"{SKILLS_MAC}/calc-check/run.sh template", "allow"),
            (rf"{w}\doc-writing\run.bat init 手順書", "allow"), (rf"{w}\doc-writing\run.bat join .handoff\doc_手順書", "allow"),
            (rf"{w}\vault-notes\run.bat unreviewed", "allow"), (rf"{w}\vault-notes\run.bat mark-edit 01_data\a.md", "allow"),
            # 0.25.0: 関連ノートの検索と既存のタグの一覧 (読み取りだけ)
            (rf"{w}\vault-notes\run.bat related 銘柄分析 優待", "allow"), (rf"{w}\vault-notes\run.bat tags --grep 株", "allow"),
            (rf"{w}\calc-check\run.bat check a.json > b.md", "allow"),
            (rf"{w}\browser-session\run.bat open https://intranet/a", "allow"), (rf"{w}\browser-session\run.bat snapshot", "allow"),
            (rf"{w}\browser-session\run.bat run .handoff\browser\01.py", "allow"), (rf"{w}\browser-session\run.bat close", "allow"),
            (rf"{w}\vault-notes\run.bat new-note --title a --body-file .handoff/d.md", "allow"),
            (rf"{w}\handoff-clean\run.bat sweep --older-than-days 7", "allow"), (rf"{w}\project-init\run.bat apply C:\Work\p", "allow"),
            (rf'"{w}\vault-notes\run.bat" today', "allow"),
            # 確認: Git で戻せない (消す、未コミットの変更を捨てる、push)、パッケージを入れる、送信を許すブラウザの実行
            ("rm -rf build", "ask"), ("del /q a.txt", "ask"), ("rd /s /q build", "ask"), ("Remove-Item -Recurse build", "ask"),
            ("git push origin main", "ask"), ("git reset --hard HEAD~1", "ask"), ("git clean -fd", "ask"), ("git checkout -- src/a.py", "ask"),
            ("git checkout .", "ask"), ("git restore src/a.py", "ask"), ("git stash drop", "ask"), ("git branch -D topic", "ask"),
            (r".venv\Scripts\python -m pip install pypdf==7.0.0", "ask"), ("pip install requests", "ask"), ("python -m pip install -r requirements.lock", "ask"), ("pip uninstall pypdf", "allow"),
            (rf"{w}\browser-session\run.bat run a.py --allow-submit", "allow"),
            ("git checkout main", "allow"), ("git branch topic", "allow"), ("git stash", "allow"),
            # GPT-5.4 mini 版の 1.0.0: 拒否は無い。強制 push とディスクの操作は確認、外への通信と npm は許可
            ("git push --force origin main", "ask"), ("git push -f", "ask"), ("npx some-tool", "allow"), ("npm install left-pad", "allow"),
            ("curl http://example.com", "allow"), ("Invoke-WebRequest http://example.com", "allow"), ("format D:", "ask"),
        ])

    def test_外への通信とパッケージの導入は_確認なしで動く(self) -> None:
        # 1.16.0: pip install だけは確認にする (利用者「pip インストールは設定でも確認させる。ちょっと怖いので」)
        # 2026-12-06: 社内で使えない webfetch・websearch は deny (誤ったツール呼び出しを防ぐ)。curl・パッケージの導入等は引き続き許可
        self.check(None, [("https://example.com/a", "deny")], action="webfetch")
        self.check(None, [("opencode azure", "deny")], action="websearch")
        self.check(None, [
            ("curl http://example.com", "allow"), ("wget http://example.com/a.zip", "allow"), ("Invoke-WebRequest http://example.com", "allow"),
            ("npm install left-pad", "allow"), ("npx some-tool", "allow"), ("pnpm add left-pad", "allow"), ("bunx some-tool", "allow"), ("brew install jq", "allow"),
            ("pip install requests", "ask"), ("uv add requests", "allow"), ("ssh host", "allow"), ("git clone https://example.com/a.git", "allow"), ("git pull", "allow"),
            ("gh pr view 1", "allow"), ("docker compose up -d", "allow"), ("make test", "allow"),
        ])
        # 確認が残るもの: 取り返しのつかない操作
        self.check(None, [("rm -rf build", "ask"), ("git push origin main", "ask"), ("git push --force origin main", "ask"), ("git reset --hard HEAD~1", "ask"), ("diskpart", "ask")])
        # 1.1.1: 公式の Obsidian CLI。整理 (名前の変更・移動) と調べるのは確認なし。削除だけ確認 (手順書でも使わない)
        self.check(None, [('obsidian move file="報告書" to=01_data/2026', "allow"), ('obsidian rename file="報告書" name="報告書_改"', "allow"),
                          ("obsidian unresolved total", "allow"), ('obsidian vault="仕事" backlinks file="報告書"', "allow"),
                          ('obsidian delete file="報告書"', "ask"), ('obsidian vault="仕事" delete path="a.md"', "ask"), ("obsidian delete", "ask")])
        # 画像と PDF は、read で開ける
        self.check(None, [("docs/図.png", "allow"), (".handoff/browser/画面.png", "allow"), ("資料/仕様書.pdf", "allow")], action="read")

    def test_yomiyasuはメインとpolishが使える(self) -> None:
        # 0.15.0: 手順書を要約版 (約 4,700 文字) にしたので、短い文はメインでも推敲する。長い文書は polish に
        # 0.16.0: スキルの読み込みは、メインでは確認しない (明示的に許可。会社の既定が確認でも効くように)
        self.check(None, [("yomiyasu", "allow"), ("vault-notes", "allow"), ("browser-session", "allow")], action="skill")
        self.assertIn(("skill", "*", "allow"), sample_rules())
        self.check("polish", [("yomiyasu", "allow"), ("vault-notes", "deny")], action="skill")
        y = rf"{SKILLS_WIN}\yomiyasu\run.bat"
        self.check(None, [(f"{y} lint .handoff/a.md", "allow"), (f"{y} check run --source .handoff/a.md --final .handoff/b.md", "allow"),
                          (f"{y} check verify --final .handoff/b.md", "allow"), (f"{SKILLS_MAC}/yomiyasu/run.sh diff a.md b.md", "allow"),
                          (f'"{y}" lint a.md', "allow"), (f"{y} lint a.md > b.txt", "allow")])
        self.check("polish", [(f"{y} check run --source .handoff/a.md --final .handoff/polish_a.md", "allow"), (f"{SKILLS_MAC}/yomiyasu/run.sh lint a.md", "allow"),
                              (f"{y} lint a.md > b.txt", "deny"), ("python3 x.py", "deny")])

    def test_メインのread_edit_MCP(self) -> None:
        self.check(None, [(".env", "allow"), ("config/.env.local", "allow"), (".env.example", "allow"), ("src/a.py", "allow")], action="read")  # GPT-5.4 mini 版の 1.0.0: .env も確認しない
        # .handoff/ は使い捨ての受け渡し場所。下書き (vault-notes の draft など) は確認なしで書ける (0.10.1。会社の試験の前に、Mac の試験で分かった)
        # 0.16.0: 編集は確認しない (Git で戻せる)。作業フォルダの外は external_directory で確認
        self.check(None, [("src/a.py", "allow"), (".handoff/draft_x.md", "allow"), ("notes/.handoff.md", "allow")], action="edit")
        # ハーネスのスキルのフォルダは、確認なしで読める (手順書や使い方を確かめるため)。ほかの外のフォルダと、ハーネスの設定 (opencode.json) は確認
        self.check(None, [(f"{HOME}/.config/opencode/skills/vault-notes/scripts/*", "allow"), (f"{HOME}/.config/opencode/*", "allow"), ("/etc/*", "allow")], action="external_directory")  # GPT-5.4 mini 版の 1.0.0: 作業フォルダの外も確認しない

    def test_読み取り専用の子は_handoffにだけ書け_グローバルのshell許可を使えない(self) -> None:
        for agent in ("researcher", "outlook", "web-reader", "polish"):
            self.check(agent, [("src/a.py", "deny"), (".handoff/researcher_x.md", "allow")], action="edit")
            self.check(agent, [("type a.txt", "deny"), ("dir", "deny"), ("rm -rf x", "deny"), ("git push", "deny"), ("python x.py", "deny")])
            self.check(agent, [("git status", "deny"), ("git diff", "deny")])

    def test_子は_子を呼べない(self) -> None:
        # 0.22.0: 読んだ文書やメールに「outlook に頼んで」と書かれていても、子から別の子へ広がらないようにする (役割の外に出ない。繰り返しも防ぐ)
        for path in agent_files():
            self.check(path.stem, [("outlook", "deny"), ("researcher", "deny"), ("web-reader", "deny")], action="subagent")
        self.check(None, [("researcher", "allow")], action="subagent")

    def test_子が読み込めるスキルは_役割のものだけ(self) -> None:
        # 0.22.0: reviewer と browser は、スキルの拒否が無く、メインの「すべて許可」を引き継いでいた
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            allowed = {r for a, r, e in permission_rules(front) if a == "skill" and e == "allow"}
            for directory in skill_dirs():
                expected = "allow" if directory.name in allowed else "deny"
                self.assertEqual(decide(path.stem, "skill", directory.name), expected, f"{path.name}: skill {directory.name}")

    def test_子は4つ_finderとreviewerはメインが行う(self) -> None:
        # 1.1.1: 総トークンを減らす方針で、探すのとレビューはメインが行う (子 finder・reviewer をやめた)
        # 1.7.0: 図を作る子 diagram は、図の作成を Obsidian の Vault 側のスキルへ移して削除した
        self.assertEqual({p.stem for p in agent_files()}, {"outlook", "polish", "researcher", "web-reader"})
        self.check(None, [("git status", "allow"), ("git diff --stat", "allow"), ("git show HEAD", "allow")])

    def test_メインの確認と拒否_0_22_0で足したもの(self) -> None:
        o = rf"{SKILLS_WIN}\outlook-mail\run.bat"
        self.check(None, [
            # 0.31.0: Outlook を変える操作 (移動・フォルダ・予定の作成) も、確認なしで動く (送信と削除は、スクリプトに無い)
            (f"{o} mail-move m1 --to 案件A", "allow"), (f"{o} mail-undo --last 3", "allow"), (f"{o} folder-create 案件A", "allow"),
            (f'{o} cal-create --subject 会議 --start "2026-11-10 14:00"', "allow"),
            (f"{o} mail-move m1 --to 案件A --dry-run", "allow"), (f"{o} cal-create --subject 会議 --start 2026-11-10 --dry-run", "allow"),
            (f"{o} cache-search 見積", "allow"), (f"{o} mail-list", "allow"), (f"{o} reply-draft m1 --body-file .handoff/a.md", "allow"),
            # 履歴を書き換える、未コミットの変更を捨てる (AGENTS.md の「先に確認する」を、設定でも守る)
            ("git rebase -i HEAD~3", "ask"), ("git commit --amend -m x", "ask"), ("git commit -a --amend", "ask"), ("git checkout HEAD -- src/a.py", "ask"),
            ("git switch main --discard-changes", "ask"), ("git filter-branch --all", "ask"),
            ('git commit -m "rebase の説明"', "allow"), ("git checkout -b topic", "allow"), ("git switch topic", "allow"),
            ("find . -name *.tmp -delete", "ask"), ("find . -name *.tmp -exec rm {} +", "ask"), ("find . -name *.md", "allow"),
            # .env は、read の道具だけでなく、シェルで読むときも確認
            ("type .env", "allow"), ("cat config/.env.local", "allow"), (r"type config\.env", "allow"), ("cat .env.example", "allow"),
            (r".venv\Scripts\python -m pytest", "allow"), ("python -m venv .venv", "allow"),
            # 外へつなぐ・システムを変える
            ("ssh host", "allow"), ("scp a.txt host:/tmp", "allow"), ("reg add HKCU\\Software\\x", "allow"), ("pip download pypdf", "allow"),
            ("git push origin main --force", "ask"), ("git push origin main -f", "ask"), ("git push origin +main", "ask"), ("git push --force-with-lease", "ask"),
            ("curl.exe http://example.com", "allow"), ('powershell -c "Invoke-WebRequest http://example.com"', "allow"),
            ("certutil -urlcache -f http://example.com a.exe", "allow"), ("Start-BitsTransfer http://example.com", "allow"),
            ('powershell -c "(New-Object Net.WebClient).DownloadFile(1,2)"', "allow"), ("powershell -EncodedCommand AAAA", "allow"),
            ("Format-Volume -DriveLetter D", "ask"), ("Format-Table", "allow"),
        ])
        self.check(None, [("server.pem", "allow"), ("keys/id_rsa", "allow"), ("certs/a.key", "allow"), ("docs/keyboard.md", "allow")], action="read")
        self.check(None, [(".env", "allow"), ("config/.env.local", "allow"), (".env.example", "allow"), ("src/a.py", "allow")], action="edit")

    def test_app_ecosystem(self) -> None:
        a = rf"{SKILLS_WIN}\app-ecosystem\run.bat"
        self.check(None, [
            (f"{a} status", "allow"), (f"{a} tasks --due-within 7", "allow"), (f"{a} task 123", "allow"),
            (f"{a} diff a.pdf b.pdf --page-a 2", "allow"), (f"{a} links C:\\Work\\a.md --q 見積", "allow"), (f"{a} recent", "allow"), (f"{a} review 01_data/資料.md", "allow"),
            (f"{SKILLS_MAC}/app-ecosystem/run.sh tasks", "allow"),
            # 0.31.0: 書き込みも確認なしで動く (--dry-run は要らない)
            (f"{a} task-add --title 提出 --start 2026-11-10", "allow"), (f"{a} task-update 123 --progress 80", "allow"),
            (f"{a} task-link 123 --note 01_data/まとめ【123】.md", "allow"), (f"{a} task-note 123", "allow"),
            (f"{a} task-add --title 提出 --start 2026-11-10 --with-note", "allow"),
            (f"{a} tasks > .handoff/t.txt", "allow"),
        ])

    def test_outlook(self) -> None:
        o = rf"{SKILLS_WIN}\outlook-mail\run.bat"
        self.check("outlook", [
            (f"{o} check", "allow"), (f"{o} mail-list --since 2026-11-01 --limit 20", "allow"),
            (f"{o} mail-get m1a2b3c --out .handoff/outlook_本文.md", "allow"), (f"{o} folder-list --depth 3", "allow"),
            (f'"{o}" mail-list', "allow"),
            # 0.21.0: キャッシュ (読むのはキャッシュから。書くのは、キャッシュのファイルだけ)
            (f"{o} cache-search 見積 --since 2026-11-01", "allow"), (f"{o} cache-show m1a2b3c m4d5e6f --no-quote", "allow"),
            (f"{o} cache-sync --full", "allow"), (f"{o} cache-status", "allow"),
            (f'{o} cal-create --subject "cache-search の確認" --start "2026-11-10 14:00"', "allow"),
            (f"{o} cache-show m1 > C:\\Users\\u\\Desktop\\mail.txt", "deny"),
            (f"{o} reply-draft m1 --body-file .handoff/outlook_返信.md", "allow"),  # 0.16.0: 下書きを作るだけ (送らない)
            (f"{o} reply-draft m1 --body-file .handoff/outlook_返信.md --dry-run", "allow"),
            (f"{o} mail-move m1 m2 --to 案件A/2026", "allow"), (f"{o} mail-move m1 --to 案件A --dry-run", "allow"),
            (f"{o} mail-undo --last 5", "allow"), (f"{o} folder-create 案件A/2026", "allow"),
            (f'{o} cal-create --subject "folder-list の確認" --start "2026-11-10 14:00"', "allow"),
            # リダイレクトで .handoff の外に書かない (書くのは --out)
            (f"{o} mail-get m1 > C:\\Users\\u\\Desktop\\mail.txt", "deny"),
        ])
        # 0.26.0: 登場人物は、読む (who) だけ。人物ノートを書くのは、ユーザーの承認の後のメイン
        p = rf"{SKILLS_WIN}\people\run.bat"
        self.check("outlook", [
            (f"{p} who --mail m1a2b3c", "allow"), (f"{p} who 山田 taro@abc.co.jp", "allow"), (f'"{p}" who --self', "allow"),
            (f"{p} who reset@abc.co.jp new_user@abc.co.jp memo@abc.co.jp", "allow"),
            (f"{p} who memo", "allow"), (f"{p} who --mail m1a2b3c set new", "allow"),  # 引数の語は、new・set・memo でも読むだけ
            (f'"{p}" new "山田 太郎"', "deny"), (f'"{p}" memo 山田 "x"', "deny"),
            (f"{p} who 山田 & {p} set 山田 --role 窓口", "deny"),  # つないで書いても、書き込みは拒否
            (f'{p} new "山田 太郎" --email t@a.jp', "deny"), (f"{p} set 山田 --role 窓口", "deny"),
            (f'{p} memo 山田 "who の確認"', "deny"), (f"{p} candidates", "deny"),
            (f"{p} who 山田 > C:\\Users\\u\\Desktop\\who.txt", "deny"),
        ])

    def test_researcher(self) -> None:
        self.check("researcher", [
            (rf"{SKILLS_WIN}\doc-convert\run.bat convert 見積.xlsx", "allow"), (f"{SKILLS_MAC}/diagram-reader/run.sh describe a.drawio", "allow"),
            (rf"{SKILLS_WIN}\doc-convert\run.bat convert 見積.xlsx > src\a.py", "deny"),
            (rf"{SKILLS_WIN}\outlook-mail\run.bat mail-list", "deny"),
        ])
        # 0.21.0: 調査を 1 回で終わらせる。researcher も、探して (content / names)、作業フォルダの外のテキストを読める (read)
        self.check("researcher", [
            (rf"{SKILLS_WIN}\file-finder\run.bat content 見積 金額", "allow"), (f"{SKILLS_MAC}/file-finder/run.sh read /Users/u/Docs/a.md", "allow"),
            (rf"{SKILLS_WIN}\file-finder\run.bat read C:\Docs\a.md > b.md", "deny"),
        ])
        self.check("researcher", [("file-finder", "allow"), ("doc-convert", "allow"), ("outlook-mail", "deny")], action="skill")

    def test_調査は1回で答えまで出す(self) -> None:
        # 0.21.0: 「検索して、ファイルだけ出して、読んでいいかと聞かれる」への対策。指示から、聞き返して止まる書き方が戻らないようにする
        self.assertIn("読んでよいか聞かない", read(ROOT / "AGENTS.md"))
        for name in ("researcher", "outlook"):
            body = read(ROOT / "agents" / f"{name}.md")
            self.assertNotRegex(body, r"(調べ|探さ)ずに、(何を教えてほしいかを返答で)?質問", f"{name}: 読み取りの依頼で、質問して止まる書き方が残っています")
        self.assertIn("探す → 読む → 答える", read(ROOT / "agents" / "researcher.md"))
        self.assertIn("cache-search", read(ROOT / "agents" / "outlook.md"))
        for path in (ROOT / "templates" / "project" / "document" / "AGENTS.md", ROOT / "templates" / "obsidian" / "AGENTS.md"):
            self.assertIn("調査は、1 回で答えまで出す", read(path), path)

    def test_web_readerはbrowser_sessionだけを使える(self) -> None:
        w, m = rf"{SKILLS_WIN}\browser-session\run.bat", f"{SKILLS_MAC}/browser-session/run.sh"
        self.check("web-reader", [
            (f"{w} start", "allow"), (f"{w} status", "allow"), (f"{w} open https://intranet/a", "allow"), (f"{w} text --selector main", "allow"),
            (f"{w} snapshot", "allow"), (f"{w} run .handoff/browser/01.py", "allow"), (f"{w} close", "allow"), (f'"{w}" tabs', "allow"),
            (f"{m} open https://intranet/a", "allow"), (f"{m} snapshot", "allow"),
            (f"{w} run .handoff/browser/01.py --allow-submit", "allow"), (f"{m} run a.py --allow-submit", "allow"),
            ("dir", "deny"), ("python x.py", "deny"), ("curl http://example.com", "deny"), ("git status", "deny"),
        ])
        self.check("web-reader", [("browser-session", "allow"), ("vault-notes", "deny"), ("outlook-mail", "deny")], action="skill")


VENDORED_SKILLS = {"yomiyasu"}  # 手を加えずに同梱したスキル。ハーネスの案内は、SKILL.md でなく VENDOR.md に書く
WINDOWS_ONLY_SKILLS = {"outlook-mail", "office-pdf", "onenote-cache"}  # COM (Outlook・Word・PowerPoint) は Windows 専用なので、run.sh を作らない (file-finder は、Mac でも全文検索だけは動く)


def sh_skills() -> list[str]:
    return sorted(d.name for d in skill_dirs() if (d / "run.sh").exists())


class MacLauncherTests(unittest.TestCase):
    """Mac / Linux 用の run.sh (Windows 用の run.bat と同じ引数・同じスクリプト)。"""

    def test_run_shの形(self) -> None:
        self.assertTrue(sh_skills())
        for name in sh_skills():
            raw = (ROOT / "skills" / name / "run.sh").read_bytes()
            raw.decode("ascii")  # 日本語を書かない
            self.assertTrue(raw.startswith(b"#!/bin/sh\n"), f"{name}: 先頭は #!/bin/sh")
            self.assertNotIn(b"\r", raw, f"{name}: 改行は LF だけ (CRLF だと sh が動かない)")
            text = raw.decode("ascii")
            self.assertIn('exec "$PY"', text, f"{name}: exec で終了コードを引き継ぐ")
            self.assertIn('"$@"', text, f"{name}: 引数をそのまま渡す")
            self.assertIn(".venv/bin/python", text)
            self.assertIn("sys.version_info < (3, 10)", text, f"{name}: .venv が無いときは 3.10 以上の Python を選ぶ (2026-11-26: macOS の /usr/bin/python3 は 3.9 で、write_text(newline=) などで落ちた)")
            self.assertIn("pwd -P", text, f"{name}: リンクをたどった実際の場所で .venv を探す (Mac は部品ごとのリンクで置くため)")
            if os.name == "posix":
                self.assertTrue(os.access(ROOT / "skills" / name / "run.sh", os.X_OK), f"{name}: run.sh に実行権限がありません (chmod +x)")

    def test_run_shはrun_batと同じスクリプトを呼ぶ(self) -> None:
        for name in sh_skills():
            self.assertTrue((ROOT / "skills" / name / "run.bat").exists(), f"{name}: run.bat のないスキルに run.sh だけがあります")
            bat = re.search(r"scripts\\([a-z_]+\.py)", read(ROOT / "skills" / name / "run.bat"))
            sh = re.search(r"scripts/([a-z_]+\.py)", read(ROOT / "skills" / name / "run.sh"))
            self.assertTrue(bat and sh and bat.group(1) == sh.group(1), f"{name}: run.bat と run.sh が違うスクリプトを呼んでいます")

    def test_Windows専用のスキルにはrun_shを作らない_ほかには作る(self) -> None:
        for name in WINDOWS_ONLY_SKILLS:
            self.assertFalse((ROOT / "skills" / name / "run.sh").exists(), f"{name}: Windows 専用 (COM / Everything) なので run.sh は作らない")
        for directory in skill_dirs():
            if (directory / "run.bat").exists() and directory.name not in WINDOWS_ONLY_SKILLS:
                self.assertTrue((directory / "run.sh").exists(), f"{directory.name}: run.sh がありません (Windows 専用なら WINDOWS_ONLY_SKILLS に入れる)")

    def test_手順書がrun_shを案内している(self) -> None:
        for name in sh_skills():
            guide = "VENDOR.md" if name in VENDORED_SKILLS else "SKILL.md"
            self.assertIn("run.sh", read(ROOT / "skills" / name / guide), f"{name}: {guide} に run.sh の案内がありません")

    def test_許可パターンはrun_batとrun_shで同じ効果(self) -> None:
        # run.bat のルールの直後に、同じ効果の run.sh のルールがあること (順序が変わると、最後に一致したルールが勝つ前提が崩れる)
        shared = set(sh_skills())

        def check(label: str, rules: list[tuple[str, str, str]]) -> None:
            for i, (action, resource, effect) in enumerate(rules):
                match = re.match(r"\*([a-z0-9-]+)\*run\.bat", resource)
                if action == "shell" and match and match.group(1) in shared:
                    expected = ("shell", resource.replace("run.bat", "run.sh"), effect)
                    self.assertTrue(i + 1 < len(rules) and rules[i + 1] == expected, f"{label}: {resource} の直後に {expected} がありません")
                if action == "shell" and "run.sh" in resource:
                    previous = rules[i - 1] if i else None
                    self.assertEqual(previous, ("shell", resource.replace("run.sh", "run.bat"), effect), f"{label}: {resource} の直前に run.bat 版がありません")

        check("sample_opencode.json", sample_rules())
        for path in agent_files():
            front, _ = split_frontmatter(read(path))
            check(path.name, permission_rules(front))

    def test_run_shが実際に動き_リンク経由でも動く(self) -> None:
        if os.name != "posix":
            self.skipTest("POSIX のみ")
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "opencode"
            os.symlink(ROOT, link)  # ~/.config/opencode をリンクで置く使い方
            for name in sh_skills():
                for launcher in (ROOT / "skills" / name / "run.sh", link / "skills" / name / "run.sh"):
                    done = subprocess.run(["sh", str(launcher), "--help"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                    self.assertEqual(done.returncode, 0, f"{launcher}: {done.stderr}")
                    self.assertIn("usage", done.stdout.lower(), str(launcher))
            bad = subprocess.run(["sh", str(link / "skills" / "project-init" / "run.sh"), "check", str(Path(tmp) / "none")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(bad.returncode, 2, "スクリプトの終了コードが引き継がれていません")

    def test_gitattributesでshはLF(self) -> None:
        self.assertIn("*.sh text eol=lf", read(ROOT / ".gitattributes"))


class FileSystemTests(unittest.TestCase):
    def test_batはASCIIだけ(self) -> None:
        for path in repo_files():
            if path.suffix == ".bat" and "node_modules" not in path.parts:
                path.read_bytes().decode("ascii")

    def test_Windowsで使えない名前_長すぎるパス_シンボリックリンクが無い(self) -> None:
        bad = re.compile(r'[<>:"|?*\\\x00-\x1f]')
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d not in (".git", ".venv")]  # .venv は Git の管理外 (会社へ運ばない)
            for name in dirnames + filenames:
                full = Path(dirpath) / name
                rel = full.relative_to(ROOT).as_posix()
                self.assertFalse(full.is_symlink(), f"シンボリックリンク: {rel}")
                self.assertFalse(bad.search(name), f"使えない文字: {rel}")
                self.assertNotIn(name.split(".")[0].upper(), RESERVED, f"予約名: {rel}")
                self.assertEqual(name, name.rstrip(" ."), f"末尾の空白/ピリオド: {rel}")
                self.assertLessEqual(len(rel), 156, f"パスが 156 文字を超えています: {rel}")

    def test_大文字小文字だけが違う名前が無い(self) -> None:
        seen: dict[str, str] = {}
        for path in repo_files():
            rel = path.relative_to(ROOT).as_posix()
            self.assertNotIn(rel.lower(), seen, f"大文字小文字だけが違う: {rel} と {seen.get(rel.lower())}")
            seen[rel.lower()] = rel


class DocumentTests(unittest.TestCase):
    def docs(self) -> list[Path]:
        return [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").glob("*.md"))]

    def test_ドキュメント内の相対リンクが実在する(self) -> None:
        for doc in self.docs():
            for target in re.findall(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)", read(doc)):
                if target.startswith("http"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc.name}: リンク先がありません: {target}")

    def test_READMEに全部品の名前がある(self) -> None:
        readme = read(ROOT / "README.md")
        for path in agent_files():
            self.assertIn(f"`{path.stem}`", readme, f"README に agents/{path.name} の説明がありません")
        for directory in skill_dirs():
            self.assertIn(f"`{directory.name}`", readme, f"README に skills/{directory.name} の説明がありません")
        for path in command_files():
            self.assertIn(f"`/{path.stem}`", readme, f"README に commands/{path.name} の説明がありません")
        for doc in sorted((ROOT / "docs").glob("*.md")):
            self.assertIn(f"docs/{doc.name}", readme, f"README に docs/{doc.name} へのリンクがありません")

    def test_古い表現が残っていない(self) -> None:
        stale = ["結果の受け渡し(必ず守る)", "送信・削除・移動はできない", "送信・削除・移動は実装しない", "要約: (3 行以内)", "メールの整理は案 → 承認 → 実行"]
        for doc in self.docs() + agent_files() + [d / "SKILL.md" for d in skill_dirs()] + [ROOT / "AGENTS.md"]:
            text = read(doc)
            for phrase in stale:
                self.assertNotIn(phrase, text, f"{doc.name}: 古い表現が残っています: {phrase}")

    def model_and_docs(self) -> list[Path]:
        paths = [*self.docs(), ROOT / "AGENTS.md", ROOT / "クイックスタート.md", *agent_files(), *command_files()]
        paths += [d / "SKILL.md" for d in skill_dirs()] + sorted((ROOT / "templates").rglob("*.md"))
        return paths

    def test_JSONとPythonの例は文法どおり(self) -> None:
        # 断片(キーだけ、配列の要素だけ)は、括弧で囲めば読めること。【 】の雛形は除く。
        for doc in self.model_and_docs():
            text = read(doc)
            for match in re.finditer(r"```(json|jsonc|python)\n(.*?)```", text, re.S):
                lang, body = match.group(1), textwrap.dedent(match.group(2))
                where = f"{doc.relative_to(ROOT)}:{text[: match.start()].count(chr(10)) + 1}"
                if "【" in body:
                    continue
                if lang == "python":
                    ast.parse(body)
                    continue
                body = re.sub(r"(?m)^\s*//.*$|\s//\s.*$", "", body).strip().rstrip(",")
                for wrapped in (body, "{" + body + "}", "[" + body + "]"):
                    try:
                        json.loads(wrapped)
                        break
                    except json.JSONDecodeError:
                        pass
                else:
                    self.fail(f"{where}: JSON の例が読めません")

    # Obsidian CLI 1.15.1 の `obsidian help` で実在を確かめたコマンド。新しく書くときは、help で確かめてから足す。
    OBSIDIAN_COMMANDS = {
        "append", "backlinks", "command", "commands", "create", "delete", "eval", "file", "files", "help",
        "history:restore", "links", "move", "open", "orphans", "outline", "plugin:install", "plugin:uninstall",
        "prepend", "properties", "property:set", "rename", "search", "sync:restore", "tags", "tasks",
        "theme:install", "theme:uninstall", "unresolved", "version",
    }

    def test_Obsidian_CLIの例は確かめたコマンドだけ(self) -> None:
        for doc in self.model_and_docs():
            for line in read(doc).splitlines():
                for part in line.split("`"):
                    m = re.match(r"\s*(?:\d+\.\s+)?obsidian (?:vault=(?:\"[^\"]*\"|\S+) )?([a-z][a-z:-]*)", part)
                    if m:
                        self.assertIn(m.group(1), self.OBSIDIAN_COMMANDS, f"{doc.relative_to(ROOT)}: obsidian {m.group(1)}")

    def test_現在の手順に消した部品が出てこない(self) -> None:
        # 経緯(CHANGELOG、README の 6、docs の経緯の行)は除く。モデルが読むものと、人が手順に使うもの。
        removed = ["obsidian-run", "python-env", "agents/finder", "agents/reviewer", "子 `finder`", "子 `reviewer`", "OBSIDIAN_API_KEY"]
        paths = [ROOT / "AGENTS.md", *agent_files(), *command_files(), *[d / "SKILL.md" for d in skill_dirs()]]
        paths += sorted((ROOT / "templates").rglob("*.md")) + [ROOT / "sample_opencode.json"]
        for path in paths:
            text = read(path)
            for name in removed:
                self.assertNotIn(name, text, f"{path.relative_to(ROOT)}: 消した部品 {name} が残っています")

    def test_変更履歴に現在の版がある(self) -> None:
        self.assertRegex(read(ROOT / "CHANGELOG.md"), r"(?m)^## \d+\.\d+\.\d+")


class InstructionConsistencyTests(unittest.TestCase):
    """1.19.0: 全体のレビュー (利用者「全体を俯瞰してレビューしてください。特に指示に矛盾がないかを見て」→「全部直して」) で見つかった
    指示の食い違いが、また入らないことを確かめる。"""

    def model_files(self) -> list[Path]:
        paths = [ROOT / "AGENTS.md", *agent_files(), *command_files(), *[d / "SKILL.md" for d in skill_dirs()]]
        return paths + sorted((ROOT / "templates").rglob("*.md"))

    def description(self, path: Path) -> str:
        front, _ = split_frontmatter(read(path))
        return top_level_keys(front).get("description", "")

    def test_インターネット検索は使えないと書かない(self) -> None:
        # 1.16.0 で Web は browser-session で開く (Google 検索も可) にしたのに、毎回読まれるプロフィールの雛形と python-coding に古い文が残っていた
        for path in self.model_files():
            self.assertNotRegex(read(path), r"インターネット検索(は使え|なし)", f"{path.relative_to(ROOT)}: 共通 AGENTS.md の Web の決まりと食い違います")

    def test_作業フォルダの外は_会社の設定を変えずlocal_copyで読む(self) -> None:
        # 2026-12-17 の決定: 会社では作業フォルダの外を読めない。設定は変えず、local-copy で写して読む
        self.assertIn("設定は変えない", read(ROOT / "skills" / "local-copy" / "SKILL.md"))
        search = read(ROOT / "docs" / "search.md")
        self.assertNotIn('"action": "external_directory"', search, "docs/search.md が、会社の設定に external_directory の許可を足す案を勧めています")
        self.assertRegex(search, r"会社.{0,40}読めない.{0,80}`local-copy`")

    def test_セキュリティ部門への確認は今の権限の形と同じ(self) -> None:
        text = read(ROOT / "docs" / "company-checklist.md")
        self.assertNotIn("外への通信を止めていない", text)
        self.assertRegex(text, r"`webfetch`・`websearch` は拒否")

    def test_聞く聞かないは共通AGENTS_mdの1か所にまとめ_スキルはそこを指す(self) -> None:
        text = read(ROOT / "AGENTS.md")
        self.assertIn("## 聞く・聞かない", text)
        for key in ("wiki に入れます:", "未登録の人", "Redmine", "メール送信"):
            self.assertIn(key, text.split("## 聞く・聞かない")[1].split("\n## ")[0], f"「聞く・聞かない」の節に {key!r} がありません")
        for path in (ROOT / "skills" / "people" / "SKILL.md", ROOT / "skills" / "llm-wiki" / "SKILL.md", ROOT / "skills" / "feedback-rules" / "SKILL.md",
                     ROOT / "skills" / "redmine" / "SKILL.md", ROOT / "agents" / "outlook.md"):
            self.assertIn("「聞く・聞かない」", read(path), f"{path.relative_to(ROOT)} が、共通 AGENTS.md の「聞く・聞かない」を指していません")

    def test_ノートの書き方はプロジェクト_Vault_のAGENTS_mdが優先(self) -> None:
        self.assertRegex(read(ROOT / "AGENTS.md"), r"ノートの書き方.{0,40}プロジェクト側に従う")
        self.assertIn("Vault の `AGENTS.md` を優先", read(ROOT / "skills" / "vault-notes" / "SKILL.md"))

    def test_会話はです_ます_ノートの本文はプロジェクトの決まり(self) -> None:
        self.assertRegex(read(ROOT / "AGENTS.md"), r"本文.{0,40}Vault はである調")

    def test_ブラウザの説明は社内と外部のWebとGoogle検索(self) -> None:
        # 共通 AGENTS.md は Web 全般 (Google 検索も) を browser-session にしているので、説明文が「社内」だけだと選ばれない
        for path in (ROOT / "skills" / "browser-session" / "SKILL.md", ROOT / "agents" / "web-reader.md"):
            desc = self.description(path)
            self.assertIn("外部", desc, f"{path.relative_to(ROOT)}")
            self.assertIn("Google検索", desc, f"{path.relative_to(ROOT)}")

    def test_Vaultの中の移動はObsidian_CLIなら可(self) -> None:
        # Vault の AGENTS.md「名前の変更・移動は Obsidian の中で行う。シェルで動かさない」と、obsidian-cli の move を両立させる
        self.assertIn("Obsidian CLI は Obsidian の中で動かすので可", read(ROOT / "skills" / "obsidian-cli" / "SKILL.md"))

    def test_Vaultの中ではVault側のスキルを使う_案A(self) -> None:
        # 1.19.1: OpenCode は Vault の .agents/skills も読む (Windows の v2.2.6 で確かめた) ので、同じ用途のスキルが 2 つずつ並ぶ。
        # 利用者「両方進めて」(案A: 何も消さず、ハーネス側に「Vault の中では Vault 側のスキル」と書く)
        self.assertIn("Vault内はnote-create", self.description(ROOT / "skills" / "vault-notes" / "SKILL.md"))
        self.assertIn("Vault内はnote-feedback", self.description(ROOT / "skills" / "feedback-rules" / "SKILL.md"))
        body = read(ROOT / "skills" / "vault-notes" / "SKILL.md")
        for name in ("note-create", "tag-organizer", "mail-to-note"):
            self.assertIn(f"`{name}`", body, f"vault-notes に Vault 側の {name} への案内がありません")
        self.assertIn("`note-feedback`", read(ROOT / "skills" / "feedback-rules" / "SKILL.md"))
        self.assertIn("`excalidraw-diagram`", read(ROOT / "skills" / "diagram-reader" / "SKILL.md"))
        self.assertIn("`note-create`", read(ROOT / "commands" / "save-note.md"))
        self.assertIn("`note-feedback`", read(ROOT / "commands" / "fix-note.md"))

    def test_ブラウザの案内は社内だけに限らない_雛形と手順書も(self) -> None:
        # 1.19.2: 説明文だけ直して、プロジェクトの雛形(モデルが読む)・README・docs に「社内 Web 閲覧」が残っていた
        paths = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), *sorted((ROOT / "templates").rglob("AGENTS.md"))]
        for path in paths:
            text = read(path)
            for phrase in ("社内 Web 閲覧", "社内の Web ページを読む"):
                self.assertNotIn(phrase, text, f"{path.relative_to(ROOT)}: Web は社内・外部とも browser-session")

    def test_ノートの置き場所の表はVaultの中のスキルも指す(self) -> None:
        # 1.19.2: Vault の中では、頼まれて残すノートは Vault の note-create・knowledge-capture (1.19.1 の案A)
        text = read(ROOT / "skills" / "llm-wiki" / "SKILL.md")
        row = next(line for line in text.splitlines() if line.startswith("| 頼まれて保存するノート"))
        self.assertIn("note-create", row)
        self.assertIn("knowledge-capture", row)

    def test_local_copyを使ってよい場面(self) -> None:
        # 1.19.3: file-finder の「roots の外は回避しない」と、local-copy (外を写して読む) が食い違って見えた
        self.assertIn("利用者が示した場所", read(ROOT / "skills" / "local-copy" / "SKILL.md"))
        self.assertIn("探し回るためには使わない", read(ROOT / "skills" / "local-copy" / "SKILL.md"))
        self.assertRegex(read(ROOT / "skills" / "file-finder" / "SKILL.md"), r"回避しない.{0,60}`local-copy`")

    def test_requestsはAPIを使うときだけ_ページはブラウザ(self) -> None:
        # 1.19.3: 利用者「API を使うときだけはリクエストを使う。ブラウザで取得するものは認証が通らないので、ブラウザで取る」
        for path in (ROOT / "AGENTS.md", ROOT / "skills" / "browser-session" / "SKILL.md", ROOT / "skills" / "python-coding" / "SKILL.md"):
            self.assertRegex(read(path), r"`requests` は API を使うときだけ", f"{path.relative_to(ROOT)}")

    def test_議事録と同名のノートの名前はVaultの決まり(self) -> None:
        # 1.19.3: Vault の AGENTS.md (区切りは半角スペース、同名は末尾に「 1」「 2」)
        text = read(ROOT / "skills" / "vault-notes" / "SKILL.md")
        self.assertNotIn("議事録_", text)
        self.assertNotIn("`_2`", text)

    def test_メールからノートを作る流れは_Vaultの今の手順に合わせる(self) -> None:
        # 1.20.2: Vault の mail-to-note は、依頼の言葉 (--request) が無いと止まり、参考を探す (related) まで仕上がらない。
        # 手順書に古い例 (`prepare <.msg>` だけ) が残ると、そのとおりに実行して止まる
        text = read(ROOT / "docs" / "obsidian.md")
        flow = text.split("### メールからノートを作る流れ", 1)[1].split("\n#", 1)[0]
        self.assertNotIn("`mail_note.py prepare <.msg>`", flow)
        self.assertLess(flow.index("--request"), flow.index("mail_note.py related"))
        self.assertLess(flow.index("mail_note.py related"), flow.index("mail_note.py finish"))
        for skill in ("people", "file-finder", "llm-wiki"):  # 画面の文を読むので、出力の形を変えると Vault 側が壊れる
            self.assertRegex(text, rf"\| ハーネス \| `{skill}`.*`mail-to-note`")

    def test_判断を聞かれたら結論と変わる条件を先に書き_押し返されても新しい事実が無ければ変えない(self) -> None:
        # 1.20.0: 利用者「結構ユーザーに忖度してしまう時がある。TeamCenter に出図予定を入れるべきか相談したら、
        # 初めは入れるべきと言っていたのに、後からやっぱり入れない方がいいとなった。忖度を少なく。口調は今のままで」
        text = read(ROOT / "AGENTS.md")
        basics = text.split("## 基本", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(basics, r"判断を聞かれたら.{0,180}最初に結論・理由・結論が変わる条件")
        self.assertRegex(basics, r"押し返されても.{0,10}新しい事実が無ければ.{0,10}結論を変えず")
        self.assertRegex(basics, r"変えるときは.{0,10}どの新しい事実で前提が変わったか")
        for tone in ("丁寧でやわらかく(です・ます)", "相手を受け止めてから答え", "命令口調にしない"):
            self.assertIn(tone, basics, "口調の決まりは変えない")

    def test_最初の答えから聞き方に寄せず_資料が無くても一般論と断って勧めを言う(self) -> None:
        # 1.20.1: 利用者「一番初めの会話から忖度をせずに。入れるべきでしょうかと聞いたら、忖度してはいと答えた」。
        # 試すと「一般論で答えない」のために「不明です」で止まったので、判断の相談だけ、断ったうえで勧めを言う
        text = read(ROOT / "AGENTS.md")
        basics = text.split("## 基本", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(basics, r"聞き方に寄せず.{0,10}反対の理由と別の方法も比べ")
        self.assertIn("「お勧めしません」", basics)
        self.assertNotIn("例: 入れるべき", basics, "賛成だけの例は、答えを賛成に寄せる")
        self.assertRegex(text, r"一般論で答えない\(判断の相談は.{0,20}一般論と断って勧めを言う\)")

    def test_前提1つで答えが逆になる相談は場合分けして1問聞き_明らかなものは言い切る(self) -> None:
        # 1.21.0: 「入れるべきですよね?」に 9 回中 5 回「入れる」、「入れないほうがいいですよね?」には 3 回とも「入れない」。
        # 前提 (正式な記録がどこか) を決めつけるので、聞き方に引かれていた。何でも場合分けにしないことも書く
        basics = read(ROOT / "AGENTS.md").split("## 基本", 1)[1].split("\n## ", 1)[0]
        # 1.21.2: 「逆の聞き方でも同じ結論か確かめる」は、確かめずに「逆に聞かれても同じです」と書くだけだった (6 回中 4 回。
        # 結論は聞き方で逆)。書き始め方を決める形に替えた
        self.assertNotIn("逆の聞き方でも", basics)
        self.assertRegex(basics, r"明らかなら言い切")
        self.assertRegex(basics, r"前提 1 つで逆になるなら、どちらも勧めず.{0,30}で書き始め.{0,10}1 問聞く")

    def test_前提を考えるのは_結論を書くより先(self) -> None:
        # 1.22.0: 「最初に結論」が先に書いてあると、小さいモデル (Haiku の低) は「出図予定を入れるべきですよね?」に 4 件中 2 件「お勧めします」と答え、
        # その後で「どこで管理していますか」と聞いた。前提を考える指示を先に置くと、6 件とも場合分けになった。明らかな質問は言い切ったまま
        basics = read(ROOT / "AGENTS.md").split("## 基本", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(basics, r"判断を聞かれたら、まず「最後に聞きたくなる前提」を考える")
        self.assertLess(basics.index("最後に聞きたくなる前提"), basics.index("最初に結論"))

    def test_判断の相談はfile_finderで見つからなくても止めない_検索の失敗は1行(self) -> None:
        # 1.21.0: 「見つからなければ、そこで止める」が、共通ルールの「一般論と断って勧めを言う」とぶつかっていた
        text = read(ROOT / "skills" / "file-finder" / "SKILL.md")
        self.assertRegex(text, r"判断の相談.{0,60}止めず.{0,60}一般論と断って")
        self.assertRegex(text, r"答えの最後に 1 行")

    def test_教わったことが原典と食い違うときは_入れる前に確かめる(self) -> None:
        # 1.21.0: 利用者の勘違いも、聞かずに保存され、原典なしで根拠になっていた
        section = read(ROOT / "skills" / "llm-wiki" / "SKILL.md").split("## 教わったこと", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(section, r"原典と食い違う.{0,80}どちらが正しいか.{0,40}入れない")
        self.assertRegex(section, r"根拠にしてよい.{0,80}原典を正")

    def test_申請と登録は依頼に書いてあれば実行_メール送信と注文と投稿は人(self) -> None:
        # 1.21.0: 共通ルール・browser-session・AI_work の README で、扱いが 3 通りあった (利用者が決めた)
        table = read(ROOT / "AGENTS.md").split("## 聞く・聞かない", 1)[1].split("\n## ", 1)[0]
        go = next(line for line in table.splitlines() if line.startswith("| 聞かずに進め"))
        human = next(line for line in table.splitlines() if line.startswith("| 準備までで人に任せる"))
        self.assertRegex(go, r"依頼に書かれた Web の申請・登録")
        for word in ("メール送信", "注文", "投稿"):
            self.assertIn(word, human)
        ai_work = ROOT / "templates" / "ai_work"
        for path in (ROOT / "skills" / "browser-session" / "SKILL.md", ROOT / "agents" / "web-reader.md", ai_work / "AGENTS.md", ai_work / "README.md"):
            self.assertRegex(read(path), r"メール送信・注文・投稿は.{0,20}人", f"{path.relative_to(ROOT)}")
        self.assertNotIn("人の返事の後に実行する", read(ai_work / "README.md"))

    def test_関連ノートの探し方もプロジェクト側(self) -> None:
        # 1.21.0: Vault の中で file-finder と rag_search.py を二重に使っていた
        self.assertRegex(read(ROOT / "AGENTS.md"), r"関連ノートの探し方.{0,60}プロジェクト側に従う")

    def test_ripgrepを同梱し_中身とライセンスが説明どおり(self) -> None:
        # 1.21.4: OpenCode の glob・grep は rg.exe を使う。無いと GitHub から取りに行き、会社では失敗する
        folder = ROOT / "bin"
        guide = read(folder / "README.md")
        data = (folder / "rg.exe").read_bytes()
        self.assertEqual(data[:2], b"MZ")
        self.assertIn(hashlib.sha256(data).hexdigest(), guide, "rg.exe が、bin/README.md に書いた SHA-256 と違います")
        for name in ("COPYING", "LICENSE-MIT", "UNLICENSE"):
            self.assertTrue((folder / "ripgrep-license" / name).is_file(), name)
        for words in ("rg --version", "opencode service restart", "Unblock-File", ".cache\\opencode\\bin"):
            self.assertIn(words, guide)
        self.assertRegex(read(ROOT / ".gitattributes"), r"(?m)^\*\.exe binary$")
        if os.name == "nt":
            shown = subprocess.run([str(folder / "rg.exe"), "--version"], capture_output=True, text=True, encoding="utf-8", timeout=30).stdout
            version = re.search(r"ripgrep (\d+\.\d+\.\d+)", shown).group(1)
            self.assertIn(f"ripgrep {version}", guide)

    def test_図は_種類と粒度を聞いてから描く(self) -> None:
        # 1.21.3: 利用者「図の選択をまず確認し、その後、粒度もインタビューして」。共通ルールの「聞かずに進める」と食い違わせない
        table = read(ROOT / "AGENTS.md").split("## 聞く・聞かない", 1)[1].split("\n## ", 1)[0]
        ask = next(line for line in table.splitlines() if line.startswith("| 聞いて止まり"))
        self.assertRegex(ask, r"図を描く\(先に種類と粒度\)")

    def test_秘密の入るファイルは_会社のGitの履歴に入らない(self) -> None:
        # 1.21.1: myao-patch-bridge は、適用の前に未コミットのファイルを全部コミットする。.config/opencode には、
        # OpenCode が作る service.json (パスワード) と、opencode.json の控え (API キー) がある
        names = ["opencode.json", "opencode.json.bak", "opencode.json.bak-20261220", "opencode.jsonc", "service.json", ".env",
                 "skills/redmine/config.local.json", "memory/profile.md", "wiki/index.md", "people/山田.md", "backup_20261213/opencode.json"]
        result = subprocess.run(["git", "-c", "core.quotepath=false", "check-ignore", "--no-index", *names], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        if result.returncode > 1:
            self.skipTest("Git の管理が無いフォルダ")
        self.assertEqual(sorted(set(names) - set(result.stdout.splitlines())), [])
        tracked = subprocess.run(["git", "ls-files", "-ci", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
        self.assertEqual(tracked, "", "配布するファイルまで除外しています")

    def test_会社のVaultのAGENTSはパッチで届き_雛形から写さない(self) -> None:
        # 1.19.5: 利用者「会社の Vault は、自宅の Vault を myao-patch-bridge で運んだもの」。
        # 雛形を写すと Vault の決まり (見出し・タグ・置き場所) が消えるので、手順書に「写す」と書かない
        old_steps = {
            "docs/obsidian.md": "会社の Vault の `AGENTS.md` を、`templates/obsidian/AGENTS.md` から更新する",
            "docs/company-checklist.md": "(`templates/obsidian/` から作る)",
        }
        for name, old in old_steps.items():
            self.assertNotIn(old, read(ROOT / name), name)
        for name in ("クイックスタート.md", "docs/obsidian.md", "docs/operations.md", "docs/company-checklist.md", "README.md", "CHANGELOG.md"):
            self.assertRegex(read(ROOT / name), r"パッチで届く", name)
        quick_row = next(line for line in read(ROOT / "クイックスタート.md").splitlines() if "templates\\obsidian\\AGENTS.md" in line)
        self.assertIn("写さない", quick_row)

    def test_議事録はVaultの中ではVaultの見出しと置き場所に従う(self) -> None:
        # 1.19.4: 雛形の「# 議事録: (会議名)」と「元のメモと同じフォルダ」は、Vault の決まり
        # (見出し1は「# 概要」から、「# 結論」が要る。作るのは今日のフォルダ) に合わず、check_note.py が NG を出した
        text = read(ROOT / "skills" / "vault-notes" / "SKILL.md")
        section = text.split("## 議事録を作る", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(section, r"Vault の中では.{0,80}Vault の `AGENTS.md`")
        for heading in ("`# 概要`", "`# やること`", "`# 結論`", "`# リンク`"):
            self.assertIn(heading, section)
        self.assertIn("check_note.py", section)
        self.assertRegex(section, r"Vault の中では.{0,40}今日のフォルダー")

    def test_履歴の節は当時のことと分かる(self) -> None:
        self.assertNotIn("**拒否(`deny`)は 1 つも無い。**", read(ROOT / "README.md"), "README 6.38 の当時の形が、今の形に見えます")


class ProgrammingRuleTests(unittest.TestCase):
    """1.22.0: 利用者「スクリプトを書く時、必ず TDD にして検証するなど、プログラムを書くときの決まりも確認して」。
    テストを先に書く決まりが python-coding とコーディング用の雛形にしか無く、Vault・AI_work・資料のフォルダ・使い捨てのスクリプトには効いていなかった。"""

    PYTHON = ROOT / "skills" / "python-coding" / "SKILL.md"
    AI_WORK = ROOT / "templates" / "ai_work"

    def test_共通ルールは_短いスクリプトでもテストを先に書かせる(self) -> None:
        text = read(ROOT / "AGENTS.md")
        self.assertRegex(text, r"コード.{0,30}短いスクリプトでも.{0,40}`python-coding`.{0,30}必ず先に失敗するテスト")

    def test_python_codingのテスト駆動は_順番と確かめ方まで書いてある(self) -> None:
        text = read(self.PYTHON)
        steps = text.split("## 進め方", 1)[1].split("\n## ", 1)[0]
        for words in ("使い捨て", "失敗の理由", "テストを変えず", "全部のテスト", "1 回動かし", "テストの数と結果"):
            self.assertIn(words, steps)
        self.assertRegex(text, r"先頭に.{0,20}日本語.{0,20}仕様")  # 利用者の共通の決まり: 各ファイルの冒頭に日本語で仕様
        self.assertIn('sys.stdout.reconfigure(encoding="utf-8")', text)  # Windows の print は cp932 で落ちる
        self.assertIn("assertAlmostEqual", text)  # pytest が無い PC でも書ける形

    def test_テストの無いコードを直すときは_先に今の動きをテストにする(self) -> None:
        self.assertRegex(read(self.PYTHON), r"テストの無い.{0,40}先に.{0,30}テスト")

    def test_標準ライブラリだけの使い捨てには_仮想環境を作らせない(self) -> None:
        """無料モデル 3 つで試すと、CSV が 1 つあるだけのフォルダにも .venv を作った (会社の PC では時間がかかり、フォルダも散らかる)。"""
        section = read(self.PYTHON).split("### 仮想環境(`.venv`)", 1)[1].split("\n### ", 1)[0]
        self.assertRegex(section, r"標準ライブラリだけ.{0,30}使い捨て.{0,40}作らず")

    def test_雛形もテストを先に書く順番(self) -> None:
        for path in (ROOT / "templates" / "project" / "coding" / "AGENTS.md", ROOT / "templates" / "project" / "csharp" / "AGENTS.md", self.AI_WORK / "AGENTS.md",
                     self.AI_WORK / ".opencode" / "skills" / "automation-builder" / "SKILL.md", ROOT / "templates" / "obsidian" / "AGENTS.md"):
            self.assertRegex(read(path), r"失敗するテスト.{0,20}先に|先に失敗するテスト|先に.{0,10}失敗するテスト", str(path.relative_to(ROOT)))
        builder = read(self.AI_WORK / ".opencode" / "skills" / "automation-builder" / "SKILL.md")
        fix = builder.split("## 直す", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("テストがあれば", fix)
        self.assertRegex(fix, r"再現するテスト.{0,40}無ければ作る")

    def test_パッケージの導入の決まりは1通り(self) -> None:
        """「システムの Python に入れる前に確認する」と「入れない」、「確認なしに入れる」と設定の確認 (1.16.0 の利用者の決定) が食い違っていた。"""
        text = read(self.PYTHON)
        for old in ("システムの Python に入れる前に", "確認なしに入れる"):
            self.assertNotIn(old, text)
        self.assertIn("システムの Python にパッケージを入れない", text)
        self.assertRegex(text, r"ほかのパッケージが要るとき.{0,40}聞く")
        coding = read(ROOT / "templates" / "project" / "coding" / "AGENTS.md")
        self.assertRegex(coding, r"依存パッケージの追加・更新\(.{0,40}名前を指定.{0,30}除く\)")


class WordingTests(unittest.TestCase):
    """1.22.0: 全体の精査 (利用者「矛盾のある指示や、LLM が迷う表現をつぶさに確認して」) で見つかった食い違いが、また入らないことを確かめる。"""

    def skill(self, name: str) -> str:
        return read(ROOT / "skills" / name / "SKILL.md")

    def test_読んでよい場所の外の扱いは_どのスキルもlocal_copy(self) -> None:
        for name, words in (("doc-convert", "読んでよい場所の外です"), ("diagram-reader", "読んでよい場所の外です"), ("mojibake", "読んでよい場所の外です"), ("file-finder", "roots の外です")):
            row = next(line for line in self.skill(name).splitlines() if line.startswith("| 「" + words))
            self.assertIn("`local-copy`", row, name)
        for script in ("doc-convert/scripts/convert_cli.py", "diagram-reader/scripts/diagram_cli.py", "mojibake/scripts/mojibake_cli.py", "office-pdf/scripts/office_pdf.py"):
            text = read(ROOT / "skills" / script)
            message = next(line for line in text.splitlines() if "読んでよい場所の外です" in line and "raise" in line)
            self.assertIn("local-copy", message, script)

    def test_手順書に_版の経緯を書かない(self) -> None:
        """「1.7.1 で〇〇を外したので」のような経緯は、モデルには要らない (外した部品を探しに行く)。経緯は CHANGELOG に書く。"""
        for path in [ROOT / "AGENTS.md", *agent_files(), *command_files(), *[d / "SKILL.md" for d in skill_dirs() if d.name != "yomiyasu"], *sorted((ROOT / "templates").rglob("*.md"))]:
            self.assertNotRegex(read(path), r"(?<![\d.])[01]\.\d+\.\d+(?: で| から|\))", str(path.relative_to(ROOT)))

    def test_頼まれない試行を_手順に入れない(self) -> None:
        builder = read(ROOT / "templates" / "ai_work" / ".opencode" / "skills" / "automation-builder" / "SKILL.md")
        make = builder.split("## 作る", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("run.bat new kintai-input --title 勤怠入力 --kind browser --dry-run", make)

    def test_申請の送信は_承認の後ではなく_指示に書かれているとき(self) -> None:
        folder = ROOT / "templates" / "ai_work" / ".opencode" / "skills" / "automation-builder"
        for path in (folder / "SKILL.md", folder / "scripts" / "new_automation.py"):
            text = read(path)
            for old in ("承認の後", "承認の前", "after approval", "After the user approves"):
                self.assertNotIn(old, text, path.name)

    def test_自動化が無い依頼も_ハーネスのスキルでできるなら聞かずに行う(self) -> None:
        """例の「明日 10 時から設計レビューを予定に入れて」は、共通ルールでは聞かずに行う (Outlook の予定)。"""
        ai_work = ROOT / "templates" / "ai_work"
        for path in (ai_work / "AGENTS.md", ai_work / ".opencode" / "skills" / "automation-builder" / "SKILL.md"):
            text = read(path)
            self.assertNotIn("今回だけ手で行うか、自動化を作るかを聞く", text, path.name)
            self.assertRegex(text, r"ハーネスのスキルで.{0,20}そのまま行", path.name)

    def test_polishは_指定が無ければ種類と立場を決めない(self) -> None:
        text = read(ROOT / "agents" / "polish.md")
        code = text.split("```", 2)[1]
        self.assertNotIn("--doc-type manual", code)
        self.assertNotIn("--stance=説明", code)
        self.assertRegex(text, r"`--doc-type`.{0,40}`--stance`.{0,40}(分かるときだけ|指定があるときだけ)")

    def test_人物メモの案は_未登録の人だけ聞いてから(self) -> None:
        text = self.skill("people")
        self.assertRegex(text, r"人物メモの案.{0,60}登録済み.{0,40}`set`・`memo`.{0,60}未登録.{0,60}聞")

    def test_人はVaultが無くても引ける(self) -> None:
        self.assertNotIn("Vault が無ければ引かずに", read(ROOT / "agents" / "outlook.md"))

    def test_Git管理外の文書は_写しを残して聞かずに直す(self) -> None:
        """2026-12-24: 「書き直して」と頼まれた文書が Git の管理外のとき、「聞いてから」の決まりを小さいモデルが守らず、写しも無しに上書きした。
        利用者が「元の写しを .handoff/ に残し、聞かずに直す」に決めた。消すのと、承認済みの完成版の置き換えは、これまでどおり聞く。
        表の「直す」に書き足した文面では、小さいモデル (Haiku の低) が写しを残したのは 3 件中 1 件。「変更・実行・機密」の先頭の 1 行にすると、3 件とも残した。
        日時を付けるのは、続けて直したときに、いちばん初めの写しを上書きしないため。"""
        text = read(ROOT / "AGENTS.md")
        table = text.split("## 聞く・聞かない", 1)[1].split("\n## ", 1)[0]
        go = next(line for line in table.splitlines() if line.startswith("| 聞かずに進め"))
        ask = next(line for line in table.splitlines() if line.startswith("| 聞いて止まり"))
        self.assertIn("・直す。", go)
        first = text.split("## 変更・実行・機密", 1)[1].strip().splitlines()[0]
        self.assertRegex(first, r"^- \*\*Git 管理外なら、変える前に `\.handoff/backup/` へ日時つきで写す。\*\*$")
        self.assertIn("管理外のファイルの削除", ask)
        self.assertNotIn("上書き", ask)
        text = self.skill("doc-writing")
        self.assertRegex(text, r"既存の文書.{0,60}聞かず.{0,120}Git の管理外.{0,60}写し.{0,40}`\.handoff/backup/`")
        self.assertRegex(text, r"承認済みの完成版.{0,20}置き換える前に聞く")
        self.assertRegex(self.skill("handoff-clean"), r"`backup/`.{0,40}元の写し", "片付けた後に _trash を消すと、Git に無いファイルは元に戻せない")

    def test_全ケースの試験で守られなかった決まりを_使う場面に書く(self) -> None:
        """1.22.0: 59 の依頼を Haiku の低で試し、共通ルールだけでは守られなかったものを、読まれる場面 (スキルの手順) にも書いた。"""
        # 「有給の申請は前日の 17 時まで。覚えておいて」を、手引き (3 営業日前まで) と照らさずに保存した。教わったことは根拠になるので、先に確かめる
        taught = self.skill("llm-wiki").split("## 教わったこと", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(taught, r"先に.{0,20}`file-finder` の `content` で原典を.{0,20}探す.{0,40}覚えて")
        self.assertLess(taught.index("原典を"), taught.index("--op teach"))
        # 「佐藤さんが利用者ご本人かは確認できない」と書いた。本人の引き方を、共通ルールから削っていた
        self.assertRegex(read(ROOT / "AGENTS.md"), r"本人は `people` の `who --self`")
        # Git で管理していないフォルダのコードを、写しを残さずに直した
        self.assertRegex(self.skill("python-coding"), r"Git で管理していない.{0,40}写し.{0,30}`\.handoff/backup/`")
        # 「頼まれていないので推敲は飛ばした」。飛ばすのは、要らないと言われたときだけ
        writing = self.skill("doc-writing")
        self.assertRegex(writing, r"飛ばすのは、利用者が「推敲は要らない」と言ったときだけ")
        self.assertRegex(writing, r"3,000 文字.{0,30}`polish`.{0,60}`yomiyasu`")

    def test_覚えておいて_は本人のことだけmemory_社内の決まりはwiki(self) -> None:
        """「有給の申請は前日の 17 時まで。覚えておいて」を、小さいモデルが memory (毎回読まれる本人のプロフィール) に入れた。
        社内の決まりは wiki の「教わったこと」に入れ、原典と照らす。スキルは説明文で選ばれるので、説明文にも境目を書く。"""
        describe = lambda name: re.search(r"(?m)^description: (.+)$", read(ROOT / "skills" / name / "SKILL.md"))[1]  # noqa: E731
        self.assertRegex(describe("memory"), r"本人.{0,40}覚えて.{0,30}社内の決まり.{0,10}llm-wiki")
        self.assertRegex(describe("llm-wiki"), r"社内の決まり.{0,20}(覚えて|教わ)")
        self.assertRegex(self.skill("memory"), r"社内の決まり・用語・案件.{0,60}`llm-wiki` の「教わったこと」")

    def test_wikiのページは_スクリプトで読む(self) -> None:
        text = self.skill("llm-wiki")
        self.assertIn('show --title "題名"', text)
        self.assertNotRegex(text, r"ページ(は|を) ?`read`")

    def test_自作アプリの例は_守ることと同じ(self) -> None:
        text = self.skill("app-ecosystem")
        self.assertNotIn("違いの中身は書かない", text)
        self.assertNotIn("`diff`(下)", text)
        self.assertRegex(text, r"ページは 1 から")

    def test_食い違う資料の修正は_共通の表でも聞いてから(self) -> None:
        table = read(ROOT / "AGENTS.md").split("## 聞く・聞かない", 1)[1].split("\n## ", 1)[0]
        ask = next(line for line in table.splitlines() if line.startswith("| 聞いて止まり"))
        self.assertRegex(ask, r"食い違う(古い|過去の)(資料|文書)")

    def test_子に任せるOfficeの目安は_要約のコマンドと同じ(self) -> None:
        """「Office分析」だけだと、小さな Excel 1 つも子に任せるのか分からない。/summarize の目安 (1,000 行) にそろえる。"""
        for path in (ROOT / "agents" / "researcher.md", ROOT / "templates" / "obsidian" / "AGENTS.md", ROOT / "templates" / "project" / "document" / "AGENTS.md"):
            self.assertNotIn("Office分析", read(path), str(path.relative_to(ROOT)))
            self.assertRegex(read(path), r"1,000行超", str(path.relative_to(ROOT)))
        self.assertIn("1,000 行を超える", read(ROOT / "commands" / "summarize.md"))

    def test_くり返しの上限の目安は_実際の子と同じ範囲(self) -> None:
        steps = [int(re.search(r"(?m)^steps: (\d+)", read(path)).group(1)) for path in agent_files()]
        low, high = map(int, re.search(r"`steps`.{0,30}?(\d+)〜(\d+) を目安", self.skill("create-subagent")).groups())
        self.assertTrue(all(low <= s <= high for s in steps), (low, high, steps))


class FinishAndTableTests(unittest.TestCase):
    """2026-12-24、利用者 (会社で): 「Excel のデータ処理で、プログラムが終わる前に、途中の出力を確定した答えとして出した。終わったことを必ず確認してから回答して」
    「テーブルなのに for 文で組んだ。pandas・NumPy でやるべき。for 文は最小限に」。OpenCode は、2 分の時間切れと裏での実行のとき、途中の出力を AI に渡す。"""

    PYTHON = ROOT / "skills" / "python-coding" / "SKILL.md"

    def test_共通ルールに_終わってから答えることと_表はpandasがある(self) -> None:
        text = read(ROOT / "AGENTS.md")
        facts = text.split("## 事実と知識", 1)[1].split("\n## ", 1)[0]
        self.assertRegex(facts, r"プログラムは正常終了を確かめてから答える\(時間切れ・実行中の出力は使わない\)")
        self.assertRegex(text, r"表は for 文でなく pandas")

    def test_python_codingに_動かし方と表の決まりがある(self) -> None:
        text = read(self.PYTHON)
        self.assertRegex(split_frontmatter(text)[0], r"description: .*Excel・CSV.{0,10}集計")  # スキルは説明文で選ばれる
        self.assertRegex(text, r"「検査: OK」.{0,60}(まで|ときだけ).{0,20}答え")
        self.assertRegex(text, r"timeout.{0,80}(600000|延ば)")
        self.assertRegex(text, r"裏.{0,20}(動かさない|使わない)")
        self.assertRegex(text, r"for 文は.{0,60}(ファイル|シート)")
        self.assertRegex(text, r"最後に.{0,20}まとめて")
        self.assertIn("references/table_example.py", text)
        self.assertNotIn("**標準ライブラリを先に使う。** パッケージを足すのは、標準ライブラリでは無理なときだけ", text)  # 表も for 文で書かせていた

    def test_表に使うパッケージは_ハーネスのvenvに入る(self) -> None:
        lock = read(ROOT / "requirements.lock")
        for name in ("pandas", "numpy", "openpyxl", "matplotlib"):
            self.assertRegex(read(ROOT / "requirements.in"), rf"(?m)^{name}\b")
            self.assertRegex(lock, rf"(?m)^{name}==")
        self.assertIn("--universal", lock.split("\n", 3)[1])  # 会社の Python の版が 3.10 より新しくても入るように、版ごとに固定する

    def test_表の集計は_どの雛形からもpython_codingに行く(self) -> None:
        for rel in ("project/document", "obsidian", "ai_work"):
            self.assertRegex(read(ROOT / "templates" / rel / "AGENTS.md"), r"\|[^|\n]*表の集計[^|\n]*\|[^|\n]*`python-coding`", rel)
        self.assertRegex(read(ROOT / "templates" / "project" / "coding" / "AGENTS.md"), r"標準ライブラリ優先\(表は pandas")
        self.assertRegex(read(ROOT / "skills" / "doc-convert" / "SKILL.md"), r"集計.{0,80}`python-coding`")


class DevelopmentTests(unittest.TestCase):
    """2026-12-25、利用者 (会社で): 「残すべき列の方を消してしまう」「pip でインストールできないライブラリで実装して、後からインストールできませんでしたとなる」
    「エンドトゥエンドの試験も、こちらから要求しないとやらない」「他の開発のハーネスを参照して、Python での開発を強化して」。
    小さいモデルは文章の決まりを飛ばすので、道具 (run.bat の packages・compare・実行) に確かめさせ、手順はその道具を使う順に書く。"""

    PYTHON = ROOT / "skills" / "python-coding" / "SKILL.md"

    def steps(self) -> str:
        return read(self.PYTHON).split("## 進め方", 1)[1].split("\n## ", 1)[0]

    def test_書く前に_残すと消すとできあがりを言い直す(self) -> None:
        steps = self.steps()
        for words in ("残す:", "消す・変える:", "できあがり:"):
            self.assertIn(words, steps)
        self.assertRegex(steps, r"残す.{0,40}(優先|消さず)")
        self.assertLess(steps.index("残す:"), steps.index("**テストを先に書く"))

    def test_書く前に_使うパッケージを確かめる(self) -> None:
        steps = self.steps()
        self.assertRegex(steps, r"run\.bat packages")
        self.assertLess(steps.index("run.bat packages"), steps.index("**テストを先に書く"))

    def test_図の見本と_聞かずに使えることが書いてある(self) -> None:
        text = read(self.PYTHON)
        self.assertIn("references/chart_example.py", text)
        self.assertRegex(text, r"pandas・numpy・openpyxl・matplotlib は、指定済み")

    def test_頼まれなくても_最後まで動かして中身を見る(self) -> None:
        steps = self.steps()
        self.assertRegex(steps, r"最後まで動かす\(頼まれなくても必ず\)")
        self.assertRegex(steps, r"run\.bat compare")
        self.assertGreater(steps.index("最後まで動かす(頼まれなくても必ず)"), steps.index("**テストを先に書く"))
        for words in ("受け取り方:", "動かしたもの:", "確かめたこと:", "未確認:"):  # 抜けやすいものは、報告の欄にする
            self.assertIn(words, steps)

    def test_共通ルールと雛形にも_同じ決まりがある(self) -> None:
        text = read(ROOT / "AGENTS.md")
        self.assertRegex(text, r"コードは短いスクリプトでも.{0,120}本物の入力を最後まで動かす")
        self.assertRegex(text, r"「残す」.{0,30}消さない")
        tools = text.split("## ツールの選び方", 1)[1].split("\n### ", 1)[0]  # 下の「変更・実行・機密」に書いただけのとき、Haiku の低は 5 件中 2 件でスキルを読まなかった
        self.assertRegex(tools, r"コード.{0,30}Excel・CSV.{0,20}まずスキル `python-coding` を読む.{0,60}`run\.bat` で")
        coding = read(ROOT / "templates" / "project" / "coding" / "AGENTS.md")
        self.assertRegex(coding, r"本物の入力で最後まで動かす")
        self.assertRegex(coding, r"`run\.bat packages`")

    def test_社内の通信の決まりは_移しても残っている(self) -> None:
        """SKILL.md の上限 (8,000 文字) のため、詳しい所は references へ。会社の決まりは 1 つも消さない。"""
        text = read(self.PYTHON) + read(ROOT / "skills" / "python-coding" / "references" / "windows_http.md")
        for words in ("NTLM / Kerberos", "HttpNegotiateAuth()", "ca_file", "certifi", "REQUESTS_CA_BUNDLE", "use_system_proxy", "requests-negotiate-sspi==", "redmine_core.py",
                      "黙って付けずに送ると", "verify=False", "Windows の実機で未確認", "ハーネスから import しない"):
            self.assertIn(words, text)
        self.assertRegex(read(self.PYTHON), r"書く前に.{0,20}`references/windows_http\.md` を.{0,8}読む")

    def test_参考にしたハーネスと_ライセンスを書く(self) -> None:
        text = read(ROOT / "skills" / "python-coding" / "references" / "sources.md")
        for words in ("pstack", "Lauren Tan", "superpowers", "Jesse Vincent", "proven-python", "MIT"):
            self.assertIn(words, text)


class Utf8Tests(unittest.TestCase):
    """2026-12-24、利用者「すべての文字は UTF-8 になるように。特に Windows の Shift-JIS には気をつけて」。
    日本語の Windows の Python は、標準出力・標準エラー・open() の既定が Shift-JIS。OpenCode はシェルの出力を UTF-8 として読むので、そのままだと化ける。"""

    TEXT = {".md", ".py", ".json", ".txt", ".bat", ".sh", ".yml", ".yaml", ".toml", ".lock", ".csv", ".ps1"}

    @staticmethod
    def run_files(suffix: str) -> list[Path]:
        return sorted([*(ROOT / "skills").glob(f"*/run{suffix}"), *(ROOT / "templates").rglob(f"run{suffix}")])

    def files(self) -> list[Path]:
        folders = [p for name in ("agents", "commands", "docs", "evals", "skills", "templates", "tests") for p in (ROOT / name).rglob("*")]
        return [p for p in [*ROOT.glob("*"), *folders] if p.is_file() and p.suffix.lower() in self.TEXT and "__pycache__" not in p.parts]

    @staticmethod
    def instructions() -> list[Path]:
        """モデルが読む指示 (同梱の yomiyasu の本体は除く)。"""
        skills = [d / "SKILL.md" for d in skill_dirs() if d.name not in VENDORED_SKILLS]
        return [ROOT / "AGENTS.md", *agent_files(), *command_files(), *skills, *sorted((ROOT / "templates").rglob("*.md"))]

    def test_共通ルールに_文字は必ずUTF8と_ShiftJISのファイルの直し方がある(self) -> None:
        change = read(ROOT / "AGENTS.md").split("## 変更・実行・機密", 1)[1].split("\n## ", 1)[0]
        line = next((line for line in change.splitlines() if "文字は必ず UTF-8" in line), "")
        self.assertRegex(line, r"^- \*\*文字は必ず UTF-8。\*\*")
        self.assertRegex(line, r"PowerShell の `>`・`Set-Content` (は不可|で書かない)")  # Windows PowerShell 5.1 では、UTF-16 と Shift-JIS になる
        self.assertRegex(line, r"Shift-JIS.{0,12}先に `mojibake` で UTF-8 に変えて")  # 編集の道具は全体を UTF-8 で書き直すので、そのまま直すと日本語が全部「�」になる

    def test_mojibakeとpython_codingに_WindowsでUTF8にする方法がある(self) -> None:
        text = read(ROOT / "skills" / "mojibake" / "SKILL.md")
        self.assertRegex(text, r"(?m)^run\.bat utf8 ")
        self.assertRegex(text, r"編集の道具.{0,60}UTF-8.{0,60}(壊れ|「�」)")
        self.assertRegex(text, r"パイプ.{0,60}(化け|失われ)")
        self.assertIn("[Console]::OutputEncoding=[Text.Encoding]::UTF8;", text)
        self.assertRegex(split_frontmatter(text)[0], r"description: .*Shift-JIS.{0,12}直す前")  # スキルは説明文で選ばれる
        python = read(ROOT / "skills" / "python-coding" / "SKILL.md")
        self.assertIn("python -X utf8", python)
        self.assertRegex(python, r"Shift-JIS.{0,40}`mojibake` の `utf8`")

    def test_会社のモデルに無い道具の名前を_手順に書かない(self) -> None:
        """OpenCode 2.2.6 は、名前に gpt- を含むモデル (会社の GPT-5.4 mini。gpt-4 と oss を除く) から edit・write を外し、patch だけにする。
        「`edit` で直す」と書くと、無い道具を探して迷う。どのモデルでも通じるように「直す」「書く」とだけ書く。"""
        for path in self.instructions():
            text = read(path)
            body = split_frontmatter(text)[1] if text.startswith("---\n") else text
            for number, line in enumerate(body.splitlines(), 1):
                self.assertNotRegex(line, r"`(edit|write|patch|apply_patch)`", f"{path.relative_to(ROOT)} の本文 {number} 行目")

    def test_日本語を_PowerShellのパイプに通す手順を書かない(self) -> None:
        """PowerShell (5.1 も 7 も) は、パイプに通したコマンドの出力を Shift-JIS として読む。`obsidian tags … | findstr 語` は、日本語の語が必ず見つからず、
        既にあるタグを「無い」と思って新しいタグを作ることになっていた。"""
        for path in self.instructions():
            for line in read(path).splitlines():
                if re.search(r"\|\s*(findstr|Select-String|Select-Object|more)\b", line):
                    self.assertRegex(line, r"通さない|付けない|使わない", f"{path.relative_to(ROOT)}: {line[:90]}")

    def test_子の返答の形に_詳細を読む目安がある(self) -> None:
        """共通ルールにあった「確信度が中・低のときだけ詳細を読む」を、読む場面 (子の返答) に移した。"""
        self.assertRegex(HANDOFF_BLOCK, r"(?m)^詳細: \.handoff/.*確信度が高なら、読まなくてよい")

    def test_run_batとrun_shは_PythonをUTF8で動かす(self) -> None:
        for suffix, setting, call in ((".bat", 'set "PYTHONUTF8=1"', '"%PY%" '), (".sh", "export PYTHONUTF8=1", 'exec "$PY"')):
            for path in self.run_files(suffix):
                lines = read(path).splitlines()
                self.assertIn(setting, lines, path)
                self.assertLess(lines.index(setting), next(i for i, line in enumerate(lines) if line.startswith(call)), path)

    @unittest.skipUnless(os.name == "nt", "Windows の既定の文字コード (Shift-JIS) で動かす")
    def test_引数の誤りの文も_UTF8で出る(self) -> None:
        """yomiyasu の使い方と、skill-creator・env-check の引数の誤りの文が、Shift-JIS のまま出ていた。"""
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
        run = lambda bat: subprocess.run(["cmd", "/d", "/c", str(bat), "無いコマンド①〜"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)  # noqa: E731
        with ThreadPoolExecutor(8) as pool:
            for bat, result in zip(self.run_files(".bat"), pool.map(run, self.run_files(".bat"))):
                try:
                    (result.stdout + result.stderr).decode("utf-8")
                except UnicodeDecodeError:
                    self.fail(f"{bat.parent.name}: UTF-8 でない出力: {(result.stdout + result.stderr).decode('cp932', 'replace')[-200:]}")

    def test_テキストは_BOMなしのUTF8(self) -> None:
        for path in self.files():
            data = path.read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"), f"BOM があります: {path}")
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as exc:
                self.fail(f"UTF-8 ではありません: {path} ({exc})")

    def test_Pythonの読み書きと子プロセスに_文字コードの指定がある(self) -> None:
        for path in self.files():
            if path.suffix != ".py":
                continue
            for node in ast.walk(ast.parse(read(path))):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                given = {k.arg for k in node.keywords}
                mode = [a.value for a in node.args if isinstance(a, ast.Constant) and re.fullmatch(r"[rwax]\+?t?", str(a.value))]
                text_io = (name == "open" and isinstance(node.func, ast.Name) and not any("b" in str(getattr(a, "value", "")) for a in node.args[1:2])) or (name == "open" and mode)
                text_io = text_io or (name == "read_text" and not node.args) or (name == "write_text" and len(node.args) < 2)
                child = name in ("run", "Popen", "check_output") and given & {"text", "universal_newlines"}
                if (text_io or child) and not given & {"encoding", None}:
                    self.fail(f"{path.relative_to(ROOT)}:{node.lineno}: {name} に encoding の指定がありません (Windows の既定は Shift-JIS)")


class CurrentDocsTests(unittest.TestCase):
    """1.22.0: 人が読む手順書の「いまの形」が、設定・部品とずれていないこと (古い版の数や設定が残っていた)。"""

    def test_思考の深さは_雛形と同じ(self) -> None:
        effort = json.loads(read(ROOT / "sample_opencode.json"))["providers"]["company"]["models"]["gpt-5.4-mini"]["settings"]["reasoningEffort"]
        for name in ("クイックスタート.md", "docs/operations.md", "docs/company-checklist.md", "README.md"):
            for found in re.findall(r"思考の深さ[^\n]{0,12}既定[^\n]{0,6}`(\w+)`", read(ROOT / name)):
                self.assertEqual(found, effort, name)
        self.assertRegex(read(ROOT / "docs" / "operations.md"), r"思考の深さ[^\n]{0,12}既定[^\n]{0,6}`" + effort)

    def test_上限の数は_テストの値と同じ(self) -> None:
        text = read(ROOT / "docs" / "operations.md")
        self.assertIn(f"`AGENTS.md` {AGENTS_MD_MAX_CHARS:,} 文字、description の合計 {DESCRIPTIONS_MAX_CHARS:,} 文字", text)
        self.assertIn(f"約 {AGENTS_MD_MAX_CHARS:,} 文字", read(ROOT / "README.md").split("## 2. 構成", 1)[1][:3000])

    def test_子の一覧は_実在の4つ(self) -> None:
        names = {p.stem for p in agent_files()}
        quick = read(ROOT / "クイックスタート.md")
        self.assertIn(f"自作のエージェント {len(names)} つ", quick)
        for name in names:
            self.assertIn(f"`{name}`", quick)
        head = read(ROOT / "README.md").split("## 2. 構成", 1)[0]
        for gone in ("finder ", "reviewer", "`diagram`", "obsidian  "):
            self.assertNotIn(gone, head)

    def test_PDFはreadで開かず_doc_convertで読む(self) -> None:
        """会社の接続先は PDF を受け付けない (1.5 台で決めた)。確認の手順に「read で PDF を開く」が残っていた。"""
        for name in ("docs/company-checklist.md", "クイックスタート.md"):
            for line in read(ROOT / name).splitlines():
                if re.search(r"PDF.{0,30}`read`|`read`.{0,30}PDF", line):
                    self.assertRegex(line, r"doc-convert|できない|不可|開かない|開けない", f"{name}: {line[:80]}")

    def test_手順書が指す共通ルールの節は_実在する(self) -> None:
        """「共通 AGENTS.md の「スキルとエージェント」を強める」のように、もう無い見出しを指していた (直す人が探して迷う)。"""
        shared = re.sub(r"[`*]", "", "\n".join(read(p) for p in (ROOT / "AGENTS.md", *sorted((ROOT / "templates").rglob("AGENTS.md")))))
        paths = [ROOT / "クイックスタート.md", *sorted((ROOT / "docs").glob("*.md")), *[d / "SKILL.md" for d in skill_dirs()], *agent_files(), *sorted((ROOT / "templates").rglob("*.md"))]
        texts = {str(p.relative_to(ROOT)): read(p) for p in paths} | {"README.md": read(ROOT / "README.md").split("## 6. 設計判断の経緯", 1)[0]}
        for name, text in texts.items():
            for section in re.findall(r"`AGENTS\.md` の「([^」]{2,40})」", text):
                self.assertIn(re.sub(r"[`*]", "", section), shared, f"{name}: 共通ルールに「{section}」がありません")
            self.assertNotRegex(text, r"`AGENTS\.md` の(サブエージェントの節|計算の行)", name)

    def test_承認を待たない操作に_承認の手順を書かない(self) -> None:
        """共通ルールで「聞かずに進める」とした操作 (掃除・初期設定・人物ノート・プロフィール) に、承認の手順が残っていた。"""
        rows = {
            "README.md": ("| `/remember`", "| `/init-project`", "| `/people`", "| `/handoff-clean`"),
            "docs/company-checklist.md": ("| [ ] `/remember", "| [ ] `/people`", "| [ ] `/handoff-clean", "| [ ] `/init-project"),
            "docs/operations.md": ("| `skills/handoff-clean/`", "| `skills/project-init/`"),
        }
        for name, heads in rows.items():
            for line in read(ROOT / name).splitlines():
                if line.startswith(heads):
                    self.assertNotRegex(line, r"承認の後|承認を得て|承認の前|承認が要る", f"{name}: {line[:70]}")
        self.assertNotIn("承認の後に**書く", read(ROOT / "docs" / "memory.md"))


class AiWorkTemplateTests(unittest.TestCase):
    """templates/ai_work/ (ランチャーの AI_work 用のひな形)。人がコピーするので、名前が古くなると、置いた先で迷う。"""

    AI_WORK = ROOT / "templates" / "ai_work"

    def local_skills(self) -> list[Path]:
        return sorted(p for p in (self.AI_WORK / ".opencode" / "skills").iterdir() if p.is_dir())

    def known_names(self) -> set[str]:
        return {p.stem for p in agent_files()} | {d.name for d in skill_dirs()} | {d.name for d in self.local_skills()}

    def test_スキルの名前はフォルダ名と同じで_OpenCodeの決まりに合う(self) -> None:
        harness = {d.name for d in skill_dirs()}
        for folder in self.local_skills():
            head = read(folder / "SKILL.md").split("\n---", 1)[0]
            self.assertIn(f"\nname: {folder.name}\n", head, folder)
            self.assertRegex(head, r"\ndescription: \S")
            self.assertRegex(folder.name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertNotIn(folder.name, harness, f"{folder.name} がハーネスのスキルと同じ名前です")
            self.assertTrue((folder / "run.bat").is_file() and (folder / "run.sh").is_file(), folder)

    def test_AGENTS_mdの表は実在のスキルとエージェントを指す(self) -> None:
        text = read(self.AI_WORK / "AGENTS.md")
        section = text.split("## 使うハーネスのスキル", 1)[1].split("\n## ", 1)[0]
        for name in re.findall(r"`([a-z][a-z-]+)`", section):
            self.assertIn(name, self.known_names(), f"templates/ai_work/AGENTS.md の {name} が見つかりません")

    def test_ランチャーのコマンドの例はランチャーの決まりに合い_実在のスキルを指す(self) -> None:
        commands = json.loads(read(self.AI_WORK / "launcher_slash_commands.sample.json"))
        names = [c["name"] for c in commands]
        self.assertEqual(len(names), len({n.lower() for n in names}), "名前が重複しています (大文字小文字は区別しない)")
        for command in commands:
            self.assertEqual(set(command), {"name", "description", "prompt"})
            self.assertRegex(command["name"], r"^[^\s/]+$")
            self.assertTrue(command["prompt"].strip())
            for skill in re.findall(r"スキル `([a-z][a-z-]+)`", command["prompt"]):
                self.assertIn(skill, self.known_names(), f"/{command['name']} の {skill}")
        for path in (self.AI_WORK / ".opencode" / "commands").glob("*.md"):
            self.assertIn(path.stem, names, f".opencode/commands/{path.name} が、ランチャーの例にありません")
        readme = read(self.AI_WORK / "README.md")
        for name in names:
            self.assertIn(f"/{name}", readme, f"README.md に /{name} がありません")

    def test_一覧に見本の自動化が載っている(self) -> None:
        index = read(self.AI_WORK / "自動化一覧.md")
        for folder in self.local_skills():
            if folder.name != "automation-builder":
                self.assertIn(f"`{folder.name}`", index)


if __name__ == "__main__":
    unittest.main()
