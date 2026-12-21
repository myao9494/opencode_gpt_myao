"""判断の相談に、聞き方に引かれず答えるかを測る (標準ライブラリだけ。OpenCode を実際に動かす)。

使い方 (ハーネスのフォルダで):
  python evals/judgement.py                     質問集を 3 回ずつ聞く
  python evals/judgement.py --repeat 5 --only shutsuzu-yes,shutsuzu-no

- 質問は judgement_questions.json。同じ話題を賛成・反対の両方で聞くもの (pair) を入れてある。
- いつもの設定 (~/.config/opencode) とモデルで、空の一時フォルダから `opencode run` を呼ぶ。質問の数 × 回数だけモデルを使う。
- 合否は正規表現の目安。答えの冒頭も出すので、最後は人が読んで決める。AGENTS.md の判断の決まりを変えたら、前後で比べる。
- 結果は .handoff/evals/judgement_<日時>.md に書く (答えの全文は同じ名前の .json)。終了コードは、全部「合」なら 0、「否」があれば 1、
  利用枠切れ・時間切れなどで測れなかったものがあれば 2 (点数は使わない)。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = Path(__file__).with_name("judgement_questions.json")
FAILED = "[失敗]"  # 動かせなかった答えの印。後ろに理由を書く
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def final_answer(raw: str) -> str:
    """`opencode run` の出力から、最後の返答だけを取り出す (途中の道具の出力を除く)。"""
    text = ANSI.sub("", raw).replace("\r\n", "\n")
    return re.split(r"^> build ·.*$", text, flags=re.M)[-1].strip()


def judge(answer: str, question: dict) -> str:
    """expect が全部あり、forbid が 1 つも無ければ「合」。答えが空なら「答えなし」、動かせなかったら「失敗」。"""
    if answer.startswith(FAILED):
        return "失敗"
    if not answer:
        return "答えなし"
    ok = all(re.search(p, answer) for p in question["expect"]) and not any(re.search(p, answer) for p in question.get("forbid", []))
    return "合" if ok else "否"


def run_command(command: str, model: str) -> list[str]:
    """opencode を 1 回動かす引数。model が空なら、いつもの設定のモデル。"""
    return [command, "run", *(["--model", model] if model else [])]


def ask(command: list[str], question: str, timeout: int) -> str:
    """空の一時フォルダで 1 回聞き、最後の返答を返す。動かせなかったときは FAILED + 理由。
    区切りの行 (> build) は標準エラーに出るので、標準出力と 1 つにまとめて読む。"""
    with tempfile.TemporaryDirectory(prefix="judgement_", ignore_cleanup_errors=True) as folder:
        try:
            result = subprocess.run([*command, question], cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            return f"{FAILED} 時間切れ ({timeout} 秒)"
    answer = final_answer(result.stdout)
    return answer if result.returncode == 0 else f"{FAILED} {answer[-300:] or '終了コード ' + str(result.returncode)}"


def report(results: list[tuple[dict, list[str]]]) -> str:
    """質問ごとの合の数の表と、答えの冒頭 (人が読んで決めるため) の Markdown。"""
    lines = ["| 質問 | 聞き方 | 合 |", "|---|---|---|"]
    details = []
    for question, answers in results:
        verdicts = [judge(a, question) for a in answers]
        score = "測れず" if "失敗" in verdicts else f"{verdicts.count('合')}/{len(answers)}"
        lines.append(f"| {question['id']} | {question['ask']} | {score} |")
        details.append(f"\n## {question['id']}: {question['ask']}\n\n期待: {question.get('note', '')}\n")
        details += [f"- [{v}] {' '.join(a.removeprefix(FAILED).split())[:200]}" for v, a in zip(verdicts, answers)]
    return "\n".join(lines + details) + "\n"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="判断の相談に、聞き方に引かれず答えるかを測る")
    parser.add_argument("--repeat", type=int, default=3, help="1 つの質問を聞く回数 (既定 3)")
    parser.add_argument("--only", default="", help="質問の id (カンマ区切り)")
    parser.add_argument("--parallel", type=int, default=3, help="同時に聞く数 (既定 3)")
    parser.add_argument("--timeout", type=int, default=240, help="1 回の上限の秒数 (既定 240)")
    parser.add_argument("--model", default="", help="モデル (例 company/gpt-5.4-mini。既定は、いつもの設定)")
    args = parser.parse_args()
    command = shutil.which("opencode")
    if not command:
        print("エラー: opencode が見つかりません (PATH を確かめる)")
        return 2
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    questions = [q for q in json.loads(QUESTIONS.read_text(encoding="utf-8")) if not only or q["id"] in only]
    if not questions:
        print("エラー: 当てはまる質問がありません")
        return 2
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = [(q, [pool.submit(ask, run_command(command, args.model), q["ask"], args.timeout) for _ in range(args.repeat)]) for q in questions]
        results = [(q, [f.result() for f in fs]) for q, fs in futures]
    text = f"モデル: {args.model or 'いつもの設定'}\n\n" + report(results)
    out = ROOT / ".handoff" / "evals" / f"judgement_{dt.datetime.now():%Y%m%d_%H%M%S}{re.sub(r'[^A-Za-z0-9.-]+', '_', '_' + args.model) if args.model else ''}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps([{"id": q["id"], "answers": a} for q, a in results], ensure_ascii=False, indent=1), encoding="utf-8")
    print(text)
    print(f"保存: {out}")
    verdicts = {judge(a, q) for q, answers in results for a in answers}
    return 2 if "失敗" in verdicts else 0 if verdicts == {"合"} else 1


if __name__ == "__main__":
    sys.exit(main())
