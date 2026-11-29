@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python est introuvable dans le PATH.
    echo Installe Python 3.10+ depuis https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creation de l'environnement virtuel...
    python -m venv .venv
    if errorlevel 1 (
        echo Echec de la creation du venv.
        pause
        exit /b 1
    )
)

echo Mise a jour de pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip --disable-pip-version-check

echo Installation des dependances...
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 (
    echo Echec de l'installation des dependances.
    pause
    exit /b 1
)

echo.
echo Installation terminee. Lance run.bat.
pause
