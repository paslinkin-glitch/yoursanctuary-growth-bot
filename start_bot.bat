@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo Created .env from .env.example. Fill in the three keys and run again.
    notepad ".env"
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    set "BASE_PY="
    where py >nul 2>nul
    if not errorlevel 1 set "BASE_PY=py -3"
    if not defined BASE_PY (
        where python >nul 2>nul
        if not errorlevel 1 set "BASE_PY=python"
    )
    if not defined BASE_PY (
        for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*") do (
            if exist "%%D\python.exe" set "BASE_PY=%%D\python.exe"
        )
    )
    if not defined BASE_PY (
        for /d %%D in ("%USERPROFILE%\.dsh\dsh-runtimes\*\dependencies\python") do (
            if exist "%%D\python.exe" set "BASE_PY=%%D\python.exe"
        )
    )
    if not defined BASE_PY (
        echo Python 3 was not found. Install Python 3.10+ from python.org
        pause
        exit /b 1
    )
    %BASE_PY% -m venv ".venv"
    if errorlevel 1 (
        echo Could not create .venv.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import requests, dotenv, schedule" >nul 2>nul
if errorlevel 1 (
    echo Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 (
        echo Could not install dependencies. Check your internet connection.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -m playwright install chromium >nul 2>nul

echo Starting Yoursanctuary Growth in live mode...
".venv\Scripts\python.exe" main.py --live
set "EXIT_CODE=%ERRORLEVEL%"
echo.
echo Bot stopped with exit code %EXIT_CODE%.
pause
exit /b %EXIT_CODE%
