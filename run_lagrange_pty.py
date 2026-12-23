#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 ConPTY 中运行 Lagrange.OneBot（它启动时强制读 Console.BufferWidth）。"""
import os
import sys
import time
import winpty

CWD = r"F:\Projects\qq_crawl_and_poster\vendor\lagrange\app\Lagrange.OneBot\bin\Release\net9.0\win-x64\publish"
EXE = os.path.join(CWD, "Lagrange.OneBot.exe")
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lagrange_console.log")


def main():
    log = open(LOG, "ab", buffering=0)
    p = winpty.PtyProcess.spawn([EXE], cwd=CWD, dimensions=(45, 140))
    log.write(f"[supervisor] pid={p.pid}\n".encode())
    while True:
        try:
            data = p.read(4096)
        except EOFError:
            break
        except Exception as e:
            log.write(f"[supervisor] read error {e!r}\n".encode())
            break
        if not data:
            break
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        log.write(data)
    log.write(b"\n[supervisor] process ended\n")
    try:
        p.wait()
    except Exception:
        pass


if __name__ == "__main__":
    main()
