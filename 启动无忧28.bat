@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "APP_EXE=%~dp0dist\无忧28\无忧28.exe"
set "PROJECT_PYTHON=%~dp0.venv\Scripts\python.exe"

if exist "%APP_EXE%" (
    echo 正在启动无忧28...
    "%APP_EXE%"
    if errorlevel 1 goto :error
    exit /b 0
)

if exist "%PROJECT_PYTHON%" (
    echo 未找到打包程序，正在使用项目运行环境启动...
    "%PROJECT_PYTHON%" "%~dp0main.py"
    if errorlevel 1 goto :error
    exit /b 0
)

echo 启动失败：未找到无忧28.exe，也未找到项目 Python 环境。
echo 请确认本文件位于无忧28项目根目录，或先运行 run.bat 安装运行环境。
goto :error

:error
echo.
echo 无忧28启动失败。请保留此窗口并将上方错误信息提供给维护人员。
pause
exit /b 1
