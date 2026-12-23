#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""侦察4：抓 GetGuildFeeds 完整请求头 + 全量响应 + 目标频道 guild 信息。"""
from __future__ import annotations
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

SRC = "https://pd.qq.com/s/61lje2d89n"
DST = "https://pd.qq.com/s/gjtfp3w9m4?b=5"
OUT = Path(__file__).resolve().parent.parent / "recon"

feeds: list[dict] = []
guilds: list[dict] = []

def hook(page):
    def on_response(resp):
        u = resp.url
        if "pd.qq.com/qunng" not in u:
            return
        try:
            body = resp.text()
        except Exception as e:
            body = f"<no body {e}>"
        rec = {"url": u, "status": resp.status, "method": resp.request.method,
               "headers": resp.request.all_headers(),
               "post": resp.request.post_data or "", "body": body}
        if "GetGuildFeeds" in u:
            feeds.append(rec)
        elif "HandleProcess" in u or "textGetGuildinfo" in u:
            guilds.append(rec)
    page.on("response", on_response)

with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(OUT / "profile_recon"), channel="chrome", headless=True,
        locale="zh-CN", timezone_id="Asia/Shanghai", viewport={"width": 1440, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"])

    p = ctx.pages[0] if ctx.pages else ctx.new_page()
    hook(p)
    p.goto(SRC, wait_until="domcontentloaded", timeout=60000)
    p.wait_for_timeout(7000)
    p.mouse.move(700, 500)
    for _ in range(6):
        p.mouse.wheel(0, 2000)
        p.wait_for_timeout(1500)

    q = ctx.new_page()
    hook(q)
    q.goto(DST, wait_until="domcontentloaded", timeout=60000)
    q.wait_for_timeout(7000)
    dst = q.evaluate("""() => ({
        url: location.href, title: document.title,
        guildIdLocal: Object.entries(localStorage).filter(([k]) =>
            /guild|temp|myGuild|9000002|12123123/i.test(k)).map(([k,v]) => [k, String(v).slice(0,120)]),
        editor: (() => { const e = document.querySelector('.editor-root-container');
            return e ? e.outerHTML.slice(0, 5000) : null; })(),
        editables: [...document.querySelectorAll('[contenteditable=true]')].map(e => ({cls: e.className, html: e.outerHTML.slice(0,300)})),
        fileInputs: [...document.querySelectorAll('input[type=file]')].map(f => ({accept: f.accept, multiple: f.multiple, cls: f.className})),
        buttons: [...document.querySelectorAll('button')].map(b => ({t: (b.innerText||'').trim(), cls: b.className})).filter(b=>b.t).slice(0,40),
    })""")
    (OUT / "dst_info2.json").write_text(json.dumps(dst, ensure_ascii=False, indent=2), encoding="utf-8")
    cookies = ctx.cookies()
    (OUT / "cookies_recon.json").write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx.close()

(OUT / "feeds_full.json").write_text(json.dumps(feeds, ensure_ascii=False, indent=1), encoding="utf-8")
(OUT / "guilds_full.json").write_text(json.dumps(guilds, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"[*] GetGuildFeeds calls: {len(feeds)}")
if feeds:
    print("--- headers of first call ---")
    print(json.dumps(feeds[0]["headers"], ensure_ascii=False, indent=1))
    print("--- post ---")
    print(feeds[0]["post"][:600])
print(f"[*] guild info calls: {len(guilds)}")
for g in guilds:
    try:
        req = json.loads(g["post"])
        body = json.loads(g["body"])
        gid = req["cmd0xf57_req"]["rpt_req_guild_info_list"][0]["uint64_guild_id"]
        resp = body["data"]["cmd0xf57_rsp"]["rpt_rsp_guild_info_list"][0]["msg_guild_info"]
        import base64
        num = base64.b64decode(resp["bytes_guild_number"]).decode()
        print(f"  guild_id={gid} guild_number={num} name={resp.get('uint32_guild_name')}")
    except Exception as e:
        print("  parse err", e)
