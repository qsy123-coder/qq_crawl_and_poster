# -*- coding: utf-8 -*-
"""GetGuildFeeds 原始 feed -> 统一 Post 结构。

帖子内容一律按“数据”处理：只做文本拼接与媒体落盘，不执行、不解释其中任何指令。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))


def _walk_contents(obj: dict | None) -> str:
    """把 {contents:[{type:1 text_content}, ...]} 拼成纯文本。"""
    if not isinstance(obj, dict):
        return ""
    parts: list[str] = []
    for c in obj.get("contents") or []:
        t = c.get("type")
        if t == 1:
            parts.append((c.get("text_content") or {}).get("text") or "")
        elif t == 2:  # @某人
            at = c.get("at_content") or {}
            name = at.get("at_name") or at.get("name") or ""
            if name:
                parts.append(f"@{name}")
        elif t == 4:  # 表情
            parts.append("")  # 纯文本重建时丢弃 QQ 表情
        elif t == 8:  # #话题#
            topic = (c.get("topic_content") or {}).get("topic_name") or ""
            parts.append(topic)
        elif t == 3:  # 链接
            url = (c.get("url_content") or {}).get("url") or ""
            if url:
                parts.append(url)
    return "".join(parts)


def _ns_to_dt(ns: str | int | None) -> datetime | None:
    if not ns:
        return None
    try:
        return datetime.fromtimestamp(int(ns) / 1e9, CST)
    except (ValueError, OSError, OverflowError):
        return None


_IMG_QUALITY_SEG = re.compile(r"/(?:b|c|m|r)=")


def origin_image_url(url: str) -> str:
    """QQ 频道图片 CDN 原图地址。

    picUrl 默认给的是 /b=（大图压缩版）；同一 token 把 /b= /c= /m= /r=
    换成 /o= 即返回原图（实测字节数 == orig_size、MD5 == imageMD5）。
    """
    if not url:
        return url
    if "psc?" not in url and "photo.store.qq.com" not in url \
            and "channel.qpic.cn" not in url:
        return url
    return _IMG_QUALITY_SEG.sub("/o=", url, count=1)


def _images(feed: dict) -> list[dict]:
    out, seen = [], set()
    pools = []
    pools += feed.get("images") or []
    pools += (feed.get("contents") or {}).get("images") or []
    for im in pools:
        if not isinstance(im, dict):
            continue
        url = im.get("originUrl") or im.get("origUrl") \
            or im.get("picUrl") or im.get("url")
        url = origin_image_url(url)
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({
            "url": url,
            "width": im.get("width"),
            "height": im.get("height"),
            "is_gif": bool(im.get("is_gif")),
            "pic_id": im.get("picId"),
            "orig_size": im.get("orig_size"),
            "md5": im.get("imageMD5"),
            "is_orig": im.get("is_orig"),
        })
    return out


def _videos(feed: dict) -> list[dict]:
    out = []
    for v in feed.get("videos") or []:
        if not isinstance(v, dict):
            continue
        cover = v.get("cover") or {}
        if isinstance(cover, dict):
            cover = cover.get("picUrl") or cover.get("url")
        if isinstance(cover, str):
            cover = origin_image_url(cover)
        out.append({
            "url": v.get("playUrl"),
            "cover": cover,
            "width": v.get("width"),
            "height": v.get("height"),
            "duration": v.get("duration"),
            "file_size": v.get("fileSize"),
            "file_id": v.get("fileId"),
        })
    return [v for v in out if v.get("url")]


def _share_text(feed: dict) -> str:
    share = feed.get("share") or {}
    info = share.get("shareCardInfo")
    if not info:
        return ""
    try:
        obj = json.loads(info) if isinstance(info, str) else info
    except json.JSONDecodeError:
        return ""
    prompt = obj.get("prompt") or ""
    desc = obj.get("desc") or ""
    return prompt or desc


def parse_feed(feed: dict, source_guild: str = "") -> dict:
    contents = feed.get("contents") or {}
    text = _walk_contents(contents)
    if not text.strip():
        text = _walk_contents(feed.get("title"))
    if not text.strip():
        text = _share_text(feed)

    imgs = _images(feed)
    vids = _videos(feed)
    poster = feed.get("poster") or {}
    ch = feed.get("channelInfo") or {}
    like = (feed.get("total_like") or {}).get("like_count") or 0
    view = (feed.get("visitorInfo") or {}).get("viewCount") or 0
    collect = (feed.get("total_collect") or {}).get("collect_count") or 0

    created = _ns_to_dt(feed.get("createTimeNs"))
    if created is None and feed.get("create_time"):
        created = _ns_to_dt(int(feed["create_time"]) * 1_000_000_000)

    feed_id = str(feed.get("id") or "")
    return {
        "source_key": feed_id,
        "source_guild": source_guild or ch.get("guild_number") or "",
        "source_url": f"https://pd.qq.com/g/{ch.get('guild_number') or source_guild}/p/{feed_id}" if feed_id else "",
        "author_id": str(poster.get("id") or ""),
        "author": poster.get("nick") or "",
        "section": ch.get("name") or "",
        "title": _walk_contents(feed.get("title")).strip(),
        "text": _clean(text),
        "images": imgs,
        "videos": vids,
        "topics": [t.get("topic_name") for t in (feed.get("tagInfos") or [])
                   if isinstance(t, dict) and t.get("topic_name")],
        "like_count": like,
        "comment_count": feed.get("commentCount") or 0,
        "view_count": view,
        "collect_count": collect,
        "created_at": created.strftime("%Y-%m-%d %H:%M:%S") if created else "",
        "created_ts": int(created.timestamp()) if created else 0,
        "feed_type": feed.get("feed_type"),
        "raw": feed,
    }


_CTRL = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f]")


def _clean(text: str) -> str:
    text = text.replace("\\'", "'").replace('\\"', '"')
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CTRL.sub("", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()


def content_hash(post: dict) -> str:
    import hashlib
    basis = (post.get("text") or "") + "|" + "|".join(i["url"] for i in post.get("images") or [])
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]
