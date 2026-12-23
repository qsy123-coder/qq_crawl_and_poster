# -*- coding: utf-8 -*-
"""删除目标频道里的帖子。

实测接口：
  POST https://pd.qq.com/qunng/guild/gotrpc/auth/trpc.qchannel.commwriter.ComWriter/DelFeed5?bkn=<bkn>
  body: {"feed":{"id":"<feed_id>","poster":{"id":"<author_id>"}},"from":1,"src":0,"scene":0}

bkn 由 p_skey cookie 按 djb2 变体算出；请求必须在已登录的页面上下文里发。
"""
from __future__ import annotations

import json
import logging
import time

from playwright.sync_api import BrowserContext

log = logging.getLogger("qq_feed.deleter")

DEL_URL = ("https://pd.qq.com/qunng/guild/gotrpc/auth/"
           "trpc.qchannel.commwriter.ComWriter/DelFeed5")

_JS = """
async ({feedId, authorId, url}) => {
  const skey = (document.cookie.match(/p_skey=([^;]+)/) || [])[1] || '';
  let bkn = 0;
  if (skey) {
    let h = 5381;
    for (let i = 0; i < skey.length; i++) h += (h << 5) + skey.charCodeAt(i);
    bkn = h & 0x7fffffff;
  }
  const body = {feed: {id: feedId, poster: {id: authorId}}, from: 1, src: 0, scene: 0};
  const r = await fetch(url + '?bkn=' + bkn, {
    method: 'POST', credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      'x-oidb': '{"uint32_service_type":12}',
      'x-qq-client-appid': '537246381',
    },
    body: JSON.stringify(body),
  });
  return {status: r.status, text: (await r.text()).slice(0, 800), hasSkey: !!skey};
}
"""


def delete_feed(ctx: BrowserContext, cfg: dict, feed_id: str, author_id: str) -> tuple[bool, str]:
    if not feed_id:
        return False, "缺少目标 feed id（这条不是通过本工具发布的，无法定位）"
    if not author_id:
        return False, "缺少作者 id，无法构造删除请求"

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    if "pd.qq.com" not in (page.url or ""):
        guild_url = f"https://pd.qq.com/g/{cfg['target']['guild_number']}"
        page.goto(guild_url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(3000)

    res = page.evaluate(_JS, {"feedId": feed_id, "authorId": str(author_id), "url": DEL_URL})
    if not res.get("hasSkey"):
        return False, "页面上下文没有 p_skey，登录态可能失效"

    try:
        obj = json.loads(res.get("text") or "{}")
    except json.JSONDecodeError:
        return False, f"响应解析失败: {(res.get('text') or '')[:200]}"

    code = obj.get("retcode")
    if code == 0:
        return True, "deleted"
    msg = f"retcode={code} {obj.get('message') or obj.get('tipMsg') or ''}".strip()
    if code == 20074:
        msg += "（帖子可能已经不存在；确认后可用「标记已删」同步本地状态）"
    return False, msg


def resolve_poster_id(cfg: dict, feed_id: str, pages: int = 3) -> str:
    """在目标频道列表里按 feed id 找到发帖账号的 poster id。"""
    from . import session
    from .api import FeedClient
    from .normalize import parse_feed

    try:
        client = FeedClient(cfg["target"]["guild_number"], count=20, delay=(0, 0),
                            referer=cfg["target"]["share_url"],
                            cookie=session.get_cookie(cfg),
                            cookie_refresh=session.make_refresher(cfg))
        for page in range(1, pages + 1):
            data = client.fetch_page(page, need_channel_list=True)
            feeds = (data.get("data") or {}).get("vecFeed") or []
            if not feeds:
                break
            for f in feeds:
                p = parse_feed(f, "")
                if p.get("source_key") == feed_id:
                    return p.get("author_id") or ""
    except Exception as e:
        log.warning("resolve_poster_id 失败: %s", e)
    return ""


def wait_feed_gone(cfg: dict, feed_id: str, tries: int = 3, delay: float = 5.0) -> bool:
    """接口侧确认 feed 已不在列表里（有缓存/延迟，所以重试几次）。"""
    from . import session
    from .api import FeedClient
    from .normalize import parse_feed

    for i in range(tries):
        try:
            client = FeedClient(cfg["target"]["guild_number"], count=10, delay=(0, 0),
                                referer=cfg["target"]["share_url"],
                                cookie=session.get_cookie(cfg),
                                cookie_refresh=session.make_refresher(cfg))
            data = client.fetch_page(1, need_channel_list=True)
            ids = {parse_feed(f, "").get("source_key")
                   for f in (data.get("data") or {}).get("vecFeed") or []}
            if feed_id not in ids:
                return True
        except Exception as e:
            log.warning("删除后核对失败: %s", e)
        if i < tries - 1:
            time.sleep(delay)
    return False
