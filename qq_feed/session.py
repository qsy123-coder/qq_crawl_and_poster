# -*- coding: utf-8 -*-
"""游客会话 cookie。

GetGuildFeeds 的 noauth 接口实际校验 `p_uin` / `uuid` 这对游客 uid：
服务端在首次打开分享页时下发，随机值会被拒（retcode 10006 登录态非法）。
这里用一次无头浏览器访问换取 cookie 并缓存，失效时自动重新 bootstrap。
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

log = logging.getLogger("qq_feed.session")

TTL = 3 * 24 * 3600  # 3 天强制刷新一次


def _cache_path(cfg: dict) -> Path:
    return Path(cfg["storage"]["db"]).parent / "session.json"


def _read(cfg: dict) -> str | None:
    p = _cache_path(cfg)
    if not p.is_file():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if time.time() - obj.get("ts", 0) > TTL:
        return None
    return obj.get("cookie")


def _write(cfg: dict, cookie: str) -> None:
    p = _cache_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"cookie": cookie, "ts": int(time.time())}, ensure_ascii=False),
                 encoding="utf-8")


def bootstrap(cfg: dict) -> str:
    """取游客 cookie（p_uin/uuid）。

    必须用**干净的临时 context**：持久化 profile 里带的是登录态
    `p_uin=o<uin>`，noauth 接口会以 retcode=10006 拒绝；临时 context
    访问首页拿到的是服务端下发的游客 uid，才可用。
    """
    from playwright.sync_api import sync_playwright

    url = "https://pd.qq.com/"
    log.info("bootstrap 游客会话：%s", url)
    bcfg = cfg.get("browser") or {}
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel=bcfg.get("channel") or "chrome", headless=True,
                                args=["--disable-blink-features=AutomationControlled"])
        ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                             viewport={"width": 1280, "height": 900})
        try:
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5000)
            jar = {c["name"]: c["value"] for c in ctx.cookies() if "qq.com" in c["domain"]}
        finally:
            br.close()
    p_uin, uuid = jar.get("p_uin"), jar.get("uuid")
    if not p_uin:
        raise RuntimeError("未能获取 p_uin 游客 cookie")
    cookie = f"p_uin={p_uin}; uuid={uuid or p_uin}"
    _write(cfg, cookie)
    return cookie


def get_cookie(cfg: dict, force: bool = False) -> str:
    if not force:
        c = _read(cfg)
        if c:
            return c
    return bootstrap(cfg)


def make_refresher(cfg: dict):
    def _refresh() -> str:
        log.warning("游客会话失效，重新 bootstrap")
        return get_cookie(cfg, force=True)
    return _refresh
