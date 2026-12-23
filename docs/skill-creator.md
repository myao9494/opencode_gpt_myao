# スキルクリエイター(`skill-creator`)の設計

1.11.0(2026-12-10)で作り直した。利用者の依頼: 世の中のスキルクリエイター系を調べて一番良い方法を取り入れる、置き場所(ローカル / 大元)を確認してから作る、社内 LLM 向けに長さを機械的に制限する、テスト駆動で作り `opencode run` で使われるかを試す。

## 1. 調べたもの(2026-12-10 に読んだ)

| 出典 | 要点 |
|---|---|
| Agent Skills の仕様 [agentskills.io/specification](https://agentskills.io/specification)、[llms-full.txt](https://agentskills.io/llms-full.txt) | `name` は 1〜64 文字、英小文字・数字・ハイフン(先頭・末尾・連続のハイフンは不可)、フォルダ名と同じ。`description` は 1〜1,024 文字で「何をするか」と「いつ使うか」。任意: `license`・`compatibility`(500 文字まで)・`metadata`・`allowed-tools`(試験的)。段階的な読み込み: 名前と説明(約 100 トークン)→ 本文(5,000 トークン未満を推奨、500 行まで)→ `scripts/`・`references/`・`assets/`(要るときだけ)。参照は本文から 1 段まで。検証の道具 `skills-ref validate`。期待する動きは `evals/evals.json`(id・prompt・expected_output・files)に 2〜3 個から。呼ばれるかの試験は 20 個ほど(使われるべき 8〜10、使われてはいけない 8〜10)を各 3 回、0.5 を境に判定 |
| Anthropic のスキルの書き方 [platform.claude.com/docs/…/agent-skills/best-practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | 簡潔に(段落ごとに「トークンに見合うか」)。自由度を作業の壊れやすさに合わせる。本文 500 行未満、参照は 1 段、100 行を超える参照には目次。説明は三人称で何+いつ。**評価を先に作る**(スキル無しで動かして足りない所を見つけ、3 個以上の評価を作り、最小の指示を書いて回す)。**使うモデルすべてで試す**(小さいモデルほど案内が要る)。スクリプトは「投げずに解く」。パスは `/` |
| Anthropic の skill-creator(同梱: `skills/skill-creator/references/upstream-SKILL.md`) | 意図をつかむ → 聞く → SKILL.md を書く → 試す依頼を作って子で並行に動かす → 人が見る → 直す。説明文の最適化(使われるべき・いけない依頼で `claude -p` を回す) |
| OpenAI Codex の skill-creator [openai/codex …/samples/skill-creator](https://github.com/openai/codex/tree/main/codex-rs/skills/src/assets/samples/skill-creator)、[openai/skills …/.system/skill-creator](https://github.com/openai/skills/tree/main/skills/.system/skill-creator)、[learn.chatgpt.com/docs/build-skills](https://learn.chatgpt.com/docs/build-skills) | 例で理解 → 再利用する中身を決める → `init_skill.py` → 書く → `quick_validate.py`(frontmatter・名前・書きかけ)→ 実際の利用で直す。README・CHANGELOG などをスキルに置かない。「いつ使うか」を本文に書かない(本文は使うと決めた後にしか読まれない)。置き場所はリポジトリの `.agents/skills/` と利用者の `~/.agents/skills/` |
| Gemini CLI の skill-creator [geminicli.com/docs/cli/creating-skills](https://geminicli.com/docs/cli/creating-skills/)、[skills](https://geminicli.com/docs/cli/skills/)、[本体の SKILL.md](https://github.com/google-gemini/gemini-cli/tree/main/packages/core/src/skills/builtin/skill-creator) | 聞くのは 1 回に 1〜2 個。`init_skill` → 書く → `package_skill`(検証してから。書きかけの TODO があれば失敗)→ **置き場所(ワークスペース / 利用者)を利用者に聞いてから入れる**。優先: 内蔵 < 拡張 < 利用者 < ワークスペース。呼ばれるかの自動試験は無く、手で頼んで確かめる |
| OpenCode のスキル [opencode.ai/docs/skills](https://opencode.ai/docs/skills) | 大元 `~/.config/opencode/skills/`、互換 `~/.claude/skills/`・`~/.agents/skills/`、プロジェクト `.opencode/skills/`(互換 `.claude/skills/`・`.agents/skills/`)。作業フォルダから上へ探す。同じ ID は後の方が勝つ: `.claude` < `.agents` < 大元 < プロジェクトの `.opencode`。モデルは `skill` の道具に `{"id": …}` を渡して読み込む(`opencode run --format json` の出力で見える) |

## 2. 取り入れたもの・取り入れなかったもの

取り入れた:

- **期待する動きを先に書く**(Anthropic・Agent Skills): `init` が `evals/evals.json` の雛形を置き、`check` が「使われるべき依頼 3 個以上・使われてはいけない依頼 3 個以上・確かめる例 1 個以上」を要求する。スクリプトがあれば `tests/` も必須。
- **呼ばれるかを実際に数える**(Agent Skills の trigger eval、Anthropic の説明文の最適化): `trial` が `opencode run --format json` で依頼を送り、`skill` の呼び出しを数える。0.5 を境に判定、`--repeat` で揺れを見る。
- **置き場所を利用者に聞いてから作る**(Gemini): `where` が 2 つの候補と目安を出し、`init` は `--scope` が無いと作らない。
- **機械的な検証**(Codex の quick_validate、Gemini の package_skill、skills-ref): 名前・説明・書きかけ・指すファイル・本文の長さ・参照の深さ・`run.bat` の形。
- **本文から「いつ使うか」を外し、説明文に書く**、**README などを置かない**、**参照は 1 段・長い参照に目次**(全員)。

取り入れなかった(社内 LLM・オフライン・Windows で動かない、または重い):

- 子での並行の試験、結果のビューアー(HTML)、`claude -p` での説明文の自動最適化、`.skill` へのパッケージ(配布はハーネスごと運ぶ)。
- 説明文を英語の三人称で書く(このハーネスは日本語の利用者の言葉で選ばれる)。
- 上限 500 行(社内 LLM の窓は小さいので、200 行・8,000 文字にした。下の 3)。

## 3. 長さの上限(`check` とハーネスの整合性テストの両方)

| もの | エラー | 注意 | 理由 |
|---|---|---|---|
| 本文の行 | 200 行超 | 120 行超 | 2026-12-10 時点で一番長いハーネスのスキルが 197 行 |
| 本文の文字 | 8,000 文字超 | 5,000 文字超 | 同じく 8,000 文字弱。日本語は 1 文字 1〜2 トークンなので、仕様の 5,000 トークンに近づける |
| `description` | 1,024 文字超 | 120 文字超 | 仕様の上限。毎回すべての会話で読まれる(ハーネスの合計の上限は `DESCRIPTIONS_MAX_CHARS`) |

上限の値は `skills/skill-creator/scripts/skill_cli.py` の 1 か所で決め、`tests/test_harness.py` の `test_スキルの本文は社内LLM向けの上限まで` が同じ値で全スキルを見る。

## 4. 置き場所(ローカル / 大元)

詳しくは `skills/skill-creator/references/placement.md`。要点:

- ローカル: 作業フォルダの `.agents/skills/`(Vault のようにあれば)か `.opencode/skills/`。そのフォルダの決まりに依存する部分と、大元の部品を順に呼ぶつなぎ。
- 大元: ハーネスの `skills/`。ほかのフォルダでも同じに使える道具。大元が開発用のリポジトリ(自宅の PC。`~/.config/opencode` がリンク)ならそのまま置き、運ばれた写し(会社の PC)なら `.handoff/skill-global/` に下書きを置いて、人がリポジトリへ写す。見分けは Git のリモートの有無(1.22.0。会社の写しにも、ブリッジのアプリが `.git` を作るため)。
- 手本: Vault の `mail-to-note`(ローカル)が、大元の `outlook-mail`・`doc-convert`・`office-pdf` を `run.bat` と `--json` で呼ぶ([obsidian.md](obsidian.md) の 12)。

## 5. `trial` の仕組み

- コマンド: `opencode run --format json --archived --standalone [-m モデル] [--agent 名前] "依頼"`。標準入力は渡さない(渡すと依頼に足される)。
- 毎回、一時フォルダを作り、スキルを `.opencode/skills/<名前>/` に、`evals/files/` を同じ相対パスに写して、そこで動かす(本物のファイルに触れない。プロジェクトの `.opencode` は大元より優先されるので、作りかけの版が使われる)。
- 出力の `{"type":"tool_use","part":{"tool":"skill","state":{"input":{"id":…}}}}` でスキルの読み込みを、ほかの道具の入力でコマンドを、`text` で答えを拾う。`error` の行が出たら、使われなかったとは数えずに止める。
- 結果は `.handoff/skill_<名前>/trial/<日時>/result.json` と `runs/`(生の出力)。
- 限界: `opencode run` は対話できない(モデルの `question` に「推測して続けよ」が返る)。置き場所の確認のように聞く場面は、依頼の文に答えを入れておく。

## 6. 確かめたこと・確かめていないこと

- Mac: スキルクリエイターの単体テスト(偽の opencode `tests/fake_opencode.py` を使う `trial` の試験を含む)、ハーネスの全テスト。JSON の行の形は、2026-12 の試験の記録(v2.2.6 の実際の出力)に合わせた。
- **未確認:** 社内 LLM での `trial`(会社の PC だけ)。Windows で `opencode` が `.cmd` のときに Python から呼べるか。社内 LLM が `skill` の道具を使ってスキルを読み込むか(読み込まずに手順を推測すると、`trial` は「使われなかった」と数える)。

## 7. 会社の PC で確かめる手順

1. ハーネスを運んだら、`python run_tests.py` で `skills/skill-creator/tests` が OK になること。
2. 試し用のフォルダ(例: `C:\work\skilltest`、中は空)で OpenCode を起動し、次のように頼む。`where` を実行して置き場所の案を出し、確認を求めることを見る。

   ```
   費用の CSV の合計を出すスキル cost-report を作って
   ```

3. 「ローカル」と答え、`.opencode\skills\cost-report\` に `SKILL.md` と `evals\evals.json` ができ、`test` が「検査: OK」になるまで進むことを見る。
4. 同じフォルダの PowerShell で、使われるかを試す(依頼の数だけ社内 LLM を呼ぶ)。

   ```
   %USERPROFILE%\.config\opencode\skills\skill-creator\run.bat trial .opencode\skills\cost-report --only triggers
   ```

   「使われるべき依頼: n/n」「使われてはいけない依頼: n/n」と「検査: OK / NG」が出る。opencode が見つからなければ `--opencode <opencode.exe のパス>`、モデルを指定するなら `-m <provider/model>`。
5. スキルクリエイター自身を試す: ハーネスのフォルダで `skills\skill-creator\run.bat trial skills\skill-creator --only triggers`。
6. 結果(`.handoff\skill_<名前>\trial\…\result.json`)を Mac へ持ち帰り、NG の依頼があれば説明文を直す。
