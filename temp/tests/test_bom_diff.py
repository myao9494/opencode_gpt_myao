import sys
import time
from pathlib import Path

import numpy as np
import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bom_diff  # noqa: E402


def csv(tmp_path, name, rows, header="Level,Part"):
    p = tmp_path / name
    p.write_text(header + "\n" + "\n".join(f"{l},{pt}" for l, pt in rows) + "\n", encoding="utf-8")
    return p


A = [(0, "TOP-A"), (1, "P100"), (2, "P110"), (2, "P120"), (1, "P200")]
B = [(0, "TOP-B"), (1, "P100"), (2, "P110"), (2, "P130"), (1, "P200"), (1, "P300")]
C = [(0, "TOP-C"), (1, "P100"), (2, "P120"), (1, "P400"), (2, "P110")]


def test_aligned_order_and_presence(tmp_path):
    files = [csv(tmp_path, "a.csv", A), csv(tmp_path, "b.csv", B), csv(tmp_path, "c.csv", C)]
    boms = [bom_diff.load_bom(f) for f in files]
    t = bom_diff.build_table(boms)
    assert list(t["部品番号"]) == ["P100", "P110", "P130", "P120", "P400", "P110", "P200", "P300"]
    assert list(t["レベル"]) == [1, 2, 2, 2, 1, 2, 1, 1]
    # P400 の下の P110 は親が違うので別の部品
    assert t.iloc[5][["_has0", "_has1", "_has2"]].tolist() == [False, False, True]
    assert list(t["状態"]) == ["共通", "差分", "差分", "差分", "差分", "差分", "差分", "差分"]


def test_duplicate_merged_with_children(tmp_path):
    rows = [(0, "T"), (1, "X"), (2, "Y"), (1, "X"), (2, "Z")]
    b = bom_diff.load_bom(csv(tmp_path, "d.csv", rows))
    assert b.parts == ["X", "Y", "Z"]
    assert b.parents[2] == "X"


def test_level_starts_at_1_and_case_insensitive_header(tmp_path):
    rows = [(1, "T"), (2, "X"), (3, "Y")]
    b = bom_diff.load_bom(csv(tmp_path, "e.csv", rows, header="LEVEL,part"))
    assert b.top == "T" and b.levels == [1, 2]


def test_column_order_and_extra_columns(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("\ufeffPart,Name,Level\nT,top,0\nX,x,1\n", encoding="utf-8")
    b = bom_diff.load_bom(p)
    assert b.top == "T" and b.parts == ["X"]


def test_excel_output(tmp_path):
    files = [csv(tmp_path, "a.csv", A), csv(tmp_path, "b.csv", B), csv(tmp_path, "c.csv", C)]
    out = tmp_path / "o.xlsx"
    assert bom_diff.main([*map(str, files), "-o", str(out)]) == 0
    wb = openpyxl.load_workbook(out)
    ws = wb["差分"]
    assert ws.cell(1, 3).value.startswith("a.csv")
    assert ws.cell(3, 3).value == "P110"
    assert ws.cell(3, 3).alignment.indent == 1
    assert ws.cell(4, 3).value is None  # P130 は a にない
    assert ws.cell(4, 4).value == "P130"
    assert wb["差分のみ"].max_row == 8
    assert wb["集計"].cell(2, 3).value == 4


def test_speed(tmp_path):
    rng = np.random.default_rng(0)
    rows = [(0, "T")]
    for i in range(100_000):
        rows.append((int(rng.integers(1, 5)) if i else 1, f"P{rng.integers(0, 30000):05d}"))
    # レベルが飛ばないよう整える
    fixed = [rows[0]]
    for l, p in rows[1:]:
        fixed.append((min(l, fixed[-1][0] + 1), p))
    files = [csv(tmp_path, f"{n}.csv", fixed[: len(fixed) - n * 1000]) for n in range(3)]
    t0 = time.perf_counter()
    bom_diff.run(files, tmp_path / "big.xlsx")
    assert time.perf_counter() - t0 < 30
