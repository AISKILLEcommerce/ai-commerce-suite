@echo off
setlocal
if not defined ALPHA_PYTHON if exist "%~dp0.venv\Scripts\python.exe" set "ALPHA_PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined ALPHA_PYTHON set "ALPHA_PYTHON=python.exe"
"%ALPHA_PYTHON%" -c "import sys;sys.exit(sys.version_info < (3,12))"
if errorlevel 1 (
  echo Install Python 3.12+ or set ALPHA_PYTHON to its executable.
  exit /b 1
)
"%ALPHA_PYTHON%" "%~dp0release_a6_ui.py" %*
