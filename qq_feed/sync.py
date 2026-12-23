# -*- coding: utf-8 -*-
"""本地状态与目标频道对齐。

目标频道列表接口只覆盖「帖子广场」频道，不一定能列出全部帖子，所以这里只做
**补全**（按正文首行匹配 target_feed_id / poster_id），不根据"列表里没有"推断已删除。
"""
from __future__ import annotations

import logging

log = logging.getLogger("qq_feed.sync")


def fetch_target_feeds(cfg: dict, pages: int = 3, per: int = 20) -> list[dict]:
    from . import session
    from .api import FeedClient
    from .normalize import parse_feed

    client = FeedClient(cfg["target"]["guild_number"], count=per, delay=(0.3, 0.8),
                        referer=cfg["target"]["share_url"],
                        cookie=session.get_cookie(cfg),
                        cookie_refresh=session.make_refresher(cfg))
    out: list[dict] = []
    for page in range(1, pages + 1):
        data = client.fetch_page(page, need_channel_list=True)
        feeds = (data.get("data") or {}).get("vecFeed") or []
        if not feeds:
            break
        out.extend(parse_feed(f, "") for f in feeds)
    return out


def sync_target_meta(cfg: dict, store, pages: int = 3) -> tuple[list[tuple[int, str]], int]:
    """给缺 feed id 的已发布帖子补 id。返回 (补全列表, 扫描到的远端帖子数)。"""
    remote = fetch_target_feeds(cfg, pages=pages)
    updated: list[tuple[int, str]] = []

    own_pid = store.get_setting("target_poster_id", "") or ""
    for post in store.published_missing_feed():
        head = (post.get("text") or "").strip().split("\n")[0][:20]
        if not head:
            continue
        hits = [r for r in remote if head in (r.get("text") or "") and r.get("author_id")]
        keys = {r["source_key"] for r in hits}
        if len(keys) == 1:
            r = hits[0]
            store.set_target_meta(post["id"], r["source_key"], r["author_id"])
            updated.append((post["id"], r["source_key"]))
            own_pid = own_pid or r["author_id"]
            log.info("补全 #%s -> %s", post["id"], r["source_key"])

    # 远端只有一个作者时，认为就是我们自己的发帖账号，补齐历史行
    if not own_pid:
        authors = {r["author_id"] for r in remote if r.get("author_id")}
        if len(authors) == 1:
            own_pid = authors.pop()
    if own_pid:
        store.set_setting("target_poster_id", own_pid)
        store.fill_target_poster(own_pid)

    return updated, len(remote)
