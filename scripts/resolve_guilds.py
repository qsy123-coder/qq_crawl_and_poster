# -*- coding: utf-8 -*-
"""把 pd.qq.com 分享短链解析成 guild_number（频道号）。

分享页先跑一段设 cookie 的反爬 JS 再 reload，纯 HTTP 拿不到内容，所以用无头 Chrome。
用法: python scripts/resolve_guilds.py https://pd.qq.com/s/xxxx [更多...]
"""
from __future__ import annotations

import re
import sys
import time

from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

PATS = [
    r'guild_number\\?"\s*:\s*\\?"([A-Za-z0-9_-]{3,40})',   # JSON / Nuxt payload（可能被转义）
    r'pd\.qq\.com/g/([A-Za-z0-9_-]{3,40})',               # 频道号不一定是 pd123，也可能是 Cosplay001
    r'"guildNum\\?"\s*:\s*\\?"([A-Za-z0-9_-]{3,40})',
]


def resolve(url: str) -> dict:
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="chrome", headless=True,
                                args=["--disable-blink-features=AutomationControlled"])
        ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                             user_agent=UA, viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(6000)
        html = page.content().replace("\\u002F", "/").replace("\\/", "/")
        title = page.title()
        final = page.url
        br.close()

    nums: list[str] = []
    for p in PATS:
        nums += re.findall(p, html)
    # 去重保序
    seen, out = set(), []
    for n in nums:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return {"url": url, "final": final, "title": title, "numbers": out[:8], "len": len(html)}


if __name__ == "__main__":
    for u in sys.argv[1:]:
        t0 = time.time()
        try:
            r = resolve(u)
        except Exception as e:
            print(f"{u}\tERROR {type(e).__name__}: {e}")
            continue
        print(f"{u}\t{r['numbers']}\ttitle={r['title']!r}\tfinal={r['final']}\t"
              f"len={r['len']}\t{time.time()-t0:.1f}s")
