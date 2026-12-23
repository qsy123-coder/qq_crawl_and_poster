# -*- coding: utf-8 -*-
"""校验频道号能不能拉到 feed：python scripts/check_guild_feeds.py Cosplay001 96d8ukx246 ...

用一次性无头 Chrome 取游客 cookie（p_uin/uuid），再打 GetGuildFeeds 第一页。
"""
from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, r"F:\Projects\qq_crawl_and_poster")

from qq_feed.api import FeedClient  # noqa: E402
from qq_feed.normalize import parse_feed  # noqa: E402


def guest_cookie() -> str:
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="chrome", headless=True)
        ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        page.goto("https://pd.qq.com/", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4000)
        jar = {c["name"]: c["value"] for c in ctx.cookies() if "qq.com" in c["domain"]}
        br.close()
    return f"p_uin={jar.get('p_uin', '')}; uuid={jar.get('uuid', jar.get('p_uin', ''))}"


if __name__ == "__main__":
    cookie = guest_cookie()
    print("cookie ok:", bool(cookie.split("p_uin=")[-1].split(";")[0]))
    for gn in sys.argv[1:]:
        try:
            c = FeedClient(gn, count=10, delay=(0.2, 0.4), cookie=cookie)
            data = c.fetch_page(1)
            feeds = (data.get("data") or {}).get("vecFeed") or []
            print(f"{gn}\tretcode=0\tfeeds={len(feeds)}")
            for f in feeds[:3]:
                p = parse_feed(f, gn)
                print(f"   {p['created_at']} | {p['author'][:12]} | {(p['text'] or '')[:40]!r}")
        except Exception as e:
            print(f"{gn}\tERROR {type(e).__name__}: {e}")
