# -*- coding: utf-8 -*-
"""pd.qq.com 频道 feed 接口客户端（noauth GetGuildFeeds）。

实测请求头要求：x-oidb / x-qq-client-appid / origin / referer。
翻页：feedAttchInfo = "notUsed=&pageNum=N&square_v2=1"，N 从 2 起。
"""
from __future__ import annotations

import json
import logging
import random
import time
import urllib.error
import urllib.request
from typing import Iterator

log = logging.getLogger("qq_feed.api")

FEED_URL = ("https://pd.qq.com/qunng/guild/gotrpc/noauth/"
            "trpc.qchannel.commreader.ComReader/GetGuildFeeds")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")


class ApiError(RuntimeError):
    pass


_PAGE_FETCH_JS = """async (a) => {
  const r = await fetch(a.url, {method: 'POST', headers: a.headers,
    body: JSON.stringify(a.body), credentials: 'include'});
  return await r.text();
}"""


class FeedBrowser:
    """用已过 TEO 挑战的浏览器页面调用 GetGuildFeeds。

    直连 urllib 现在会拿到 TEO 挑战 HTML（非 JSON），浏览器上下文里
    fetch 同源接口可以正常返回 JSON。
    """

    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._pw = self._br = self._ctx = self._page = None

    def open(self) -> None:
        from playwright.sync_api import sync_playwright
        bcfg = self.cfg.get("browser") or {}
        try:
            from . import fingerprint as fpm
            ver = fpm._chrome_version()
        except Exception:
            ver = "159.0.0.0"
        ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{ver} Safari/537.36")
        self._pw = sync_playwright().start()
        self._br = self._pw.chromium.launch(
            channel=bcfg.get("channel") or "chrome", headless=True,
            args=["--disable-blink-features=AutomationControlled",
                  "--no-proxy-server"])
        self._ctx = self._br.new_context(
            locale="zh-CN", timezone_id="Asia/Shanghai", user_agent=ua,
            viewport={"width": 1280, "height": 900})
        self._page = self._ctx.new_page()
        self._page.goto("https://pd.qq.com/", wait_until="domcontentloaded",
                        timeout=60_000)
        self._page.wait_for_timeout(5000)

    def fetch(self, body: dict, headers: dict) -> str:
        if self._page is None:
            self.open()
        txt = ""
        for attempt in (1, 2):
            try:
                txt = self._page.evaluate(_PAGE_FETCH_JS, {
                    "url": FEED_URL, "headers": headers, "body": body})
            except Exception as e:
                log.warning("浏览器 feed 请求异常（第 %s 次）：%s", attempt, e)
                txt = ""
            if txt and txt.lstrip().startswith("{"):
                return txt
            # 可能又跳到 TEO 挑战页：重新打开首页过挑战后再试
            try:
                self._page.goto("https://pd.qq.com/", wait_until="domcontentloaded",
                                timeout=60_000)
                self._page.wait_for_timeout(5000)
            except Exception:
                break
        return txt or ""

    def close(self) -> None:
        for fn in (lambda: self._ctx and self._ctx.close(),
                   lambda: self._br and self._br.close(),
                   lambda: self._pw and self._pw.stop()):
            try:
                fn()
            except Exception:
                pass
        self._pw = self._br = self._ctx = self._page = None


class FeedClient:
    def __init__(self, guild_number: str, *, count: int = 10,
                 delay: tuple[float, float] = (0.8, 1.8),
                 referer: str | None = None, cookie: str = "",
                 cookie_refresh=None, browser: "FeedBrowser | None" = None):
        self.guild_number = guild_number
        self.count = count
        self.delay = delay
        self.referer = referer or "https://pd.qq.com/"
        self.cookie = cookie
        self.cookie_refresh = cookie_refresh
        self.browser = browser
        self._last = 0.0

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": "https://pd.qq.com",
            "Referer": self.referer,
            "User-Agent": UA,
            "x-oidb": '{"uint32_service_type":12}',
            "x-qq-client-appid": "537246381",
        }
        if self.cookie:
            h["Cookie"] = self.cookie
        return h

    def _sleep(self) -> None:
        lo, hi = self.delay
        wait = random.uniform(lo, hi) - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def fetch_page(self, page: int, retries: int = 3, refreshed: bool = False,
                   need_channel_list: bool = False) -> dict:
        """page 从 1 开始。目标频道（帖子广场）必须 need_channel_list=True 才返回 feed。"""
        body = {
            "count": self.count,
            "from": 7,
            "guild_number": self.guild_number,
            "get_type": 1,
            "feedAttchInfo": "" if page <= 1 else f"notUsed=&pageNum={page}&square_v2=1",
            "sortOption": 0,
            "need_channel_list": need_channel_list,
            "need_top_info": False,
        }
        last_err = None
        for attempt in range(1, retries + 1):
            self._sleep()
            if self.browser is not None:
                try:
                    raw = self.browser.fetch(body, self._headers())
                    data = json.loads(raw)
                    if data.get("retcode") == 10006 and self.cookie_refresh and not refreshed:
                        self.cookie = self.cookie_refresh()
                        raw = self.browser.fetch(body, self._headers())
                        data = json.loads(raw)
                    if data.get("retcode") != 0:
                        raise ApiError(f"retcode={data.get('retcode')} msg={data.get('message')}")
                    return data
                except ApiError:
                    raise
                except Exception as e:
                    last_err = e
                    log.warning("browser page %s attempt %s failed: %s", page, attempt, e)
            req = urllib.request.Request(
                FEED_URL, data=json.dumps(body).encode(), headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last_err = e
                log.warning("page %s attempt %s failed: %s", page, attempt, e)
                time.sleep(2 * attempt)
                continue
            if data.get("retcode") == 10006 and self.cookie_refresh and not refreshed:
                self.cookie = self.cookie_refresh()
                return self.fetch_page(page, retries, refreshed=True,
                                       need_channel_list=need_channel_list)
            if data.get("retcode") != 0:
                raise ApiError(f"retcode={data.get('retcode')} msg={data.get('message')}")
            return data
        raise ApiError(f"page {page} 请求失败: {last_err}")

    def iter_feeds(self, max_pages: int = 5) -> Iterator[dict]:
        """顺序翻页；空页 / 全重复剧 / 到达 max_pages 停止。"""
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            data = self.fetch_page(page)
            feeds = (data.get("data") or {}).get("vecFeed") or []
            if not feeds:
                log.info("page %s 空，停止", page)
                return
            fresh = [f for f in feeds if str(f.get("id")) not in seen]
            if not fresh:
                log.info("page %s 全为已知帖子，停止", page)
                return
            for f in fresh:
                seen.add(str(f.get("id")))
                yield f
