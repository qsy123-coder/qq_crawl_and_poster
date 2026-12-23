#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""侦察2：抓 feed 翻页接口 + 单条帖子 DOM + 目标频道发帖器。"""
from __future__ import annotations
import json, sys, re
from pathlib import Path
from playwright.sync_api import sync_playwright

SRC = "https://pd.qq.com/s/61lje2d89n"
DST = "https://pd.qq.com/s/gjtfp3w9m4?b=5"
OUT = Path(__file__).resolve().parent.parent / "recon"
OUT.mkdir(exist_ok=True)

recs: list[dict] = []

def hook(page, tag):
    def on_response(resp):
        u = resp.url
        if "pd.qq.com" not in u:
            return
        if any(k in u for k in ("galileo", "beacon", "clarity")):
            return
        try:
            body = resp.text()[:20000]
        except Exception as e:
            body = f"<no body {e}>"
        recs.append({
            "tag": tag, "url": u, "status": resp.status,
            "method": resp.request.method,
            "ct": (resp.headers or {}).get("content-type", ""),
            "post": (resp.request.post_data or "")[:4000],
            "body": body,
        })
    page.on("response", on_response)

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(OUT / "profile_recon"),
        channel="chrome", headless=True, locale="zh-CN",
        timezone_id="Asia/Shanghai", viewport={"width": 1440, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    # ---------- 源频道：滚动翻页 ----------
    p = ctx.pages[0] if ctx.pages else ctx.new_page()
    hook(p, "src")
    p.goto(SRC, wait_until="domcontentloaded", timeout=60000)
    p.wait_for_timeout(8000)

    sel = ".game-guild-main__waterfalls-scroller"
    n_before = p.eval_on_selector_all(".game-guild-main__waterfalls__item", "els => els.length")
    print("[src] items before scroll:", n_before)

    for i in range(12):
        p.evaluate("""(sel) => {
            const s = document.querySelector(sel);
            if (s) s.scrollTop = s.scrollHeight;
            else window.scrollTo(0, document.body.scrollHeight);
        }""", sel)
        p.wait_for_timeout(1800)
    n_after = p.eval_on_selector_all(".game-guild-main__waterfalls__item", "els => els.length")
    print("[src] items after scroll:", n_after)

    items = p.eval_on_selector_all(".game-guild-main__waterfalls__item", """els =>
        els.slice(0,4).map(e => ({
            html: e.outerHTML.slice(0, 6000),
            text: e.innerText.slice(0, 800),
            imgs: [...e.querySelectorAll('img')].map(i => ({src: i.src, cls: i.className, w: i.naturalWidth, h: i.naturalHeight})),
            vids: [...e.querySelectorAll('video')].map(v => ({src: v.src, poster: v.poster})),
            links: [...e.querySelectorAll('a')].map(a => a.getAttribute('href')).filter(Boolean).slice(0,10),
        }))""")
    (OUT / "feed_items.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

    # 滚动容器结构
    scroll_info = p.evaluate("""() => {
        const s = document.querySelector('.game-guild-main__waterfalls-scroller');
        const cands = [...document.querySelectorAll('*')].filter(e => e.scrollHeight > e.clientHeight + 200 && e.clientHeight > 200)
            .map(e => ({cls: e.className, sh: e.scrollHeight, ch: e.clientHeight}));
        return {target: s ? {sh: s.scrollHeight, ch: s.clientHeight} : null, cands: cands.slice(0,10)};
    }""")
    (OUT / "scroll_info.json").write_text(json.dumps(scroll_info, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- 目标频道：发帖器 ----------
    q = ctx.new_page()
    hook(q, "dst")
    q.goto(DST, wait_until="domcontentloaded", timeout=60000)
    q.wait_for_timeout(8000)
    dst_info = q.evaluate("""() => ({
        url: location.href,
        title: document.title,
        text: (document.body.innerText||'').slice(0,1500),
        editor: (() => { const e = document.querySelector('.editor-root-container, .editor-area');
            return e ? e.outerHTML.slice(0, 4000) : null; })(),
        fileInputs: [...document.querySelectorAll('input[type=file]')].map(f => ({
            accept: f.accept, multiple: f.multiple, cls: f.className, parent: f.parentElement && f.parentElement.className
        })),
        editables: [...document.querySelectorAll('[contenteditable=true]')].map(e => ({
            cls: e.className, text: e.innerText.slice(0,100), html: e.outerHTML.slice(0,400)
        })),
        buttons: [...document.querySelectorAll('button,[role=button]')].map(b => ({
            t: (b.innerText||'').trim(), cls: b.className
        })).filter(b => b.t).slice(0,60),
    }))""")
    (OUT / "dst_info.json").write_text(json.dumps(dst_info, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "dst.html").write_text(q.content(), encoding="utf-8")
    ctx.close()

(OUT / "network2.json").write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")
print("[*] network recs:", len(recs))
for r in recs:
    print(f"  [{r['tag']}] {r['status']} {r['method']:4} {r['url'][:150]}")
