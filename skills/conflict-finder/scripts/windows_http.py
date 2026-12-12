"""社内の HTTP サーバーへ、Windows 認証 (NTLM / Kerberos) を付けて requests で通信するための共通部品。

スキル python-coding の「社内への HTTP 通信」の手本。プロジェクトのフォルダにコピーして使う
(ハーネスの場所は PC ごとに違うので、ハーネスから import しない)。Python 3.10 以降。
手本にした実装は skills/redmine/scripts/redmine_core.py (会社の Redmine で確かめた形)。

    from windows_http import open_session

    http = open_session(verify_ssl=True, ca_file="")   # 設定から渡す
    resp = http.request("GET", "https://intra.example.local/api/items.json", headers={"Accept": "application/json"})
    data = resp.json()

- Windows で requests-negotiate-sspi を読み込めれば、HttpNegotiateAuth() (引数なしで、いまログインしている
  Windows のアカウント) を付ける。サーバーが 401 で Windows 認証を求めたときだけ働くので、求めないサーバーにも害は無い。
- Mac などでは付けない。Windows で読み込めなかったときは黙らず、理由 (SSPI_IMPORT_ERROR) をログと 401 の説明に出す。
- verify は要求ごとに渡す (Session に付けるだけだと、環境変数 REQUESTS_CA_BUNDLE が verify=False を上書きする)。
  既定は certifi に Windows の証明書ストア (信頼されたルート・中間) を足した束。requests は certifi しか見ないので、
  社内の CA がストアにだけある PC でも、ブラウザーや urllib と同じように通る。
- プロキシは requests の既定 (環境変数と Windows のプロキシ設定)。use_system_proxy=False で使わない。
  プロキシ越しの Windows 認証は、プロキシが接続を保ったまま中継するときだけ通る。
- パッケージ: requirements に `requests-negotiate-sspi==0.5.2 ; sys_platform == "win32"` (requests と pywin32 が
  いっしょに入る)。Mac でも requests は要るので `requests` も書く。
"""
from __future__ import annotations

import hashlib
import logging
import os
import ssl
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)

ON_WINDOWS = sys.platform == "win32"
SSPI_IMPORT_ERROR = ""  # Windows で読み込めなかった理由 (Mac では空)
try:  # Windows 専用 (pywin32 が要る)。DLL が読めないときは ImportError 以外の例外にもなるので、Exception で受ける
    from requests_negotiate_sspi import HttpNegotiateAuth as _HttpNegotiateAuth
except Exception as _exc:  # noqa: BLE001 (理由を残して、Windows ではログに出す)
    _HttpNegotiateAuth = None
    SSPI_IMPORT_ERROR = f"{type(_exc).__name__}: {_exc}"
    if ON_WINDOWS:
        LOG.warning("requests-negotiate-sspi を読み込めません。Windows 認証を付けずに通信します: %s", SSPI_IMPORT_ERROR)

_SERVER_AUTH_OID = "1.3.6.1.5.5.7.3.1"  # サーバー認証の用途
_bundle_cache: dict[str, str | None] = {}


def windows_auth_available() -> bool:
    """Windows 認証 (HttpNegotiateAuth) を付けられるか。"""
    return _HttpNegotiateAuth is not None


def store_pems(enum: Callable[[str], Iterable[tuple[bytes, str, Any]]] | None = None) -> list[str]:
    """Windows の証明書ストア (CA・ROOT) の、サーバー認証に使える証明書を PEM で返す (Windows 以外は空)。

    enum は ssl.enum_certificates の代わり (テスト用)。壊れた証明書と重複は飛ばす。
    """
    enum = enum or getattr(ssl, "enum_certificates", None)
    if enum is None:
        return []
    pems: list[str] = []
    seen: set[bytes] = set()
    for store in ("CA", "ROOT"):
        try:
            rows = enum(store)
        except OSError:
            continue
        for der, encoding, trust in rows:
            if encoding != "x509_asn" or der in seen:
                continue
            if trust is not True and _SERVER_AUTH_OID not in (trust or ()):
                continue
            try:
                ssl.create_default_context().load_verify_locations(cadata=der)
            except (ssl.SSLError, ValueError):
                continue
            seen.add(der)
            pems.append(ssl.DER_cert_to_PEM_cert(der))
    return pems


def windows_store_bundle(
    name: str = "app",
    directory: str | None = None,
    enum: Callable[[str], Iterable[tuple[bytes, str, Any]]] | None = None,
) -> str | None:
    """certifi に Windows の証明書ストアを足した PEM の束を一時フォルダに作り、そのパスを返す。

    足すものが無い (Windows 以外など) ときは None。中身のハッシュを名前に入れるので、同じ中身なら作り直さない。
    """
    key = f"{name}|{directory or ''}"
    if enum is None and key in _bundle_cache:
        return _bundle_cache[key]
    pems = store_pems(enum)
    result: str | None = None
    if pems:
        try:
            import certifi

            base = Path(certifi.where()).read_text(encoding="ascii")
        except (ImportError, OSError):
            base = ""
        text = base.rstrip("\n") + "\n" + "".join(pems)
        digest = hashlib.sha256(text.encode("ascii")).hexdigest()[:16]
        target = Path(directory or tempfile.gettempdir()) / f"{name}-ca-{digest}.pem"
        if not target.is_file():
            tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
            tmp.write_text(text, encoding="ascii")
            os.replace(tmp, target)
        result = str(target)
    if enum is None:
        _bundle_cache[key] = result
    return result


def verify_value(verify_ssl: bool = True, ca_file: str = "", name: str = "app") -> bool | str:
    """requests の verify に渡す値。確かめない → False、ca_file があればそのパス、無ければストアの束か True。

    ca_file が読めないときは FileNotFoundError (黙って既定に戻さない)。
    """
    if not verify_ssl:
        return False
    if ca_file:
        if not Path(ca_file).is_file():
            raise FileNotFoundError(f"ca_file を読めません: {ca_file}")
        return ca_file
    return windows_store_bundle(name) or True


def asks_windows_auth(challenge: str) -> bool:
    """401 の WWW-Authenticate が Windows 認証 (NTLM / Negotiate) を求めているか。"""
    text = challenge.lower()
    return "ntlm" in text or "negotiate" in text


def explain_status(status: int, challenge: str, *, used_windows_auth: bool, turned_off: bool = False) -> str | None:
    """401 で Windows 認証を求められたときの説明 (それ以外は None)。利用者に見せる言葉にする。

    turned_off: パッケージはあるが、設定で Windows 認証を付けないことにしていた。
    """
    if status != 401 or not asks_windows_auth(challenge):
        return None
    if used_windows_auth:
        return "Windows 認証に失敗しました。この Windows のアカウントで、ブラウザーからそのページを開けるか確かめてください"
    if turned_off:
        return "サーバーが Windows 認証 (NTLM) を求めていますが、設定で Windows 認証を付けないことにしています (windows_auth)"
    reason = f" (読み込めない理由: {SSPI_IMPORT_ERROR})" if ON_WINDOWS and SSPI_IMPORT_ERROR else ""
    return f"サーバーが Windows 認証 (NTLM) を求めています。requests-negotiate-sspi が入っていません{reason}。.venv に requirements を入れ直してください"


class WindowsAuthError(RuntimeError):
    """Windows 認証で通れなかった (401)。メッセージは利用者に見せる説明。"""


class IntranetSession:
    """Windows 認証・証明書・プロキシをそろえた requests.Session の包み。request() は verify と timeout を毎回渡す。"""

    def __init__(self, session: Any, verify: bool | str, timeout_sec: float, used_windows_auth: bool, turned_off: bool = False) -> None:
        self.session = session
        self.verify = verify
        self.timeout_sec = timeout_sec
        self.used_windows_auth = used_windows_auth
        self.turned_off = turned_off

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        """送って応答を返す。401 で Windows 認証を求められたら WindowsAuthError (理由付き)。ほかの状態は呼び出し側で見る。"""
        kwargs.setdefault("timeout", self.timeout_sec)
        kwargs["verify"] = self.verify
        resp = self.session.request(method, url, **kwargs)
        message = explain_status(resp.status_code, resp.headers.get("WWW-Authenticate", ""), used_windows_auth=self.used_windows_auth, turned_off=self.turned_off)
        if message:
            resp.close()
            raise WindowsAuthError(f"{message} (HTTP 401, {method} {url.split('?')[0]})")
        return resp

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> IntranetSession:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def open_session(
    *,
    verify_ssl: bool = True,
    ca_file: str = "",
    use_system_proxy: bool = True,
    windows_auth: bool = True,
    timeout_sec: float = 30.0,
    name: str = "app",
    session_factory: Callable[[], Any] | None = None,
    auth_factory: Callable[[], Any] | None = None,
) -> IntranetSession:
    """社内向けの Session を作る。session_factory・auth_factory はテスト用の差し替え (既定は requests と HttpNegotiateAuth)。"""
    if session_factory is None:
        import requests  # requests-negotiate-sspi が入っていれば、いっしょに入っている

        session_factory = requests.Session
    auth_factory = auth_factory if auth_factory is not None else _HttpNegotiateAuth
    session = session_factory()
    used = bool(windows_auth and auth_factory is not None)
    if used:
        session.auth = auth_factory()
    verify = verify_value(verify_ssl, ca_file, name)
    session.verify = verify
    if verify is False:
        try:  # 確かめないことは呼び出し側が利用者に知らせる。警告 (InsecureRequestWarning) は毎回出さない
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except ImportError:
            pass
    if not use_system_proxy:
        session.trust_env = False  # 環境変数・Windows のプロキシ設定を使わない
    return IntranetSession(session, verify, timeout_sec, used, turned_off=not windows_auth and auth_factory is not None)
