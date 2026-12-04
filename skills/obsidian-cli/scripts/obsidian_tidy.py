"""Obsidian のノート・添付の名前の変更と移動を、公式の Obsidian CLI で行い、機械的に確かめる (スキル obsidian-cli から呼ぶ)。

  move   (--file 名前 | --path パス) --to 移動先      : 移動 (移動先のフォルダが無ければ作る)
  rename (--file 名前 | --path パス) --name 新しい名前 : 名前の変更

手順 (毎回同じ):
  1. Vault の .obsidian/app.json が "alwaysUpdateLinks": true か (違えば、動かさずに止める)
  2. 切れたリンクの数 (obsidian unresolved total) を控える
  3. CLI で動かす (Error: が出たら止める。開いていない Vault の最初の「not found」だけは 1 回やり直す)
  4. 切れたリンクの数が増えていないか、新しいパスで見つかるか、元の場所に残っていないかを確かめる
最後の行に「検査: OK / NG」を出す (NG は終了コード 6)。消す操作は無い。標準ライブラリだけで動く。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TextIO

VERIFY_FAILED = 6
TIMEOUT_SEC = 60


class TidyError(Exception):
    pass


def find_vault(cwd: Path) -> Path | None:
    for folder in (cwd, *cwd.parents):
        if (folder / ".obsidian").is_dir():
            return folder
    return None


class Cli:
    """obsidian コマンドを、シェルを通さずに呼ぶ。失敗しても終了コードは 0 なので、出力の Error: で判断する。"""

    def __init__(self, vault_name: str | None, cwd: Path) -> None:
        exe = shutil.which("obsidian")
        if not exe:
            raise TidyError("obsidian コマンドが見つかりません。Obsidian の設定で「コマンドラインインターフェース」を有効にしてもらう (アプリの中の実行ファイルを探して使わない)")
        self.exe, self.vault_name, self.cwd = exe, vault_name, cwd

    def run(self, *args: str, retry: bool = True) -> str:
        argv = [self.exe] + ([f"vault={self.vault_name}"] if self.vault_name else []) + list(args)
        try:
            done = subprocess.run(argv, cwd=self.cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_SEC)
        except subprocess.TimeoutExpired as exc:
            raise TidyError(f"obsidian {args[0]} が {TIMEOUT_SEC} 秒で返りません。Obsidian の画面に確認が出ていないか、人に見てもらう (繰り返さない)") from exc
        output = (done.stdout + done.stderr).strip()
        if retry and re.match(r'Error: Command ".*" not found', output):
            return self.run(*args, retry=False)  # まだ開いていない Vault への最初のコマンド
        for marker in ("Command line interface is not enabled", "unable to find Obsidian"):
            if marker in output:
                raise TidyError(f"{output} (有効化・起動は人が行う)")
        return output

    def unresolved_total(self) -> int:
        output = self.run("unresolved", "total")
        match = re.search(r"\d+", output)
        if output.startswith("Error:") or not match:
            raise TidyError(f"切れたリンクの数を読めません: {output[:200]}")
        return int(match.group(0))


def target_args(file: str | None, path: str | None) -> list[str]:
    if bool(file) == bool(path):
        raise TidyError("--file (ノートの名前) か --path (Vault からのパス) の、どちらか 1 つを指定する")
    return [f"file={file}"] if file else [f"path={path}"]


def check_link_setting(vault: Path | None) -> str:
    if vault is None:
        return "作業フォルダが Vault の中ではないので、リンクの自動更新の設定と、ファイルの有無は確かめられません (CLI の出力で確かめます)"
    try:
        settings = json.loads((vault / ".obsidian" / "app.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    if settings.get("alwaysUpdateLinks") is not True:
        raise TidyError('Obsidian の設定「内部リンクを常に更新」がオンではありません (.obsidian/app.json の "alwaysUpdateLinks": true)。'
                        "動かすとリンクが直らないので、何も動かしていません。設定を人に頼む")
    return ""


def tidy(cli: Cli, vault: Path | None, command: str, target: list[str], destination: str, out: TextIO) -> int:
    note = check_link_setting(vault)
    if note:
        out.write(f"注意: {note}\n")
    before = cli.unresolved_total()
    if command == "move" and vault is not None:
        folder = destination if not Path(destination).suffix else str(Path(destination).parent)
        if folder not in ("", "."):
            (vault / folder).mkdir(parents=True, exist_ok=True)  # 移動先のフォルダが無いと、CLI の move は失敗する
    key = "to" if command == "move" else "name"
    output = cli.run(command, *target, f"{key}={destination}")
    match = re.search(r"(?:Moved|Renamed):\s*(.+?)\s*->\s*(.+)$", output, re.MULTILINE)
    if output.startswith("Error:") or not match:
        raise TidyError(f"動かせませんでした: {output[:300]} (ここで止める。名前は vault-notes の related か file-finder で確かめ、path= で指定し直す)")
    old, new = match.group(1).strip(), match.group(2).strip()
    out.write(f"{'移動' if command == 'move' else '名前の変更'}: {old} → {new}\n")
    after = cli.unresolved_total()
    out.write(f"切れたリンクの数: {before} → {after}\n")
    problems = []
    if after > before:
        problems.append(f"切れたリンクが {after - before} 個増えています (obsidian unresolved で確かめる)")
    found = cli.run("file", f"path={new}")
    if found.startswith("Error:"):
        problems.append(f"新しいパス {new} で見つかりません")
    if vault is not None:
        if not (vault / new).exists():
            problems.append(f"Vault に {new} がありません")
        if (vault / old).exists():
            problems.append(f"元の場所 {old} に残っています")
    if problems:
        out.write("検査: NG — " + " / ".join(problems) + "。ここで止めて、そのまま人に報告する\n")
        return VERIFY_FAILED
    out.write(f"検査: OK — {new} で見つかり、元の場所には無く、切れたリンクは増えていない ({before} → {after})\n")
    return 0


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None, cwd: Path | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if stdout is None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")  # Windows の標準出力の文字化けを防ぐ
    parser = argparse.ArgumentParser(prog="run.bat", description="Obsidian のノート・添付の名前の変更と移動 (リンクは Obsidian が直す。最後に機械的に確かめる)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text, dest_flag, dest_help in (("move", "移動する", "--to", "移動先 (フォルダか、新しい名前つきのパス)"),
                                                   ("rename", "名前を変える", "--name", "新しい名前 (拡張子なしでよい)")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--file", help="ノートの名前 (リンクと同じ解決。. を含むなら拡張子まで)")
        p.add_argument("--path", help="Vault からのパス")
        p.add_argument(dest_flag, dest="destination", required=True, help=dest_help)
        p.add_argument("--vault", help="ほかの Vault の名前 (作業フォルダの Vault なら要らない)")
    args = parser.parse_args(argv)
    work = (cwd or Path.cwd()).resolve()
    try:
        target = target_args(args.file, args.path)
        cli = Cli(args.vault, work)
        vault = None if args.vault else find_vault(work)
        return tidy(cli, vault, args.command, target, args.destination, out)
    except TidyError as exc:
        err.write(f"エラー: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
