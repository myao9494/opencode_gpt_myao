"""ブラウザ (Edge / Chrome) を開いたまま、タブにつなぎ直して操作するコマンド (スキル browser-session から呼ぶ)。

いつも「専用ブラウザ」を使う。自動化の専用のプロファイルで起動したブラウザで、利用者の普段のブラウザとは別の窓。
動いていなければ、open・download・run・tabs が自分で起動する (人に頼まない)。普段のブラウザが開いていても、つながない:
専用のプロファイルの DevToolsActivePort (ブラウザが書く、ポートと ID) と、そのポートで答えるブラウザの ID が同じときだけ、専用ブラウザと見なす。

  start    : 専用ブラウザを起動する (デバッグの口は 127.0.0.1 だけ)。ふだんは要らない (下のコマンドが自分で起動する)
  status   : 専用ブラウザと、作業中のタブ
  tabs     : タブの一覧
  open     : 新しいタブで URL を開き、作業中のタブにする。開いた URL が、渡した URL と同じかを確かめる (違えば終了コード 5)
  use      : 既存のタブ (tabs の番号) を、作業中のタブにする
  snapshot : 作業中のタブの要素の一覧 (見出し・入力欄・ボタン・リンク・表。指定に使えるセレクタつき)
  text     : 作業中のタブの文字
  run      : Python のスクリプトを、作業中のタブにつないで実行する (page が渡される。タブが無ければ空のタブを開く)。--allow-submit で送信などを許す
  download : ファイルの URL を、ログインしたまま .handoff/browser/downloads/ に保存する (新しいタブで。作業中のタブは変えない)
  close    : 作業中のタブを閉じる

URL は --url-file でファイルから渡せる (シェルが & % ^ などで URL を切ったり変えたりしないので、確実)。
ブラウザもタブも、コマンドが終わっても閉じない。作業中のタブの ID は .handoff/browser/session.json に残り、
次のコマンドは、そのタブにつなぎ直す (ログインや入力の状態が、そのまま続く)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser_lib import DangerousAction, Page  # noqa: E402
from cdp import Cdp, CdpError, http_json, http_text  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parents[1]
PORT_FILE = "DevToolsActivePort"  # --remote-debugging-port=0 で起動したブラウザが、プロファイルのフォルダに書くファイル
SPARE_PROFILES = 2  # 専用のプロファイルが使えないときの、予備の数 (-2, -3)
START_WAIT_SEC = 60  # 起動を待つ長さ (会社の PC は、初回が遅い)
EXITED_WAIT_SEC = 15  # 起動したプロセスがすぐ終わったとき (開いている別のプロセスへ渡した、など) に待つ長さ

READ_BACK_TRIES = 3
READ_BACK_WAIT_SEC = 0.5


def read_back(path: Path) -> bytes:
    """書いた直後のファイルを読み直す。ウイルス対策や OneDrive が一瞬開いていて読めない (使用中) ことがあるので、少し待って 3 回まで試す。"""
    for attempt in range(READ_BACK_TRIES):
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if attempt == READ_BACK_TRIES - 1:
                raise
            time.sleep(READ_BACK_WAIT_SEC)
    raise PermissionError(str(path))


def read_back_text(path: Path, encoding: str = "utf-8") -> str:
    """read_back の文字列版 (read_text と同じく、改行を \\n にそろえる)。"""
    return read_back(path).decode(encoding).replace("\r\n", "\n").replace("\r", "\n")



class CliError(Exception):
    pass


def load_config(path: Path | None = None) -> dict[str, Any]:
    target = path or SKILL_DIR / "config.local.json"
    config: dict[str, Any] = {"browser": "edge", "executable": "", "profile_dir": "", "headless": False}  # headless は試験用。以前の port は、あっても使わない
    if target.is_file():
        try:
            config.update(json.loads(target.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as exc:
            raise CliError(f"設定ファイルを読めません: {target}: {exc}") from exc
    if config["browser"] not in ("edge", "chrome"):
        raise CliError("browser は edge か chrome にしてください")
    return config


def find_executable(browser: str, configured: str) -> str:
    if configured:
        if not Path(configured).is_file():
            raise CliError(f"設定の executable がありません: {configured}")
        return configured
    system = platform.system()
    candidates: list[str] = []
    if system == "Windows":
        roots = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        tail = r"Microsoft\Edge\Application\msedge.exe" if browser == "edge" else r"Google\Chrome\Application\chrome.exe"
        candidates = [str(Path(r) / tail) for r in roots if r]
    elif system == "Darwin":
        candidates = ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"] if browser == "edge" else ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    else:
        names = ["microsoft-edge", "microsoft-edge-stable"] if browser == "edge" else ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]
        candidates = [p for p in (shutil.which(n) for n in names) if p]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    raise CliError(f"{'Edge' if browser == 'edge' else 'Chrome'} が見つかりません。config.local.json の executable に場所を書く (または browser を変える)")


def profile_dir(config: dict[str, Any]) -> Path:
    if config.get("profile_dir"):
        return Path(config["profile_dir"]).expanduser()
    base = Path(os.environ["LOCALAPPDATA"]) if platform.system() == "Windows" and os.environ.get("LOCALAPPDATA") else Path.home()
    return base / ".opencode-browser" / f"{config['browser']}-profile"


def browser_version(port: int) -> dict[str, Any] | None:
    try:
        return http_json(port, "/json/version", timeout=1.5)
    except CdpError:
        return None


def profile_candidates(config: dict[str, Any]) -> list[Path]:
    """専用のプロファイルと、その予備。"""
    base = profile_dir(config)
    return [base] + [base.with_name(f"{base.name}-{n}") for n in range(2, 2 + SPARE_PROFILES)]


def port_of(profile: Path) -> int | None:
    """このプロファイルのブラウザが動いていれば、そのポート。

    ポートが答えるだけでは決めない。前の記録のポートを、いまは別のブラウザ (利用者の普段のブラウザなど) が使っていることがあるので、ID も比べる。
    """
    try:
        lines = (profile / PORT_FILE).read_text(encoding="utf-8").splitlines()
        port, path = int(lines[0]), lines[1].strip()
    except (OSError, ValueError, IndexError):
        return None
    if not path or not 1 <= port <= 65535:
        return None
    version = browser_version(port)
    return port if version and str(version.get("webSocketDebuggerUrl", "")).endswith(path) else None


def running_port(config: dict[str, Any]) -> int | None:
    """動いている専用ブラウザのポート。無ければ None (ほかのブラウザは、答えても使わない)。"""
    return next((port for port in map(port_of, profile_candidates(config)) if port), None)


def page_targets(port: int) -> list[dict[str, Any]]:
    return [t for t in http_json(port, "/json/list") if t.get("type") == "page"]


class Session:
    """作業フォルダの .handoff/browser/session.json (作業中のタブの ID)。"""

    def __init__(self, cwd: Path) -> None:
        self.dir = cwd / ".handoff" / "browser"
        self.path = self.dir / "session.json"

    def load(self) -> dict[str, Any]:
        if self.path.is_file():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                return {}
        return {}

    def save(self, data: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def launch_args(exe: str, profile: Path, headless: bool) -> list[str]:
    return [exe, "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check"] + (["--headless=new"] if headless else []) + ["about:blank"]


def launch(exe: str, profile: Path, headless: bool) -> int | None:
    """専用ブラウザを起動して、ポートを返す。

    None: プロファイルが、デバッグの口の無いブラウザですでに開かれていて、起動したプロセスがそちらへ渡して終わった。
    """
    profile.mkdir(parents=True, exist_ok=True)
    flags: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if platform.system() == "Windows":
        flags["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP (コマンドが終わっても閉じない)
    else:
        flags["start_new_session"] = True
    process = subprocess.Popen(launch_args(exe, profile, headless), **flags)  # noqa: S603 (決まった引数でブラウザを起動するだけ。シェルは使わない)
    deadline, exited = time.monotonic() + START_WAIT_SEC, False
    while time.monotonic() < deadline:
        time.sleep(0.25)
        port = port_of(profile)
        if port:
            return port
        if not exited and process.poll() is not None:
            exited, deadline = True, time.monotonic() + EXITED_WAIT_SEC
    if exited:
        return None
    raise CliError(f"専用ブラウザを起動しましたが、{START_WAIT_SEC} 秒待っても操作の口が開きません。もう一度同じコマンドを実行する。"
                   "だめなら、会社の設定で --remote-debugging-port が止められている可能性がある、と報告する (普段のブラウザや内蔵ブラウザで代えない)")


def ensure_browser(config: dict[str, Any], out: TextIO, headless: bool = False) -> int:
    """専用ブラウザのポートを返す。動いていなければ、起動する。普段のブラウザが開いているかどうかは、関係ない。"""
    port = running_port(config)
    if port:
        return port
    exe = find_executable(config["browser"], config.get("executable", ""))
    for index, profile in enumerate(profile_candidates(config)):
        port = launch(exe, profile, headless or bool(config.get("headless")))
        if port:
            version = browser_version(port) or {}
            out.write(f"専用ブラウザを起動しました: {version.get('Browser')} (127.0.0.1:{port})\n  プロファイル: {profile} (自動化の専用。ログインは、ここに残る)\n")
            if index:
                out.write("  注意: いつもの専用のプロファイルは、操作の口が無いまま別に開かれていたので、予備のプロファイルを使いました。ログインは引き継がれません\n")
            return port
    raise CliError("専用ブラウザを起動できませんでした (専用のプロファイルが、予備も含めて、操作の口が無いまま開かれている)。このことを報告する")


def require_browser(config: dict[str, Any]) -> int:
    """読むだけのコマンド用。専用ブラウザが無ければ、読むタブも無いので、起動せずに open を案内する。"""
    port = running_port(config)
    if port is None:
        raise CliError("作業中のタブがありません (専用ブラウザが閉じられている)。open <URL> で開く (専用ブラウザは自動で起動する)")
    return port


def current_target(port: int, session: Session) -> dict[str, Any]:
    target_id = session.load().get("target_id")
    if not target_id:
        raise CliError("作業中のタブがありません。open <URL> で開くか、tabs → use <番号>")
    for target in page_targets(port):
        if target.get("id") == target_id:
            return target
    raise CliError("作業中のタブが閉じられています。open <URL> で開き直すか、tabs → use <番号>")


def connect(port: int, session: Session, allow_submit: bool = False) -> Page:
    target = current_target(port, session)
    ws = target.get("webSocketDebuggerUrl")
    if not ws:
        raise CliError("このタブには、つなげません (DevTools で開かれている可能性。DevTools を閉じる)")
    return Page(Cdp(ws), port, target["id"], session.dir, allow_submit)


def describe_target(target: dict[str, Any]) -> str:
    return f"{(target.get('title') or '(題名なし)')[:60]} | {target.get('url', '')}"  # URL は省略しない (写して使われる)


def cmd_start(config: dict[str, Any], headless: bool, out: TextIO) -> int:
    port = running_port(config)
    if port:
        out.write(f"専用ブラウザは起動しています: {(browser_version(port) or {}).get('Browser')} (127.0.0.1:{port})。そのまま使います\n")
        return 0
    ensure_browser(config, out, headless)
    return 0


def cmd_status(config: dict[str, Any], session: Session, out: TextIO) -> int:
    port = running_port(config)
    if port is None:
        out.write("専用ブラウザ: 起動していません。open・download・run・tabs が自動で起動する (人に頼まない。普段のブラウザは使わない)\n")
        return 3
    out.write(f"専用ブラウザ: {(browser_version(port) or {}).get('Browser')} (127.0.0.1:{port})\n")
    target_id = session.load().get("target_id")
    current = next((t for t in page_targets(port) if t.get("id") == target_id), None) if target_id else None
    out.write(f"作業中のタブ: {describe_target(current) if current else 'なし (open か use で決める)'}\n")
    return 0


def cmd_tabs(port: int, session: Session, out: TextIO) -> int:
    target_id = session.load().get("target_id")
    targets = page_targets(port)
    for index, target in enumerate(targets, start=1):
        out.write(f"{'*' if target.get('id') == target_id else ' '} {index}. {describe_target(target)}\n")
    if not targets:
        out.write("(タブがありません)\n")
    return 0


URL_MISMATCH = 5  # 開いた URL が、渡した URL と違う


def read_url(url: str | None, url_file: str | None, cwd: Path) -> str:
    """URL を、引数かファイルから受け取る。ファイルは JSON ({"url": "…"} か "…") か、URL だけを書いた文字のファイル。"""
    if bool(url) == bool(url_file):
        raise CliError("URL か --url-file の、どちらか 1 つを指定する")
    if url_file:
        path = Path(url_file)
        path = path if path.is_absolute() else cwd / path
        try:
            raw = path.read_text(encoding="utf-8-sig").strip()
        except OSError as exc:
            raise CliError(f"URL のファイルを読めません: {url_file} ({exc})") from exc
        if raw.startswith(("{", '"')):
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise CliError(f"URL のファイルの JSON が壊れています: {url_file} ({exc})") from exc
            url = data.get("url") if isinstance(data, dict) else data
            if not isinstance(url, str):
                raise CliError(f'URL のファイルには {{"url": "https://…"}} の形で書く: {url_file}')
        else:
            url = raw
    url = (url or "").strip()
    if not url or "\n" in url or "\r" in url:
        raise CliError("URL が空か、改行を含んでいます (1 つの URL だけを渡す)")
    return url


def new_blank_tab(port: int) -> dict[str, Any]:
    """空のタブを作る。URL は、ここ (HTTP の /json/new) では渡さない。

    /json/new?<URL> は、& から後ろを捨て、%26 などを戻し、# から後ろを捨てるので、URL が変わってしまう。
    URL は、タブにつないでから Page.navigate (JSON) で、そのまま渡す。
    """
    try:
        return http_json(port, "/json/new?about:blank", method="PUT")
    except CdpError:
        return http_json(port, "/json/new?about:blank")


def report_url_check(check: dict[str, Any], out: TextIO) -> int:
    if not check["sent_ok"]:
        out.write("エラー: ブラウザが受け取った URL が、渡した URL と違います (渡し方の不具合)。このことを人に報告する\n"
                  f"  渡した URL: {check['requested']}\n  受け取った URL: {check['received']}\n  開いた URL: {check['current']}\n")
        return URL_MISMATCH
    if not check["match"]:
        out.write("注意: 開いた URL が、渡した URL と違います (転送された: ログインの画面、別のページへの案内など)。"
                  "ログインの画面なら、人にログインしてもらってから、もう一度 open する。そうでなければ、両方の URL を報告する\n"
                  f"  渡した URL: {check['requested']}\n  開いた URL: {check['current']}\n")
        return URL_MISMATCH
    out.write("URL の確認: 渡した URL のとおりに開きました\n")
    return 0


def open_work_tab(port: int, session: Session) -> None:
    """空のタブを作って、作業中のタブにする。"""
    target = new_blank_tab(port)
    data = session.load()
    data.update({"port": port, "target_id": target["id"]})
    data.setdefault("opened", []).append(target["id"])
    session.save(data)


def cmd_open(config: dict[str, Any], session: Session, url: str, out: TextIO) -> int:
    if not url.lower().startswith(("http://", "https://")) and url != "about:blank":
        raise CliError(f"開けるのは http:// か https:// の URL だけです: {url}")
    port = ensure_browser(config, out)
    open_work_tab(port, session)
    page = connect(port, session)
    try:
        page.goto(url, 30)
        out.write(f"開きました (作業中のタブ): {page.info()}\n")
        return report_url_check(page.check_url(url), out)
    finally:
        page.close()


def cmd_use(port: int, session: Session, number: int, out: TextIO) -> int:
    targets = page_targets(port)
    if not 1 <= number <= len(targets):
        raise CliError(f"番号は 1〜{len(targets)} です (tabs で確かめる)")
    data = session.load()
    data.update({"port": port, "target_id": targets[number - 1]["id"]})
    session.save(data)
    out.write(f"作業中のタブにしました: {describe_target(targets[number - 1])}\n")
    return 0


def cmd_read(port: int, session: Session, what: str, selector: str | None, limit: int, out: TextIO) -> int:
    page = connect(port, session)
    try:
        out.write((page.snapshot(limit) if what == "snapshot" else page.text(selector, limit)) + "\n")
    finally:
        page.close()
    return 0


def resolve_script(raw: str, cwd: Path) -> Path:
    path = Path(raw)
    path = path if path.is_absolute() else cwd / path
    if not path.is_file() or path.suffix.lower() != ".py":
        raise CliError(f"スクリプト (.py) がありません: {raw}")
    if cwd.resolve() not in path.resolve().parents:
        raise CliError("スクリプトは、作業フォルダの中に置く (例: .handoff/browser/01_検索.py)")
    return path.resolve()


def cmd_run(config: dict[str, Any], session: Session, script: str, script_args: list[str], allow_submit: bool, cwd: Path, out: TextIO, err: TextIO) -> int:
    path = resolve_script(script, cwd)
    port = ensure_browser(config, out)
    target_id = session.load().get("target_id")
    if not target_id or target_id not in [t.get("id") for t in page_targets(port)]:
        open_work_tab(port, session)
        out.write("作業中のタブが無い (閉じられた) ので、空のタブを開きました (page.goto から始める)\n")
    page = connect(port, session, allow_submit)
    namespace: dict[str, Any] = {"__name__": "__browser_script__", "__file__": str(path), "page": page, "args": script_args,
                                 "out_dir": session.dir, "DangerousAction": DangerousAction}
    code = compile(path.read_text(encoding="utf-8-sig"), str(path), "exec")
    old_stdout = sys.stdout
    sys.stdout = out
    try:
        exec(code, namespace)  # noqa: S102 (ユーザーの承認を得て実行する、作業フォルダのスクリプト)
        status = 0
    except DangerousAction as exc:
        err.write(f"止めました: {exc}\n")
        status = 4
    except Exception as exc:  # noqa: BLE001 (スクリプトの誤りを、行番号つきで返す)
        frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == str(path)]
        where = f" ({path.name} の {frames[-1].lineno} 行目: {frames[-1].line})" if frames else ""
        err.write(f"スクリプトのエラー{where}: {type(exc).__name__}: {exc}\n")
        status = 1
    finally:
        sys.stdout = old_stdout
    stopped = page.blocked()
    if stopped:
        for item in stopped:
            err.write(f"止めました (ページの中の見張り): {item}。依頼に書かれた操作なら --allow-submit を付けて実行する (書かれていなければ、人に聞く)\n")
        status = 4 if status in (0, 1) else status
    try:
        out.write(f"--- 作業中のタブ: {page.info()}\n")
    except CdpError:
        out.write("--- 作業中のタブの状態を読めませんでした\n")
    finally:
        page.close()
    return status


def cmd_download(config: dict[str, Any], session: Session, url: str, out: TextIO) -> int:
    """新しいタブで、ログインしたままファイルを保存する。成功したらそのタブを閉じる (作業中のタブは変えない)。"""
    if not url.lower().startswith(("http://", "https://")):
        raise CliError(f"保存できるのは http:// か https:// の URL だけです: {url}")
    port = ensure_browser(config, out)
    target = new_blank_tab(port)
    page = Page(Cdp(target["webSocketDebuggerUrl"]), port, target["id"], session.dir)
    try:
        path = page.download(url)
    except CdpError:
        page.close()
        data = session.load()  # ログインの画面などは、人が操作できるよう、作業中のタブとして残す
        data.update({"port": port, "target_id": target["id"]})
        data.setdefault("opened", []).append(target["id"])
        session.save(data)
        raise
    received = getattr(page, "last_download", None) or {}
    page.close()
    http_text(port, f"/json/close/{target['id']}")
    shown = os.path.relpath(path, session.dir.parent.parent)
    out.write(f"保存しました: {Path(shown).as_posix()} ({path.stat().st_size:,} バイト)\n  URL: {url}\n")
    out.write("Office・PDF・メールは、スキル doc-convert の convert で読む\n")
    problems = []
    saved = read_back(path)
    if received and hashlib.sha256(saved).hexdigest() != received["sha256"]:
        problems.append("保存したファイルの中身が、受け取ったものと違います")
    if not saved:
        problems.append("保存したファイルが空です")
    if received.get("declared") is not None and received["declared"] != len(saved):
        problems.append(f"大きさが、サーバーの知らせた大きさと違います ({len(saved):,} / {received['declared']:,} バイト。途中で切れた可能性)")
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — 保存したファイルを読み直し、受け取った {len(saved):,} バイトと同じ中身\n")
    return 0


VERIFY_FAILED = 6  # 保存の後の検査で、問題が見つかった


def cmd_close(port: int, session: Session, out: TextIO) -> int:
    target = current_target(port, session)
    data = session.load()
    if target["id"] not in data.get("opened", []):
        raise CliError("このタブは、自動化で開いたタブではないので閉じません (人が閉じる)")
    http_text(port, f"/json/close/{target['id']}")
    data["target_id"] = ""
    session.save(data)
    out.write(f"閉じました: {describe_target(target)}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="browser_cli", description="ブラウザを開いたまま、タブにつなぎ直して操作する")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="専用ブラウザを起動する (ふだんは要らない。open などが自動で起動する)")
    start.add_argument("--headless", action="store_true", help="画面を出さない (試験用)")
    sub.add_parser("status", help="専用ブラウザと作業中のタブ")
    sub.add_parser("tabs", help="タブの一覧")
    open_ = sub.add_parser("open", help="新しいタブで開いて、作業中のタブにする")
    open_.add_argument("url", nargs="?", help="URL (& %% ^ などを含む URL は、--url-file で渡す)")
    open_.add_argument("--url-file", help='URL を書いたファイル (JSON の {"url": "…"} か、URL だけの 1 行。例: .handoff/browser/url.json)')
    use = sub.add_parser("use", help="既存のタブを、作業中のタブにする")
    use.add_argument("number", type=int)
    snapshot = sub.add_parser("snapshot", help="要素の一覧 (見出し・入力欄・ボタン・リンク・表)")
    snapshot.add_argument("--limit", type=int, default=150)
    text = sub.add_parser("text", help="見えている文字")
    text.add_argument("--selector")
    text.add_argument("--limit", type=int, default=20000)
    run = sub.add_parser("run", help="スクリプトを、作業中のタブにつないで実行する")
    run.add_argument("script")
    run.add_argument("--allow-submit", action="store_true", help="送信・確定などのボタンと、POST のフォームの Enter を許す (依頼に書かれた操作だけ)")
    run.add_argument("script_args", nargs="*")
    download = sub.add_parser("download", help="ファイルの URL を、ログインしたまま .handoff/browser/downloads/ に保存する")
    download.add_argument("url", nargs="?", help="URL (& %% ^ などを含む URL は、--url-file で渡す)")
    download.add_argument("--url-file", help='URL を書いたファイル (JSON の {"url": "…"} か、URL だけの 1 行)')
    sub.add_parser("close", help="作業中のタブを閉じる (自動化で開いたタブだけ)")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None, config_path: Path | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    try:
        config = load_config(config_path)
        session = Session(work)
        if args.command == "start":
            return cmd_start(config, args.headless, out)
        if args.command == "status":
            return cmd_status(config, session, out)
        if args.command == "tabs":
            return cmd_tabs(ensure_browser(config, out), session, out)
        if args.command == "open":
            return cmd_open(config, session, read_url(args.url, args.url_file, work), out)
        if args.command == "use":
            return cmd_use(require_browser(config), session, args.number, out)
        if args.command in ("snapshot", "text"):
            return cmd_read(require_browser(config), session, args.command, getattr(args, "selector", None), args.limit, out)
        if args.command == "download":
            return cmd_download(config, session, read_url(args.url, args.url_file, work), out)
        if args.command == "run":
            return cmd_run(config, session, args.script, args.script_args, args.allow_submit, work, out, err)
        return cmd_close(require_browser(config), session, out)
    except (CliError, CdpError) as exc:
        err.write(f"エラー: {exc}\n")
        return 2
    except OSError as exc:
        err.write(f"エラー: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
