# -*- coding: utf-8 -*-
"""Web 服务守护：8788 端口不通时自动重新拉起 qq_feed_service.bat。

开机由 Startup\\qqfeed_guard.vbs 启动；每 15 秒检查一次。
"""
from __future__ import annotations

import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "guard.log"
CHECK_INTERVAL = 15
MIN_RESTART_GAP = 20


def _port() -> int:
    try:
        import yaml
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
        return int((cfg.get("web") or {}).get("port") or 8788)
    except Exception:
        return 8788


def _open(port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except Exception:
        return False


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _start_service() -> None:
    """用 pythonw 直接后台启动 web：无 cmd 窗口、无控制台，绝不在桌面弹终端。"""
    import sys
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    launcher = str(pyw if pyw.is_file() else exe)
    # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP：完全无控制台窗口
    flags = 0x08000000 | 0x00000200
    subprocess.Popen([launcher, "-m", "qq_feed.web"], cwd=str(ROOT),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True,
                     creationflags=flags)


def main() -> None:
    _log("guard 启动，60 秒后开始检查")
    time.sleep(60)   # 开机时给 qq_feed_service.bat 留出启动时间，避免双开
    last_start = 0.0
    while True:
        port = _port()
        if not _open(port):
            now = time.time()
            if now - last_start >= MIN_RESTART_GAP:
                _log(f"{port} 不在监听，重启 qq_feed_service.bat")
                try:
                    _start_service()
                except Exception as e:
                    _log(f"启动失败：{e}")
                last_start = now
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
