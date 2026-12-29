# -*- coding: utf-8 -*-
"""网页端扫码登录会话。

后台线程起一次无头 Chromium（持久化 profile），打开 pd.qq.com：
- 已是登录态 → 直接 success
- 否则点「登录」，把二维码截成 PNG 常驻内存，前端轮询取图显示
- 每 45s 重截一次（ptlogin 二维码约 2 分钟过期，页面自身会换图）
- 检测到 skey/p_skey → success，关闭浏览器把登录态写回 profile

浏览器 profile 目录同一时刻只能被一个实例占用，所以由 web.App 用一把
browser_lock 串行化「扫码 / 发布 / 删除 / 检测」。
"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

from . import browser as browsemod
from . import qr as qrmod

log = logging.getLogger("qq_feed.login")

QR_REFRESH = 45.0   # 重截间隔（秒）
POLL = 2.0          # 登录态轮询间隔（秒）
TERMINAL = ("success", "timeout", "error", "cancelled")


class LoginSession:
    def __init__(self, cfg: dict, *, account: dict | None = None,
                 on_success=None, on_exit=None, timeout: float = 240.0,
                 force: bool = False, new_account: bool = False,
                 new_name: str = "", new_cap: int = 4, new_gap: int = 90):
        self.cfg = cfg
        self.account = dict(account or {})
        self.account.setdefault("uin", (cfg.get("account") or {}).get("uin", ""))
        self.timeout = float(timeout)
        # force=True：手动点「扫码」时先清掉本地旧 cookie/localStorage，强制
        # 走一次全新扫码。否则只要本地 skey/p_skey 还没到 48h 到期，会直接
        # 返回「已是登录态，无需扫码」，无法续期票据。
        self.new_account = bool(new_account)
        if self.new_account:
            self.account["uin"] = ""
            force = True
        self._force = bool(force)
        self.force = bool(force)
        self.new_name = str(new_name or "").strip()
        try:
            self.new_cap = max(1, min(100, int(new_cap or 4)))
        except (TypeError, ValueError):
            self.new_cap = 4
        try:
            self.new_gap = max(5, min(1440, int(new_gap or 90)))
        except (TypeError, ValueError):
            self.new_gap = 90
        self.new_uin = ""
        self.new_nickname = ""
        self.new_existing = False
        self.on_success = on_success
        self.on_exit = on_exit
        self.state = "idle"        # idle|starting|waiting|success|timeout|error|cancelled
        self.message = ""
        self.error = ""
        self.qr_bytes: bytes | None = None
        self.qr_ts = 0             # 毫秒时间戳，前端用作缓存键
        self.qr_source = ""
        self.qr_src = ""           # ptlogin 二维码 <img> 的 src，变化即说明换了新码
        self.qr_src_ts = 0.0
        self.deadline = 0.0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # ---------- 控制 ----------
    @property
    def running(self) -> bool:
        return self.state in ("starting", "waiting")

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return False
            self.state = "starting"
            self.message = "正在启动浏览器…"
            self.error = ""
            self.qr_bytes = None
            self.qr_ts = 0
            self.qr_source = ""
            self.qr_src = ""
            self.qr_src_ts = 0.0
            self.deadline = time.time() + self.timeout
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="qr-login", daemon=True)
            self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict:
        now = time.time()
        return {
            "state": self.state,
            "running": self.running,
            "qr_ts": self.qr_ts,
            "qr_source": self.qr_source,
            "expires_in": max(0, int(self.deadline - now)) if self.running else 0,
            "message": self.message,
            "error": self.error,
            "uin": self.account.get("uin", ""),
            "force": self._force,
            "new_account": self.new_account,
            "created_uin": self.new_uin,
            "created_existing": bool(self.new_existing),
        }

    # ---------- 新账号扫码识别 / 落库 ----------
    @staticmethod
    def _detect_uin(ctx) -> str:
        """登录成功后从 cookie（p_uin / uin / superuin / pt2gguin）识别 QQ 号。"""
        try:
            for c in ctx.cookies():
                if c.get("name") in ("p_uin", "uin", "superuin", "pt2gguin") \
                        and "qq.com" in (c.get("domain") or ""):
                    m = re.search(r"(\d{5,12})", str(c.get("value") or ""))
                    if m:
                        return m.group(1)
        except Exception:
            pass
        return ""

    @staticmethod
    def _detect_nick(ctx, uin: str) -> str:
        """ptnick_<uin> cookie 是 UTF-8 的 hex，能解出来就当默认昵称。"""
        try:
            for c in ctx.cookies():
                if c.get("name") == f"ptnick_{uin}":
                    try:
                        return bytes.fromhex(
                            str(c.get("value") or "")).decode("utf-8", "ignore").strip()
                    except Exception:
                        return ""
        except Exception:
            pass
        return ""

    def _finalize_new_account(self) -> None:
        import shutil
        from . import config as cfgmod
        uin = self.new_uin
        if not uin:
            raise RuntimeError("登录成功但未能识别 QQ 号")
        existing = any(str(a.get("uin")) == uin for a in cfgmod.accounts(self.cfg))
        self.new_existing = existing
        pending = Path(str(self.account.get("profile_dir") or ""))
        target = cfgmod.ROOT / "data" / f"profile_{uin}"
        if existing:
            if pending.is_dir():
                shutil.rmtree(pending, ignore_errors=True)
            self.message = f"账号 {uin} 已存在，已更新登录态"
            log.info("扫码添加：账号 %s 已存在（未重复添加），已更新登录态", uin)
            return
        if target.exists():
            # 旧 profile 目录还在（之前移除账号时保留）：直接复用它，丢弃临时 profile
            if pending.is_dir():
                shutil.rmtree(pending, ignore_errors=True)
        else:
            moved = False
            for _ in range(15):
                try:
                    if pending.is_dir():
                        shutil.move(str(pending), str(target))
                    moved = True
                    break
                except Exception:
                    time.sleep(0.3)
            if not moved:
                raise RuntimeError(f"移动新账号 profile 失败：{pending} -> {target}")
        name = self.new_name or self.new_nickname or uin
        try:
            cfgmod.add_extra_account(uin, name, self.new_cap, self.new_gap)
        except ValueError:
            self.new_existing = True
        self.message = f"已添加账号 {uin}（{name}）"
        log.info("扫码添加账号成功：%s（%s），profile=%s", uin, name, target)

    # ---------- 内部 ----------
    def _set_qr(self, page) -> None:
        data, src = qrmod.capture(page)
        if data:
            self.qr_bytes = data
            self.qr_ts = int(time.time() * 1000)
            self.qr_source = src
            log.info("二维码已更新 (%s, %d bytes)", src, len(data))
        else:
            log.debug("二维码暂未就绪 (%s)", src)
        try:
            cur = qrmod.qr_src(page)
        except Exception:
            cur = ""
        if cur and cur != self.qr_src:
            self.qr_src = cur
            self.qr_src_ts = time.time()

    @staticmethod
    def _logged(ctx, page=None) -> bool:
        pages = ([page] if page is not None else []) + list(ctx.pages)
        for p in pages:
            try:
                if browsemod.login_state(ctx, p):
                    return True
            except Exception:
                continue
        return False

    def _run(self) -> None:
        pw = ctx = None
        ok = False
        t0 = time.time()
        try:
            hp = bool((self.cfg.get("browser") or {}).get("headless_publish", False))
            # force 重新登录时不需要先注入旧 cookie（随后就清掉了）；扫码页
            # 也不需要 slow_mo，每步省几十毫秒。
            pw, ctx = browsemod.launch(
                self.cfg, headless=hp, offscreen=not hp,
                profile_dir=self.account.get("profile_dir") or None,
                uin=self.account.get("uin") or "",
                proxy=self.account.get("proxy") or "",
                restore=not self._force, slow_mo=0)
            if self._force:
                # 续期票据必须重新走一遍 QQ 登录：清掉旧 cookie（含注入的
                # 落盘 cookie）和页面 localStorage/sessionStorage。
                self.message = "正在清除旧票据并打开扫码页…"
                try:
                    ctx.clear_cookies()
                    log.info("强制重新登录：已清除账号 %s 的旧 cookie",
                             self.account.get("uin") or "")
                except Exception:
                    log.warning("清除旧 cookie 失败", exc_info=True)
                try:
                    # 页面脚本执行前清空本地存储：首页只加载一次，不再 reload
                    ctx.add_init_script(
                        "try { if (location.hostname.indexOf('qq.com') >= 0) {"
                        " localStorage.clear(); sessionStorage.clear(); } }"
                        " catch (e) {}")
                except Exception:
                    log.warning("注入清本地存储脚本失败", exc_info=True)
            page = browsemod.first_page(ctx)
            page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
            t_page = time.time()
            self.state = "waiting"
            self.message = "正在获取二维码…"

            opened: list = []
            ctx.on("page", lambda p: opened.append(p))

            # 轮询等首页水合：出现登录按钮就点；已是登录态就直接结束。
            # 不再固定 sleep 3s + reload + 2.5s。
            clicked = False
            wait_until = time.time() + 10.0
            while time.time() < wait_until:
                if not self._force and self._logged(ctx, page):
                    ok = True
                    self.message = "已是登录态，无需扫码"
                    return
                for sel in ("button:has-text('登录')", ".app-login__button", "text=登录"):
                    try:
                        loc = page.locator(sel)
                        if loc.count() and loc.first.is_visible():
                            loc.first.click()
                            clicked = True
                            break
                    except Exception:
                        pass
                if clicked:
                    break
                page.wait_for_timeout(150)
            if not clicked and not self._force and self._logged(ctx, page):
                ok = True
                self.message = "已是登录态，无需扫码"
                return

            # 点登录后有的环境新开 tab、有的在当前页弹 ptlogin iframe：谁先出现用谁
            if clicked:
                end = time.time() + 2.0
                while time.time() < end:
                    if opened:
                        page = opened[-1]
                        break
                    try:
                        if any(qrmod.is_ptlogin(f) for f in page.frames):
                            break
                    except Exception:
                        break
                    page.wait_for_timeout(100)
            if opened:
                page = opened[-1]
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass

            self._set_qr(page)
            t_qr = time.time()
            log.info("扫码登录：启动+打开页面 %.1fs，获取二维码 %.1fs",
                     t_page - t0, t_qr - t_page)
            self.message = "等待扫码…"
            last_qr = time.time()
            while not self._stop.is_set() and time.time() < self.deadline:
                if self._logged(ctx, page):
                    if self.new_account:
                        uin = self._detect_uin(ctx)
                        if uin:
                            self.new_uin = uin
                            self.new_nickname = self._detect_nick(ctx, uin)
                            ok = True
                            break
                    else:
                        ok = True
                        break
                now = time.time()
                if self.qr_bytes is None and now - last_qr >= 2.0:
                    # 首屏没截到码时快速重试，不必等 45s 刷新周期
                    try:
                        self._set_qr(page)
                    except Exception:
                        log.debug("重截二维码失败", exc_info=True)
                    last_qr = now
                elif now - last_qr >= QR_REFRESH:
                    try:
                        # 超过 100s 没换码，说明该刷新了：点一下让 ptlogin 重新下发
                        if self.qr_src_ts and now - self.qr_src_ts > 100:
                            qrmod.refresh(page)
                            page.wait_for_timeout(1500)
                        self._set_qr(page)
                    except Exception:
                        log.debug("重截二维码失败", exc_info=True)
                    last_qr = now
                time.sleep(POLL)

            if ok:
                pass
            elif self._stop.is_set():
                self.state = "cancelled"
                self.message = "已取消"
            else:
                self.state = "timeout"
                self.message = "等待超时，未检测到登录"
        except Exception as e:
            log.exception("扫码登录失败")
            self.state = "error"
            self.error = f"{type(e).__name__}: {e}"
            self.message = "扫码登录失败"
        finally:
            if ok and ctx is not None:
                # 先把登录 cookie 落盘，再关闭浏览器（session cookie 可能随关闭丢失）
                try:
                    auth_key = self.new_uin if self.new_account else (
                        self.account.get("uin") or "")
                    browsemod.save_auth(ctx, auth_key)
                except Exception:
                    log.warning("保存登录 cookie 失败", exc_info=True)
            if pw is not None:
                try:
                    browsemod.close(pw, ctx)
                except Exception:
                    log.warning("关闭登录浏览器失败", exc_info=True)
            if self.new_account:
                if ok:
                    try:
                        self._finalize_new_account()
                    except Exception as e:
                        log.exception("新账号后处理失败")
                        ok = False
                        self.state = "error"
                        self.error = str(e)
                        self.message = "添加账号失败"
                if not ok:
                    try:
                        pending = Path(str(self.account.get("profile_dir") or ""))
                        if pending.is_dir():
                            import shutil
                            shutil.rmtree(pending, ignore_errors=True)
                    except Exception:
                        pass
            if ok:
                self.state = "success"
                if not self.new_account:
                    self.message = "账号已存在，已更新登录态" if self.new_existing else "登录成功，登录态已保存"
                self.error = ""
                self.qr_bytes = None
                try:
                    if self.on_success:
                        self.on_success()
                except Exception:
                    log.exception("on_success 回调失败")
            try:
                if self.on_exit:
                    self.on_exit()
            except Exception:
                log.exception("on_exit 回调失败")
