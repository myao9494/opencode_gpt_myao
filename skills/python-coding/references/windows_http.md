# 社内への HTTP 通信: 設定・パッケージ・テスト

`SKILL.md` の「社内への HTTP 通信(Windows 認証)」の続き。共通部品は、同じフォルダの `windows_http.py`。

2. **Windows 認証は Windows だけ。** `requests-negotiate-sspi` の `HttpNegotiateAuth()`(引数なし。いまログインしている Windows のアカウント)を付ける。読み込めない Mac では付けない。**読み込めない理由は黙らず出す**(Windows で pywin32 の DLL が読めないなど。`except ImportError` だけでなく `Exception` で受け、理由をログと 401 の説明に出す)。黙って付けずに送ると、原因の分からない 401 になる。
3. **証明書(`verify`)は要求ごとに渡す。** 既定は確かめる。社内の証明書は、`ca_file`(PEM のパス)か、Windows の証明書ストア(共通部品が certifi に足して使う。requests は certifi しか見ないため)。確かめない(`verify=False`)のは設定で明示したときだけで、そのことを利用者に知らせる。Session に付けるだけだと、環境変数 `REQUESTS_CA_BUNDLE` に上書きされる。
4. **プロキシ**は requests の既定(環境変数と Windows のプロキシ設定)。設定で使わないこともできるようにする(`use_system_proxy`)。
5. **設定**に `verify_ssl`・`ca_file`・`use_system_proxy`・`windows_auth`(既定 true)を持たせ、URL・キーとともに外から渡す(決め打ちしない)。キーは環境変数から読む。
6. **パッケージ**は `requirements` に書く(下の「パッケージを追加する」の、ユーザーが名前を指定したものに当たる):
   ```
   requests==2.34.2
   requests-negotiate-sspi==0.5.2 ; sys_platform == "win32"
   ```
   ハーネスのスキルのスクリプトは標準ライブラリだけで動く形にする。HTTP を使うなら、`redmine` と同じく「`requests-negotiate-sspi` を読み込めれば requests + Windows 認証、無ければ urllib」で組み、ハーネスの `requirements.in` に足して `requirements.lock` を書き出し直す。
7. **テスト**は偽のセッションで(本物のサーバーに触れない): Windows 認証を付けること、`verify` を要求ごとに渡すこと、401(NTLM)で理由付きのエラーになること。Windows 認証そのものは Mac で確かめられないので、報告に「Windows の実機で未確認」と書く。
