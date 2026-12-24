"""書く前と、結果を出した後の確かめ (スキル python-coding。run.bat の packages・compare から呼ぶ)。

packages 名前…: そのパッケージが、この PC で使えるかを確かめる (入れない)。
    入っている / 標準ライブラリ → 使える。入っていない → pip の試し (--dry-run) で入れられるかを見る。別のプログラムが要るもの (graphviz の dot など) は、それも見る。
    終了コード: 0 = 全部使える・入れられる、1 = 使えないものがある、2 = 使い方の誤り
compare 元の表 結果の表 --keep 残す列,… [--drop 消してよい列,…] [--rows-dropped 消してよい行数]: 消す・残すを間違えていないかを確かめる (読むだけ)。
    NG にするもの: 残す列が無い・値が変わった / 同じ中身の列が結果に無いのに消えた列 (--drop に書いたものは除く) / 結果に無い行が、書いた数と違う
    表は .xlsx・.xlsm (最初のシート。--sheet で選ぶ) と .csv (UTF-8・Shift-JIS)。値は文字にして比べる (0001 と 1 は別)。
    終了コード: 0 = OK、1 = NG、2 = 使い方の誤り
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import pandas as pd

Run = Callable[..., "subprocess.CompletedProcess[str]"]
Which = Callable[[str], "str | None"]

SPEC = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(\[[\w,-]+\])?((?:==|>=|<=|~=|<|>)[\w.*]+)?")
# パッケージは pip で入っても、別のプログラムが無いと動かないもの (会社では pip 以外で入れられない)
NEEDS_PROGRAM = {"graphviz": "dot", "pydot": "dot", "pygraphviz": "dot", "pytesseract": "tesseract", "pdfkit": "wkhtmltopdf", "imgkit": "wkhtmltoimage",
                 "pdf2image": "pdftoppm", "tabula-py": "java", "pypandoc": "pandoc", "ffmpeg-python": "ffmpeg", "pydub": "ffmpeg", "selenium": "chromedriver"}
# import の名前と、pip の名前が違うもの
PIP_NAMES = {"PIL": "Pillow", "cv2": "opencv-python", "yaml": "PyYAML", "win32com": "pywin32", "win32api": "pywin32", "sklearn": "scikit-learn", "bs4": "beautifulsoup4",
             "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF", "skimage": "scikit-image", "serial": "pyserial", "dateutil": "python-dateutil"}
LIST = "import importlib.metadata as m; print('、'.join(sorted({d.metadata['Name'] for d in m.distributions() if d.metadata['Name']}, key=str.lower)))"
FIND = ("import importlib.metadata as m, importlib.util as u, sys\n"
        "n = sys.argv[1]\n"
        "try: print(m.version(n))\n"
        "except m.PackageNotFoundError: print('import' if n.isidentifier() and u.find_spec(n) else '')\n")


def run_text(args: list[str], timeout: float = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def package_status(spec: str, python: Path, run: Run = run_text, which: Which = shutil.which) -> tuple[str, str]:
    """1 つのパッケージが使えるか。(ok = 使える / ask = 入れられるが、まだ無い / ng = 使えない, 説明) を返す。"""
    match = SPEC.fullmatch(spec)
    if not match:
        return "ng", f"{spec}: パッケージの名前ではない (名前か 名前==版 で渡す)"
    name = match[1]
    if name in sys.stdlib_module_names:
        return "ok", f"{name}: 標準ライブラリ。そのまま使える"
    if name in PIP_NAMES:
        level, text = package_status(PIP_NAMES[name] + (match[3] or ""), python, run, which)
        return level, f"{name} (pip の名前は {PIP_NAMES[name]}){text[text.index(':'):]}"
    program = NEEDS_PROGRAM.get(name.lower().replace("_", "-"))
    if program and not which(program):
        return "ng", f"{name}: 別のプログラム {program} が要るが、この PC に無い (pip では入らない)。使わない"
    found = run_text([str(python), "-X", "utf8", "-c", FIND, name]).stdout.strip()
    if found and not match[3]:
        return "ok", f"{name}: 入っている" + ("" if found == "import" else f" ({found})")
    pip = [str(python), "-X", "utf8", "-m", "pip"]
    common = ["--only-binary", ":all:", "--no-input", "--disable-pip-version-check", spec]  # wheel だけ: 配布元のコードを動かさず、ビルドの要るものを除く
    try:
        done = run([*pip, "install", "--dry-run", *common])
        if done.returncode and "no such option" in done.stderr:  # pip 22.2 より古い
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                done = run([*pip, "download", "-d", folder, *common])
    except subprocess.TimeoutExpired:
        return "ng", f"{name}: 時間内に答えが無く、入れられるか確かめられない。入っているもので書く"
    if done.returncode:
        if "No module named pip" in done.stderr:
            return "ng", f"{name}: この Python に pip が無く、入れられるか確かめられない。入っているもので書く"
        if re.search(r"connection|timed? ?out|proxy|SSLError|getaddrinfo", done.stderr, re.I):
            return "ng", f"{name}: 接続できず、入れられるか確かめられない。入っているもので書く"
        return "ng", f"{name}: 入れられない (その名前が無いか、この Python 用の wheel が無い)。使わない"
    would = re.search(r"Would install (.+)", done.stdout)
    if not would and "--dry-run" in " ".join(map(str, done.args)):
        return "ok", f"{name}: 入っている"
    return "ask", f"{name}: まだ入っていない。入れられる ({would[1].strip() if would else spec})。名前・版・理由を示して聞き、了承後に入れてから書き始める"


def packages(specs: list[str], python: Path) -> int:
    results = [package_status(spec, python) for spec in specs]
    marks = {"ok": "○", "ask": "△", "ng": "×"}
    print(f"調べた Python: {python}")
    for level, text in results:
        print(f"{marks[level]} {text}")
    levels = {level for level, _ in results}
    if "ng" in levels:
        print("いま入っているもの: " + run_text([str(python), "-X", "utf8", "-c", LIST]).stdout.strip())
        print("検査: NG — × は使えない。標準ライブラリか、いま入っているもので書く方法に、先に変える")
        return 1
    print("検査: OK — " + ("△ は、了承をもらって入れるまで、使って書かない" if "ask" in levels else "全部使える"))
    return 0


def text_of(value: object) -> str:
    """比べるための文字。整数と同じ小数の .0 と、時刻の無い日付の 00:00:00 だけをそろえる (0001 と 1 は別のまま)。"""
    return re.sub(r"^(-?\d+)\.0$", r"\1", re.sub(r" 00:00:00$", "", str(value)))


def read_table(path: Path, sheet: str | None = None) -> pd.DataFrame:
    """表を、全部の値を文字にして読む。見出しの前後の空白は、そのまま。"""
    import pandas as pd

    options = {"dtype": str, "keep_default_na": False}
    if path.suffix.lower() == ".csv":
        try:
            table = pd.read_csv(path, encoding="utf-8-sig", **options)
        except UnicodeDecodeError:
            table = pd.read_csv(path, encoding="cp932", **options)
    else:
        table = pd.read_excel(path, sheet_name=sheet or 0, **options)
    return table.rename(columns=str).apply(lambda column: column.map(text_of))


def same_columns(table: pd.DataFrame) -> list[tuple[str, str]]:
    """中身が全部同じ列の組。"""
    seen: dict[tuple[str, ...], str] = {}
    pairs = []
    for name in table.columns:
        key = tuple(table[name])
        if key in seen:
            pairs.append((seen[key], name))
        else:
            seen[key] = name
    return pairs


def names(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,、]", text) if part.strip()]


def compare(before: pd.DataFrame, after: pd.DataFrame, keep: list[str], drop: list[str], rows_dropped: int) -> tuple[list[str], list[str]]:
    """(説明の行, 誤りの行) を返す。誤りが空なら OK。"""
    notes, errors = [], []
    gone = [c for c in before.columns if c not in after.columns]
    added = [c for c in after.columns if c not in before.columns]
    common = [c for c in before.columns if c in after.columns]
    notes.append("残った列: " + ("、".join(common) or "無し"))
    for name in gone:
        twins = [c for c in common if before[c].equals(before[name])]
        renamed = [c for c in added if len(before) == len(after) and list(after[c]) == list(before[name])] if name in keep or not twins else []
        if renamed:
            notes.append(f"名前が変わった列: {name} → {renamed[0]}")
        elif name in keep:
            errors.append(f"残す列「{name}」が、結果に無い")
        elif name in drop:
            notes.append(f"消えた列: {name} (消すと言われた列)")
        elif twins:
            notes.append(f"消えた列: {name} ({twins[0]} と中身が同じ)")
        else:
            errors.append(f"消えた列: {name} — 同じ中身の列が無い。戻す (消すと言われた列なら --drop に書く)")
    if added:
        notes.append("増えた列: " + "、".join(added))
    for first, second in same_columns(after):
        notes.append(f"中身が同じ列が残っている: {first} = {second}")

    lost = 0
    changed = False
    if len(before) == len(after):  # 同じ行数なら、行の順のまま値を比べる。並べ替えただけなら、下の行の比べ方に任せる
        same_rows = bool(common) and sorted(map(tuple, before[common].to_numpy())) == sorted(map(tuple, after[common].to_numpy()))
        for name in [] if same_rows else common:
            old, new = before[name].reset_index(drop=True), after[name].reset_index(drop=True)
            different = old != new
            if different.any():
                changed = True
                at = different.idxmax()
                line = f"「{name}」の値が {int(different.sum())} 行で変わった (例: {at + 1} 行目 {old[at]!r} → {new[at]!r})"
                (errors if name in keep else notes).append(("残す列" if name in keep else "") + line)
    if common and not changed:
        kept_rows = set(map(tuple, after[common].to_numpy()))
        missing = [row for row in dict.fromkeys(map(tuple, before[common].to_numpy())) if row not in kept_rows]
        lost = len(missing)
        notes.append(f"行: {len(before):,} → {len(after):,}" + (" (重複した行だけが減った)" if not lost and len(after) < len(before) else ""))
        if lost != rows_dropped:
            example = f"、例: {dict(zip(common, missing[0]))}" if missing else ""
            errors.append(f"結果に無い行が {lost:,} 行 (消してよい行数: {rows_dropped:,}{example})")
    else:
        notes.append(f"行: {len(before):,} → {len(after):,}")
    return notes, errors


def lost_line(before_path: Path, after_path: Path) -> str:
    """元の表らしい表と、書いた表を比べて、消えた列・行があれば 1 行で示す。別の表 (列の半分以上が合わない) か、何も消えていなければ空。"""
    before, after = read_table(before_path), read_table(after_path)
    common = [c for c in before.columns if c in after.columns]
    if not common or len(common) * 2 < len(before.columns):
        return ""
    gone = []
    for name in before.columns:
        if name in common or (len(before) == len(after) and any(list(after[c]) == list(before[name]) for c in after.columns if c not in before.columns)):
            continue  # 残っている、または名前が変わっただけ
        twins = [c for c in common if before[c].equals(before[name])]
        gone.append(f"{name} ({twins[0]} と中身が同じ)" if twins else f"{name} (同じ中身の列が無い)")
    if not gone and len(after) >= len(before):
        return ""
    return (f"{before_path.name} と {after_path.name} を比べると: 行 {len(before):,} → {len(after):,}、消えた列: {'・'.join(gone) or '無し'}。"
            "依頼で「残す」と言われた列・行なら、戻す")


def main(argv: list[str], python: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run.bat", description="書く前と、結果を出した後の確かめ")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("packages", help="書く前に、パッケージがこの PC で使えるかを確かめる (入れない)")
    one.add_argument("names", nargs="+", metavar="名前")
    two = commands.add_parser("compare", help="元の表と結果の表を比べ、残す列・行を消していないかを確かめる")
    two.add_argument("before", type=Path, metavar="元の表")
    two.add_argument("after", type=Path, metavar="結果の表")
    two.add_argument("--keep", type=names, required=True, metavar="列,列", help="必ず残す列 (依頼に書かれたもの)")
    two.add_argument("--drop", type=names, default=[], metavar="列,列", help="消すと言われた列")
    two.add_argument("--rows-dropped", type=int, default=0, metavar="行数", help="消すと言われた行の数 (重複の削除は数えない)")
    two.add_argument("--sheet", help="Excel のシートの名前 (両方の表。既定は最初のシート)")
    args = parser.parse_args(argv)
    if args.command == "packages":
        return packages(args.names, python or Path(sys.executable))

    missing_files = [str(p) for p in (args.before, args.after) if not p.is_file()]
    if missing_files:
        print("エラー: ファイルがありません: " + "、".join(missing_files))
        return 2
    if args.before.resolve() == args.after.resolve():
        print("エラー: 元の表と結果の表が同じファイルです。元の表 (上書きしたなら .handoff/backup/ の写し) を渡す")
        return 2
    try:
        before, after = read_table(args.before, args.sheet), read_table(args.after)
    except ImportError as error:
        print(f"エラー: {error.name} が入っていないので比べられません (ハーネスの .venv に requirements.lock を入れる)")
        return 2
    unknown = [c for c in [*args.keep, *args.drop] if c not in before.columns]
    if unknown:
        print("エラー: " + "、".join(f"「{c}」" for c in unknown) + "は、元の表に無い列です。ある列: " + "、".join(before.columns))
        return 2
    notes, errors = compare(before, after, args.keep, args.drop, args.rows_dropped)
    for line in notes:
        print(line)
    for line in errors:
        print("× " + line)
    if errors:
        print("検査: NG — 依頼と違う所がある。依頼の文を読み直し、プログラムを直してやり直す")
        return 1
    print("検査: OK — 残す列・行は、全部残っている")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
