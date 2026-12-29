@echo off
title Fernhaven Wealth policy admin
cd /d "%~dp0"
start "" /min cmd /c "timeout /t 6 >nul & start http://127.0.0.1:8005"
.venv\Scripts\python.exe -m app.main
if errorlevel 1 (
  echo.
  echo The app could not start. The text above says why.
  pause
)
