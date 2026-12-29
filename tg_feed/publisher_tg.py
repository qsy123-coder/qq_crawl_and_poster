# -*- coding: utf-8 -*-
"""Telegram Bot API 发布器：把已通过/到期帖子发到目标频道。

用法：
  python -m tg_feed.publisher_tg --id 12 --dry-run
  python -m tg_feed.publisher_tg --id 12
  python -m tg_feed.publisher_tg --due
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import mimetypes
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import config as tgcfg
from . import processor, tracker
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.publisher")


class TgAPIError(RuntimeError):
    def __init__(self, message: str, code: int = 0, retry_after: int = 0):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----tgboundary" + uuid.uuid4().hex
    out = bytearray()
    for k, v in (fields or {}).items():
        if v is None:
            continue
        out += f"--{boundary}\r\n".encode()
        out += f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode()
        out += str(v).encode("utf-8") + b"\r\n"
    for k, (filename, data, ctype) in (files or {}).items():
        out += f"--{boundary}\r\n".encode()
        out += (f'Content-Disposition: form-data; name="{k}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode("utf-8")
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


class BotClient:
    def __init__(self, token: str, api_base: str = "https://api.telegram.org",
                 proxy: str = "", timeout: int = 60):
        self.token = token
        self.api_base = api_base.rstrip("/")
        self.proxy = proxy
        self.timeout = timeout

    def _opener(self):
        if self.proxy and self.proxy.lower().startswith(("http://", "https://")):
            return urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        return urllib.request.build_opener()

    def call(self, method: str, params: dict | None = None,
             files: dict | None = None) -> object:
        if not self.token:
            raise TgAPIError("tg.channel.bot_token 未配置")
        url = f"{self.api_base}/bot{self.token}/{method}"
        fields = dict(params or {})
        if files:
            body, ctype = _multipart(fields, files)
        else:
            body = urllib.parse.urlencode(
                {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                 for k, v in fields.items() if v is not None}).encode("utf-8")
            ctype = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype})
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                j = json.loads(raw)
                desc = j.get("description") or raw[:300]
                params_ = j.get("parameters") or {}
                raise TgAPIError(desc, j.get("error_code", e.code),
                                 int(params_.get("retry_after") or 0)) from e
            except TgAPIError:
                raise
            except Exception:
                raise TgAPIError(f"HTTP {e.code}: {raw[:300]}", e.code) from e
        except urllib.error.URLError as e:
            raise TgAPIError(f"网络错误: {e.reason}") from e
        try:
            j = json.loads(raw)
        except ValueError as e:
            raise TgAPIError(f"Bot API 返回非 JSON: {raw[:200]}") from e
        if not j.get("ok"):
            params_ = j.get("parameters") or {}
            raise TgAPIError(j.get("description") or "Bot API error",
                             int(j.get("error_code") or 0),
                             int(params_.get("retry_after") or 0))
        return j.get("result")


def _client_for(cfg: dict) -> BotClient:
    tg = tgcfg.tg_cfg(cfg)
    ch = tg.get("channel") or {}
    api = tg.get("api") or {}
    return BotClient(str(ch.get("bot_token") or ""),
                     str(ch.get("bot_api_base") or "https://api.telegram.org"),
                     str(api.get("proxy") or ""))


def _chat_id(cfg: dict) -> str:
    ch = (tgcfg.tg_cfg(cfg).get("channel") or {})
    cid = str(ch.get("id") or "").strip()
    if cid:
        return cid
    user = str(ch.get("username") or "").strip().lstrip("@")
    return f"@{user}" if user else ""


def _media_path(tg: dict, rel: str) -> Path:
    root = tgcfg.resolve_path(tg.get("media_dir"), "data/tg/media")
    p = Path(rel)
    return p if p.is_absolute() else (root / p)


def _media_item(path: Path) -> tuple[str, str, bytes] | None:
    if not path.is_file():
        return None
    kind = processor.media_kind(path)
    if kind == "video":
        mime = mimetypes.guess_type(path.name)[0] or "video/mp4"
        return ("video", mime, path.read_bytes())
    ext = processor.sniff_ext(path)
    if ext in ("jpg", "jpeg", "png", "webp", "gif", "bmp") or kind == "photo":
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        return ("photo", mime, path.read_bytes())
    return None


def _chunks(seq: list, n: int):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


BOT_UPLOAD_LIMIT_MB = 45  # 留余量，Bot API 云接口上限 50MB


async def _send_user_async(cfg: dict, chat_id: str, files: list[Path], text: str,
                           video_flags: list[bool]) -> list[int]:
    """用已登录的采集账号（Telethon session）直接上传大文件/视频到频道。"""
    try:
        from telethon import TelegramClient
    except ImportError as e:
        raise RuntimeError("缺少 telethon，无法使用 user fallback 上传大文件") from e
    from .collector_tg import _parse_proxy
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id = int(api.get("api_id") or 0)
    api_hash = str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id/api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telethon session 未登录，无法上传大文件")
        kwargs = {"caption": text}
        if len(files) == 1:
            if video_flags and video_flags[0]:
                kwargs["supports_streaming"] = True
            res = await client.send_file(chat_id, str(files[0]), **kwargs)
        else:
            res = await client.send_file(chat_id, [str(p) for p in files], **kwargs)
        items = res if isinstance(res, list) else [res]
        return [int(getattr(m, "id", 0) or 0) for m in items if getattr(m, "id", None)]
    finally:
        await client.disconnect()


def _needs_user_upload(paths_items: list, limit_mb: int = BOT_UPLOAD_LIMIT_MB) -> bool:
    limit = int(limit_mb) * 1024 * 1024
    return any(p.stat().st_size > limit for p, _ in paths_items if p.is_file())


def is_forward_post(post: dict) -> bool:
    if (post.get("raw") or {}).get("forward") or (post.get("raw") or {}).get("msg_ids"):
        return True
    return any(isinstance(m, dict) and m.get("forward") for m in (post.get("media") or []))


async def _forward_user_async(cfg: dict, post: dict, text: str) -> list[int]:
    """服务器端转发：用 Telethon 用户账号把源频道消息直接转发到目标频道，并改写 caption。"""
    try:
        from telethon import TelegramClient
    except ImportError as e:
        raise RuntimeError("缺少 telethon，无法服务器端转发") from e
    from .collector_tg import _parse_proxy, normalize_channel
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id = int(api.get("api_id") or 0)
    api_hash = str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id/api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    raw = post.get("raw") or {}
    ids = raw.get("msg_ids") or [int(post.get("source_msg_id") or 0)]
    ids = [int(x) for x in ids if int(x or 0) > 0]
    src = normalize_channel(post.get("source_channel") or raw.get("source_channel") or "")
    chat_id = _chat_id(cfg)
    if not src or not ids or not chat_id:
        raise RuntimeError("转发参数不完整（source_channel/msg_ids/chat_id）")
    drop_author = bool((tg.get("publish") or {}).get("forward_drop_author", True))
    client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telethon session 未登录，无法转发")
        target = await client.get_entity(int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id)
        src_ent = await client.get_entity(src)
        res = await client.forward_messages(target, ids if len(ids) > 1 else ids[0],
                                            from_peer=src_ent, drop_author=drop_author)
        msgs = res if isinstance(res, list) else [res]
        out_ids = [int(getattr(m, "id", 0) or 0) for m in msgs if getattr(m, "id", None)]
        # 改写 caption（保留我们自己的签名/广告/start 链接）
        if out_ids and text is not None:
            try:
                await client.edit_message(target, out_ids[0], text)
            except Exception:
                pass
        return out_ids
    finally:
        await client.disconnect()


def _media_ext_hint(msg) -> str:
    try:
        if getattr(msg, "photo", None):
            return ".jpg"
        doc = getattr(msg, "document", None)
        mime = str(getattr(doc, "mime_type", "") or "").lower() if doc else ""
        if mime.startswith("video/"):
            return ".mp4"
        if mime.startswith("image/"):
            return "." + (mime.split("/", 1)[1].split(";")[0].replace("jpeg", "jpg") or "jpg")
    except Exception:
        pass
    return ""


async def _download_forward_async(cfg: dict, post: dict) -> tuple[list, Path]:
    """用户账号转发受限时的回退：只读下载源媒体，交给 Bot API 上传（总计 ≤45MB）。"""
    from telethon import TelegramClient
    from .collector_tg import _parse_proxy, normalize_channel
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id = int(api.get("api_id") or 0)
    api_hash = str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id/api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    raw = post.get("raw") or {}
    ids = raw.get("msg_ids") or [int(post.get("source_msg_id") or 0)]
    ids = [int(x) for x in ids if int(x or 0) > 0]
    src = normalize_channel(post.get("source_channel") or raw.get("source_channel") or "")
    if not src or not ids:
        raise RuntimeError("回退参数不完整（source_channel/msg_ids）")
    limit_mb = int((tg.get("publish") or {}).get("fallback_limit_mb", BOT_UPLOAD_LIMIT_MB) or BOT_UPLOAD_LIMIT_MB)
    limit = limit_mb * 1024 * 1024
    tmpdir = Path(tempfile.mkdtemp(prefix="tg_fwd_"))
    client = TelegramClient(session, api_id, api_hash, proxy=_parse_proxy(api.get("proxy") or ""))
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("Telethon session 未登录")
        src_ent = await client.get_entity(src)
        got = await client.get_messages(src_ent, ids=ids)
        msgs = got if isinstance(got, list) else [got]
        files: list[Path] = []
        total = 0
        for i, m in enumerate(msgs):
            if not m or not getattr(m, "media", None):
                continue
            dst = tmpdir / f"{i:02d}"
            p = await client.download_media(m, file=str(dst))
            if not p:
                continue
            p = Path(p)
            ext = _media_ext_hint(m)
            if not p.suffix and ext:
                q = p.with_suffix(ext)
                p.rename(q)
                p = q
            total += p.stat().st_size
            if total > limit:
                raise RuntimeError(f"源媒体超过 {limit_mb}MB，Bot API 发不了（需可用用户账号转发）")
            files.append(p)
        if not files:
            raise RuntimeError("源消息没有可下载的媒体")
        items = []
        for p in files:
            item = _media_item(p)
            if item:
                items.append((p, item))
        if not items:
            raise RuntimeError("源媒体格式无法通过 Bot API 上传")
        return items, tmpdir
    except Exception:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


def _send_items_bot(cfg: dict, chat_id: str, items: list, caption: str) -> tuple[list[int], str]:
    """把已下载的本地媒体通过 Bot API 发送（单文件或 10 图相册）。"""
    client = _client_for(cfg)
    call = client.call
    ids: list[int] = []

    def _single(path: Path, item):
        kind, mime, data = item
        method = "sendVideo" if kind == "video" else "sendPhoto"
        field = "video" if kind == "video" else "photo"
        res = call(method, {"chat_id": chat_id, "caption": caption}, {
            field: (path.name, data, mime)})
        return int(res.get("message_id") or 0) if isinstance(res, dict) else 0

    def _album(chunk, cap):
        media, files = [], {}
        for i, (path, (kind, mime, data)) in enumerate(chunk):
            key = f"file{i}"
            files[key] = (path.name, data, mime)
            ent = {"type": "photo" if kind == "photo" else "video", "media": f"attach://{key}"}
            if i == 0 and cap:
                ent["caption"] = cap
            media.append(ent)
        res = call("sendMediaGroup", {"chat_id": chat_id,
                                      "media": json.dumps(media, ensure_ascii=False)}, files)
        return [int(x.get("message_id") or 0) for x in (res or []) if isinstance(x, dict)]

    try:
        if len(items) == 1:
            ids.append(_single(*items[0]))
        else:
            for ci, chunk in enumerate(list(_chunks(items, 10))):
                ids.extend(_album(chunk, caption if ci == 0 else ""))
    except TgAPIError as e:
        return [], str(e)
    return [x for x in ids if x], ""


def send_post(cfg: dict, store: TgStore, post: dict, dry_run: bool = False,
              sender=None) -> dict:
    """发送单条帖子。sender(method, params, files) 可注入用于测试。"""
    tg = tgcfg.tg_cfg(cfg)
    chat_id = _chat_id(cfg)
    tok = tracker.make_token(tg, int(post["id"]))
    caption = processor.build_caption(cfg, post, tok)
    items = []
    for rel in (post.get("local_media") or []):
        p = _media_path(tg, rel)
        item = _media_item(p)
        if item:
            items.append((p, item))
    fwd = is_forward_post(post)
    if dry_run:
        raw_ids = (post.get("raw") or {}).get("msg_ids") or [post.get("source_msg_id")]
        return {"ok": True, "dry_run": True, "preview": {
            "chat_id": chat_id, "caption": caption, "token": tok,
            "forward": fwd, "msg_ids": raw_ids,
            "media_count": len(items) if not fwd else len(raw_ids),
            "media": [str(p) for p, _ in items]}}
    if not chat_id:
        return {"ok": False, "error": "tg.channel.id / username 未配置"}
    if fwd:
        try:
            ids = asyncio.run(_forward_user_async(cfg, post, caption))
            return {"ok": True, "msg_ids": ids, "caption": caption, "token": tok,
                    "backend": "forward"}
        except Exception as e:
            ferr = str(e)
            fb_cfg = tg.get("publish") or {}
            if sender is None and fb_cfg.get("forward_fallback", True):
                tmpdir = None
                try:
                    items_fb, tmpdir = asyncio.run(_download_forward_async(cfg, post))
                    ids_fb, berr = _send_items_bot(cfg, chat_id, items_fb, caption)
                    if ids_fb:
                        return {"ok": True, "msg_ids": ids_fb, "caption": caption, "token": tok,
                                "backend": "forward_fallback"}
                    return {"ok": False,
                            "error": f"服务器端转发失败: {ferr}; Bot 回退上传失败: {berr}"}
                except Exception as e2:
                    return {"ok": False,
                            "error": f"服务器端转发失败: {ferr}; Bot 回退失败: {e2}"}
                finally:
                    if tmpdir is not None:
                        shutil.rmtree(tmpdir, ignore_errors=True)
            return {"ok": False, "error": f"服务器端转发失败: {ferr}"}
    if not items:
        return {"ok": False, "error": "没有可发送的本地图片/视频"}

    pub_cfg = tg.get("publish") or {}
    # 大视频/大文件（>45MB）：Bot API 云接口发不了，改用 Telethon 用户账号上传
    if sender is None and pub_cfg.get("user_fallback", True) and _needs_user_upload(items):
        try:
            ids = asyncio.run(_send_user_async(
                cfg, chat_id, [p for p, _ in items], caption,
                [it[0] == "video" for _, it in items]))
            return {"ok": True, "msg_ids": ids, "caption": caption, "token": tok,
                    "backend": "user"}
        except Exception as e:
            return {"ok": False, "error": f"user fallback 上传失败: {e}"}
    client = _client_for(cfg) if sender is None else None
    call = sender or client.call
    msg_ids: list[int] = []

    def _send_single(path: Path, item):
        kind, mime, data = item
        method = "sendVideo" if kind == "video" else "sendPhoto"
        field = "video" if kind == "video" else "photo"
        res = call(method, {"chat_id": chat_id, "caption": caption}, {
            field: (path.name, data, mime)})
        return int(res.get("message_id") or 0) if isinstance(res, dict) else 0

    def _send_album(chunk, cap):
        media, files = [], {}
        for i, (path, (kind, mime, data)) in enumerate(chunk):
            key = f"file{i}"
            files[key] = (path.name, data, mime)
            ent = {"type": "photo" if kind == "photo" else "video", "media": f"attach://{key}"}
            if i == 0 and cap:
                ent["caption"] = cap
            media.append(ent)
        res = call("sendMediaGroup", {"chat_id": chat_id,
                                      "media": json.dumps(media, ensure_ascii=False)}, files)
        return [int(x.get("message_id") or 0) for x in (res or []) if isinstance(x, dict)]

    try:
        chunks = list(_chunks(items, 10))
        if len(items) == 1:
            msg_ids.append(_send_single(*items[0]))
        else:
            for ci, chunk in enumerate(chunks):
                msg_ids.extend(_send_album(chunk, caption if ci == 0 else ""))
    except TgAPIError as e:
        # Bot API 报文件过大时，自动退回 Telethon 用户上传
        msg = str(e).lower()
        if sender is None and pub_cfg.get("user_fallback", True) and any(
                k in msg for k in ("too big", "too large", "entity too large", "413")):
            try:
                ids = asyncio.run(_send_user_async(
                    cfg, chat_id, [p for p, _ in items], caption,
                    [it[0] == "video" for _, it in items]))
                return {"ok": True, "msg_ids": ids, "caption": caption, "token": tok,
                        "backend": "user"}
            except Exception as e2:
                return {"ok": False, "error": f"user fallback 上传失败: {e2}"}
        return {"ok": False, "error": str(e), "retry_after": e.retry_after}
    msg_ids = [x for x in msg_ids if x]
    return {"ok": True, "msg_ids": msg_ids, "caption": caption, "token": tok}


def publish_post(cfg: dict, store: TgStore, post_id: int, dry_run: bool = False,
                 sender=None) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    pub = tg.get("publish") or {}
    p = store.get(int(post_id))
    if not p:
        return {"ok": False, "error": "帖子不存在"}
    if p.get("status") == "published" and not dry_run:
        return {"ok": True, "already": True, "msg_ids": [p.get("published_msg_id") or ""]}
    if p.get("status") == "rejected":
        return {"ok": False, "error": "已跳过的帖子不能发布"}
    if dry_run:
        r = send_post(cfg, store, p, dry_run=True)
        r["post_id"] = p["id"]
        return r
    store.update(p["id"], status="publishing", last_error="")
    r = send_post(cfg, store, p, sender=sender)
    if r.get("ok"):
        ids = ",".join(str(x) for x in (r.get("msg_ids") or []))
        store.mark_published(p["id"], ids)
        store.log_run("publish", True, f"post={p['id']} msg_ids={ids}")
        resp = {"ok": True, "post_id": p["id"], "msg_ids": r.get("msg_ids") or []}
        if sender is None:
            try:
                from . import discussion
                dr = discussion.sync_post(cfg, store, p["id"], r.get("msg_ids") or [])
                if dr and not dr.get("skipped"):
                    resp["discussion"] = dr
            except Exception as e:
                log.warning("讨论群自动评论失败: %s", e)
        return resp
    attempts = int(p.get("attempts") or 0) + 1
    retry_max = int(pub.get("retry_max", 3))
    delay = max(1, int(pub.get("retry_delay_minutes", 10)))
    store.mark_failed(p["id"], r.get("error") or "发布失败",
                      retry=attempts < retry_max, retry_minutes=delay)
    store.log_run("publish", False, f"post={p['id']} {r.get('error')}")
    return {"ok": False, "post_id": p["id"], "error": r.get("error"), "attempts": attempts}


def publish_due(cfg: dict, store: TgStore, limit: int | None = None,
                dry_run: bool = False, sender=None, now: str | None = None) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    pub = tg.get("publish") or {}
    lim = int(limit or pub.get("max_per_run", 5))
    due = store.due(now or now_str(), lim)
    out = []
    interval = float(pub.get("interval_seconds", 3) or 0)
    for i, p in enumerate(due):
        if dry_run:
            out.append(send_post(cfg, store, p, dry_run=True))
            continue
        if i and interval:
            time.sleep(interval)
        out.append(publish_post(cfg, store, p["id"], sender=sender))
    return {"ok": all(x.get("ok") for x in out), "count": len(out), "results": out}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="TG 频道发布")
    ap.add_argument("-c", "--config", default=None)
    ap.add_argument("--id", type=int, default=0, help="发布指定帖子 id")
    ap.add_argument("--due", action="store_true", help="发布所有到期排期")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = tgcfg.load(args.config)
    store = TgStore(tgcfg.resolve_path(tgcfg.tg_cfg(cfg).get("db"), "data/tg_feed.db"))
    try:
        if args.id:
            r = publish_post(cfg, store, args.id, dry_run=args.dry_run)
        elif args.due:
            r = publish_due(cfg, store, args.limit or None, dry_run=args.dry_run)
        else:
            ap.error("需要 --id 或 --due")
            return
        print(json.dumps(r, ensure_ascii=False, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
