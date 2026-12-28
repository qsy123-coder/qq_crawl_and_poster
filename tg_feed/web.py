# -*- coding: utf-8 -*-
"""tg_feed HTTP 路由：挂到 qq_feed.web.Handler（/tg 审核台 API）。"""
from __future__ import annotations

import json
import logging
import mimetypes
import threading
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from . import collector_tg as collector
from . import config as tgcfg
from . import publisher_tg as publisher
from . import remote_sync as remote
from . import tracker
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.web")

_STATE_LOCK = threading.Lock()
_STATE: dict = {"running": False, "kind": "", "started_at": "", "last": {}, "error": ""}


def _remote_view(app) -> bool:
    return bool(remote.remote_cfg(app.cfg).get("enabled"))


def _store(app) -> TgStore:
    tg = tgcfg.tg_cfg(app.cfg)
    r = remote.remote_cfg(app.cfg)
    if r["enabled"]:
        p = tgcfg.resolve_path(r["read_db"], "data/tg_remote.db")
        if p.is_file():
            return TgStore(p)
    return TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))


def _media_root(app) -> Path:
    tg = tgcfg.tg_cfg(app.cfg)
    return tgcfg.resolve_path(tg.get("media_dir"), "data/tg/media").resolve()


def _media_url(rel: str) -> str:
    if not rel:
        return ""
    return "/api/tg/media/" + urllib.parse.quote(str(rel).replace("\\", "/"))


def post_json(app, p: dict, full: bool = False) -> dict:
    media = []
    for m in (p.get("media") or []):
        if isinstance(m, dict):
            media.append({
                "kind": m.get("kind") or "photo",
                "file": m.get("file") or "",
                "url": _media_url(m.get("file") or ""),
                "thumb": m.get("thumb") or "",
                "thumb_url": _media_url(m.get("thumb") or ""),
                "width": m.get("width") or 0, "height": m.get("height") or 0,
            })
    local_media = p.get("local_media") or []
    if not media and local_media:
        media = [{"kind": "photo", "file": x, "url": _media_url(x), "thumb": x,
                  "thumb_url": _media_url(x), "width": 0, "height": 0} for x in local_media]
    raw = p.get("raw") or {}
    out = {
        "id": p["id"], "status": p.get("status"), "caption": p.get("caption") or "",
        "tags": p.get("tags") or "",
        "source_channel": p.get("source_channel") or "",
        "source_msg_id": p.get("source_msg_id") or 0,
        "source_url": raw.get("source_url") or "",
        "created_at": p.get("created_at") or "",
        "created_ts": p.get("created_ts") or 0,
        "scheduled_at": p.get("scheduled_at") or "",
        "published_at": p.get("published_at") or "",
        "published_msg_id": p.get("published_msg_id") or "",
        "attempts": p.get("attempts") or 0,
        "views": p.get("views") or 0,
        "last_error": p.get("last_error") or "",
        "media_count": len(media),
        "media": media,
        "media_urls": [m["url"] for m in media],
        "thumb_url": media[0]["thumb_url"] if media else "",
        "start_token": tracker.make_token(tgcfg.tg_cfg(app.cfg), int(p["id"])),
    }
    if full:
        out["raw"] = raw
        out["local_media"] = local_media
    return out


def _parse_dt(s: str) -> str | None:
    t = str(s or "").strip().replace("T", " ")
    if not t:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(t[:19] if fmt.endswith("%S") else t[:16], fmt).strftime(
                "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def _serve_media(handler, app, rel: str) -> None:
    root = _media_root(app)
    try:
        target = (root / urllib.parse.unquote(rel)).resolve()
        target.relative_to(root)
    except (ValueError, OSError):
        return handler._err(404, "not found")
    if not target.is_file():
        return handler._err(404, "not found")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    data = target.read_bytes()
    return handler._send(200, data, ctype, cache="public, max-age=3600")


def _state_payload(app) -> dict:
    tg = tgcfg.tg_cfg(app.cfg)
    db = _store(app)
    try:
        counts = db.counts()
        stats = tracker.stats(db)
        sources = db.list_sources()
        runs = db.recent_runs(8)
        due = len(db.due(now_str(), 1000))
        ch = tg.get("channel") or {}
        api = tg.get("api") or {}
        cfg_summary = {
            "channel_id_set": bool(str(ch.get("id") or "").strip()),
            "channel_username": str(ch.get("username") or ""),
            "bot_token_set": bool(str(ch.get("bot_token") or "").strip()),
            "website_url": str(ch.get("website_url") or ""),
            "signature": str(ch.get("signature") or ""),
            "ad_text": str(ch.get("ad_text") or ""),
            "api_configured": bool(api.get("api_id") and api.get("api_hash")),
            "max_per_day": int((tg.get("publish") or {}).get("max_per_day", 40) or 0),
            "api_key_set": bool(str((tg.get("track") or {}).get("api_key") or "").strip()),
            "remote_view": _remote_view(app),
        }
        if cfg_summary["remote_view"]:
            rs = remote.read_status()
            cfg_summary["remote_updated_at"] = rs.get("at") or ""
            cfg_summary["remote_error"] = rs.get("error") or ""
            cfg_summary["remote_ok"] = bool(rs.get("ok"))
    finally:
        db.close()
    with _STATE_LOCK:
        run_state = dict(_STATE)
    return {"ok": True, "counts": counts, "due_count": due, "sources": sources,
            "stats": stats, "runs": runs, "config": cfg_summary, "task": run_state}


def _start_collect(app, body: dict) -> dict:
    with _STATE_LOCK:
        if _STATE.get("running"):
            return {"ok": False, "error": "已有采集任务在运行", "task": dict(_STATE)}
        _STATE.update(running=True, kind="collect", started_at=now_str(),
                      last={}, error="")
    cfg = app.cfg
    source = str(body.get("source") or "").strip() or None
    limit = int(body.get("limit") or 0) or None
    dry_run = bool(body.get("dry_run"))
    backfill = int(body.get("backfill") or 0)
    photos_only = bool(body.get("photos_only"))

    def worker():
        db = None
        try:
            db = _store(app)
            r = collector.run_collect(cfg, db, source=source, limit=limit, dry_run=dry_run,
                                      backfill=backfill, photos_only=photos_only)
        except Exception as e:
            log.exception("TG 采集异常")
            r = {"ok": False, "error": str(e)}
        finally:
            if db is not None:
                db.close()
        with _STATE_LOCK:
            _STATE.update(running=False, last=r or {},
                          error=str((r or {}).get("error") or ""))

    threading.Thread(target=worker, daemon=True, name="tg-collect").start()
    return {"ok": True, "started": True}


def route_get(handler, app, path: str, qs: dict) -> bool:
    if not path.startswith("/api/tg/"):
        return False
    if path == "/api/tg/state":
        handler._send(200, _state_payload(app))
        return True
    if path == "/api/tg/stats":
        db = _store(app)
        try:
            handler._send(200, {"ok": True, "stats": tracker.stats(db)})
        finally:
            db.close()
        return True
    if path == "/api/tg/posts":
        status = (qs.get("status") or ["pending"])[0]
        q = (qs.get("q") or [""])[0]
        try:
            limit = max(1, min(500, int((qs.get("limit") or ["200"])[0])))
        except ValueError:
            limit = 200
        db = _store(app)
        try:
            rows = db.list_posts(status, q, limit)
            handler._send(200, {"ok": True, "counts": db.counts(),
                                "posts": [post_json(app, r) for r in rows]})
        finally:
            db.close()
        return True
    if path.startswith("/api/tg/posts/"):
        pid = path.rsplit("/", 1)[-1]
        if not pid.isdigit():
            handler._err(400, "bad id")
            return True
        db = _store(app)
        try:
            p = db.get(int(pid))
            if not p:
                handler._err(404, "not found")
            else:
                handler._send(200, {"ok": True, "post": post_json(app, p, full=True)})
        finally:
            db.close()
        return True
    if path.startswith("/api/tg/media/"):
        _serve_media(handler, app, path[len("/api/tg/media/"):])
        return True
    return False


def route_post(handler, app, path: str, body: dict) -> bool:
    if not path.startswith("/api/tg/"):
        return False
    if _remote_view(app):
        handler._err(403, "服务器托管中，当前控制台只读；请到服务器操作或等待自动任务")
        return True
    if path == "/api/tg/collect":
        r = _start_collect(app, body)
        handler._send(200 if r.get("ok") else 409, r)
        return True
    if path == "/api/tg/bulk":
        action = str(body.get("action") or "").strip()
        limit = max(1, min(500, int(body.get("limit") or 100)))
        db = _store(app)
        try:
            if action == "approve":
                n = db.bulk_approve(limit=limit, statuses=("pending",))
                handler._send(200, {"ok": True, "approved": n, "counts": db.counts()})
                return True
            if action == "schedule":
                from . import scheduler as sched
                statuses = tuple(body.get("statuses") or ("pending", "approved"))
                r = sched.auto_schedule_pending(db, app.cfg, statuses=statuses, limit=limit,
                                                gap_minutes=body.get("gap_minutes"))
                handler._send(200, {**r, "counts": db.counts()})
                return True
            handler._err(400, "action 仅支持 approve / schedule")
            return True
        finally:
            db.close()
    if path == "/api/tg/publish_due":
        db = _store(app)
        try:
            r = publisher.publish_due(app.cfg, db, limit=body.get("limit"),
                                      dry_run=bool(body.get("dry_run")))
            handler._send(200, r)
        finally:
            db.close()
        return True
    if path == "/api/tg/track":
        tok = str(body.get("tok") or body.get("start") or "").strip()
        kind = str(body.get("kind") or "click").strip().lower()
        if kind not in ("click", "register", "pay"):
            handler._err(400, "kind 只能是 click/register/pay")
            return True
        if not tok:
            handler._err(400, "缺少 tok")
            return True
        expect = str((tgcfg.tg_cfg(app.cfg).get("track") or {}).get("api_key") or "").strip()
        if expect:
            got = str((getattr(handler, "headers", {}) or {}).get("X-TG-Key") or "").strip()
            if got != expect:
                handler._err(401, "X-TG-Key 不正确")
                return True
        db = _store(app)
        try:
            tracker.record_event(db, tok, user_id=str(body.get("user_id") or ""), kind=kind)
            handler._send(200, {"ok": True, "tok": tok, "kind": kind})
        finally:
            db.close()
        return True
    if path == "/api/tg/sources":
        ch = collector.normalize_channel(str(body.get("channel") or ""))
        if not ch:
            handler._err(400, "缺少频道 @username 或链接")
            return True
        db = _store(app)
        try:
            rec = db.ensure_source(ch, name=str(body.get("name") or ""))
            handler._send(200, {"ok": True, "source": rec})
        finally:
            db.close()
        return True
    if path == "/api/tg/sources/delete":
        ch = collector.normalize_channel(str(body.get("channel") or ""))
        db = _store(app)
        try:
            handler._send(200, {"ok": db.delete_source(ch)})
        finally:
            db.close()
        return True
    if path.startswith("/api/tg/posts/"):
        parts = path.strip("/").split("/")
        # api tg posts <id> <action>
        if len(parts) != 5 or not parts[3].isdigit():
            return False
        pid, action = int(parts[3]), parts[4]
        db = _store(app)
        try:
            if action == "approve":
                ok = db.approve(pid)
                return _done(handler, ok, db, app, pid)
            if action == "reject":
                ok = db.reject(pid)
                return _done(handler, ok, db, app, pid)
            if action == "reset":
                ok = db.reset(pid)
                return _done(handler, ok, db, app, pid)
            if action == "patch":
                fields = {}
                if "caption" in body:
                    fields["caption"] = str(body.get("caption") or "")
                if "tags" in body:
                    fields["tags"] = str(body.get("tags") or "")
                ok = db.update(pid, **fields)
                return _done(handler, ok, db, app, pid)
            if action == "schedule":
                when = _parse_dt(str(body.get("scheduled_at") or ""))
                if not when:
                    handler._err(400, "排期时间格式应为 YYYY-MM-DD HH:MM")
                    return True
                ok = db.schedule(pid, when)
                return _done(handler, ok, db, app, pid)
            if action == "publish":
                r = publisher.publish_post(app.cfg, db, pid,
                                           dry_run=bool(body.get("dry_run")))
                p = db.get(pid)
                handler._send(200 if r.get("ok") else 400,
                              {**r, "post": post_json(app, p, full=True) if p else None})
                return True
            handler._err(400, "bad action")
            return True
        finally:
            db.close()
    return False


def _done(handler, ok: bool, db: TgStore, app, pid: int) -> bool:
    p = db.get(pid)
    if not ok or not p:
        handler._err(404, "帖子不存在")
        return True
    handler._send(200, {"ok": True, "post": post_json(app, p, full=True),
                        "counts": db.counts()})
    return True
