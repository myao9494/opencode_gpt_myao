---
name: office-pdf
description: 【Word/PowerPoint→PDF】会社のOfficeでPDFにする(スライドはPNGにも)。元は変えずコピーを読む。Windows専用
---

## コマンド早見表

| 目的 | コマンド(`run.bat` / Windows専用) |
|---|---|
| Word・PowerPoint を PDF にする | `pdf <ファイル>` |
| PowerPoint をスライドの画像(PNG)にもする | `pdf <ファイル.pptx> --slides-png` |
| この PC で使えるか | `check` |

## 前提

- 会社の Windows PC の Word・PowerPoint を、Python(pywin32)から動かす。Mac・Linux では動かない(文字だけなら、スキル `doc-convert` で直接読む)。
- 対応: Word(`.docx` `.docm` `.doc` `.rtf`)、PowerPoint(`.pptx` `.pptm` `.ppt`)。古い形式も Office が開ければ PDF にできる。**Excel は対象外**(表として、スキル `doc-convert` で読む)。
- 実行: 作業フォルダのまま `<スキルのフォルダ>\run.bat 引数`。`cd` しない。`.venv` が無いというエラーが出たら、作業を止めて、そのまま報告する。
- **元のファイルは開かない・変えない。** 作業用のコピー(`.handoff/pdf/_work/`)を読み取り専用で開き、PDF に書き出して、保存せずに閉じる。マクロは動かさない。人が開いている PowerPoint・Word の文書は閉じない。
- 書くのは `.handoff/pdf/` だけ。同じ名前があれば `_2` を付け、上書きしない。外へは何も送らない。

## 使い方

```
run.bat pdf 報告書.docx
run.bat pdf 工程表.pptx --slides-png
run.bat check
```

- 画面には、PDF の場所、ページ数、取れる文字の量、注意が出る。PDF の中身は、スキル `doc-convert` の `convert <PDF>` で読む(PDF は `read` で開けない)。
- `--slides-png` は、スライドを 1 枚ずつ `.handoff/pdf/<名前>_スライド/slide_001.png`(幅 1600)にする。図・写真・レイアウトを見たいスライドだけを `read` で見る。
- 1 つの文書が 300 秒で終わらなければ打ち切る(Office のダイアログで止まったとき。パスワード付きの PowerPoint など)。`--timeout 600` で延ばせる。
- ほかのスクリプトから呼ぶときは `--json`(結果を 1 つの JSON で出す。`pdf`、`slides`、`pages`、`text_chars`、`empty_pages`、`check`、`exit_code`、`error`)。

## 結果の読み方

- **最後の行の「検査: OK / NG」を見る。** PDF の形、(pypdf があれば)ページ数と文字の量、スライドの画像の形と枚数、元のファイルが変わっていないことを機械的に確かめた結果。NG(終了コード 6)なら、やり直さずに、その行をそのまま報告する。
- 「文字がほとんど取れないページ」が出たら、そのページは図・写真だけか、画像だけの PDF。その部分は、スライドの画像(`--slides-png`)を `read` で見るか、未確認と書く。OCR はしない。
- PDF にできると「文字が読めた」ことは分かるが、**内容が正しく変換されたか(数値・表・図の位置)は分からない。** 大事な数値は、元の文書で人に確かめてもらう。

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| 「Windows の Office が要ります」(終了コード 3) | この PC では使えない。スキル `doc-convert` で直接読み、「PDF にしていない」と書く |
| 「PDF にできませんでした」(終了コード 5) | 壊れている、パスワード付き、Office が入っていない、など。ほかの文書の作業は続け、この文書は `doc-convert` で直接読む。理由をそのまま報告する |
| 「打ち切りました」 | Office がダイアログで止まった。Office が残っていたら、人にタスクマネージャーで閉じてもらう |
| `check` で「Word.Application: なし」 | その Office が入っていない。報告する |
| 「pywin32 がありません」 | ハーネスの `.venv` に `requirements.lock` を入れる必要がある。報告する |

できなかったことは、そのまま報告する。別の方法で回避しようとしない。

## 会社の PC で確かめる

1. `run.bat check` で、pywin32・Word・PowerPoint が「あり」になること。
2. 手元の短い Word と PowerPoint で `run.bat pdf <ファイル>` と `run.bat pdf <ファイル.pptx> --slides-png` を実行し、「検査: OK」と、`.handoff/pdf/` の PDF・PNG を開いて見た目を確かめる。
3. 実行の前後で、元のファイルの更新日時が変わっていないこと、元のフォルダに `~$` で始まるファイルが残っていないこと。
4. PowerPoint を 1 つ開いたまま実行して、その PowerPoint が閉じられないこと。
