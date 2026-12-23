# -*- coding: utf-8 -*-
"""探测抖音作者主页：拦截 aweme/post 接口，看能不能拿到视频列表。

用法: python scripts/probe_douyin.py <用户主页URL>
"""
from __future__ import annotations

import json
import sys
import time

from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")
PROFILE = r"F:\Projects\qq_crawl_and_poster\data\profile_douyin"


def main(url: str) -> None:
    hits: list[dict] = []
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=PROFILE, channel="chrome", headless=False,
            args=["--window-position=-32000,-32000", "--window-size=1280,900",
                  "--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
            locale="zh-CN", timezone_id="Asia/Shanghai", user_agent=UA,
            viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_resp(r):
            u = r.url
            if "aweme/v1/web/aweme/post" in u or "aweme/v1/web/aweme/detail" in u:
                try:
                    data = r.json()
                except Exception:
                    return
                hits.append({"url": u[:140], "n": len(data.get("aweme_list") or []),
                             "status": data.get("status_code")})
                for a in (data.get("aweme_list") or [])[:3]:
                    v = a.get("video") or {}
                    cover = ((v.get("cover") or {}).get("url_list") or [""])[0]
                    play = ((v.get("play_addr") or {}).get("url_list") or [""])[0]
                    print(json.dumps({
                        "aweme_id": a.get("aweme_id"),
                        "desc": (a.get("desc") or "")[:40],
                        "create_time": a.get("create_time"),
                        "author": (a.get("author") or {}).get("nickname"),
                        "sec_uid": (a.get("author") or {}).get("sec_uid"),
                        "duration": v.get("duration"),
                        "cover": cover[:100],
                        "play": play[:100],
                    }, ensure_ascii=False))

        page.on("response", on_resp)
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        for i in range(6):
            page.wait_for_timeout(2500)
            try:
                page.mouse.wheel(0, 1200)
            except Exception:
                pass
            print(f"t={int((i+1)*2.5)}s title={page.title()[:30]!r} url={page.url[:90]}")
        print("captured responses:", len(hits))
        for h in hits[:5]:
            print(" ", h)
        page.screenshot(path=r"F:\Projects\qq_crawl_and_poster\logs\douyin_probe.png")
        ctx.close()


if __name__ == "__main__":
    main(sys.argv[1])
