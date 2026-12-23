"""文字化けを見つけて直すコマンド (スキル mojibake から呼ぶ)。

  check <ファイル...> : 文字コード・改行の推定と、文字化け・見えない化けの行 (行番号つき)。何も書かない
  fix <ファイル>      : 直した写しを .handoff/mojibake/ に書く (元のファイルは変えない)
  utf8 <ファイル...>  : Shift-JIS などのファイルを UTF-8 に変える (元の写しを .handoff/backup/ に残してから、元の場所のファイルを書き換える)
  text <文字列>       : 化けた文字列を戻す (--file で、ファイルの中の 1 段落)
  names <フォルダ>    : 化けた・問題のあるファイル名を報告する (名前は変えない)
  env                 : この PC の文字コードの設定 (Windows のコンソールのコードページなど) と対処

読んでよいのは、作業フォルダと、file-finder の設定 (config.local.json) の roots の中だけ。書くのは .handoff/mojibake/ と、utf8 で指定したファイル (と その写し) だけ。
utf8 が要る理由: OpenCode の編集の道具は、どのファイルも UTF-8 として読み、全体を UTF-8 で書き直す。Shift-JIS のファイルをそのまま直すと、日本語が全部「�」になる。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import locale
import os
import re
import sys
import time
from pathlib import Path
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mojibake_core as core  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parents[1]
OUT_SUBDIR = Path(".handoff") / "mojibake"
BACKUP_SUBDIR = Path(".handoff") / "backup"  # 直す前の元の写し (共通ルール・vault-notes と同じ場所)
READ_BY_WINDOWS = {".bat", ".cmd", ".vbs", ".bas", ".cls", ".frm", ".reg", ".inf"}  # Windows・Office が、いまの文字コードのまま読む。UTF-8 にすると化ける・動かない
NEEDS_BOM = {".csv", ".tsv", ".ps1", ".psm1"}  # BOM が無いと、Excel と Windows PowerShell 5.1 は Shift-JIS として読む
MAX_NAMES = 2000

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



class ScopeError(core.MojibakeError):
    pass


def load_roots() -> list[str]:
    for candidate in (SKILL_DIR / "config.local.json", SKILL_DIR.parent / "file-finder" / "config.local.json"):
        if candidate.is_file():
            try:
                roots = json.loads(candidate.read_text(encoding="utf-8-sig")).get("roots", [])
            except (OSError, ValueError) as exc:
                raise core.MojibakeError(f"設定ファイルを読めません: {candidate}: {exc}") from exc
            return [r for r in roots if isinstance(r, str) and r.strip()]
    return []


def is_within(path: Path | str, root: Path | str) -> bool:
    a, b = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def check_path(raw: str, cwd: Path, roots: list[str], folder: bool = False) -> Path:
    path = Path(raw)
    path = path if path.is_absolute() else cwd / path
    if not path.exists():
        raise core.MojibakeError(f"{'フォルダ' if folder else 'ファイル'}がありません: {raw}")
    if folder != path.is_dir():
        raise core.MojibakeError(f"{'フォルダ' if folder else 'ファイル'}を指定してください: {raw}")
    if not any(is_within(path, root) for root in [cwd, *roots]):
        raise ScopeError(f"'{raw}' は、読んでよい場所の外です (作業フォルダと、file-finder の roots の中だけ)。利用者が示したファイルなら、スキル local-copy で写し、写しのパスを渡してください。それ以外は、そのまま報告してください")
    return path


def read_file(path: Path, forced: str | None) -> core.Decoded:
    if path.stat().st_size > core.MAX_BYTES:
        raise core.MojibakeError(f"ファイルが大きすぎます (上限 {core.MAX_BYTES // 1024 // 1024} MB)")
    data = path.read_bytes()
    head = data[:4000]
    zeros = (head[0::2].count(0), head[1::2].count(0))
    if b"\x00" in head and not data.startswith((b"\xff\xfe", b"\xfe\xff")) and max(zeros) < 0.9 * sum(zeros):  # UTF-16 でない 0x00 は、テキストでない
        raise core.MojibakeError(f"'{path.name}' は、テキストのファイルではありません (Office・PDF・メールは、スキル doc-convert で読む)")
    return core.decode_bytes(data, forced)


def shown(path: Path, cwd: Path) -> str:
    return path.relative_to(cwd).as_posix() if is_within(path, cwd) else str(path)


def cmd_check(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    found_any = False
    for raw in args.files:
        path = check_path(raw, cwd, roots)
        decoded = read_file(path, args.encoding)
        issues, counts = core.find_issues(decoded.text, args.limit)
        out.write(f"ファイル: {shown(path, cwd)}\n")
        out.write(f"  文字コード: {decoded.encoding} / 改行: {core.newline_style(decoded.text)}\n")
        if not decoded.encoding.lower().startswith("utf-8"):
            out.write("  注意: UTF-8 ではないので、このまま直すと日本語が壊れます。先に utf8 で変える (元の写しは .handoff/backup/ に残る)\n")
        for note in decoded.notes:
            out.write(f"  注意: {note}\n")
        clean = "\n".join(line for line in core.normalize_invisible(decoded.text)[0].splitlines() if not core.garbled_line(line))
        lost = core.not_in_cp932(clean)  # 化けた行は除く (化けた文字を重ねて出さない)
        if lost:
            out.write(f"  Shift-JIS (cp932) に無い文字: {''.join(lost[:20])} (cp932 で保存すると化ける。fix --encoding cp932 は近い文字に置き換える)\n")
        if not counts:
            out.write("  文字化け・見えない化け: なし\n")
            continue
        found_any = True
        out.write("  問題: " + "、".join(f"{k} {v} 行" for k, v in counts.items()) + "\n")
        for issue in issues:
            out.write(f"  {issue.line} 行目: {issue.kind}: {issue.sample}\n")
            if issue.fix and issue.fix != issue.sample:
                out.write(f"      → {issue.fix}\n")
        if sum(counts.values()) > len(issues):
            out.write(f"  (ほか {sum(counts.values()) - len(issues)} 件。--limit で増やす)\n")
    if found_any:
        out.write("直した写しは fix で作る (元のファイルは変えない)。「戻せない」「�」は、元のファイルを正しい文字コードで読み直すしかない (fix --encoding cp932 など)\n")
    return 0


def unique(path: Path) -> Path:
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{number}{path.suffix}")
        number += 1
    return candidate


VERIFY_FAILED = 6  # 書いた後の検査で、問題が見つかった


def report_check(problems: list[str], ok_text: str, out: TextIO) -> int:
    """書いた (移した) 結果を読み直して確かめた結果を、最後の行に書く。問題があれば、終了コード 6。"""
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。このことを、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {ok_text}\n")
    return 0


def cmd_fix(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    path = check_path(args.file, cwd, roots)
    source_bytes = path.read_bytes()
    decoded = read_file(path, args.encoding)
    lines = decoded.text.splitlines(keepends=True)
    repaired: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if core.looks_garbled(body):
            fixed, method = core.repair_text(body)
            if method:
                lines[index] = fixed + line[len(body):]
                repaired.append((index + 1, body, fixed))
    text, invisible = core.normalize_invisible("".join(lines))
    if args.newline != "keep":
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if args.newline == "crlf":
            text = text.replace("\n", "\r\n")
    target = unique(cwd / OUT_SUBDIR / path.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    lost: list[str] = []
    if args.to == "cp932":
        data, lost = core.to_cp932(text)
    else:
        data = (b"\xef\xbb\xbf" if args.to == "utf-8-bom" else b"") + text.encode("utf-8")
    target.write_bytes(data)
    out.write(f"書きました: {shown(target, cwd)} ({ {'utf-8': 'UTF-8', 'utf-8-bom': 'UTF-8 (BOM つき)', 'cp932': 'Shift-JIS (cp932)'}[args.to] })\n")
    out.write(f"元の文字コード: {decoded.encoding} (元のファイルは変えていません)\n")
    out.write(f"直した行: {len(repaired)} 行\n")
    for number, before, after in repaired[:5]:
        out.write(f"  {number} 行目: {before[:60]}\n      → {after[:60]}\n")
    lost_lines = [number for number, _, after in repaired if "�" in after]
    if lost_lines:
        out.write(f"注意: 元の文字が失われて「�」のままの行が {len(lost_lines)} 行あります (例: {lost_lines[:5]} 行目)。推測で補わず、「�」のまま伝える。"
                  "化ける前のファイルを正しい文字コードで開き直せれば、全部戻る\n")
    for kind, count in invisible.items():
        out.write(f"直した見えない化け: {kind} {count} 個\n")
    if decoded.replaced:
        out.write(f"注意: 読めなかったバイトが {decoded.replaced} 個あり、「�」になっています (--encoding で別の文字コードを試す)\n")
    if lost:
        out.write(f"注意: Shift-JIS に無いので「?」にした文字: {''.join(lost[:20])}\n")
    remaining = [n for n, line in enumerate(text.splitlines(), 1) if core.garbled_line(line.replace("�", ""))]
    if remaining:
        out.write(f"注意: 直せなかった文字化けの疑いが {len(remaining)} 行あります (例: {remaining[:5]} 行目)\n")
    out.write("元のファイルを置き換えるかは、人が決める (自分で上書きしない)\n")
    problems = []
    written = read_back(target)
    if written != data:
        problems.append("書いたファイルの中身が、書いたものと違います")
    try:
        reread = written.decode("cp932" if args.to == "cp932" else "utf-8-sig")
    except UnicodeDecodeError as exc:
        reread = ""
        problems.append(f"書いたファイルを、{args.to} として読み直せません ({exc})")
    if reread and len(reread.splitlines()) != len(decoded.text.splitlines()):
        problems.append(f"行の数が変わっています ({len(decoded.text.splitlines())} → {len(reread.splitlines())} 行)")
    if read_back(path) != source_bytes:
        problems.append("元のファイルが変わっています")
    return report_check(problems, f"書いたファイルを {args.to} として読み直せ、行の数は元と同じ。元のファイルは変わっていない", out)


def cmd_utf8(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    """UTF-8 に変える。元の写しを残し、読み直して確かめる。変えられないファイルが 1 つでもあれば、終了コード 1。"""
    refused, done, problems = 0, 0, []
    for raw in args.files:
        path = check_path(raw, cwd, roots)
        name, original, decoded = shown(path, cwd), path.read_bytes(), read_file(path, args.encoding)
        if decoded.replaced:
            refused += 1
            out.write(f"変えません: {name} に、読めないバイトが {decoded.replaced} 個あります。--encoding で正しい文字コードを指定するか、人に確かめてもらう\n")
            continue
        if decoded.encoding.lower().startswith("utf-8"):
            out.write(f"もう UTF-8 です: {name} (変えていません)\n")
            continue
        if path.suffix.lower() in READ_BY_WINDOWS:
            refused += 1
            out.write(f"変えません: {name} は、Windows や Office が、いまの文字コード ({decoded.encoding}) のまま読みます (UTF-8 にすると化けるか、動かない)。中を直すときは:\n"
                      f"  1. fix {name} で、UTF-8 の写し (.handoff/mojibake/) を作り、その写しを直す\n"
                      "  2. fix <直した写し> --to cp932 で、Shift-JIS に戻したものを作る\n"
                      "  3. 元のファイルの写しを .handoff/backup/ に日時つきで残してから、置き換える\n")
            continue
        copy = unique(cwd / BACKUP_SUBDIR / f"{path.stem}_{dt.datetime.now():%Y%m%d_%H%M%S}{path.suffix}")
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(original)
        if copy.read_bytes() != original:
            raise core.MojibakeError(f"元の写しを正しく作れなかったので、{name} は変えていません")
        bom = path.suffix.lower() in NEEDS_BOM
        data = (b"\xef\xbb\xbf" if bom else b"") + decoded.text.encode("utf-8")
        part = path.with_name(path.name + ".part")  # 途中で止まっても元が残るように、別の名前で書いてから置き換える
        try:
            part.write_bytes(data)
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
        done += 1
        out.write(f"UTF-8 にしました: {name} ({decoded.encoding} → UTF-8{' (BOM つき)' if bom else ''})\n  元の写し: {shown(copy, cwd)}\n")
        if read_back(path) != data:
            problems.append(f"{name} の中身が、書いたものと違います")
    if not done:
        return 1 if refused else 0
    return report_check(problems, f"{done} 個を読み直し、書いた中身と同じ。元の写しもある", out) or (1 if refused else 0)


def cmd_text(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    if args.file:
        text = read_file(check_path(args.file, cwd, roots), None).text
    elif args.text:
        text = " ".join(args.text)
    else:
        raise core.MojibakeError("文字列か --file を指定してください")
    text = text[:20000]
    candidates = core.repair_candidates(text)
    if not candidates:
        fixed, method = core.repair_text(text)
        if method:
            candidates = [core.Candidate(fixed, method + " (一部)")]
    normalized, invisible = core.normalize_invisible(text)
    if not candidates and not invisible:
        if "�" in text:
            out.write("戻せません: 「�」に置き換わった文字は、元のデータが失われています。元のファイルを正しい文字コードで読み直す\n")
        else:
            out.write("文字化けは見つかりませんでした (戻す必要が無いか、知らない化け方です)\n")
        return 0
    for number, candidate in enumerate(candidates[:3], 1):
        out.write(f"候補 {number}: {candidate.method}\n{candidate.text}\n")
    if invisible:
        out.write("見えない化けを直したもの (" + "、".join(f"{k} {v} 個" for k, v in invisible.items()) + "):\n" + normalized + "\n")
    return 0


def cmd_names(args: argparse.Namespace, cwd: Path, roots: list[str], out: TextIO) -> int:
    folder = check_path(args.folder, cwd, roots, folder=True)
    seen, reported = 0, 0
    for directory, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
        for name in dirnames + filenames:
            seen += 1
            if seen > MAX_NAMES:
                out.write(f"(数が多いので、先頭の {MAX_NAMES} 個だけを調べました)\n")
                return 0
            problems = core.scan_name(name)
            if problems:
                reported += 1
                out.write(f"{shown(Path(directory) / name, cwd)}\n" + "".join(f"  - {p}\n" for p in problems))
    out.write(f"調べた名前: {seen} 個 / 問題: {reported} 個\n")
    if reported:
        out.write("名前は変えていません。Obsidian の Vault の中なら、名前の変更はスキル obsidian-cli で (リンクが直る)。それ以外は人に報告する\n")
    return 0


def cmd_env(out: TextIO) -> int:
    out.write(f"OS: {sys.platform} / Python: {sys.version.split()[0]}\n")
    out.write(f"Python の既定の文字コード: {locale.getpreferredencoding(False)} (UTF-8 モード: {'オン' if sys.flags.utf8_mode else 'オフ'})\n")
    out.write(f"標準出力: {getattr(sys.stdout, 'encoding', '?')}\n")
    for name in ("PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_ALL"):
        out.write(f"環境変数 {name}: {os.environ.get(name, '(なし)')}\n")
    advice = []
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        acp, out_cp, in_cp = kernel.GetACP(), kernel.GetConsoleOutputCP(), kernel.GetConsoleCP()
        out.write(f"Windows の文字コード (ACP): {acp} / コンソールの出力: {out_cp} / 入力: {in_cp}\n")
        if out_cp != 65001:
            advice.append("コンソールが UTF-8 ではない: PowerShell なら [Console]::OutputEncoding = [Text.Encoding]::UTF8、cmd なら chcp 65001 (その窓だけ)")
    if not sys.flags.utf8_mode and locale.getpreferredencoding(False).lower() not in ("utf-8", "utf8"):
        advice.append("Python の既定が UTF-8 ではない: open() に encoding=\"utf-8\" を付ける。または環境変数 PYTHONUTF8=1 (人が設定する)")
    out.write("対処:\n" + ("".join(f"  - {a}\n" for a in advice) if advice else "  - この PC の設定に問題は見つかりませんでした\n"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mojibake_cli", description="文字化けを見つけて直す (元のファイルを変えるのは utf8 だけ。元の写しを残す)")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="文字コード・改行と、文字化け・見えない化けの行を調べる")
    check.add_argument("files", nargs="+")
    check.add_argument("--encoding", help="この文字コードで読む (例: cp932, utf-8, euc_jp)")
    check.add_argument("--limit", type=int, default=30)
    fix = sub.add_parser("fix", help="直した写しを .handoff/mojibake/ に書く")
    fix.add_argument("file")
    fix.add_argument("--encoding", help="この文字コードで読む (推定が外れたとき)")
    fix.add_argument("--to", choices=("utf-8", "utf-8-bom", "cp932"), default="utf-8",
                     help="書く文字コード (Excel で開く CSV は utf-8-bom、古いシステム向けは cp932)")
    fix.add_argument("--newline", choices=("keep", "lf", "crlf"), default="keep")
    utf8 = sub.add_parser("utf8", help="Shift-JIS などのファイルを UTF-8 に変える (元の写しを .handoff/backup/ に残す)")
    utf8.add_argument("files", nargs="+")
    utf8.add_argument("--encoding", help="いまの文字コード (推定が外れたとき。例: cp932)")
    text = sub.add_parser("text", help="化けた文字列を戻す")
    text.add_argument("text", nargs="*")
    text.add_argument("--file", help="ファイルの中身を、1 つの文字列として戻す")
    names = sub.add_parser("names", help="化けた・問題のあるファイル名を報告する (名前は変えない)")
    names.add_argument("folder")
    sub.add_parser("env", help="この PC の文字コードの設定と対処")
    return parser


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")  # Windows の標準出力の文字化けを防ぐ
    args = build_parser().parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    try:
        if args.command == "env":
            return cmd_env(out)
        roots = load_roots()
        handler = {"check": cmd_check, "fix": cmd_fix, "utf8": cmd_utf8, "text": cmd_text, "names": cmd_names}[args.command]
        return handler(args, work, roots, out)
    except core.MojibakeError as exc:
        err.write(f"エラー: {exc}\n")
        return 3 if isinstance(exc, ScopeError) else 2
    except OSError as exc:
        err.write(f"エラー: ファイルを読み書きできません: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
