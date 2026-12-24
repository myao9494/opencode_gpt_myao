"""表 (Excel・CSV) を集計するプログラムの見本。まねして書く。

入力: 受注.xlsx (シート「受注」: 品番・数量、シート「単価」: 品番・単価)
出力: 集計.xlsx (品番・数量・金額) と、最後にまとめて出す結果
使い方: run.bat table_example.py 受注.xlsx

要点: 列ごとに計算する (for 文を使わない) / 計算の前に、数字でない値・無い相手・重複を止める / 元の行数と合計が合うかを確かめる / 結果は最後に 1 回だけ出す
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd


def to_number(table: pd.DataFrame, column: str) -> pd.Series:
    """列を数値にする。数字でない値があれば、行 (見出しを除いて 1 から) を示して止める (0 や空にして黙って進めない)。"""
    numbers = pd.to_numeric(table[column], errors="coerce")
    bad = table.loc[numbers.isna(), column]
    if len(bad):
        raise ValueError(f"「{column}」に数字でない値が {len(bad)} 件あります: " + "、".join(f"{i + 1} 行目 {v!r}" for i, v in bad.head(5).items()))
    return numbers


def summarize(orders: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """品番ごとの数量と金額。"""
    orders = orders.reset_index(drop=True)
    prices = prices.reset_index(drop=True)
    orders = orders.assign(数量=to_number(orders, "数量"))
    prices = prices.assign(単価=to_number(prices, "単価"))
    merged = orders.merge(prices, on="品番", how="left", validate="many_to_one", indicator=True)  # 単価の重複は、ここで止まる
    missing = merged.loc[merged["_merge"] == "left_only", "品番"].unique()
    if len(missing):
        raise ValueError("単価が無い品番があります: " + "、".join(map(str, missing[:5])))
    merged["金額"] = merged["数量"] * merged["単価"]
    result = merged.groupby("品番", as_index=False)[["数量", "金額"]].sum()
    if result["数量"].sum() != orders["数量"].sum():
        raise ValueError("集計の前と後で、数量の合計が合いません (品番が空の行など)")
    return result


def main(argv: list[str]) -> int:
    source = Path(argv[0])
    sheets = pd.read_excel(source, sheet_name=["受注", "単価"], dtype={"品番": str})  # 品番の先頭の 0 を消さない
    result = summarize(sheets["受注"], sheets["単価"])
    result.to_excel("集計.xlsx", index=False)
    print(result.to_string(index=False))
    print(f"完了: 入力 {len(sheets['受注']):,} 行 → 出力 {len(result):,} 行、金額の合計 {result['金額'].sum():,}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
