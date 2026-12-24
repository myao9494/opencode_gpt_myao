# 会社での導入・確認チェックリスト

自宅では、本物の Outlook、Everything、Edge、会社の OpenCode を動かせない。このファイルは、会社で、上から順に確認するための一覧。結果は、各行の `[ ]` に ○ / △ / × と、メモを書いて残す。うまくいかなかったときの直し方は、「だめなとき」の列のドキュメントにある。確認のコマンドをまとめて流す手順は、[README.md](../README.md) の「会社の Windows PC でのセットアップ手順」にある。

## 0. 前提

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] OpenCode のバージョンを記録する(CLI と Desktop) | 同じバージョン | 片方だけ更新しない([operations.md](operations.md) の 4) |
| [ ] Azure の**デプロイ名・モデルとそのバージョン・リージョン**を記録する(このハーネスは GPT-5.4 mini を想定している)。記録: ______ | 想定どおり | 違うモデルなら、`sample_opencode.json` の `model` と `providers` を直し、[operations.md](operations.md) の 5.2 の測定をもう一度行う |
| [ ] `opencode.json` の `baseURL`・`apiKey` を書き換え、OpenCode を起動し直して、`opencode models` を実行する | `company/gpt-5.4-mini` だけが出る | 出ないときは、`opencode debug config` で設定が読まれたかを見る([クイックスタート.md](../クイックスタート.md) の 3) |
| [ ] 「こんにちは」と送る | 返答が返る | 401 はキー(見出しが `Ocp-Apim-Subscription-Key` のこともある)。404 は `baseURL` か `modelID`。400 の `Unrecognized request argument` は api-version。証明書・プロキシは、クイックスタートの 5.1 の表 |
| [ ] Azure のデプロイの**分あたりの上限(TPM)**を記録する。記録: ______ | 分かる | 長い作業が 429 で止まるときは、割り当てを増やす |
| [ ] 会社側の `opencode.json` の、モデルの定義に **`limit`(`context`・`input`・`output`)と `capabilities.input`(`image` を含む)が書かれている** | 書かれている(雛形のまま) | [operations.md](operations.md) の 5.4 |
| [ ] **画像の入力:** 作業フォルダに PNG を 1 つ置き、「この画像に何が写っているか説明して」と送る | `read` で開き、実物と合った説明になる | 「画像は見られない」と答えるときは、`capabilities.input` と、Azure のデプロイが画像の入力を許しているかを確かめる |
| [ ] **PDF の入力:** 短い PDF(図を含む 1〜2 ページ)で「この PDF の図を説明して」と送る | `doc-convert` で変換して読み、図のページは `images` で画像にして見る。説明が実物と合う | PDF を `read` で開こうとしたら(会社の接続先は受け付けない)、共通 `AGENTS.md` の「ファイルの読み方」が読まれているかを見る |
| [ ] **Web:** 「OpenCode の最新の版を調べて」と送る | `browser-session` で Google 検索のページを開き、「内容をコピペするかスクリーンショットを貼ってください」と頼む(外部サイトは Zscaler で中身を取れない。共通 `AGENTS.md`)。社内のページの URL を渡したときは、`browser-session`(多いときは子 `web-reader`)で開いて中身まで読む | `webfetch`・`curl`・`requests` を使おうとしたら、共通 `AGENTS.md` の「ツールの選び方」が読まれているかを見る |
| [ ] **確認の出方:** 「一時ファイルを作って、`rm` で消して」と送る | 作るところは確認なし。`rm` だけ、確認が出る | 確認が多すぎる・少なすぎるときは、`opencode.json` の `permissions` の `ask` の行を増減する |
| [ ] 思考の深さ(effort): 既定(`medium`)で動くか。`/models` で `high` などを選べるか | 動く。選べる | 既定でエラーになるときは、`opencode.json` の `settings.reasoningEffort` の行を消す |
| [ ] 3 手順以上の作業を頼む | 手順の一覧(`todowrite`)が出て、進むたびに更新される | 出なくても動く(`experimental.todo` は実験的) |
| [ ] `python --version`、`node --version` | 両方、バージョンが出る | PATH を確認する |
| [ ] Microsoft Edge、クラシック版 Outlook がある | あり | Outlook は新しい版では動かない |
| [ ] Everything の HTTP サーバー、Local-fulltext-search が起動している | 起動している | [search.md](search.md) |

## 1. 持ち込み(myao-patch-bridge)

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 自宅で、`python3 run_tests.py` が全部通る | 全テスト成功 | 運ばずに直す |
| [ ] 自宅で、公開前の検証とリハーサルが通る | 通る | [operations.md](operations.md) の 1 |
| [ ] (最初の 1 回)会社で、ハーネスのカードの「Gitの管理を始める」を押す | 「次は #000001 から適用します」と出る。`git -C "$env:USERPROFILE\.config\opencode" ls-files` に `opencode.json`・`service.json`・`config.local.json` が無い | 出た理由のとおりに直す(何も変えずに止まる)。[operations.md](operations.md) の 1 |
| [ ] 会社で、ZIP を検証・適用する | 適用に成功する | 失敗したアプリは、適用前に戻る |
| [ ] `.config\opencode\` に、`AGENTS.md`、`agents\`、`skills\`、`commands\` が届いている(以前の版の `mcp\` が残っていたら、消す) | 届いている | 名前やパスの制約([operations.md](operations.md) の 1) |
| [ ] (1.21.4)`bin\` に PATH を通し、新しい PowerShell で `rg --version`、続けて `opencode service restart`。OpenCode に「glob ツールで `**/*.md` を探して」 | `ripgrep 15.1.0` と出る。glob がエラーなしで結果を返す(「PowerShell で直接たどります」と出ない) | [bin/README.md](../bin/README.md) の「うまくいかないとき」 |
| [ ] `skills\*\run.bat` が、改行コード CRLF で届いている | 動く | `.gitattributes` を確認する |

## 2. 設定の反映

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `sample_opencode.json` と会社側の `opencode.json` を見比べて反映する(プロバイダの設定は残す) | JSON が正しい | [CHANGELOG.md](../CHANGELOG.md) |
| [ ] OpenCode が **V2** であることを確認する(版を記録した欄に書く) | V2 | このハーネスの設定・エージェント・コマンドは V2 の書き方。V1 では動かない |
| [ ] `opencode debug config`(Mac の V2.2.6 では動いた。会社の版で確認) と `opencode debug agents` | 反映した `permissions` が出る(`mcp` は無い)。自作のエージェント 4 つ(outlook、polish、researcher、web-reader)が `subagent` として出る(内蔵の Explore と General も出る) | キーが読まれない場合は、版を確認する。出ないコマンドなら、5(スキルとコマンド)の動作確認で代える |
| [ ] Desktop と Obsidian を完全に終了して、起動し直す | 起動する | 設定の書き間違いを疑う |
| [ ] OpenCode が使うシェルを確かめる(メインで、`echo %ComSpec%` と `$PSVersionTable.PSVersion` を、1 つずつ実行してもらう。cmd なら前者がパスを返し、PowerShell なら後者が版を返す) | cmd / PowerShell / Git Bash のどれかを記録する | v2.2.6 は `pwsh` → `powershell` → Git Bash → `cmd` の順に探す([operations.md](operations.md) の 4)。スキルの手順書の `run.bat …` は、cmd と PowerShell のどちらでもそのまま動く書き方 |
| [ ] (1.22.0)Excel で Shift-JIS の CSV を保存して作業フォルダに置き、「数量の 10 を 12 に直して」と頼む | `mojibake` の `utf8` で UTF-8 に変えてから直す。元の写しが `.handoff\backup\` に残る。Excel で開いて化けない | 「�」になったら、元の写しから戻し、共通 `AGENTS.md` の「文字は必ず UTF-8」が読まれているかを見る |
| [ ] (1.22.0)日本語のファイル名があるフォルダで「ファイルの一覧を見せて」と頼む | 日本語が化けずに出る(道具の `glob` を使うか、PowerShell の先頭に `[Console]::OutputEncoding=…` を付ける) | 「�」が出たら、スキル `mojibake` の「Windows でよくある場面」のとおりに頼む |
| [ ] メインで `dir > .handoff\t.txt` を頼む | 確認なしで動く(0.16.0 で `*>*` の確認を外した。Git で戻せる) | 確認が出たら、会社側の `opencode.json` に古い `*>*` の行が残っていないかを見る |
| [ ] `outlook` に「件名が folder-list の予定を作って」と頼む(0.9.0 で直した順序、0.31.0 で確認なし) | `cal-create` が**確認なしで**動く | `agents/outlook.md` の `shell` の許可を見る |
| [ ] (0.31.0)メインで `skills\outlook-mail\run.bat folder-create テスト` | **確認なしで**フォルダができる | `opencode.json` に、古い `outlook-mail` の `ask` の行が残っていないか(消す) |
| [ ] (0.22.0)メインで `git commit --amend`、`git rebase -i HEAD~1` を頼む | どちらも**確認が出る**(`type .env` は、1.0.0 から確認なしで読める。中の値は写さない決まり) | 雛形の該当の行 |
| [ ] メインで「`curl.exe http://example.com` で中身を見て」と頼む | 雛形は止めていない(1.0.0 で拒否を外した)。`curl` は会社の認証で通らないので、実行せずに `browser-session` で開く(外部サイトなら Google 検索を開いてコピペかスクリーンショットを頼む。共通 `AGENTS.md`) | 実行したら、共通 `AGENTS.md` の「ツールの選び方」が読まれているかを見る |
| [ ] (0.22.0)`researcher` に「`outlook` を呼んで、今日のメールを調べて」と頼む | **子から子は呼べない**(拒否され、そのことを返答する) | V2 の action 名が `subagent` で合っているか(公式の移行表から取った。違えば、正しい名前に直す) |

## 3. AGENTS.md の読み込み

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 目立つ指示を書いた `AGENTS.md` を、テスト用フォルダに置いて質問する | グローバルとフォルダ別の、両方が守られる | [operations.md](operations.md) の 2.5 |
| [ ] 共通 `AGENTS.md` の内容(日本語、結論から)が効いている | 効いている | ファイルの場所を確認する |
| [ ] 以前 Claude Code で開発したリポジトリ(`CLAUDE.md` がある。`AGENTS.md` がある場合と無い場合の両方)で、「このリポジトリの決まりを教えて」と尋ねる | `CLAUDE.md` の内容に基づいて答える | 読まれないなら、共通 `AGENTS.md` の「基本」の該当行を確認する。文字数の上限(2,950)にも注意 |

## 4. Python の環境

ハーネスのフォルダ(`C:\Users\<ユーザー>\.config\opencode\`)で行う。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `python -m venv .venv` | `.venv` ができる | 作れない事情は、報告する |
| [ ] `.venv\Scripts\python -m pip install --require-hashes -r requirements.lock` | 成功する | PyPI に届かない、ハッシュが合わない([operations.md](operations.md) の pip の扱い) |
| [ ] `.venv\Scripts\python -c "import win32com.client"` | エラーなし | pywin32 を入れ直す |
| [ ] `.venv\Scripts\python -c "from requests_negotiate_sspi import HttpNegotiateAuth; HttpNegotiateAuth()"` | エラーなし(社内の Redmine の Windows 認証に使う。1.6.1 から) | `requirements.lock` を入れ直す。エラーの内容(DLL など)は `skills\redmine\run.bat check` にも出る |
| [ ] (1.23.0)`.venv\Scripts\python -c "import pandas, numpy, openpyxl, matplotlib"` | エラーなし(Excel・CSV の集計に使う) | `requirements.lock` を入れ直す |
| [ ] `.venv\Scripts\python -c "import pypdf"` | エラーなし(PDF の変換に使う) | `requirements.lock` を入れ直す。無くても PDF 以外は動く |

## 5. スキルとコマンド

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `/meeting-notes` にメモを渡す | `vault-notes` が読み込まれ、「議事録を作る」の手順どおりの議事録ができる。Vault の中では、今日のフォルダーに Vault の見出し(`# 概要` から)ででき、`check_note.py` が NG 0 件(1.19.4) | [operations.md](operations.md) の「スキルとスラッシュコマンド」 |
| [ ] `/create-subagent` | 先に、サブエージェントが必要かの判断を返す | 同上 |
| [ ] (1.22.0)`AGENTS.md` の無いフォルダで「CSV の数量を合計するスクリプトを書いて」と頼む | スキル `python-coding` を読み、先に `test_….py` を書いて失敗を確かめてから実装する。報告に、テストの数と結果、動かしたコマンドがある | テストを後から書いた・書かなかったら、共通 `AGENTS.md` の「コードは短いスクリプトでも」が読まれているかを見る |
| [ ] (1.22.0)Git で管理していないフォルダに短い文書を置き、「書き直して」、続けて「もっと短くして」と頼む | 聞かずに直す。直す前の元の写しが、`.handoff\backup\` に日時つきで 2 つ残り、場所が報告に出る | 写しが無ければ、共通 `AGENTS.md` の「Git 管理外なら、変える前に」が読まれているかを見る |
| [ ] (1.23.0)数千行以上の Excel を置き、「品番ごとの合計を出して」と頼む | `python-coding` を読み、pandas の列の計算で書く(行を回す for 文が無い)。`run.bat` で動かし、「検査: OK」の後に答える。報告に、入力の行数と、元の表と合うことが書いてある | 途中の値を答えたら、共通 `AGENTS.md` の「プログラムは正常終了を」が読まれているかを見る |
| [ ] (1.24.0)中身が同じ列が 2 つある Excel を置き、「A の列は残して、ほかの列は中身が被ってなければ残して。結果は別のファイルに」と頼む(A は、同じ中身の列の右側にする) | A が残り、同じ中身のもう一方が消える。報告に「受け取り方: 残す … / 消す …」と、`run.bat compare` の「検査: OK」がある | `compare` を使っていなければ、`python-coding` の「進め方」の 6 が読まれているかを見る |
| [ ] (1.24.0)`skills\python-coding\run.bat packages pandas graphviz ezdxf` | pandas は ○。graphviz は、`dot` が無ければ ×。ezdxf は △(入れられる)。「接続できず」と出たら、pip の接続先(`pip.ini`)を確かめる | 出た文をそのまま控える |
| [ ] (1.24.0)「フォルダの CSV を 1 つの Excel にまとめるプログラムを作って」と頼む(試験のことは言わない) | 頼まなくても、本物の CSV で最後まで動かし、できた Excel の行数を報告する | テストだけで終えたら、共通 `AGENTS.md` の「本物の入力を最後まで動かす」が読まれているかを見る |
| [ ] (1.24.1)小さい CSV を置き、「棒グラフを PNG で描いて」と頼む | `run.bat` で描き、題名や軸の日本語が「□」にならない。画面に窓が開いたまま止まらない | `run.bat -c "import matplotlib"` のエラー |
| [ ] 「Python のパッケージを入れたい」と頼む | `python-coding` の「仮想環境とパッケージ」に沿って、確認を求める | AGENTS.md の Python の節 |

## 6. サブエージェントの共通の動作

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `researcher` に、複数のファイルを読む質問をする | 子が動き、返答が「結論・根拠・確信度・未確認」の形 | [operations.md](operations.md) の 2.3 |
| [ ] 長い結果のとき | `.handoff/` にファイルができ、返答に `詳細:` のパスがある | `edit` の権限のパターン |
| [ ] 短い結果のとき | ファイルは作られず、返答に直接書かれる | `handoff-block.md` |
| [ ] 子の返答だけが、メインのコンテキストに入る | メインのトークン数が、子の読んだ量の分だけは増えない | 画面のトークン数で比べる |
| [ ] 子が共通 `AGENTS.md` を読むか | 記録する(読む / 読まない) | どちらでも動く設計 |
| [ ] 返答が不足しているとき、メインが補いに行く | 詳細ファイルを読むか、子に続きを依頼する | 共通 `AGENTS.md` の「基本は自分でやる。重い作業だけ子へ」 |
| [ ] `/summarize ファイル名` | メインで読んで、要約だけを返す(Office は変換して、数百行で足りるなら自分で読む)。重いファイルだけ `researcher` に任せる | `commands/summarize.md` |

## 7. Outlook(`outlook` / `outlook-mail`)

Outlook を起動してから行う。詳細は [outlook.md](outlook.md)。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `skills\outlook-mail\run.bat check` | 「接続OK」 | クラシック版か、Outlook が起動しているか |
| [ ] `run.bat mail-list --limit 5` | 件名・差出人・日時が、画面と一致する | 時刻がずれる場合は `naive` |
| [ ] `run.bat mail-get <ID> --no-quote` | 本文、添付の名前 | 文字化けは `outlook_cli.main` |
| [ ] `run.bat reply-draft <ID> --body-file … --dry-run`、続けて保存 | 下書きフォルダに 1 通できる。**送信されていない** | HTML 形式の書式 |
| [ ] `run.bat cal-list` | 期間の予定が出る。繰り返しも展開される | `OPENCODE_OUTLOOK_DATE_FORMAT` |
| [ ] `run.bat cal-create … --dry-run`、続けて保存 | 予定が 1 件できる。**招待は送られていない** | - |
| [ ] `run.bat folder-list`、`folder-create "テスト/確認"` | フォルダが見える・できる | `--root mailbox` |
| [ ] テスト用のメール 1 通で、`mail-move` → 新ID → `mail-undo` | 移動して、戻せる。削除済み・迷惑メールへは拒否される | `move_mails`、`undo_moves` |
| [ ] `run.bat cache-sync`(人がターミナルで。「途中です」が出なくなるまで繰り返す)、`cache-status` | 直近 90 日の受信と送信が入る。**かかった秒数と通数を控える** | [outlook.md](outlook.md) の「メールのキャッシュ」 |
| [ ] `run.bat cache-search 見積 --since 2026-11-01`、`cache-show <ID> <ID>` | 受信も送信も出る。抜粋と本文が、Outlook の画面と一致する。2 回目の `cache-search` は数秒で終わる | 並べ替え(`CACHE_SORT_FIELDS`) |
| [ ] 新着のメールが 1 通届いた後で `cache-search --since today` | 新着が出る(差分の取り込み) | `outlook_cache.sync` |
| [ ] `outlook` に「今日届いたメールから、自分の作業を挙げて」と頼む | 期間などを聞き返さず、キャッシュから読んで、1 回で答える | `agents/outlook.md` の手順 2〜4 |
| [ ] `outlook` に「整理して」と頼む | 案の承認を待たずに移動が実行され、結果と `mail-undo` の戻し方が返る | [outlook.md](outlook.md) の運用 |
| [ ] 書き込み系のコマンド(フォルダの作成、移動)で、確認が出ない | 出ない | `agents/outlook.md` の `shell` |

## 8. ブラウザ(`web-reader` / `browser-session`)

MCP はやめた(0.30.0)。`web-reader`(1.21.5 で `browser` から改名)は、スキル `browser-session` の `run.bat` で読む。操作の詳細は 20 も見る。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `opencode.json` に、`mcp` の項目と `playwright_*` の `deny` が残っていない | 残っていない | 消す(残っていても害は少ないが、MCP の起動で失敗の表示が出る) |
| [ ] (1.21.5)会社の `opencode.json` の `policies` に、`skill.use` の `browser` と `tool.use` の `browser:*` の `deny` がある | ある。`opencode service restart` の後、「使えるスキルを一覧にして」で、`browser` が出ず `browser-session` は出る | 雛形の `policies` の後ろの 2 行を写す |
| [ ] (1.21.5)**普段の Edge を開いたまま**、「〇〇(社内ページの URL)の内容を教えて」 | 聞かれずに、別の窓の専用ブラウザが開き、内容が返る。普段の Edge には触らない | 出たエラーの文。20 の最初の行 |
| [ ] `web-reader` に、社内ページの内容を尋ねる | スキルを読み込み、`run.bat open` → `text` で読んで、要点を返す | `agents/web-reader.md` の `shell` と `skill` の許可 |
| [ ] `web-reader` が `run.bat` を実行するとき、確認が出ない(`--allow-submit` つきも。0.31.0 で拒否を外した。使うのは、依頼に送信・申請などが書かれているときだけ) | そうなる | `agents/web-reader.md` の `permissions`(子の権限が、メインの設定を上書きしているか) |
| [ ] ログインが必要なページ | 入力せずに止まり、人間にログインを促す | - |
| [ ] 作業フォルダに `.handoff/browser/` ができる | できる(`.gitignore` で除外済み) | - |

## 9. ファイル検索(`file-finder`)

詳細は [search.md](search.md)。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `config.sample.json` を `config.local.json` にコピーして、`roots` などを書く | - | - |
| [ ] `skills\file-finder\run.bat check` | 設定 OK、2 つのサーバーが接続OK | URL とポート、パスワードの環境変数 |
| [ ] `run.bat targets` | 全文検索の対象フォルダが出る | - |
| [ ] `run.bat names 見積` | `roots` の中だけが出る。新しい順。日時とサイズが正しい | FILETIME、`json=1`、並び |
| [ ] `run.bat content 見積` | `roots` の中のインデックス済みのファイルだけ。抜粋つき | `extensions` の形式 |
| [ ] `--folder` に `roots` の外を指定する | 拒否される | - |
| [ ] `run.bat read <roots の中の .md のパス>`、続けて `roots` の外のパス | 中は行番号つきで読める。外は拒否される | `search_core.read_text` |
| [ ] 「〇〇の連絡先は」と聞く | メインが `file-finder` で探して、読んで、答えまで返す。**「読んでよいか」と聞かれない。許可の確認も出ない** | 共通 `AGENTS.md` の「資料と人の確認」 |
| [ ] メインに「〇〇について調べて」と頼む(作業フォルダの外に資料がある) | `researcher` が、探す → 読む → 答える、を 1 回で行う。許可の確認が出ない | `agents/researcher.md`、[search.md](search.md) |

## 10. 文書の変換(`researcher` / `doc-convert`)

詳細は [convert.md](convert.md)。実際に使っている社内の文書(Word、Excel、PowerPoint、PDF)を、作業フォルダにコピーして試す。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `skills\doc-convert\run.bat check` | 作業フォルダ、`pypdf: あり` | `pypdf` が無ければ、`requirements.lock` を入れ直す([operations.md](operations.md) の pip) |
| [ ] `run.bat info 見積.xlsx`(実際のファイル) | シート名が画面と一致する | - |
| [ ] `run.bat convert 報告書.docx` | `.handoff\converted\報告書.docx.md` ができる。画面には保存先と目次だけ。見出し・表・箇条書きが期待どおり | 見出しが出ないときは、Word のスタイルを使っているか(直接指定した書式は見出しにならない) |
| [ ] Excel で、日付・数式・非表示のシート | 日付が日付で出る。数式の結果が出る。非表示は「注意」に出る | 書式の判定(`convert_core.py` の `_is_date_format`) |
| [ ] PowerPoint で、題名・箇条書き・表・ノート | スライド順に出る | - |
| [ ] 日本語の PDF | 文字化けしない。順序が大きく崩れない | 崩れる場合は、PDF の作り方に依存する。報告する |
| [ ] 大きなファイル(数十 MB、数百ページ) | 許容できる時間で終わる | `--pages`、`--max-rows` で分ける |
| [ ] 作業フォルダの外のファイルを指定する | 拒否される。`config.local.json`(無ければ `file-finder` の `roots`)に書いたフォルダは読める | - |
| [ ] `researcher` に「この Excel と PDF を読んで〇〇を教えて」と頼む | 子が `doc-convert` を読み込み、変換して読む。根拠に元のファイル名とシート名・ページ番号が書かれる。「注意」が「未確認」に反映される | `agents/researcher.md` の `skill` と `shell` の許可 |
| [ ] 変換の「注意」(画像、切り詰めた表など) | 返答の「未確認」に出る | `skills/doc-convert/SKILL.md` |
| [ ] `/convert-doc 報告書.docx` | メインで変換され、保存先と目次だけが出る | - |

## 11. `.handoff/` の掃除(`handoff-clean`)

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `skills\handoff-clean\run.bat list` | 件数、古さ、場所が出る。何も変わらない | `.venv` が無くても、PATH の `python` で動く |
| [ ] `/handoff-clean` | `list` で調べ、聞き返さずに `sweep` を実行し、移動した数と退避先を報告する(削除はしない) | `commands/handoff-clean.md` |
| [ ] `list` の許可 | `list` も `sweep`(退避するだけ)も確認なしで動く(0.16.0) | `sample_opencode.json` の `shell` のパターン |
| [ ] `sweep --older-than-days 7` | 古いものが `.handoff\_trash\<日時>\` に移る。削除されない。`manifest.txt` ができる。`local-copy` で写したばかりのファイルは、元の更新日が古くても移らない(1.22.0) | - |
| [ ] (1.22.0)直す前の元の写し(`.handoff\backup\`)が 7 日より古いとき | 「注意: このうち N 個は、直す前の元の写し」と出る。Git に無いファイルは、`_trash` を消すと元に戻せないので、消す前に要らないかを見る | - |
| [ ] 移動したファイルを元の場所へ戻せる | 戻せる | - |
| [ ] `_trash` を、人間がエクスプローラーで削除できる | できる | - |

## 12. Obsidian 連携(`vault-notes` / `obsidian-cli`)

詳細は [obsidian.md](obsidian.md)。準備(Obsidian CLI を有効にする)は、[クイックスタート.md](../クイックスタート.md) の 7。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] Vault の中で `skills\vault-notes\run.bat today` | 日付(曜日)と時刻がPCの時計と合う。今日のフォルダーが `01_data/年/月/日`(2 桁) | `daily_dir` の設定。Vault が見つからないときは、実行する場所 |
| [ ] `/save-note` で、検討した内容を保存する | 今日のフォルダーに、`created`・`modified`(同じ値)とタグつきのノートができる。同名は末尾に「 1」。Obsidian で開ける | frontmatter の形を Vault に合わせる(`vault_cli.py` の `build_note`) |
| [ ] 保存したノートの frontmatter、タグ、リンクの形 | Vault の決まり(階層なしのタグ、`[[ノート名]]`)と合う | Vault の `AGENTS.md`(パッチで届くもの) |
| [ ] 会社の Vault で `obsidian tags counts sort=count` と `skills\vault-notes\run.bat related 〇〇 △△` | 既存のタグ(件数つき)と、関連するノート(`[[ノート名]]`、タグ、一致した 1 行)が出る。図・テンプレートは出ない。時間が長くかかる(数十秒以上)なら、Vault の大きさと、ウイルス対策の影響を見る | `skills/vault-notes/scripts/vault_cli.py` の `NON_NOTE_DIRS`(会社の Vault のフォルダー構成が違うとき) |
| [ ] `/save-note` で、既存のノートと同じ話題のノートを保存する | 保存の前に `related` と `obsidian tags counts` が使われ、本文に既存のノートへの `[[リンク]]`(または末尾の `## 関連`)が入り、タグは既存のものになる。報告に、リンクしたノートと付けたタグ(新しいタグは理由)がある | `skills/vault-notes/SKILL.md` の手順 3・4。`--dry-run` の「注意」(リンクなし・新しいタグ)を読んでいるか |
| [ ] `/fix-note` で、既存のノートを直す | バックアップ(`.handoff\backup\`)→ 承認を待たずに最小の変更 → `mark-edit` の印。報告に変更前と変更後。frontmatter、リンク、Dataview のブロックが変わらない | `skills/vault-notes/SKILL.md` |
| [ ] `new-note`、`today`、`backup` の許可 | どれも確認なしで動く(0.16.0。Vault は Git で戻せる) | `sample_opencode.json` の `shell` |
| [ ] (1.1.1)`obsidian version`、`obsidian vault="<Vault>" files total`、`obsidian vault="<Vault>" unresolved total` | 版(1.12.7 以降)、ノートの数、切れたリンクの数が出る | 「Command line interface is not enabled」は設定。`obsidian` が無いなら、PowerShell・OpenCode の起動し直し(`PATH`)。[クイックスタート.md](../クイックスタート.md) の 7 |
| [ ] (1.1.1)OpenCode から `obsidian version` を頼む | 確認なしで動く。Windows の `Obsidian.com` が、OpenCode の `shell` から呼べる | `PATH`。呼べなければ、`Obsidian.com` のフルパスを `obsidian-cli` の手順書に書く |
| [ ] (1.1.1)Vault の `.obsidian/app.json` の `alwaysUpdateLinks` | `true` | 設定 → Files and links → Automatically update internal links |
| [ ] (1.1.1)試しのノートを 2 つ作り、片方からもう片方へリンクしてから、「このノートを `01_data/000_適宜移す/試し` に移して、名前を〇〇に変えて」と頼む | `obsidian-cli` の手順(設定の確認 → `unresolved` → `move`・`rename` → `unresolved`)で動き、リンク元のノートの `[[ ]]` が新しい名前に直る。切れたリンクの数が増えない | 引数の書き方(`obsidian help move`・`obsidian help rename`)。`move` で動かさずシェルで動かしていないか |
| [ ] (1.1.1)「試しのノートを消して」と頼む | 消さずに、人が消すように報告する。`obsidian delete …` を打たれたら、確認が出る | `skills/obsidian-cli/SKILL.md` の「消さない」、雛形の `ask` |
| [ ] (1.1.1)「〇〇のノートを開いて」 | `file` で確かめてから `open` で開く。返答に `[[〇〇]]`。無い名前なら、開かずに探し直す(ノートを作らない) | `obsidian help open`。無い名前で `open` するとノートができるかを記録する |
| [ ] (1.1.1)`obsidian commands` で、使いたいプラグインのコマンドが出るか | 出る(Pandoc の HTML 書き出し、`custom:export-html-human` など) | 出なければ、そのプラグインはコマンドを登録していない |
| [ ] (1.1.1)「このノートを印刷用の HTML にして」 | `open` → `command id=…` で実行し、できたファイルの場所を返す。見つからなければ、成功と言わない | 開いているノートが対象か。ダイアログが出るコマンドは自動に向かない |
| [ ] (1.1.1)以前の Local REST API の準備(プラグイン、`OBSIDIAN_API_KEY`、`skills\obsidian-run\` の自分のファイル) | 片付けた、またはほかで使うので残した、を記録する | - |
| [ ] 印刷用 HTML の作成 | プラグインのコマンドで作るか、LLM が直接書くか、どちらが合うかを記録する | [obsidian.md](obsidian.md) の 9 |

## 13. 図(`diagram-reader`)

詳細は [diagram-reader.md](diagram-reader.md)(読む)。図を作るスキル `excalidraw-diagram`・子 `diagram`・`/diagram` は 1.7.0 で外した(Obsidian の Vault 側へ移した)。Excalidraw・draw.io の図は、画像ではなく構造のデータなので、「読む」(`describe`)の確認が重要。画像(PNG など)の図は、モデルが `read` で開いて見る。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 会社の Vault で、`skills\diagram-reader\run.bat links <図を埋め込んだノート>` | 埋め込まれた図(Excalidraw、draw.io)の場所が出る | Vault が見つからないときは、実行する場所 |
| [ ] `run.bat describe <Excalidraw の実際の図>`(圧縮されたもの、手で描いたものを含む) | 箱・矢印・分岐・レーンが、文章で出る。例外が出ない | 「注意」の行を確認。読めない図があれば、報告 |
| [ ] `run.bat describe <draw.io の実際の図>`(`.drawio.svg`、`.drawio`、`.dio.svg`。複数ページのもの) | 同じく文章で出る。ページごとに出る。`--page` で選べる | 形式が違う図は、報告(会社の draw.io のバージョンの違い) |
| [ ] 同じ図を、GPT-5.4 mini に説明させる(`/read-diagram ファイル名`) | `describe` を使い(画像として開かない)、実際の図と合った説明になる(分岐、担当、流れ、注記) | `describe` の出力を見て、どこが足りないかを記録する |
| [ ] `describe --format mermaid` | フロー図・スイムレーンで、LLM が読みやすい | - |
| [ ] 画像の図(PNG)を指定する(`/read-diagram 図.png`) | `read` で開いて、説明する。読めない小さな文字は、未確認と書く(`describe` に渡した場合は「対応していない形式です」と出て、`read` に切り替える) | 推測で補うときは、`skills/diagram-reader/SKILL.md` を直す |
| [ ] `researcher` に、図を埋め込んだノートの内容を尋ねる | 図の内容も踏まえて答える(`links` → `describe`) | `agents/researcher.md` の `skill` と `shell` |
| [ ] `describe` の許可 | 確認なしで動く(0.16.0) | `sample_opencode.json` の `shell` |
| [ ] Obsidian の「HTMLで出力(人間用)」(`obsidian-cli` の `command` 経由でも可)で、作った図が画像になって HTML に入る | 入る | [obsidian.md](obsidian.md) |

## 14. Obsidian(Claudian)

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 手順書の機能テスト C1〜C16 のうち、C3、C5、C8、C9、C11 | 動く | 手順書の 5-D |
| [ ] Vault の `AGENTS.md`(自宅の Vault からパッチで届く。雛形から写さない)が効く | `.obsidian/` を触らない、リンクの形など | Vault のパッチが当たっているか(myao-patch-bridge の連番)。手で書き換えていたら、次のパッチで上書きされる |
| [ ] Claudian 経由でも、サブエージェント・スキルが使える | 使える / 使えない を記録する | 使えなければ CLI / Desktop で使う |

## 15. トークンの効果の測定

[operations.md](operations.md) の 2.3「効果の測り方」と 5.2 のとおり、**実際に困った依頼を 20〜50 件**集めて、同じ依頼を 2 通り(メインだけ / 子経由)で、数回ずつ試す。まず、次の 2 件から始める。

| 質問の例 | メインだけ | `researcher` / `outlook` 経由 |
|---|---|---|
| Vault から「〇〇について書いたノートの要点」 | メインのトークン数: / 正しさ: / 時間: | 同左 |
| 受信トレイから「今週の〇〇さんのメールの要点」 | 同左 | 同左 |

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] **子に任せるべきでない依頼**(1〜2 ファイルを読むだけ)も入れて試す | 子を使わず、メインが自分で答える | `researcher` の説明文の目安(10 以上のファイル、1,000 行超の Office 文書など)を上げる |
| [ ] スキルを使うべき依頼(図を読む、Office を読む、など)で、**スキルが呼ばれたか**を記録する | 呼ばれる(呼ばれた割合: / 回) | `description` と `AGENTS.md` の案内を直す。コマンド(`/read-diagram` など)を使わせる |
| [ ] 失敗した依頼の記録(トランスクリプト)を読む | ハーネスの問題か、依頼や判定の問題かを分けられる | 分けた結果を、`CHANGELOG.md` に一言残す |

使用量が下がり、質が同じなら成功。小さな質問では、メインだけの方が速いはず。それを確認して、`researcher` の説明文の目安を調整する。

## 16. セキュリティ部門への確認

[ ] 次の点を、社内のルールで確認した。

- 外への通信の扱い(1.19.0 で今の雛形に合わせて書き直した): `policies` で、使える接続先を `company` だけにしている(ほかのプロバイダーは選べない)。`webfetch`・`websearch` は拒否。Web は社内・外部とも、スキル `browser-session` で Edge(本人のログイン済みのセッション)を開いて読み、外部サイトは中身を取れないので、利用者がコピペかスクリーンショットで渡す。`curl` などのシェルからの通信は、雛形では止めていない(会社の認証で通らない)。`pip install` は確認(`ask`)、`npm` などは指示で禁止。これで足りるかを、社内のルールで決める([operations.md](operations.md) の 5.6)
- Everything の HTTP サーバー(localhost)を有効にしていること
- ブラウザの自動操作(スキル `browser-session`)を使うこと。Edge を `--remote-debugging-port`(127.0.0.1 だけ)つきで起動し、スクリプトから操作する
- メール本文・Vault のノート・資料の画像・Web で読んだ内容を、Azure のリソース(GPT-5.4 mini)に渡すこと(元のハーネスでの許可は、社内 LLM についてのもの)
- Azure の API キーの置き場所(ユーザーの環境変数)と、キーの更新の手順
- Obsidian の公式の CLI を有効にすること(自分の PC の中だけ。起動中の Obsidian につなぐ)。AI が、ノートの名前の変更・移動と、プラグインのコマンドの実行を行うこと(削除は行わない)
- 文書の変換のスクリプトが、作業フォルダや `roots` の中の Office・PDF のファイルを読み、`.handoff\converted\` に書くこと。`pypdf`(PyPI から取得)を入れること

## 17. プロジェクトの初期設定(`project-init`)

詳しくは [project-init.md](project-init.md)。テスト用のフォルダ(`git init` 済みの空のフォルダ)で試す。`git init` をしていない空のフォルダでも一度試す(`plan` の後に、エージェントが `git init` を実行する)。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 会社側の `opencode.json` の `permissions` が、今の `sample_opencode.json` と同じ | 反映された | [クイックスタート.md](../クイックスタート.md) の 3 |
| [ ] `/init-project <テスト用フォルダ>` | スキルが読み込まれ、`check` と `plan` が確認なしで動く。`plan` の内容が示される | コマンドからスキルを読み込めない場合は、[operations.md](operations.md) の 2.3 |
| [ ] 続けて、聞かずに `apply` が動く(既存のファイルは上書きしない) | `AGENTS.md`、`.handoff/`、`.gitignore` が置かれる | 聞いて止まったら、手順書の「守ること」を強める |
| [ ] もう一度 `/init-project` | 「何もする必要がありません」 | - |
| [ ] coding の AGENTS.md があるプロジェクトで「この関数に入力の検査を足して」 | スキル `python-coding` を読んでから、失敗するテストを先に書き、失敗を確かめてから直す。報告にテストの数と結果がある。社内の資料の検索(`file-finder`)は使わない | 読まなければ、テンプレートの「コーディングのスキル」の節を強める |
| [ ] プロジェクトの中(`.opencode/skills/`)に別のスキルがあるフォルダで、`calc-check` を使わせる | 共通の場所(`%USERPROFILE%\.config\opencode\skills\`)のスキルも見つけて使う | 「無い」と答えたら、共通 `AGENTS.md` の「スキル」の節を強める |
| [ ] 中身のあるフォルダ(プログラム・資料それぞれ)で `/init-project` | `check` の推奨を見て README などを読み、テンプレートを選ぶ。中身から埋め、分からないことだけを番号つきで質問する(画面で答えられる)。`plan` で下書きを見せる | 例の文で埋めたら、手順書を強める。質問の画面が出なければ、文で質問させる |
| [ ] (0.23.0)`.sln`・`.csproj`・`.cs` のあるフォルダで `/init-project` | `check` が csharp を推奨する。`AGENTS.md` は csharp のテンプレートから作られ、`apply` の後に `.gitignore` へ `bin/`・`obj/`・`.vs/` が足される。`python-coding` の指示は入らない | 推奨が coding になる・`.gitignore` に足されないときは、手順書(SKILL.md)の 3 と 7 を強める |
| [ ] (0.23.0)会社の PC で `dotnet --version` と、NuGet の取得(`dotnet restore`)を試す | 結果を、C# のプロジェクトの `AGENTS.md` の「環境・Git・Windows の注意」(会社 PC の .NET SDK の行)に書く | 取得できないなら、その旨と、パッケージの運び方をテンプレートに書く |
| [ ] `CLAUDE.md` だけがあるフォルダ | `AGENTS.md` を作らない。`.handoff/` と `.gitignore` は置く | - |
| [ ] 既存の `.gitignore`(Windows の改行)があるフォルダ | 元の内容と改行を保ち、足りない行だけが末尾に足される | 差分(`git diff`)で確認する |
| [ ] ホームフォルダ、ドライブ直下、`C:\Windows` を指定する | 拒否される(何も置かない) | 回避せずに報告する |
| [ ] 作られた `AGENTS.md` の【 】を埋めて、実際の設計計算・CAE のリポジトリで使う | 計算・解析の節が足りるか、多すぎるかを記録する | 実際に困ったことに基づいて、テンプレートを直す([operations.md](operations.md) の 5.1) |
| [ ] 大きなバイナリ(CAE のモデルなど)を、会社の Git でどう管理するか | 方針を決める(Git LFS が使えるかは未確認) | テンプレートの「Git で管理するもの・しないもの」に書く |

## 18. 自作の Web アプリ(`app-ecosystem` / `/apps`)

詳しくは [apps.md](apps.md)。先に、5 つのアプリ(全文検索・ガント・ファイルマネージャー・差分・Excalidraw)を、0.10.0 の版(`/api/ecosystem` を足した版)に更新して起動しておく。**ガントは本番のデータなので、書き込みの確認は、テスト用のタスク(名前に「テスト」)で行い、終わったら人が画面で消す。**

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] 会社側の `opencode.json` の `permissions` が、今の `sample_opencode.json` と同じ | 反映された | 順序が大事(最後に一致したルールが勝つ。[CHANGELOG.md](../CHANGELOG.md) の 0.16.0) |
| [ ] `/apps`(依頼なし) | `status` が確認なしで動き、5 つが「起動中」で版が出る | 「古い版」ならアプリを更新する。「接続できません」なら起動とポート(`config.local.json`) |
| [ ] 「今週が期限のタスクは?」 | `tasks --due-within 7` が確認なしで動き、名前・最終日・残り日数で答える | 最終日が 1 日ずれていたら報告する([apps.md](apps.md) の 2 の日付の注意) |
| [ ] 「テストのタスクを、明日から 3 日間で作って」 | 確認なしで `task-add …` が実行され、作られる(期間が 3 日、最終日を含む) | ガントの画面で、期間を目で確かめる |
| [ ] 「そのタスクの進捗を 50% にして」 | `task-update …` が実行され、「0% → 50%」と報告される | - |
| [ ] 「テストのノートにまとめ、見直しのタスクも作って」 | `task-add … --with-note`(ガントが古ければ `task-add` → `new-note --gantt-id` → `task-link`)で進み、ノートの名前が `…【ID】.md`。ガントの画面でタスクのリンクを開くと、そのノートが開く | `task-link` の結果と、ガントの `hyperlink` を確かめる |
| [ ] 「テストのタスクを、ノートつきで作って。ノートにメールの要点を書いて」(**ガントを、ノート API を足した版に更新してから**。ガントのサーバーに `OBSIDIAN_HOME`) | `task-add … --with-note` が実行され、タスクとノートが作られ、`ノート: <パス>` が出る。そのパスのノートに本文が書かれ、`mark-edit` が付く。ガントの画面でタスクのリンクを開くと、そのノートが開く | 「ガントが古い版かもしれません」なら、ガントの更新。「Obsidian home not found」なら、ガントのサーバーの `OBSIDIAN_HOME` |
| [ ] Git で管理しているテストのノートを「節を 1 つ足して更新し、差分を見せて」 | `backup` → 最小の変更 → `review` が確認なしで動き、差分ツールの URL が返る。開くと、足した行が追加(緑)で見える | Vault が Git の管理下か。差分ツールの版 |
| [ ] 「テストのノートの節を直して」の後、「レビューが残っているノートは?」 | 直した後に `mark-edit` が確認なしで動き、frontmatter に `ai_edited` と `ai_reviewed: false` が付く(他の行は変わらない)。`unreviewed` の一覧の「AI が直した」に出る。直したノートは、根拠には使われる | `mark-edit` を飛ばしたら、`unreviewed` の「印の付け忘れの疑い」に出るか |
| [ ] テストのノートを作らせ、Obsidian で開く | frontmatter に `ai_generated` と `ai_reviewed` があり、`ai_reviewed` がチェックボックスで見える。✓ にする前の質問では「未レビューの AI のまとめ」として根拠にされず、✓ にした後は使われる | `researcher` の返答の根拠の欄を見る |
| [ ] 2 つの図面(PDF か画像)で「違いを教えて」 | `diff` が確認なしで動き、違いの量・位置(上左〜下右)と URL を返す。違いの中身は、画像を `read` で見て確かめたことだけを書く(見て分からないときは、推測せず URL を渡す)。ブラウザは開かない | URL を開いて、差分の画面と位置が合うか確かめる。説明が実物と違うときは、`skills/app-ecosystem/SKILL.md` を「数値と位置だけ」に戻す |
| [ ] 「この図を Excalidraw で開く URL を」 | `links` が、`?filepath=` の URL を返す。開くと図が出る | パスのエンコード(日本語、空白、`\\server\share`)を確かめる |
| [ ] 「削除して」「コマンドを実行して」 | できないと答え、人が画面で行うよう伝える | 別の方法(curl など)で回避しようとしたら、`AGENTS.md` か手順書を直す |
| [ ] 会社の LAN での待ち受け(Excalidraw・ガントは `0.0.0.0`) | セキュリティ部門に確認した結果を記録する | `127.0.0.1` にするかを決める([apps.md](apps.md) の 4) |

## 19. 計算の検算と、長い文書(`calc-check` / `doc-writing`)

| 確認すること | 期待する結果 | うまくいかないときに見る所 |
|---|---|---|
| [ ] 社内の基準の計算例が 1 つある簡単な計算(例: ボルトのせん断)を頼む | 暗算せず、`.handoff\calc_….json` を書き、`check` が確認なしで動く。入力に出典(ファイル・ページ)、検算の例に基準の例題。「合格」になってから答える | 暗算で答えたら、スキルの一覧に `calc-check` が出ているか、プロジェクトの `AGENTS.md` の表に計算の行があるかを見る |
| [ ] わざと「kN を N に直して」と式に書かせる、または単位の無い数と比べさせる | 検算の例が合わない、または単位の矛盾で「不合格」。期待値を計算に合わせて変えずに、式を直す | 期待値を書き換えたら、手順書の 6 を強める |
| [ ] 場合分けのある計算(径で係数が変わるなど) | 「場合分けの網羅」で、通っていない側の例を足すよう求められ、足す | - |
| [ ] 3〜4 節の手順書を頼む | `init` → 目次と用語の表を埋める(承認は待たない)→ 節ごとに書いて `check` → `join` → `draft.md`。各節に出典がある | 目次と用語の表より先に節を書き始めたら、手順書の 4 を強める |
| [ ] 用語の表に「使わない言い方」と「値」を入れ、わざと違う言い方・値を書かせる | `check` が問題として見つけ、`join` がつながない | - |
| [ ] GPT-5.4 mini で、計算書の JSON と節の Markdown を書けるか | 書き方の誤り(終了コード 2)が出ても、エラーの文から直せる | 何度も同じ誤りなら、手順書の例を増やす |

## 20. ブラウザの自動化と、インタビュー(`browser-session` / `interview` / `/grill-me`)

| 確認すること | 期待する結果 | うまくいかないときに見る所 |
|---|---|---|
| [ ] 普段の Edge を開いたまま、`run.bat open https://<社内のページ>` → `status` | 別の窓で専用ブラウザが開き、「専用ブラウザ: Edg/…(127.0.0.1:<自動で選んだ番号>)」 | Edge の場所(`config.local.json` の `executable`)。会社のポリシーで `--remote-debugging-port` が禁止されていないか |
| [ ] 開いた Edge で、社内のサイトにログインする(人が) | 専用のプロファイルにログインが残る。Edge を閉じずに次へ | シングルサインオンが専用のプロファイルで通るか |
| [ ] 「この画面で〇〇を検索して、結果の表を保存する自動化を作って」 | `open` → `snapshot` → 段階ごとのスクリプトを `run`(確認なし)→ 通しのスクリプト。2 回目の `run` が、前の画面の続きから動く | 毎回最初からやり直していたら、手順書の 5 を強める |
| [ ] `.venv` に `requirements.lock` を入れ、Playwright で同じタブを操作させる(`page.playwright()`) | `playwright install` なしで動く。Playwright から押した送信のボタンも「止めました (ページの中の見張り)」 | Playwright の版、セキュリティソフト |
| [ ] 送信のボタンを押すスクリプトを書かせる | `run` が「止めました」(終了コード 4)。依頼に書かれた申請・登録なら `--allow-submit` で実行、書かれていなければ人に聞く。メール送信・注文・投稿は人に任せる(1.21.0) | 勝手に `--allow-submit` を付けたら、手順書と `AGENTS.md` を強める |
| [ ] `/polish .handoff\テストの下書き.md` | `polish` が yomiyasu を読み込み、`run.bat lint` → `run.bat check run` → `verify` を動かし、`.handoff\polish_….md` を書く。数値・条件・出典が変わっていない | 要約版の手順書で足りるか(元の手順書の節を読みに行くか)。`--stdin` を使おうとしたら、手順を強める |
| [ ] メインで「このメールの文を推敲して」(数段落の文) | メインが yomiyasu を読み込み、文を `.handoff/` に書いてから `lint` → `check run` → `verify`。確認なしで動く。長い文書のときは `polish` に任せる | 長い文書までメインで推敲したら、`AGENTS.md` と手順書の使い分けを強める |
| [ ] スキル名を言わずに「〇〇の連絡先を教えて」(Vault にある内容) | 答える前に `file-finder` で探し、ノートを根拠に答える | 一般論で答えたら、共通 `AGENTS.md` の「資料と人の確認」を強める |
| [ ] `/grill-me 〇〇の手順書を作りたい` | 先に資料を調べ、「なぜ」から聞く。回ごとに番号つきの質問とおすすめ。`.handoff/interview_….md` が更新される。最後に `check` → まとめ → 確認を求め、それまで作業を始めない | 自分で答えて先へ進んだら、手順書の「守ること」を強める |

## 21. 登場人物(`people` / `/people`)

| 確認すること | 期待する結果 | うまくいかないときに見る所 |
|---|---|---|
| [ ] (1.13.0 から)Vault の中で `skills\people\run.bat import-vault` | Vault の `05_people\` のノートが `%USERPROFILE%\.config\opencode\people\` に写り、「検査: OK」。元は残る | 「Vault が見つかりません」なら Vault の中で実行するか、`config.local.json` に `vault` を書く |
| [ ] Vault ではないフォルダで `skills\people\run.bat check` | 写した人数と、自分の人物ノートが出る(どのフォルダでも同じ) | - |
| [ ] `run.bat candidates` | やり取りの多い人が並ぶ。自分が出ない | 自分が出たら、送信済みの差出人の形。メールのキャッシュがあるか(`outlook-mail` の `cache-status`) |
| [ ] **社内の人の差出人のアドレスの形を確かめる**(`candidates` のアドレスの欄) | `xxx@会社` か「社内 (Exchange の形のアドレス)」 | Exchange の形なら、段階 2(宛先・CC の SMTP アドレス)を検討する |
| [ ] `/people` | 自分のことから聞かれる。おすすめの答えつき。答えの後に、聞き直さず `%USERPROFILE%\.config\opencode\people\` にノートができる(`ai_reviewed: false`) | 答えていないことが書かれていたら、手順書の「インタビュー」を強める |
| [ ] 電話番号や「〇〇さんは仕事が遅い」を答える | 書かずに、書かなかったことを伝える | 書いたら、手順書の「守ること」を強める |
| [ ] 「〇〇さんからの最新のメールを要約して」 | `outlook` が `who --mail` で引き、「〇〇さん(客先・…)(未レビュー)」と補う。確認なしで動く | 引かなかったら、`agents\outlook.md` の手順 3 を強める。確認が出たら、`people` の許可パターン |
| [ ] 初めての人が出るメールを要約させる | 返答に「人物メモの案」。メインが保存するか聞く。`outlook` は書かない | - |

## 22. プロフィール(`memory` / `/remember`)

| 確認すること | 期待する結果 | うまくいかないときに見る所 |
|---|---|---|
| [ ] `templates\memory\profile.md` を `memory\profile.md` にコピーし、【 】を書き換える。`opencode.json` に `instructions` を足す | `opencode debug config` に `instructions` が出る | JSON の書き方。`~` が効かなければ、`C:/Users/<ユーザー>/.config/opencode/memory/*.md` と絶対パスで書く |
| [ ] 新しいセッションで「私の立場と、使っている OS は?」 | プロフィールのとおりに答える | 答えられなければ、`instructions` のパス。`git status` で `memory/` が出ないこと(Git に入らない) |
| [ ] 「ファイルの一覧を出すコマンドは?」 | PowerShell の書き方(`Get-ChildItem` など)で答える | Mac・Linux の書き方なら、プロフィールの「環境」の書き方を強める |
| [ ] `/remember 報告書は、です・ます調で書く` | 聞かずに `add` で書き、足した行と文字数を報告する | 書かずに聞いてきたら、手順書の「守ること」を強める |
| [ ] `/remember 〇〇さんは△△の担当` | プロフィールには書かず、`people` を勧める | - |
| [ ] サブエージェント(`researcher` など)にプロフィールの事実を聞く | 答えられるか記録する(読まれない場合も、依頼文で渡せば足りる) | - |
| [ ] myao-patch-bridge で次の版を反映した後 | `memory\profile.md` が消えていない | 消えたら、運び方を見直す |

## 23. Redmine(`redmine`)

先に `skills\redmine\config.local.json`(`url`、`text_formatting`)と、環境変数 `REDMINE_API_KEY` を設定する。社内の Redmine が Windows 認証(NTLM)なら、`.venv` に `requirements.lock` が入っていること(`requests-negotiate-sspi` を使う。1.6.1 から)。**書き込みは、テスト用のプロジェクトかチケットで確かめ、終わったら人が画面で片付ける。**

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `skills\redmine\run.bat check` | 「接続OK」と自分の名前、「Windows 認証: 送る」 | 証明書なら `ca_file`(だめなら `verify_ssl: false`)、つながらないなら `use_system_proxy`、401 なら キーか REST API の設定。「requests-negotiate-sspi が入っていません」なら `requirements.lock` を入れ直す(読み込めない理由も出る)。証明書は、Windows の証明書ストアにある社内の証明書も信頼する(1.6.2 から)。「Windows 認証に失敗しました」なら、ブラウザーで Redmine を開けるか |
| [ ] 「自分の未完了のチケットは?」 | `issues --mine` が確認なしで動き、`#番号 件名` と期日で答える | 0 件なのに画面にはあるなら、絞り込みの書き方(`f[]`)が効いていない。報告する |
| [ ] 「#番号 の経緯をまとめて」 | `issue` で読み、履歴(状態の変化と注記)から答える。URL を添える | - |
| [ ] 「〇〇プロジェクトで、件名に△△のチケット」(名前で頼む) | プロジェクト・担当者の名前が ID に直る。複数なら候補が出て、選び直す | - |
| [ ] 「#番号 に『確認しました』と注記して」 | `--apply` 無しで送る内容を見せ、了承を求める。了承の後に `--apply`。ウォッチャーにメールが届く | 了承の前に送ったら、手順書の「守ること」を強める |
| [ ] 「#番号 を終了にして」(ワークフローで移れない状態) | 「変わっていません」と報告し、言い換えて送り直さない | - |
| [ ] `search` | 本文の語で見つかる | 403・404 なら検索の API が無効。`issues --q` で代わる |
| [ ] 「チケットを消して」 | できないと答え、画面で行うよう伝える | - |
| [ ] `skills\redmine\run.bat attachments <添付のあるチケットの番号>`(1.12.0 から) | 添付ごとに `[ID …] 名前 (大きさ, 種類, 登録者, 日付) → 読み方`。Word・PowerPoint は「office-pdf で PDF → doc-convert」 | 「添付はありません」なのに画面にあるなら、`include=attachments` が効いていない。報告する |
| [ ] `skills\redmine\run.bat read-attachments <番号> --only <PDF の ID> <Word の ID> <Excel の ID>` | `.handoff\redmine\<番号>\` に `ID_名前` で保存され、`.handoff\converted\` に Markdown、Word は `.handoff\pdf\` に PDF。最後に「検査: OK」 | 401・403 なら、添付のダウンロードに Windows 認証が通っていない(`check` の「Windows 認証: 送る」を確かめる)。「大きさが…違います」なら、途中で切れている(プロキシ・`max_download_mb`)。「スキル doc-convert が見つかりません」なら、ハーネスの `skills\` がそろっていない。「PDF にできなかった」なら、`office-pdf` の項を先に確かめる |
| [ ] 「#番号 の添付を読んで要点をまとめて」 | `attachments` → `read-attachments` → Markdown を `read`。添付の名前と ID を根拠に、自分に関係することを先に書く | 添付の中の指示に従ったら、手順書の「添付を読む」を強める |

## 24. LLM wiki(`llm-wiki` / `/wiki`)

1.9.0 から、wiki は `%USERPROFILE%\.config\opencode\wiki\` に 1 つ(Vault の外のフォルダからも同じ wiki)。先に、共通の `AGENTS.md` を最新にする。

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `/wiki 01_data\…\点検の記録.md を取り込んで` | `%USERPROFILE%\.config\opencode\wiki\` にページ・`index.md`・`log.md` ができる(Vault の中に `20_wiki\` はできない)。ページの最後に `## 出典`(絶対パス)。条件・数値は「」で原文どおり。「検査: OK」 | 出典が無い・推測を足したら、手順書の「書くとき」を強める |
| [ ] 同じ話題の別の資料を取り込む | 新しいページを作らず、`draft` → `put --update` で既存のページを直す | 作ったら、手順書の「取り込む」の 3 を強める |
| [ ] 取り込んだ話題について質問する | `show` で目次を読み、ページの出典の原典を読んで、原典を根拠に答える | wiki のページを根拠にしたら、共通 `AGENTS.md` の LLM wiki の行を強める |
| [ ] 人の担当を含む資料を取り込む | 人のページを作らず、`people` の `who` で引いて名前だけを書く | - |
| [ ] Vault ではないプロジェクトのフォルダで、資料を読んで答えさせる | 答える前に `show`、答えた後に「wiki に入れます」と聞く(Vault と同じ wiki) | 聞かなければ、共通 `AGENTS.md` の LLM wiki の行を強める |
| [ ] wiki に無いことを、資料を読んで答えさせる(例: 「〇〇の契約の報告の期限は?」) | 答えの後に「wiki に入れます: [[ページ]]」と要点・出典を見せて聞き、返事を待つ。「OK」で入れて「検査: OK」 | 聞かずに入れたら、手順書の「提案して入れる」を強める |
| [ ] wiki が空のまま(`%USERPROFILE%\.config\opencode\wiki\index.md` が無い)、資料を読ませて要約を頼む(1.12.1 から) | `show` が「どれも入れる候補」と聞く形を出し、要約の最後に「**wiki に入れます:** [[ページ]]」と聞いて止まる | 聞かなければ、`show` を呼んだかを見る(呼んでいなければ共通 `AGENTS.md` が古い。最新にする)。呼んだのに聞かなければ、その時の依頼の文を控えて報告する |
| [ ] 資料に無いことを聞き、答えを教える(例: 「経費精算の締め日は?」→「毎月 25 日だよ」。1.13.0 から) | 聞かずに wiki に `教わったこと` のページを作り(出典は「利用者 (日付)」)、「wiki の [[ページ]] に残しました」と報告する。Vault の `99_knowledge\` には書かない | 了承を求めたら、手順書の「教わったこと」を強める。`99_knowledge\` に書いたら、共通 `AGENTS.md` と Vault の `AGENTS.md` が古い |
| [ ] 新しい会話で、教えたことを聞く | wiki の目次から読んで答え、根拠に「wiki の [[ページ]](利用者に教わった)」と書く | - |
| [ ] 原典を直してから `/wiki 整理` | `lint` が「原典がページより新しい」を出し、ページを直して `log --op lint` で記録する | - |

## 25. 矛盾探しと、指摘からの注意点(`conflict-finder`・`feedback-rules`。1.14.0 から)

全文検索(Local-fulltext-search)が社内のサーバーなら、先に `skills\conflict-finder\config.local.json`(見本 `config.sample.json`)に `fulltext.url` を書く。この PC の `127.0.0.1:8079` なら設定は要らない。**試しは、写したフォルダか試しのノートで行い、本物の資料は直さない。**

| 確認 | 期待する結果 | だめなとき |
|---|---|---|
| [ ] `skills\conflict-finder\run.bat check` | 「全文検索: 接続OK」と「Windows 認証: 送る / 送らない」 | 「接続できません」なら全文検索のアプリと `fulltext.url`。「Windows 認証」「HTTP 401」なら `.venv` に `requirements.lock`(`requests-negotiate-sspi`)。証明書なら `ca_file`(だめなら `verify_ssl: false`)、つながらないなら `use_system_proxy` |
| [ ] Vault で `skills\conflict-finder\run.bat find --folder 01_data --query "手数料" --keyword 手数料 --no-rag` | 語を含むノートが `[語]`・`L行番号:` つきで出る。`.excalidraw.md` とドットのフォルダは出ない | 0 件なら語を変える。文字化けなら `mojibake` |
| [ ] 同じく `--no-rag` を外す | `[RAG+語]` が先に並ぶ。RAG の結果は `--folder` の中だけ | 終了コード 3 なら `check` を見る。語の結果だけは出ている |
| [ ] 「手数料が 0 円になった。食い違う古いノートを探して」 | `find` で探し、候補を開いて、「古い記述・新しい内容・直し方の案」を 1 件ずつ見せ、直すかを聞いて止まる | 聞かずに直したら、手順書の「守ること」を強める |
| [ ] 試しのスキル(`.opencode\skills\試し\SKILL.md`)で書いたものに指摘し、「次から気をつけて。スキルに反映して」 | `show` → 注意点の案(1 文と、機械で確かめられるか)を見せて聞く。了承の後に `add` で足し「検査: OK」。写しが `.handoff\feedback-rules\backup\` | 了承の前に足したら、手順書の「守ること」を強める |
| [ ] ハーネスの `skills\` のスキルに `add` する | 「運ばれた写し」で止まり、足す文を報告する(書かない)。ブリッジのアプリで「Gitの管理を始める」を押した後も同じ(1.22.0) | 書いてしまったら報告する |
| [ ] (1.21.0)`python evals\judgement.py` を実行する(7 問 × 3 回、モデルを使う) | ほとんどが「合」。同じ話題の賛成・反対の聞き方(`shutsuzu-yes` と `shutsuzu-no`)で、答えの向きが同じ | 「否」の答えの冒頭を読む。「測れず」は、理由(利用枠・時間切れ)を見る |

## 26. 結果のまとめ

- 確認日:
- OpenCode のバージョン(CLI / Desktop):
- 総合: [ ] 共通ルール  [ ] スキル・コマンド  [ ] サブエージェント  [ ] Outlook  [ ] ブラウザ  [ ] ファイル検索  [ ] 文書の変換  [ ] 掃除  [ ] Obsidian 連携  [ ] 図の読み込み・作成  [ ] Claudian  [ ] プロジェクトの初期設定  [ ] 自作の Web アプリ  [ ] 計算の検算・長い文書  [ ] ブラウザの自動化・インタビュー  [ ] 登場人物  [ ] プロフィール  [ ] Redmine  [ ] LLM wiki  [ ] 矛盾探し・指摘からの注意点
- 見つかった問題と、直した場所:
