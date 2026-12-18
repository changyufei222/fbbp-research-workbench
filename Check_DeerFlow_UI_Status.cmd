@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\status_deerflow_ui.ps1"
echo.
pause
