@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Developer preview: isolated data/config/logs under %TEMP%\Wuyou28-DEV.
set "WUYOU28_APP_MODE=DEV"
if not defined WUYOU28_DEV_HOME set "WUYOU28_DEV_HOME=%TEMP%\Wuyou28-DEV"

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0main.py" --dev
) else (
    python "%~dp0main.py" --dev
)
exit /b %errorlevel%
