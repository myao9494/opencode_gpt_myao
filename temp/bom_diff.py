"""Teamcenter (SOA) から落とした BOM の CSV を複数読み、トップ以下の構成の差分を Excel に出す。

使い方:
    python bom_diff.py A.csv B.csv C.csv -o diff.xlsx
    python bom_diff.py --dir csv_folder -o diff.xlsx

CSV は Level / Part の2列(列名は大文字小文字を問わない)。上から順に、親の直後に子が並ぶ前提。
部品は「トップを除いた、親から自分までの部品番号の並び(経路)」で突き合わせる。
親が違えば別の部品として扱う。同じ親の下に同じ部品が複数行あれば1つにまとめる。
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

SEP = "\x1f"  # 経路の区切り(部品番号に出てこない文字)


@dataclass
class Bom:
    name: str          # 表示名(ファイル名)
    top: str           # トップ部品番号
    keys: list[str]    # 経路キー(出現順、重複なし)
    parents: list[str] # 各キーの親キー(トップ直下は "")
    levels: list[int]  # トップ直下を 1 とするレベル
    parts: list[str]   # 部品番号
    warnings: list[str] = field(default_factory=list)


def _find_col(df: pd.DataFrame, name: str, override: str | None) -> str:
    if override:
        if override not in df.columns:
            raise ValueError(f"列 '{override}' がありません。列: {list(df.columns)}")
        return override
    for c in df.columns:
        if str(c).strip().lower() == name:
            return c
    raise ValueError(f"'{name}' 列が見つかりません。列: {list(df.columns)}")


def load_bom(path: str | Path, encoding: str = "utf-8-sig",
             level_col: str | None = None, part_col: str | None = None) -> Bom:
    path = Path(path)
    df = pd.read_csv(path, dtype=str, encoding=encoding, keep_default_na=False)
    lc = _find_col(df, "level", level_col)
    pc = _find_col(df, "part", part_col)
    df = df[[lc, pc]]
    df.columns = ["level", "part"]
    df["part"] = df["part"].str.strip()
    df["level"] = df["level"].str.strip()
    df = df[(df["level"] != "") & (df["part"] != "")]
    if df.empty:
        raise ValueError(f"{path.name}: データ行がありません")
    lv = pd.to_numeric(df["level"], errors="raise").astype(np.int64).to_numpy()
    parts = df["part"].to_numpy(dtype=object)

    base = int(lv.min())
    warnings: list[str] = []
    top_idx = np.flatnonzero(lv == base)
    if len(top_idx) != 1 or top_idx[0] != 0:
        warnings.append(f"トップ(レベル{base})が先頭1行だけではありません。先頭行をトップとして扱います")
    top = str(parts[0])

    # 親の直後に子が並ぶ前提で、スタックを使って経路を作る
    stack: list[str] = []  # stack[d] = 深さ d+1 のノードのキー
    keys: list[str] = []
    parents: list[str] = []
    levels: list[int] = []
    out_parts: list[str] = []
    seen: set[str] = set()
    jump_warned = False
    for i in range(1, len(lv)):
        d = int(lv[i]) - base  # トップ直下が 1
        if d <= 0:
            warnings.append(f"{i + 2}行目: トップと同じレベルの行があります。無視しました")
            continue
        if d > len(stack) + 1:
            if not jump_warned:
                warnings.append(f"{i + 2}行目: レベルが2つ以上飛んでいます。直前の親の子として扱います")
                jump_warned = True
            d = len(stack) + 1
        del stack[d - 1:]
        parent = stack[-1] if stack else ""
        key = (parent + SEP + parts[i]) if parent else parts[i]
        stack.append(key)
        if key in seen:
            continue  # 同じ親の下の同じ部品はまとめる
        seen.add(key)
        keys.append(key)
        parents.append(parent)
        levels.append(d)
        out_parts.append(parts[i])
    return Bom(path.name, top, keys, parents, levels, out_parts, warnings)


def merge_order(boms: list[Bom]) -> tuple[list[str], dict[str, int], dict[str, str]]:
    """全ファイルの部品をツリー順に並べる。

    兄弟の並びは1つ目のファイルの順を基準にし、他のファイルにだけある部品は
    そのファイルで直前にあった兄弟のすぐ後ろに差し込む。
    """
    children: dict[str, list[str]] = {}
    child_set: dict[str, set[str]] = {}
    level: dict[str, int] = {}
    part: dict[str, str] = {}
    for b in boms:
        # このファイルの兄弟リスト(親ごと)
        sib: dict[str, list[str]] = {}
        for k, p, lv, pt in zip(b.keys, b.parents, b.levels, b.parts):
            sib.setdefault(p, []).append(k)
            level.setdefault(k, lv)
            part.setdefault(k, pt)
        for p, lst in sib.items():
            cur = children.setdefault(p, [])
            cs = child_set.setdefault(p, set())
            if not cur:
                cur.extend(lst)
                cs.update(lst)
                continue
            pos = {k: i for i, k in enumerate(cur)}
            insert_after = -1
            new_list = list(cur)
            inserted: list[tuple[int, str]] = []
            for k in lst:
                if k in cs:
                    insert_after = pos[k]
                else:
                    inserted.append((insert_after, k))
                    cs.add(k)
            if inserted:
                # 後ろから差し込むと位置がずれない。同じ位置は元の順を保つ
                by_pos: dict[int, list[str]] = {}
                for a, k in inserted:
                    by_pos.setdefault(a, []).append(k)
                for a in sorted(by_pos, reverse=True):
                    new_list[a + 1:a + 1] = by_pos[a]
                children[p] = new_list

    order: list[str] = []
    stack = list(reversed(children.get("", [])))
    while stack:
        k = stack.pop()
        order.append(k)
        stack.extend(reversed(children.get(k, [])))
    return order, level, part


def build_table(boms: list[Bom]) -> pd.DataFrame:
    order, level, part = merge_order(boms)
    df = pd.DataFrame({"key": order})
    df["レベル"] = df["key"].map(level).astype(int)
    pres = np.zeros((len(order), len(boms)), dtype=bool)
    idx = pd.Index(order)
    for j, b in enumerate(boms):
        pres[idx.get_indexer(b.keys), j] = True
    for j, b in enumerate(boms):
        df[f"_has{j}"] = pres[:, j]
    df["部品番号"] = df["key"].map(part)
    n = pres.sum(axis=1)
    df["状態"] = np.where(n == len(boms), "共通", "差分")
    df["有り数"] = n
    return df


def write_excel(boms: list[Bom], table: pd.DataFrame, out: str | Path) -> None:
    import xlsxwriter

    nfile = len(boms)
    wb = xlsxwriter.Workbook(str(out), {"constant_memory": False})
    base = {"font_name": "Meiryo UI", "font_size": 10, "border": 1, "border_color": "#BFBFBF"}
    hdr = wb.add_format({**base, "bold": True, "bg_color": "#D9E1F2", "text_wrap": True, "valign": "top"})
    plain = wb.add_format(base)
    fmt_cache: dict[tuple[int, str], object] = {}
    fills = {"common": None, "diff": "#FFF2CC", "none": "#EDEDED"}

    def part_fmt(indent: int, kind: str):
        k = (indent, kind)
        if k not in fmt_cache:
            f = {**base, "indent": min(indent, 15)}
            if fills[kind]:
                f["bg_color"] = fills[kind]
            fmt_cache[k] = wb.add_format(f)
        return fmt_cache[k]

    diff_fmt = wb.add_format({**base, "bg_color": "#FFF2CC", "bold": True})

    def write_sheet(name: str, rows: pd.DataFrame) -> None:
        ws = wb.add_worksheet(name)
        ws.write(0, 0, "レベル", hdr)
        ws.write(0, 1, "状態", hdr)
        for j, b in enumerate(boms):
            ws.write(0, 2 + j, f"{b.name}\nトップ: {b.top}", hdr)
        ws.set_row(0, 30)
        ws.set_column(0, 0, 6)
        ws.set_column(1, 1, 6)
        lv = rows["レベル"].to_numpy()
        parts = rows["部品番号"].to_numpy()
        state = rows["状態"].to_numpy()
        has = [rows[f"_has{j}"].to_numpy() for j in range(nfile)]
        maxw = [10] * nfile
        for i in range(len(rows)):
            r = i + 1
            ind = int(lv[i]) - 1
            is_diff = state[i] == "差分"
            ws.write_number(r, 0, int(lv[i]), plain)
            ws.write(r, 1, state[i], diff_fmt if is_diff else plain)
            for j in range(nfile):
                if has[j][i]:
                    ws.write_string(r, 2 + j, parts[i], part_fmt(ind, "diff" if is_diff else "common"))
                    w = len(parts[i]) + ind * 2 + 2
                    if w > maxw[j]:
                        maxw[j] = w
                else:
                    ws.write_blank(r, 2 + j, None, part_fmt(ind, "none"))
        for j in range(nfile):
            ws.set_column(2 + j, 2 + j, min(maxw[j], 60))
        ws.freeze_panes(1, 2)
        ws.autofilter(0, 0, max(len(rows), 1), 1 + nfile)

    write_sheet("差分", table)
    write_sheet("差分のみ", table[table["状態"] == "差分"])

    ws = wb.add_worksheet("集計")
    ws.write_row(0, 0, ["ファイル", "トップ", "部品数", "共通", "このファイルにだけある", "このファイルにない", "注意"], hdr)
    common = table["状態"] == "共通"
    for j, b in enumerate(boms):
        has = table[f"_has{j}"]
        only = has & (table["有り数"] == 1) if nfile > 1 else has & False
        ws.write_row(1 + j, 0, [b.name, b.top, int(has.sum()), int((has & common).sum()),
                                int(only.sum()), int((~has).sum()), " / ".join(b.warnings)], plain)
    ws.set_column(0, 1, 28)
    ws.set_column(2, 5, 14)
    ws.set_column(6, 6, 60)
    wb.close()


def run(files: list[Path], out: Path, encoding: str = "utf-8-sig",
        level_col: str | None = None, part_col: str | None = None) -> pd.DataFrame:
    boms = [load_bom(f, encoding, level_col, part_col) for f in files]
    table = build_table(boms)
    write_excel(boms, table, out)
    return table


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="BOM CSV の構成差分を Excel に出す")
    ap.add_argument("files", nargs="*", help="比べる CSV(並べた順に左から列になる)")
    ap.add_argument("--dir", help="このフォルダの *.csv を名前順にすべて比べる")
    ap.add_argument("-o", "--out", default="bom_diff.xlsx", help="出力する Excel")
    ap.add_argument("--encoding", default="utf-8-sig")
    ap.add_argument("--level-col", help="レベル列の名前(既定: Level)")
    ap.add_argument("--part-col", help="部品番号列の名前(既定: Part)")
    a = ap.parse_args(argv)

    files = [Path(f) for f in a.files]
    if a.dir:
        files += sorted(Path(a.dir).glob("*.csv"))
    if len(files) < 2:
        ap.error("CSV を2つ以上指定してください")
    try:
        table = run(files, Path(a.out), a.encoding, a.level_col, a.part_col)
    except (ValueError, OSError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    nd = int((table["状態"] == "差分").sum())
    print(f"{len(files)} ファイル、{len(table)} 行(差分 {nd} 行) → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
