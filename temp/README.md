# bom_diff

Teamcenter (SOA) から落とした BOM の CSV(Level, Part 列)を3つ以上読み、トップより下の構成の差分を Excel に出します。

```
python bom_diff.py A.csv B.csv C.csv -o diff.xlsx
python bom_diff.py --dir csv_folder -o diff.xlsx
```

- 部品は「親から自分までの部品番号の並び」で突き合わせます。親が違えば別の部品です。
- 同じ親の下に同じ部品が複数行あれば1つにまとめます。
- シート「差分」: ファイルごとに列を分け、全体を1つのツリー順にそろえます。ない部品は灰色の空欄、全ファイルにない行は黄色です。レベルに応じて字下げします。
- シート「差分のみ」: 全ファイルにそろっていない行だけ。
- シート「集計」: ファイルごとの部品数と注意(レベル飛びなど)。
- 文字コードは UTF-8(BOM 付き可)。違うときは --encoding cp932 など。列名が違うときは --level-col / --part-col。
