@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 端口从 config.yaml 读，避免改端口后这里忘记同步
set "PORT=8788"
for /f "tokens=2" %%a in ('findstr /r /c:"^  port:" config.yaml 2^>nul') do set "PORT=%%a"
set "URL=http://127.0.0.1:%PORT%"

netstat -ano | findstr /R /C:"127.0.0.1:%PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 goto open

echo [open] 控制台未运行，正在后台启动...
wscript //B //Nologo "%~dp0qq_feed_autostart.vbs"
set /a n=0
:wait
timeout /t 1 /nobreak >nul
set /a n+=1
netstat -ano | findstr /R /C:"127.0.0.1:%PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 goto open
if %n% lss 15 goto wait

echo [open] 启动超时：看 logs\qq_feed.log，或手动运行 qq_feed_service.bat
pause
exit /b 1

:open
start "" "%URL%"
