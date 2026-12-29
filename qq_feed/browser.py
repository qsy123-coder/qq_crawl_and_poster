# -*- coding: utf-8 -*-
"""Playwright 持久化浏览器上下文（登录态保存在独立 profile 目录）。"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from playwright.sync_api import BrowserContext, Playwright, sync_playwright

log = logging.getLogger("qq_feed.browser")

HOME = "https://pd.qq.com/"

# 登录 cookie 额外落盘一份：Chromium 关闭时可能丢弃 session cookie，
# 重启/关机后就“掉登录”。这里把 skey/p_skey 等以 180 天有效期存 JSON，
# 每次启动先注入，配合每 2 小时的登录检测让服务端续期，基本不用重复扫码。
AUTH_DIR = Path(__file__).resolve().parent.parent / "data" / "auth"
_PROFILE_UIN_RE = re.compile(r"profile_(\d{5,12})")


def profile_key(profile_dir: str | Path, uin: str = "") -> str:
    if uin:
        return str(uin).strip()
    m = _PROFILE_UIN_RE.search(Path(profile_dir).name)
    return m.group(1) if m else ""


def save_auth(ctx: BrowserContext, key: str) -> int:
    """把当前上下文的 qq.com cookie 落盘（session cookie 补 180 天有效期）。"""
    key = (key or "").strip()
    if not key:
        return 0
    try:
        cookies = []
        now = int(time.time())
        for c in ctx.cookies():
            c = dict(c)
            dom = c.get("domain") or ""
            if "qq.com" not in dom and "qq.cn" not in dom:
                continue
            if not c.get("expires") or c["expires"] <= 0:
                c["expires"] = now + 180 * 86400
            cookies.append(c)
        if not cookies:
            return 0
        AUTH_DIR.mkdir(parents=True, exist_ok=True)
        p = AUTH_DIR / f"{key}.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"saved_at": now, "cookies": cookies},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
        names = {c["name"] for c in cookies}
        log.info("已保存账号 %s 的登录 cookie（%s 条，%s）", key, len(cookies),
                 "含 skey" if ("skey" in names or "p_skey" in names) else "无 skey")
        return len(cookies)
    except Exception:
        log.warning("保存登录 cookie 失败（%s）", key, exc_info=True)
        return 0


def auth_expiry(key: str) -> float:
    """落盘 cookie 里登录票据（p_skey/pt4_token/skey）的最晚到期时间戳。"""
    key = (key or "").strip()
    if not key:
        return 0.0
    try:
        d = json.loads((AUTH_DIR / f"{key}.json").read_text(encoding="utf-8"))
    except Exception:
        return 0.0
    want = ("p_skey", "pt4_token", "skey")
    vals = [float(c.get("expires") or 0) for c in (d.get("cookies") or [])
            if c.get("name") in want]
    return max(vals or [0.0])


def restore_auth(ctx: BrowserContext, key: str) -> int:
    """启动时注入上次保存的 cookie；返回注入条数。"""
    key = (key or "").strip()
    if not key:
        return 0
    p = AUTH_DIR / f"{key}.json"
    if not p.is_file():
        return 0
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        cookies = data.get("cookies") or []
        if not cookies:
            return 0
        # 过期的 cookie 不注入，避免把页面带进死循环
        now = time.time()
        live = [c for c in cookies if (c.get("expires") or 0) > now]
        if not live:
            return 0
        ctx.add_cookies(live)
        log.info("已注入账号 %s 的登录 cookie（%s 条）", key, len(live))
        return len(live)
    except Exception:
        log.warning("注入登录 cookie 失败（%s）", key, exc_info=True)
        return 0

_STEALTH = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN','zh']});
Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
window.chrome = window.chrome || {runtime: {}};
"""


def parse_proxy(proxy: str) -> dict | None:
    """把 http://127.0.0.1:7891 或 socks5://user:pass@host:port 转成 Playwright proxy。"""
    proxy = str(proxy or "").strip()
    if not proxy:
        return None
    raw = proxy if "://" in proxy else "http://" + proxy
    try:
        u = urllib.parse.urlparse(raw)
        if not u.hostname:
            return None
        scheme = (u.scheme or "http").lower()
        port = u.port or (1080 if scheme.startswith("socks") else 8080)
        out = {"server": f"{scheme}://{u.hostname}:{port}"}
        if u.username:
            out["username"] = urllib.parse.unquote(u.username)
        if u.password:
            out["password"] = urllib.parse.unquote(u.password)
        return out
    except Exception:
        return None


def tcp_check_proxy(proxy: str, timeout: float = 3.0) -> tuple[bool, str]:
    """只做本地 TCP 连通性检查，不发业务请求。"""
    raw = str(proxy or "").strip()
    if not raw:
        return True, ""
    u = urllib.parse.urlparse(raw if "://" in raw else "http://" + raw)
    host = u.hostname
    port = u.port or (1080 if (u.scheme or "").startswith("socks") else 8080)
    if not host:
        return False, "代理地址格式不对"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
        return True, ""
    except Exception as e:
        return False, str(e)[:120]


def probe_egress(ctx: BrowserContext, timeout_ms: int = 8000) -> tuple[str, str]:
    """通过当前上下文访问 ipify，返回 (出口 IP, 错误信息)。"""
    page = None
    try:
        page = ctx.new_page()
        page.goto("https://api.ipify.org?format=json",
                  wait_until="domcontentloaded", timeout=timeout_ms)
        txt = page.locator("body").inner_text(timeout=3000).strip()
        d = json.loads(txt)
        return str(d.get("ip") or "").strip(), ""
    except Exception as e:
        return "", str(e)[:160]
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass


def launch(cfg: dict, headless: bool | None = None,
           profile_dir: str | Path | None = None,
           offscreen: bool = False, uin: str = "", proxy: str = "",
           use_fp: bool | None = None, restore: bool = True,
           slow_mo: int | None = None) -> tuple[Playwright, BrowserContext]:
    """profile_dir 缺省用 browser.profile_dir；多账号时传各自的目录。

    offscreen=True 时用「有头但窗口挪到屏幕外」的模式：pd.qq.com 的
    TEO/gcaptcha 挑战会识别 headless，headless 下页面永远停在挑战页；
    有头模式 2 秒就能过，窗口放到 -32000 不可见。
    proxy 非空时走该账号固定出口；同时注入账号级指纹（viewport/UA/硬件/
    WebGL/Canvas/WebRTC），见 qq_feed/fingerprint.py。
    """
    bcfg = cfg["browser"]
    profile = Path(profile_dir or bcfg["profile_dir"])
    profile.mkdir(parents=True, exist_ok=True)
    key = profile_key(profile, uin)
    fp = None
    want_fp = bcfg.get("fingerprint", True) if use_fp is None else use_fp
    if key and want_fp:
        try:
            from . import fingerprint as fpm
            fp = fpm.get_fingerprint(cfg, key)
        except Exception:
            log.warning("生成/读取指纹失败（%s）", key, exc_info=True)
    pproxy = parse_proxy(proxy)
    args = ["--disable-blink-features=AutomationControlled",
            "--disable-features=IsolateOrigins,site-per-process",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--mute-audio"]
    # 有代理时必须走代理，绝不加 --no-proxy-server；WebRTC 只走代理 UDP
    if pproxy:
        args += ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                 "--webrtc-ip-handling-policy=disable_non_proxied_udp"]
    elif bcfg.get("no_proxy", True):
        args += ["--no-proxy-server", "--disable-quic"]
    if offscreen:
        args += ["--window-position=-32000,-32000", "--window-size=1280,900"]
    # 注意：launch 失败时必须停掉 pw，否则这个线程会残留一个运行中的
    # event loop，之后本线程所有 sync_playwright().start() 都会报
    # "Playwright Sync API inside the asyncio loop"，发布线程就废了。
    last_err: Exception | None = None
    for attempt in (1, 2):
        pw = sync_playwright().start()
        try:
            kwargs = dict(
                user_data_dir=str(profile),
                channel=bcfg.get("channel") or "chrome",
                headless=bcfg.get("headless", False) if headless is None else headless,
                slow_mo=bcfg.get("slow_mo_ms", 0) if slow_mo is None else int(slow_mo),
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                viewport=bcfg.get("viewport") or {"width": 1440, "height": 900},
                args=args,
                ignore_default_args=["--enable-automation"],
                timeout=int(bcfg.get("launch_timeout_ms", 45_000)),
            )
            if pproxy:
                kwargs["proxy"] = pproxy
            if fp:
                kwargs["user_agent"] = fp.get("user_agent")
                kwargs["viewport"] = fp.get("viewport") or kwargs["viewport"]
                try:
                    kwargs["device_scale_factor"] = float(fp.get("device_scale_factor") or 1)
                except (TypeError, ValueError):
                    pass
                kwargs["locale"] = fp.get("locale") or "zh-CN"
                kwargs["timezone_id"] = fp.get("timezone") or "Asia/Shanghai"
            ctx = pw.chromium.launch_persistent_context(**kwargs)
        except Exception as e:
            last_err = e
            try:
                pw.stop()
            except Exception:
                pass
            if attempt == 1 and _retryable(e):
                # 启动超时/残留进程占着 profile：清掉该 profile 的孤儿 Chrome 再重试
                try:
                    _kill_profile_chrome(profile)
                except Exception:
                    pass
                time.sleep(1.5)
                continue
            raise
        eff_headless = bcfg.get("headless", False) if headless is None else headless
        if offscreen and not eff_headless:
            try:
                for _ in range(3):
                    if _hide_offscreen_chrome():
                        break
                    time.sleep(0.2)
            except Exception:
                log.debug("隐藏屏外 Chrome 窗口失败", exc_info=True)
        ctx.add_init_script(_STEALTH)
        if fp:
            try:
                from . import fingerprint as fpm
                ctx.add_init_script(fpm.build_init_script(fp))
            except Exception:
                log.warning("注入指纹脚本失败（%s）", key, exc_info=True)
        ctx.set_default_timeout(30_000)
        if key and restore:
            restore_auth(ctx, key)
        return pw, ctx
    raise last_err  # pragma: no cover


def _hide_offscreen_chrome() -> int:
    """把跑到屏幕外的 Chrome_WidgetWin_1 窗口彻底隐藏（去掉任务栏/Alt-Tab 图标）。

    只在 offscreen 有头兜底模式下用；正常 headless_publish=true 不会创建任何窗口。
    """
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return 0
    user32 = ctypes.windll.user32
    hidden = 0
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lp):
        nonlocal hidden
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            if buf.value != "Chrome_WidgetWin_1":
                return True
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            # 只处理被挪到屏幕外的我们自己的窗口，绝不碰用户正常 Chrome
            if r.left <= -5000 or r.top <= -5000 or r.right <= -5000 or r.bottom <= -5000:
                user32.ShowWindow(hwnd, 0)  # SW_HIDE
                hidden += 1
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return hidden


def _retryable(e: Exception) -> bool:
    msg = str(e).lower()
    return any(k in msg for k in (
        "target page, context or browser has been closed",
        "browser has been closed", "targetclosed",
        "singletonlock", "processsingleton",
        "failed to launch", "profile appears to be in use",
        "timeout", "timed out",
    ))


def _kill_profile_chrome(profile: Path) -> int:
    """结束仍占用指定 profile 目录的孤儿 chrome.exe（绝不碰用户正常浏览器）。"""
    if sys.platform != "win32":
        return 0
    env = os.environ.copy()
    env["QQFEED_KILL_PROFILE"] = str(profile)
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -and "
        "$_.CommandLine.Contains($env:QQFEED_KILL_PROFILE) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
        "-ErrorAction SilentlyContinue; Write-Output $_.ProcessId }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=15, env=env,
            creationflags=0x08000000)
        ids = [x for x in (r.stdout or "").split() if x.strip().isdigit()]
        if ids:
            log.warning("清理残留 Chrome 进程（profile=%s）：%s", profile.name, ",".join(ids))
        return len(ids)
    except Exception:
        return 0


def first_page(ctx: BrowserContext):
    return ctx.pages[0] if ctx.pages else ctx.new_page()


def session_state(ctx: BrowserContext, page=None) -> str:
    """更细的登录态：in / out / unknown。

    - in：有 skey/p_skey，或编辑器已出现；
    - out：页面明确显示登录按钮（真的掉登录了）；
    - unknown：校验页/空白/网络异常 —— 不能据此判「未登录」，
      否则开机时网络没起来会被误标成掉线，进而把排期全部打乱。
    """
    try:
        names = {c["name"] for c in ctx.cookies()}
    except Exception:
        return "unknown"
    if "skey" in names or "p_skey" in names:
        return "in"
    if page is not None:
        try:
            if page.locator(".app-login__button").count():
                return "out"
            if page.locator(".editor-area, [contenteditable='true']").count():
                return "in"
            ls = page.evaluate(
                "() => { try { return localStorage.getItem('loginState'); } "
                "catch(e) { return null; } }")
            if ls and str(ls).lower() not in ("0", "false", "null", ""):
                return "in"
        except Exception:
            return "unknown"
    return "unknown"


def wait_session(ctx: BrowserContext, page, timeout: float = 15.0) -> str:
    """等校验页/SPA 渲染完再判断，避免把挑战页当成掉登录。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = session_state(ctx, page)
        if st != "unknown":
            return st
        try:
            page.wait_for_timeout(700)
        except Exception:
            time.sleep(0.7)
    return "unknown"


def login_state(ctx: BrowserContext, page=None) -> bool:
    """QQ 登录成功的可靠信号：出现 skey / p_skey cookie。"""
    names = {c["name"] for c in ctx.cookies()}
    if "skey" in names or "p_skey" in names:
        return True
    if page is not None:
        try:
            ls = page.evaluate("() => { try { return localStorage.getItem('loginState'); } catch(e) { return null; } }")
            if ls and str(ls).lower() not in ("0", "false", "null", ""):
                return True
        except Exception:
            pass
    return False


def wait_login(ctx: BrowserContext, timeout: int = 300, poll: float = 2.0) -> bool:
    page = first_page(ctx)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if login_state(ctx, page):
            return True
        time.sleep(poll)
    return False


def close(pw: Playwright, ctx: BrowserContext) -> None:
    try:
        ctx.close()
    finally:
        try:
            pw.stop()
        except Exception:
            pass
