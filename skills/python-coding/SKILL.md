---
name: python-coding
description: 【Python・表】Pythonの作成・修正・レビュー、Excel・CSVの集計・加工、.venv・pip install の前に必ず読む手順
---

# Python のコーディング

公開されている Python のスキル(`references/sources.md`)の共通点を、会社の環境(Web はブラウザのスキルだけ、Windows、`.venv` と pip、Azure の GPT-5.4 mini)に合わせてまとめたもの。プロジェクトの `AGENTS.md` と食い違うときは、プロジェクトに従う。

## 進め方

1. **読む。** `README.md`、`pyproject.toml` / `requirements*.txt`、変える所の周りのコードとテストを読む。既存の書き方(名前、構成、テストの形)に合わせる。Git で管理していないフォルダなら、直すファイルの写しを先に `.handoff/backup/` に残す(日時つき。戻せるように)。
2. **テストを先に書く(必ず)。** ファイルにするコードは、使い捨てのスクリプトも含めて、次の順で書く。
   1. 期待する入力と出力(正常・境界・誤り)をテストに書く。実装はまだ書かない。
   2. テストを実行して、**失敗することと、失敗の理由**(まだ実装していない・不具合が再現した)を確かめる。綴りや `import` の誤りで落ちているなら、テストを直す。
   3. **テストを変えずに**、通るまで実装を直す。テストの方が誤りだと分かったときだけ直し、何が誤りだったかを報告に書く。
   4. 全部のテストを通してから、動作を変えずに整える。

   不具合の修正は、症状を再現するテストから始める。テストの無いコードを直すときは、先に、直す所の今の動きをテストにする。
3. **小さく変える。** 1 つの変更で 1 つのこと。依頼の外のリファクタリング・整形・名前の変更はしない。
4. **確かめる。** 下の「動かす」の形で「確かめる」を実行し、本物の入力(大事なファイルなら写し)で 1 回動かして、出力を見る。報告に、テストの数と結果、動かしたコマンドを書く。実行できなかったものは「未実行」と書く。

## 書き方

- **表は pandas・NumPy、ほかは標準ライブラリを先に使う。** ほかのパッケージを足すのは、標準ライブラリでは無理なときだけ。足したら報告し、バージョンを固定して `requirements` に書く(手順は下の「仮想環境とパッケージ」)。
- **型ヒントを、すべての関数の引数と戻り値に付ける。** `list[str]`、`dict[str, float]`、`X | None` の形(3.10 以降。古い Python なら `from __future__ import annotations`)。`Any` は避ける。まとまったデータは `dataclass` にする。
- **関数は小さく、1 つの仕事。** 計算(入力から値を返すだけ)と、入出力(ファイル、画面、ネットワーク)を分ける。計算の関数はテストしやすくする。グローバルな状態を書き換えない。
- **名前:** 関数・変数は `snake_case`、クラスは `CapWords`、定数は `UPPER_CASE`。**単位は名前かコメントに書く**(`length_mm`、`force_n`)。
- **ファイルの先頭に、日本語の docstring で仕様を書く**(何をするか、入力、出力、使い方、書き込む場所)。**docstring とコメントは日本語。** 関数の docstring に、何を受け取り何を返すか、単位、出す例外を書く。コメントは「なぜ」を書く(「何をしているか」はコードで分かるようにする)。
- **例外:** 具体的な例外型を出し、具体的な型で受ける。`except:` と `except Exception: pass`(握りつぶし)は使わない。入力は早めに検査し、何が悪いかが分かる言葉で `raise` する。
- **ログと出力:** 調べるための出力は `logging`。`print` は、CLI の結果を出すときだけ。`main` の最初で `sys.stdout.reconfigure(encoding="utf-8")` を呼ぶ(Windows の標準出力は cp932 で、化けるか `UnicodeEncodeError` で落ちる)。直接動かすときは `python -X utf8 …`(`-c` の 1 行も)。
- **ファイル:** パスは `pathlib.Path`。`open()`・`read_text()`・`write_text()` には **必ず `encoding="utf-8"` を付ける**(Windows の既定は cp932 で、文字化けや失敗の元になる)。`with` で開く。**書くファイルは UTF-8**(Excel で開く CSV は `utf-8-sig`)。読むファイルが Shift-JIS なら `encoding="cp932"` で読む。Shift-JIS のファイルそのものを直すときは、先にスキル `mojibake` の `utf8` で変える。文字コードが分からないときは `check` で調べる。大事なファイルを上書きする処理は、一時ファイルに書いてから置き換えるか、先に確認する。
- **パスを決め打ちしない。** フォルダは引数か設定で受け取る。区切り文字を文字列で組み立てない(`Path` の `/` を使う)。
- **外部コマンド:** `subprocess.run([...], check=True, timeout=…)` の形。`shell=True` は使わない。
- **数値:** 浮動小数点の比較は `math.isclose`(テストは `pytest.approx` か `assertAlmostEqual`)。お金や桁を厳密に扱う値は `decimal.Decimal`。換算の係数は、名前を付けた定数にして出典を書く。
- **コマンドライン:** `argparse` と `if __name__ == "__main__":`。パッケージの中は `python -m パッケージ.モジュール` で実行する。
- **秘密:** パスワード・API キーをコードやテストに書かない。`.env` を Git に入れない。
- **HTTP で通信するなら、下の「社内への HTTP 通信」に必ず従う**(社内のサーバーは Windows 認証で守られていることが多い)。

## 動かす(終わってから答える)

**プログラムは、このスキルの `run.bat`(Mac は `run.sh`)で、作業フォルダから動かす**(`python` に渡すのと同じ引数)。終わるまで途中の出力を見せない。Python は、作業フォルダの `.venv`、無ければハーネスの `.venv`(pandas・NumPy・openpyxl 入り)を使う。

```
<スキルのフォルダ>\run.bat 集計.py 受注.xlsx
<スキルのフォルダ>\run.bat -m unittest test_集計
```

- **最後の行に「検査: OK」が出るまで、結果を答えない。** 時間切れ・「検査: NG」のときは「未完了」と伝え、途中の値を書かない。
- 道具の時間切れは 2 分。長くかかりそうなら、最初から `timeout` を延ばす(600000 = 10 分)。切れたら、延ばしてやり直す。裏(background)では動かさない。
- 結果は、プログラムの最後に 1 回だけまとめて出す。最後の行は `完了: 入力 N 行 → 出力 M 行`。元の表の行数・合計と合うかを確かめてから答える。

## 表の処理(Excel・CSV)

見本は `references/table_example.py`(読む → 列の型を確かめる → 結合 → 集計 → 照合 → 最後に出す)。まねして書く。

- **pandas・NumPy の列ごとの計算で書く。** 条件は `np.where`・`loc`、集計は `groupby`、突き合わせは `merge(validate=…)`、累計は `cumsum`、前の行との差は `shift`。
- **for 文は、複数のファイルやシートを順に開くときだけ。** `iterrows`・`itertuples`・`iter_rows`・`apply(axis=1)`・`csv.reader` で行を回さない。前の行の結果で次が決まり、列の計算で書けないときだけ、`# 1 行ずつ: 理由` と書いて使う。
- 数字でない値・空・重複・相手の無い行は、件数と行を示して止める(黙って 0 にしない・捨てない)。品番などは `dtype=str` で読む。

## 社内への HTTP 通信(Windows 認証)

**`requests` は API を使うときだけ**(Redmine の REST API など)。Web ページの中身は、スキル `browser-session`(ブラウザ)で取る(`requests` で取ると、会社の認証で通らない)。

会社の Web サーバー・API(Redmine など)は、Windows 認証(NTLM / Kerberos)で守られていることが多い。API キーだけで呼ぶと 401(`WWW-Authenticate: NTLM` / `Negotiate`)になる(ブラウザーはログイン済みなので通る)。`requests` などで HTTP を使うコードは、**はじめから次の形で組む**。手本はスキル `redmine` の `scripts/redmine_core.py`(会社で確かめた形)。

1. **共通部品を使う。** このスキルの `references/windows_http.py` をプロジェクトにコピーし(ハーネスから import しない。場所が PC ごとに違う)、`open_session(...)` の `request()` で送る。自分で `requests.get()` を直接呼ばない。
   ```python
   from windows_http import WindowsAuthError, open_session

   with open_session(verify_ssl=設定.verify_ssl, ca_file=設定.ca_file, use_system_proxy=設定.use_system_proxy) as http:
       resp = http.request("GET", url, headers={"Accept": "application/json"})
   ```
2. **Windows 認証は Windows だけ。** `requests-negotiate-sspi` の `HttpNegotiateAuth()`(引数なし。いまログインしている Windows のアカウント)を付ける。読み込めない Mac では付けない。**読み込めない理由は黙らず出す**(Windows で pywin32 の DLL が読めないなど。`except ImportError` だけでなく `Exception` で受け、理由をログと 401 の説明に出す)。黙って付けずに送ると、原因の分からない 401 になる。
3. **証明書(`verify`)は要求ごとに渡す。** 既定は確かめる。社内の証明書は、`ca_file`(PEM のパス)か、Windows の証明書ストア(共通部品が certifi に足して使う。requests は certifi しか見ないため)。確かめない(`verify=False`)のは設定で明示したときだけで、そのことを利用者に知らせる。Session に付けるだけだと、環境変数 `REQUESTS_CA_BUNDLE` に上書きされる。
4. **プロキシ**は requests の既定(環境変数と Windows のプロキシ設定)。設定で使わないこともできるようにする(`use_system_proxy`)。
5. **設定・パッケージ・テストの決まりは、書く前に `references/windows_http.md` を読む**(`requests-negotiate-sspi` を `requirements` に書く、キーは環境変数から、テストは偽のセッションで)。

## テスト

- 置き場所は `tests/test_*.py`。`pytest` が入っていれば `pytest`、無ければ標準の `unittest`(プロジェクトに合わせる)。
- 1 つのテストで 1 つの振る舞い。名前で何を確かめるかが分かるようにする(日本語の名前でもよい)。
- 正常な値だけでなく、境界の値(0、空、最大)と、誤った入力(例外が出ること)も確かめる。
- ファイルを使うテストは、一時フォルダ(`tmp_path`、`tempfile`)の中だけで行う。ネットワーク・本番のデータ・ユーザーのフォルダに触れない。
- 計算のテストの期待値は、手計算・既知の解・規格の例から取り、テストに出典を書く。実装を動かした結果を、そのまま期待値にしない。
- テストを通すために、テストを消す・弱める・`skip` することはしない(必要なら理由を示して確認する)。
- 使い捨てのスクリプトのテストは、同じフォルダの `test_名前.py` に置く(`.handoff/` の中でもよい)。`python -c` の 1 行の確認に、テストは要らない。
- 画面の操作・Outlook・Office のように、テストでは動かせない所は薄くする。入力の解釈・計算・データの組み立てを関数に分けてテストし、操作の部分は実際に動かして確かめ、報告に書く。

## 確かめる

```
.venv\Scripts\python -m pytest            (Mac は .venv/bin/python。無ければ -m unittest discover -s tests)
.venv\Scripts\python -m ruff check .      (入っているときだけ)
.venv\Scripts\python -m mypy .            (入っているときだけ)
.venv\Scripts\python -m compileall -q .   (ruff・mypy が無いときの最低限の構文チェック)
```

- プロジェクトの `AGENTS.md` にコマンドがあれば、それを使う。
- `uv` は、プロジェクトで使っているときだけ使う(会社の PC に入っているとは限らない)。
- 失敗を `# type: ignore` や `# noqa` で隠さない(どうしても要るときは、理由をコメントに書く)。

## 仮想環境とパッケージ

- 会社の PC では、`pip install` が使える(接続先は PyPI に直接)。`npm` など `pip` 以外の導入は、会社の決まりで禁止。

### 仮想環境(`.venv`)

1. プロジェクト直下に `.venv/` があるか確認する。なければ作る(標準ライブラリだけで書く使い捨てのスクリプトなら、作らずに `python` で動かす)。

   ```
   python -m venv .venv
   ```

2. 実行は、有効化せず、venv の Python を直接指定する。
   - Windows: `.venv\Scripts\python スクリプト名.py`
   - Mac: `.venv/bin/python スクリプト名.py`
3. `.venv/` が `.gitignore` に入っていることを確認する。なければ足す。
4. 作れないときは、止めて報告する(システムの Python には入れない)。

### ハーネス自身のスクリプトの `.venv`

Outlook やファイル検索のスキルのスクリプトは、ハーネスのフォルダ(`.config\opencode\`)直下の `.venv` で動く(各スキルの `run.bat` がここを探す)。ここは、プロジェクトの `.venv` とは別。作り方は、ハーネスのフォルダで次のとおり。パッケージは `requirements.lock` にあるものだけを入れる。

```
python -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r requirements.lock
```

### パッケージを追加する

1. 標準ライブラリで足りないかを、先に考える。
2. 会話で聞かずに入れてよいのは、次のどちらかだけ(実行のときに OpenCode が確認を出すのは、設定のとおり。断られたら、入れずに報告する)。
   - プロジェクトの `requirements.txt`(または `requirements.in`)にすでにあるパッケージ
   - ユーザーが名前を指定したパッケージ(表に使う pandas・numpy・openpyxl は、指定済み)
3. ほかのパッケージが要るときは、名前・バージョン・理由を示して聞く。自分で思いついた名前を、聞かずに入れない(実在しない名前や、似た名前の別のパッケージのことがある)。
4. バージョンを指定して、venv の中に入れる。

   ```
   .venv\Scripts\python -m pip install パッケージ名==バージョン
   ```

5. `requirements.in`(または `requirements.txt`)に、名前とバージョンを書き足す。入れたものは、報告にも書く。
6. 接続先(`--index-url`、`--extra-index-url`)をコマンドで指定しない。接続先は、会社の PC の設定(`pip.ini` や環境変数 `PIP_INDEX_URL`)に従う。

### 守ること(パッケージ)

- システムの Python にパッケージを入れない。
- `requirements` に書かずに、パッケージを入れない。
- できなかったこと(接続できなかった、など)は、そのまま報告する。別の方法で回避しようとしない。

## しないこと

- 依頼の外のファイルの変更、ついでの整形。
- lint を通すために、使われている公開の関数・引数を消す。
- 動いているかを確かめずに「直りました」と報告する。
