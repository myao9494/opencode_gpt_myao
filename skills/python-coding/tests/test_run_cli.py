"""run_cli (プログラムを終わりまで動かし、終わってから結果を見せるコマンド) と、表の見本のテスト。

実行: python -m unittest discover -s skills/python-coding/tests -v   (リポジトリのルートから)
2026-12-24、会社で: Excel の集計のプログラムが終わる前に、for 文の途中の出力を確定した答えとして出した。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
CLI = SKILL_DIR / "scripts" / "run_cli.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "references"))

import run_cli  # noqa: E402

HAS_PANDAS = all(importlib.util.find_spec(name) for name in ("pandas", "numpy", "openpyxl"))


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve() / "作業 フォルダ"
        self.work.mkdir()

    def script(self, name: str, text: str) -> str:
        (self.work / name).write_text(text, encoding="utf-8")
        return name

    def run_cli(self, *argv: str) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}  # Windows の既定の文字コードで動かす
        done = subprocess.run([sys.executable, str(CLI), *argv], cwd=self.work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        return done.returncode, done.stdout.decode("utf-8")


class RunTests(Workspace):
    def test_終わったら_結果と検査OKを最後に出す(self) -> None:
        self.script("集計.py", 'import sys\nprint("合計", 35, sys.argv[1:])\n')
        code, out = self.run_cli("集計.py", "部品.csv", "--月", "12")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        self.assertRegex(lines[0], r"^実行中: .*まだ結果ではない")
        self.assertIn("合計 35 ['部品.csv', '--月', '12']", out)
        self.assertRegex(lines[-1], r"^検査: OK — 終わりまで動いた \(終了コード 0、[\d.]+ 秒\)")

    def test_終わる前は_途中の出力を見せない(self) -> None:
        self.script("長い.py", 'import time\nprint("途中の合計 10", flush=True)\ntime.sleep(30)\nprint("合計 35")\n')
        process = subprocess.Popen([sys.executable, str(CLI), "長い.py"], cwd=self.work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        time.sleep(3)
        process.kill()  # OpenCode の時間切れ (既定 2 分) と同じく、外から止める
        out = process.communicate(timeout=30)[0].decode("utf-8")
        self.assertIn("まだ結果ではない", out)
        self.assertNotIn("途中の合計", out)
        self.assertNotIn("検査: OK —", out)

    def test_外から止められたら_動かしていたプログラムも止まる(self) -> None:
        self.script("長い.py", 'import time\nfrom pathlib import Path\ntime.sleep(5)\nPath("後から.txt").write_text("x", encoding="utf-8")\n')
        process = subprocess.Popen([sys.executable, str(CLI), "長い.py"], cwd=self.work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        time.sleep(2)
        process.kill()
        process.communicate(timeout=30)
        time.sleep(5)
        if os.name == "nt":
            self.assertFalse((self.work / "後から.txt").exists())

    def test_エラーで止まったら_出力は結果ではないと示し_終了コードを返す(self) -> None:
        self.script("失敗.py", 'print("途中の合計 10")\nraise ValueError("数量が空")\n')
        code, out = self.run_cli("失敗.py")
        self.assertEqual(code, 1)
        self.assertLess(out.index("結果ではない。答えに使わない"), out.index("途中の合計 10"))
        self.assertIn("数量が空", out)
        self.assertRegex(out.splitlines()[-1], r"^検査: NG — エラーで止まった \(終了コード 1")

    def test_モジュールと1行のコードも動かせる(self) -> None:
        self.assertIn("3", self.run_cli("-c", "print(1+2)")[1])
        self.script("test_a.py", "import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n")
        code, out = self.run_cli("-m", "unittest", "test_a")
        self.assertEqual(code, 0, out)
        self.assertIn("Ran 1 test", out)

    def test_引数が無い_ファイルが無い(self) -> None:
        self.assertEqual(self.run_cli()[0], 2)
        code, out = self.run_cli("無い.py")
        self.assertEqual(code, 2)
        self.assertIn("ファイルがありません", out)

    def test_作業フォルダのvenvがあれば_それを使う(self) -> None:
        self.assertEqual(run_cli.choose_python(self.work), Path(sys.executable))
        own = self.work / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
        own.parent.mkdir(parents=True)
        own.write_bytes(b"")
        self.assertEqual(run_cli.choose_python(self.work), own)

    def test_パッケージが無いときは_入れ方を示す(self) -> None:
        self.script("a.py", 'raise ModuleNotFoundError("No module named \'pandas\'", name="pandas")\n')
        self.assertRegex(self.run_cli("a.py")[1], r"pandas が、この Python .*に入っていません.*pip install")

    def test_まだ書いていない自作のファイルを_パッケージの不足と決めつけない(self) -> None:
        self.script("test_a.py", "import 集計\n")
        output = self.run_cli("-m", "unittest", "test_a")[1]
        self.assertIn("集計.py", output)
        self.assertNotIn("入っていません", output)


class EndToEndTests(Workspace):
    """2026-12-25、利用者 (会社で): 「エンドトゥエンドの試験も、こちらから要求しないとやらない。実際に動くところまでテストをするマインドになっていない」。"""

    def test_テストが通っただけでは_完了ではないと示す(self) -> None:
        self.script("test_a.py", "import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n")
        last = self.run_cli("-m", "unittest", "test_a")[1].splitlines()[-1]
        self.assertRegex(last, r"^検査: OK — .*テストは通った.*まだ完了ではない.*本物の入力")
        self.script("a.py", "print(1)\n")
        self.assertNotIn("まだ完了ではない", self.run_cli("a.py")[1])

    def test_テストの無いプログラムを動かしたら_知らせる(self) -> None:
        """手順を読んでも、テストを書かずに実装することがある (Haiku の低で 5 件中 1 件)。"""
        self.script("集計.py", "print(1)\n")
        self.assertRegex(self.run_cli("集計.py")[1], r"注意: 集計\.py のテスト \(test_集計\.py\) が無い")
        (self.work / "tests").mkdir()
        self.script("tests/test_集計.py", "")
        self.assertNotIn("のテスト (", self.run_cli("集計.py")[1])
        self.script("src.py", "print(1)\n")
        self.script("test_src.py", "print(1)\n")
        self.assertNotIn("のテスト (", self.run_cli("src.py")[1])
        self.assertNotIn("のテスト (", self.run_cli("test_src.py")[1])
        self.assertNotIn("のテスト (", self.run_cli("-c", "print(1)")[1])

    def test_テストが0件なら_通ったことにしない(self) -> None:
        self.script("test_a.py", "x = 1\n")
        code, out = self.run_cli("-m", "unittest", "test_a")
        self.assertNotEqual(code, 0, out)
        self.assertRegex(out.splitlines()[-1], r"^検査: NG")

    @unittest.skipUnless(HAS_PANDAS, "pandas・numpy・openpyxl が無い")
    def test_書いたファイルの中身を示す(self) -> None:
        self.script("a.py", 'import pandas as pd\nt = pd.DataFrame({"品番": ["A", "B"], "数量": [1, 2]})\nt.to_excel("集計.xlsx", index=False, sheet_name="結果")\n'
                            't.to_csv("集計.csv", index=False, encoding="utf-8-sig")\nopen("空.txt", "w").close()\n')
        out = self.run_cli("a.py")[1]
        self.assertRegex(out, r"書いたファイル: 集計\.xlsx — シート「結果」2 行、列: 品番・数量")
        self.assertRegex(out, r"書いたファイル: 集計\.csv — 2 行、列: 品番・数量")
        self.assertRegex(out, r"書いたファイル: 空\.txt — 注意: 空")

    def test_元からあったファイルを書き換えたら_上書きと示す(self) -> None:
        self.script("元.csv", "品番\n1\n")
        self.script("触らない.csv", "品番\n1\n")
        self.script("a.py", 'open("元.csv", "w", encoding="utf-8").write("品番\\n1\\n2\\n")\n')
        out = self.run_cli("a.py")[1]
        self.assertRegex(out, r"上書きしたファイル: 元\.csv — 2 行")
        self.assertNotIn("触らない", out)

    @unittest.skipUnless(HAS_PANDAS, "pandas・numpy・openpyxl が無い")
    def test_元の表と比べて_消えた列を自動で示す(self) -> None:
        """compare は、頼んでも使われないことがある (Haiku の低で 2 件とも)。動かしただけで、消えた列が見えるようにする。"""
        self.script("元.csv", "品番,図番(旧),図番(新),数量\n1,A,A,5\n2,B,B,6\n")
        self.script("関係ない.csv", "名前,日付\nx,1\n")
        self.script("a.py", 'import pandas as pd\npd.read_csv("元.csv", dtype=str).drop(columns=["図番(新)", "数量"]).to_excel("後.xlsx", index=False)\n')
        out = self.run_cli("a.py")[1]
        self.assertRegex(out, r"元\.csv と 後\.xlsx を比べると: 行 2 → 2、消えた列: 図番\(新\) \(図番\(旧\) と中身が同じ\)・数量 \(同じ中身の列が無い\)。.*残す.*戻す")
        self.assertNotIn("関係ない", out)

    @unittest.skipUnless(HAS_PANDAS, "pandas・numpy・openpyxl が無い")
    def test_列も行も消えていなければ_比べた結果は出さない(self) -> None:
        self.script("元.csv", "品番,数量\n1,5\n2,6\n")
        self.script("a.py", 'import pandas as pd\npd.read_csv("元.csv", dtype=str).assign(工場="東").to_excel("後.xlsx", index=False)\n')
        self.assertNotIn("比べると", self.run_cli("a.py")[1])

    def test_消したファイルを示す(self) -> None:
        self.script("元.csv", "品番\n1\n")
        self.script("a.py", 'import os\nos.remove("元.csv")\n')
        self.assertRegex(self.run_cli("a.py")[1], r"消したファイル: 元\.csv")


class RowLoopTests(Workspace):
    def found(self, code: str) -> list[int]:
        return [line for line, _ in run_cli.row_loops(code)]

    def test_表を1行ずつ回すfor文を見つける(self) -> None:
        for code in ("for i, r in df.iterrows():\n    t += r['a']\n", "for r in df.itertuples():\n    pass\n", "for row in ws.iter_rows(min_row=2):\n    pass\n", "for i in range(len(df)):\n    x = df.iloc[i]\n",
                     "for row in csv.DictReader(f):\n    t += int(row['a'])\n", "t = sum(int(r['a']) for r in csv.DictReader(f))\n", "for i in range(2, ws.max_row + 1):\n    pass\n", "df['c'] = df.apply(lambda r: r['a'] * 2, axis=1)\n"):
            self.assertEqual(self.found(code), [1], code)

    def test_ファイルやシートを回すfor文_理由を書いたfor文は_知らせない(self) -> None:
        for code in ("for path in folder.glob('*.xlsx'):\n    frames.append(pd.read_excel(path))\n", "for name, df in sheets.items():\n    pass\n", "for i in range(len(names)):\n    pass\n", "df['c'] = df['a'].apply(str)\n",
                     "# 1 行ずつ: 前の行の残高で、次の行が決まる\nfor r in df.itertuples():\n    pass\n", "for r in df.itertuples():  # 1 行ずつ: 前の行の残高で決まる\n    pass\n", "壊れた ( コード\n"):
            self.assertEqual(self.found(code), [], code)

    def test_実行の結果に_書き直すよう知らせる(self) -> None:
        self.script("a.py", "import csv, io\nt = 0\nfor r in csv.DictReader(io.StringIO('a\\n1\\n2\\n')):\n    t += int(r['a'])\nprint(t)\n")
        code, out = self.run_cli("a.py")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"注意: a\.py の 3 行目.*1 行ずつ.*pandas")
        self.assertTrue(out.splitlines()[-1].startswith("検査: OK"))


@unittest.skipUnless(HAS_PANDAS, "pandas・numpy・openpyxl が無い")
class TableExampleTests(Workspace):
    """references/table_example.py: AI がまねる見本。見本が壊れていたら、書くコードも壊れる。"""

    def setUp(self) -> None:
        super().setUp()
        import pandas as pd
        import table_example
        self.pd, self.example = pd, table_example

    def test_品目ごとに集計し_元の行数と合計が合う(self) -> None:
        orders = self.pd.DataFrame({"品番": ["A1", "A1", "B2"], "数量": ["10", "5", "2"]})
        prices = self.pd.DataFrame({"品番": ["A1", "B2"], "単価": [100, 2000]})
        result = self.example.summarize(orders, prices)
        self.assertEqual(result.to_dict("records"), [{"品番": "A1", "数量": 15, "金額": 1500}, {"品番": "B2", "数量": 2, "金額": 4000}])

    def test_数字でない数量_単価の無い品番_重複した単価は_止める(self) -> None:
        orders = self.pd.DataFrame({"品番": ["A1", "B2"], "数量": ["10", "二"]})
        prices = self.pd.DataFrame({"品番": ["A1", "B2"], "単価": [100, 2000]})
        with self.assertRaisesRegex(ValueError, "数量.*数字でない.*2 行目"):
            self.example.summarize(orders, prices)
        good = self.pd.DataFrame({"品番": ["A1", "C3"], "数量": [1, 2]})
        with self.assertRaisesRegex(ValueError, "単価が無い品番.*C3"):
            self.example.summarize(good, prices)
        with self.assertRaises(ValueError):
            self.example.summarize(orders.iloc[:1], self.pd.concat([prices, prices]))

    def test_Excelから_runで最後まで動く_for文が無い(self) -> None:
        with self.pd.ExcelWriter(self.work / "受注.xlsx") as writer:
            self.pd.DataFrame({"品番": ["A1", "B2"], "数量": [10, 2]}).to_excel(writer, sheet_name="受注", index=False)
            self.pd.DataFrame({"品番": ["A1", "B2"], "単価": [100, 2000]}).to_excel(writer, sheet_name="単価", index=False)
        code, out = self.run_cli(str(SKILL_DIR / "references" / "table_example.py"), "受注.xlsx")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"完了: 入力 2 行 → 出力 2 行、金額の合計 5,000")
        self.assertNotIn("1 行ずつ処理している", out)  # 見本のテストはこのファイルなので、「テストが無い」の知らせは出てよい


@unittest.skipUnless(HAS_PANDAS and importlib.util.find_spec("matplotlib"), "pandas・matplotlib が無い")
class ChartTests(Workspace):
    """図・グラフ。2026-12-25: matplotlib が無いと、AI が run.bat を避けて別の Python で描いた。利用者の了承で、最初から入れる。"""

    def test_見本は_表から日本語の図を最後まで描く(self) -> None:
        self.script("売上.csv", "月,売上\n10月,120\n11月,95\n12月,150\n")
        code, out = self.run_cli(str(SKILL_DIR / "references" / "chart_example.py"), "売上.csv")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"書いたファイル: 売上\.png — 画像 \d+×\d+")
        self.assertRegex(out, r"完了: 入力 3 行 → 図 1 枚")
        self.assertNotRegex(out, r"Glyph .* missing")  # 日本語の字体が無いと、文字が □ になる
        self.assertEqual((self.work / "売上.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_見本の縦軸は_1e6でなく桁区切りの数字(self) -> None:
        code = ("import sys\nsys.path.insert(0, sys.argv[1])\nimport chart_example as c, pandas as pd\nfrom pathlib import Path\nc.plt.close = lambda figure: None\n"
                "c.draw(pd.DataFrame({'月': ['a', 'b'], '売上': [1200000, 950000]}), Path('x.png'))\naxis = c.plt.gcf().axes[0].yaxis\n"
                "print('軸:', repr(axis.get_offset_text().get_text()), [t.get_text() for t in axis.get_ticklabels()][-1])\n")
        out = self.run_cli("-c", code, str(SKILL_DIR / "references"))[1]
        self.assertRegex(out, r"軸: '' \d,\d{3},\d{3}")

    def test_画面に出す命令があっても_止まらない(self) -> None:
        """plt.show() は窓を閉じるまで待つので、AI が動かすと時間切れになる。"""
        self.script("a.py", 'import matplotlib\nimport matplotlib.pyplot as plt\nplt.plot([1, 2])\nplt.show()\nprint(matplotlib.get_backend().lower())\n')
        code, out = self.run_cli("a.py")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"(?m)^agg\r?$")


if __name__ == "__main__":
    unittest.main()
