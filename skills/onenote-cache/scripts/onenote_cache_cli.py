"""onenote-cache のコマンド (スキル onenote-cache から呼ぶ)。標準ライブラリだけで書く。"""
from __future__ import annotations

import argparse
import sys



def cmd_hello(args: argparse.Namespace) -> int:
    # (ここに: 処理を書く。雛形の例なので、要らなければ消す)
    print(f"こんにちは、{args.who}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.bat", description="onenote-cache")
    sub = parser.add_subparsers(dest="command", required=True)
    hello = sub.add_parser("hello", help="例のコマンド")
    hello.add_argument("who")
    hello.set_defaults(func=cmd_hello)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
