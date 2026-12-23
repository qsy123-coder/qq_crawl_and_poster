#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""侦察 pd.qq.com 频道页：抓 XHR/fetch、DOM、iframe、storage。"""
from __future__ import annotations
import json, sys, time, re
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "https://pd.qq.com/s/61lje2d89n"
OUT = Path(__file__).resolve().parent.parent / "recon"
OUT.mkdir(exist_ok=True)

recs: list[dict] = []

def on_response(resp):
    try:
        rt = resp.request.resource_type
        ct = (resp.headers or {}).get("content-type", "")
        if rt in ("xhr", "fetch") or "json" in ct:
            body = ""
            try:
                body = resp.text()[:8000]
            except Exception as e:
                body = f"<no body: {e}>"
            recs.append({
                "url": resp.url,
                "status": resp.status,
                "method": resp.request.method,
                "ct": ct,
                "rt": rt,
                "post": (resp.request.post_data or "")[:3000],
                "body": body,
            })
    except Exception:
        pass

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(OUT / "profile_recon"),
        channel="chrome",
        headless=True,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        viewport={"width": 1440, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.on("response", on_response)
    print("[*] goto", URL)
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        print("[!] goto:", e)
    page.wait_for_timeout(12000)
    print("[*] final url:", page.url)

    # 滚动几屏
    for i in range(6):
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(1500)

    page.wait_for_timeout(4000)

    info = page.evaluate("""() => {
        const txt = (document.body && document.body.innerText) || '';
        return {
            title: document.title,
            url: location.href,
            href: location.href,
            text: txt.slice(0, 6000),
            iframes: [...document.querySelectorAll('iframe')].map(f => f.src),
            ls: Object.keys(localStorage),
            ss: Object.keys(sessionStorage),
            cookies: document.cookie.slice(0, 2000),
            fileInputs: document.querySelectorAll('input[type=file]').length,
            editables: [...document.querySelectorAll('[contenteditable=true]')].map(e => e.className),
            buttons: [...document.querySelectorAll('button,[role=button]')].map(b => (b.innerText||'').trim()).filter(Boolean).slice(0,80),
        };
    }""")
    html = page.content()
    (OUT / "page.html").write_text(html, encoding="utf-8")
    (OUT / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")

    cookies = ctx.cookies()
    (OUT / "cookies.json").write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx.close()

(OUT / "network.json").write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")

print(f"[*] xhr/fetch captured: {len(recs)}")
for r in recs:
    print(f"  {r['status']} {r['method']:4} {r['url'][:160]}")
print(f"[*] files -> {OUT}")
