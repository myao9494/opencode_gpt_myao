@echo off
rem Run office_pdf.py with the venv of the opencode config folder (Windows only: it drives Word / PowerPoint via COM).
rem This file must stay ASCII only (cmd.exe on Japanese Windows may misread other characters).
setlocal
rem Python on Japanese Windows writes Shift-JIS by default. opencode reads UTF-8.
set "PYTHONUTF8=1"
set "PY=%~dp0..\..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: venv not found: %PY% 1>&2
  echo In the opencode config folder, run: python -m venv .venv 1>&2
  exit /b 3
)
"%PY%" "%~dp0scripts\office_pdf.py" %*
exit /b %ERRORLEVEL%
