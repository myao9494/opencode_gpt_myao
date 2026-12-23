"""browser-session のテスト。実行: python -m unittest discover -s skills/browser-session/tests -v   (リポジトリのルートから)

- 偽の WebSocket (CDP) のサーバーで、標準ライブラリだけの接続部分を確かめる (会社と同じく、ブラウザが無くても動く)
- Chrome / Edge があれば、画面なしで起動して、つなぎ直しと止める仕組みを、本物で確かめる (無ければ飛ばす)
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import io
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import browser_cli as cli  # noqa: E402
import browser_lib  # noqa: E402
import cdp  # noqa: E402

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def read_frame(conn: socket.socket) -> tuple[int, bytes]:
    head = conn.recv(2, socket.MSG_WAITALL)
    opcode, length = head[0] & 0x0F, head[1] & 0x7F
    masked = head[1] & 0x80
    if length == 126:
        length = struct.unpack("!H", conn.recv(2, socket.MSG_WAITALL))[0]
    elif length == 127:
        length = struct.unpack("!Q", conn.recv(8, socket.MSG_WAITALL))[0]
    mask = conn.recv(4, socket.MSG_WAITALL) if masked else b""
    data = conn.recv(length, socket.MSG_WAITALL) if length else b""
    if mask:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return opcode, data


def frame(opcode: int, data: bytes, final: bool = True) -> bytes:
    first = (0x80 if final else 0) | opcode
    if len(data) < 126:
        return bytes([first, len(data)]) + data
    if len(data) < 65536:
        return bytes([first, 126]) + struct.pack("!H", len(data)) + data
    return bytes([first, 127]) + struct.pack("!Q", len(data)) + data


class FakeCdpServer:
    """1 つの接続を受け、メッセージごとに決まった応答を返す、偽の CDP のサーバー。"""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.received: list[dict] = []
        self.masked: list[bool] = []
        self.origin_sent = None
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        conn, _ = self.sock.accept()
        request = b""
        while b"\r\n\r\n" not in request:
            request += conn.recv(1024)
        headers = dict(line.split(": ", 1) for line in request.decode().split("\r\n")[1:] if ": " in line)
        self.origin_sent = "Origin" in headers
        accept = base64.b64encode(hashlib.sha1((headers["Sec-WebSocket-Key"] + GUID).encode()).digest()).decode()
        conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        while True:
            try:
                opcode, data = read_frame(conn)
            except (OSError, IndexError):
                return
            if opcode == 0x8:
                conn.close()
                return
            if opcode == 0xA:
                continue
            message = json.loads(data)
            self.received.append(message)
            method, mid = message["method"], message["id"]
            if method == "Test.event":  # 応答の前に、イベントと ping を挟む
                conn.sendall(frame(0x1, json.dumps({"method": "Page.loadEventFired", "params": {}}).encode()))
                conn.sendall(frame(0x9, b"hi"))
                conn.sendall(frame(0x1, json.dumps({"id": mid, "result": {"ok": True}}).encode()))
            elif method == "Test.big":  # 長い応答 (127 の長さ)
                conn.sendall(frame(0x1, json.dumps({"id": mid, "result": {"data": "あ" * 30000}}).encode()))
            elif method == "Test.fragmented":  # 断片に分けた応答
                body = json.dumps({"id": mid, "result": {"part": "ok"}}).encode()
                conn.sendall(frame(0x1, body[:10], final=False) + frame(0x0, body[10:]))
            elif method == "Test.error":
                conn.sendall(frame(0x1, json.dumps({"id": mid, "error": {"message": "だめ"}}).encode()))
            elif method == "Test.silent":
                pass
            else:
                conn.sendall(frame(0x1, json.dumps({"id": mid, "result": {"echo": message["params"]}}).encode()))


class FakeVersionServer:
    """/json/version に、決まった ID のブラウザとして答える、偽のデバッグの口。"""

    def __init__(self, guid: str) -> None:
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps({"Browser": "Fake/1", "webSocketDebuggerUrl": f"ws://127.0.0.1:{test.port}/devtools/browser/{guid}"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class HttpTests(unittest.TestCase):
    def test_プロキシの環境変数があっても_専用ブラウザへ直接つなぐ(self) -> None:
        server = FakeVersionServer("abc")
        self.addCleanup(server.close)
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9", "NO_PROXY": "", "no_proxy": ""}), mock.patch.object(urllib.request, "_opener", None):  # _opener: 前の接続の設定を使い回さない
            self.assertEqual(cdp.http_json(server.port, "/json/version")["Browser"], "Fake/1")


class WebSocketTests(unittest.TestCase):
    def test_応答_イベント_ping_長い応答_断片_エラー(self) -> None:
        server = FakeCdpServer()
        client = cdp.Cdp(f"ws://127.0.0.1:{server.port}/devtools/page/X", timeout=3)
        try:
            self.assertEqual(client.call("Test.echo", text="日本語" * 100)["echo"]["text"], "日本語" * 100)  # 送る側の長さ 126
            self.assertEqual(client.call("Test.event"), {"ok": True})
            self.assertEqual(client.events[0]["method"], "Page.loadEventFired")
            self.assertIsNotNone(client.wait_event("Page.loadEventFired", timeout=0.1))
            self.assertEqual(len(client.call("Test.big")["data"]), 30000)
            self.assertEqual(client.call("Test.fragmented"), {"part": "ok"})
            with self.assertRaises(cdp.CdpError):
                client.call("Test.error")
            with self.assertRaises(cdp.CdpTimeout):
                client.call("Test.silent", timeout=0.3)
            self.assertFalse(server.origin_sent)  # Origin を送らない (Chrome の --remote-allow-origins が要らない)
        finally:
            client.close()

    def test_この_PC_以外にはつながない(self) -> None:
        for url in ("ws://192.168.0.10:9222/devtools/page/X", "ws://example.com/x", "wss://127.0.0.1/x"):
            with self.assertRaises(cdp.CdpError, msg=url):
                cdp.WebSocket(url, timeout=0.5)


class FakePage(browser_lib.Page):
    """要素の情報を差し替えて、止める仕組みだけを確かめる。"""

    def __init__(self, info: dict, allow_submit: bool = False, method: str = "") -> None:
        self.allow_submit = allow_submit
        self.info_value = info
        self.method = method
        self.clicked = False

    def find(self, selector=None, text=None, nth=0, exact=False):  # noqa: ANN001, ANN201
        return self.info_value

    def _mouse_click(self, x, y, clicks=1):  # noqa: ANN001, ANN201
        self.clicked = True

    def js(self, expression, await_promise=True):  # noqa: ANN001, ANN201
        return self.method


class GuardTests(unittest.TestCase):
    def test_送信_削除などの文字と_POSTの送信ボタンは止め_許可で押す(self) -> None:
        base = {"x": 1, "y": 1, "tag": "button", "type": "", "form_method": "", "disabled": False}
        cases = [({"text": "送信する"}, True), ({"text": "削除"}, True), ({"text": "Submit"}, True), ({"text": "申請"}, True),
                 ({"text": "保存", "form_method": "post"}, True), ({"text": "検索", "type": "submit", "form_method": "get"}, False),
                 ({"text": "次へ", "tag": "a"}, False), ({"text": "詳細を見る"}, False)]
        for change, blocked in cases:
            page = FakePage({**base, **change})
            if blocked:
                with self.assertRaises(browser_lib.DangerousAction, msg=change):
                    page.click(text="x")
                allowed = FakePage({**base, **change}, allow_submit=True)
                allowed.click(text="x")
                self.assertTrue(allowed.clicked)
            else:
                page.click(text="x")
                self.assertTrue(page.clicked, change)

    def test_POSTのフォームのEnterは止める(self) -> None:
        with self.assertRaises(browser_lib.DangerousAction):
            FakePage({}, method="post").press("Enter")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = Path(self._tmp.name).resolve()
        self.config = self.cwd / "cfg.json"
        self.profile = self.cwd / "profile"
        self.config.write_text(json.dumps({"browser": "chrome", "executable": "/無い/chrome", "profile_dir": str(self.profile)}), encoding="utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.cwd, config_path=self.config)
        return code, out.getvalue(), err.getvalue()

    def test_ブラウザが無ければ自分で起動しようとし_人に起動を頼まない(self) -> None:
        code, out, _ = self.run_cli("status")
        self.assertEqual(code, 3)
        self.assertIn("自動で起動", out)
        (self.cwd / "a.py").write_text("print(1)", encoding="utf-8")
        for command in (["start"], ["tabs"], ["open", "http://127.0.0.1/"], ["download", "http://127.0.0.1/a.pdf"], ["run", "a.py"]):
            code, _, err = self.run_cli(*command)  # 起動しようとして、設定の誤り (実行ファイルが無い) で止まる
            self.assertEqual(code, 2, command)
            self.assertIn("executable", err, command)
        for command in (["snapshot"], ["text"], ["use", "1"], ["close"]):  # 読むタブが無いので、起動しても意味が無い
            code, _, err = self.run_cli(*command)
            self.assertEqual(code, 2, command)
            self.assertIn("open <URL>", err, command)
            self.assertNotIn("先に start", err, command)

    def test_設定の検査(self) -> None:
        for bad in ({"browser": "firefox"}, {"executable": "/無い/chrome"}):
            self.config.write_text(json.dumps({"profile_dir": str(self.profile), **bad}), encoding="utf-8")
            code = self.run_cli("start")[0]
            self.assertEqual(code, 2, bad)

    def write_port_file(self, profile: Path, port: int, guid: str) -> None:
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/{guid}", encoding="utf-8")

    def test_ほかのブラウザがポートで答えても_専用ブラウザとは見なさない(self) -> None:
        # 1.21.5: 以前は、9222 番で答えるものなら何でも「起動済み」として使い、普段のブラウザを操作しようとして失敗した
        server = FakeVersionServer("other")
        self.addCleanup(server.close)
        config = {"browser": "chrome", "port": server.port, "profile_dir": str(self.profile)}  # 以前の設定の port は、読むだけで使わない
        self.config.write_text(json.dumps({**config, "executable": "/無い/chrome"}), encoding="utf-8")
        self.assertIsNone(cli.running_port(cli.load_config(self.config)))
        self.assertEqual(self.run_cli("status")[0], 3)
        self.write_port_file(self.profile, server.port, "mine")  # 前の専用ブラウザの記録。同じポートを、いまは別のブラウザが使っている
        self.assertIsNone(cli.running_port(cli.load_config(self.config)))
        self.write_port_file(self.profile, server.port, "other")
        self.assertEqual(cli.running_port(cli.load_config(self.config)), server.port)

    def test_予備のプロファイルで動いていれば_それを使う(self) -> None:
        server = FakeVersionServer("spare")
        self.addCleanup(server.close)
        base, spare = cli.profile_candidates({"browser": "chrome", "profile_dir": str(self.profile)})[:2]
        self.assertEqual((base, spare), (self.profile, self.cwd / "profile-2"))
        self.write_port_file(base, free_port(), "stale")
        self.write_port_file(spare, server.port, "spare")
        self.assertEqual(cli.running_port(cli.load_config(self.config)), server.port)

    def test_起動の引数は_専用のプロファイルと空きポート(self) -> None:
        args = cli.launch_args("msedge.exe", self.profile, headless=False)
        self.assertIn("--remote-debugging-port=0", args)  # 0 のときだけ、ブラウザは DevToolsActivePort に印を書く
        self.assertIn("--remote-debugging-address=127.0.0.1", args)
        self.assertIn(f"--user-data-dir={self.profile}", args)

    def test_スクリプトは作業フォルダの中の_py_だけ(self) -> None:
        outside = Path(tempfile.mkdtemp()) / "a.py"
        outside.write_text("print(1)", encoding="utf-8")
        self.addCleanup(outside.unlink)
        (self.cwd / "a.txt").write_text("x", encoding="utf-8")
        for raw in (str(outside), "a.txt", "無い.py"):
            with self.assertRaises(cli.CliError):
                cli.resolve_script(raw, self.cwd)

    def test_削除_シェルを使わない(self) -> None:
        for name in ("browser_cli.py", "browser_lib.py", "cdp.py"):
            source = (SKILL_DIR / "scripts" / name).read_text(encoding="utf-8")
            for needle in (".unlink(", "rmtree", "os.remove", "shell=True", "os.system", "eval(", "urlopen(\"http://0", "0.0.0.0"):
                self.assertNotIn(needle, source, f"{name}: {needle}")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def chrome_path() -> str | None:
    for browser in ("chrome", "edge"):
        try:
            return cli.find_executable(browser, "")
        except cli.CliError:
            continue
    return None


def stop_tree(process: subprocess.Popen) -> None:
    """自分が起動したブラウザを、子のプロセスごと止める。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    else:
        process.terminate()
    process.wait(10)


def remove_when_released(folder: tempfile.TemporaryDirectory) -> None:
    """閉じたばかりのブラウザが、プロファイルのファイルを放すのを待って消す。"""
    for _ in range(20):
        try:
            folder.cleanup()
            return
        except OSError:
            time.sleep(0.5)
    folder.cleanup()


def close_browser(port: int | None) -> None:
    if port is None:
        return
    try:
        browser = cdp.Cdp(cdp.http_json(port, "/json/version")["webSocketDebuggerUrl"])
    except cdp.CdpError:
        return
    try:
        browser.call("Browser.close", timeout=3)
    except cdp.CdpError:
        pass
    finally:
        browser.close()


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>試験の検索</title></head><body>
<h1>部品の検索</h1><form method="get" action="result.html"><label for="kw">検索語</label><input id="kw" name="kw">
<select name="cat"><option value="">すべて</option><option value="bolt">ボルト</option></select><button type="submit">検索</button></form>
<form method="post" action="/x"><input name="memo"><button>保存</button></form><input type="password" id="pw"></body></html>"""
RESULT = """<!doctype html><html><head><meta charset="utf-8"><title>結果</title></head><body><h2>検索結果</h2>
<table><tr><th>品番</th><th>名前</th></tr><tr><td>B-16</td><td>ボルト M16</td></tr></table></body></html>"""


XLSX_BYTES = b"PK\x03\x04 xlsx \x00\xff" * 50
PDF_BYTES = b"%PDF-1.4\n% test\n" + bytes(range(256))


class LoginSiteHandler(http.server.SimpleHTTPRequestHandler):
    """/dl/ の下は、ログイン (Cookie) が無ければログインの画面へ飛ばす、社内のサイトの代わり。"""

    def do_GET(self) -> None:  # noqa: N802
        if not self.path.startswith("/dl/"):
            return super().do_GET()
        logged_in = "auth=ok" in (self.headers.get("Cookie") or "")
        if self.path == "/dl/login":
            return self._send(200, "text/html; charset=utf-8", "<p>ログインしました</p>".encode(), {"Set-Cookie": "auth=ok; Path=/"})
        if self.path == "/dl/loginpage":
            return self._send(200, "text/html; charset=utf-8", "<h1>ログイン</h1><input type=password>".encode())
        if not logged_in:
            return self._send(302, "text/plain", b"", {"Location": "/dl/loginpage"})
        if self.path == "/dl/report":
            return self._send(200, "application/octet-stream", XLSX_BYTES,
                              {"Content-Disposition": "attachment; filename*=UTF-8''%E8%A6%8B%E7%A9%8D.xlsx"})
        if self.path == "/dl/doc.pdf":
            return self._send(200, "application/pdf", PDF_BYTES)
        return self._send(404, "text/plain", b"")

    def _send(self, status: int, ctype: str, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(chrome_path() and os.environ.get("BROWSER_SESSION_SKIP_REAL") != "1", "Chrome / Edge が無い")
class RealBrowserTests(unittest.TestCase):
    """本物のブラウザ (画面なし) で、つなぎ直し・入力・検索・表の読み取り・止める仕組みを確かめる。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls._tmp.name).resolve()
        (root / "site").mkdir()
        (root / "site" / "index.html").write_text(PAGE, encoding="utf-8")
        (root / "site" / "result.html").write_text(RESULT, encoding="utf-8")
        (root / "site" / "jump.html").write_text("<script>if (!location.search.includes('sei')) location.replace(location.href + '&sei=1')</script>", encoding="utf-8")
        handler = lambda *a, **k: LoginSiteHandler(*a, directory=str(root / "site"), **k)  # noqa: E731
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.site = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.work = root / "work"
        cls.work.mkdir()
        cls.config = root / "cfg.json"
        browser = "chrome" if "Chrome" in chrome_path() or "chrome" in chrome_path() else "edge"
        cls.config.write_text(json.dumps({"browser": browser, "profile_dir": str(root / "profile")}), encoding="utf-8")
        code, out, err = cls.run_cli("start", "--headless")
        assert code == 0, out + err
        cls.port = cli.running_port(cli.load_config(cls.config))

    @classmethod
    def tearDownClass(cls) -> None:
        close_browser(cls.port)
        cls.httpd.shutdown()
        cls.httpd.server_close()
        time.sleep(0.5)
        cls._tmp.cleanup()

    @classmethod
    def run_cli(cls, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=cls.work, config_path=cls.config)
        return code, out.getvalue(), err.getvalue()

    def script(self, name: str, body: str) -> str:
        path = self.work / ".handoff" / "browser" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return f".handoff/browser/{name}"

    def test_つなぎ直しても前の続きから動き_止める仕組みが働く(self) -> None:
        code, out, err = self.run_cli("open", f"{self.site}/index.html")
        self.assertEqual(code, 0, out + err)
        code, out, _ = self.run_cli("snapshot")
        self.assertIn("入力 text 「検索語」 → #kw", out)
        self.assertIn("(パスワード: 人が入力する)", out)
        self.assertEqual(self.run_cli("run", self.script("a.py", "page.fill('#kw', 'ボルト')\npage.select('select[name=\"cat\"]', 'ボルト')\n"))[0], 0)
        code, out, err = self.run_cli("run", self.script("b.py", "print('前の続き', page.js(\"document.querySelector('#kw').value\"))\n"
                                                         "page.click(text='検索')\npage.wait_for(text='検索結果')\nprint(page.tables()[0][1])\n"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("前の続き ボルト", out)
        self.assertIn("['B-16', 'ボルト M16']", out)
        self.assertIn("result.html?kw=", out)
        self.run_cli("run", self.script("c.py", f"page.goto('{self.site}/index.html')\n"))
        for body in ("page.fill('#pw', 'x')\n", "page.fill('input[name=memo]', 'x')\npage.click(text='保存')\n"):
            code, out, err = self.run_cli("run", self.script("d.py", body))
            self.assertEqual(code, 4, body)
            self.assertIn("止めました", err)
        code, out, err = self.run_cli("run", self.script("e.py", "page.click('#無い')\n"))
        self.assertEqual(code, 1)
        self.assertIn("e.py の 1 行目", err)
        code, out, _ = self.run_cli("run", self.script("f.py", "print(page.save_json({'a': 1}, '結果.json').name)\npage.save_text('x', '../../外.txt')\n"))
        self.assertEqual(code, 1)
        self.assertFalse((self.work / "外.txt").exists())
        self.assertEqual(self.run_cli("close")[0], 0)
        self.assertEqual(self.run_cli("snapshot")[0], 2)


@unittest.skipUnless(chrome_path() and os.environ.get("BROWSER_SESSION_SKIP_REAL") != "1", "Chrome / Edge が無い")
class RealDedicatedTests(unittest.TestCase):
    """どんな状態からでも、専用ブラウザを自分で起動して使う (利用者「どのような状態であっても必ず専用ブラウザを立ち上げて」)。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(remove_when_released, self._tmp)
        self.root = Path(self._tmp.name).resolve()
        (self.root / "index.html").write_text(PAGE, encoding="utf-8")
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(self.root), **k))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/index.html"
        self.work = self.root / "work"
        self.work.mkdir()
        self.exe = chrome_path()
        self.config = self.root / "cfg.json"
        self.write_config()
        self.addCleanup(lambda: close_browser(cli.running_port(cli.load_config(self.config))))

    def write_config(self, **extra) -> None:  # noqa: ANN003
        self.config.write_text(json.dumps({"browser": "edge", "executable": self.exe, "profile_dir": str(self.root / "profile"), "headless": True, **extra}), encoding="utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), stdout=out, stderr=err, cwd=self.work, config_path=self.config)
        return code, out.getvalue(), err.getvalue()

    def start_other(self, profile: str, *flags: str) -> subprocess.Popen:
        """利用者の普段のブラウザの代わり (別のプロファイル)。"""
        other = subprocess.Popen([self.exe, f"--user-data-dir={self.root / profile}", "--no-first-run", "--headless=new", *flags, "about:blank"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(stop_tree, other)
        return other

    def test_startをしなくても_openだけで専用ブラウザが起動する(self) -> None:
        code, out, err = self.run_cli("open", self.url)
        self.assertEqual(code, 0, out + err)
        self.assertIn("専用ブラウザを起動しました", out)
        self.assertIn("検索語", self.run_cli("snapshot")[1])
        code, out, err = self.run_cli("open", self.url)
        self.assertNotIn("起動しました", out)  # 2 回目は、同じ専用ブラウザ
        self.assertIn("起動しています", self.run_cli("start")[1])

    def test_普段のブラウザがデバッグの口を開けて動いていても_触らず専用ブラウザを使う(self) -> None:
        port = free_port()
        self.start_other("normal", f"--remote-debugging-port={port}")
        deadline = time.monotonic() + 30
        while cli.browser_version(port) is None and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertIsNotNone(cli.browser_version(port))
        before = [t["id"] for t in cli.page_targets(port)]
        self.write_config(port=port)  # 以前の版で、このポートを使う設定だった
        code, out, err = self.run_cli("open", self.url)
        self.assertEqual(code, 0, out + err)
        self.assertIn("専用ブラウザを起動しました", out)
        self.assertNotEqual(cli.running_port(cli.load_config(self.config)), port)
        self.assertEqual([t["id"] for t in cli.page_targets(port)], before)

    def test_作業中のタブが無くても_runは専用ブラウザを起動して空のタブで動く(self) -> None:
        (self.work / "a.py").write_text(f"page.goto('{self.url}')\nprint(page.exists(selector='#kw'))\n", encoding="utf-8")
        code, out, err = self.run_cli("run", "a.py")
        self.assertEqual(code, 0, out + err)
        self.assertIn("空のタブを開きました", out)
        self.assertIn("True", out)

    def test_専用のプロファイルが_口の無いまま開かれていれば_予備で起動する(self) -> None:
        other = self.start_other("profile")
        time.sleep(3)
        self.assertIsNone(other.poll())
        with mock.patch.object(cli, "EXITED_WAIT_SEC", 3):
            code, out, err = self.run_cli("open", self.url)
        self.assertEqual(code, 0, out + err)
        self.assertIn("予備のプロファイル", out)
        self.assertIn("ログインは引き継がれません", out)
        self.assertIsNone(other.poll())  # 開いていたものは、閉じない


class RealDownloadTests(RealBrowserTests):
    """ログインしたままのダウンロード (download)。"""

    def test_つなぎ直しても前の続きから動き_止める仕組みが働く(self) -> None:  # 親の試験は、ここでは繰り返さない
        pass

    def test_ログインの前は保存せず_ログインの後はCookieつきで保存する(self) -> None:
        downloads = self.work / ".handoff" / "browser" / "downloads"
        code, out, err = self.run_cli("download", f"{self.site}/dl/report")
        self.assertEqual(code, 2, out + err)
        self.assertIn("ログインの画面なら、人にブラウザでログインしてもらってから", err)
        self.assertFalse(any(p.name != ".keep" for p in downloads.iterdir()) if downloads.exists() else False)
        self.assertEqual(self.run_cli("snapshot")[0], 0)  # ログインの画面のタブが、作業中のタブとして残る
        self.assertEqual(self.run_cli("open", f"{self.site}/dl/login")[0], 0)  # 人がログインした代わり
        code, out, err = self.run_cli("download", f"{self.site}/dl/report")
        self.assertEqual(code, 0, out + err)
        self.assertIn("保存しました: .handoff/browser/downloads/見積.xlsx", out)
        self.assertTrue(out.rstrip().splitlines()[-1].startswith("検査: OK — 保存したファイルを読み直し"), out)
        self.assertEqual((downloads / "見積.xlsx").read_bytes(), XLSX_BYTES)
        code, out, err = self.run_cli("download", f"{self.site}/dl/doc.pdf")
        self.assertEqual(code, 0, out + err)
        saved = [p for p in downloads.iterdir() if p.suffix == ".pdf"]
        self.assertEqual(len(saved), 1, out)
        self.assertEqual(saved[0].read_bytes(), PDF_BYTES)
        self.assertIn("doc-convert", out)
        before = len(cli.page_targets(self.port))
        third = self.run_cli("download", f"{self.site}/dl/report")
        self.assertEqual(third[0], 0, third)
        deadline = time.monotonic() + 5
        while len(cli.page_targets(self.port)) != before and time.monotonic() < deadline:
            time.sleep(0.2)  # 閉じたタブが一覧から消えるのは、少し後
        self.assertEqual(len(cli.page_targets(self.port)), before)  # 保存に使ったタブは閉じる
        self.assertEqual((downloads / "見積_2.xlsx").read_bytes(), XLSX_BYTES)  # 同じ名前は _2 (上書きしない)

    def test_保存したファイルが壊れていたら_検査NG(self) -> None:
        self.assertEqual(self.run_cli("open", f"{self.site}/dl/login")[0], 0)
        real = browser_lib.Page.download

        def broken(page, url, timeout=60.0):  # 書いている途中で、ほかのアプリが書き換えた
            path = real(page, url, timeout)
            path.write_bytes(path.read_bytes()[:10])
            return path

        with mock.patch.object(browser_lib.Page, "download", broken):
            code, out, _ = self.run_cli("download", f"{self.site}/dl/doc.pdf")
        self.assertEqual(code, cli.VERIFY_FAILED)
        self.assertIn("検査: NG — 保存したファイルの中身が、受け取ったものと違います", out)

    def test_httpとhttps以外は保存しない(self) -> None:
        code, _, err = self.run_cli("download", "file:///etc/passwd")
        self.assertEqual(code, 2)
        self.assertIn("http:// か https://", err)


class RealUrlTests(RealBrowserTests):
    """渡した URL のとおりに開くか (以前は、& から後ろ・# から後ろが消え、%26 が & に戻っていた)。違えば知らせる。"""

    def test_つなぎ直しても前の続きから動き_止める仕組みが働く(self) -> None:  # 親の試験は、ここでは繰り返さない
        pass

    def test_アンド_パーセント_シャープ_日本語の入ったURLも_そのまま開く(self) -> None:
        for tail in ("?a=1&b=2&c=3", "?next=x%26y%3D2&z=1", "#/orders/123?tab=2&x=1", "?q=%E6%97%A5%E6%9C%AC&r=a+b", "?q=日本 語&s=1"):
            url = f"{self.site}/index.html{tail}"
            code, out, err = self.run_cli("open", url)
            self.assertEqual(code, 0, out + err)
            self.assertIn("渡した URL のとおりに開きました", out)
            self.assertTrue(browser_lib.same_url(out.split(" | ", 1)[1].splitlines()[0], url), out)
        self.assertEqual(self.run_cli("open", f"{self.site}/index.html?a=1&b=2")[0], 0)
        code, out, _ = self.run_cli("tabs")
        self.assertIn("index.html?a=1&b=2\n", out)  # 一覧でも、URL を省略しない

    def test_URLはファイルからも渡せる(self) -> None:
        url = f"{self.site}/index.html?a=1&b=%26&c=" + "x" * 150 + "#frag"
        folder = self.work / ".handoff" / "browser"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "url.json").write_text(json.dumps({"url": url}, ensure_ascii=False), encoding="utf-8")
        (folder / "url.txt").write_text("\ufeff" + url + "\r\n", encoding="utf-8")
        for name in ("url.json", "url.txt"):
            code, out, err = self.run_cli("open", "--url-file", f".handoff/browser/{name}")
            self.assertEqual(code, 0, out + err)
            self.assertIn(url, out)
            self.assertIn("渡した URL のとおりに開きました", out)

    def test_ページが自分でURLを変えたら_渡し方の不具合とは言わない(self) -> None:
        url = f"{self.site}/jump.html?q=1"
        code, out, _ = self.run_cli("open", url)
        self.assertEqual(code, cli.URL_MISMATCH, out)
        self.assertNotIn("渡し方の不具合", out)
        self.assertIn(f"開いた URL: {url}&sei=1", out)

    def test_転送されたら_両方のURLを示して終了コード5(self) -> None:
        url = f"{self.site}/dl/report?id=1&kind=2"  # ログインしていないので、ログインの画面へ転送される
        code, out, _ = self.run_cli("open", url)
        self.assertEqual(code, cli.URL_MISMATCH)
        self.assertIn("開いた URL が、渡した URL と違います", out)
        self.assertIn(f"渡した URL: {url}\n", out)
        self.assertIn(f"開いた URL: {self.site}/dl/loginpage\n", out)


class UrlTests(unittest.TestCase):
    def test_比べる形_ブラウザの書き換えはそろえ_意味の違いは残す(self) -> None:
        same = [("HTTP://LOCALHOST:80/p", "http://localhost/p"), ("http://h", "http://h/"), ("http://h/a?q=%e6%97", "http://h/a?q=%E6%97"),
                ("http://h/p?q=日本 語&s='\"<>", "http://h/p?q=%E6%97%A5%E6%9C%AC%20%E8%AA%9E&s=%27%22%3C%3E"),
                ("https://日本.jp/x", "https://xn--wgv71a.jp/x"), ("https://h:443/", "https://h/")]
        differ = [("http://h/a?x=1&y=2", "http://h/a?x=1"), ("http://h/a?n=x%26y", "http://h/a?n=x&y"), ("http://h/a#/o/1", "http://h/a"),
                  ("http://h/a", "https://h/a"), ("http://h:8080/a", "http://h/a")]
        for a, b in same:
            self.assertTrue(browser_lib.same_url(a, b), (a, b))
        for a, b in differ:
            self.assertFalse(browser_lib.same_url(a, b), (a, b))

    def test_Google検索のページがURLに付け足した項目は_違いと見なさない(self) -> None:
        # 1.21.5: Google は開いた後に &sei=… を付け足す。「渡し方の不具合」と出て、モデルが読むのをやめた
        asked = "https://www.google.com/search?q=%E9%85%8D%E7%AD%8B+a%26b"
        self.assertTrue(browser_lib.opened_as_requested(asked, asked + "&sei=AbC&ved=1"))
        self.assertTrue(browser_lib.opened_as_requested("https://www.google.co.jp/search?q=a", "https://www.google.co.jp/search?q=a&sei=x"))
        for current in ("https://www.google.com/search?q=other&sei=x", "https://www.google.com/sorry/index?q=1", "https://www.google.com/search?sei=x"):
            self.assertFalse(browser_lib.opened_as_requested(asked, current), current)
        for host in ("intranet.example", "www.google.com.evil.example"):  # ほかのサイトでは、付け足し (?error=login など) も違いとして知らせる
            self.assertFalse(browser_lib.opened_as_requested(f"https://{host}/search?q=a", f"https://{host}/search?q=a&sei=x"), host)

    def test_ブラウザが違うURLを受け取ったら_渡し方の不具合として知らせる(self) -> None:
        out = io.StringIO()
        code = cli.report_url_check({"requested": "http://h/a?x=1&y=2", "received": "http://h/a?x=1", "current": "http://h/a?x=1",
                                     "sent_ok": False, "match": False}, out)
        self.assertEqual(code, cli.URL_MISMATCH)
        self.assertIn("渡し方の不具合", out.getvalue())
        self.assertIn("受け取った URL: http://h/a?x=1\n", out.getvalue())

    def test_URLのファイルの読み方と誤り(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            (cwd / "a.json").write_text('{"url": "http://h/a?x=1&y=2"}', encoding="utf-8")
            (cwd / "b.json").write_text('"http://h/b"', encoding="utf-8")
            (cwd / "c.json").write_text('{"url": ', encoding="utf-8")
            (cwd / "d.txt").write_text("http://h/a\nhttp://h/b", encoding="utf-8")
            (cwd / "e.json").write_text('{"link": "http://h/"}', encoding="utf-8")
            self.assertEqual(cli.read_url(None, "a.json", cwd), "http://h/a?x=1&y=2")
            self.assertEqual(cli.read_url(None, "b.json", cwd), "http://h/b")
            self.assertEqual(cli.read_url("http://h/c", None, cwd), "http://h/c")
            for url, url_file in ((None, "c.json"), (None, "d.txt"), (None, "e.json"), (None, "無い.json"), (None, None), ("http://h/", "a.json")):
                with self.assertRaises(cli.CliError, msg=(url, url_file)):
                    cli.read_url(url, url_file, cwd)


def has_playwright() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(has_playwright(), "Playwright が入っていない")
class PlaywrightTests(RealBrowserTests):
    """同じタブに Playwright でつなぐ。ページの中の見張りが、Playwright からの送信・パスワードの入力も止める。"""

    def test_つなぎ直しても前の続きから動き_止める仕組みが働く(self) -> None:  # 親の試験は、ここでは繰り返さない
        pass

    def test_Playwrightで同じタブを操作し_送信とパスワードは止まり_タブは残る(self) -> None:
        self.assertEqual(self.run_cli("open", f"{self.site}/index.html")[0], 0)
        code, out, err = self.run_cli("run", self.script("p1.py", "pw = page.playwright()\npw.get_by_label('検索語').fill('ボルト')\n"))
        self.assertEqual(code, 0, out + err)
        code, out, err = self.run_cli("run", self.script("p2.py", "pw = page.playwright()\nprint('前の続き', pw.locator('#kw').input_value())\n"
                                                         "pw.get_by_role('button', name='検索').click()\npw.get_by_text('検索結果').wait_for()\nprint(page.tables()[0][1])\n"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("前の続き ボルト", out)
        self.assertIn("['B-16', 'ボルト M16']", out)
        self.run_cli("run", self.script("p3.py", f"page.goto('{self.site}/index.html')\n"))
        code, out, err = self.run_cli("run", self.script("p4.py", "pw = page.playwright()\npw.locator('input[name=memo]').fill('x')\npw.get_by_role('button', name='保存').click()\n"
                                                         "print('URL', pw.url)\n"))
        self.assertEqual(code, 4, out + err)
        self.assertIn("止めました (ページの中の見張り): 押す: 「保存」", err)
        self.assertIn("index.html", out)  # 送信されていない
        code, out, err = self.run_cli("run", self.script("p5.py", "pw = page.playwright()\npw.locator('#pw').fill('secret')\nprint('値', repr(pw.locator('#pw').input_value()))\n"))
        self.assertEqual(code, 4, out + err)
        self.assertIn("値 ''", out)
        self.assertIn("パスワード欄への入力", err)
        code, out, err = self.run_cli("run", self.script("p6.py", "pw = page.playwright()\npw.locator('#kw').press('Enter')\n"))  # GET の検索は Enter で送ってよい
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.run_cli("status")[0], 0)
        self.assertIn("作業中のタブ: 結果", self.run_cli("status")[1])  # Playwright を切っても、タブは残る

class FitPathTests(unittest.TestCase):
    def test_長いパスは_拡張子を残して名前を短くする(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            with mock.patch.object(browser_lib, "PATH_BUDGET", len(str(folder)) + 40):
                path = browser_lib.unique_path(folder / ("見積書の名前" * 20 + ".pdf"))
                self.assertTrue(path.name.endswith(".pdf"))
                self.assertLessEqual(len(str(path)), len(str(folder)) + 40)
                short = folder / "a.pdf"
                self.assertEqual(browser_lib.unique_path(short), short)


if __name__ == "__main__":
    unittest.main()
