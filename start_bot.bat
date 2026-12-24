@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".env" (
    echo [ERROR] Faily .env nadozrayawa!
    echo Tkaya .env.example copy bka bo .env u BOT_TOKEN daban.
    pause
    exit /b 1
)

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python nadozrayawa!
    pause
    exit /b 1
)

pip install -r requirements.txt
python bot.py
pause
