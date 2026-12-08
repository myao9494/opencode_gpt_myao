"""Redmine の REST API を呼ぶ共通の部品 (ふだんは標準ライブラリだけ。Windows 認証のときだけ requests)。

設定: スキルのフォルダの config.local.json (ひな形は config.sample.json)。
  url               Redmine の URL (例: https://redmine.example.co.jp)。環境変数 REDMINE_URL があれば、そちらが勝つ
  api_key_env       API キーを入れた環境変数の名前 (既定 REDMINE_API_KEY)。キーは設定ファイルに書かない
  default_project   --project を省いたときのプロジェクト (識別子か名前)
  text_formatting   Redmine の書式 (markdown / common_mark / textile)。分からなければ空
  timeout_sec       1 回の通信の待ち時間 (既定 30)
  ca_file           社内の証明書 (PEM) のパス。空なら OS の証明書を使う
  verify_ssl        false で証明書を確かめない (社内の検証環境だけ。警告を出す)
  use_system_proxy  false で OS・環境変数のプロキシを使わない (社内のサーバーに直接つなぐ)
  windows_auth      false で Windows 認証 (NTLM) を送らない (既定 true。requests-negotiate-sspi があるときだけ送る)
  download_dir      添付を保存するフォルダ (既定 .handoff/redmine。作業フォルダから)
  max_download_mb   添付の大きさの上限 (既定 50)

安全の決まり:
  - 呼ぶ先は、設定の url のサーバーだけ (添付の URL も、同じサーバーのものだけ)
  - 削除・プロジェクトや利用者の管理の API は、コードに書かない
  - API キーは、ヘッダー (X-Redmine-API-Key) で送り、表示・保存しない

Windows 認証 (NTLM):
  社内の Redmine が Windows 認証で守られていると、API キーだけでは 401 (WWW-Authenticate: NTLM) になる。
  requests-negotiate-sspi (Windows 専用。ハーネスの .venv に requirements.lock で入る) を import できれば、
  HttpNegotiateAuth() (引数なしで、いまログインしている Windows のアカウント) を API キーといっしょに送る
  (通信は requests。verify_ssl・ca_file・use_system_proxy は urllib のときと同じ意味)。
  import できない Mac や .venv の無い Python では、今まで通り urllib で API キーだけを送る。
  HttpNegotiateAuth は、Redmine が 401 で Windows 認証を求めたときだけ働く。
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ON_WINDOWS = sys.platform == "win32"  # テストで差し替える (sys.platform を変えると ssl が壊れる)
_SSPI_IMPORT_ERROR = ""  # Windows で読み込めなかった理由 (401 の説明に添える)
try:  # Windows 専用 (pywin32 が要る)。入っていなければ Windows 認証は使わない
    from requests_negotiate_sspi import HttpNegotiateAuth as _HttpNegotiateAuth
except Exception as _exc:  # Mac・Linux、.venv の無い Python。Windows では pywin32 の DLL が読めないときも ImportError 以外になりうる
    _HttpNegotiateAuth = None
    _SSPI_IMPORT_ERROR = f"{type(_exc).__name__}: {_exc}"

# Windows 認証 (HttpNegotiateAuth) を作る関数。import できなければ None (テストで差し替える)
negotiate_auth_factory: Any = _HttpNegotiateAuth

def new_session() -> Any:
    """requests の Session を作る (Windows 認証のときだけ呼ぶ。テストで差し替える)。"""
    import requests  # requests-negotiate-sspi が入っていれば、いっしょに入っている

    return requests.Session()


_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"
_store_bundle_cache: dict[str, str | None] = {}


def windows_store_bundle(directory: str | None = None, enum: Any = None) -> str | None:
    """certifi に Windows の証明書ストア (信頼されたルート・中間) を足した PEM の束のパス。

    requests は certifi しか見ないので、urllib (ssl.create_default_context が Windows のストアを読む) と
    同じ証明書を信頼させるために使う。Windows 以外や、足すものが無いときは None。
    """
    enum = enum or getattr(ssl, "enum_certificates", None)
    if enum is None:
        return None
    key = directory or ""
    if enum is getattr(ssl, "enum_certificates", None) and key in _store_bundle_cache:
        return _store_bundle_cache[key]
    import hashlib
    import tempfile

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
            if trust is not True and _SERVER_AUTH not in (trust or ()):
                continue
            try:
                ssl.create_default_context().load_verify_locations(cadata=der)
            except (ssl.SSLError, ValueError):
                continue
            seen.add(der)
            pems.append(ssl.DER_cert_to_PEM_cert(der))
    result: str | None = None
    if pems:
        try:
            import certifi

            base = Path(certifi.where()).read_text(encoding="ascii")
        except (ImportError, OSError):
            base = ""
        text = base.rstrip("\n") + "\n" + "".join(pems)
        digest = hashlib.sha256(text.encode("ascii")).hexdigest()[:16]
        folder = Path(directory or tempfile.gettempdir())
        target = folder / f"harness-redmine-ca-{digest}.pem"
        if not target.is_file():
            tmp = target.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(text, encoding="ascii")
            os.replace(tmp, target)
        result = str(target)
    if enum is getattr(ssl, "enum_certificates", None):
        _store_bundle_cache[key] = result
    return result


SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_KEY_ENV = "REDMINE_API_KEY"
PAGE_MAX = 100  # Redmine の 1 回の上限
FORMATS = {"", "markdown", "common_mark", "textile"}


class RedmineError(Exception):
    """利用者に見せてよいメッセージ (終了コード 2)。"""


class Unreachable(RedmineError):
    """サーバーにつながらない (終了コード 3)。"""


@dataclass
class Config:
    url: str = ""
    api_key_env: str = DEFAULT_KEY_ENV
    default_project: str = ""
    text_formatting: str = ""
    timeout: float = 30.0
    ca_file: str = ""
    verify_ssl: bool = True
    use_system_proxy: bool = True
    windows_auth: bool = True
    download_dir: str = ".handoff/redmine"
    max_download_mb: float = 50.0
    source: str = ""
    warnings: list[str] = field(default_factory=list)


def load_config(path: Path | None = None) -> Config:
    target = path or SKILL_DIR / "config.local.json"
    config = Config(source=str(target))
    data: dict[str, Any] = {}
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise RedmineError(f"設定ファイルを読めません: {target}: {exc}") from exc
    if not isinstance(data, dict):
        raise RedmineError(f"設定ファイルの形が違います (JSON のオブジェクトにしてください): {target}")
    config.url = str(os.environ.get("REDMINE_URL") or data.get("url") or "").strip().rstrip("/")
    config.api_key_env = str(data.get("api_key_env") or DEFAULT_KEY_ENV)
    config.default_project = str(data.get("default_project") or "")
    config.text_formatting = str(data.get("text_formatting") or "").strip().lower()
    config.timeout = float(data.get("timeout_sec") or 30)
    config.ca_file = str(data.get("ca_file") or "")
    config.verify_ssl = data.get("verify_ssl", True) is not False
    config.use_system_proxy = data.get("use_system_proxy", True) is not False
    config.windows_auth = data.get("windows_auth", True) is not False
    config.download_dir = str(data.get("download_dir") or ".handoff/redmine")
    config.max_download_mb = float(data.get("max_download_mb") or 50)
    if not config.url:
        hint = "設定ファイルがありません" if not target.is_file() else "url が空です"
        raise RedmineError(f"Redmine の URL が分かりません ({hint}: {target})。config.sample.json を config.local.json にコピーし、url を書いてもらってください")
    parsed = urllib.parse.urlparse(config.url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise RedmineError(f"url が正しくありません: {config.url!r} (例: https://redmine.example.co.jp)")
    if config.text_formatting not in FORMATS:
        raise RedmineError(f"text_formatting は markdown / common_mark / textile のどれかにしてください: {config.text_formatting!r}")
    if not config.verify_ssl:
        config.warnings.append("注意: 証明書を確かめずに接続しています (verify_ssl: false)")
    return config


class Client:
    """Redmine の REST API の呼び出し。名前と ID の対応は、1 回の実行の間だけ覚える。"""

    def __init__(self, config: Config) -> None:
        self.config = config
        key = os.environ.get(config.api_key_env, "").strip()
        if not key:
            raise RedmineError(f"環境変数 {config.api_key_env} に API キーを設定してください (Redmine の「個人設定」→「API アクセスキー」。キーは表示しない・ファイルに書かない)")
        self._key = key
        self._cache: dict[str, Any] = {}
        self.user_names: dict[int, str] = {}  # 名前から引いた担当者 (送る内容の表示に使う)
        self.field_names: dict[int, str] = {}  # 名前から引いたカスタムフィールド
        self._session: Any = None  # Windows 認証のときの requests.Session (それ以外は urllib)
        self._verify: Any = True  # requests に要求ごとに渡す verify
        if config.windows_auth and negotiate_auth_factory is not None:
            self._session = self._negotiate_session()
        handlers: list[Any] = []
        if not config.use_system_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if config.url.startswith("https"):
            if not config.verify_ssl:
                ctx = ssl._create_unverified_context()  # noqa: S323 (設定で明示したときだけ)
            else:
                try:
                    ctx = ssl.create_default_context(cafile=config.ca_file or None)
                except (OSError, ssl.SSLError) as exc:
                    raise RedmineError(f"ca_file を読めません: {config.ca_file}: {exc}") from exc
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self._opener = urllib.request.build_opener(*handlers)

    def _negotiate_session(self) -> Any:
        """Windows 認証 (HttpNegotiateAuth) をいっしょに送る requests の Session。"""
        config = self.config
        session = new_session()
        session.auth = negotiate_auth_factory()
        # verify は要求ごとにも渡す (Session の verify だけだと、環境変数 REQUESTS_CA_BUNDLE が上書きしてしまう)
        if not config.verify_ssl:
            self._verify = False
            session.verify = False
            try:  # 警告 (InsecureRequestWarning) は出さない。証明書を確かめないことは config.warnings で知らせる
                import urllib3

                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            except ImportError:
                pass
        elif config.ca_file:
            if not Path(config.ca_file).is_file():
                raise RedmineError(f"ca_file を読めません: {config.ca_file}")
            self._verify = config.ca_file
            session.verify = config.ca_file
        else:  # urllib と同じく Windows の証明書ストアも信頼する (社内の CA がストアにだけある PC のため)
            self._verify = windows_store_bundle() or True
            session.verify = self._verify
        if not config.use_system_proxy:
            session.trust_env = False  # 環境変数・OS のプロキシを使わない
        return session

    @property
    def windows_auth(self) -> bool:
        """Windows 認証 (NTLM) をいっしょに送っているか。"""
        return self._session is not None

    # --- 通信 -----------------------------------------------------------------

    def url_for(self, path: str) -> str:
        return self.config.url + path

    def _send(self, method: str, path: str, *, query: Any = None, body: bytes | None = None, content_type: str = "", accept_json: bool = True) -> tuple[int, bytes, dict[str, str]]:
        url = self.url_for(path)
        if query:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query, doseq=True)
        headers = {"X-Redmine-API-Key": self._key, "User-Agent": "harness-redmine-skill"}
        if accept_json:
            headers["Accept"] = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        if self._session is not None:
            resp = self._negotiate_request(method, url, path, headers=headers, data=body)
            return resp.status_code, resp.content, {k.lower(): v for k, v in resp.headers.items()}
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.config.timeout) as resp:
                return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raise http_error(exc, method, path) from exc
        except ssl.SSLError as exc:
            raise Unreachable(f"証明書の確認に失敗しました ({exc})。社内の証明書なら、設定の ca_file に PEM のパスを書いてもらってください") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, ssl.SSLError):
                raise Unreachable(f"証明書の確認に失敗しました ({reason})。社内の証明書なら、設定の ca_file に PEM のパスを書いてもらってください") from exc
            raise Unreachable(f"Redmine ({self.config.url}) に接続できません: {reason}。URL・ネットワーク・プロキシ (use_system_proxy) を確認してもらってください") from exc

    def _negotiate_request(self, method: str, url: str, path: str, **kwargs: Any) -> Any:
        """requests (Windows 認証) で送る。400 以上は urllib のときと同じ説明の RedmineError にする。"""
        try:
            resp = self._session.request(method, url, timeout=self.config.timeout, verify=self._verify, **kwargs)
        except OSError as exc:  # requests.RequestException は OSError の仲間
            if any(cls.__name__ == "SSLError" for cls in type(exc).__mro__):
                raise Unreachable(f"証明書の確認に失敗しました ({exc})。社内の証明書なら、設定の ca_file に PEM のパスを書いてもらってください") from exc
            raise Unreachable(f"Redmine ({self.config.url}) に接続できません: {exc}。URL・ネットワーク・プロキシ (use_system_proxy) を確認してもらってください") from exc
        if resp.status_code >= 400:
            with resp:
                raise error_for_status(resp.status_code, resp.content, method, path, resp.headers.get("WWW-Authenticate", ""), windows_auth=True)
        return resp

    def get(self, path: str, query: Any = None) -> Any:
        _, raw, _ = self._send("GET", path, query=query)
        return parse_json(raw, path)

    def send_json(self, method: str, path: str, payload: dict[str, Any]) -> Any:
        status, raw, _ = self._send(method, path, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), content_type="application/json")
        return parse_json(raw, path) if raw.strip() else {"_status": status}

    def upload(self, filename: str, data: bytes) -> str:
        _, raw, _ = self._send("POST", "/uploads.json", query={"filename": filename}, body=data, content_type="application/octet-stream")
        token = (parse_json(raw, "/uploads.json").get("upload") or {}).get("token")
        if not token:
            raise RedmineError(f"添付のアップロードに失敗しました: {filename}")
        return str(token)

    def download(self, path: str, limit_bytes: int) -> bytes:
        url = self.url_for(path)
        if self._session is not None:
            resp = self._negotiate_request("GET", url, path, headers={"X-Redmine-API-Key": self._key, "User-Agent": "harness-redmine-skill"}, stream=True)
            with resp:
                data = resp.raw.read(limit_bytes + 1, decode_content=True)
            if len(data) > limit_bytes:
                raise RedmineError(f"添付が大きすぎます (上限 {limit_bytes // 1_000_000} MB。設定の max_download_mb)")
            return data
        req = urllib.request.Request(url, headers={"X-Redmine-API-Key": self._key, "User-Agent": "harness-redmine-skill"})
        try:
            with self._opener.open(req, timeout=self.config.timeout) as resp:
                data = resp.read(limit_bytes + 1)
        except urllib.error.HTTPError as exc:
            raise http_error(exc, "GET", path) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise Unreachable(f"Redmine ({self.config.url}) に接続できません: {getattr(exc, 'reason', exc)}") from exc
        if len(data) > limit_bytes:
            raise RedmineError(f"添付が大きすぎます (上限 {limit_bytes // 1_000_000} MB。設定の max_download_mb)")
        return data

    def paged(self, path: str, key: str, query: Any = None, *, limit: int = PAGE_MAX, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        """limit 件まで、100 件ずつ取る。返り値は (項目, 全件数)。"""
        items: list[dict[str, Any]] = []
        total = 0
        base = list(query.items()) if isinstance(query, dict) else list(query or [])
        while len(items) < limit:
            size = min(PAGE_MAX, limit - len(items))
            data = self.get(path, base + [("limit", size), ("offset", offset + len(items))])
            page = data.get(key) or []
            total = int(data.get("total_count", len(page)) or 0)
            items.extend(page)
            if not page or len(page) < size or offset + len(items) >= total:
                break
        return items, max(total, len(items))

    # --- 名前と ID ------------------------------------------------------------

    def cached(self, name: str, loader: Any) -> Any:
        if name not in self._cache:
            self._cache[name] = loader()
        return self._cache[name]

    def current_user(self) -> dict[str, Any]:
        return self.cached("me", lambda: self.get("/users/current.json").get("user") or {})

    def statuses(self) -> list[dict[str, Any]]:
        return self.cached("statuses", lambda: self.get("/issue_statuses.json").get("issue_statuses") or [])

    def trackers(self) -> list[dict[str, Any]]:
        return self.cached("trackers", lambda: self.get("/trackers.json").get("trackers") or [])

    def priorities(self) -> list[dict[str, Any]]:
        return self.cached("priorities", lambda: self.get("/enumerations/issue_priorities.json").get("issue_priorities") or [])

    def activities(self) -> list[dict[str, Any]]:
        return self.cached("activities", lambda: self.get("/enumerations/time_entry_activities.json").get("time_entry_activities") or [])

    def projects(self) -> list[dict[str, Any]]:
        return self.cached("projects", lambda: self.paged("/projects.json", "projects", limit=2000)[0])

    def versions(self, project: str) -> list[dict[str, Any]]:
        return self.cached(f"versions:{project}", lambda: self.get(f"/projects/{q(project)}/versions.json").get("versions") or [])

    def members(self, project: str) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            rows = self.paged(f"/projects/{q(project)}/memberships.json", "memberships", limit=1000)[0]
            people = []
            for row in rows:
                who = row.get("user") or row.get("group")
                if who:
                    people.append({"id": who.get("id"), "name": who.get("name", ""), "group": "group" in row, "roles": [r.get("name", "") for r in row.get("roles") or []]})
            return people
        return self.cached(f"members:{project}", load)

    def issue_fields(self, project: str) -> list[dict[str, Any]]:
        """プロジェクトで使えるカスタムフィールド。古い Redmine や権限で取れなければ、空。"""
        def load() -> list[dict[str, Any]]:
            try:
                data = self.get(f"/projects/{q(project)}.json", {"include": "issue_custom_fields"})
                fields = (data.get("project") or {}).get("issue_custom_fields") or []
                if fields:
                    return fields
            except RedmineError:
                pass
            try:
                return [f for f in self.get("/custom_fields.json").get("custom_fields") or [] if f.get("customized_type") == "issue"]
            except RedmineError:
                return []
        return self.cached(f"fields:{project}", load)

    def project_id(self, raw: str) -> str:
        """識別子・ID はそのまま。名前なら、一覧から探す (完全一致 → ただ 1 つの部分一致)。"""
        value = raw.strip()
        if not value:
            raise RedmineError("プロジェクトを指定してください (--project。識別子か名前)")
        if value.isdigit() or (value.isascii() and value.replace("-", "").replace("_", "").isalnum() and value[0].isalpha() and value.lower() == value):
            return value
        found = pick(self.projects(), value, "プロジェクト", key="name", alt="identifier")
        return str(found.get("identifier") or found["id"])

    def named_id(self, kind: str, raw: str, rows: list[dict[str, Any]]) -> int:
        if str(raw).isdigit():
            return int(raw)
        return int(pick(rows, raw, kind)["id"])

    def user_id(self, raw: str, project: str = "") -> int | str:
        value = raw.strip()
        if value.lower() in ("me", "自分"):
            me = self.current_user()
            self.user_names[int(me.get("id"))] = f"{me.get('lastname', '')} {me.get('firstname', '')}".strip() or "自分"
            return int(me.get("id"))
        if value.isdigit():
            return int(value)
        if project:
            found = pick(self.members(project), value, "担当者 (プロジェクトのメンバー)")
            self.user_names[int(found["id"])] = str(found.get("name", ""))
            return int(found["id"])
        try:
            rows = self.get("/users.json", {"name": value, "limit": 25}).get("users") or []
        except RedmineError as exc:
            raise RedmineError(f"担当者の名前から ID を引けません ({exc})。--project を付けると、そのプロジェクトのメンバーから探します") from exc
        rows = [r | {"name": f"{r.get('lastname', '')} {r.get('firstname', '')}".strip() or r.get("login", "")} for r in rows]
        found = pick(rows, value, "利用者", alt="login")
        self.user_names[int(found["id"])] = str(found.get("name", ""))
        return int(found["id"])


def q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def squash(text: str) -> str:
    return "".join(str(text).split()).lower()


def pick(rows: list[dict[str, Any]], raw: str, kind: str, *, key: str = "name", alt: str = "") -> dict[str, Any]:
    """名前から 1 件を選ぶ。完全一致 (空白を無視) → ただ 1 つの部分一致。無い・複数なら、候補を添えてエラー。"""
    want = squash(raw)
    keys = [key] + ([alt] if alt else [])
    exact = [r for r in rows if any(squash(r.get(k, "")) == want for k in keys)]
    if len(exact) == 1:
        return exact[0]
    part = exact or [r for r in rows if any(want in squash(r.get(k, "")) for k in keys)]
    if len(part) == 1:
        return part[0]
    names = ", ".join(f"{r.get(key)} ({r.get('id')})" for r in (part or rows)[:15])
    if part:
        raise RedmineError(f"{kind} 「{raw}」に当てはまるものが複数あります: {names}。ID か、正確な名前で指定してください")
    raise RedmineError(f"{kind} 「{raw}」が見つかりません。候補: {names or '(なし)'}")


def parse_json(raw: bytes, path: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8-sig") or "{}")
    except ValueError as exc:
        raise RedmineError(f"応答が JSON ではありません ({path})。URL が Redmine を指しているか、REST API が有効かを確認してもらってください") from exc


def http_error(exc: urllib.error.HTTPError, method: str, path: str) -> RedmineError:
    try:
        with exc:
            raw = exc.read()
    except OSError:
        raw = b""
    challenge = ", ".join(exc.headers.get_all("WWW-Authenticate") or []) if exc.headers else ""
    return error_for_status(exc.code, raw, method, path, challenge, windows_auth=False)


def asks_windows_auth(challenge: str) -> bool:
    """401 の WWW-Authenticate が Windows 認証 (NTLM / Negotiate) を求めているか。"""
    text = challenge.lower()
    return "ntlm" in text or "negotiate" in text


def error_for_status(code: int, raw: bytes, method: str, path: str, challenge: str = "", *, windows_auth: bool) -> RedmineError:
    """HTTP のエラーを、利用者に見せる説明にする (urllib・requests 共通)。"""
    where = f"(HTTP {code}, {method} {path.split('?')[0]})"
    if code == 401 and asks_windows_auth(challenge):
        if windows_auth:
            return RedmineError(f"Windows 認証に失敗しました {where}。この Windows のアカウントで、ブラウザーから Redmine を開けるか確かめてもらってください")
        if negotiate_auth_factory is None:
            return RedmineError(
                f"Redmine が Windows 認証 (NTLM) を求めています {where}。requests-negotiate-sspi が入っていません。"
                "ハーネスの .venv に requirements.lock を入れ直してもらってください (docs/company-checklist.md の 23)"
                + (f" (読み込めない理由: {_SSPI_IMPORT_ERROR})" if ON_WINDOWS and _SSPI_IMPORT_ERROR else "")
            )
        return RedmineError(f"Redmine が Windows 認証 (NTLM) を求めています {where}。設定の windows_auth が false です")
    detail = ""
    try:
        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            detail = "; ".join(str(e) for e in errors)
    except ValueError:
        pass
    hints = {
        401: "API キーが違うか、Redmine の REST API が無効です",
        403: "この操作の権限がありません (ロールの権限。管理者だけの API もあります)",
        404: "見つかりません (番号・名前の誤りか、見る権限がありません)",
        409: "ほかの人が先に変更しました。読み直してからやり直してください",
        412: "ほかの人が先に変更しました。読み直してからやり直してください",
        422: "入力が受け付けられませんでした",
    }
    text = hints.get(code, "Redmine がエラーを返しました")
    return RedmineError(f"{text} {where}{': ' + detail if detail else ''}")
