"""作業フォルダの外のファイルを、作業フォルダに写して読む (スキル local-copy から呼ぶ)。標準ライブラリだけで書く。

会社の OpenCode の設定 (権限) では、作業フォルダの外 (ネットワークドライブなど) を読めない。設定は変えず、
このスクリプトで作業フォルダの .handoff/local-copy/<名前>/ に写し、写しを読む・探す。

- copy:  ファイル・フォルダを写す。元は読むだけで変えない。写しの横の _sources.json に元の場所を控える。
         認証情報らしい名前 (.env、*.pem、*.key など)・Office の一時ファイル (~$*)・.git は写さない。
         件数 (--max-files) か大きさ (--max-mb) を超えるときは、何も写さずに止める。
         同じ名前の写しのフォルダがあれば上書きせず、_2、_3 … にする。
         使用中・権限が無いなどで写せないファイルは飛ばし、残りを写してから知らせる (終了コード 4)。
- where: 写しのパスから、元の場所を出す (答えでは元の場所を示すため)。
- list:  写しのフォルダの一覧と、元の場所。
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

COPY_ROOT = Path(".handoff") / "local-copy"
SOURCES = "_sources.json"
DEFAULT_MAX_FILES = 500
DEFAULT_MAX_MB = 300
SECRET_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa*", "id_ed25519*", "*.kdbx", "credentials*", "secrets*")
SKIP_PATTERNS = ("~$*", "*.tmp", "Thumbs.db", "desktop.ini")
SKIP_DIRS = (".git", ".svn", "__pycache__", "node_modules", ".venv")


class CliError(Exception):
    pass


def is_secret(name: str) -> bool:
    lower = name.lower()
    return any(fnmatch.fnmatch(lower, p) for p in SECRET_PATTERNS)


def skipped(name: str, is_dir: bool) -> bool:
    if is_dir:
        return name in SKIP_DIRS
    return is_secret(name) or any(fnmatch.fnmatch(name, p) for p in SKIP_PATTERNS)


def plan(sources: list[Path]) -> tuple[list[tuple[Path, Path]], int]:
    """写すもの (元, 写しの中の相対パス) と、写さなかった数。"""
    files: list[tuple[Path, Path]] = []
    skip = 0
    used: set[str] = set()

    def unique(rel: Path) -> Path:
        candidate, n = rel, 2
        while str(candidate).lower() in used:
            candidate = rel.with_name(f"{rel.stem} ({n}){rel.suffix}")
            n += 1
        used.add(str(candidate).lower())
        return candidate

    for src in sources:
        if src.is_file():
            if is_secret(src.name):
                raise CliError(f"認証情報らしい名前のファイルは写しません: {src}")
            files.append((src, unique(Path(src.name))))
            continue
        top = unique(Path(src.name or "root"))
        stack = [src]
        while stack:
            folder = stack.pop()
            try:
                entries = sorted(folder.iterdir(), key=lambda p: p.name)
            except OSError as exc:
                raise CliError(f"フォルダを読めません: {folder}({exc})") from exc
            for entry in entries:
                if skipped(entry.name, entry.is_dir()):
                    skip += 1
                elif entry.is_dir():
                    stack.append(entry)
                elif entry.is_file():
                    files.append((entry, top / entry.relative_to(src)))
    return files, skip


def target_folder(name: str | None) -> Path:
    base = Path.cwd() / COPY_ROOT
    label = name or datetime.now().strftime("%Y%m%d-%H%M%S")
    if not label or any(c in label for c in '\\/:*?"<>|') or label in (".", ".."):
        raise CliError(f"--name に使えない文字があります: {label}(区切りや .. は使えない)")
    folder, n = base / label, 2
    while folder.exists():
        folder = base / f"{label}_{n}"
        n += 1
    return folder


def cmd_copy(args: argparse.Namespace) -> int:
    sources = []
    for text in args.paths:
        src = Path(text).expanduser()
        if not src.exists():
            raise CliError(f"見つかりません: {text}(パスの綴り・ドライブの接続を確かめる)")
        sources.append(Path(os.path.abspath(src)))  # resolve() はしない (割り当てたドライブの Z: が UNC のパスに変わり、利用者の知る場所と違ってしまう)
    files, skip = plan(sources)
    if not files:
        raise CliError("写すファイルがありません(除外したもの: " + str(skip) + ")")
    if len(files) > args.max_files:
        raise CliError(f"ファイルが {len(files)} 個あり、上限 {args.max_files} 個を超えます。フォルダを絞るか、--max-files で上限を上げる(何も写していません)")
    total = sum(src.stat().st_size for src, _ in files)
    if total > args.max_mb * 1_000_000:
        raise CliError(f"合計 {total / 1_000_000:.1f} MB で、上限 {args.max_mb} MB を超えます。絞るか、--max-mb で上限を上げる(何も写していません)")
    folder = target_folder(args.name)
    records = []
    failed: list[tuple[Path, str]] = []
    for src, rel in files:
        dest = folder / rel
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)  # 元は読むだけ。更新日時も写す
            info = src.stat()
        except OSError as exc:  # 使用中、権限が無い、パスが長すぎる、など
            failed.append((src, exc.strerror or str(exc)))
            dest.unlink(missing_ok=True)  # 途中まで写したもの
            continue
        records.append({"copy": rel.as_posix(), "source": str(src), "size": info.st_size,
                        "modified": datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M")})
    if not records:
        shutil.rmtree(folder, ignore_errors=True)  # いま作った、空のフォルダだけ
        raise CliError(f"1 つも写せませんでした: {failed[0][0]}({failed[0][1]})。ほかのアプリで開いていないか、権限があるかを人に確かめてもらう")
    data = {"copied_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "sources": [str(s) for s in sources], "files": records}
    (folder / SOURCES).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    shown = folder.relative_to(Path.cwd())
    copied = sum(rec["size"] for rec in records)
    print(f"写しました: {shown}({len(records)} 個、{copied / 1_000_000:.1f} MB。対象外で写さなかった: {skip})")
    for rec in records[:30]:
        print(f"  {shown / rec['copy']}  ← {rec['source']}")
    if len(records) > 30:
        print(f"  …ほか {len(records) - 30} 個(全部は {shown / SOURCES})")
    print("写しを読む・探すのは自由。答えには元の場所を書く(写しのパスから元の場所は: where <写しのパス>)")
    if failed:
        print(f"写せなかったもの: {len(failed)} 個(このことを報告に書く。使用中なら、閉じてもらってからもう一度 copy)")
        for src, reason in failed[:10]:
            print(f"  {src}({reason})")
        if len(failed) > 10:
            print(f"  …ほか {len(failed) - 10} 個")
        return 4
    return 0


def load_all() -> list[tuple[Path, dict]]:
    base = Path.cwd() / COPY_ROOT
    found = []
    if base.is_dir():
        for folder in sorted(base.iterdir()):
            meta = folder / SOURCES
            if meta.is_file():
                found.append((folder, json.loads(meta.read_text(encoding="utf-8"))))
    return found


def cmd_where(args: argparse.Namespace) -> int:
    target = (Path.cwd() / args.copy).resolve()
    for folder, data in load_all():
        for rec in data.get("files", []):
            if (folder / rec["copy"]).resolve() == target:
                print(rec["source"])
                return 0
    raise CliError(f"写しの記録にありません: {args.copy}(.handoff/local-copy/ の中のファイルを指定する)")


def cmd_list(args: argparse.Namespace) -> int:
    entries = load_all()
    if not entries:
        print("写しはありません")
        return 0
    for folder, data in entries:
        print(f"{folder.relative_to(Path.cwd())}  {data.get('copied_at', '')}  {len(data.get('files', []))} 個")
        for src in data.get("sources", []):
            print(f"  元: {src}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="作業フォルダの外のファイルを .handoff/local-copy/ に写して読む")
    sub = parser.add_subparsers(dest="command", required=True)
    copy = sub.add_parser("copy", help="ファイル・フォルダを写す (元は変えない)")
    copy.add_argument("paths", nargs="+")
    copy.add_argument("--name", help="写しのフォルダの名前 (既定は日時)")
    copy.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    copy.add_argument("--max-mb", type=float, default=DEFAULT_MAX_MB)
    copy.set_defaults(func=cmd_copy)
    where = sub.add_parser("where", help="写しのパスから、元の場所を出す")
    where.add_argument("copy")
    where.set_defaults(func=cmd_where)
    lst = sub.add_parser("list", help="写しの一覧")
    lst.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except CliError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
