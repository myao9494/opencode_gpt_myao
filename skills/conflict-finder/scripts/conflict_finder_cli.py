"""新しい内容と食い違いそうな、古い文書・ノートの候補を探す (スキル conflict-finder から呼ぶ)。読み取り専用。

  run.bat find --folder <フォルダ> --query "意味で探す文" --keyword 語 [--keyword 語2] [--exclude <新しい文書>]
  run.bat check

- 2 つの方法で探し、1 つの一覧にまとめる。
  - RAG: Local-fulltext-search の hybrid 検索 (POST /api/search/indexed。語と意味)。
  - キーワード: フォルダの中のテキスト (既定 .md・.txt) を読み、語を含む行を出す (サーバーが無くても動く)。
- 設定: スキルのフォルダの config.local.json (ひな形は config.sample.json。無ければ既定)。
  fulltext.url (既定 http://127.0.0.1:8079)、timeout_sec、ca_file、verify_ssl、use_system_proxy、windows_auth。
- 社内のサーバーへの通信は windows_http.py (スキル python-coding の写し) の形: requests-negotiate-sspi を
  読み込めれば requests + Windows 認証 (NTLM)、無ければ urllib。verify は要求ごとに渡す。
- 終了コード: 0 = 終わり、2 = 入力・設定の誤り、3 = 全文検索のサーバーにつながらない (キーワードの結果は出す)。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_http  # noqa: E402  (同じフォルダの写し)

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_URL = "http://127.0.0.1:8079"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
SKIP_DIRS = {"node_modules", "_trash"}  # ドットで始まるフォルダ (.git、.handoff、.obsidian、.trash) も見ない
MAX_FILE_BYTES = 2_000_000
LINE_CHARS = 120


class InputError(Exception):
    """入力・設定の誤り (終了コード 2)。"""


class BackendError(Exception):
    """全文検索のサーバーにつながらない・断られた (終了コード 3)。"""


@dataclass
class Config:
    url: str = DEFAULT_URL
    timeout: float = 90.0
    ca_file: str = ""
    verify_ssl: bool = True
    use_system_proxy: bool = True
    windows_auth: bool = True
    warnings: list[str] = field(default_factory=list)


def direct_if_local(config: Config) -> Config:
    """この PC の中のアプリには、プロキシを通さずにつなぐ (環境変数 HTTP_PROXY があると、中継に送られて失敗する)。"""
    if (urllib.parse.urlsplit(config.url).hostname or "") in LOOPBACK_HOSTS:
        config.use_system_proxy = False
    return config


def load_config(path: Path | None = None) -> Config:
    path = path or SKILL_DIR / "config.local.json"
    config = Config()
    if not path.is_file():
        return direct_if_local(config)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InputError(f"設定ファイルを読めません: {path}: {exc}") from exc
    config.url = str((data.get("fulltext") or {}).get("url") or DEFAULT_URL).rstrip("/")
    config.timeout = float(data.get("timeout_sec") or 90)
    config.ca_file = str(data.get("ca_file") or "")
    config.verify_ssl = data.get("verify_ssl", True) is not False
    config.use_system_proxy = data.get("use_system_proxy", True) is not False
    config.windows_auth = data.get("windows_auth", True) is not False
    if not config.verify_ssl:
        config.warnings.append("注意: 証明書を確かめずに接続しています (verify_ssl: false)")
    return direct_if_local(config)


# ---------------------------------------------------------------- RAG (全文検索のサーバー)

def search_rag(config: Config, query: str, folder: Path, limit: int,
               session_factory: Callable[[], Any] | None = None) -> list[dict]:
    """hybrid 検索の結果 (サーバーの items をそのまま)。"""
    url = f"{config.url}/api/search/indexed"
    payload = {"q": query, "folder_path": str(folder), "limit": limit, "offset": 0,
               "source_type": "local", "search_type": "hybrid"}
    if config.windows_auth and windows_http.windows_auth_available():
        return _post_requests(config, url, payload, session_factory)
    return _post_urllib(config, url, payload)


def _post_requests(config: Config, url: str, payload: dict, session_factory: Callable[[], Any] | None) -> list[dict]:
    try:
        with windows_http.open_session(verify_ssl=config.verify_ssl, ca_file=config.ca_file,
                                       use_system_proxy=config.use_system_proxy, windows_auth=config.windows_auth,
                                       timeout_sec=config.timeout, name="conflict-finder",
                                       session_factory=session_factory) as http:
            resp = http.request("POST", url, json=payload, headers={"Accept": "application/json"})
            if resp.status_code >= 400:
                raise BackendError(f"サーバーがエラーを返しました (HTTP {resp.status_code}): {url}")
            return list(resp.json().get("items", []))
    except windows_http.WindowsAuthError as exc:
        raise BackendError(str(exc)) from exc
    except FileNotFoundError as exc:  # ca_file が読めない
        raise InputError(str(exc)) from exc
    except (OSError, ValueError) as exc:  # requests の例外は OSError の仲間
        raise BackendError(f"サーバーに接続できません: {url} ({exc})") from exc


def _post_urllib(config: Config, url: str, payload: dict) -> list[dict]:
    handlers: list[Any] = []
    if not config.use_system_proxy:
        handlers.append(urllib.request.ProxyHandler({}))
    if url.startswith("https"):
        if not config.verify_ssl:
            ctx = ssl._create_unverified_context()  # noqa: S323 (設定で明示したときだけ)
        else:
            try:
                ctx = ssl.create_default_context(cafile=config.ca_file or None)
            except (OSError, ssl.SSLError) as exc:
                raise InputError(f"ca_file を読めません: {config.ca_file}: {exc}") from exc
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Accept": "application/json", "Content-Type": "application/json; charset=utf-8"})
    try:
        with opener.open(req, timeout=config.timeout) as resp:
            return list(json.loads(resp.read().decode("utf-8")).get("items", []))
    except urllib.error.HTTPError as exc:
        challenge = exc.headers.get("WWW-Authenticate", "") if exc.headers else ""
        message = windows_http.explain_status(exc.code, challenge, used_windows_auth=False,
                                              turned_off=not config.windows_auth and windows_http.windows_auth_available())
        raise BackendError(f"{message or 'サーバーがエラーを返しました'} (HTTP {exc.code}): {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLError):
            raise BackendError(f"証明書の確認に失敗しました ({reason})。社内の証明書なら、設定の ca_file に PEM のパスを書く") from exc
        raise BackendError(f"サーバーに接続できません: {url} ({reason})") from exc
    except ValueError as exc:
        raise BackendError(f"サーバーの応答が JSON ではありません: {url}") from exc


# ---------------------------------------------------------------- キーワード

def iter_files(folder: Path, exts: set[str]):
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if wanted(path, exts):
                yield path


def wanted(path: Path, exts: set[str]) -> bool:
    name = path.name.lower()
    return path.suffix.lower() in exts and not name.endswith(".excalidraw.md") and not name.startswith("~$")


def read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def keyword_lines(text: str, keywords: list[str], max_lines: int) -> tuple[list[str], list[dict]]:
    low = text.lower()
    found = [k for k in keywords if k.lower() in low]
    lines: list[dict] = []
    if found:
        for n, line in enumerate(text.splitlines(), 1):
            if any(k.lower() in line.lower() for k in found):
                lines.append({"line": n, "text": line.strip()[:LINE_CHARS]})
                if len(lines) >= max_lines:
                    break
    return found, lines


def note_status(text: str) -> str:
    """frontmatter の ai_generated・ai_reviewed から、人 / AI(未レビュー) / AI(レビュー済)。"""
    m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    front = m.group(1) if m else ""
    if not re.search(r"(?m)^ai_generated:\s*\S", front):
        return "人"
    return "AI(レビュー済)" if re.search(r"(?m)^ai_reviewed:\s*true\s*$", front) else "AI(未レビュー)"


# ---------------------------------------------------------------- find

def resolve(raw: str, cwd: Path) -> Path:
    p = Path(raw).expanduser()
    return (p if p.is_absolute() else cwd / p).resolve()


def under(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def find(args: argparse.Namespace, cwd: Path, config: Config, rag: Callable[..., list[dict]]) -> tuple[dict, str]:
    folder = resolve(args.folder, cwd)
    if not folder.is_dir():
        raise InputError(f"フォルダがありません: {folder}")
    if not args.query and not args.keyword:
        raise InputError("--query (意味で探す文) か --keyword (語) を 1 つ以上渡す")
    exts = {"." + e.strip().lstrip(".").lower() for e in args.ext.split(",") if e.strip()}
    excluded = {resolve(e, cwd) for e in args.exclude}
    cands: dict[Path, dict] = {}

    def entry(path: Path) -> dict:
        return cands.setdefault(path, {"path": str(path), "rag": 0.0, "keywords": [], "lines": [], "status": "人", "modified": ""})

    rag_state, rag_error = ("使わない" if args.no_rag or not args.query else "OK"), ""
    if rag_state == "OK":
        for q in args.query:
            try:
                items = rag(config, q, folder, args.limit)
            except BackendError as exc:
                rag_state, rag_error = "つながらない", str(exc)
                break
            for it in items:
                path = Path(str(it.get("full_path", ""))).resolve()
                if not under(path, folder) or path in excluded or not wanted(path, exts):
                    continue
                if any(part.startswith(".") or part in SKIP_DIRS for part in path.relative_to(folder).parts[:-1]):
                    continue
                score = next((it.get(k) for k in ("hybrid_score", "vector_score", "keyword_score") if isinstance(it.get(k), (int, float))), 0.0)
                c = entry(path)
                c["rag"] = max(c["rag"], float(score))
    for path in (iter_files(folder, exts) if args.keyword else []):
        if path.resolve() in excluded:
            continue
        text = read_text(path)
        if text is None:
            continue
        found, lines = keyword_lines(text, args.keyword, args.lines)
        if found:
            c = entry(path.resolve())
            c["keywords"], c["lines"] = found, lines
    for path, c in cands.items():
        text = read_text(path) or ""
        c["status"] = note_status(text)
        if args.keyword and not c["lines"]:
            c["lines"] = keyword_lines(text, args.keyword, args.lines)[1]
        try:
            c["modified"] = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
        except OSError:
            pass
    ranked = sorted(cands.values(), key=lambda c: (-(bool(c["rag"]) + bool(c["keywords"])), -len(c["keywords"]), -c["rag"], c["path"]))
    result = {"folder": str(folder), "queries": args.query, "keywords": args.keyword, "rag": rag_state,
              "total": len(ranked), "candidates": ranked[: args.top]}
    return result, rag_error


def format_find(result: dict) -> str:
    kw = len(result["keywords"])
    head = (f"# 矛盾の候補 ({len(result['candidates'])} 件 / 全 {result['total']} 件。RAG: {result['rag']}。"
            f"語: {', '.join(result['keywords']) or '-'}。文: {' / '.join(result['queries']) or '-'})")
    if not result["candidates"]:
        return head + "\n候補はありません。語を言い換える・短くするか、--folder を広げて、もう一度探す。\n"
    rows = [head]
    for i, c in enumerate(result["candidates"], 1):
        how = "+".join(x for x, ok in (("RAG", c["rag"]), ("語", c["keywords"])) if ok)
        rows.append(f"{i}. {c['path']}  [{how}] 語 {len(c['keywords'])}/{kw} RAG {c['rag']:.2f} 更新 {c['modified'] or '-'} {c['status']}")
        rows += [f"   L{l['line']}: {l['text']}" for l in c["lines"]]
    rows.append("次に: 候補を開いて読み、本当に食い違う記述だけを「古い記述 / 新しい内容 / 直し方の案」で 1 件ずつ見せ、直すかを聞く。")
    return "\n".join(rows) + "\n"


def out_path(raw: str, cwd: Path) -> Path:
    path = resolve(raw, cwd)
    if not under(path, cwd) or ".handoff" not in path.relative_to(cwd).parts:
        raise InputError(f"--out は作業フォルダの .handoff の中にする: {raw}")
    return path


# ---------------------------------------------------------------- 入口

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="新しい内容と食い違いそうな古い文書の候補を探す (読み取り専用)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("find", help="RAG とキーワードで候補を探す")
    p.add_argument("--folder", required=True, help="探すフォルダ (この中だけ)")
    p.add_argument("--query", action="append", default=[], help="RAG で意味で探す文 (言い換えて何度でも)")
    p.add_argument("--keyword", action="append", default=[], help="含む語 (どれか 1 つ。古い言い方・数値・固有名)")
    p.add_argument("--exclude", action="append", default=[], help="除くファイル (新しい内容を書いた文書など)")
    p.add_argument("--ext", default="md,txt", help="拡張子 (既定 md,txt)")
    p.add_argument("--top", type=int, default=10, help="出す候補の数 (既定 10)")
    p.add_argument("--lines", type=int, default=2, help="1 ファイルで出す行の数 (既定 2)")
    p.add_argument("--limit", type=int, default=20, help="RAG の 1 回の件数 (既定 20)")
    p.add_argument("--no-rag", action="store_true", help="キーワードだけで探す")
    p.add_argument("--json", action="store_true", help="JSON で出す (ほかのスクリプト向け)")
    p.add_argument("--out", help="結果を .handoff の中のファイルに書く (画面には件数とパスだけ)")
    sub.add_parser("check", help="設定と全文検索のサーバーへの接続を確かめる")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None,
         cwd: Path | None = None, config_path: Path | None = None, rag: Callable[..., list[dict]] | None = None) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の文字化けを防ぐ
    cwd = (cwd or Path.cwd()).resolve()
    rag = rag or search_rag
    args = build_parser().parse_args(argv)
    try:
        config = load_config(config_path)
        for w in config.warnings:
            err.write(w + "\n")
        if args.command == "check":
            auth = "送る" if config.windows_auth and windows_http.windows_auth_available() else "送らない"
            out.write(f"全文検索: {config.url} (Windows 認証: {auth})\n")
            try:
                rag(config, "test", cwd, 1)
            except BackendError as exc:
                out.write(f"全文検索: 失敗 ({exc})\n")
                return 3
            out.write("全文検索: 接続OK\n")
            return 0
        target = out_path(args.out, cwd) if args.out else None
        result, rag_error = find(args, cwd, config, rag)
        if rag_error:
            err.write(f"エラー: {rag_error}。キーワードの結果だけを出します\n")
        text = json.dumps(result, ensure_ascii=False, indent=2) + "\n" if args.json else format_find(result)
        if target:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            out.write(f"候補 {len(result['candidates'])} 件 / 全 {result['total']} 件 (RAG: {result['rag']}) を書きました: {target}\n")
            out.write("".join(f"{i}. {c['path']}\n" for i, c in enumerate(result["candidates"], 1)))
        else:
            out.write(text)
        return 3 if rag_error else 0
    except InputError as exc:
        err.write(f"エラー: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
