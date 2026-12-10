"""テスト用の偽の opencode (`opencode run --format json ... "依頼"` の代わり)。モデルにも通信にも触れない。

環境変数で動きを決める:
  FAKE_OPENCODE_WORD     依頼にこの語があれば、スキルを読み込んだことにする
  FAKE_OPENCODE_SKILL    読み込むスキルの名前
  FAKE_OPENCODE_COMMAND  スキルを読み込んだ後に実行したことにするコマンド (既定: run.bat sum)
  FAKE_OPENCODE_ERROR    これがあれば、モデルのエラーの行だけを出す
  FAKE_OPENCODE_SLEEP    この秒数だけ待つ (時間切れの試験)
  FAKE_OPENCODE_LOG      呼ばれ方を 1 行の JSON で書き足すファイル
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    message = argv[-1] if argv else ""
    skill = os.environ.get("FAKE_OPENCODE_SKILL", "demo")
    stdin = sys.stdin.read() if not sys.stdin.isatty() else ""
    cwd = Path.cwd()
    log = os.environ.get("FAKE_OPENCODE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "argv": argv, "cwd": str(cwd), "pwd": os.environ.get("PWD", ""), "stdin_empty": stdin == "",
                "skill_copied": (cwd / ".opencode" / "skills" / skill / "SKILL.md").is_file(),
                "files": (cwd / "evals" / "files" / "cost.csv").is_file(),
            }, ensure_ascii=False) + "\n")
    time.sleep(float(os.environ.get("FAKE_OPENCODE_SLEEP", "0")))
    emit({"type": "step_start", "timestamp": 1, "sessionID": "ses_fake"})
    error = os.environ.get("FAKE_OPENCODE_ERROR")
    if error:
        emit({"type": "error", "timestamp": 2, "sessionID": "ses_fake", "error": {"type": "provider.no-route", "message": error}})
        return 1
    if os.environ.get("FAKE_OPENCODE_WORD", "費用") in message:
        emit({"type": "tool_use", "timestamp": 2, "sessionID": "ses_fake", "part": {"type": "tool", "tool": "skill", "state": {"status": "completed", "input": {"id": skill}, "output": "..."}}})
        command = os.environ.get("FAKE_OPENCODE_COMMAND", "run.bat sum")
        emit({"type": "tool_use", "timestamp": 3, "sessionID": "ses_fake", "part": {"type": "tool", "tool": "shell", "state": {"status": "completed", "input": {"command": f".opencode\\skills\\{skill}\\{command} evals/files/cost.csv"}}}})
        emit({"type": "text", "timestamp": 4, "sessionID": "ses_fake", "part": {"type": "text", "text": "合計 100 円です。"}})
    else:
        emit({"type": "text", "timestamp": 2, "sessionID": "ses_fake", "part": {"type": "text", "text": "わかりました。"}})
    emit({"type": "step_finish", "timestamp": 5, "sessionID": "ses_fake"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
