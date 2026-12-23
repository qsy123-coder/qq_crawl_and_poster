' 开机启动发布台守护：8788 不通时自动拉起 qq_feed_service.bat
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd /c cd /d F:\Projects\qq_crawl_and_poster && set PYTHONIOENCODING=utf-8&& python -m qq_feed.guard", 0, False
