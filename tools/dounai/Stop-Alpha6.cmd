@echo off
setlocal
if not defined ALPHA_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "ALPHA_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined ALPHA_PYTHON set "ALPHA_PYTHON=python.exe"
if "%~1"=="" (
  "%ALPHA_PYTHON%" -c "import sys;sys.path.insert(0,sys.argv[1]);from release5 import ALPHA6_LEDGER;from release_worker import service_command;service_command(ALPHA6_LEDGER,'stop')" "%~dp0."
) else (
  "%ALPHA_PYTHON%" "%~dp0release_a6.py" --db "%~1" stop
)

