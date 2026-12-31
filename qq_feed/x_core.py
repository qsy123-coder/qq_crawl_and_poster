# -*- coding: utf-8 -*-
"""推特（X）运营页核心：本地 profile 导入、代理/状态检测、打开窗口、养号与推文账本。"""
from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path

from . import x_store as store

log = logging.getLogger("qq_feed.x")

ROOT = Path(__file__).resolve().parent.parent

# 已知本地 Chrome profile 的账号信息（自动导入时使用；未知目录回退成 @目录名）
KNOWN_PROFILES = {
    "x_profile": {"handle": "@syq1081871", "display_name": "sy q", "proxy_server": "",
                  "status": "limited", "warmup_stage": 1,
                  "note": "原主号，只读受限申诉中；本地 profile _tmp/x_profile"},
    "x_profile_jean2": {"handle": "@JeanLoganYig", "display_name": "Jean Logan Young",
                        "proxy_server": "socks5://127.0.0.1:10808", "status": "warming",
                        "warmup_stage": 1,
                        "note": "新购号，香港独立 SSH SOCKS 出口，首日已做被动浏览养号"},
}

DEFAULT_X_CFG = {
    "chrome_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "ssh_host": "lan-old",
    "profile_base": "_tmp",
    "home_url": "https://x.com/home",
    "compose_url": "https://x.com/compose/post",
    "default_proxy": "socks5://127.0.0.1:10808",
}

STAGES = {
    1: {"name": "第1阶段 · 纯浏览",
        "desc": "每天打开浏览 5–10 分钟：首页 / Explore / 搜索；不关注、不点赞、不改资料、不发帖",
        "actions": [("browse", "浏览 5–10 分钟"), ("none", "今日未操作")]},
    2: {"name": "第2阶段 · 轻度互动",
        "desc": "浏览后关注 2–3 个动漫/游戏相关账号，点赞 2–3 条；仍不改资料",
        "actions": [("browse", "浏览 5–10 分钟"), ("follow", "关注 2–3 个账号"),
                    ("like", "点赞 2–3 条"), ("none", "今日未操作")]},
    3: {"name": "第3阶段 · 完善资料",
        "desc": "每天只改 1 项资料（头像→简介→昵称），可改密码/绑定邮箱；继续轻度互动",
        "actions": [("browse", "浏览 5–10 分钟"), ("profile", "改 1 项资料（头像/简介/昵称）"),
                    ("secure", "改密码 / 绑定邮箱 / 2FA"), ("follow", "关注 2–3 个账号"),
                    ("none", "今日未操作")]},
    4: {"name": "第4阶段 · 试发内容",
        "desc": "第一周每天最多 1–2 条普通推文，先不带外链；稳定后再发频道引流推文",
        "actions": [("browse", "浏览 5–10 分钟"), ("tweet", "发 1–2 条普通推文"),
                    ("like", "轻度互动"), ("none", "今日未操作")]},
}

ACTION_LABELS = {
    "browse": "浏览", "follow": "关注", "like": "点赞", "profile": "改资料",
    "secure": "账号安全", "tweet": "发推", "none": "未操作",
}

STATUS_LABELS = {
    "warming": "养号中", "active": "正常可用", "limited": "受限/申诉中",
    "need_login": "需要登录", "paused": "已暂停",
}


def xcfg(cfg: dict) -> dict:
    m = dict(DEFAULT_X_CFG)
    m.update((cfg or {}).get("x") or {})
    return m


def _profile_base(cfg: dict) -> Path:
    p = Path(xcfg(cfg)["profile_base"])
    if not p.is_absolute():
        p = ROOT / p
    return p


def _abs_profile(cfg: dict, rel: str) -> str:
    if not rel:
        return ""
    p = Path(rel)
    if not p.is_absolute():
        p = ROOT / p
    return str(p.resolve())


# ---------------- 本地 profile 自动导入 ----------------

def import_local_profiles(cfg: dict) -> list[dict]:
    """扫描 _tmp/x_profile* 目录，把不在库里的 profile 录入 x_accounts。"""
    base = _profile_base(cfg)
    imported: list[dict] = []
    if not base.is_dir():
        return imported
    conn = store.connect(cfg=cfg)
    try:
        existing_dirs = {str(a.get("profile_dir") or "") for a in store.list_accounts(conn)}
        existing_handles = {str(a.get("handle") or "").lower() for a in store.list_accounts(conn)}
        for d in sorted(base.iterdir()):
            if not d.is_dir() or not d.name.startswith("x_profile"):
                continue
            # 至少有 Chrome profile 的 Default 目录才认为是账号 profile
            if not (d / "Default").is_dir():
                continue
            rel = f"{xcfg(cfg)['profile_base']}/{d.name}".replace("\\", "/")
            if str(d) in existing_dirs or rel in existing_dirs:
                continue
            meta = dict(KNOWN_PROFILES.get(d.name) or {
                "handle": "@" + d.name.replace("x_profile_", "").replace("x_profile", "unknown"),
                "display_name": d.name, "proxy_server": "", "status": "need_login",
                "warmup_stage": 1, "note": "自动导入本地 profile",
            })
            if meta["handle"].lower() in existing_handles:
                continue
            aid = store.insert_account(conn, {
                "handle": meta["handle"], "display_name": meta.get("display_name") or "",
                "profile_dir": rel, "proxy_server": meta.get("proxy_server") or "",
                "status": meta.get("status") or "warming",
                "warmup_stage": meta.get("warmup_stage") or 1,
                "note": meta.get("note") or "",
            })
            acc = store.get_account(conn, aid)
            if acc:
                imported.append(acc)
    finally:
        conn.close()
    return imported


def add_account(cfg: dict, body: dict) -> dict:
    handle = str(body.get("handle") or "").strip()
    if not handle:
        return {"ok": False, "error": "请填写 X handle（如 @name）"}
    if not handle.startswith("@"):
        handle = "@" + handle
    conn = store.connect(cfg=cfg)
    try:
        if store.find_account_by_handle(conn, handle):
            return {"ok": False, "error": f"{handle} 已存在"}
        aid = store.insert_account(conn, {
            "handle": handle,
            "display_name": body.get("display_name") or "",
            "profile_dir": body.get("profile_dir") or "",
            "proxy_server": body.get("proxy_server") or xcfg(cfg).get("default_proxy") or "",
            "status": body.get("status") or "need_login",
            "warmup_stage": int(body.get("warmup_stage") or 1),
            "note": body.get("note") or "",
        })
        return {"ok": True, "account": store.get_account(conn, aid)}
    finally:
        conn.close()


def update_account(cfg: dict, aid: int, body: dict) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        a = store.get_account(conn, aid)
        if not a:
            return {"ok": False, "error": "账号不存在"}
        patch = {}
        for k in ("handle", "display_name", "profile_dir", "proxy_server", "status",
                  "warmup_stage", "note"):
            if k in body:
                patch[k] = body[k]
        if "handle" in patch:
            h = str(patch["handle"] or "").strip()
            if not h:
                return {"ok": False, "error": "handle 不能为空"}
            if not h.startswith("@"):
                patch["handle"] = "@" + h
            other = store.find_account_by_handle(conn, patch["handle"])
            if other and int(other["id"]) != int(aid):
                return {"ok": False, "error": f"{patch['handle']} 已被其它账号使用"}
        if "warmup_stage" in patch:
            try:
                patch["warmup_stage"] = max(1, min(4, int(patch["warmup_stage"])))
            except Exception:
                patch["warmup_stage"] = 1
        store.update_account(conn, aid, **patch)
        return {"ok": True, "account": store.get_account(conn, aid)}
    finally:
        conn.close()


def delete_account(cfg: dict, aid: int) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        return {"ok": store.delete_account(conn, aid)}
    finally:
        conn.close()


# ---------------- 代理 / 状态检测 / 打开窗口 ----------------

def _curl_bin() -> str:
    return shutil.which("curl") or r"C:\Windows\System32\curl.exe"


def _parse_proxy(proxy: str) -> dict:
    s = str(proxy or "").strip()
    if not s:
        return {"scheme": "", "host": "", "port": 0}
    u = urllib.parse.urlparse(s if "://" in s else "http://" + s)
    try:
        port = int(u.port or (1080 if (u.scheme or "").startswith("socks") else 80))
    except Exception:
        port = 0
    return {"scheme": (u.scheme or "").lower(), "host": u.hostname or "", "port": port}


def _curl_proxy_url(proxy: str) -> str:
    s = str(proxy or "").strip()
    if not s:
        return ""
    if "://" not in s:
        s = "http://" + s
    if s.lower().startswith("socks5://"):
        return "socks5h://" + s.split("://", 1)[1]
    if s.lower().startswith("socks5h://"):
        return s
    return s


def _port_open(host: str, port: int, timeout: float = 1.2) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def ensure_proxy_tunnel(cfg: dict, proxy: str) -> dict:
    """本机 socks5 端口未监听时，尝试通过 SSH 起隧道（ssh -N -D host:port ssh_host）。"""
    p = _parse_proxy(proxy)
    if not p["scheme"].startswith("socks") or not p["host"] or not p["port"]:
        return {"ok": True, "started": False, "detail": "非本地 SOCKS 代理，无需建隧道"}
    if p["host"] not in ("127.0.0.1", "localhost", "::1"):
        return {"ok": True, "started": False, "detail": "远程代理，无需建隧道"}
    if _port_open(p["host"], p["port"]):
        return {"ok": True, "started": False, "detail": f"端口 {p['port']} 已在监听"}
    ssh_bin = shutil.which("ssh") or r"C:\Windows\System32\OpenSSH\ssh.exe"
    host = str(xcfg(cfg).get("ssh_host") or "lan-old")
    if not Path(ssh_bin).is_file() and not shutil.which("ssh"):
        return {"ok": False, "started": False, "error": "找不到 ssh 可执行文件"}
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen(
            [ssh_bin, "-o", "ConnectTimeout=10", "-o", "BatchMode=yes",
             "-N", "-D", f"{p['host']}:{p['port']}", host],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    except Exception as e:
        return {"ok": False, "started": False, "error": f"启动 SSH 隧道失败：{e}"}
    deadline = time.time() + 5
    while time.time() < deadline:
        if _port_open(p["host"], p["port"]):
            return {"ok": True, "started": True, "detail": f"已启动 SSH 隧道 {p['host']}:{p['port']} -> {host}"}
        time.sleep(0.4)
    return {"ok": False, "started": True, "error": f"SSH 隧道端口 {p['port']} 未就绪"}


def _curl_get(url: str, proxy: str = "", timeout: int = 15, want_status: bool = False):
    args = [_curl_bin(), "-sS", "-m", str(timeout)]
    if proxy:
        args += ["-x", _curl_proxy_url(proxy)]
    if want_status:
        args += ["-o", "NUL" if os.name == "nt" else "/dev/null", "-w", "%{http_code}"]
    args.append(url)
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 8)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def check_account(cfg: dict, aid: int) -> dict:
    """检测账号当前代理出口 IP、x.com 连通性并写回数据库。"""
    conn = store.connect(cfg=cfg)
    try:
        acc = store.get_account(conn, aid)
        if not acc:
            return {"ok": False, "error": "账号不存在"}
        proxy = str(acc.get("proxy_server") or "").strip()
        t0 = time.time()
        err = ""
        ip = country = ""
        x_status = 0
        if proxy:
            tun = ensure_proxy_tunnel(cfg, proxy)
            if not tun.get("ok"):
                err = tun.get("error") or "代理不可用"
        if not err:
            try:
                rc, out, se = _curl_get("https://ipinfo.io/json", proxy, timeout=15)
                if rc == 0 and out:
                    try:
                        info = json.loads(out)
                        ip = str(info.get("ip") or "")
                        country = str(info.get("city") or "") + (", " + info.get("country") if info.get("country") else "")
                        country = country.strip(", ")
                    except Exception:
                        err = f"出口信息解析失败：{out[:100]}"
                else:
                    err = se or f"代理出口检测失败（curl rc={rc}）"
            except Exception as e:
                err = f"代理出口检测异常：{e}"
        if not err:
            try:
                rc, out, se = _curl_get("https://x.com/", proxy, timeout=15, want_status=True)
                try:
                    x_status = int(out.splitlines()[-1]) if out else 0
                except Exception:
                    x_status = 0
                if rc != 0 or x_status == 0:
                    err = se or f"x.com 不可达（curl rc={rc}）"
            except Exception as e:
                err = f"x.com 检测异常：{e}"
        ms = int((time.time() - t0) * 1000)
        ok = 1 if (not err and x_status in (200, 301, 302, 403)) else 0
        store.update_account(
            conn, aid, last_check_at=store.now_str(), last_check_ok=ok,
            last_check_ip=ip, last_check_country=country, last_check_x=x_status,
            last_check_latency_ms=ms, last_check_error=err)
        return {"ok": bool(ok), "ip": ip, "country": country, "x_status": x_status,
                "latency_ms": ms, "error": err, "account": store.get_account(conn, aid)}
    finally:
        conn.close()


def open_account_window(cfg: dict, aid: int, url: str = "") -> dict:
    """用该账号的独立 profile + 代理打开 Chrome 窗口（默认打开 X 首页）。"""
    conn = store.connect(cfg=cfg)
    try:
        acc = store.get_account(conn, aid)
        if not acc:
            return {"ok": False, "error": "账号不存在"}
        xc = xcfg(cfg)
        chrome = str(xc.get("chrome_path") or "")
        if not Path(chrome).is_file():
            return {"ok": False, "error": f"找不到 Chrome：{chrome}"}
        profile = _abs_profile(cfg, str(acc.get("profile_dir") or ""))
        if not profile:
            return {"ok": False, "error": "该账号还没配置本地 profile 目录"}
        Path(profile).mkdir(parents=True, exist_ok=True)
        proxy = str(acc.get("proxy_server") or "").strip()
        if proxy:
            tun = ensure_proxy_tunnel(cfg, proxy)
            if not tun.get("ok"):
                return {"ok": False, "error": tun.get("error") or "代理隧道启动失败"}
        target = str(url or "").strip() or str(xc.get("home_url") or "https://x.com/home")
        if target == "compose":
            target = str(xc.get("compose_url") or "https://x.com/compose/post")
        args = [chrome, f"--user-data-dir={profile}", f"--window-position=180,70",
                f"--window-size=1280,860", "--new-window"]
        if proxy and not proxy.startswith("system://"):
            args.append(f"--proxy-server={proxy}")
        args.append(target)
        try:
            kwargs = {}
            if os.name == "nt":
                kwargs["creationflags"] = 0x00000008 | 0x00000200
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        except Exception as e:
            return {"ok": False, "error": f"启动 Chrome 失败：{e}"}
        return {"ok": True, "pid": int(proc.pid), "url": target, "profile_dir": profile,
                "proxy_server": proxy}
    finally:
        conn.close()


# ---------------- 养号 ----------------

def warmup_log(cfg: dict, body: dict) -> dict:
    aid = int(body.get("account_id") or 0)
    action = str(body.get("action") or "browse")
    note = str(body.get("note") or "")
    if not aid:
        return {"ok": False, "error": "缺少账号"}
    conn = store.connect(cfg=cfg)
    try:
        if not store.get_account(conn, aid):
            return {"ok": False, "error": "账号不存在"}
        lid = store.add_warmup_log(conn, aid, action, note)
        return {"ok": True, "id": lid, "logs": store.list_warmup_logs(conn, aid, 50)}
    finally:
        conn.close()


def warmup_stage(cfg: dict, body: dict) -> dict:
    aid = int(body.get("account_id") or 0)
    conn = store.connect(cfg=cfg)
    try:
        acc = store.get_account(conn, aid)
        if not acc:
            return {"ok": False, "error": "账号不存在"}
        if "stage" in body:
            stage = int(body.get("stage") or 1)
        else:
            stage = int(acc.get("warmup_stage") or 1) + 1
        stage = max(1, min(4, stage))
        store.update_account(conn, aid, warmup_stage=stage)
        return {"ok": True, "account": store.get_account(conn, aid)}
    finally:
        conn.close()


def delete_log(cfg: dict, lid: int) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        return {"ok": store.delete_warmup_log(conn, lid)}
    finally:
        conn.close()


# ---------------- 推文 ----------------

def save_tweet(cfg: dict, body: dict) -> dict:
    content = str(body.get("content") or "").strip()
    if not content:
        return {"ok": False, "error": "推文正文不能为空"}
    if len(content) > 280 and not body.get("allow_long"):
        return {"ok": False, "error": f"正文 {len(content)} 字，超过 X 单条 280 字上限"}
    conn = store.connect(cfg=cfg)
    try:
        tid = int(body.get("id") or 0)
        status = str(body.get("status") or "draft")
        if status not in ("draft", "queued", "published", "failed"):
            status = "draft"
        data = {
            "account_id": int(body.get("account_id") or 0),
            "content": content,
            "scheduled_at": str(body.get("scheduled_at") or ""),
            "status": status,
            "note": str(body.get("note") or ""),
        }
        if tid:
            if not store.get_tweet(conn, tid):
                return {"ok": False, "error": "推文不存在"}
        else:
            data["created_at"] = store.now_str()
        tid = store.save_tweet(conn, {"id": tid, **data} if tid else data)
        return {"ok": True, "tweet": store.get_tweet(conn, tid)}
    finally:
        conn.close()


def tweet_status(cfg: dict, body: dict) -> dict:
    tid = int(body.get("id") or 0)
    status = str(body.get("status") or "")
    if status not in ("draft", "queued", "published", "failed"):
        return {"ok": False, "error": "状态不合法"}
    conn = store.connect(cfg=cfg)
    try:
        tw = store.get_tweet(conn, tid)
        if not tw:
            return {"ok": False, "error": "推文不存在"}
        patch = {"status": status}
        if status == "published":
            patch["published_at"] = str(body.get("published_at") or store.now_str())
            patch["tweet_url"] = str(body.get("tweet_url") or tw.get("tweet_url") or "")
            patch["error"] = ""
        elif status == "failed":
            patch["error"] = str(body.get("error") or tw.get("error") or "")
        elif status == "queued":
            if body.get("scheduled_at") is not None:
                patch["scheduled_at"] = str(body.get("scheduled_at") or "")
            patch["error"] = ""
        elif status == "draft":
            patch["error"] = ""
        store.save_tweet(conn, {"id": tid, **patch})
        return {"ok": True, "tweet": store.get_tweet(conn, tid)}
    finally:
        conn.close()


def delete_tweet(cfg: dict, tid: int) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        return {"ok": store.delete_tweet(conn, tid)}
    finally:
        conn.close()
