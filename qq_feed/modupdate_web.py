# -*- coding: utf-8 -*-
"""MOD 更新群发的 HTTP 路由（挂到现有 web.Handler）。"""
from __future__ import annotations

import urllib.parse

from . import modupdate_core as mc
from . import modupdate_store as store


def _state(app, date_key: str = "") -> dict:
    cfg = app.cfg
    m = mc.mcfg(cfg)
    conn = store.connect(cfg=cfg)
    try:
        batches = store.list_batches(conn, limit=30)
        if not date_key:
            date_key = batches[0]["date_key"] if batches else mc.today_key()
        batch = store.get_batch(conn, date_key)
        images = []
        if batch:
            for im in store.list_images(conn, batch["id"]):
                images.append({
                    "seq": im["seq"], "filename": im["filename"],
                    "path": im["path"], "size": im["size"],
                    "width": im["width"], "height": im["height"],
                    "url": "/media/modupdate/" + urllib.parse.quote(str(im["path"])),
                })
        deliveries = {str(d["group_id"]): d for d in store.list_deliveries(conn, date_key)}
        groups = []
        for g in store.list_groups(conn, only_in_owner=True):
            gid = str(g["group_id"])
            d = deliveries.get(gid) or {}
            groups.append({
                "id": gid, "name": g.get("name") or gid,
                "member_count": int(g.get("member_count") or 0),
                "in_owner": bool(g.get("in_owner")),
                "in_sender": bool(g.get("in_sender")),
                "selected": bool(g.get("selected")),
                "delivery": {
                    "status": d.get("status") or "",
                    "card_msg_id": d.get("card_msg_id") or "",
                    "at_msg_id": d.get("at_msg_id") or "",
                    "error": d.get("error") or "",
                    "sent_at": d.get("sent_at") or "",
                    "verify": d.get("verify") or "",
                } if d else None,
            })
        history = store.list_deliveries(conn, None, limit=100)
        selected_ids = [g["id"] for g in groups if g["selected"]]
    finally:
        conn.close()
    return {
        "ok": True,
        "today": mc.today_key(),
        "date_key": date_key,
        "batches": batches,
        "batch": {
            "date_key": date_key,
            "source_name": (batch or {}).get("source_name") or "",
            "images": images,
        } if batch else None,
        "groups": groups,
        "selected_ids": selected_ids,
        "history": history,
        "running": mc.state_snapshot(),
        "config": {
            "sender_uin": str(m["sender_uin"]),
            "owner_uin": str(m["owner_uin"]),
            "at_all_text": m["at_all_text"],
            "interval_seconds": m["interval_seconds"],
            "test_groups": m.get("test_groups") or [],
        },
    }


def route_get(handler, app, path: str, qs: dict) -> bool:
    if path == "/api/modupdate/state":
        date_key = str((qs.get("date") or [""])[0] or "")
        handler._send(200, _state(app, date_key))
        return True
    return False


def route_post(handler, app, path: str, body: dict) -> bool:
    cfg = app.cfg
    if path == "/api/modupdate/upload":
        filename = str(body.get("filename") or "")
        date_key = str(body.get("date_key") or "")
        if body.get("data_b64"):
            r = mc.save_zip_upload(cfg, filename, str(body.get("data_b64") or ""), date_key)
        else:
            r = mc.save_images_upload(cfg, body.get("images") or [], filename, date_key)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/modupdate/upload/delete":
        r = mc.delete_batch(cfg, str(body.get("date_key") or ""))
        handler._send(200, r)
        return True
    if path == "/api/modupdate/groups/refresh":
        r = mc.refresh_groups(app)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/modupdate/groups/select":
        r = mc.select_groups(cfg, body.get("group_ids") or [])
        handler._send(200, r)
        return True
    if path in ("/api/modupdate/start", "/api/modupdate/retry_at"):
        r = mc.start_broadcast(
            app, str(body.get("date_key") or ""), body.get("group_ids") or [],
            force=bool(body.get("force")), retry_at=(path.endswith("/retry_at")),
            background=True)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    return False
