@echo off
rem 后台服务用：只启动管理台/调度器，不打开浏览器。适合开机自启。
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python -m qq_feed web
