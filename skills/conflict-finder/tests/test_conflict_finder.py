"""conflict_finder_cli のテスト。実行: python -m unittest discover -s skills/conflict-finder/tests -v
本物の全文検索のサーバーには触れない (偽の検索の関数・偽のセッションを使う)。"""
from __future__ import annotations

import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import conflict_finder_cli as cli  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.notes = self.root / "notes"
        self.write("notes/2026/12/改定.md", "---\ncreated: 2026-12-13 09:00:00\n---\n手数料は 0 円\n")
        self.write("notes/2026/01/手順.md", "---\ncreated: 2026-01-10 09:00:00\n---\n# 手順\n1. 注文\n2. 手数料は 1 回 100 円かかる。\n")
        self.write("notes/2026/02/AI.md", "---\nai_generated: codex\nai_reviewed: false\n---\n別の話\n")
        self.write("notes/2026/02/図_手数料.excalidraw.md", "手数料\n")
        self.write("notes/.trash/x.md", "手数料\n")
        self.write("notes/2026/03/表.csv", "手数料,100\n")
        self.write("notes/2026/03/メモ.txt", "手数料のメモ\n")
        self.config = self.root / "config.local.json"
        self.config.write_text(json.dumps({"fulltext": {"url": "http://127.0.0.1:8079"}}), encoding="utf-8")

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_cli(self, *argv: str, rag=None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.root, config_path=self.config, rag=rag)
        return code, out.getvalue(), err.getvalue()

    def fake_rag(self, config, query: str, folder: Path, limit: int) -> list[dict]:
        return [
            {"full_path": str(self.notes / "2026/02/AI.md"), "hybrid_score": 0.8},
            {"full_path": str(self.notes / "2026/01/手順.md"), "hybrid_score": 0.5},
            {"full_path": str(self.notes / "2026/12/改定.md"), "hybrid_score": 1.0},
            {"full_path": str(self.root / "外/他.md"), "hybrid_score": 0.9},
            {"full_path": str(self.notes / "2026/02/図_手数料.excalidraw.md"), "hybrid_score": 0.9},
        ]


class FindTests(Base):
    def test_RAGとキーワードの両方で出たものを先に出し_除くものは出さない(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--query", "手数料", "--keyword", "手数料",
                                    "--keyword", "100 円", "--exclude", "notes/2026/12/改定.md", rag=self.fake_rag)
        self.assertEqual(code, 0, out)
        first = next(l for l in out.splitlines() if l.startswith("1. "))
        self.assertIn("手順.md", first)
        self.assertIn("[RAG+語]", first)
        self.assertIn("語 2/2", first)
        self.assertIn("L6: 2. 手数料は 1 回 100 円かかる。", out)
        self.assertIn("AI.md", out)
        self.assertIn("AI(未レビュー)", out)
        self.assertIn("メモ.txt", out)
        for name in ("改定.md", "図_手数料", ".trash", "他.md", "表.csv"):
            self.assertNotIn(name, out)
        self.assertIn("次に:", out)

    def test_拡張子を指定できる(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--keyword", "手数料", "--ext", "csv", "--no-rag")
        self.assertEqual(code, 0)
        self.assertIn("表.csv", out)
        self.assertNotIn("手順.md", out)

    def test_件数と行数を絞る(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--keyword", "手数料", "--top", "1", "--lines", "1", "--no-rag")
        self.assertEqual(code, 0)
        self.assertIn("1 件 / 全 3 件", out)
        self.assertFalse(any(l.startswith("2. ") for l in out.splitlines()))

    def test_JSONで出す(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--keyword", "100 円", "--json", "--no-rag")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["rag"], "使わない")
        self.assertEqual([Path(c["path"]).name for c in data["candidates"]], ["手順.md"])
        self.assertEqual(data["candidates"][0]["lines"][0]["line"], 6)

    def test_outに書くと画面には件数とパスだけ(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--keyword", "手数料", "--no-rag", "--out", ".handoff/conflict_手数料.md")
        self.assertEqual(code, 0)
        saved = (self.root / ".handoff/conflict_手数料.md").read_text(encoding="utf-8")
        self.assertIn("L6:", saved)
        self.assertNotIn("L6:", out)
        self.assertIn("conflict_手数料.md", out)

    def test_outはhandoffの中だけ(self) -> None:
        code, _, err = self.run_cli("find", "--folder", "notes", "--keyword", "手数料", "--no-rag", "--out", "結果.md")
        self.assertEqual(code, 2)
        self.assertIn(".handoff", err)

    def test_RAGにつながらなくても語の結果は出し_終了コード3(self) -> None:
        def down(*_a):
            raise cli.BackendError("サーバーに接続できません: http://127.0.0.1:8079")
        code, out, err = self.run_cli("find", "--folder", "notes", "--query", "手数料", "--keyword", "100 円", rag=down)
        self.assertEqual(code, 3)
        self.assertIn("手順.md", out)
        self.assertIn("RAG: つながらない", out)
        self.assertIn("サーバーに接続できません", err)

    def test_入力の誤り(self) -> None:
        self.assertEqual(self.run_cli("find", "--folder", "notes")[0], 2)  # 語も文も無い
        code, _, err = self.run_cli("find", "--folder", "無いフォルダ", "--keyword", "a", "--no-rag")
        self.assertEqual(code, 2)
        self.assertIn("フォルダがありません", err)

    def test_見つからなければ試した語を書く(self) -> None:
        code, out, _ = self.run_cli("find", "--folder", "notes", "--keyword", "存在しない語", "--no-rag")
        self.assertEqual(code, 0)
        self.assertIn("候補はありません", out)
        self.assertIn("存在しない語", out)


class HttpTests(Base):
    """社内のサーバーに向けたときの通信 (Windows 認証・証明書・プロキシ)。"""

    def test_設定の既定と読み込み(self) -> None:
        self.config.write_text(json.dumps({"fulltext": {"url": "https://lfs.example.local/"}, "verify_ssl": False,
                                           "use_system_proxy": False, "windows_auth": False}), encoding="utf-8")
        conf = cli.load_config(self.config)
        self.assertEqual(conf.url, "https://lfs.example.local")
        self.assertFalse(conf.verify_ssl)
        self.assertFalse(conf.use_system_proxy)
        self.assertFalse(conf.windows_auth)
        self.assertIn("証明書を確かめずに", " ".join(conf.warnings))
        self.assertEqual(cli.load_config(self.root / "無い.json").url, "http://127.0.0.1:8079")

    def test_Windows認証が使えればrequestsで送りverifyを毎回渡す(self) -> None:
        sent: dict = {}

        class Resp:
            status_code = 200
            headers: dict = {}

            def json(self):
                return {"items": [{"full_path": "C:/x.md"}]}

            def close(self):
                pass

        class Session:
            auth = None
            verify = True
            trust_env = True

            def request(self, method, url, **kw):
                sent.update(method=method, url=url, **kw)
                return Resp()

            def close(self):
                pass

        conf = cli.load_config(self.config)
        with mock.patch.object(cli.windows_http, "_HttpNegotiateAuth", lambda: "AUTH"):
            items = cli.search_rag(conf, "手数料", Path("C:/notes"), 5, session_factory=Session)
        self.assertEqual(items, [{"full_path": "C:/x.md"}])
        self.assertEqual(sent["method"], "POST")
        self.assertTrue(sent["url"].endswith("/api/search/indexed"))
        self.assertIn("verify", sent)
        self.assertEqual(sent["json"]["search_type"], "hybrid")

    def test_プロキシの環境変数があっても_この_PC_のアプリへ直接つなぐ(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers["Content-Length"]))
                body = json.dumps({"items": [{"full_path": "C:/x.md"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.config.write_text(json.dumps({"fulltext": {"url": f"http://127.0.0.1:{server.server_address[1]}"}}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9", "NO_PROXY": "", "no_proxy": ""}):
            with mock.patch.object(cli.windows_http, "_HttpNegotiateAuth", None):
                self.assertEqual(cli.search_rag(cli.load_config(self.config), "手数料", Path("C:/notes"), 5), [{"full_path": "C:/x.md"}])
            conf = cli.load_config(self.config)
            self.assertFalse(conf.use_system_proxy)  # requests で送るとき (Windows 認証) も同じ
            self.assertFalse(cli.load_config(self.root / "無い.json").use_system_proxy)  # 設定ファイルが無いときの既定 (127.0.0.1) も

    def test_401でWindows認証を求められたら理由を出す(self) -> None:
        conf = cli.load_config(self.config)
        err = urllib.error.HTTPError("http://x/api/search/indexed", 401, "Unauthorized", {"WWW-Authenticate": "NTLM"}, io.BytesIO(b""))
        with mock.patch.object(cli.windows_http, "_HttpNegotiateAuth", None), \
                mock.patch.object(cli.urllib.request.OpenerDirector, "open", side_effect=err):
            with self.assertRaises(cli.BackendError) as ctx:
                cli.search_rag(conf, "手数料", self.notes, 5)
        self.assertIn("Windows 認証", str(ctx.exception))

    def test_checkはつながらなければ終了コード3(self) -> None:
        def down(*_a):
            raise cli.BackendError("サーバーに接続できません")
        code, out, _ = self.run_cli("check", rag=down)
        self.assertEqual(code, 3)
        self.assertIn("失敗", out)


if __name__ == "__main__":
    unittest.main()
