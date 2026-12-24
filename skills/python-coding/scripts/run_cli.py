"""Python のプログラムを終わりまで動かし、終わってから結果を見せるコマンド (スキル python-coding から呼ぶ)。標準ライブラリだけ。

使い方: run.bat 集計.py 引数…   /   run.bat -m unittest test_集計   /   run.bat -c "print(1)"   (python に渡すのと同じ引数)

なぜ要るか: OpenCode は、時間切れ (既定 2 分) と裏での実行のとき、途中までの出力を AI に渡す。AI がそれを確定した答えとして出したことがある。
- 動いている間は「実行中」の 1 行だけを出し、プログラムの出力は見せない。外から止められたら、動かしていたプログラムも止める。
- 終わったら、出力と、最後の行に「検査: OK / NG」を出す。終了コードは、動かしたプログラムのもの (使い方の誤りは 2)。
- 表を 1 行ずつ回す for 文を見つけたら、pandas の列の計算に書き直すよう知らせる (for 文の行か前の行に「# 1 行ずつ: 理由」があれば知らせない)。
- 正常に終わったら、作業フォルダの中で書いた・上書きした・消したファイルと、その中身のあらまし (行数・列) を出す。テストだけなら「まだ完了ではない」と出す。
- 書いた表と、同じフォルダに前からある表を比べて、消えた列・行があれば示す。
- プログラムに対応するテスト (test_名前.py) が無ければ、知らせる。
- 図は画面に出さない (MPLBACKEND=Agg)。plt.show() の窓が閉じるのを待って、止まったままになるため。
- packages (書く前に使えるパッケージかを確かめる)・compare (残す列・行を消していないかを確かめる) は check_cli.py。
使う Python: 作業フォルダの .venv → ハーネスの .venv (pandas・numpy・openpyxl・matplotlib が入っている) → このコマンドを動かしている Python。
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import check_cli

SKIP_FOLDERS = {".venv", "venv", ".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
FILES_MAX = 20_000  # これより多いフォルダでは、書いたファイルを調べない (遅くなるため)
ROW_METHODS = {"iterrows", "itertuples", "iter_rows"}  # pandas と openpyxl の、1 行ずつの取り出し
REASON = re.compile(r"#\s*1 行ずつ[:：]")
TABLE_PACKAGES = {"pandas", "numpy", "openpyxl", "matplotlib"}  # 利用者が、使ってよいと決めたもの (表と図)


def choose_python(work: Path) -> Path:
    """作業フォルダの .venv があれば、その Python。無ければ、このコマンドを動かしている Python (run.bat がハーネスの .venv を選ぶ)。"""
    own = work / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    return own if own.is_file() else Path(sys.executable)


def walks_rows(node: ast.expr) -> bool:
    """for の対象が、表の行を 1 つずつ取り出すものか。"""
    for part in ast.walk(node):
        if isinstance(part, ast.Attribute) and part.attr in ROW_METHODS | {"max_row"}:
            return True
        if isinstance(part, ast.Call):
            func = part.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "csv" and func.attr in ("reader", "DictReader"):
                return True
            if isinstance(func, ast.Name) and func.id == "len" and part.args and isinstance(part.args[0], ast.Name) and re.fullmatch(r"(df|.*_df|df_.*)", part.args[0].id):
                return True
    return False


def row_loops(source: str) -> list[tuple[int, str]]:
    """表を 1 行ずつ処理している所の (行番号, その行)。理由のコメントがあるものと、読めないコードは除く。"""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines, found = source.splitlines(), set()
    for node in ast.walk(tree):
        hit = isinstance(node, (ast.For, ast.comprehension)) and walks_rows(node.iter)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "apply":
            hit = any(k.arg == "axis" and isinstance(k.value, ast.Constant) and k.value.value in (1, "columns") for k in node.keywords)
        if hit:
            number = node.iter.lineno if isinstance(node, ast.comprehension) else node.lineno
            if not any(REASON.search(line) for line in lines[max(0, number - 2):number]):
                found.add(number)
    return [(number, lines[number - 1].strip()) for number in sorted(found)]


def stop_together() -> object | None:
    """Windows: このコマンドが外から止められたら、動かしているプログラムも止まるようにする (ジョブに入れる)。できなければ何もしない。"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if job and kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    return job


def missing_test(script: Path) -> str:
    """プログラムに対応するテストが無ければ、その名前。同じフォルダ・その下と 1 つ上の tests/ を見る。"""
    name = f"test_{script.stem}.py"
    folder = script.resolve().parent
    if script.stem.startswith("test_") or script.stem in ("conftest", "run_tests", "__main__"):
        return ""
    if any(place.is_dir() and next(place.rglob(name), None) for place in (folder / "tests", folder.parent / "tests")) or (folder / name).is_file():
        return ""
    return name


def package_hint(errors: str, python: Path) -> str:
    match = re.search(r"No module named '([\w.]+)'", errors)
    if not match:
        return ""
    name = match[1].split(".")[0]
    if name in TABLE_PACKAGES:
        return (f"注意: {name} が、この Python ({python}) に入っていません。この Python に、python -m pip install で入れる "
                "(表と図に使うので、会話で聞かなくてよい。requirements にも書く)\n")
    return (f"注意: {name} が見つかりません。自作の {name}.py なら、まだ無いか、場所が違う (先にテストを書いた段階なら、想定どおりの失敗)。"
            f"パッケージなら、この Python ({python}) に無い。SKILL.md の「パッケージを追加する」に従う (先に聞く)\n")


def snapshot(work: Path) -> dict[Path, tuple[int, int]] | None:
    """作業フォルダの中のファイルの (更新時刻, 大きさ)。多すぎるときは None。"""
    files: dict[Path, tuple[int, int]] = {}
    for folder, folders, names in os.walk(work):
        folders[:] = [name for name in folders if name not in SKIP_FOLDERS]
        for name in names:
            path = Path(folder, name)
            try:
                stat = path.stat()
            except OSError:
                continue
            files[path] = (stat.st_mtime_ns, stat.st_size)
        if len(files) > FILES_MAX:
            return None
    return files


def outline(path: Path) -> str:
    """ファイルの中身のあらまし (表なら行数と列)。読めなければ大きさだけ。"""
    size = path.stat().st_size
    if not size:
        return "注意: 空 (0 バイト)"
    try:
        if path.suffix.lower() in (".xlsx", ".xlsm"):
            import openpyxl

            book = openpyxl.load_workbook(path)
            parts = []
            for sheet in book.worksheets[:5]:
                heads = [str(cell.value) for cell in sheet[1] if cell.value is not None]
                parts.append(f"シート「{sheet.title}」{max(sheet.max_row - 1, 0):,} 行、列: " + "・".join(heads[:30]))
            return " / ".join(parts)
        if path.suffix.lower() == ".png":
            head = path.read_bytes()[:24]
            if head.startswith(b"\x89PNG"):
                return f"画像 {int.from_bytes(head[16:20], 'big')}×{int.from_bytes(head[20:24], 'big')} (開いて、文字と形を見て確かめる)"
        if path.suffix.lower() == ".csv":
            table = check_cli.read_table(path)
            return f"{len(table):,} 行、列: " + "・".join(table.columns[:30])
    except Exception as error:  # noqa: BLE001 (あらましが作れないだけ。プログラムの結果は変えない)
        return f"{size:,} バイト (表として読めない: {type(error).__name__})"
    return f"{size:,} バイト"


TABLES = {".xlsx", ".xlsm", ".csv"}
TABLE_BYTES_MAX = 5_000_000  # これより大きい表は、自動では比べない (遅くなるため。compare で比べる)


def table_losses(before: dict[Path, tuple[int, int]], written: list[Path]) -> list[str]:
    """書いた表を、同じフォルダに前からある表と比べて、消えた列・行を示す。"""
    def small_table(path: Path, size: int) -> bool:
        return path.suffix.lower() in TABLES and 0 < size <= TABLE_BYTES_MAX and not path.name.startswith("~$")

    lines = []
    outputs = [path for path in written if path.is_file() and small_table(path, path.stat().st_size)][:3]
    sources = [path for path, (_, size) in before.items() if path not in written and path.is_file() and small_table(path, size)][:5]
    for output in outputs:
        for source in sources:
            if source.parent != output.parent:
                continue
            try:
                line = check_cli.lost_line(source, output)
            except Exception:  # noqa: BLE001 (表として読めないだけ。プログラムの結果は変えない)
                continue
            if line:
                lines.append(line)
    return lines


def file_changes(before: dict[Path, tuple[int, int]] | None, work: Path) -> list[str]:
    """動かす前と比べて、書いた・上書きした・消したファイルの説明。"""
    after = snapshot(work) if before is not None else None
    if before is None or after is None:
        return []
    written = [path for path in after if before.get(path) != after[path]]
    lines = [f"{'上書きした' if path in before else '書いた'}ファイル: {path.relative_to(work)} — {outline(path)}" for path in written[:10]]
    if len(written) > 10:
        lines.append(f"書いたファイル: ほか {len(written) - 10} 個")
    lines += table_losses(before, written)
    return lines + [f"消したファイル: {path.relative_to(work)}" for path in before if path not in after][:10]


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    out = sys.stdout
    if not argv or argv[0] in ("-h", "--help"):
        out.write("使い方: run.bat 集計.py 引数…  (python に渡すのと同じ。-m・-c も可)。終わるまで出力を見せず、最後の行に「検査: OK / NG」を出す\n"
                  "        run.bat packages 名前…  (書く前に、この PC で使えるパッケージかを確かめる。入れない)\n"
                  "        run.bat compare 元の表 結果の表 --keep 残す列,…  (残す列・行を消していないかを確かめる)\n")
        return 0 if argv else 2
    if argv[0] in ("packages", "compare"):
        return check_cli.main(argv, choose_python(Path.cwd()))
    script = None if argv[0].startswith("-") else Path(argv[0])
    testing = argv[0] == "-m" and len(argv) > 1 and argv[1] in ("unittest", "pytest")
    if script and not script.is_file():
        out.write(f"エラー: ファイルがありません: {argv[0]} (作業フォルダ: {Path.cwd()})\n")
        return 2
    python = choose_python(Path.cwd())
    loops = row_loops(script.read_text(encoding="utf-8-sig", errors="replace")) if script else []
    out.write("実行中: まだ結果ではない。最後の行に「検査: OK」が出るまで、答えない (ここで切れていたら、timeout を延ばしてやり直す)\n")
    out.flush()
    job = stop_together()  # noqa: F841 (このコマンドが動いている間、持っておく)
    files = None if testing else snapshot(Path.cwd())
    started = time.monotonic()
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        code = subprocess.run([str(python), "-X", "utf8", *argv], stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, env={"MPLBACKEND": "Agg", **os.environ, "PYTHONUTF8": "1"}).returncode
        seconds = time.monotonic() - started
        texts = []
        for handle in (stdout, stderr):
            handle.seek(0)
            texts.append(handle.read().decode("utf-8", "replace").replace("\r\n", "\n"))
    if code:
        out.write("--- 止まるまでの出力 (結果ではない。答えに使わない) ---\n")
    for text in texts:
        if text.strip():
            out.write(text.rstrip("\n") + "\n")
    out.write(package_hint(texts[1], python) if code else "")
    test_name = missing_test(script) if script else ""
    if test_name:
        out.write(f"注意: {script.name} のテスト ({test_name}) が無い。先に失敗するテストを書く決まり。いま書いて、run.bat -m unittest で通してから報告する\n")
    for number, line in loops[:5]:
        out.write(f"注意: {script.name} の {number} 行目「{line[:70]}」は、表を 1 行ずつ処理している。pandas の列の計算に書き直す (前の行の結果で次が決まる計算だけは、「# 1 行ずつ: 理由」と書いて残す)\n")
    if code:
        out.write(f"検査: NG — エラーで止まった (終了コード {code}、{seconds:.1f} 秒)。結果は無い。直してやり直すか、未完了と伝える\n")
        return code
    if testing and re.search(r"^Ran 0 tests", texts[1], re.M):  # Python 3.11 までは、テストが 0 件でも終了コードが 0
        out.write("検査: NG — テストが 0 件。テストの名前 (test_…) と場所を直す\n")
        return 5
    if testing:
        out.write(f"検査: OK — 終わりまで動き、テストは通った ({seconds:.1f} 秒)。まだ完了ではない: 次は、本物の入力でプログラムを最後まで動かし、出たファイルの中身を確かめる\n")
        return 0
    for line in file_changes(files, Path.cwd()):
        out.write(line + "\n")
    out.write(f"検査: OK — 終わりまで動いた (終了コード 0、{seconds:.1f} 秒)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
