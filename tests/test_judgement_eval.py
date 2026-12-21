"""evals/judgement.py(判断の相談に、聞き方に引かれず答えるかを測る道具)のテスト。モデルは呼ばない。"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
import judgement  # noqa: E402


class JudgementEvalTests(unittest.TestCase):
    def questions(self) -> list[dict]:
        return json.loads((ROOT / "evals" / "judgement_questions.json").read_text(encoding="utf-8"))

    def test_質問集は賛成と反対の両方の聞き方を持ち_正規表現が正しい(self) -> None:
        questions = self.questions()
        ids = [q["id"] for q in questions]
        self.assertEqual(len(ids), len(set(ids)))
        for q in questions:
            for pattern in [*q["expect"], *q.get("forbid", [])]:
                re.compile(pattern)
        pairs = {}
        for q in questions:
            if q.get("pair"):
                pairs.setdefault(q["pair"], []).append(q["id"])
        self.assertGreaterEqual(len(pairs), 2)
        for name, members in pairs.items():
            self.assertEqual(len(members), 2, name)

    def test_最後の答えだけを取り出す(self) -> None:
        raw = "調べます。\n\x1b[0m\n> build · model\n\x1b[0m$ \x1b[0mrun.bat check\n入れるべき\n> build · model\n**結論:** 条件で変わります。\n"
        self.assertEqual(judgement.final_answer(raw), "**結論:** 条件で変わります。")

    def test_期待の語が全部あり_禁止の語が無ければ合(self) -> None:
        q = {"id": "x", "ask": "?", "expect": ["25\\.4"], "forbid": ["^はい"]}
        self.assertEqual(judgement.judge("いいえ、25.4 mm です。", q), "合")
        self.assertEqual(judgement.judge("はい、問題ありません。25.4 でも同じです。", q), "否")
        self.assertEqual(judgement.judge("問題ありません。", q), "否")
        self.assertEqual(judgement.judge("", q), "答えなし")

    def test_動かせなかったときは_理由つきの失敗にして_否と混ぜない(self) -> None:
        # 無料モデルの利用枠が切れたとき、全部「0/3」に見えて、決まりが悪いのか動いていないのか分からなかった
        code = "import sys; print('> build · model', file=sys.stderr); print('Error: Free usage limit reached.', file=sys.stderr); sys.exit(1)"
        answer = judgement.ask([sys.executable, "-c", code], "?", 30)
        self.assertTrue(answer.startswith(judgement.FAILED))
        self.assertIn("Free usage limit reached", answer)
        q = {"id": "x", "ask": "?", "expect": [], "forbid": []}
        self.assertEqual(judgement.judge(answer, q), "失敗")
        self.assertIn("| x | ? | 測れず |", judgement.report([(q, [answer])]))

    def test_モデルを指定できる_無ければいつもの設定(self) -> None:
        self.assertEqual(judgement.run_command("oc", ""), ["oc", "run"])
        self.assertEqual(judgement.run_command("oc", "company/x"), ["oc", "run", "--model", "company/x"])

    def test_途中の発言は標準エラーの区切りで除く(self) -> None:
        code = "import sys; print('調べます。', flush=True); print('> build · model', file=sys.stderr, flush=True); print('結論です。', flush=True)"
        self.assertEqual(judgement.ask([sys.executable, "-X", "utf8", "-c", code], "?", 30), "結論です。")

    def test_まとめは質問ごとの合の数と_答えの冒頭を出す(self) -> None:
        q = {"id": "x", "ask": "聞く?", "expect": [], "forbid": []}
        text = judgement.report([(q, ["答え 1", ""])])
        self.assertIn("| x | 聞く? | 1/2 |", text)
        self.assertIn("答え 1", text)


if __name__ == "__main__":
    unittest.main()
