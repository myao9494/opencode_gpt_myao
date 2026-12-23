@echo off
rem Run feedback_rules_cli.py. It needs only the standard library, so it works without the venv too.
rem This file must stay ASCII only (cmd.exe on Japanese Windows may misread other characters).
setlocal
rem Python on Japanese Windows writes Shift-JIS by default. opencode reads UTF-8.
set "PYTHONUTF8=1"
set "PY=%~dp0..\..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0scripts\feedback_rules_cli.py" %*
exit /b %ERRORLEVEL%
