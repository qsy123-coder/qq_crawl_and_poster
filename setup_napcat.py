#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给本机 NapCat 增加 OneBot HTTP 服务器，并（可选）重启 NapCat/QQ 使其生效。

  python setup_napcat.py --uin 1420286242            # 只改配置，生成 config.json
  python setup_napcat.py --uin 1420286242 --restart  # 改配置 + 重启 QQ/NapCat
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
NAPCAT_DIR = Path(r"F:\Projects\bots\napcat")


def http_probe(base_url: str, token: str) -> dict | None:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/get_login_info",
        data=b"{}",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=3) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
        if obj.get("retcode") == 0:
            return obj.get("data")
    except Exception:
        return None
    return None


def patch_config(cfg_path: Path, host: str, port: int, token: str) -> dict:
    obj = json.loads(cfg_path.read_text(encoding="utf-8"))
    net = obj.setdefault("network", {})
    servers = net.setdefault("httpServers", [])
    entry = None
    for s in servers:
        if s.get("name") == "collector" or int(s.get("port") or 0) == port:
            entry = s
            break
    if entry is None:
        entry = {"name": "collector"}
        servers.append(entry)
    entry.update({
        "name": "collector",
        "enable": True,
        "host": host,
        "port": port,
        "enableCors": True,
        "enableWebsocket": False,
        "messagePostFormat": "array",
        "token": token,
        "debug": False,
    })
    cfg_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return obj


def restart_napcat(launcher: Path, base_url: str, token: str, timeout: int = 180):
    print("[*] 结束现有 QQ / NapCat 进程 ...")
    for name in ("QQ.exe", "NapCatWinBootMain.exe", "QQEX.exe"):
        subprocess.run(["taskkill", "/F", "/IM", name, "/T"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    print(f"[*] 启动 {launcher}")
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_CONSOLE
    subprocess.Popen(["cmd.exe", "/c", launcher.name], cwd=str(launcher.parent), creationflags=flags)
    print(f"[*] 等待 OneBot HTTP 就绪（最多 {timeout}s）...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        info = http_probe(base_url, token)
        if info:
            print(f"[+] 已登录: {info.get('user_id')} ({info.get('nickname')})")
            return True
        time.sleep(2)
    print("[!] 等待超时，请检查 NapCat 控制台是否弹出登录/扫码窗口")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--napcat-dir", default=str(NAPCAT_DIR))
    ap.add_argument("--uin", default="1420286242")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3000)
    ap.add_argument("--token", default=None)
    ap.add_argument("--restart", action="store_true")
    args = ap.parse_args()

    napcat = Path(args.napcat_dir)
    cfg_path = napcat / "config" / f"onebot11_{args.uin}.json"
    if not cfg_path.is_file():
        cands = sorted((napcat / "config").glob("onebot11_*.json"))
        if not cands:
            raise SystemExit(f"找不到 NapCat 配置: {cfg_path}")
        cfg_path = cands[0]
        print(f"[i] 使用配置 {cfg_path}")

    token = args.token or secrets.token_urlsafe(24)
    backup = cfg_path.with_suffix(cfg_path.suffix + f".bak.{time.strftime('%Y%m%d_%H%M%S')}")
    backup.write_bytes(cfg_path.read_bytes())
    print(f"[+] 已备份 {cfg_path.name} -> {backup.name}")

    patch_config(cfg_path, args.host, args.port, token)
    base_url = f"http://{args.host}:{args.port}"
    print(f"[+] 已写入 HTTP 服务器 {base_url} (token 长度 {len(token)})")

    out_cfg = ROOT / "config.json"
    conf = {}
    if out_cfg.is_file():
        try:
            conf = json.loads(out_cfg.read_text(encoding="utf-8"))
        except Exception:
            conf = {}
    conf.update({
        "base_url": base_url,
        "token": token,
        "out": str(ROOT / "out"),
        "send_to": None,
    })
    out_cfg.write_text(json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[+] 已写入 {out_cfg}")

    if args.restart:
        launcher = napcat / "run-napcat.bat"
        if not launcher.is_file():
            raise SystemExit(f"找不到启动器 {launcher}")
        ok = restart_napcat(launcher, base_url, token)
        sys.exit(0 if ok else 1)
    else:
        print("[i] 配置需重启 NapCat 生效；加 --restart 可自动重启")


if __name__ == "__main__":
    main()
