@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Codex-TUI-API.ps1" %*
if errorlevel 1 pause
endlocal
