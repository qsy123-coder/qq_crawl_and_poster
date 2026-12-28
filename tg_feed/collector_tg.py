# -*- coding: utf-8 -*-
"""Telegram 源频道采集（Telethon / MTProto）。

用法：
  python -m tg_feed.collector_tg login                 # 首次手机号+验证码登录，生成 session
  python -m tg_feed.collector_tg collect --limit 50    # 采集全部启用源频道增量
  python -m tg_feed.collector_tg collect --source @xxx --limit 20
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path

from . import config as tgcfg
from . import processor
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.collector")


def normalize_channel(spec: str) -> str:
    """@name / https://t.me/name / t.me/s/name / name -> @name；纯数字保持数字。"""
    s = str(spec or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"-?\d+", s):
        return s
    if "t.me/" in s or "telegram.me/" in s:
        u = urllib.parse.urlparse(s if "://" in s else "https://" + s)
        parts = [p for p in u.path.split("/") if p]
        if parts and parts[0] in ("s", "c"):
            parts = parts[1:]
        if parts:
            s = parts[0]
    s = s.lstrip("@").strip("/")
    return "@" + s if s else ""


def channel_slug(channel: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(channel).lstrip("@")) or "channel"


def _parse_proxy(proxy: str):
    if not proxy:
        return None
    try:
        u = urllib.parse.urlparse(proxy)
        host, port = u.hostname, u.port
        if not host or not port:
            return None
        scheme = (u.scheme or "socks5").lower()
        user = urllib.parse.unquote(u.username or "")
        pwd = urllib.parse.unquote(u.password or "")
    except Exception:
        return None
    try:
        from python_socks import ProxyType
        ptype = {"socks5": ProxyType.SOCKS5, "socks4": ProxyType.SOCKS4,
                 "http": ProxyType.HTTP, "https": ProxyType.HTTP}.get(scheme, ProxyType.SOCKS5)
    except Exception:
        ptype = scheme
    if user or pwd:
        return (ptype, host, int(port), True, user, pwd)
    return (ptype, host, int(port))


def group_messages(messages: list) -> list[list]:
    """把同一 grouped_id 的相册消息合并成一组，其余消息单独成组；按最旧消息 id 升序。"""
    groups: dict[str, list] = {}
    for m in messages:
        gid = getattr(m, "grouped_id", None)
        key = f"g{gid}" if gid else f"m{getattr(m, 'id', 0)}"
        groups.setdefault(key, []).append(m)
    out = [sorted(v, key=lambda x: int(getattr(x, "id", 0))) for v in groups.values()]
    out.sort(key=lambda g: min(int(getattr(x, "id", 0)) for x in g))
    return out


def _msg_caption(group: list) -> str:
    for m in group:
        t = getattr(m, "message", None) or getattr(m, "raw_text", None) or ""
        if str(t).strip():
            return str(t)
    return ""


def _has_media(m) -> bool:
    return bool(getattr(m, "media", None))


def _is_photo(m) -> bool:
    med = getattr(m, "media", None)
    if not med:
        return False
    return type(med).__name__ == "MessageMediaPhoto" or bool(getattr(med, "photo", None))


async def _save_message_thumb(client, msg, media_dir: Path, sub: str, tg: dict) -> str:
    """下载视频消息的缩略图并保存到 media_dir/sub（返回相对 media 根目录的 thumb 路径）。"""
    try:
        with tempfile.TemporaryDirectory(prefix="tgth_") as td:
            got = None
            for thumb_idx in (-1, 0):
                try:
                    got = await client.download_media(msg, file=str(Path(td) / "thumb"), thumb=thumb_idx)
                except Exception:
                    got = None
                if got and Path(got).is_file():
                    break
            if not got or not Path(got).is_file():
                return ""
            _local, meta, _hashes = processor.prepare_media(
                [got], media_dir, sub, max_side=480, quality=80, max_media_mb=5)
            if meta:
                return meta[0].get("thumb") or meta[0].get("file") or ""
    except Exception as e:
        log.warning("下载缩略图失败 %s/%s: %s", getattr(msg, "id", "?"), sub, e)
    return ""


def _msg_views(grp: list) -> int:
    vals = []
    for m in grp:
        try:
            vals.append(int(getattr(m, "views", 0) or 0))
        except (TypeError, ValueError):
            pass
    return max(vals) if vals else 0


def _media_size(m) -> int:
    med = getattr(m, "media", None)
    if not med:
        return 0
    doc = getattr(med, "document", None)
    if doc is not None:
        try:
            return int(getattr(doc, "size", 0) or 0)
        except (TypeError, ValueError):
            return 0
    return 0


async def _collect_one(cfg: dict, store: TgStore, client, source: str,
                       limit: int, dry_run: bool = False, backfill: bool = False,
                       include_videos_override: bool | None = None) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    media_dir = tgcfg.resolve_path(tg.get("media_dir"), "data/tg/media")
    spec = normalize_channel(source)
    src_row = store.ensure_source(spec)
    entity = await client.get_entity(int(spec) if spec.lstrip("-").isdigit() else spec)
    username = getattr(entity, "username", "") or spec.lstrip("@")
    title = getattr(entity, "title", "") or username
    min_id = 0 if backfill else int(src_row.get("last_msg_id") or 0)
    msgs = [m async for m in client.iter_messages(entity, limit=int(limit), min_id=min_id)]
    groups = group_messages(msgs)
    cset = tg.get("collect") or {}
    include_videos = (bool(include_videos_override) if include_videos_override is not None
                      else bool(cset.get("include_videos", False)))
    video_mode = str(cset.get("video_mode") or "").strip().lower()
    if include_videos_override is False:
        video_mode = "skip"
    elif not video_mode:
        video_mode = "download" if include_videos else "skip"
    max_video_mb = int(cset.get("max_video_mb", 0) or 0)
    max_video_bytes = max_video_mb * 1024 * 1024 if max_video_mb > 0 else 0
    stats = {"source": spec, "title": title, "scanned": len(msgs), "groups": len(groups),
             "inserted": 0, "dup_source": 0, "dup_hash": 0, "empty": 0,
             "banned": 0, "text_only": 0, "video_skipped": 0, "video_forwarded": 0,
             "max_msg_id": min_id}

    for grp in groups:
        gid = min(int(getattr(m, "id", 0)) for m in grp)
        stats["max_msg_id"] = max(stats["max_msg_id"], gid)
        if store.conn.execute("SELECT 1 FROM tg_posts WHERE source_channel=? AND source_msg_id=?",
                              (spec, gid)).fetchone():
            stats["dup_source"] += 1
            continue
        media_msgs = [m for m in grp if _has_media(m)]
        if not media_msgs:
            stats["text_only"] += 1
            continue
        # 服务器端转发模式：含视频/文档的帖子不下载，记录 msg_ids 由 Telethon 直接转发
        if video_mode == "forward":
            vids = [m for m in media_msgs if not _is_photo(m)]
            if vids:
                caption_raw = _msg_caption(grp)
                reason = processor.check_banned(caption_raw)
                d0 = getattr(grp[0], "date", None)
                ts0 = 0
                if d0 is not None:
                    try:
                        ts0 = int(d0.timestamp())
                    except Exception:
                        ts0 = 0
                cap = processor.clean_caption(caption_raw)
                if reason:
                    stats["banned"] += 1
                    pid, st = store.add_post({
                        "source_channel": spec, "source_msg_id": gid, "content_hash": "",
                        "caption": cap, "status": "rejected", "created_ts": ts0,
                        "views": _msg_views(grp),
                        "raw": {"source_url": f"https://t.me/{username}/{gid}",
                                "banned": reason, "forward": True,
                                "msg_ids": [int(getattr(m, "id", 0)) for m in grp]}})
                    if st == "inserted":
                        store.update(pid, last_error=reason)
                    continue
                if dry_run:
                    stats["inserted"] += 1
                    stats["video_forwarded"] += 1
                    continue
                ids = [int(getattr(m, "id", 0)) for m in grp]
                size = max((_media_size(m) for m in grp), default=0)
                chash = processor.content_hash(cap, [f"fwd:{spec}:{gid}"])
                media_entry = {"kind": "video", "forward": True, "file": "", "bytes": size}
                try:
                    thr = await _save_message_thumb(
                        client, grp[0], media_dir, f"{channel_slug(username)}/{gid}", tg)
                    if thr:
                        media_entry["thumb"] = thr
                except Exception as e:
                    log.warning("缩略图处理失败 %s/%s: %s", spec, gid, e)
                pid, st = store.add_post({
                    "source_channel": spec, "source_msg_id": gid, "content_hash": chash,
                    "caption": cap, "media": [media_entry],
                    "local_media": [], "status": "pending", "created_ts": ts0,
                    "views": _msg_views(grp),
                    "raw": {"source_url": f"https://t.me/{username}/{gid}",
                            "forward": True, "msg_ids": ids,
                            "grouped": bool(getattr(grp[0], "grouped_id", None)),
                            "media_count": len(ids), "size": size}})
                if st == "inserted":
                    stats["inserted"] += 1
                    stats["video_forwarded"] += 1
                else:
                    stats["dup_hash"] += 1
                continue
            # 纯图片组走正常下载流程
            media_msgs = [m for m in media_msgs if _is_photo(m)]
            if not media_msgs:
                continue
        if video_mode != "download":
            media_msgs = [m for m in media_msgs if _is_photo(m)]
            if not media_msgs:
                stats["video_skipped"] += 1
                continue
        else:
            kept = []
            for m in media_msgs:
                if _is_photo(m):
                    kept.append(m)
                    continue
                sz = _media_size(m)
                if max_video_bytes and 0 < sz <= max_video_bytes:
                    kept.append(m)
                else:
                    stats["video_skipped"] += 1
            if not kept:
                continue
            media_msgs = kept
        caption_raw = _msg_caption(grp)
        d0 = getattr(grp[0], "date", None)
        ts0 = 0
        if d0 is not None:
            try:
                ts0 = int(d0.timestamp())
            except Exception:
                ts0 = 0
        reason = processor.check_banned(caption_raw)
        if reason:
            stats["banned"] += 1
            pid, st = store.add_post({
                "source_channel": spec, "source_msg_id": gid, "content_hash": "",
                "caption": processor.clean_caption(caption_raw), "status": "rejected",
                "created_ts": ts0, "views": _msg_views(grp),
                "raw": {"source_url": f"https://t.me/{username}/{gid}", "banned": reason},
            })
            if st == "inserted":
                store.update(pid, last_error=reason)
            continue
        if dry_run:
            stats["inserted"] += 1
            continue

        sub = f"{channel_slug(username)}/{gid}"
        with tempfile.TemporaryDirectory(prefix="tgdl_") as td:
            downloaded: list[Path] = []
            for mi, m in enumerate(media_msgs):
                try:
                    got = await client.download_media(m, file=str(Path(td) / f"{mi:02d}"))
                except Exception as e:
                    log.warning("下载媒体失败 %s/%s: %s", spec, gid, e)
                    got = None
                if got and Path(got).is_file():
                    downloaded.append(Path(got))
            if not downloaded:
                stats["empty"] += 1
                continue
            local_media, media_meta, hashes = processor.prepare_media(
                downloaded, media_dir, sub,
                max_side=int((tg.get("collect") or {}).get("max_side", 1600)),
                quality=int((tg.get("collect") or {}).get("jpeg_quality", 86)),
                max_media_mb=max(int((tg.get("collect") or {}).get("max_media_mb", 20)),
                                 max_video_mb if include_videos else 0))
        if not local_media:
            stats["empty"] += 1
            continue
        cap = processor.clean_caption(caption_raw)
        chash = processor.content_hash(cap, hashes)
        ts = 0
        d = getattr(grp[0], "date", None)
        if d is not None:
            try:
                ts = int(d.timestamp())
            except Exception:
                ts = 0
        pid, st = store.add_post({
            "source_channel": spec, "source_msg_id": gid, "content_hash": chash,
            "caption": cap, "media": media_meta, "local_media": local_media,
            "status": "pending", "created_ts": ts, "views": _msg_views(grp),
            "raw": {"source_url": f"https://t.me/{username}/{gid}",
                    "grouped": bool(getattr(grp[0], "grouped_id", None)),
                    "media_count": len(local_media)},
        })
        if st == "inserted":
            stats["inserted"] += 1
        elif st == "duplicate_source":
            stats["dup_source"] += 1
        else:
            stats["dup_hash"] += 1
    store.ensure_source(spec, name=title, chat_id=str(getattr(entity, "id", "") or ""))
    store.mark_source_scanned(spec, stats["max_msg_id"])
    return stats


async def _run_async(cfg: dict, store: TgStore, sources: list[str], limit: int,
                     dry_run: bool = False, backfill: bool = False,
                     include_videos_override: bool | None = None) -> list[dict]:
    try:
        from telethon import TelegramClient
    except ImportError as e:
        raise RuntimeError("缺少 telethon：pip install -i https://pypi.tuna.tsinghua.edu.cn/simple telethon") from e
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id = int(api.get("api_id") or 0)
    api_hash = str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id / api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    Path(session).parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise RuntimeError("Telegram 账号未登录：先运行 python -m tg_feed.collector_tg login")
    out = []
    try:
        for src in sources:
            try:
                r = await _collect_one(cfg, store, client, src, limit, dry_run=dry_run,
                                       backfill=backfill,
                                       include_videos_override=include_videos_override)
            except Exception as e:
                log.exception("采集失败 %s", src)
                store.mark_source_scanned(normalize_channel(src), error=str(e))
                r = {"source": normalize_channel(src), "error": str(e)}
            out.append(r)
    finally:
        await client.disconnect()
    return out


async def _login_async(cfg: dict) -> None:
    try:
        from telethon import TelegramClient
    except ImportError as e:
        raise RuntimeError("缺少 telethon：pip install -i https://pypi.tuna.tsinghua.edu.cn/simple telethon") from e
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id, api_hash = int(api.get("api_id") or 0), str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id / api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    Path(session).parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
    await client.start()
    me = await client.get_me()
    print(f"登录成功：{getattr(me, 'first_name', '')} (@{getattr(me, 'username', '') or '-'}) id={getattr(me, 'id', '')}")
    await client.disconnect()


def backfill_forward_thumbs(cfg: dict, store: TgStore, limit: int = 200) -> dict:
    """给已入库的转发视频补下载缩略图（只补缺 thumb 的帖子）。"""
    tg = tgcfg.tg_cfg(cfg)
    media_dir = tgcfg.resolve_path(tg.get("media_dir"), "data/tg/media")
    rows = [dict(r) for r in store.conn.execute(
        "SELECT * FROM tg_posts WHERE raw_json LIKE '%\"forward\": true%' ORDER BY id")]
    need = []
    for d in rows:
        try:
            media = json.loads(d.get("media_json") or "[]")
        except Exception:
            media = []
        if any(isinstance(m, dict) and m.get("forward") and not m.get("thumb") for m in media):
            need.append((d, media))
    if not need:
        return {"ok": True, "updated": 0, "candidates": 0}
    need = need[:int(limit)]

    async def _run():
        try:
            from telethon import TelegramClient
        except ImportError as e:
            raise RuntimeError("缺少 telethon") from e
        api = tg.get("api") or {}
        api_id = int(api.get("api_id") or 0)
        api_hash = str(api.get("api_hash") or "")
        session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
        client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
        await client.connect()
        updated = 0
        try:
            if not await client.is_user_authorized():
                return 0
            for d, media in need:
                raw = {}
                try:
                    raw = json.loads(d.get("raw_json") or "{}")
                except Exception:
                    pass
                ids = [int(x) for x in (raw.get("msg_ids") or [d.get("source_msg_id") or 0]) if int(x or 0) > 0]
                src = normalize_channel(d.get("source_channel") or "")
                if not ids or not src:
                    continue
                try:
                    ent = await client.get_entity(int(src) if src.lstrip("-").isdigit() else src)
                    ms = await client.get_messages(ent, ids=ids)
                    ms = ms if isinstance(ms, list) else [ms]
                    msg = next((m for m in ms if m and getattr(m, "media", None)), None)
                    if not msg:
                        continue
                    username = getattr(ent, "username", "") or src.lstrip("@")
                    thr = await _save_message_thumb(
                        client, msg, media_dir, f"{channel_slug(username)}/{d['source_msg_id']}", tg)
                    if thr:
                        for m in media:
                            if isinstance(m, dict) and m.get("forward"):
                                m["thumb"] = thr
                        store.update(d["id"], media_json=media)
                        updated += 1
                except Exception as e:
                    log.warning("补缩略图失败 post=%s: %s", d.get("id"), e)
        finally:
            await client.disconnect()
        return updated

    updated = asyncio.run(_run())
    return {"ok": True, "updated": updated, "candidates": len(need)}


def backfill_views(cfg: dict, store: TgStore, limit: int = 500) -> dict:
    """从 Telegram 源消息回填 tg_posts.views / created_ts（用于按播放量排序）。"""
    tg = tgcfg.tg_cfg(cfg)
    rows = [dict(r) for r in store.conn.execute(
        "SELECT * FROM tg_posts WHERE COALESCE(views,0)=0 ORDER BY id LIMIT ?", (int(limit),))]
    if not rows:
        return {"ok": True, "updated": 0, "candidates": 0}
    # 按源分组取 msg id 列表
    by_src: dict[str, list[tuple[int, list[int]]]] = {}
    for d in rows:
        raw = {}
        try:
            raw = json.loads(d.get("raw_json") or "{}")
        except Exception:
            pass
        ids = [int(x) for x in (raw.get("msg_ids") or [d.get("source_msg_id") or 0]) if int(x or 0) > 0]
        src = normalize_channel(d.get("source_channel") or "")
        if ids and src:
            by_src.setdefault(src, []).append((int(d["id"]), ids))

    async def _run():
        try:
            from telethon import TelegramClient
        except ImportError as e:
            raise RuntimeError("缺少 telethon") from e
        api = tg.get("api") or {}
        client = TelegramClient(str(tgcfg.resolve_path(api.get("session"), "data/tg/main")),
                                int(api.get("api_id") or 0), str(api.get("api_hash") or ""),
                                proxy=_parse_proxy(api.get("proxy") or ""))
        await client.connect()
        updated = 0
        try:
            if not await client.is_user_authorized():
                return 0
            for src, items in by_src.items():
                try:
                    ent = await client.get_entity(int(src) if src.lstrip("-").isdigit() else src)
                    all_ids = sorted({i for _, ids in items for i in ids})
                    msgs = await client.get_messages(ent, ids=all_ids)
                    msgs = msgs if isinstance(msgs, list) else [msgs]
                    mmap = {int(m.id): m for m in msgs if m is not None}
                    for pid, ids in items:
                        ms = [mmap[i] for i in ids if i in mmap]
                        if not ms:
                            continue
                        views = max((int(getattr(m, "views", 0) or 0) for m in ms), default=0)
                        d = next(m.date for m in ms if getattr(m, "date", None))
                        ts = int(d.timestamp()) if d else 0
                        store.update(pid, views=views, created_ts=ts)
                        updated += 1
                except Exception as e:
                    log.warning("回填播放量失败 %s: %s", src, e)
        finally:
            await client.disconnect()
        return updated

    updated = asyncio.run(_run())
    return {"ok": True, "updated": updated, "candidates": len(rows)}


def run_collect(cfg: dict, store: TgStore, source: str | None = None, limit: int | None = None,
                dry_run: bool = False, backfill: int = 0,
                photos_only: bool = False) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    lim = int(backfill or limit or (tg.get("collect") or {}).get("default_limit", 100))
    if source:
        store.ensure_source(normalize_channel(source))
        sources = [normalize_channel(source)]
    else:
        sources = [s["channel"] for s in store.list_sources() if s.get("enabled")]
        if not sources:
            for s in (tg.get("sources") or []):
                ch = s.get("channel") if isinstance(s, dict) else str(s)
                if ch:
                    store.ensure_source(normalize_channel(ch),
                                        name=(s.get("name") if isinstance(s, dict) else "") or "")
                    if not isinstance(s, dict) or s.get("enabled", True):
                        sources.append(normalize_channel(ch))
    started = now_str()
    if dry_run:
        detail = f"dry_run sources={sources} limit={lim} backfill={int(backfill or 0)} photos_only={photos_only}"
        store.log_run("collect", True, detail, started)
        return {"ok": True, "dry_run": True, "sources": sources, "limit": lim,
                "backfill": int(backfill or 0)}
    if not sources:
        return {"ok": False, "error": "没有启用中的源频道，先在 config.yaml 的 tg.sources 或 /tg 页面添加"}
    try:
        out = asyncio.run(_run_async(cfg, store, sources, lim,
                                     backfill=bool(backfill),
                                     include_videos_override=(False if photos_only else None)))
        ok = not any(r.get("error") for r in out)
        store.log_run("collect", ok, str(out)[:1500], started)
        return {"ok": ok, "results": out}
    except Exception as e:
        store.log_run("collect", False, str(e), started)
        return {"ok": False, "error": str(e)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="TG 源频道采集")
    ap.add_argument("-c", "--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="手机号+验证码登录并生成 session")
    p = sub.add_parser("collect", help="采集源频道")
    p.add_argument("--source", default=None, help="只采这个源频道（@name 或 t.me 链接）")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--backfill", type=int, default=0, help="忽略 last_msg_id，往前回填最近 N 条")
    p.add_argument("--photos-only", action="store_true", help="本次只收图片，跳过视频")
    p.add_argument("--dry-run", action="store_true")
    sub.add_parser("sources", help="列出已登记源频道")
    pth = sub.add_parser("thumbs", help="给转发视频补下载缩略图")
    pth.add_argument("--limit", type=int, default=200)
    pvw = sub.add_parser("views", help="从源消息回填播放量 views（按播放量排序用）")
    pvw.add_argument("--limit", type=int, default=500)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = tgcfg.load(args.config)
    if args.cmd == "login":
        asyncio.run(_login_async(cfg))
        return
    store = TgStore(tgcfg.resolve_path(cfg.get("db"), "data/tg_feed.db"))
    try:
        if args.cmd == "sources":
            for s in store.list_sources():
                print(s["channel"], "|", s["name"], "| last_msg_id=", s["last_msg_id"],
                      "|", s["last_scanned_at"] or "-", "|", s["last_error"] or "")
            return
        if args.cmd == "thumbs":
            print(backfill_forward_thumbs(cfg, store, limit=args.limit))
            return
        if args.cmd == "views":
            print(backfill_views(cfg, store, limit=args.limit))
            return
        r = run_collect(cfg, store, args.source, args.limit or None, args.dry_run,
                        backfill=args.backfill, photos_only=args.photos_only)
        print(r)
    finally:
        store.close()


if __name__ == "__main__":
    main()
