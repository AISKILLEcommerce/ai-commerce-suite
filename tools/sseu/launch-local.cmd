@echo off
cd /d "%~dp0"
set "PYTHONPATH=%~dp0.local-packages"
set "FFMPEG_PATH=%~dp0.tools\ffmpeg.exe"
set "FFPROBE_PATH=%~dp0.tools\ffprobe.exe"
set "LOCAL_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%~dp0.local-packages\fastapi\__init__.py" (
  echo Local dependencies are missing. Use start.cmd for the source ZIP installation.
  pause
  exit /b 1
)
if not exist "%LOCAL_PYTHON%" (
  echo Codex bundled Python was not found. Use start.cmd after installing Python 3.12 and FFmpeg.
  pause
  exit /b 1
)
"%LOCAL_PYTHON%" launch.py
pause
