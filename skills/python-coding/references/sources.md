# 参考(考え方を取り入れたもの。文は書き直している)

- julianobarbosa/claude-code-skills の `writing-python`(標準ライブラリ優先、型ヒントを全部に、早めに失敗させる)
- ilude/claude-code-config の `python-workflow`(具体的な例外、`logging`、`pathlib` と UTF-8 の明示、`-m` での実行、テストの形)
- 0xbigboss/claude-code の `python-best-practices`(Apache-2.0。Python のファイルを読み書きするときに使う、という読み込みの条件)
- pstack(poteto = Lauren Tan。Michael Denyer の移植版 `michael-denyer/pstack-claude` の 6c45794 を読んだ。MIT、Copyright (c) 2026 Lauren Tan、Michael Denyer): 代わりの物でなく本物を動かして確かめる(prove-it-works)、同じ注意を 2 回書いたら道具にする(encode-lessons-in-structure)、2 回直して駄目なら前提を疑う(attack-the-premise)、利用者に見える動きをテストする(test-behavior)
- superpowers(Jesse Vincent、`obra/superpowers` の 522986d。MIT、Copyright (c) 2025 Jesse Vincent): 完了と言う前に、確かめるコマンドを動かして出力を読む(verification-before-completion)、原因を確かめてから直す(systematic-debugging)、抜けやすいものは注意書きでなく報告の欄にする(writing-skills)
- proven-python(`shanwije/proven-python` の f4d0c7d。MIT、Copyright (c) 2026 shanwije): 最初に依頼を言い直し、一番小さい動きから作る。言葉で頼むより、失敗すると止まるコマンドにする

取り入れなかったもの: 子エージェントを何段も使う進め方、複数のモデルに競わせる進め方、`uv`・`gh`・`npm` が要る道具(会社の PC と小さいモデルに合わない)。
