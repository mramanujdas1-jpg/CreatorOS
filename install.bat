@echo off
cd /d "%~dp0"
py -m pip install -r backend\requirements.txt
if not exist .env copy .env.example .env
echo.
echo Install finished. Now double click start-backend.bat and start-frontend.bat
pause
