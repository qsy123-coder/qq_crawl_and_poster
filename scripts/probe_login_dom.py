# -*- coding: utf-8 -*-
"""一次性探测：登录 iframe 里二维码到底是哪个元素（供 qr.py 选更精确的裁剪目标）。"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, r"F:\Projects\qq_crawl_and_poster")

from qq_feed import browser, config  # noqa: E402

cfg = config.load()
pw, ctx = browser.launch(cfg, headless=True)
try:
    page = browser.first_page(ctx)
    page.goto(browser.HOME, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(3000)
    if browser.login_state(ctx, page):
        print("ALREADY LOGGED IN")
        raise SystemExit

    opened = []
    ctx.on("page", lambda p: opened.append(p))
    for sel in ("button:has-text('登录')", ".app-login__button", "text=登录"):
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            loc.first.click()
            break
    page.wait_for_timeout(3000)
    if opened:
        page = opened[-1]

    for i, fr in enumerate(page.frames):
        print(f"--- frame[{i}] {fr.url}")
        try:
            info = fr.evaluate(
                """() => {
                  const rows = [];
                  for (const el of document.querySelectorAll('img,canvas,svg,div,iframe')) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 40) continue;
                    rows.push({
                      tag: el.tagName, id: el.id,
                      cls: String(el.className || '').slice(0, 60),
                      w: Math.round(r.width), h: Math.round(r.height),
                      x: Math.round(r.x), y: Math.round(r.y),
                      src: (el.getAttribute && (el.getAttribute('src') || el.getAttribute('href')) || '').slice(0, 90),
                    });
                  }
                  return rows.slice(0, 60);
                }"""
            )
            for row in info:
                print("   ", json.dumps(row, ensure_ascii=False))
        except Exception as e:
            print("   eval fail:", e)

    page.screenshot(path=r"F:\Projects\qq_crawl_and_poster\logs\probe_login.png", full_page=False)
    print("full shot -> logs/probe_login.png")
finally:
    browser.close(pw, ctx)
