' 开机登录后静默启动发布管理台（不弹窗）
Set sh = CreateObject("WScript.Shell")
sh.Run """F:\Projects\qq_crawl_and_poster\qq_feed_service.bat""", 0, False
