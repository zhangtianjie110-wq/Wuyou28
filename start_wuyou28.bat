@echo off
setlocal
cd /d "%~dp0"

set "APP_EXE="
set "PROJECT_PYTHON=%~dp0.venv\Scripts\python.exe"

for /d %%D in ("%~dp0dist\*") do if /I not "%%~nxD"=="Le28Debug" for %%F in ("%%~fD\*.exe") do if not defined APP_EXE set "APP_EXE=%%~fF"

echo Starting Wuyou28...
echo.

if exist "%APP_EXE%" (
    echo Starting packaged application...
    "%APP_EXE%"
    set "EXIT_CODE=%ERRORLEVEL%"
    echo.
    echo Application exited with code %EXIT_CODE%.
) else if exist "%PROJECT_PYTHON%" (
    echo Packaged application not found. Starting from source...
    "%PROJECT_PYTHON%" "%~dp0main.py"
    set "EXIT_CODE=%ERRORLEVEL%"
    echo.
    echo Python exited with code %EXIT_CODE%.
) else (
    echo Startup failed: no packaged application or project Python found.
    set "EXIT_CODE=1"
)

if not "%EXIT_CODE%"=="0" (
    echo.
    echo Startup failed. Keep this window and send the error text above.
    pause
)
exit /b %EXIT_CODE%
