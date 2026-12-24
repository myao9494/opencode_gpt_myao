"""check_cli (書く前に使えるパッケージかを確かめる packages と、消す・残すを間違えていないかを確かめる compare) のテスト。

実行: python -m unittest discover -s skills/python-coding/tests -v   (リポジトリのルートから)
2026-12-25、利用者 (会社で): 「この列を残して他の列は被ってなければ残してほしい」と頼むと、残すべき列の方を消した。
pip で入れられないライブラリで実装してしまい、後から「インストールできませんでした」となった。ネットワークには出ない (pip は偽物)。
"""
from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
CLI = SKILL_DIR / "scripts" / "run_cli.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import check_cli  # noqa: E402

HAS_PANDAS = all(importlib.util.find_spec(name) for name in ("pandas", "openpyxl"))
PYTHON = Path(sys.executable)
INSTALLED = next(d.metadata["Name"] for d in importlib.metadata.distributions() if d.metadata["Name"])  # この Python に入っているもの (pip の無い .venv もある)


class FakePip:
    """pip の代わり。呼ばれた引数を残し、決めた結果を返す。"""

    def __init__(self, code: int = 0, out: str = "", err: str = "") -> None:
        self.result, self.calls = (code, out, err), []

    def __call__(self, args: list[str], **_: object) -> subprocess.CompletedProcess:
        self.calls.append(args)
        return subprocess.CompletedProcess(args, *self.result)


def no_program(_: str) -> None:
    return None


class PackageTests(unittest.TestCase):
    def status(self, spec: str, pip: FakePip, which: object = no_program) -> tuple[str, str]:
        return check_cli.package_status(spec, PYTHON, pip, which)

    def test_標準ライブラリと入っているものは_pipを呼ばずに使える(self) -> None:
        pip = FakePip()
        self.assertEqual(self.status("json", pip)[0], "ok")
        self.assertRegex(self.status("json", pip)[1], "標準ライブラリ")
        self.assertEqual(self.status(INSTALLED, pip)[0], "ok")
        self.assertEqual(pip.calls, [])

    def test_入れられるものは_入れずに調べて_先に聞くと示す(self) -> None:
        pip = FakePip(0, "Would install nai-pack-1.2.3 fuzoku-0.4\n")
        level, text = self.status("nai-pack", pip)
        self.assertEqual(level, "ask")
        self.assertRegex(text, r"まだ入っていない.*nai-pack-1\.2\.3 fuzoku-0\.4.*聞")
        args = pip.calls[0]
        self.assertIn("--dry-run", args)  # 確かめるだけ。入れない
        self.assertEqual(args[args.index("--only-binary") + 1], ":all:")  # 配布元のコードを動かさない。ビルドの要るものは会社では入らない

    def test_wheelが無い_名前が無いものは_使えない(self) -> None:
        level, text = self.status("nai-pack", FakePip(1, "", "ERROR: No matching distribution found for nai-pack\n"))
        self.assertEqual(level, "ng")
        self.assertRegex(text, r"入れられない.*(名前|wheel)")

    def test_つながらないときは_無いと決めつけない(self) -> None:
        level, text = self.status("nai-pack", FakePip(1, "", "WARNING: Retrying (Retry(total=0)) after connection broken by 'NewConnectionError'\nERROR: No matching distribution found for nai-pack\n"))
        self.assertEqual(level, "ng")
        self.assertRegex(text, r"接続できず.*確かめられない")

    def test_pipが無いPythonでは_無いと決めつけない(self) -> None:
        level, text = self.status("nai-pack", FakePip(1, "", "python.exe: No module named pip\n"))
        self.assertEqual(level, "ng")
        self.assertRegex(text, r"pip が無く.*確かめられない")

    def test_別のプログラムが要るものは_無ければ使えない(self) -> None:
        pip = FakePip(0, "Would install graphviz-0.21\n")
        level, text = self.status("graphviz", pip)
        self.assertEqual(level, "ng")
        self.assertRegex(text, r"別のプログラム dot .*この PC に無い")
        self.assertNotEqual(self.status("graphviz", pip, lambda name: "C:/bin/dot.exe")[0], "ng")

    def test_古いpipでは_downloadで確かめる(self) -> None:
        class OldPip(FakePip):
            def __call__(self, args: list[str], **_: object) -> subprocess.CompletedProcess:
                self.calls.append(args)
                if "--dry-run" in args:
                    return subprocess.CompletedProcess(args, 2, "", "no such option: --dry-run")
                return subprocess.CompletedProcess(args, 0, "Successfully downloaded nai-pack\n", "")
        pip = OldPip()
        self.assertEqual(self.status("nai-pack", pip)[0], "ask")
        self.assertIn("download", pip.calls[1])

    def test_importの名前で聞かれても_pipの名前で調べる(self) -> None:
        pip = FakePip(0, "Would install opencv-python-4.1\n")
        level, text = self.status("cv2", pip)
        self.assertEqual(level, "ask")
        self.assertIn("opencv-python", pip.calls[0])
        self.assertRegex(text, r"^cv2 \(pip の名前は opencv-python\): まだ入っていない")

    def test_使えないときは_いま入っているものを示す(self) -> None:
        done = subprocess.run([sys.executable, "-X", "utf8", str(CLI), "packages", "a b"], cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stdout, r"いま入っているもの: .*" + INSTALLED)

    def test_パッケージの名前でないものは_pipに渡さない(self) -> None:
        pip = FakePip()
        for bad in ("--index-url=http://x", "git+https://x/y", "../x", "a b"):
            self.assertEqual(self.status(bad, pip)[0], "ng", bad)
        self.assertEqual(pip.calls, [])


@unittest.skipUnless(HAS_PANDAS, "pandas・openpyxl が無い")
class CompareTests(unittest.TestCase):
    """元の表と結果の表を比べて、消す・残すの取り違えを見つける。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        import pandas as pd
        self.pd = pd
        self.before = pd.DataFrame({"品番": ["0001", "0002", "0003"], "図番(旧)": ["A", "B", "C"], "図番(新)": ["A", "B", "C"], "数量": [1, 2, 3], "必要数": [1, 2, 4]})
        self.before.to_excel(self.work / "元.xlsx", index=False)

    def compare(self, after: object, *options: str, name: str = "結果.xlsx") -> tuple[int, str]:
        after.to_excel(self.work / name, index=False)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
        done = subprocess.run([sys.executable, str(CLI), "compare", "元.xlsx", name, *options], cwd=self.work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        return done.returncode, done.stdout.decode("utf-8")

    def test_残す列があり_消えたのは同じ中身の列だけならOK(self) -> None:
        code, out = self.compare(self.before.drop(columns="図番(旧)"), "--keep", "図番(新)")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"消えた列: 図番\(旧\) .*図番\(新\) と中身が同じ")
        self.assertRegex(out.splitlines()[-1], r"^検査: OK")

    def test_残す列を消したらNG(self) -> None:
        code, out = self.compare(self.before.drop(columns="図番(新)"), "--keep", "図番(新)")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"残す列「図番\(新\)」が、結果に無い")
        self.assertRegex(out.splitlines()[-1], r"^検査: NG")

    def test_中身の違う列が消えたらNG_消すと言われた列ならOK(self) -> None:
        after = self.before.drop(columns=["図番(旧)", "必要数"])
        code, out = self.compare(after, "--keep", "図番(新)")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"必要数.*同じ中身の列が無い")
        self.assertEqual(self.compare(after, "--keep", "図番(新)", "--drop", "必要数")[0], 0)

    def test_残す列の値が変わったらNG_先頭の0も見る(self) -> None:
        code, out = self.compare(self.before.assign(品番=[1, 2, 3]), "--keep", "品番")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"「品番」の値が 3 行で変わった.*'0001' → '1'")

    def test_行が消えたら_例を示してNG_行を消す依頼ならOK(self) -> None:
        code, out = self.compare(self.before.head(2), "--keep", "図番(新)")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"行: 3 → 2")
        self.assertRegex(out, r"結果に無い行が 1 行.*0003")
        self.assertEqual(self.compare(self.before.head(2), "--keep", "図番(新)", "--rows-dropped", "1")[0], 0)
        self.assertEqual(self.compare(self.before.head(1), "--keep", "図番(新)", "--rows-dropped", "1")[0], 1)

    def test_並べ替えと重複行の削除は_消えた行に数えない(self) -> None:
        doubled = self.pd.concat([self.before, self.before.head(1)])
        doubled.to_excel(self.work / "元.xlsx", index=False)
        code, out = self.compare(self.before.iloc[::-1], "--keep", "図番(新)")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"行: 4 → 3.*重複")

    def test_結果にまだ同じ中身の列があれば_知らせる(self) -> None:
        self.assertRegex(self.compare(self.before, "--keep", "図番(新)")[1], r"中身が同じ列が残っている: 図番\(旧\) = 図番\(新\)")

    def test_列の名前を変えただけなら_消えたとは言わない(self) -> None:
        code, out = self.compare(self.before.rename(columns={"必要数": "所要数", "図番(新)": "図番"}), "--keep", "図番(新)")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"名前が変わった列: 必要数 → 所要数")
        self.assertRegex(out, r"名前が変わった列: 図番\(新\) → 図番")

    def test_元に無い列の名前を渡したら_使い方の誤り(self) -> None:
        code, out = self.compare(self.before, "--keep", "図番")
        self.assertEqual(code, 2, out)
        self.assertRegex(out, r"「図番」は、元の表に無い.*品番")

    def test_ShiftJISのCSVも読める(self) -> None:
        self.before.to_csv(self.work / "元.csv", index=False, encoding="cp932")
        self.before.to_csv(self.work / "後.csv", index=False, encoding="utf-8-sig")
        self.assertEqual(check_cli.main(["compare", str(self.work / "元.csv"), str(self.work / "後.csv"), "--keep", "品番"]), 0)


if __name__ == "__main__":
    unittest.main()
