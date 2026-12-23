# -*- coding: utf-8 -*-
"""本地代理监听自愈（Clash Verge / mihomo）。

节点挂了由 mihomo 的 fallback 组自动切备用节点（配置层）；
如果整个代理监听端口没了（Clash 没启动 / 配置没加载），这里负责：
1) 本地控制器不在 → 启动 Clash Verge；
2) 控制器在但监听不在 → 通过 external-controller 热重载配置；
3) 轮询端口直到恢复，返回是否成功。
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import time
import urllib.parse
import urllib.request

log = logging.getLogger("qq_feed.proxy_pool")

DEFAULTS = {
    "clash_exe": r"F:\Clash Verge\clash-verge.exe",
    "controller": "http://127.0.0.1:9097",
    "secret": "set-your-secret",
    "config_path": "",
}


def pcfg_of(cfg: dict) -> dict:
    out = dict(DEFAULTS)
    raw = (cfg or {}).get("proxy_pool") or {}
    for k, v in raw.items():
        if v is not None:
            out[k] = v
    if not out.get("config_path"):
        out["config_path"] = os.path.join(
            os.environ.get("APPDATA", ""),
            "io.github.clash-verge-rev.clash-verge-rev", "clash-verge.yaml")
    return out


def host_port(proxy: str) -> tuple[str, int]:
    raw = str(proxy or "").strip()
    if not raw:
        return "", 0
    u = urllib.parse.urlparse(raw if "://" in raw else "http://" + raw)
    host = u.hostname or ""
    port = u.port or (1080 if (u.scheme or "").startswith("socks") else 8080)
    return host, int(port)


def port_open(proxy: str, timeout: float = 2.0) -> bool:
    host, port = host_port(proxy)
    if not host or not port:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _controller(cfg: dict, method: str = "GET", path: str = "/version",
                body: dict | None = None, timeout: float = 2.5):
    p = pcfg_of(cfg)
    base = str(p.get("controller") or "").rstrip("/")
    if not base:
        raise RuntimeError("controller 未配置")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Authorization": f"Bearer {p.get('secret') or ''}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def controller_ok(cfg: dict) -> bool:
    try:
        _controller(cfg, "GET", "/version", timeout=1.5)
        return True
    except Exception:
        return False


def _start_clash(cfg: dict) -> tuple[bool, str]:
    exe = str(pcfg_of(cfg).get("clash_exe") or "")
    if not exe or not os.path.isfile(exe):
        return False, f"找不到 Clash 程序：{exe}"
    try:
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, close_fds=True, creationflags=flags)
        log.warning("代理监听不可用，已启动 Clash Verge：%s", exe)
        return True, "已启动 Clash Verge"
    except Exception as e:
        return False, f"启动 Clash 失败：{e}"


def reload_config(cfg: dict) -> tuple[bool, str]:
    p = pcfg_of(cfg)
    path = str(p.get("config_path") or "")
    if not path or not os.path.isfile(path):
        return False, f"找不到运行配置：{path}"
    try:
        _controller(cfg, "PUT", "/configs?force=true", {"path": path}, timeout=10)
        log.warning("已通过控制器热重载 Clash 配置：%s", path)
        return True, "已热重载 Clash 配置"
    except Exception as e:
        return False, f"热重载失败：{e}"


def ensure(proxy: str, cfg: dict, wait: float = 20.0) -> tuple[bool, str]:
    """确保该账号的本地代理监听可用；不可用时自动重连。返回 (ok, 动作说明)。"""
    if not str(proxy or "").strip():
        return True, ""
    if port_open(proxy):
        return True, ""
    actions: list[str] = []
    # 1) Clash 没跑（控制器不通）→ 启动并等待
    if not controller_ok(cfg):
        ok, note = _start_clash(cfg)
        if ok:
            actions.append(note)
        else:
            actions.append(note)
        deadline = time.time() + wait
        while time.time() < deadline:
            if port_open(proxy):
                return True, "+".join(actions)
            if controller_ok(cfg):
                break
            time.sleep(1.0)
    # 2) 控制器在但监听没起来 → 热重载配置
    if not port_open(proxy) and controller_ok(cfg):
        ok, note = reload_config(cfg)
        actions.append(note)
        deadline = time.time() + 8
        while time.time() < deadline:
            if port_open(proxy):
                return True, "+".join(actions)
            time.sleep(0.7)
    if port_open(proxy):
        return True, "+".join(actions)
    return False, "；".join(actions) or "代理监听不可用"
