"""Python のプログラムを終わりまで動かし、終わってから結果を見せるコマンド (スキル python-coding から呼ぶ)。標準ライブラリだけ。

使い方: run.bat 集計.py 引数…   /   run.bat -m unittest test_集計   /   run.bat -c "print(1)"   (python に渡すのと同じ引数)

なぜ要るか: OpenCode は、時間切れ (既定 2 分) と裏での実行のとき、途中までの出力を AI に渡す。AI がそれを確定した答えとして出したことがある。
- 動いている間は「実行中」の 1 行だけを出し、プログラムの出力は見せない。外から止められたら、動かしていたプログラムも止める。
- 終わったら、出力と、最後の行に「検査: OK / NG」を出す。終了コードは、動かしたプログラムのもの (使い方の誤りは 2)。
- 表を 1 行ずつ回す for 文を見つけたら、pandas の列の計算に書き直すよう知らせる (for 文の行か前の行に「# 1 行ずつ: 理由」があれば知らせない)。
使う Python: 作業フォルダの .venv → ハーネスの .venv (pandas・numpy・openpyxl が入っている) → このコマンドを動かしている Python。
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

ROW_METHODS = {"iterrows", "itertuples", "iter_rows"}  # pandas と openpyxl の、1 行ずつの取り出し
REASON = re.compile(r"#\s*1 行ずつ[:：]")
TABLE_PACKAGES = {"pandas", "numpy", "openpyxl"}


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


def package_hint(errors: str, python: Path) -> str:
    match = re.search(r"No module named '([\w.]+)'", errors)
    if not match:
        return ""
    name = match[1].split(".")[0]
    if name in TABLE_PACKAGES:
        return (f"注意: {name} が、この Python ({python}) に入っていません。この Python に、python -m pip install で入れる "
                "(表に使うので、会話で聞かなくてよい。requirements にも書く)\n")
    return (f"注意: {name} が見つかりません。自作の {name}.py なら、まだ無いか、場所が違う (先にテストを書いた段階なら、想定どおりの失敗)。"
            f"パッケージなら、この Python ({python}) に無い。SKILL.md の「パッケージを追加する」に従う (先に聞く)\n")


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    out = sys.stdout
    if not argv or argv[0] in ("-h", "--help"):
        out.write("使い方: run.bat 集計.py 引数…  (python に渡すのと同じ。-m・-c も可)。終わるまで出力を見せず、最後の行に「検査: OK / NG」を出す\n")
        return 0 if argv else 2
    script = None if argv[0].startswith("-") else Path(argv[0])
    if script and not script.is_file():
        out.write(f"エラー: ファイルがありません: {argv[0]} (作業フォルダ: {Path.cwd()})\n")
        return 2
    python = choose_python(Path.cwd())
    loops = row_loops(script.read_text(encoding="utf-8-sig", errors="replace")) if script else []
    out.write("実行中: まだ結果ではない。最後の行に「検査: OK」が出るまで、答えない (ここで切れていたら、timeout を延ばしてやり直す)\n")
    out.flush()
    job = stop_together()  # noqa: F841 (このコマンドが動いている間、持っておく)
    started = time.monotonic()
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        code = subprocess.run([str(python), "-X", "utf8", *argv], stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, env={**os.environ, "PYTHONUTF8": "1"}).returncode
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
    for number, line in loops[:5]:
        out.write(f"注意: {script.name} の {number} 行目「{line[:70]}」は、表を 1 行ずつ処理している。pandas の列の計算に書き直す (前の行の結果で次が決まる計算だけは、「# 1 行ずつ: 理由」と書いて残す)\n")
    if code:
        out.write(f"検査: NG — エラーで止まった (終了コード {code}、{seconds:.1f} 秒)。結果は無い。直してやり直すか、未完了と伝える\n")
        return code
    out.write(f"検査: OK — 終わりまで動いた (終了コード 0、{seconds:.1f} 秒)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
