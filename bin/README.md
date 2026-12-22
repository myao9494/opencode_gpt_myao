# bin(同梱しているプログラム)

## `rg.exe`(ripgrep 15.1.0、Windows x64)

OpenCode の `glob`・`grep` は、中で `rg.exe` を使う。PATH と `%USERPROFILE%\.cache\opencode\bin\` のどちらにも無いと GitHub から取りに行き、会社の PC では失敗する(「glob / grep が失敗するので、PowerShell で直接たどります」と出る)。それを避けるために同梱している。

### 使えるようにする(どちらか 1 つ)

**A. このフォルダに PATH を通す**

1. Windows の「環境変数を編集」で、ユーザーの `Path` に、このフォルダ(`%USERPROFILE%\.config\opencode\bin`)を足す。
2. 新しい PowerShell を開き、`rg --version` で `ripgrep 15.1.0` と出るのを確かめる。
3. その PowerShell で `opencode service restart` を実行する。OpenCode は裏で動き続けるので、起動し直さないと、前の PATH のまま動く。

**B. OpenCode が見る場所に写す**(PATH を変えられないとき)

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.cache\opencode\bin" | Out-Null
Copy-Item "$env:USERPROFILE\.config\opencode\bin\rg.exe" "$env:USERPROFILE\.cache\opencode\bin\"
opencode service restart
```

最後に、OpenCode で「glob ツールで `**/*.md` を探して」と頼み、エラーなしで結果が出るかを見る。

### うまくいかないとき

| 症状 | すること |
|---|---|
| `rg --version` で「このファイルは…ブロックされています」「保護しました」 | ZIP で運んだ印が付いている。`Unblock-File "$env:USERPROFILE\.config\opencode\bin\rg.exe"` の後、もう一度 |
| 「グループ ポリシーによってブロックされています」「管理者によって…」 | 会社の設定で、ユーザーのフォルダの exe が止められている。回避せず、IT に相談する(名前: ripgrep 15.1.0、署名は無い) |
| `rg --version` は出るのに、OpenCode で失敗する | `opencode service restart` をしたか、`where.exe rg` で出る場所を確かめる |

### 出どころ

| 項目 | 値 |
|---|---|
| 入手元 | https://github.com/BurntSushi/ripgrep/releases/tag/15.1.0 の `ripgrep-15.1.0-x86_64-pc-windows-msvc.zip`(中身は変えていない) |
| ZIP の SHA-256 | `124510b94b6baa3380d051fdf4650eaa80a302c876d611e9dba0b2e18d87493a`(公式の `.sha256`、GitHub の記録、OpenCode 2.2.6 が期待する値の 3 つと一致。2026-12-23) |
| `rg.exe` の SHA-256 | `decdd4992f3f1b9a5ef9898f1b40ab16886d579d6516b4efd3d5eaa19364e408` |
| ライセンス | MIT か Unlicense のどちらかを選べる([ripgrep-license/](ripgrep-license/)) |

版は、OpenCode 2.2.6 が自分で取りに行くものと同じにしてある。OpenCode を大きく上げたら、合わせて見直す。
