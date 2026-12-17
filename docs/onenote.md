# OneNote のキャッシュ(スキル `onenote-cache`)

OneNote を直接操作せず、**書き出した結果を SQLite に同期し、その DB を正本として探す・読む**(1.16.0)。Outlook のメールのキャッシュ(`outlook-mail`)と同じ考え方。Windows 専用。

## 全体の流れ

```
OneNote(デスクトップ版)
   │  COM(OneNote.Application)。読むだけ
   ▼
onenote_export.ps1 ─ 32bit の Windows PowerShell(%WINDIR%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe)
   │  hierarchy.xml(ノートブック・セクション・ページと更新日時)
   │  pages\NNNNN.xml(新しいページと、変わったページだけ。GetPageContent、画像のデータは含めない)
   │  exported.tsv(ページごとの成否)・result.json(全体の成否)
   ▼  %USERPROFILE%\AI_DB\onenote-export\(同期のたびに作り直す)
onenote_cache_cli.py(sync) ─ 取り込み(差分更新)
   ▼
%USERPROFILE%\AI_DB\onenote-cache.sqlite3(正本)
   ▲
search / show / status / changes(OneNote は動かさない)
```

- 32bit の PowerShell で書き出すのは、利用者の決めた前提(会社の Office の COM に合わせる)。書き出しのスクリプトは ASCII だけで書く(Windows PowerShell 5.1 は BOM の無いファイルを日本語の文字コードで読むため)。日本語の説明は Python の側で出す。
- 書き出しは読み取りの呼び出し(`GetHierarchy`・`GetPageContent`)だけ。OneNote のページは変えない。

## 差分更新

1. `sync` は、DB が知っているページの ID と更新日時(`lastModifiedTime`)を `known.tsv` に書き、書き出しに渡す。
2. 書き出しは、知らないページと、更新日時が違うページだけを書き出す(`sync --full` は全部)。
3. 取り込みは、階層の全ページと DB を突き合わせる。

| 状態 | 扱い |
|---|---|
| 書き出された・DB に無い | 追加 |
| 書き出された・中身が違う | 更新 |
| 書き出された・中身が同じ(`--full` のとき) | 変わらず(場所が違えば移動) |
| 書き出されていない・更新日時が DB と同じ | 変わらず(場所が違えば移動として直す) |
| 書き出しに失敗した | 前の内容を残し、古い印(`stale`)を付ける。次の `sync` では知らないページとして書き出し直す |
| DB にあるが階層に無い(ノートブックは開いている) | 削除 |
| DB にあるが、そのノートブックが階層に無い(OneNote で開いていない) | **消さずに残す**。「見つからないノートブック」として知らせる |
| ごみ箱のページ | 同期しない(あれば削除として扱う) |

- 同期ごとに `sync_runs`(件数)と `changes`(追加・更新・移動・削除・失敗したページ)に記録する。`changes` で直近の差分を見られる。
- 書き出しが失敗したとき(OneNote が無い・一覧を取れない・時間切れ)は、DB を変えずに終了コード 3 で止まる。

## 本文と、本文なしのページ

- 本文は、アウトラインの段落を、字下げ(2 文字ずつ)・箇条書き(`- `、番号つきは番号)・改行を保った文字にする。表は Markdown の表。HTML のタグは外す。
- 画像の文字は、OneNote が付けた OCR(`OCRText`)があれば `ocr_text` に入れ、検索の対象にする(読み違いがある)。

| 本文の種類 | 条件 | 検索 | `show` |
|---|---|---|---|
| `text`(文字あり) | 本文に文字がある | ページ名・本文・画像の文字 | 本文 |
| `image_only`(画像だけ) | 文字が無く、画像がある | ページ名・画像の文字 | 「本文なし(画像だけのページ。画像 N 枚 …)」と OCR の文字 |
| `other_only`(手書き・添付だけ) | 文字・画像が無く、手書きか添付がある | ページ名 | 「本文なし(手書き N・添付 N …)」と添付の名前 |
| `empty`(空) | 何も無い | ページ名 | 「本文なし(空のページ)」 |

`search --kind image_only` などで、本文なしのページを一覧できる。

## DB

`%USERPROFILE%\AI_DB\onenote-cache.sqlite3`(環境変数 `OPENCODE_ONENOTE_CACHE` で変えられる)。ページの本文が入るので、リポジトリや作業フォルダには置かない。

| 表 | 中身 |
|---|---|
| `pages` | ページ ID・短い ID(`p` + 6 桁)・ノートブック・セクション(グループは `/` で区切る)・ページ名・作成日時・更新日時(UTC)・本文・画像の文字・本文の種類・画像/手書き/添付の数・添付の名前・検索用にそろえた文字(全角半角・大文字小文字)・古い印 |
| `sync_runs` | 同期ごとの日時・方式(差分・全部・取り込みだけ)・件数 |
| `changes` | 同期ごとに変わったページ |
| `meta` | 窓口の版など |

`pages` には、OneNote でそのページを開くリンク(列 `link`。書き出しの `GetHyperlinkToObject`)も入る(1.17.0。古い DB は開いたときに列を足す。取れなければ空で、前のリンクを残す)。`show` は「OneNote で開く: リンク」を出す。

**検索アプリ向けの窓口:** ビュー `search_documents`(1.17.0)。ローカルの検索アプリ(Local-fulltext-search)が読み取り専用で読む。列は Outlook と同じ `doc_id, kind, alias, title, place, updated_at, detail, body, link, content_kind, search_text`(`place` は「ノートブック / セクション」、`detail` は本文なしの印、`body` は本文と画像の文字(OCR)、`updated_at` は UTC)。表の列を変えるときは、このビューも合わせる(版は meta `search_view`)。

## ハーネスの DB の置き場所(AI_DB)

1.16.0 で、ハーネスの DB を全部 `%USERPROFILE%\AI_DB\` に置くことにした(利用者の依頼)。

| DB | 場所 | 以前の場所 |
|---|---|---|
| Outlook のメールのキャッシュ(`outlook-mail`、`people` が読む) | `AI_DB\outlook-mail-cache.sqlite3` | `%LOCALAPPDATA%\opencode-harness\`(初回に自動で移す) |
| OneNote のキャッシュ | `AI_DB\onenote-cache.sqlite3` | (新規) |

Outlook の移動の記録(`outlook-moves.jsonl`)は DB ではないので、`%LOCALAPPDATA%\opencode-harness\` のまま。

## 確かめたこと・確かめていないこと

- **確かめた(Windows 11、2026-12-17):** 書き出しの結果の見本(テストの中で作る)で、同期(初回・差分・追加・削除・移動・失敗・開いていないノートブック・`--full`・取り込みだけ)、検索、本文の出力、状態、差分の一覧(38 件のテスト)。本物の 32bit PowerShell で書き出しのスクリプトを動かし、OneNote の無い PC では `no_onenote`(32bit)で止まること。
- **確かめていない:** OneNote のある PC での書き出し(`GetHierarchy`・`GetPageContent`・`GetHyperlinkToObject` の呼び出しと、実物の XML の形)。この PC にデスクトップ版の OneNote が無いため。会社の PC で `sync` → `status` → `search` を試す。
