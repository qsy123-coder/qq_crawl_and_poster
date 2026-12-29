# -*- coding: utf-8 -*-
"""便携 QQ / NapCat 的启停、账号切换与状态检查。"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.error
import urllib.request
import threading
import time
from pathlib import Path

from .merged_core import OneBot, OneBotError

ROOT = Path(__file__).resolve().parent.parent
_LOCK = threading.Lock()
_DEFAULT_DIR = ROOT / "vendor" / "snowcat" / "qqportable"

# 同一时刻便携 QQ 只能在线一个账号：MOD 群发等批量任务执行期间持有独占租约，
# 合并记录排期/投递看到租约就让路，避免中途被切号打断。
_EXCLUSIVE = {"owner": "", "until": 0.0}
_OP_LOCK = threading.Lock()


def set_exclusive(owner: str, ttl: float = 180.0) -> None:
    _EXCLUSIVE["owner"] = str(owner or "")
    _EXCLUSIVE["until"] = time.time() + max(1.0, float(ttl))


def clear_exclusive(owner: str | None = None) -> None:
    if owner is None or _EXCLUSIVE.get("owner") == owner:
        _EXCLUSIVE["owner"] = ""
        _EXCLUSIVE["until"] = 0.0


def exclusive_owner() -> str:
    if time.time() < float(_EXCLUSIVE.get("until") or 0):
        return str(_EXCLUSIVE.get("owner") or "")
    return ""


def begin_op(owner: str, wait: float = 0.0, ttl: float = 300.0) -> bool:
    """占用便携 QQ 操作权（跨切号+发送全程）。wait>0 时等待最多 wait 秒。"""
    got = _OP_LOCK.acquire(timeout=wait) if wait > 0 else _OP_LOCK.acquire(blocking=False)
    if got:
        set_exclusive(owner, ttl=ttl)
    return got


def end_op(owner: str) -> None:
    clear_exclusive(owner)
    try:
        if _OP_LOCK.locked():
            _OP_LOCK.release()
    except RuntimeError:
        pass


def op_busy() -> bool:
    return _OP_LOCK.locked() or bool(exclusive_owner())

# 发布台是 pythonw 无控制台的，子进程默认会各弹一个黑窗口；
# CREATE_NO_WINDOW 把控制台彻底屏蔽掉。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_RUN_CACHE = {"t": 0.0, "v": 0}


def onebot_config(cfg: dict) -> dict:
    """地址优先 config.yaml（固定 3001，和旧 NapCat 隔离）；token 优先 config.json。

    只读 config.json 会被 setup_napcat.py 之类的脚本改回去（它默认写 3000 + 随机 token），
    所以 base_url 以 config.yaml 的 merged.onebot.base_url 为准。
    """
    m = (cfg.get("merged") or {}).get("onebot") or {}
    d = {}
    p = ROOT / "config.json"
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8")) or {}
        except Exception:
            d = {}
    base = str(m.get("base_url") or d.get("base_url") or "http://127.0.0.1:3001")
    token = str(m.get("token") or d.get("token") or "")
    return {"base_url": base, "token": token}


def client(cfg: dict, timeout: float = 8.0) -> OneBot:
    c = onebot_config(cfg)
    return OneBot(c["base_url"], c.get("token", ""), timeout=timeout,
                  # 403 = token 不符：重新读一次 config.json 再试
                  token_reload=lambda: onebot_config(cfg).get("token", ""))


def sync_tokens(cfg: dict) -> list[str]:
    """把 config.json 的 token 同步到所有 onebot11_*.json。

    403 的唯一来源是 NapCat 的 token 校验失败；setup_napcat.py 每次都会随机生成
    新 token 且默认只改一个账号的配置，切号后就会长期 403。启动/切号前统一同步。
    """
    tok = str(onebot_config(cfg).get("token") or "")
    if not tok:
        return []
    changed: list[str] = []
    d = napcat_dir(cfg) / "config"
    if not d.is_dir():
        return changed
    for p in d.glob("onebot11_*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        srv = ((data.get("network") or {}).get("httpServers") or [])
        diff = False
        for s in srv:
            if str(s.get("token") or "") != tok:
                s["token"] = tok
                diff = True
        if diff:
            try:
                p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                changed.append(p.name)
            except Exception:
                pass
    return changed


def napcat_dir(cfg: dict) -> Path:
    d = (cfg.get("merged") or {}).get("napcat_dir")
    return Path(d) if d else _DEFAULT_DIR


def qq_running(force: bool = False) -> int:
    """当前 QQ.exe 进程数。中文系统 tasklist 输出不可靠，用 PowerShell 计数；
    带 3 秒缓存，避免界面轮询每次都起一个进程（之前就是它一直在闪黑框）。"""
    now = time.time()
    if not force and now - _RUN_CACHE["t"] < 3:
        return _RUN_CACHE["v"]
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-Process QQ -ErrorAction SilentlyContinue | Measure-Object).Count"],
            capture_output=True, text=True, timeout=15, creationflags=_NO_WINDOW).stdout
        n = int((out or "0").strip() or 0)
    except Exception:
        n = 0
    _RUN_CACHE.update(t=now, v=n)
    return n


def _qq_commandline_uins() -> list[str]:
    """当前运行中的 QQ.exe 命令行里 `-q <uin>` 的账号列表。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='QQ.exe'\" | "
             "ForEach-Object { $_.CommandLine }"],
            capture_output=True, text=True, timeout=15,
            creationflags=_NO_WINDOW).stdout or ""
        return re.findall(r"-q\s+(\d{5,15})", out)
    except Exception:
        return []


def status(cfg: dict) -> dict:
    ob = client(cfg)
    info = {}
    packet = False
    online = False
    try:
        info = ob.login_info() or {}
        online = bool(info.get("user_id"))
    except OneBotError:
        pass
    if online:
        packet = ob.packet_ok()
    return {
        "running": qq_running() > 0,
        "online": online,
        "uin": str(info.get("user_id") or ""),
        "nickname": info.get("nickname") or "",
        "packet": packet,
        "port": onebot_config(cfg)["base_url"],
        "napcat_dir": str(napcat_dir(cfg)),
    }


def stop(cfg: dict) -> dict:
    """结束便携 QQ 并等账号真正离线（释放给手机/电脑登录）。"""
    subprocess.run(["taskkill", "/F", "/IM", "QQ.exe", "/T"],
                   capture_output=True, timeout=20, creationflags=_NO_WINDOW)
    time.sleep(2)
    ob = client(cfg, timeout=3)
    deadline = time.time() + 12
    while time.time() < deadline:
        try:
            info = ob.login_info() or {}
            if not info.get("user_id"):
                break
        except OneBotError:
            break
        time.sleep(1)
    st = status(cfg)
    st["released"] = not st.get("online")
    if not st["released"]:
        st["hint"] = "OneBot 仍在线，可能还有残留 QQ 进程，必要时手动结束 QQ.exe"
    return st


def _webui_quick_uins(cfg: dict):
    """Return NapCat quick-login account list from the running WebUI, or None."""
    try:
        p = napcat_dir(cfg) / "config" / "webui.json"
        if not p.is_file():
            return None
        info = json.loads(p.read_text(encoding="utf-8")) or {}
        port = int(info.get("port") or 6099)
        tok = str(info.get("token") or "")
        if not tok:
            return None
        h = hashlib.sha256((tok + ".napcat").encode()).hexdigest()
        base = f"http://127.0.0.1:{port}/api"
        req = urllib.request.Request(base + "/auth/login",
                                     data=json.dumps({"hash": h}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as r:
            d = json.loads(r.read().decode("utf-8"))
        cred = (d.get("data") or {}).get("Credential")
        if not cred:
            return None
        req = urllib.request.Request(base + "/QQLogin/GetQuickLoginList",
                                     data=b"{}",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer " + str(cred)})
        with urllib.request.urlopen(req, timeout=2) as r:
            d2 = json.loads(r.read().decode("utf-8"))
        if d2.get("code") != 0:
            return None
        return [str(x) for x in (d2.get("data") or [])]
    except Exception:
        return None


def _webui_creds(cfg: dict, timeout: float = 3.0):
    """Return (port, Credential) for the running NapCat WebUI, or (None, None)."""
    try:
        p = napcat_dir(cfg) / "config" / "webui.json"
        if not p.is_file():
            return None, None
        info = json.loads(p.read_text(encoding="utf-8")) or {}
        port = int(info.get("port") or 6099)
        tok = str(info.get("token") or "")
        if not tok:
            return None, None
        h = hashlib.sha256((tok + ".napcat").encode()).hexdigest()
        base = f"http://127.0.0.1:{port}/api"
        req = urllib.request.Request(base + "/auth/login",
                                     data=json.dumps({"hash": h}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        cred = (d.get("data") or {}).get("Credential")
        if not cred:
            return None, None
        return port, str(cred)
    except Exception:
        return None, None


def _webui_call(cfg: dict, path: str, body=None, timeout: float = 5.0) -> dict:
    port, cred = _webui_creds(cfg, timeout=min(2.5, timeout))
    if not port or not cred:
        raise RuntimeError("WebUI 未就绪")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api{path}",
        data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cred})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            raise RuntimeError(f"WebUI HTTP {e.code}")


_QR_PNG_CACHE = {"url": "", "png": ""}


def _qr_png_b64(qrcode: str) -> str:
    """Render NapCat's QQ login QR content into a PNG data URL."""
    qrcode = str(qrcode or "").strip()
    if not qrcode:
        return ""
    if _QR_PNG_CACHE.get("url") == qrcode:
        return _QR_PNG_CACHE.get("png") or ""
    try:
        import base64
        import io
        import segno
        buf = io.BytesIO()
        segno.make(qrcode, error="m").save(buf, kind="png", scale=6, border=4)
        png = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        png = ""
    _QR_PNG_CACHE.update(url=qrcode, png=png)
    return png


def qr_launch(cfg: dict, uin: str, wait: float = 20.0) -> dict:
    """Restart portable QQ into QR-login mode for uin (without waiting for online).

    Unlike start(), this returns as soon as SnowCat injection + WebUI are ready,
    leaving the QQ process waiting for the user to scan the QR shown in the page.
    """
    uin = str(uin or "").strip()
    if not uin:
        return {"ok": False, "error": "缺少登录账号 uin"}
    d = napcat_dir(cfg)
    exe = d / "QQ.exe"
    if not exe.is_file():
        return {"ok": False, "error": f"找不到 {exe}"}

    def _boot_txt() -> str:
        try:
            return (d / "nc-boot.log").read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""

    with _LOCK:
        try:
            sync_tokens(cfg)
        except Exception:
            pass
        st0 = status(cfg)
        if st0.get("online") and str(st0.get("uin")) == uin:
            return {"ok": True, "online": True, "already": True, **st0}
        running = qq_running(force=True) > 0
        if running and _boot_txt() and uin in _qq_commandline_uins():
            if "napcat imported ok" in _boot_txt():
                return {"ok": True, "online": False, "reused": True, "uin": uin,
                        "message": "QQ 已在扫码登录状态"}
        last = ""
        for attempt in (1, 2, 3):
            if qq_running(force=True) > 0:
                subprocess.run(["taskkill", "/F", "/IM", "QQ.exe", "/T"],
                               capture_output=True, timeout=20, creationflags=_NO_WINDOW)
            for _ in range(40):
                if qq_running(force=True) == 0:
                    break
                time.sleep(0.5)
            time.sleep(2.0 if attempt == 1 else 8.0)
            try:
                (d / "nc-boot.log").unlink(missing_ok=True)
            except Exception:
                pass
            subprocess.Popen([str(exe), "--enable-logging", "-q", uin], cwd=str(d),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            t0 = time.time()
            launched = False
            while time.time() - t0 < wait:
                time.sleep(0.8)
                n = qq_running(force=True)
                if n == 0 and time.time() - t0 > 3:
                    last = "启动即退出（单实例锁未释放或 QQ 进程退出）"
                    break
                if n > 0 and "napcat imported ok" in _boot_txt():
                    _port, cred = _webui_creds(cfg, timeout=1.0)
                    if cred:
                        launched = True
                        break
                    last = "QQ 已注入，等待 WebUI 就绪"
                elif n > 0:
                    last = "正在等待 SnowCat 注入"
            if launched:
                log = __import__("logging").getLogger("qq_feed.napcat")
                log.info("便携 QQ 已进入扫码登录模式：%s", uin)
                return {"ok": True, "online": False, "launched": True, "uin": uin}
            if attempt < 3:
                continue
        return {"ok": False,
                "error": f"便携 QQ 启动失败：{last or '等待注入超时'}（已重试 3 次）；"
                         f"可查看 {d / 'nc-boot.log'} 后重试"}


def qr_status(cfg: dict, uin: str) -> dict:
    """Current QR-login state for uin, with rendered QR PNG (data URL)."""
    uin = str(uin or "").strip()
    st = status(cfg)
    if st.get("online"):
        if str(st.get("uin")) == uin:
            return {"ok": True, "online": True, "uin": uin,
                    "nickname": st.get("nickname") or "",
                    "packet": bool(st.get("packet")), "running": True,
                    "phase": "online", "message": "登录成功"}
        return {"ok": True, "online": False, "running": True, "uin": uin,
                "other_online": str(st.get("uin") or ""), "phase": "other_online",
                "qr_png": "", "qrcode": "",
                "message": f"当前在线的是 {st.get('uin')}，需要扫码登录 {uin}"}
    if not st.get("running"):
        return {"ok": True, "online": False, "running": False, "uin": uin,
                "phase": "offline", "qr_png": "", "qrcode": "",
                "message": "便携 QQ 未运行，点击「重启并获取二维码」启动"}
    try:
        run_uins = _qq_commandline_uins()
    except Exception:
        run_uins = []
    if run_uins and uin not in run_uins:
        return {"ok": True, "online": False, "running": True, "uin": uin,
                "running_uin": run_uins[0], "phase": "other_running",
                "qr_png": "", "qrcode": "",
                "message": f"当前启动的是 {run_uins[0]}，请切到该账号扫码，或重启便携 QQ"}
    try:
        j = _webui_call(cfg, "/QQLogin/CheckLoginStatus", {}, timeout=4.0)
    except Exception as e:
        return {"ok": True, "online": False, "running": True, "uin": uin,
                "phase": "starting", "qr_png": "", "qrcode": "",
                "message": "QQ 已启动，正在等待登录界面就绪…",
                "detail": str(e)[:160]}
    data = j.get("data") or {}
    phase = str(data.get("loginPhase") or "")
    err = str(data.get("loginError") or "")
    if data.get("isLogin"):
        st2 = status(cfg)
        if st2.get("online") and str(st2.get("uin")) == uin:
            return {"ok": True, "online": True, "uin": uin,
                    "nickname": st2.get("nickname") or "",
                    "packet": bool(st2.get("packet")), "running": True,
                    "phase": "online", "message": "登录成功"}
        return {"ok": True, "online": False, "running": True, "uin": uin,
                "phase": "logging_in", "qr_png": "", "qrcode": "",
                "message": "已扫码，正在初始化登录…"}
    qrurl = str(data.get("qrcodeurl") or "")
    if not qrurl:
        try:
            gj = _webui_call(cfg, "/QQLogin/GetQQLoginQrcode", {}, timeout=4.0)
            qrurl = str((gj.get("data") or {}).get("qrcode") or "")
            if gj.get("code") not in (0, None) and not qrurl:
                err = err or str(gj.get("message") or "")
        except Exception as e:
            err = err or str(e)[:160]
    phase_msg = {
        "qrcode": "请用手机 QQ 扫码登录",
        "qrcode_scanned": "已扫码，请在手机上确认登录",
        "initializing": "已确认，正在初始化登录…",
    }.get(phase, "")
    msg = err or phase_msg or ("请用手机 QQ 扫码登录" if qrurl else "正在获取二维码…")
    return {"ok": True, "online": False, "running": True, "uin": uin,
            "phase": phase or ("qrcode" if qrurl else "waiting"),
            "qrcode": qrurl, "qr_png": _qr_png_b64(qrurl),
            "login_error": err, "message": msg}


def qr_refresh(cfg: dict) -> dict:
    """Ask NapCat WebUI to refresh the currently displayed login QR."""
    try:
        j = _webui_call(cfg, "/QQLogin/RefreshQRcode", {}, timeout=10.0)
        if j.get("code") not in (0, None):
            return {"ok": False, "error": str(j.get("message") or "刷新二维码失败")}
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def start(cfg: dict, uin: str, wait: float = 50.0, allow_qr: bool = False) -> dict:
    """结束现有 QQ，启动便携端并等待 OneBot 就绪。"""
    uin = str(uin)
    d = napcat_dir(cfg)
    exe = d / "QQ.exe"
    if not exe.is_file():
        return {"ok": False, "error": f"找不到 {exe}"}
    with _LOCK:
        try:
            changed = sync_tokens(cfg)
            if changed:
                import logging as _lg
                _lg.getLogger("qq_feed.napcat").info("已同步 OneBot token：%s", changed)
        except Exception:
            pass
        # 该账号的 QQ 已经以 -q <uin> 启动但还没登录（停在扫码页）：不要 taskkill 重建，
        # 否则每次排期重试都会刷新二维码，用户永远扫不上；这里只等待扫码完成。
        try:
            st0 = status(cfg)
        except Exception:
            st0 = {}
        if st0.get("online") and str(st0.get("uin")) == str(uin):
            return {"ok": True, **st0}
        if qq_running(force=True) > 0 and str(uin) in _qq_commandline_uins():
            try:
                boot_txt0 = (d / "nc-boot.log").read_text(encoding="utf-8", errors="ignore")
            except Exception:
                boot_txt0 = ""
            # 只有 SnowCat 注入成功（日志含 napcat imported ok）才说明进程在等扫码；
            # 若注入失败（无日志）继续走下面的 kill + 重启流程，避免永远卡在等待。
            if "napcat imported ok" in boot_txt0:
                ob0 = client(cfg, timeout=5)
                last = "QQ 进程已启动但未登录（等待扫码）"
                deadline0 = time.time() + wait
                while time.time() < deadline0:
                    time.sleep(1)
                    try:
                        info0 = ob0.login_info() or {}
                        if str(info0.get("user_id")) == str(uin):
                            return {"ok": True, **status(cfg)}
                    except OneBotError as e:
                        last = str(e)
                return {"ok": False, "error": f"等待超时：{last}（QQ 进程已启动但没登录；如果登录态失效，需要在弹出的 QQ 窗口扫码，扫码后会自动继续）"}
        # 便携 QQ 正以另一个账号停在扫码页时不要杀掉它（否则用户刚打开的二维码失效）
        if not allow_qr and not st0.get("online") and qq_running(force=True) > 0:
            run_uins = _qq_commandline_uins()
            if run_uins and str(uin) not in run_uins:
                try:
                    boot_txt = (d / "nc-boot.log").read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    boot_txt = ""
                if "napcat imported ok" in boot_txt:
                    return {"ok": False,
                            "error": f"便携 QQ 当前正在等待 {run_uins[0]} 扫码登录；"
                                     f"请先在「扫码登录」里完成扫码（或关闭/重启），再切换到 {uin}"}
        if not allow_qr and qq_running(force=True) > 0:
            ql = _webui_quick_uins(cfg)
            if ql is not None and str(uin) not in ql:
                return {"ok": False,
                        "error": f"账号 {uin} 不在快速登录列表（当前可快速登录：{','.join(ql) or '无'}），"
                                 f"需要先用便携 QQ 扫码登录该账号后再试"}
        last = ""
        delays = {1: 2.0, 2: 8.0, 3: 12.0}
        for attempt in (1, 2, 3):
            subprocess.run(["taskkill", "/F", "/IM", "QQ.exe", "/T"],
                           capture_output=True, timeout=20, creationflags=_NO_WINDOW)
            # 等进程真正退出；taskkill 结束后仍有 1~2 秒的收尸窗口，
            # 太早启动会命中单实例锁，新进程直接退出、注入不生效（踩过）。
            for _ in range(40):
                if qq_running(force=True) == 0:
                    break
                time.sleep(0.5)
            time.sleep(delays.get(attempt, 10.0))
            try:
                (d / "nc-boot.log").unlink(missing_ok=True)
            except Exception:
                pass
            subprocess.Popen([str(exe), "--enable-logging", "-q", uin], cwd=str(d),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            ob = client(cfg, timeout=5)
            deadline = time.time() + wait
            launched = time.time()
            while time.time() < deadline:
                time.sleep(1)
                try:
                    info = ob.login_info() or {}
                    if str(info.get("user_id")) == uin:
                        return {"ok": True, **status(cfg)}
                    last = f"当前登录 {info.get('user_id') or '无'}"
                except OneBotError as e:
                    last = str(e)
                # 起得太早会命中单实例锁、进程秒退：发现没进程就直接进下一轮重试，别干等
                if time.time() - launched > 4 and qq_running(force=True) == 0:
                    last = "启动即退出（单实例锁未释放）"
                    break
                # 进程活着但 6 秒内 SnowCat 没写出注入成功日志：直接重试，别死等 50 秒
                if time.time() - launched > 6 and qq_running(force=True) > 0:
                    try:
                        boot_txt = (d / "nc-boot.log").read_text(encoding="utf-8", errors="ignore")
                    except Exception:
                        boot_txt = ""
                    if "napcat imported ok" not in boot_txt:
                        last = "注入未生效（无 nc-boot.log / napcat imported ok）"
                        break
            # 前两次失败后重启重试，第三次仍失败才返回
            if attempt < 3:
                continue
        hint = ""
        if qq_running() > 0:
            hint = "（QQ 进程已启动但没登录；如果登录态失效，需要在弹出的 QQ 窗口扫码，扫码后会自动继续）"
        return {"ok": False, "error": f"等待超时：{last}{hint}"}


def switch(cfg: dict, uin: str) -> dict:
    st = status(cfg)
    if st.get("online") and st.get("uin") == str(uin):
        return {"ok": True, **st}
    return start(cfg, uin)


def ensure_account(cfg: dict, uin: str) -> tuple[bool, str]:
    st = status(cfg)
    if st.get("online") and st.get("uin") == str(uin):
        return True, ""
    return False, f"当前登录 {st.get('uin') or '无'}，请先切换到 {uin}"
