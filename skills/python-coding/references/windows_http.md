# 社内への HTTP 通信: 設定・パッケージ・テスト

`SKILL.md` の「社内への HTTP 通信(Windows 認証)」の続き。共通部品は、同じフォルダの `windows_http.py`。

5. **設定**に `verify_ssl`・`ca_file`・`use_system_proxy`・`windows_auth`(既定 true)を持たせ、URL・キーとともに外から渡す(決め打ちしない)。キーは環境変数から読む。
6. **パッケージ**は `requirements` に書く(下の「パッケージを追加する」の、ユーザーが名前を指定したものに当たる):
   ```
   requests==2.34.2
   requests-negotiate-sspi==0.5.2 ; sys_platform == "win32"
   ```
   ハーネスのスキルのスクリプトは標準ライブラリだけで動く形にする。HTTP を使うなら、`redmine` と同じく「`requests-negotiate-sspi` を読み込めれば requests + Windows 認証、無ければ urllib」で組み、ハーネスの `requirements.in` に足して `requirements.lock` を書き出し直す。
7. **テスト**は偽のセッションで(本物のサーバーに触れない): Windows 認証を付けること、`verify` を要求ごとに渡すこと、401(NTLM)で理由付きのエラーになること。Windows 認証そのものは Mac で確かめられないので、報告に「Windows の実機で未確認」と書く。
