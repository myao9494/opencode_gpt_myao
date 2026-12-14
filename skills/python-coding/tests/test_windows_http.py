"""共通部品 references/windows_http.py のテスト (標準ライブラリだけ。requests が無い Python でも動く)。"""
from __future__ import annotations

import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "references"))
import windows_http as wh  # noqa: E402

# 試験用の自己署名 CA (CN=Test Internal CA)。Windows の証明書ストアにある社内 CA の代わり
TEST_CA_PEM = """\
-----BEGIN CERTIFICATE-----
MIIC+DCCAeCgAwIBAgIUULwpPlFroYyh9WGm2f5tw+OzaPcwDQYJKoZIhvcNAQEL
BQAwGzEZMBcGA1UEAwwQVGVzdCBJbnRlcm5hbCBDQTAgFw0yNjEyMDgxMDM1MTZa
GA8yMTI2MTExNDEwMzUxNlowGzEZMBcGA1UEAwwQVGVzdCBJbnRlcm5hbCBDQTCC
ASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBANCpFKSJ5WU0pgz//q/BcSCt
RX5vrwlT/iscAiuYCt5016jmivsIFVhF3nwoRP2GN7jzQdeWdUvX7mysWZVJQNjF
93OmutoeqQ6v7HmhKvvQkspMOyZloqA/cu19o0DxO90rKahd6BcsUSQpfGORoBth
Q129NQAIqw+cYWa4LLCjgtSnuWLWsD0aFpGTZjQi76YneFoWTkxMKfYxxm0oWYVU
+pQ6ph6/JQ/cVuJ3KJV+XsP2K3u2DXo7MOtbXIWEmPuqtVuzAOpN88bkWWoL8R47
Bx4U8Kq31ezUX3CTD9lWuY8mtHKp8jMWn6DONWWPIc+w+0KxZxGU3U9L1e4mksEC
AwEAAaMyMDAwHQYDVR0OBBYEFDOxMMdNBtZKSHl68CQBdFlkzQZnMA8GA1UdEwEB
/wQFMAMBAf8wDQYJKoZIhvcNAQELBQADggEBAGcUy0WJwUNpSSXtvd5+r5jm2/O+
L0tvQ4Wj8T3Zp0boDLnDHWf//SF78Ju7N02Ay+O0NMvBOAYgm6r29ocpsp/vUj2+
Utq/p0oi95bFyTBXBMty/IblyTPsXl+zLvx+7U36u2NLGOjDMfbD+Tml31r2Hre8
3FR1d56UIBlrVmlpiPigNtT6soMut696UjIFUafT/kVql12DMfzvSQ5pfBPincvn
prnW2gAJwYxTvZ/cBtr+Ui/3cF1wtlON5T2ziJA3XhL3A5uRnegg2DXxVyvBIvHF
5mbzVNNzHudHyfXjbt3jtZtCDIuI4RTDQeOnCP3g/MTJVvMYzXZs/AdlHe8=
-----END CERTIFICATE-----
"""


class FakeResponse:
    def __init__(self, status: int, challenge: str = "") -> None:
        self.status_code = status
        self.headers = {"WWW-Authenticate": challenge} if challenge else {}
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self) -> None:
        self.auth: object = None
        self.verify: object = True
        self.trust_env = True
        self.calls: list[dict] = []
        self.reply = FakeResponse(200)

    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        return self.reply

    def close(self) -> None:
        pass


class FakeAuth:
    pass


class WindowsHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.session = FakeSession()

    def open(self, **kwargs: object) -> wh.IntranetSession:
        kwargs.setdefault("auth_factory", FakeAuth)
        with mock.patch.object(wh, "windows_store_bundle", lambda name="app", directory=None, enum=None: None):
            return wh.open_session(session_factory=lambda: self.session, **kwargs)  # type: ignore[arg-type]

    def test_Windows認証を付けverifyとtimeoutを要求ごとに渡す(self) -> None:
        http = self.open(timeout_sec=5)
        http.request("POST", "https://intra.example.local/items.json", data=b"{}")
        self.assertIsInstance(self.session.auth, FakeAuth)
        call = self.session.calls[0]
        self.assertIs(call["verify"], True)
        self.assertEqual(call["timeout"], 5)
        self.assertEqual(call["data"], b"{}")

    def test_確かめない設定はREQUESTS_CA_BUNDLEに負けない(self) -> None:
        with mock.patch.dict(os.environ, {"REQUESTS_CA_BUNDLE": "/somewhere/ca.pem"}):
            http = self.open(verify_ssl=False, use_system_proxy=False)
            http.request("GET", "https://intra.example.local/")
        self.assertIs(self.session.calls[0]["verify"], False)
        self.assertIs(self.session.trust_env, False)

    def test_ca_fileがあればそれを使い_読めなければ止める(self) -> None:
        pem = self.tmp / "company.pem"
        pem.write_text(TEST_CA_PEM, encoding="ascii")
        self.open(ca_file=str(pem)).request("GET", "https://intra.example.local/")
        self.assertEqual(self.session.calls[0]["verify"], str(pem))
        with self.assertRaises(FileNotFoundError):
            self.open(ca_file=str(self.tmp / "none.pem"))

    def test_パッケージが無ければ付けず_401では入れ方と理由を出す(self) -> None:
        # パッケージが無い状態は、_HttpNegotiateAuth を None にして作る (Windows の .venv には入っているので、外さずに見ると付いてしまう)
        with mock.patch.object(wh, "_HttpNegotiateAuth", None):
            http = self.open(auth_factory=None)
        self.assertIsNone(self.session.auth)
        self.session.reply = FakeResponse(401, "NTLM")
        with mock.patch.object(wh, "ON_WINDOWS", True), mock.patch.object(wh, "SSPI_IMPORT_ERROR", "ImportError: DLL load failed"):
            with self.assertRaises(wh.WindowsAuthError) as ctx:
                http.request("GET", "https://intra.example.local/x?key=1")
        self.assertIn("requests-negotiate-sspi が入っていません", str(ctx.exception))
        self.assertIn("DLL load failed", str(ctx.exception))
        self.assertNotIn("key=1", str(ctx.exception))
        self.assertTrue(self.session.reply.closed)

    def test_Windows認証を付けても401なら失敗と伝え_ほかの401はそのまま返す(self) -> None:
        http = self.open()
        self.session.reply = FakeResponse(401, "Negotiate")
        with self.assertRaises(wh.WindowsAuthError) as ctx:
            http.request("GET", "https://intra.example.local/")
        self.assertIn("Windows 認証に失敗しました", str(ctx.exception))
        self.session.reply = FakeResponse(401, 'Basic realm="x"')
        self.assertEqual(http.request("GET", "https://intra.example.local/").status_code, 401)

    def test_windows_authをfalseにすると付けず_401ではその設定のせいと伝える(self) -> None:
        http = self.open(windows_auth=False)
        self.assertIsNone(self.session.auth)
        self.session.reply = FakeResponse(401, "NTLM")
        with self.assertRaises(wh.WindowsAuthError) as ctx:
            http.request("GET", "https://intra.example.local/")
        self.assertIn("付けないことにしています", str(ctx.exception))

    def test_証明書ストアのサーバー認証用だけをcertifiに足す(self) -> None:
        der = ssl.PEM_cert_to_DER_cert(TEST_CA_PEM)

        def enum(store: str) -> list:
            if store == "ROOT":
                return [(der, "x509_asn", True), (der, "x509_asn", True), (b"broken", "x509_asn", True)]
            return [(der, "x509_asn", {"1.3.6.1.5.5.7.3.4"})]  # メール用だけの証明書は足さない

        path = wh.windows_store_bundle("test", str(self.tmp), enum)
        self.assertIsNotNone(path)
        text = Path(path).read_text(encoding="ascii")
        self.assertEqual(text.count(TEST_CA_PEM.strip().splitlines()[1]), 1)
        self.assertEqual(wh.windows_store_bundle("test", str(self.tmp), enum), path)  # 同じ中身なら同じファイル
        self.assertIsNone(wh.windows_store_bundle("test", str(self.tmp), lambda store: []))


if __name__ == "__main__":
    unittest.main()
