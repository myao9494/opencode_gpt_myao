---
name: obsidian-cli
description: 【Obsidian整理・操作】公式CLIでノートを開く・移動・改名(リンク自動更新)・リンク/タグ調査・プラグイン実行するときに使う
---

公式の Obsidian CLI(`obsidian` コマンド)の手順。引数は `obsidian help <コマンド>` で分かる(推測で書かない)。プラグインやテーマの開発を頼まれたときだけ、`references/upstream-SKILL.md`(英語の元の手順書)を読む。

## コマンド早見表

| 目的 | コマンド |
|---|---|
| ノートを開く | `obsidian open file="報告書"` / `obsidian open path="01_data/.../報告書.md"` |
| 改名・移動(必ずスクリプト経由でリンク自動更新) | `run.bat rename --file "元" --name "新"` / `run.bat move --file "元" --to "先フォルダ"` |
| タグ・リンク・未解決リンク調査 | `obsidian tags counts sort=count` / `obsidian backlinks file="名"` / `obsidian unresolved` |

## 前提

- Obsidian 1.12.7 以降で、設定 → 一般 → 詳細の「コマンドラインインターフェース」が有効なこと(人の作業)。Obsidian が起動している必要がある。
- 対象は、作業フォルダを含む Vault(無ければ最後に使った Vault)。ほかの Vault は `vault=<名前>` を**最初の引数に**(ほかの位置では無視される)。
- 書き方: `名前=値`(空白があれば `"` で囲む)、フラグは値なし。ファイルは `file=<名前>`(リンクと同じ解決。別名では見つからない。`.md` 以外は拡張子つき)か `path=<Vault からのパス>`。**名前に `.` があれば、拡張子まで書く**(`name="v1.2 メモ.md"`。無いと `.` から後を拡張子と読む)。
- **成否は出力で判断する**(失敗しても終了コードは 0)。`Error:` で始まれば失敗。成功は `Renamed: 元 -> 先`、`Moved: 元 -> 先`、`Opened: パス`。
- 「Command line interface is not enabled」「`obsidian` が見つからない」「unable to find Obsidian」は、止めて報告する(有効化・起動は人)。シェルの `move` や、アプリの中の実行ファイルを探して使うことで代えない(別の Vault に対して動くことがある)。
- Obsidian でまだ開いていない Vault への最初のコマンドは、`Error: Command "…" not found` になる。同じコマンドをもう一度だけ実行する。
- コマンドが返ってこないときは、Obsidian の画面に確認が出たまま。繰り返さず、止めて報告する。

## 守ること

- ノートの新規作成と本文の修正は、スキル `vault-notes`。CLI の `create`・`append`・`prepend` は使わない(frontmatter の値 1 つだけなら `property:set` でよい。先に `vault-notes` の `backup`)。
- **名前の変更・移動は、必ずこのスキルのスクリプトで**(中で CLI を使う。下の「整理する」)。シェルや `git mv` で動かすと、リンクが直らない。
- **消さない。** `delete`、`history:restore`、`sync:restore`、`plugin:install`・`plugin:uninstall`・`theme:install`・`theme:uninstall`、`publish:*`、削除のプラグインのコマンドは使わない(人が行う)。
- `eval`・`dev:*` は、プラグインやテーマの開発を頼まれたときだけ。`.obsidian/` の中は書き換えない。

## ノートを開く

```
obsidian open file="報告書"
obsidian open path="01_data/2026/11/07/報告書.md"
```

- 無い名前は `Error: File "…" not found.`(何も作られない)。`vault-notes` の `related` か file-finder で探し、`path=` で開き直す。同名が複数あるときも `path=`。新しいタブは `newtab`。
- 返答では、ノートを `[[ノート名]]` で書く(同名があればフォルダつき)。

## 整理する(名前の変更・移動)

Obsidian が、ほかのノートのリンクと埋め込みを自動で直す。承認は待たない。**動かすのは、必ずスクリプトで**(`<スキルのフォルダ>\run.bat`。Mac・Linux は `run.sh`。作業フォルダから実行する)。CLI の `move`・`rename` を直接使わない。Vault の `AGENTS.md` が止めているのは、シェルの `move`・`mv` などでファイルを直接動かすこと。Obsidian CLI は Obsidian の中で動かすので可(リンクも直る)。

1. 3 つ以上動かすときは、`.handoff/obsidian_整理_話題.md` に「元 → 先、理由」の表を書く。Vault の `AGENTS.md` のフォルダの決まりに合わせ、分からないものは動かさず「要確認」にする。
2. 1 つずつ動かす。

   ```
   run.bat rename --file "見積の件" --name "見積_足場"
   run.bat move --file "締付メモ" --to "01_data/手順"
   run.bat move --path "01_data/000_適宜移す/構成図.png" --to "01_data/画像/構成図_A橋.png"
   ```

   - スクリプトが、毎回同じ順で行う: リンクの自動更新の設定(`.obsidian/app.json` の `alwaysUpdateLinks`。オフなら動かさずに止まる)→ 切れたリンクの数を控える → 移動先のフォルダを作る → CLI で動かす → 切れたリンクの数・新しいパスで見つかるか・元の場所に残っていないかを確かめる。
   - **出力の最後の行の「検査: OK / NG」を見る。** NG(終了コード 6)か「エラー:」(終了コード 2)なら、そこで止めて、その行をそのまま報告する(残りは動かさない)。
   - `--file` はリンクと同じ解決(名前に `.` があれば拡張子まで)。同名が複数あるときや添付ファイルは `--path`。ほかの Vault は `--vault 名前`。
3. Vault が Git にあれば、`git status` で変更と出たノートが、リンクを書き換えられたノート(移動だけなら、名前だけのリンク `[[見積の件]]` は書き換わらない)。
4. 報告する: 動かしたもの(元 → 先)、検査の行、リンクを書き換えられたノートの数(確かめた数。0 なら 0)、要確認のもの。

- 名前の変更・移動だけでは中身は変わらないので、`vault-notes` の `backup` と `mark-edit` は付けない。
- 動かした後、元のフォルダが空になったか `obsidian files` などで確かめ、空なら消さずに報告する(確かめずに「空」と書かない)。

## 調べる(読み取りだけ)

```
obsidian backlinks file="報告書"
obsidian links file="報告書"
obsidian unresolved
obsidian orphans
obsidian tags counts sort=count
obsidian properties file="報告書"
obsidian outline file="報告書"
obsidian tasks todo
```

- 中身の検索は file-finder。CLI の `search` は、Obsidian の検索結果が要るときだけ。一覧が長いときは、先に `total` で件数を見る。

## プラグインのコマンドを実行する

```
obsidian commands
obsidian open file="報告書"
obsidian command id=obsidian-pandoc:pandoc-export-html
```

- ID は `commands` の一覧から選ぶ。合うものが無ければ、実行せず報告する(推測した ID を試さない)。
- 「現在のノートを〜」のコマンドは、先に `open` で対象を開く。
- 結果は返らないことが多い。できたファイルを、元のノートのフォルダで更新日時の新しい順に見て確かめる。見つからなければ「実行したが、結果は確認できなかった」と報告する。
