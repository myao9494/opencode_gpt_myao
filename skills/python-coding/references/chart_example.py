"""表 (CSV) から図 (PNG) を描くプログラムの見本。まねして書く。

入力: 売上.csv (月・売上)
出力: 売上.png (棒グラフ。入力と同じ名前で、作業フォルダに書く) と、最後にまとめて出す結果
使い方: run.bat chart_example.py 売上.csv

要点: 日本語の字体を選ぶ (選ばないと、文字が □ になる) / plt.show() でなく savefig で書く / 描いた図は、開いて見て確かめる
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import font_manager

FONTS = ("Meiryo", "Yu Gothic", "MS Gothic", "Hiragino Sans", "Noto Sans CJK JP")  # Windows、Mac、Linux の順


def use_japanese_font() -> str:
    """入っている日本語の字体を選び、その名前を返す。無ければ止める (□ の図を作らない)。"""
    installed = {font.name for font in font_manager.fontManager.ttflist}
    name = next((name for name in FONTS if name in installed), None)
    if name is None:
        raise RuntimeError("日本語の字体が見つかりません: " + "、".join(FONTS))
    plt.rcParams["font.family"] = name
    plt.rcParams["axes.unicode_minus"] = False  # 日本語の字体には、マイナスの記号 (U+2212) が無いことがある
    return name


def draw(table: pd.DataFrame, target: Path) -> None:
    """月ごとの売上の棒グラフを、PNG に書く。"""
    figure, axes = plt.subplots(figsize=(8, 5), layout="constrained")
    bars = axes.bar(table["月"], table["売上"])
    axes.bar_label(bars, fmt="{:,.0f}")
    axes.set(title="月ごとの売上", xlabel="月", ylabel="売上 (円)")
    axes.yaxis.set_major_formatter("{x:,.0f}")  # 大きい数が「1e6」にならないように
    figure.savefig(target, dpi=150)
    plt.close(figure)


def main(argv: list[str]) -> int:
    source = Path(argv[0])
    table = pd.read_csv(source, dtype={"月": str}, encoding="utf-8-sig")
    table["売上"] = pd.to_numeric(table["売上"], errors="raise")  # 数字でない値があれば、ここで止まる
    use_japanese_font()
    draw(table, Path(f"{source.stem}.png"))
    print(f"完了: 入力 {len(table):,} 行 → 図 1 枚、売上の合計 {table['売上'].sum():,}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
