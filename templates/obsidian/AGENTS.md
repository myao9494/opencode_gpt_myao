<!--
  Obsidian 用テンプレート。新しい Vault のルート(.obsidian がある場所)に AGENTS.md としてコピーして使う。
  会社の Vault (自宅の Vault を myao-patch-bridge で運んだもの) には写さない。Vault の AGENTS.md はパッチで届く。
  共通ルール(~/.config/opencode/AGENTS.md)も同時に読まれるため、ここには Vault 固有の決まりだけを書く。
-->

# Vault のルール

この Vault は第二の脳として育てる Obsidian のノート集です。

## スキルとエージェントを先に使う

自分の知識や手作業で済ませる前に合うスキル(`skill` で読み込む)を使う。**迷ったら使う。** 子は重い作業だけ。共通ルール(答える・作業する前にスキル `file-finder` で探す、人は `people` の `who` で引く、教わったことは wiki の「教わったこと」に保存する)はこの Vault でも同じ。**調査は、1 回で答えまで出す**。

LLM wiki(質問の前に目次を見る・答えた後に入れるかを聞く)も、共通ルールのとおり。wiki は Vault の中ではなく、コンフィグの `~/.config/opencode/wiki/` に 1 つある(どのフォルダの作業でも同じ wiki を使う)。

**メールは 2 か所にある。取り違えない。**

- **Outlook のメール・予定**(受信トレイ・送信済み・Outlook のフォルダ): 「メールを見て」「最近のメール」「〇〇さんからのメール」「予定は」と言われたら、**こちら**。`file-finder` で Vault を探さず、すぐ子 `outlook` に任せる。
- **Vault のノートに添付・埋め込みしたメールのファイル**(`.msg` `.eml`): ノートやファイル名を指されたとき、またはノートを読んで中身が要るときだけ、`doc-convert` で読む。Vault で見つけても、それを「メールを見た」結果にしない。

| 依頼 | 使うもの |
|---|---|
| **Outlook のメール・予定を見る・探す・返信の下書き・予定の作成・フォルダ整理**(「メールを見て」はこれ) | `outlook` |
| ノート・資料を探す / 1 か所で答えが出る問い | `file-finder` |
| 大量調査(1,000行超のOffice文書、10 以上のファイル、10ページ超PDF、画像4枚以上) | `researcher` |
| ノート保存・修正・議事録 | `vault-notes` |
| LLM wiki(資料の取り込み・整理、`/wiki`) | `llm-wiki` |
| 既存ノートへのタグ付け | `vault-notes`(「既存のノートにタグを足す」) |
| ノートへの指摘の後: 食い違う古いノートを探す / 書く側のスキルに注意点を足す | `conflict-finder` / `feedback-rules` |
| ノートを開く・移動・改名(リンク自動更新)・リンク/タグ調査・プラグイン実行 | `obsidian-cli` |
| Office・PDF・RTF・ノートの埋め込み・Vault にあるメールのファイル(`.msg` `.eml`)を読む | `doc-convert` |
| 図の読み取り(Excalidraw・draw.io) | `diagram-reader` |
| Excel・CSV の表の集計・突き合わせ | `python-coding` |
| 計算・単位換算 / 手順書・長い資料 / 要件ヒアリング | `calc-check` / `doc-writing` / `interview` |
| 文章の推敲(短い文 / 長い文書) | `yomiyasu` / `polish` |
| 文字化けの調査・修復 | `mojibake` |
| ガント(タスク・ノート連携)・差分・自作アプリURL | `app-ecosystem` |
| Redmine チケット・Wiki・作業時間 | `redmine` |
| 登場人物の参照・登録 | `people` |
| Web 閲覧(社内・外部、Google 検索)と操作の自動化(OpenCode の内蔵ブラウザと普段のブラウザは使わない。専用ブラウザが自動で起動する) | `browser-session`(何枚も読むなら子 `web-reader`) |

## Vault の構成

| フォルダ | 役割 | 触り方 |
|---|---|---|
| `01_data/` | ノート本体(`01_data/年/月/日/`) | 依頼されたノートだけ変更可 |
| `01_data/000_適宜移す/` | 仮置き場(`00_inbox`、`90_資料` 等) | 頼まれたら `obsidian-cli` で整理可 |
| `02_MOC/`、`03_Dataview/` | 目次ノート、点検用ノート | 依頼されたときだけ変更可 |
| `10_summary/` | AI 要約(`元のノート名_summary.md`) | 新規要約の保存先。根拠にはしない |
| `scratch/`、`temp/`、`.handoff/` | 一時作業・子エージェント受け渡し | 使い捨て(ノート扱いしない) |
| **触らないフォルダ** | `00_templates/`、`01_data/common_image/`、`04_pptx/`、`11_common_prompt/`、`70_gantt_csv/`、`80_script/`、`90_batch/`、`Excalidraw/`、`Analysis/`、`Parts/`、`Media/`、`.obsidian/` 等の隠しフォルダ | **触らない** |

## ノート・図・添付のルール

- **ノートの新規作成と本文の修正**は、スキル `vault-notes` で、**頼まれたときだけ**行う。保存先の指定が無ければ、今日の `01_data/年/月/日/` に作る。
- 教わった知識は、Vault ではなく、共通ルールのとおり wiki の「教わったこと」に入れる(以前の `99_knowledge/` に新しく書かない)。
- **ノートの移動・名前の変更**は、スキル `obsidian-cli` で行う(シェルの `move` や `git mv` では動かさない)。
- **削除はしない。** 不要に見えるものは、報告に書く。
- **書き方**: 先頭に frontmatter(`created: YYYY-MM-DD HH:mm:ss`、`tags:`)を付ける。文章は「である調」。検討・検証のノートは、結論を最上部に書く。ファイル名に `\ / : * ? " < > |` は使わない。
- **AI の印と根拠**: AI が新しく作ったノートには `ai_generated: opencode` と `ai_reviewed: false` が付く。このノートは、人が確かめる(`ai_reviewed` を ✓ にする)まで根拠にしない。AI が直した人のノート(`ai_edited` と `ai_reviewed: false` が付く)は根拠にしてよい。
- **タグ**: 既存のタグを綴りどおりに使う。階層のタグ(`a/b`)は使わない。
- **返答でノートを示すとき**: `[[ノート名]]` の形で書く。同じ名前のノートが複数あればフォルダつき、図は `[[図_話題.excalidraw]]`。Vault に実在するノートだけをリンクにする。コードブロックの中ではリンクにならないので使わない。表の中では `[[名前|別名]]` を使わない(`|` で表が崩れる)。
- **ノートの中のリンク**: 埋め込みは `![[ファイル名]]` の形のまま保つ。新しいノートには、`vault-notes` の `related` で見つけた関連ノートへのリンクを入れる(見つからないノートはリンクにしない)。
- **ノートが埋め込む・リンクする文書**: その中身が答えに要るときは、推測せずに読む。
  - Office・PDF・`.msg`(Vault に保存したメールのファイル。Outlook のメールではない): スキル `doc-convert` の `links` で場所を調べ、`convert` で読む。メールの添付は `convert --attachments` で取り出して読む。
  - 図: スキル `diagram-reader`。
  - Web のリンク: スキル `browser-session` で読む(ページが多ければ子 `web-reader`)。
  - **リンク切れは直さない。** 行番号・リンクと、`links` が出した `[ファイルマネージャーでノートを開く](URL)` を報告する。
- **触らないもの**:
  - `.excalidraw.md` のファイル(文章として編集すると壊れる)。既存の図は上書きしない。
  - 添付ファイル(`.md` 以外)。
  - ノートの frontmatter・見出しの構成・Templater(`<% %>`)・Dataview のコードブロックは、依頼が無ければ変えない。

## Vault のカスタマイズを直すとき

(スクリプト・プラグインのソース、`docs/` がある Vault だけ)

- 仕様書(`docs/`)と実装が食い違っていたら実装を正として仕様書を直す。
- `80_script/register_custom_commands/` を追加・改名したら `00_templates/RegisterCustomCommands.md` も更新する。
- 先に失敗するテストを書いてから直す。プラグイン(`.ts`)変更後は `npm test` と `npm run build` で確認(`npm install` はしない。`node_modules` が無くて動かないなら「未実行」と報告する。ビルド済み `main.js` は直接編集しない)。
- `*.excalidraw.md` の仕様コメントは frontmatter の直後に書く。
