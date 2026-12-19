"""Outlook COM 連携 (Windows + pywin32、クラシック版 Outlook)。

提供する機能は、次のものだけ。
  - 接続の確認
  - メールの一覧・本文の読み取り
  - 返信の下書きの保存
  - 予定の一覧の読み取り
  - 予定の作成 (保存だけで、招待は送らない)
  - フォルダの一覧と作成
  - メールのフォルダ間の移動 (記録を残し、元に戻せる。削除済みアイテム・迷惑メールへは移動しない)

メールの送信と削除は、実装しない。移動の呼び出しは、move_mails と undo_moves の 2 か所だけ。
tests/test_outlook.py が、ソースにこれ以外の呼び出しが無いことを検査する。
キャッシュに取り込まないアカウント (課用の共有アカウントなど) は、スキルのフォルダの config.local.json の
excluded_accounts に、メールアドレスかストアの表示名で書く (見本は config.sample.json。1.18.0)。
標準ライブラリと pywin32 だけで動く。pywin32 は、使うときに初めて読み込む。
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import unicodedata
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterator

# Outlook の定数
OL_FOLDER_CALENDAR = 9
REREAD_WAIT_SEC = 1.0  # 保存・移動の直後に読み直せないとき、待つ秒数 (テストでは 0 にする)
OL_ITEM_APPOINTMENT = 1
OL_FORMAT_HTML = 2
OL_MEETING = 1
FOLDERS = {"inbox": 6, "sent": 5, "drafts": 16}
SORT_FIELDS = {"inbox": "[ReceivedTime]", "sent": "[SentOn]", "drafts": "[LastModificationTime]"}
TIME_ATTRS = {"inbox": "ReceivedTime", "sent": "SentOn", "drafts": "LastModificationTime"}
# キャッシュ (outlook_cache) に取り込むフォルダの種類: 受信トレイとその下、送信済みとその下、
# ほかのメールのフォルダ (メールボックスの直下に作ったフォルダ、PST のフォルダ。受信と送信が混ざる)
CACHE_SORT_FIELDS = {"inbox": "[ReceivedTime]", "sent": "[SentOn]", "other": "[ReceivedTime]"}
CACHE_TIME_ATTRS = {"inbox": "ReceivedTime", "sent": "SentOn", "other": "ReceivedTime"}

OL_FOLDER_DELETED = 3
OL_FOLDER_JUNK = 23
OL_CLASS_MAIL = 43  # MailItem.Class (olMail)
OL_SAVE_MSG_UNICODE = 9  # MailItem.SaveAs の形式 olMSGUnicode (日本語の件名・本文を落とさない)
OL_MAIL_ITEM = 0  # Folder.DefaultItemType がこれのものだけが、メールのフォルダ (予定表・連絡先などは除く)
# キャッシュに取り込まない既定のフォルダ: 削除済み、送信トレイ、下書き、競合、同期の問題、ローカルエラー、サーバーエラー、迷惑メール
CACHE_EXCLUDED_DEFAULTS = (3, 4, 16, 19, 20, 21, 22, 23)
ROOTS = ("inbox", "mailbox")  # inbox: 受信トレイの下、mailbox: メールボックス全体の直下
MOVE_LIMIT = 50  # 1 回で移動できる通数
_BAD_FOLDER_CHARS = re.compile(r'[\\/:*?"<>|]')

ALIAS_CACHE_LIMIT = 2000
DEFAULT_DATE_FORMATS = ("%Y/%m/%d %H:%M", "%m/%d/%Y %H:%M")


# ---------------------------------------------------------------------------
# 接続
# ---------------------------------------------------------------------------

def _import_win32com_client() -> Any:
    try:
        import win32com.client  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("Outlook 連携には Windows と pywin32 が必要です (pip install pywin32)") from exc
    return win32com.client


def gen_py_cache_dir() -> Path | None:
    temp = os.environ.get("TEMP")
    if not temp:
        return None
    return Path(temp) / "gen_py" / f"{sys.version_info.major}.{sys.version_info.minor}"


def clear_outlook_gen_py_cache() -> None:
    """型ライブラリのキャッシュの不整合を直すため、Outlook 分のキャッシュを消す。"""
    cache_dir = gen_py_cache_dir()
    if cache_dir is not None and cache_dir.exists():
        for folder in cache_dir.glob("*000000000046*"):  # Outlook 型ライブラリの GUID
            if folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
    for name in [name for name in sys.modules if name.startswith("win32com")]:
        sys.modules.pop(name, None)


def outlook_application() -> Any:
    """Outlook.Application に接続する。失敗したらキャッシュを消して再試行し、最後に Dispatch を試す。"""
    client = _import_win32com_client()
    try:
        return client.gencache.EnsureDispatch("Outlook.Application")
    except Exception:  # noqa: BLE001 - COM のエラー型は環境依存
        clear_outlook_gen_py_cache()
        client = _import_win32com_client()
    try:
        return client.gencache.EnsureDispatch("Outlook.Application")
    except Exception:  # noqa: BLE001
        pass
    try:
        return client.Dispatch("Outlook.Application")
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "Outlook に接続できません。クラシック版 Outlook がインストールされ、"
            "同じ Windows ユーザーで起動できる状態か確認してください。"
            "新しい Outlook だけの環境では使えません。"
        ) from exc


@contextmanager
def com_context() -> Iterator[None]:
    try:
        import pythoncom  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("Outlook 連携には Windows と pywin32 が必要です (pip install pywin32)") from exc
    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


@contextmanager
def open_client() -> Iterator["OutlookClient"]:
    with com_context():
        yield OutlookClient(outlook_application())


# ---------------------------------------------------------------------------
# 短い ID (EntryID は長いので、トークンを節約するために別名を使う)
# ---------------------------------------------------------------------------

def alias_cache_path() -> Path:
    override = os.environ.get("OPENCODE_OUTLOOK_CACHE")
    return Path(override) if override else Path(tempfile.gettempdir()) / "opencode-outlook-ids.json"


def make_alias(prefix: str, entry_id: str) -> str:
    return prefix + hashlib.sha1(entry_id.encode("utf-8")).hexdigest()[:6]


def _load_aliases() -> dict[str, str]:
    try:
        data = json.loads(alias_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_aliases(new: dict[str, str]) -> None:
    if not new:
        return
    cache = _load_aliases()
    for key in new:
        cache.pop(key, None)  # 新しいものを末尾へ
    cache.update(new)
    while len(cache) > ALIAS_CACHE_LIMIT:
        cache.pop(next(iter(cache)))
    path = alias_cache_path()
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass  # キャッシュに書けなくても、一覧の表示自体は成功させる


def known_alias(ref: str) -> str | None:
    """一時フォルダの対応表 (一覧で表示した ID) にある EntryID。無ければ None。"""
    return _load_aliases().get(ref.strip())


MAILCACHE_NAME = "outlook-mail-cache.sqlite3"
_SQLITE_SIDE_FILES = ("", "-wal", "-shm", "-journal")  # SQLite の本体と、書きかけの記録


CONFIG_NAME = "config.local.json"


def config_path() -> Path:
    """この PC の設定ファイル (スキルのフォルダの config.local.json。Git に入れない)。"""
    override = os.environ.get("OPENCODE_OUTLOOK_CONFIG")
    return Path(override) if override else Path(__file__).resolve().parents[1] / CONFIG_NAME


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """設定を読む。ファイルが無ければ既定 (取り込まないアカウントは無し)。壊れていれば ValueError (理由つき)。

    excluded_accounts: キャッシュに取り込まないアカウント。メールアドレス (SMTP) か、ストアの表示名 (大文字・小文字は区別しない)。
    """
    path = path or config_path()
    settings: dict[str, Any] = {"excluded_accounts": []}
    if not path.is_file():
        return settings
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"設定ファイル {path} を読めません ({exc})。JSON の書き方を確かめてください (見本は config.sample.json)") from exc
    if not isinstance(data, dict):
        raise ValueError(f"設定ファイル {path} は、{{ ... }} の形で書いてください (見本は config.sample.json)")
    accounts = data.get("excluded_accounts", [])
    if not isinstance(accounts, list) or not all(isinstance(a, str) for a in accounts):
        raise ValueError(f"設定ファイル {path} の excluded_accounts は、文字列の一覧で書いてください (例: [\"ka@example.co.jp\"])")
    settings["excluded_accounts"] = [a.strip() for a in accounts if a.strip()]
    return settings


def account_key(text: str) -> str:
    """アカウントの照合に使う形 (前後の空白を除き、大文字・小文字をそろえる)。"""
    return unicodedata.normalize("NFKC", text).strip().casefold()


def ai_db_dir() -> Path:
    """ハーネスの DB を全部置くフォルダ (1.16.0。%USERPROFILE%\\AI_DB)。"""
    base = os.environ.get("USERPROFILE")
    return (Path(base) if base else Path.home()) / "AI_DB"


def legacy_mailcache_path() -> Path:
    """1.15 までのキャッシュの場所 (%LOCALAPPDATA%\\opencode-harness)。"""
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".cache"
    return root / "opencode-harness" / MAILCACHE_NAME


def mailcache_path() -> Path:
    """メールのキャッシュ (SQLite) の場所。メールの本文が入るので、リポジトリや作業フォルダの外 (利用者のフォルダ) に置く。

    新しい場所 (AI_DB) に無く、以前の場所にあれば、初回に移す (同期をやり直さなくて済むように)。
    移せなかったとき (ほかの処理が開いているなど) は、以前の場所をそのまま使い、次の機会に移す。
    """
    override = os.environ.get("OPENCODE_OUTLOOK_MAILCACHE")
    if override:
        return Path(override)
    target = ai_db_dir() / MAILCACHE_NAME
    legacy = legacy_mailcache_path()
    if target.exists() or not legacy.is_file():
        return target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        for suffix in _SQLITE_SIDE_FILES:
            src = legacy.with_name(legacy.name + suffix)
            if src.exists():
                shutil.move(str(src), str(target.with_name(target.name + suffix)))
    except OSError:
        return legacy
    return target


def _lookup_mailcache_alias(ref: str) -> str | None:
    """一時フォルダの対応表に無いときは、メールのキャッシュ (SQLite) からも引く。

    短い ID は EntryID の先頭 6 桁なので、別のメールと重なることがある。重なったら、取り違えないよう引かない。
    """
    db_path = mailcache_path()
    if not db_path.is_file():
        return None
    try:
        db = sqlite3.connect(str(db_path))
        try:  # with sqlite3.connect() は閉じないので、明示して閉じる (開いたままだと、Windows でファイルを消せない)
            rows = db.execute("SELECT DISTINCT entry_id FROM mails WHERE alias = ? LIMIT 2", (ref,)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return None
    if len(rows) > 1:
        raise LookupError(f"ID '{ref}' に当たるメールが複数あります。cache-search を実行し直して、表示された ID を使ってください")
    return str(rows[0][0]) if rows and rows[0][0] else None


def resolve_id(ref: str) -> str:
    """短い ID (m1a2b3c など) を EntryID に直す。長い 16 進数は、EntryID としてそのまま使う。"""
    ref = ref.strip()
    cache = _load_aliases()
    if ref in cache:
        return cache[ref]
    if len(ref) >= 40 and re.fullmatch(r"[0-9A-Fa-f]+", ref):
        return ref  # 長い EntryID は、キャッシュを開かずにそのまま使う
    cached_entry = _lookup_mailcache_alias(ref)  # 引くのは速いので、一時フォルダの対応表には書き足さない
    if cached_entry:
        return cached_entry
    raise LookupError(f"ID '{ref}' が見つかりません。先に cache-search または mail-list を実行して、表示された ID を使ってください")


# ---------------------------------------------------------------------------
# フォルダのパスと、移動の記録
# ---------------------------------------------------------------------------

def split_folder_path(path: str) -> list[str]:
    """'案件A/2026' のようなパスを、フォルダ名の並びにする。'.' と空の指定は、起点そのもの。"""
    parts = [p.strip() for p in path.replace("\\", "/").split("/")]
    parts = [p for p in parts if p and p != "."]
    for name in parts:
        if name == ".." or _BAD_FOLDER_CHARS.search(name) or len(name) > 100:
            raise ValueError(f"フォルダ名 '{name}' は使えません (\\ / : * ? \" < > | と '..' は使えず、100 文字まで)")
    return parts


def folder_path(folder: Any) -> str:
    """フォルダの、メールボックスの直下からのパス (例: 受信トレイ/案件A)。"""
    names: list[str] = []
    current = folder
    for _ in range(20):
        name = getattr(current, "Name", None)
        if not name:
            break
        names.append(str(name))
        current = getattr(current, "Parent", None)
        if current is None:
            break
    if len(names) > 1:
        names.pop()  # いちばん上は、メールボックス自体の名前なので除く
    return "/".join(reversed(names))


def movelog_path() -> Path:
    """移動の記録の場所。元に戻すための記録なので、掃除で消えやすい一時フォルダではなく、利用者のフォルダに置く。

    以前の場所 (一時フォルダ) に記録が残っていて、新しい場所にまだ無ければ、写してから使う (以前の移動も戻せるように)。
    """
    override = os.environ.get("OPENCODE_OUTLOOK_MOVELOG")
    if override:
        return Path(override)
    legacy = Path(tempfile.gettempdir()) / "opencode-outlook-moves.jsonl"
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return legacy
    durable = Path(base) / "opencode-harness" / "outlook-moves.jsonl"
    try:
        durable.parent.mkdir(parents=True, exist_ok=True)
        if not durable.exists() and legacy.exists():
            durable.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        return legacy
    return durable


def read_movelog() -> list[dict[str, Any]]:
    try:
        lines = movelog_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def append_movelog(record: dict[str, Any]) -> None:
    record = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), **record}
    try:
        with movelog_path().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 記録に書けなくても、移動の結果は表示する (元に戻す機能だけが使えなくなる)


# ---------------------------------------------------------------------------
# 本文の変換
# ---------------------------------------------------------------------------

_BLOCK_TAGS = {"p", "div", "li", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
_IGNORED_TAGS = {"script", "style", "head", "title"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored = 0

    def _newline(self) -> None:
        if self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _IGNORED_TAGS:
            self._ignored += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag in _BLOCK_TAGS:
            self._newline()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _IGNORED_TAGS:
            self._ignored = max(0, self._ignored - 1)
        elif tag in _BLOCK_TAGS:
            self._newline()

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.parts.append(data.replace("\xa0", " "))


def html_to_text(body: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(body)
    extractor.close()
    lines = "".join(extractor.parts).split("\n")
    return "\n".join(line.strip() for line in lines).strip("\n")


def text_to_html(text: str) -> str:
    escaped = html.escape(text).replace("\r\n", "\n").replace("\n", "<br>")
    return f"<div>{escaped}</div><br>"


def insert_into_html_body(document: str, fragment: str) -> str:
    """HTML 文書の <body> の直後に断片を差し込む。<body> が無ければ、先頭に置く。"""
    match = re.search(r"<body[^>]*>", document, re.IGNORECASE)
    if match is None:
        return fragment + document
    return document[: match.end()] + fragment + document[match.end():]


_QUOTE_START = re.compile(
    r"^\s*(-{3,}\s*(Original Message|元のメッセージ|転送メッセージ)\s*-{3,}|_{10,}|On .+ wrote:|.+さんは書きました:?)\s*$",
    re.IGNORECASE,
)
_HEADER_FROM = re.compile(r"^\s*(差出人|From)\s*[:：]", re.IGNORECASE)
_HEADER_NEXT = re.compile(r"^\s*(送信日時|送信|Sent|Date)\s*[:：]", re.IGNORECASE)


def strip_quoted(text: str) -> str:
    """返信や転送で付く、引用された過去のやり取りを取り除く。最初の見つけた位置から後ろを切る。"""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        cut = bool(_QUOTE_START.match(line))
        if not cut and _HEADER_FROM.match(line) and index + 1 < len(lines):
            cut = bool(_HEADER_NEXT.match(lines[index + 1]))
        if not cut and line.lstrip().startswith(">") and index > 0:
            rest = lines[index:]
            cut = all((not item.strip()) or item.lstrip().startswith(">") for item in rest)
        if cut and "".join(lines[:index]).strip():
            return "\n".join(lines[:index]).rstrip()
    return text


# ---------------------------------------------------------------------------
# 値の変換
# ---------------------------------------------------------------------------

def naive(value: Any) -> datetime | None:
    """pywin32 の日時を、タイムゾーンの無い日時にする (時計の値はそのまま)。"""
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=None) if value.tzinfo is not None else value


def fmt_time(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def one_line(text: str, limit: int) -> str:
    collapsed = re.sub(r"\s+", " ", text or "").strip()
    return collapsed if len(collapsed) <= limit else collapsed[:limit] + "…"


def _count(collection: Any) -> int:
    try:
        return int(collection.Count)
    except Exception:  # noqa: BLE001
        return 0


def _attachment_names(item: Any) -> list[str]:
    """添付ファイル名を集める。読めないときは、読めた分 (無ければ空) を返す。
    件数が 0 なら一覧をたどらない (COM の Attachments を 1 通ずつたどると遅く、取り込みの 100 秒を食う)。"""
    names: list[str] = []
    try:
        attachments = item.Attachments
        if _count(attachments) == 0:
            return names
        for attachment in attachments:
            name = str(getattr(attachment, "FileName", "") or "")
            if name:
                names.append(name)
    except Exception:  # noqa: BLE001
        pass
    return names


def _flat(text: str) -> str:
    """比べるために、空白と改行をそろえる。"""
    return re.sub(r"\s+", " ", text or "").strip()


AUTO_LINK_RE = re.compile(r"\s*<(?:https?://|mailto:|file:)[^<>\s]*>")  # Outlook が URL・アドレスの後ろに足す「 <https://…>」


def _loose(text: str) -> str:
    """本文を比べるための形。Outlook が足す自動リンクの表記を外し、全角・半角をそろえ (NFKC)、空白をすべて除く。"""
    text = AUTO_LINK_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    text = text.replace("\u301c", "~").replace("\uff5e", "~").replace("\u2212", "-").replace("\u2015", "-").replace("\u2014", "-")
    return re.sub(r"\s+", "", text)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def date_formats() -> tuple[str, ...]:
    override = os.environ.get("OPENCODE_OUTLOOK_DATE_FORMAT")
    return (override,) if override else DEFAULT_DATE_FORMATS


# ---------------------------------------------------------------------------
# クライアント
# ---------------------------------------------------------------------------

class OutlookClient:
    """Outlook.Application (または同じ形の偽物) を受け取って、操作をまとめる。"""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.ns = app.GetNamespace("MAPI")

    def check(self) -> dict[str, Any]:
        info: dict[str, Any] = {"version": str(getattr(self.app, "Version", ""))}
        try:
            info["user"] = str(self.ns.CurrentUser.Name)
        except Exception:  # noqa: BLE001
            info["user"] = ""
        info["inbox_count"] = _count(self.ns.GetDefaultFolder(FOLDERS["inbox"]).Items)
        info["calendar_count"] = _count(self.ns.GetDefaultFolder(OL_FOLDER_CALENDAR).Items)
        return info

    # --- メール ---------------------------------------------------------

    def list_mail(
        self,
        folder: str = "inbox",
        since: datetime | None = None,
        until: datetime | None = None,
        sender: str | None = None,
        subject: str | None = None,
        unread_only: bool = False,
        limit: int = 20,
        preview_chars: int = 80,
        scan_limit: int = 500,
    ) -> dict[str, Any]:
        key = folder.lower()
        if key in FOLDERS:
            items = self.ns.GetDefaultFolder(FOLDERS[key]).Items
            sort_field, time_attr = SORT_FIELDS[key], TIME_ATTRS[key]
        else:  # 自分で作ったフォルダのパス (メールボックスの直下から。見つからなければ受信トレイの下から)
            items = self._find_folder(folder).Items
            sort_field, time_attr = "[ReceivedTime]", "ReceivedTime"
        items.Sort(sort_field, True)  # 新しい順

        rows: list[dict[str, Any]] = []
        new_aliases: dict[str, str] = {}
        scanned = errors = 0
        scan_limited = False
        for item in items:
            scanned += 1
            if scanned > scan_limit:
                scan_limited = True
                break
            try:  # 読めない 1 通 (保護されたメールなど) で、一覧を止めない
                when = naive(getattr(item, time_attr, None))
                if since and when and when < since:
                    break  # 新しい順なので、これより後ろは全部古い
                if until and when and when >= until:
                    continue
                if unread_only and not getattr(item, "Unread", False):
                    continue
                sender_name = str(getattr(item, "SenderName", "") or "")
                sender_addr = str(getattr(item, "SenderEmailAddress", "") or "")
                if sender and sender.lower() not in f"{sender_name} {sender_addr}".lower():
                    continue
                subject_text = str(getattr(item, "Subject", "") or "")
                if subject and subject.lower() not in subject_text.lower():
                    continue
                entry_id = str(getattr(item, "EntryID", "") or "")
                unread = bool(getattr(item, "Unread", False))
            except Exception:  # noqa: BLE001 - COM のエラーは型が多様
                errors += 1
                continue
            alias = make_alias("m", entry_id)
            new_aliases[alias] = entry_id
            try:
                preview = one_line(str(getattr(item, "Body", "") or ""), preview_chars) if preview_chars else ""
            except Exception:  # noqa: BLE001
                preview = ""
            rows.append(
                {
                    "id": alias,
                    "time": fmt_time(when),
                    "sender": sender_name,
                    "subject": subject_text,
                    "unread": unread,
                    "attachments": _count(getattr(item, "Attachments", None)),
                    "attachment_names": _attachment_names(item),
                    "preview": preview,
                }
            )
            if len(rows) >= limit:
                break
        remember_aliases(new_aliases)
        return {"items": rows, "scanned": scanned, "scan_limited": scan_limited, "errors": errors}

    def _find_folder(self, path: str) -> Any:
        """'案件A/2026' のようなパスのフォルダ。メールボックスの直下から探し、無ければ受信トレイの下から探す。"""
        parts = split_folder_path(path)
        if not parts:
            raise ValueError("フォルダは inbox、sent、drafts か、folder-list に出るパスを指定してください")
        mailbox = self._root_folder("mailbox")
        folder, missing = self._walk(mailbox, parts)
        if missing:
            inbox_folder, inbox_missing = self._walk(self._root_folder("inbox"), parts)
            if not inbox_missing:
                return inbox_folder
            raise self._not_found(folder, missing)
        return folder

    def get_mail(self, ref: str, strip_quotes: bool = False) -> dict[str, Any]:
        entry_id = resolve_id(ref)
        item = self.ns.GetItemFromID(entry_id)
        body = str(getattr(item, "Body", "") or "")
        if not body.strip():
            body = html_to_text(str(getattr(item, "HTMLBody", "") or ""))
        if strip_quotes:
            body = strip_quoted(body)
        return {
            "id": make_alias("m", entry_id),
            "subject": str(getattr(item, "Subject", "") or ""),
            "sender": str(getattr(item, "SenderName", "") or ""),
            "to": str(getattr(item, "To", "") or ""),
            "cc": str(getattr(item, "CC", "") or ""),
            "time": fmt_time(naive(getattr(item, "ReceivedTime", None) or getattr(item, "SentOn", None))),
            "attachment_names": _attachment_names(item),
            "body": body,
        }

    # --- キャッシュ用の読み取り (outlook_cache.sync が使う) -----------------

    def mail_folders(self, excluded_accounts: list[str] | tuple[str, ...] = ()) -> list[tuple[str, Any, str]]:
        """キャッシュに取り込むフォルダ (種類, フォルダ, 表示のパス)。

        メールボックスのメールのフォルダの全部 (受信トレイとその下、送信済みとその下、直下に作ったフォルダ) と、
        PST (個人用フォルダ) のメールのフォルダ。削除済み・迷惑メール・下書き・送信トレイ・同期の問題と、
        予定表・連絡先などのメール以外のフォルダは除く。時間切れに備えて、受信トレイ → 送信済み → ほか の順に並べる。
        excluded_accounts (メールアドレスかストアの表示名) に当たるストアは取り込まない。そのフォルダの ID は
        self.excluded_stores に [(表示名, {フォルダの ID})] で残す (前に取り込んだ分を、検索から隠すのに使う)。
        どのストアにも当たらなかった設定の名前は self.excluded_unmatched に残す (書き間違いに気付けるように)。
        """
        wanted = {account_key(a) for a in excluded_accounts if account_key(a)}
        self.excluded_stores: list[tuple[str, set[str]]] = []
        found: list[tuple[str, Any, str]] = []
        seen: set[str] = set()

        def visit(kind: str, folder: Any, excluded: set[str], prefix: str, level: int) -> None:
            folder_id = str(getattr(folder, "EntryID", "") or "")
            if folder_id in excluded or folder_id in seen or level > 12:
                return
            seen.add(folder_id)
            if _int(getattr(folder, "DefaultItemType", OL_MAIL_ITEM)) != OL_MAIL_ITEM:
                return  # 予定表・連絡先・タスクなど (その下も、メールのフォルダではない)
            path = folder_path(folder) or str(getattr(folder, "Name", ""))
            found.append((kind, folder, f"{prefix}{path}"))
            try:
                children = list(folder.Folders)
            except Exception:  # noqa: BLE001 - 開けないフォルダの下は飛ばす
                return
            for child in children:
                visit(kind, child, excluded, prefix, level + 1)

        excluded = self._default_ids(self.ns.GetDefaultFolder, CACHE_EXCLUDED_DEFAULTS)
        inbox = self.ns.GetDefaultFolder(FOLDERS["inbox"])
        sent = self.ns.GetDefaultFolder(FOLDERS["sent"])
        root = getattr(inbox, "Parent", None)
        default_store = getattr(self.ns, "DefaultStore", None)
        default_keys = self._store_keys(default_store, root) | ({account_key(a) for a in self.own_addresses()} if wanted else set())
        if wanted & default_keys:
            self._note_excluded(default_store, root)
        else:
            visit("inbox", inbox, excluded, "", 0)
            visit("sent", sent, excluded, "", 0)
            if root is not None and getattr(root, "Folders", None) is not None:
                for child in list(root.Folders):
                    visit("other", child, excluded, "", 1)
        for store in self._pst_stores():
            try:
                pst_root = store.GetRootFolder()
                if wanted & self._store_keys(store, pst_root):
                    self._note_excluded(store, pst_root)
                    continue
                pst_excluded = self._default_ids(store.GetDefaultFolder, CACHE_EXCLUDED_DEFAULTS)
                prefix = f"{getattr(store, 'DisplayName', '') or getattr(pst_root, 'Name', 'PST')}/"
                for child in list(pst_root.Folders):
                    visit("other", child, pst_excluded, prefix, 1)
            except Exception:  # noqa: BLE001 - 開けない PST (別の PC の場所など) は飛ばす
                continue
        if wanted:
            known = set(default_keys)
            try:
                stores = list(self.ns.Stores)
            except Exception:  # noqa: BLE001
                stores = []
            for store in stores:  # 取り込みの対象の外のストア (2 つ目の Exchange のアカウントなど) も、照合には使う
                try:
                    known |= self._store_keys(store, store.GetRootFolder())
                except Exception:  # noqa: BLE001
                    continue
            self.excluded_unmatched = [a for a in excluded_accounts if account_key(a) and account_key(a) not in known]
        else:
            self.excluded_unmatched = []
        return found

    def _store_keys(self, store: Any, root: Any = None) -> set[str]:
        """ストアを指す名前 (照合の形): ストアの表示名、一番上のフォルダの名前、そこに届くアカウントのアドレスと名前。"""
        keys: set[str] = set()
        for owner, attr in ((store, "DisplayName"), (root, "Name")):
            try:
                keys.add(account_key(str(getattr(owner, attr, "") or "")))
            except Exception:  # noqa: BLE001
                pass
        store_id = str(getattr(store, "StoreID", "") or "") if store is not None else ""
        try:
            accounts = list(getattr(self.ns, "Accounts", None) or [])
        except Exception:  # noqa: BLE001 - アカウントの一覧を読めない環境もある
            accounts = []
        for account in accounts:
            try:
                delivery = getattr(account, "DeliveryStore", None)
                if store_id and str(getattr(delivery, "StoreID", "") or "") == store_id:
                    for attr in ("SmtpAddress", "DisplayName", "UserName"):
                        keys.add(account_key(str(getattr(account, attr, "") or "")))
            except Exception:  # noqa: BLE001
                continue
        keys.discard("")
        return keys

    def _note_excluded(self, store: Any, root: Any) -> None:
        """取り込まないストアの、フォルダの ID の全部を覚える (読むのはフォルダの一覧だけ。メールは読まない)。"""
        ids: set[str] = set()

        def walk(folder: Any, level: int) -> None:
            folder_id = str(getattr(folder, "EntryID", "") or "")
            if not folder_id or folder_id in ids or level > 12:
                return
            ids.add(folder_id)
            try:
                children = list(folder.Folders)
            except Exception:  # noqa: BLE001
                return
            for child in children:
                walk(child, level + 1)

        if root is not None:
            walk(root, 0)
        label = str(getattr(store, "DisplayName", "") or "") or str(getattr(root, "Name", "") or "")
        self.excluded_stores.append((label, ids))

    def _pst_stores(self) -> list[Any]:
        """プロファイルに追加された PST (個人用フォルダ)。共有メールボックスやオンライン アーカイブは含めない。"""
        stores: list[Any] = []
        try:
            for store in self.ns.Stores:
                if str(getattr(store, "FilePath", "") or "").lower().endswith(".pst"):
                    stores.append(store)
        except Exception:  # noqa: BLE001
            pass
        return stores

    @staticmethod
    def _default_ids(getter: Any, folder_ids: tuple[int, ...]) -> set[str]:
        ids: set[str] = set()
        for folder_id in folder_ids:
            try:
                ids.add(str(getter(folder_id).EntryID))
            except Exception:  # noqa: BLE001 - 環境に無い既定のフォルダもある
                pass
        return ids

    def own_addresses(self) -> set[str]:
        """自分のアドレス (Exchange の形と SMTP の形)。ほかのフォルダのメールが、自分の送ったものかを見分けるのに使う。"""
        if getattr(self, "_own", None) is None:
            own: set[str] = set()
            try:
                user = self.ns.CurrentUser
                own.add(str(getattr(user, "Address", "") or "").lower())
                exchange_user = user.AddressEntry.GetExchangeUser()
                if exchange_user is not None:
                    own.add(str(getattr(exchange_user, "PrimarySmtpAddress", "") or "").lower())
            except Exception:  # noqa: BLE001
                pass
            own.discard("")
            self._own = own
        return self._own

    @staticmethod
    def mail_record(item: Any, when: datetime) -> dict[str, Any]:
        """1 通を、キャッシュに入れる形で読む。添付ファイルは、件数と名前だけ (中身は読まない)。"""
        body = str(getattr(item, "Body", "") or "")
        if not body.strip():
            body = html_to_text(str(getattr(item, "HTMLBody", "") or ""))
        return {
            "entry_id": str(getattr(item, "EntryID", "") or ""),
            "time": when,
            "sender": str(getattr(item, "SenderName", "") or ""),
            "sender_addr": str(getattr(item, "SenderEmailAddress", "") or ""),
            "to": str(getattr(item, "To", "") or ""),
            "cc": str(getattr(item, "CC", "") or ""),
            "subject": str(getattr(item, "Subject", "") or ""),
            "attachments": _count(getattr(item, "Attachments", None)),
            "attachment_names": _attachment_names(item),
            "body": body,
        }

    def save_mail(self, ref: str, target: Path) -> dict[str, Any]:
        """メールを 1 通、Outlook の .msg (Unicode) としてファイルに保存する。メールそのものは変えない (移動・既読にしない)。"""
        entry_id = resolve_id(ref)
        item = self.ns.GetItemFromID(entry_id)
        item_class = _int(getattr(item, "Class", OL_CLASS_MAIL), OL_CLASS_MAIL)
        if item_class != OL_CLASS_MAIL:
            raise ValueError(f"'{ref}' はメールではありません (Outlook のアイテムの種類 {item_class})。メールの ID を指定してください")
        unread_before = getattr(item, "UnRead", None)
        names = _attachment_names(item)
        item.SaveAs(str(target), OL_SAVE_MSG_UNICODE)
        return {
            "id": make_alias("m", entry_id),
            "subject": str(getattr(item, "Subject", "") or ""),
            "sender": str(getattr(item, "SenderName", "") or ""),
            "time": fmt_time(naive(getattr(item, "ReceivedTime", None) or getattr(item, "SentOn", None))),
            "attachment_names": names,
            "unread_changed": unread_before is not None and getattr(item, "UnRead", None) != unread_before,
        }

    def create_reply_draft(self, ref: str, body: str, reply_all: bool = False) -> dict[str, Any]:
        """返信を作って、下書きに保存する。送信はしない。"""
        entry_id = resolve_id(ref)
        original = self.ns.GetItemFromID(entry_id)
        reply = original.ReplyAll() if reply_all else original.Reply()
        if getattr(reply, "BodyFormat", 1) == OL_FORMAT_HTML:
            reply.HTMLBody = insert_into_html_body(str(reply.HTMLBody or ""), text_to_html(body))
        else:
            reply.Body = body + "\r\n\r\n" + str(reply.Body or "")
        reply.Save()
        draft_id = str(getattr(reply, "EntryID", "") or "")
        remember_aliases({make_alias("d", draft_id): draft_id} if draft_id else {})
        return {
            "id": make_alias("d", draft_id) if draft_id else "",
            "entry_id": draft_id,
            "to": str(getattr(reply, "To", "") or ""),
            "cc": str(getattr(reply, "CC", "") or ""),
            "subject": str(getattr(reply, "Subject", "") or ""),
        }

    # --- 検査 (書き込んだ後に、Outlook から読み直して確かめる) -----------------

    def same_entry(self, a: Any, b: Any) -> bool:
        """2 つの EntryID が、同じものを指すか。同じものでも文字列が違うことがあるので、Outlook の CompareEntryIDs で比べる。"""
        a, b = str(a or ""), str(b or "")
        if not a or not b:
            return False
        if a.upper() == b.upper():
            return True
        try:
            return bool(self.ns.CompareEntryIDs(a, b))
        except Exception:  # noqa: BLE001
            return False

    def reread(self, entry_id: str) -> Any:
        """保存・移動した直後の項目を読み直す。Exchange との同期の途中で見つからないことがあるので、少し待って 3 回まで試す。"""
        last: Exception | None = None
        for attempt in range(3):
            try:
                return self.ns.GetItemFromID(entry_id)
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < 2:
                    time.sleep(REREAD_WAIT_SEC)
        raise RuntimeError(str(last))

    def verify_draft(self, entry_id: str, body: str) -> list[str]:
        """下書きが、下書きフォルダに、送られずに、書いた本文つきで残っているか。問題の一覧を返す (空なら OK)。"""
        if not entry_id:
            return ["保存した下書きの ID がありません (保存されていない可能性)"]
        try:
            item = self.reread(entry_id)
        except Exception as exc:  # noqa: BLE001
            return [f"保存した下書きを、Outlook から読み直せません ({exc})"]
        problems = []
        drafts_id = str(self.ns.GetDefaultFolder(FOLDERS["drafts"]).EntryID)
        if not self.same_entry(getattr(getattr(item, "Parent", None), "EntryID", ""), drafts_id):
            problems.append(f"下書きフォルダにありません (いまの場所: {folder_path(getattr(item, 'Parent', None)) or '不明'})")
        if bool(getattr(item, "Sent", False)):
            problems.append("送信済みになっています")
        if not str(getattr(item, "To", "") or "").strip():
            problems.append("宛先が空です")
        saved = _loose(str(getattr(item, "Body", "") or "")) + "\n" + _loose(html_to_text(str(getattr(item, "HTMLBody", "") or "")))
        lines = [line for line in body.splitlines() if _loose(line)]
        missing = [line for line in lines if _loose(line) not in saved]
        if missing:
            problems.append(f"書いた本文の {len(missing)} 行が、下書きに見当たりません (最初: {missing[0].strip()[:40]})")
        return problems

    def verify_event(self, entry_id: str, subject: str, start: datetime, duration_min: int, location: str, all_day: bool, attendees: list[str]) -> list[str]:
        """予定が、予定表に、指定どおりの件名・日時・長さ・場所・出席者で保存されているか。"""
        if not entry_id:
            return ["保存した予定の ID がありません (保存されていない可能性)"]
        try:
            item = self.reread(entry_id)
        except Exception as exc:  # noqa: BLE001
            return [f"保存した予定を、Outlook から読み直せません ({exc})"]
        problems = []
        calendar_id = str(self.ns.GetDefaultFolder(OL_FOLDER_CALENDAR).EntryID)
        if not self.same_entry(getattr(getattr(item, "Parent", None), "EntryID", ""), calendar_id):
            problems.append("予定表にありません")
        if _flat(str(getattr(item, "Subject", "") or "")) != _flat(subject):
            problems.append(f"件名が違います ({getattr(item, 'Subject', '')})")
        saved_start = naive(getattr(item, "Start", None))
        if saved_start is None or saved_start.replace(second=0, microsecond=0) != start.replace(second=0, microsecond=0):
            problems.append(f"開始が違います ({fmt_time(saved_start) or '読めない'} / 指定 {fmt_time(start)})")
        if all_day:
            if not bool(getattr(item, "AllDayEvent", False)):
                problems.append("終日の予定になっていません")
        elif _int(getattr(item, "Duration", -1), -1) != duration_min:
            problems.append(f"長さが違います ({getattr(item, 'Duration', '?')} 分 / 指定 {duration_min} 分)")
        if _flat(str(getattr(item, "Location", "") or "")) != _flat(location):
            problems.append(f"場所が違います ({getattr(item, 'Location', '')})")
        recipients = _count(getattr(item, "Recipients", None))
        if attendees and recipients < len(attendees):
            problems.append(f"出席者が足りません ({recipients} 人 / 指定 {len(attendees)} 人)")
        return problems

    def verify_folder(self, path: str, root: str = "inbox") -> list[str]:
        folder, missing = self._walk(self._root_folder(root), split_folder_path(path))
        return [f"フォルダ '{'/'.join(missing)}' が、作った後も見つかりません"] if missing else []

    def verify_moves(self, rows: list[dict[str, Any]]) -> list[str]:
        """移動した (戻した) メールが、移動先のフォルダにあるか。新しい ID で読み直して確かめる。"""
        problems = []
        for row in rows:
            if not row.get("new_entry"):
                continue
            try:
                item = self.reread(row["new_entry"])
                where = str(getattr(getattr(item, "Parent", None), "EntryID", ""))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{row.get('new_id', '?')}: 移動の後のメールを読み直せません ({exc})")
                continue
            if not self.same_entry(where, row.get("target_entry")):
                problems.append(f"{row.get('new_id', '?')}: 移動先 '{row.get('to_path', '')}' にありません")
        return problems

    # --- 予定 -----------------------------------------------------------

    def list_events(self, since: datetime, until: datetime, limit: int = 50) -> dict[str, Any]:
        items = self.ns.GetDefaultFolder(OL_FOLDER_CALENDAR).Items
        items.IncludeRecurrences = True
        items.Sort("[Start]")
        restricted = None
        last_error: Exception | None = None
        for fmt in date_formats():
            condition = f"[Start] <= '{until.strftime(fmt)}' AND [End] >= '{since.strftime(fmt)}'"
            try:
                restricted = items.Restrict(condition)
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
        if restricted is None:
            raise RuntimeError(
                "予定の絞り込みに失敗しました。環境変数 OPENCODE_OUTLOOK_DATE_FORMAT に、"
                "Outlook が受け付ける日時の形式 (例: %Y/%m/%d %H:%M) を設定してください"
            ) from last_error

        rows: list[dict[str, Any]] = []
        for item in restricted:
            start = naive(getattr(item, "Start", None))
            end = naive(getattr(item, "End", None))
            if start and start >= until:
                break  # 開始順に並んでいる。繰り返しの予定は、終わりが無いこともあるので、ここで止める
            if end and end <= since:
                continue
            rows.append(
                {
                    "start": fmt_time(start),
                    "end": fmt_time(end),
                    "subject": str(getattr(item, "Subject", "") or ""),
                    "location": str(getattr(item, "Location", "") or ""),
                    "all_day": bool(getattr(item, "AllDayEvent", False)),
                    "recurring": bool(getattr(item, "IsRecurring", False)),
                    "organizer": str(getattr(item, "Organizer", "") or ""),
                    "attendees": one_line(str(getattr(item, "RequiredAttendees", "") or ""), 80),
                }
            )
            if len(rows) >= limit:
                break
        return {"items": rows}

    def create_event(
        self,
        subject: str,
        start: datetime,
        duration_min: int = 60,
        location: str = "",
        body: str = "",
        attendees: list[str] | None = None,
        reminder_min: int | None = 15,
        all_day: bool = False,
        busy_status: int = 2,
    ) -> dict[str, Any]:
        """予定を作って保存する。出席者を付けても、招待は送らない。"""
        appointment = self.app.CreateItem(OL_ITEM_APPOINTMENT)
        appointment.Subject = subject
        appointment.Start = start.strftime("%Y/%m/%d %H:%M:%S")
        if all_day:
            appointment.AllDayEvent = True
        else:
            appointment.Duration = duration_min
        appointment.Location = location
        if body:
            appointment.Body = body
        if reminder_min is not None:
            appointment.ReminderSet = True
            appointment.ReminderMinutesBeforeStart = reminder_min
        appointment.BusyStatus = busy_status
        if attendees:
            appointment.MeetingStatus = OL_MEETING
            for address in attendees:
                appointment.Recipients.Add(address)
            appointment.Recipients.ResolveAll()
        appointment.Save()
        return {"subject": subject, "start": fmt_time(start), "attendees": list(attendees or []), "entry_id": str(getattr(appointment, "EntryID", "") or "")}

    # --- フォルダと整理 ---------------------------------------------------

    def _root_folder(self, root: str) -> Any:
        if root not in ROOTS:
            raise ValueError(f"起点は {', '.join(ROOTS)} のどちらかを指定してください")
        inbox = self.ns.GetDefaultFolder(FOLDERS["inbox"])
        return inbox if root == "inbox" else inbox.Parent

    def _forbidden_ids(self) -> set[str]:
        ids: set[str] = set()
        for folder_id in (OL_FOLDER_DELETED, OL_FOLDER_JUNK):
            try:
                ids.add(str(self.ns.GetDefaultFolder(folder_id).EntryID))
            except Exception:  # noqa: BLE001 - 迷惑メールのフォルダが無い環境もある
                pass
        return ids

    def _under_forbidden(self, folder: Any) -> bool:
        """削除済みアイテム、迷惑メール、またはその下のフォルダか。"""
        forbidden = self._forbidden_ids()
        current = folder
        for _ in range(20):
            if current is None:
                break
            if str(getattr(current, "EntryID", "")) in forbidden:
                return True
            current = getattr(current, "Parent", None)
        return False

    @staticmethod
    def _child(folder: Any, name: str) -> Any | None:
        wanted = name.casefold()
        for child in folder.Folders:
            if str(getattr(child, "Name", "")).casefold() == wanted:
                return child
        return None

    def _walk(self, start: Any, parts: list[str]) -> tuple[Any, list[str]]:
        """パスをたどり、存在する一番深いフォルダと、存在しない残りの名前を返す。"""
        if parts and parts[0].casefold() == str(getattr(start, "Name", "")).casefold():
            parts = parts[1:]  # 先頭に起点の名前 (受信トレイ) が付いていても受け付ける
        folder = start
        for index, name in enumerate(parts):
            child = self._child(folder, name)
            if child is None:
                return folder, parts[index:]
            folder = child
        return folder, []

    def _not_found(self, folder: Any, missing: list[str]) -> ValueError:
        siblings = [str(getattr(c, "Name", "")) for c in folder.Folders][:10]
        where = folder_path(folder) or str(getattr(folder, "Name", ""))
        hint = f" '{where}' の下にあるフォルダ: {', '.join(siblings)}" if siblings else f" '{where}' の下にフォルダはありません"
        return ValueError(f"フォルダ '{missing[0]}' が見つかりません。{hint}")

    def list_folders(self, root: str = "inbox", depth: int = 2) -> dict[str, Any]:
        start = self._root_folder(root)
        forbidden = self._forbidden_ids()
        rows: list[dict[str, Any]] = []

        def visit(folder: Any, relative: str, level: int) -> None:
            try:
                unread = int(getattr(folder, "UnReadItemCount", 0) or 0)
            except (TypeError, ValueError):
                unread = 0
            rows.append({"path": relative or ".", "name": str(getattr(folder, "Name", "")), "count": _count(getattr(folder, "Items", None)), "unread": unread})
            if level >= depth:
                return
            for child in folder.Folders:
                if str(getattr(child, "EntryID", "")) in forbidden:
                    continue  # 削除済みアイテム・迷惑メールは、整理の対象にしない
                name = str(getattr(child, "Name", ""))
                visit(child, f"{relative}/{name}" if relative else name, level + 1)

        visit(start, "", 0)
        return {"root": root, "rows": rows}

    def create_folder(self, path: str, root: str = "inbox", dry_run: bool = False) -> dict[str, Any]:
        """フォルダを作る (途中のフォルダも作る)。すでにあれば、何もしない。"""
        parts = split_folder_path(path)
        if not parts:
            raise ValueError("作るフォルダの名前を指定してください")
        start = self._root_folder(root)
        folder, missing = self._walk(start, parts)
        if self._under_forbidden(folder):
            raise ValueError("削除済みアイテムと迷惑メールの下には、フォルダを作れません")
        base = folder_path(folder)
        for name in missing:
            if not dry_run:
                folder = folder.Folders.Add(name)
        full = "/".join([p for p in [base] + missing if p])
        return {"path": full, "created": missing}

    def move_mails(self, refs: list[str], path: str, root: str = "inbox", create_missing: bool = False, dry_run: bool = False) -> dict[str, Any]:
        """メールを別のフォルダへ移動する。削除済みアイテム・迷惑メールへは移動しない。記録を残す。"""
        if not refs:
            raise ValueError("移動するメールの ID を指定してください")
        if len(refs) > MOVE_LIMIT:
            raise ValueError(f"一度に移動できるのは {MOVE_LIMIT} 通までです (指定: {len(refs)} 通)")
        start = self._root_folder(root)
        target, missing = self._walk(start, split_folder_path(path))
        if self._under_forbidden(target):
            raise ValueError("削除済みアイテムと迷惑メールへは移動できません")
        if missing and not create_missing:
            raise self._not_found(target, missing)
        to_path = "/".join([p for p in [folder_path(target)] + missing if p])
        if missing and not dry_run:
            for name in missing:
                target = target.Folders.Add(name)

        rows: list[dict[str, Any]] = []
        for ref in refs:
            row: dict[str, Any] = {"ref": ref, "to_path": to_path}
            try:
                item = self.ns.GetItemFromID(resolve_id(ref))
                source = item.Parent
                row["subject"] = str(getattr(item, "Subject", "") or "")
                row["from_path"] = folder_path(source)
                if not missing and str(getattr(source, "EntryID", "")) == str(getattr(target, "EntryID", "")):
                    row["status"] = "対象外 (すでにそのフォルダにあります)"
                elif dry_run:
                    row["status"] = "移動予定"
                else:
                    moved = item.Move(target)
                    new_entry = str(moved.EntryID)
                    new_alias = make_alias("m", new_entry)
                    remember_aliases({new_alias: new_entry})
                    append_movelog(
                        {
                            "action": "move", "new_alias": new_alias, "new_id": new_entry, "subject": row["subject"],
                            "from_path": row["from_path"], "from_entry": str(getattr(source, "EntryID", "")), "to_path": to_path,
                        }
                    )
                    row["status"] = "移動しました"
                    row["new_id"] = new_alias
                    row["new_entry"] = new_entry
                    row["target_entry"] = str(getattr(target, "EntryID", ""))
            except Exception as exc:  # noqa: BLE001 - 1 通の失敗で、ほかを止めない
                row["status"] = "失敗"
                row["error"] = str(exc)
            rows.append(row)
        return {"to_path": to_path, "created": missing, "rows": rows}

    def undo_moves(self, refs: list[str] | None = None, last: int | None = None, dry_run: bool = False) -> dict[str, Any]:
        """記録をもとに、移動したメールを元のフォルダへ戻す。"""
        records = read_movelog()
        undone = {r.get("undo_of") for r in records if r.get("action") == "undo"}
        candidates = [r for r in records if r.get("action") == "move" and r.get("new_alias") not in undone]
        selected: list[dict[str, Any] | str] = []
        if refs:
            by_alias = {r["new_alias"]: r for r in candidates}
            selected = [by_alias.get(ref, ref) for ref in refs]
        elif last:
            selected = list(reversed(candidates))[:last]
        else:
            raise ValueError("元に戻すメールの ID か、--last 件数 を指定してください")

        rows: list[dict[str, Any]] = []
        for record in selected:
            if isinstance(record, str):
                rows.append({"ref": record, "status": "失敗", "error": "移動の記録がありません (すでに戻したか、このPCで移動していません)"})
                continue
            row: dict[str, Any] = {"ref": record["new_alias"], "subject": record.get("subject", ""), "from_path": record.get("to_path", ""), "to_path": record.get("from_path", "")}
            try:
                if dry_run:
                    row["status"] = "戻す予定"
                else:
                    item = self.ns.GetItemFromID(record["new_id"])
                    destination = self.ns.GetFolderFromID(record["from_entry"])
                    moved = item.Move(destination)
                    new_entry = str(moved.EntryID)
                    new_alias = make_alias("m", new_entry)
                    remember_aliases({new_alias: new_entry})
                    append_movelog({"action": "undo", "undo_of": record["new_alias"], "new_alias": new_alias, "subject": row["subject"]})
                    row["status"] = "元に戻しました"
                    row["new_id"] = new_alias
                    row["new_entry"] = new_entry
                    row["target_entry"] = str(getattr(destination, "EntryID", ""))
            except Exception as exc:  # noqa: BLE001
                row["status"] = "失敗"
                row["error"] = str(exc)
            rows.append(row)
        return {"rows": rows}

    def move_log(self, limit: int = 20) -> dict[str, Any]:
        records = read_movelog()
        undone = {r.get("undo_of") for r in records if r.get("action") == "undo"}
        moves = [r for r in records if r.get("action") == "move"]
        rows = [{**r, "undone": r.get("new_alias") in undone} for r in reversed(moves)][:limit]
        return {"rows": rows}
