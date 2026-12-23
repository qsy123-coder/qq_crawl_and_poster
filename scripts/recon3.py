#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""侦察3：找真正可滚动容器 + 翻页触发条件。"""
from __future__ import annotations
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

SRC = "https://pd.qq.com/s/61lje2d89n"
OUT = Path(__file__).resolve().parent.parent / "recon"
recs: list[dict] = []

def on_response(resp):
    u = resp.url
    if "pd.qq.com" not in u or any(k in u for k in ("galileo", "beacon", "clarity")):
        return
    try:
        body = resp.text()[:30000]
    except Exception as e:
        body = f"<no body {e}>"
    recs.append({"url": u, "status": resp.status, "method": resp.request.method,
                 "ct": (resp.headers or {}).get("content-type", ""),
                 "post": (resp.request.post_data or "")[:4000], "body": body})

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(OUT / "profile_recon"), channel="chrome", headless=True,
        locale="zh-CN", timezone_id="Asia/Shanghai", viewport={"width": 1440, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"])
    p = ctx.pages[0] if ctx.pages else ctx.new_page()
    p.on("response", on_response)
    p.goto(SRC, wait_until="domcontentloaded", timeout=60000)
    p.wait_for_timeout(9000)

    def count():
        return p.eval_on_selector_all(".game-guild-main__waterfalls__item", "e => e.length")

    print("items:", count())
    cands = p.evaluate("""() => [...document.querySelectorAll('*')]
        .filter(e => e.scrollHeight > e.clientHeight + 100 && e.clientHeight > 150 && getComputedStyle(e).overflowY !== 'visible')
        .map(e => ({tag: e.tagName, cls: e.className, sh: e.scrollHeight, ch: e.clientHeight,
                    ov: getComputedStyle(e).overflowY, idx: [...document.querySelectorAll('*')].indexOf(e)}))
        .slice(0, 15)""")
    print(json.dumps(cands, ensure_ascii=False, indent=1)[:2000])

    # 逐个候选滚动
    for c in cands[:6]:
        idx = c["idx"]
        for _ in range(3):
            p.evaluate("""(idx) => { const e = [...document.querySelectorAll('*')][idx];
                if (e) { e.scrollTop = e.scrollHeight; } }""", idx)
            p.wait_for_timeout(1500)
        print(f"after scroll {c['tag']}.{str(c['cls'])[:60]}: items={count()}")

    # 鼠标滚轮 + End 键
    p.mouse.move(700, 500)
    for _ in range(10):
        p.mouse.wheel(0, 2000)
        p.wait_for_timeout(1200)
    print("after wheel: items=", count())

    # 加载更多按钮？
    more = p.evaluate("""() => [...document.querySelectorAll('button,div,span,a')]
        .filter(e => /加载更多|查看更多|更多|load more/i.test((e.innerText||'').trim()) && e.innerText.trim().length < 20)
        .map(e => ({tag: e.tagName, cls: e.className, t: e.innerText.trim()})).slice(0,10)""")
    print("more buttons:", json.dumps(more, ensure_ascii=False))

    info = p.evaluate("""() => {
        const items = [...document.querySelectorAll('.game-guild-main__waterfalls__item')];
        const first = items[0];
        return {
            count: items.length,
            firstText: first ? first.innerText.slice(0, 500) : null,
            firstHtml: first ? first.outerHTML.slice(0, 7000) : null,
            feedList: (() => { const l = document.querySelector('.editor-root-container, .feed-list, [class*=feed-list]');
                return l ? l.className : null; })(),
            tabs: [...document.querySelectorAll('[class*=tab]')].map(e => (e.innerText||'').trim()).filter(Boolean).slice(0,30),
        };
    }""")
    (OUT / "recon3_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx.close()

(OUT / "network3.json").write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n[*] pd.qq.com xhr:", len(recs))
for r in recs:
    print(f"  {r['status']} {r['method']:4} {r['url'][:170]}")
