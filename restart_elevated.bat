@echo off
chcp 65001 >nul
echo [%date% %time%] kill >> F:\Projects\qq_crawl_and_poster\restart.log
taskkill /F /IM QQ.exe /T >nul 2>&1
taskkill /F /IM QQEX.exe /T >nul 2>&1
taskkill /F /IM NapCatWinBootMain.exe /T >nul 2>&1
timeout /t 10 /nobreak >nul
echo [%date% %time%] start >> F:\Projects\qq_crawl_and_poster\restart.log
cd /d F:\Projects\bots\napcat
call run-napcat.bat
