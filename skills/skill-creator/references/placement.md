# 置き場所の分け方(ローカル / 大元)

スキルを作る前に、部品ごとに置き場所を決め、**ユーザーに確認を取ってから** `init --scope` で作る。

## 2 つの置き場所

| 置き場所 | 場所(`run.bat where` が出す) | 使える範囲 |
|---|---|---|
| ローカル | 作業フォルダの `.agents/skills/`(Vault のようにあれば)か `.opencode/skills/` | そのフォルダで OpenCode を起動したときだけ |
| 大元 | OpenCode のハーネスの `skills/`(`~/.config/opencode/skills/`) | どのフォルダの作業でも |

- 大元が開発用のリポジトリ(Git のリモートがある自宅の PC)なら、そこへそのまま置く。ハーネスの決まり(README のスキルの表、CHANGELOG、`python run_tests.py`)に従う。
- 大元が運ばれた写し(会社の PC。ブリッジのアプリで Git の管理を始めていても、リモートが無ければ写し)なら、`init` は作業フォルダの `.handoff/skill-global/<名前>/` に下書きを置く。運び直すと写しは置き換わるので、直接書かない。仕上がったら、人がハーネスのリポジトリへ写す。
- 同じ名前のスキルを両方に置かない。OpenCode は `.opencode/skills/` のものを大元より優先し、`.agents/skills/`・`.claude/skills/` のものは大元に負ける(どちらか一方しか使われない)。

## 目安

| 部品の性質 | 置き場所 |
|---|---|
| そのフォルダの決まりに依存する(フォルダ構成、ノートの書式・タグ、そのプロジェクトの用語) | ローカル |
| 大元の部品を順に呼び、結果をそのフォルダの形にまとめる(つなぎ) | ローカル |
| ファイル形式の変換、Outlook・Office・社内システムの操作、ほかのフォルダでも同じに使える処理 | 大元 |
| 迷う | ローカルで作り、ほかのフォルダでも欲しくなったら大元へ移す(大元は全部の会話の説明文の量を増やす) |

## 手本: メールからノートを作る(1.10.0)

| どこ | スキル | 受け持ち |
|---|---|---|
| 大元 | `outlook-mail` の `mail-save` | Outlook のメールを `.msg` で保存する |
| 大元 | `doc-convert` | `.msg`・添付・Excel・PDF を Markdown に(`--json` でほかのスクリプトが使える) |
| 大元 | `office-pdf` | Word・PowerPoint を Office で PDF に |
| ローカル(Vault) | `mail-to-note` | 上の 3 つを順に呼び、Vault の今日のフォルダにノートを置き、検査する |

## 案の見せ方(question で聞く)

```
分け方の案です。これで作ってよいですか。
| 部品 | 置き場所 | 理由 |
|---|---|---|
| CSV を集計する処理 | 大元(cost-sum) | どのフォルダの CSV にも使える |
| 集計を、この案件の報告書の形にまとめる | ローカル(cost-report) | この案件のフォルダの書式に依存する |
```

選択肢は「この案で作る」「全部ローカル」「全部大元」「変える(自由に書く)」。答えを待ってから `init` する。

## ローカルのスクリプトから大元のスキルを呼ぶ

ローカルのスクリプトは、大元のスクリプトのソースを読み込まない(`import` しない)。大元の `run.bat`(Mac は `run.sh`)を呼び、`--json` の出力だけを使う(大元を直しても、ローカルが壊れにくい)。大元の場所は、引数 `--skills-dir`、環境変数 `OPENCODE_SKILLS_DIR`、`~/.config/opencode/skills` の順に探す。

```python
import json, os, subprocess, sys
from pathlib import Path


def harness_skills(arg: str | None = None) -> Path:
    for value in (arg, os.environ.get("OPENCODE_SKILLS_DIR")):
        if value:
            return Path(value).expanduser()
    return Path.home() / ".config" / "opencode" / "skills"


def call_skill(skills: Path, name: str, *args: str) -> dict:
    launcher = skills / name / ("run.bat" if os.name == "nt" else "run.sh")
    done = subprocess.run([str(launcher), *args, "--json"], capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise RuntimeError(f"{name} が失敗しました: {done.stdout[-500:]}{done.stderr[-500:]}")
    return json.loads(done.stdout)
```

テストでは、大元のスキルの代わりに、同じ JSON を返す偽の `run.bat`・`run.sh` を一時フォルダに置き、`--skills-dir` で渡す。
