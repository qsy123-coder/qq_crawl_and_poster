# -*- coding: utf-8 -*-
"""推特（X）运营页 HTTP 路由（挂到现有 web.Handler）。"""
from __future__ import annotations

from . import x_core as xc
from . import x_store as store


def _state(app) -> dict:
    cfg = app.cfg
    try:
        xc.import_local_profiles(cfg)
    except Exception:
        pass
    conn = store.connect(cfg=cfg)
    try:
        accounts = store.list_accounts(conn)
        logs = store.list_warmup_logs(conn, None, 200)
        tweets = store.list_tweets(conn, 300)
    finally:
        conn.close()
    logs_by_acc: dict[int, list[dict]] = {}
    for lg in logs:
        logs_by_acc.setdefault(int(lg["account_id"]), []).append(lg)
    tw_by_acc: dict[int, dict] = {}
    for tw in tweets:
        st = str(tw.get("status") or "draft")
        d = tw_by_acc.setdefault(int(tw.get("account_id") or 0),
                                 {"draft": 0, "queued": 0, "published": 0, "failed": 0})
        d[st] = d.get(st, 0) + 1
    today = store.today_str()
    acc_out = []
    for a in accounts:
        aid = int(a["id"])
        stage = int(a.get("warmup_stage") or 1)
        sinfo = xc.STAGES.get(stage) or xc.STAGES[1]
        acc_logs = logs_by_acc.get(aid, [])
        today_logs = [x for x in acc_logs if str(x.get("date") or "") == today]
        acc_out.append({
            **a,
            "stage_name": sinfo["name"], "stage_desc": sinfo["desc"],
            "stage_actions": [{"key": k, "label": v} for k, v in sinfo["actions"]],
            "status_label": xc.STATUS_LABELS.get(str(a.get("status") or ""), a.get("status") or ""),
            "logs": acc_logs[:50],
            "today_logged": len(today_logs),
            "tweet_counts": tw_by_acc.get(aid, {"draft": 0, "queued": 0, "published": 0, "failed": 0}),
        })
    acc_by_id = {int(a["id"]): a for a in acc_out}
    tw_out = []
    for tw in tweets:
        aid = int(tw.get("account_id") or 0)
        t = dict(tw)
        t["account_handle"] = (acc_by_id.get(aid) or {}).get("handle") or ""
        tw_out.append(t)
    accounts_count = len(accounts)
    strip = {
        "accounts": accounts_count,
        "warming": sum(1 for a in accounts if a.get("status") == "warming"),
        "active": sum(1 for a in accounts if a.get("status") == "active"),
        "limited": sum(1 for a in accounts if a.get("status") == "limited"),
        "need_login": sum(1 for a in accounts if a.get("status") == "need_login"),
        "drafts": sum(1 for t in tweets if t.get("status") == "draft"),
        "queued": sum(1 for t in tweets if t.get("status") == "queued"),
        "published_today": sum(1 for t in tweets if t.get("status") == "published"
                               and str(t.get("published_at") or "").startswith(today)),
        "last_ip": next((a.get("last_check_ip") for a in accounts if a.get("last_check_ip")), ""),
    }
    return {
        "ok": True,
        "today": today,
        "accounts": acc_out,
        "tweets": tw_out,
        "logs": logs,
        "actions": [{"key": k, "label": v} for k, v in xc.ACTION_LABELS.items()],
        "stages": {str(k): v for k, v in xc.STAGES.items()},
        "statuses": xc.STATUS_LABELS,
        "strip": strip,
        "config": {
            "chrome_path": xc.xcfg(cfg).get("chrome_path"),
            "ssh_host": xc.xcfg(cfg).get("ssh_host"),
            "default_proxy": xc.xcfg(cfg).get("default_proxy"),
            "home_url": xc.xcfg(cfg).get("home_url"),
        },
    }


def route_get(handler, app, path: str, qs: dict) -> bool:
    if path == "/api/x/state":
        handler._send(200, _state(app))
        return True
    return False


def route_post(handler, app, path: str, body: dict) -> bool:
    cfg = app.cfg
    if path == "/api/x/import":
        r = xc.import_local_profiles(cfg)
        handler._send(200, {"ok": True, "imported": r, "count": len(r)})
        return True
    if path == "/api/x/accounts/add":
        r = xc.add_account(cfg, body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/accounts/update":
        r = xc.update_account(cfg, int(body.get("id") or 0), body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/accounts/delete":
        r = xc.delete_account(cfg, int(body.get("id") or 0))
        handler._send(200, r)
        return True
    if path == "/api/x/accounts/check":
        r = xc.check_account(cfg, int(body.get("id") or 0))
        handler._send(200, r)
        return True
    if path == "/api/x/accounts/open":
        r = xc.open_account_window(cfg, int(body.get("id") or 0), str(body.get("url") or ""))
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/accounts/tunnel":
        conn = store.connect(cfg=cfg)
        try:
            acc = store.get_account(conn, int(body.get("id") or 0))
        finally:
            conn.close()
        if not acc:
            handler._send(400, {"ok": False, "error": "账号不存在"})
            return True
        r = xc.ensure_proxy_tunnel(cfg, str(acc.get("proxy_server") or ""))
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/warmup/log":
        r = xc.warmup_log(cfg, body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/warmup/stage":
        r = xc.warmup_stage(cfg, body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/warmup/log/delete":
        r = xc.delete_log(cfg, int(body.get("id") or 0))
        handler._send(200, r)
        return True
    if path == "/api/x/tweets/save":
        r = xc.save_tweet(cfg, body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/tweets/status":
        r = xc.tweet_status(cfg, body)
        handler._send(200 if r.get("ok") else 400, r)
        return True
    if path == "/api/x/tweets/delete":
        r = xc.delete_tweet(cfg, int(body.get("id") or 0))
        handler._send(200, r)
        return True
    return False
