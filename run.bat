@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo Le venv n'existe pas. Lance setup.bat d'abord.
    pause
    exit /b 1
)

if /I "%~1"=="--debug" (
    ".venv\Scripts\python.exe" -u hdv_price.py --debug
    pause
    exit /b 0
)

start "" ".venv\Scripts\pythonw.exe" -u hdv_price.py %*
exit /b 0
