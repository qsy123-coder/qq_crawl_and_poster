@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PORT=8788"
for /f "tokens=2" %%a in ('findstr /r /c:"^  port:" config.yaml 2^>nul') do set "PORT=%%a"
set "URL=http://127.0.0.1:%PORT%"

rem 已经在跑就只开浏览器，避免第二个进程抢端口后闪退
netstat -ano | findstr /R /C:"127.0.0.1:%PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 (
  echo [web] 控制台已在运行：%URL%
  start "" "%URL%"
  timeout /t 2 >nul
  exit /b 0
)

set PYTHONIOENCODING=utf-8
start "" "%URL%"
python -m qq_feed web
pause
