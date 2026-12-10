# 期待する動き(evals/evals.json)の書き方

実装の前に書く(テスト駆動)。`check`・`test` が形を点検し、`trial` が `opencode run` で実際に送って確かめる。

## 形

```json
{
  "skill_name": "cost-report",
  "scope": "local",
  "triggers": {
    "should": [
      "見積_2026年12月.csv の費用をまとめて",
      "先月の交通費と宿泊費の合計を出して",
      "費用の集計表を、部ごとに作って"
    ],
    "should_not": [
      {"prompt": "見積.xlsx を Markdown にして", "instead": "doc-convert"},
      {"prompt": "この表の計算が合っているか確かめて", "instead": "calc-check"},
      {"prompt": "今日の予定は?", "instead": "outlook"}
    ]
  },
  "evals": [
    {
      "id": "sum",
      "prompt": "evals/files/cost.csv の費用をまとめて",
      "files": ["evals/files/cost.csv"],
      "expected_output": "項目ごとの金額と合計 10,000 円の表",
      "expect": {"commands": ["run.bat sum"], "output_contains": ["10,000"]}
    }
  ]
}
```

## 決まり(`check` が見る)

- `skill_name` はフォルダ名と同じ。`scope` は `local` / `global`(`init` が入れる)。
- `should`(使われるべき依頼)を 3 個以上。言い方・丁寧さ・長さを変える。ファイル名・数値の入った、ユーザーが実際に言いそうな文にする(「データを処理して」のような曖昧な文は、試しにならない)。
- `should_not`(使われてはいけない依頼)を 3 個以上。**似ているが、ほかのスキル・子の出番のもの**を選ぶ(まったく関係の無い依頼は、試しにならない)。`instead` に、代わりに使うものの名前。
- `evals` を 1 個以上。`files` のファイルは `evals/files/` に置く(試しのフォルダに同じ相対パスで写る)。
- `expect.commands` は、実行されるべきコマンドの一部(例: `run.bat sum`、`init cost-report`)。`expect.output_contains` は、答えに入るべき語(数値など、決まった値)。「良い答え」のような、機械で確かめられないことは `expected_output` に人の言葉で書く。

## trial の判定

- 1 つの依頼を `--repeat` 回送り、スキル(`skill` の呼び出し)が読み込まれた割合を数える。`should` は 0.5 以上、`should_not` は 0.5 未満で OK(`--threshold` で変えられる)。
- `evals` は、スキルを読み込み、`expect.commands` がすべて実行のどこかにあり、`expect.output_contains` がすべて答えにあれば OK。
- `opencode run` は対話できない。モデルが `question` で聞くと、答えの代わりに「推測して続けよ」が返る。確認が要る依頼(置き場所など)は、依頼の文に答えを入れておく(例: 「置き場所はローカルで」)。
- モデルの答えは毎回少し違う。NG が 1 つだけなら、`--repeat 3` で揺れかどうかを見る。

## 直し方

| 結果 | 直すところ |
|---|---|
| 使われるべき依頼で使われない | description に、その依頼の言い方(ユーザーの言葉)を足す |
| 使われてはいけない依頼で使われる | description に、何には使わないか(代わりのスキル)を書く。紛らわしい語を外す |
| 使われたが、コマンドや答えが違う | 本文の手順(コマンドの例、順序、失敗したときにすること)を直す |

試した依頼だけに合わせない(本番では違う言い方で頼まれる)。直したら `test` → `trial` をもう一度。良くならなくなったら止め、ユーザーに結果を見せて意見をもらう。
