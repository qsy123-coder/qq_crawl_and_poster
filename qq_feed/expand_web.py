# -*- coding: utf-8 -*-
"""频道扩展（/expand）HTTP 路由：挂在 web.Handler 上。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from . import browser as browsemod
from . import config as cfgmod
from . import expand as ex
from . import expand_store as es

log = logging.getLogger("qq_feed.expand.web")


def _rejoin_orphan_accounts(app, dbp: str) -> list[str]:
    """频道被删除后，给失去全部已加入频道的启用账号补加入一个剩余频道。

    返回补加入成功的账号列表；失败只记日志，不阻断删除响应。
    """
    joined: list[str] = []
    try:
        chans = [c for c in es.list_channels(dbp, status="joined", include_disabled=False,
                                             limit=500)
                 if not int(c.get("disabled") or 0)]
        if not chans:
            return joined
        for a in cfgmod.accounts(app.cfg):
            if not a.get("enabled"):
                continue
            uin = str(a["uin"])
            if es.joined_channels_for_account(dbp, uin):
                continue
            ch = min(chans, key=lambda c: es.channel_account_count(
                dbp, c["guild_number"]))
            ok, detail = ex.join_channel(app, a, ch)
            log.info("[expand] 删除频道后给无频道账号 %s 补加入 %s（%s）：%s",
                     uin, ch.get("name") or ch["guild_number"], ch["guild_number"], detail)
            if ok:
                es.upsert_membership(dbp, uin, ch["guild_number"], "joined")
                joined.append(uin)
    except Exception:
        log.exception("[expand] 删除频道后补加入无频道账号失败")
    return joined


def _state(app, qs: dict | None = None) -> dict:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    account = str(((qs or {}).get("account") or [""])[0] or "").strip()
    try:
        es.ensure_schema(dbp)
        ex.ensure_pool_seeded(dbp)
        ex.recover_stale_task(dbp)
    except Exception:
        pass
    exp_cfg = ex.cfg_expand(app.cfg)
    try:
        sc = ex.sched_cfg(app.cfg, dbp)
    except Exception:
        sc = {}
    default_max_posts = ex.default_account_limit(app.cfg, sc)
    try:
        status = json.loads(ex._get_setting(dbp, "expand_status", "{}") or "{}")
    except Exception:
        status = {}
    accs = []
    for a in cfgmod.accounts(app.cfg):
        uin = a["uin"]
        try:
            exp_ts = browsemod.auth_expiry(uin)
        except Exception:
            exp_ts = 0
        accs.append({
            "uin": uin,
            "name": a.get("name") or uin,
            "enabled": bool(a.get("enabled")),
            "login_ok": ex._get_setting(dbp, f"login_{uin}", "") != "0",
            "auth_hours_left": max(0, round((exp_ts - time.time()) / 3600, 1)) if exp_ts else 0,
            "joined_today": es.join_count_today(dbp, uin),
            "joined_total": es.joined_account_count(dbp, uin),
            "expand_today": es.count_expand_today(dbp, uin),
            "paused": ex._account_paused(dbp, uin),
            "paused_reason": ex._get_setting(dbp, f"expand_account_paused_reason_{uin}", ""),
            "max_join_per_day": int(exp_cfg.get("max_join_per_account_day", 3)),
            "max_posts_per_day": ex.effective_limit_for(app.cfg, dbp, uin, sc),
        })
    try:
        sch = ex.schedule_state(app, account=account or None)
    except Exception:
        log.exception("读取扩展排期状态失败")
        sch = {}
    try:
        _attach_job_thumbs(app, sch.get("scheduled"))
    except Exception:
        pass
    try:
        overview = ex.publish_overview(app)
    except Exception:
        log.exception("读取扩展发布概况失败")
        overview = {}
    by_uin = {str(x.get("uin")): x for x in (sch.get("accounts") or [])}
    inv_state = sch.get("inventory") or {}
    inv_counts = inv_state.get("per_account_counts") or {}
    for a in accs:
        s = by_uin.get(str(a["uin"])) or {}
        a["main_day"] = int(s.get("main_day") or 0)
        a["expand_published_today"] = int(s.get("expand_published_today") or 0)
        a["expand_planned_day"] = int(s.get("expand_planned_day") or 0)
        a["max_per_day"] = int(s.get("max_per_day") or a.get("max_posts_per_day") or 0)
        a["pause_until"] = float(s.get("pause_until") or 0)
        a["inventory_count"] = int(inv_counts.get(str(a["uin"])) or 0)
        a["inventory_limit"] = int(inv_state.get("per_account_day") or 0)
        a["main_quota"] = int(s.get("main_quota") or 0)
        a["main_published_today"] = int(s.get("main_published_today") or 0)
        a["main_scheduled_today"] = int(s.get("main_scheduled_today") or 0)
        a["expand_scheduled_today"] = int(s.get("expand_scheduled_today") or 0)
        a["expand_quota"] = int(s.get("expand_quota") or a.get("max_posts_per_day") or 0)
        a["expand_inventory"] = int(s.get("expand_inventory") or 0)
        a["expand_inventory_target"] = int(s.get("expand_inventory_target") or 0)
    return {
        "ok": True,
        "enabled": ex.is_enabled(app.cfg, dbp),
        "paused": ex.is_paused(dbp),
        "last_discover_at": ex._get_setting(dbp, "expand_last_discover_at", ""),
        "config": exp_cfg,
        "stats": es.stats(dbp),
        "status": status,
        "accounts": accs,
        "recent_jobs": es.list_jobs(dbp, limit=20),
        "schedule": sch,
        "overview": overview,
        "account_filter": account,
    }


def _channels(app, qs: dict) -> dict:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    es.ensure_schema(dbp)
    status = (qs.get("status") or [None])[0] or None
    account = str((qs.get("account") or [""])[0] or "").strip()
    rows = es.list_channels(dbp, status=status, include_disabled=True, limit=500)
    mems = es.list_memberships(dbp, state="joined")
    by_g: dict[str, list[dict]] = {}
    for m in mems:
        by_g.setdefault(str(m["guild_number"]), []).append({
            "account_uin": m["account_uin"],
            "state": m["state"],
            "joined_at": m["joined_at"],
            "last_attempt_at": m["last_attempt_at"],
            "error": m.get("error") or "",
        })
    for r in rows:
        r["joined_by"] = by_g.get(str(r["guild_number"]), [])
        r["disabled"] = bool(r.get("disabled"))
    if account:
        rows = [r for r in rows
                if any(str(m.get("account_uin")) == account for m in r["joined_by"])]
    return {"ok": True, "channels": rows}


def _deliveries(app, qs: dict) -> dict:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    es.ensure_schema(dbp)
    status = (qs.get("status") or [None])[0] or None
    account = str((qs.get("account") or [""])[0] or "").strip()
    jobs = es.list_jobs(dbp, status=status, limit=300)
    if account:
        jobs = [j for j in jobs if str(j.get("account_uin") or "") == account]
    _attach_job_thumbs(app, jobs)
    return {"ok": True, "jobs": jobs}


def _media_url(app, p: str) -> str:
    if not p:
        return ""
    try:
        root = Path(app.cfg["storage"]["media_dir"]).resolve()
        rel = Path(p).resolve().relative_to(root)
        return "/media/" + str(rel).replace("\\", "/")
    except Exception:
        return ""




def _url_to_media_path(app, url: str) -> str:
    """把 /media/<rel> 还原成 media_dir 下的绝对路径，防止越界。"""
    s = str(url or "").strip()
    if not s.startswith("/media/"):
        return ""
    try:
        root = Path(app.cfg["storage"]["media_dir"]).resolve()
        rel = urllib.parse.unquote(s[len("/media/"):].split("?")[0])
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            return ""
        return str(p)
    except Exception:
        return ""

def _attach_job_thumbs(app, jobs) -> None:
    """把扩展任务里的本地图片路径转成 /media URL（thumb_url / media_urls）。"""
    for j in (jobs or []):
        try:
            ex.attach_job_media(j)
        except Exception:
            pass
        paths = j.pop("media_paths", []) or []
        urls = []
        for p in paths:
            u = _media_url(app, p)
            if u:
                urls.append(u)
        j["media_urls"] = urls
        tp = j.pop("thumb_path", "")
        j["thumb_url"] = _media_url(app, tp) if tp else (urls[0] if urls else "")
        j.pop("post_media", None)

def _pool(app, qs: dict) -> dict:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    ex.ensure_pool_seeded(dbp)
    q = (qs.get("q") or [""])[0] or ""
    account = str((qs.get("account") or [""])[0] or "").strip()
    hidden = ("scheduled", "publishing", "published", "deleting", "deleted", "rejected")
    consumed: set[int] = set()
    try:
        import sqlite3
        conn = sqlite3.connect(dbp, timeout=15)
        try:
            consumed = {int(r[0]) for r in conn.execute(
                "SELECT DISTINCT post_id FROM expand_jobs WHERE status IN "
                "('scheduled','publishing','published')").fetchall()}
        finally:
            conn.close()
    except Exception:
        pass
    items = [it for it in ex.pool_list(dbp, q=q.strip())
             if str(it.get("status") or "") not in hidden
             and int(it.get("id") or 0) not in consumed]
    if account:
        my_jobs = [j for j in es.list_jobs(dbp, limit=3000)
                   if str(j.get("account_uin") or "") == account]
        pids = {int(j.get("post_id") or 0) for j in my_jobs}
        items = [it for it in items if int(it.get("id") or 0) in pids]
    for it in items:
        it["thumb_url"] = _media_url(app, it.pop("thumb_path", ""))
    return {"ok": True, "posts": items, "count": len(items),
            "total": len(items)}


def _account_detail(app, qs: dict) -> dict:
    """某个账号的完整发布信息（参考发布台账号视角）。"""
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    es.ensure_schema(dbp)
    uin = str((qs.get("uin") or [""])[0] or "").strip()
    acc = next((a for a in cfgmod.accounts(app.cfg) if str(a["uin"]) == uin), None)
    if not acc:
        return {"ok": False, "error": f"未知账号 {uin}"}
    from . import accounts as accmod
    from . import opday
    from .store import Store
    store = Store(dbp)
    try:
        win = opday.win_strings(app.cfg)
        today = accmod.today(app.cfg)
        quota_today = int(accmod.day_quotas(app.cfg, store, today).get(uin, 0))
        main_published = int(store.count_today(today, uin, window=win))
        main_day = int(store.count_day(today, uin, window=win))
        exp_published = int(es.count_expand_today(dbp, uin, today))
        exp_day = int(es.count_expand_day(dbp, uin, today, *win))
        last_main = store.last_published_at(uin) or ""
        last_exp = es.last_expand_published_at(dbp, uin) or ""
        last_any = max([x for x in (last_main, last_exp) if x] or [""])
        next_main = store.conn.execute(
            "SELECT MIN(scheduled_at) m FROM posts WHERE account_uin=? AND "
            "status='scheduled' AND scheduled_at>=?", (uin, es.now_str())).fetchone()["m"]
        main_rows = store.conn.execute(
            "SELECT id,status,title,text,scheduled_at,published_at,target_feed_id,last_error,"
            "violation,violation_reason,violation_at,violation_source "
            "FROM posts WHERE account_uin=? AND status IN "
            "('scheduled','publishing','published','failed','deleted') "
            "ORDER BY CASE WHEN status='scheduled' THEN 0 ELSE 1 END, "
            "COALESCE(scheduled_at,published_at) DESC, id DESC LIMIT 120",
            (uin,)).fetchall()
        main_posts = []
        for r in main_rows:
            d = dict(r)
            txt = str(d.get("text") or d.get("title") or "").replace("\n", " ").strip()
            main_posts.append({
                "id": d["id"], "status": d["status"],
                "excerpt": txt[:70] or "(无正文)",
                "scheduled_at": d.get("scheduled_at") or "",
                "published_at": d.get("published_at") or "",
                "target_feed_id": d.get("target_feed_id") or "",
                "last_error": d.get("last_error") or "",
                "violation": bool(d.get("violation") or 0),
                "violation_reason": d.get("violation_reason") or "",
                "violation_at": d.get("violation_at") or "",
                "violation_source": d.get("violation_source") or "",
            })
    finally:
        store.close()

    all_jobs = es.list_jobs(dbp, limit=1000)
    my_jobs = [j for j in all_jobs if str(j.get("account_uin") or "") == uin]
    _attach_job_thumbs(app, my_jobs)
    scheduled = sorted(
        [j for j in my_jobs if j.get("status") == "scheduled"],
        key=lambda j: (str(j.get("scheduled_at") or ""), int(j.get("id") or 0)))
    next_exp = next((j.get("scheduled_at") for j in scheduled
                     if str(j.get("scheduled_at") or "") >= es.now_str()), "")

    sc = ex.sched_cfg(app.cfg, dbp)
    cooldown_days = max(0, int(ex.cfg_expand(app.cfg).get("channel_republish_days", 7)))
    chans = []
    for c in es.joined_channels_for_account(dbp, uin):
        gn = str(c["guild_number"])
        last = es.channel_last_delivery(dbp, gn)
        cool_until = ""
        if last and cooldown_days:
            try:
                dt = ex._parse_local(last)
                if dt:
                    cool_until = (dt + timedelta(days=cooldown_days)).strftime(
                        "%Y-%m-%d %H:%M:%S")
            except Exception:
                cool_until = ""
        ch_jobs = [j for j in my_jobs if str(j.get("guild_number")) == gn]
        chans.append({
            "guild_number": gn, "name": c.get("name") or gn,
            "icon": c.get("icon") or "",
            "status": c.get("status") or "", "member_count": c.get("member_count") or 0,
            "last_delivery": last, "cooldown_until": cool_until,
            "published_count": len([j for j in ch_jobs if j.get("status") == "published"]),
            "jobs_count": len(ch_jobs),
        })

    sch_state = ex.schedule_state(app)
    sch_acc = next((x for x in (sch_state.get("accounts") or [])
                    if str(x.get("uin")) == uin), {})
    risk = [r for r in (sch_state.get("risk_log") or [])
            if str(r.get("uin") or "") == uin]
    pause_reason = ex._get_setting(dbp, f"expand_account_paused_reason_{uin}", "")
    return {
        "ok": True,
        "account": {
            "uin": uin,
            "name": acc.get("name") or uin,
            "enabled": bool(acc.get("enabled")),
            "login_ok": ex._get_setting(dbp, f"login_{uin}", "") != "0",
            "auth_hours_left": (max(0, round((browsemod.auth_expiry(uin) - time.time()) / 3600, 1))
                                if browsemod.auth_expiry(uin) else 0),
            "max_per_day": int(acc.get("max_per_day") or 0),
            "gap_minutes": int(acc.get("gap_minutes") or 0),
            "proxy": acc.get("proxy") or "",
            "paused": ex._account_paused(dbp, uin),
            "pause_until": ex._account_pause_until(dbp, uin),
            "paused_reason": pause_reason,
            "joined_today": es.join_count_today(dbp, uin),
            "joined_total": es.joined_account_count(dbp, uin),
            "max_join_per_day": int(ex.cfg_expand(app.cfg).get("max_join_per_account_day", 3)),
            "max_posts_per_day": ex.effective_limit_for(app.cfg, dbp, uin, sc),
        },
        "summary": {
            "today": today,
            "quota_today": quota_today,
            "main_published": main_published,
            "main_day": main_day,
            "expand_published": exp_published,
            "expand_day": exp_day,
            "main_plus_expand": main_day + exp_day,
            "hard_cap": int(acc.get("max_per_day") or 0),
            "last_main": last_main,
            "last_expand": last_exp,
            "last_any": last_any,
            "next_main": next_main or "",
            "next_expand": next_exp or "",
            "main_planned_count": len([p for p in main_posts if p["status"] == "scheduled"]),
            "expand_scheduled_count": len(scheduled),
            "expand_jobs_count": len(my_jobs),
            "expand_quota": int(sch_acc.get("expand_quota") or 0),
            "expand_inventory": int(sch_acc.get("expand_inventory") or 0),
            "expand_inventory_target": int(sch_acc.get("expand_inventory_target") or 0),
        },
        "main_posts": main_posts,
        "expand_jobs": my_jobs,
        "expand_scheduled": scheduled,
        "channels": chans,
        "risk_log": risk,
        "schedule": sch_acc,
    }


def _pool_candidates(app, qs: dict) -> dict:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    ex.ensure_pool_seeded(dbp)
    q = (qs.get("q") or [""])[0] or ""
    items = ex.pool_candidates(dbp, q=q.strip())
    for it in items:
        it["thumb_url"] = _media_url(app, it.pop("thumb_path", ""))
    return {"ok": True, "posts": items, "count": len(items)}


def route_get(handler, app, path: str, qs: dict) -> bool:
    if path == "/api/expand/state":
        handler._send(200, _state(app, qs))
        return True
    if path == "/api/expand/channels":
        handler._send(200, _channels(app, qs))
        return True
    if path == "/api/expand/deliveries":
        handler._send(200, _deliveries(app, qs))
        return True
    if path in ("/api/expand/pool", "/api/pool"):
        handler._send(200, _pool(app, qs))
        return True
    if path in ("/api/expand/account_detail", "/api/expand/account"):
        handler._send(200, _account_detail(app, qs))
        return True
    if path in ("/api/expand/pool/candidates", "/api/pool/candidates"):
        handler._send(200, _pool_candidates(app, qs))
        return True
    return False


def _start_bg(fn, app, *args):
    t = threading.Thread(target=fn, args=(app, *args), daemon=True)
    t.start()
    return t


def route_post(handler, app, path: str, body: dict) -> bool:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    try:
        es.ensure_schema(dbp)
    except Exception:
        pass
    if path in ("/api/expand/pool/add", "/api/pool/add"):
        raw = body.get("post_ids")
        if not isinstance(raw, list):
            raw = [body.get("post_id")] if body.get("post_id") is not None else []
        ids = []
        for x in raw:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                continue
        if not ids:
            handler._err(400, "缺少 post_id / post_ids")
            return True
        n = es.pool_add(dbp, ids, added_by=str(body.get("added_by") or "manual"))
        try:
            import sqlite3
            conn = sqlite3.connect(dbp, timeout=15)
            try:
                now = es.now_str()
                for pid in ids:
                    conn.execute(
                        "UPDATE posts SET status='approved', reviewed_at=? , "
                        "rejected_at=NULL, scheduled_at=NULL, pinned=0, last_error=NULL "
                        "WHERE id=? AND status IN ('pending','rejected','failed')",
                        (now, pid))
                conn.commit()
            finally:
                conn.close()
        except Exception:
            log.exception("标记已通过时更新帖子状态失败")
        handler._send(200, {"ok": True, "added": n, "pool": es.pool_count(dbp)})
        return True
    if path in ("/api/expand/pool/remove", "/api/pool/remove"):
        try:
            pid = int(body.get("post_id"))
        except (TypeError, ValueError):
            handler._err(400, "缺少 post_id")
            return True
        n = es.pool_remove(dbp, pid)
        try:
            import sqlite3
            conn = sqlite3.connect(dbp, timeout=15)
            try:
                conn.execute(
                    "UPDATE posts SET status='pending' WHERE id=? AND status='approved'",
                    (pid,))
                conn.commit()
            finally:
                conn.close()
        except Exception:
            log.exception("取消通过时恢复待审状态失败")
        handler._send(200, {"ok": True, "removed": n, "pool": es.pool_count(dbp)})
        return True
    if path == "/api/expand/traffic/save":
        text = str(body.get("text") or "").strip()[:300]
        ex._set_setting(dbp, "expand_traffic_text", text)
        handler._send(200, {"ok": True, "text": text,
                            "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/traffic/apply":
        if "text" in body:
            new_text = str(body.get("text") or "").strip()[:300]
            # 输入框为空时不覆盖已保存的预设（避免把预设清空）
            if new_text:
                ex._set_setting(dbp, "expand_traffic_text", new_text)
        text = ex.get_traffic_text(app.cfg, dbp)
        if not text:
            # DB 预设被「一键去除」清空时，一键应用回退到 config 默认预设
            text = str(ex.cfg_expand(app.cfg).get("traffic_text") or "").strip()[:300]
            if text:
                ex._set_setting(dbp, "expand_traffic_text", text)
        if not text:
            handler._err(400, "预设文案为空：请先输入预设文案再点「一键应用」")
            return True
        import sqlite3
        conn = sqlite3.connect(dbp, timeout=15)
        try:
            cur = conn.execute(
                "UPDATE expand_jobs SET extra_text=?, updated_at=? "
                "WHERE status='scheduled'", (text, es.now_str()))
            conn.commit()
            updated = cur.rowcount
        finally:
            conn.close()
        log.info("[expand] 预设引流文案应用到 %s 条待发扩展帖子：%s",
                 updated, text[:80])
        handler._send(200, {"ok": True, "text": text, "updated": updated,
                            "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/traffic/remove":
        ex._set_setting(dbp, "expand_traffic_text", "")
        import sqlite3
        conn = sqlite3.connect(dbp, timeout=15)
        try:
            cur = conn.execute(
                "UPDATE expand_jobs SET extra_text='', updated_at=? "
                "WHERE status='scheduled'", (es.now_str(),))
            conn.commit()
            removed = cur.rowcount
        finally:
            conn.close()
        log.info("[expand] 去除预设引流文案：%s 条待发扩展帖子", removed)
        handler._send(200, {"ok": True, "text": "", "removed": removed,
                            "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/control":
        enabled = bool(body.get("enabled"))
        ex._set_setting(dbp, "expand_enabled", "1" if enabled else "0")
        if "paused" in body:
            ex._set_setting(dbp, "expand_paused", "1" if body.get("paused") else "0")
        handler._send(200, _state(app))
        return True
    if path == "/api/expand/task/pause":
        paused = bool(body.get("paused"))
        if paused and not ex._RUN_LOCK.locked():
            handler._err(409, "当前没有正在运行的发现/加入任务")
            return True
        ex.set_task_paused(paused, dbp)
        st = ex._read_task_status(dbp)
        handler._send(200, {"ok": True, "paused": ex.is_task_paused(), "status": st})
        return True
    if path == "/api/expand/discover":
        if ex._RUN_LOCK.locked():
            handler._err(409, "已有发现/加入任务在运行")
            return True
        kws = body.get("keywords")
        if isinstance(kws, str):
            kws = [x.strip() for x in kws.replace("，", ",").split(",") if x.strip()]
        elif not isinstance(kws, list) or not kws:
            kws = None
        _start_bg(ex.run_discover_and_join, app, kws)
        handler._send(200, {"ok": True, "started": True})
        return True
    if path == "/api/expand/join":
        if ex._RUN_LOCK.locked():
            handler._err(409, "已有发现/加入任务在运行")
            return True
        _start_bg(ex.run_auto_join, app)
        handler._send(200, {"ok": True, "started": True})
        return True
    if path == "/api/expand/run":
        def _run():
            ex._set_setting(dbp, "expand_status", json.dumps({
                "running": True, "phase": "publish_manual", "started_at": es.now_str()},
                ensure_ascii=False))
            r = ex.tick_publish(app, manual=True)
            ex._set_setting(dbp, "expand_status", json.dumps({
                "running": False, "phase": "publish_manual_done", "last": r,
                "finished_at": es.now_str()}, ensure_ascii=False))
        _start_bg(_run, app)
        handler._send(200, {"ok": True, "started": True})
        return True
    if path.startswith("/api/expand/schedule/job/") and path.endswith("/publish_now"):
        raw_id = path[len("/api/expand/schedule/job/"):-len("/publish_now")].strip("/")
        if not raw_id.isdigit():
            handler._err(400, "bad job id")
            return True
        r = ex.start_publish_now(app, int(raw_id))
        if not r.get("ok"):
            handler._err(409, r.get("error") or "立即发布失败")
            return True
        handler._send(200, r)
        return True
    if path.startswith("/api/expand/schedule/job/") and path.endswith("/reschedule"):
        raw_id = path[len("/api/expand/schedule/job/"):-len("/reschedule")].strip("/")
        if not raw_id.isdigit():
            handler._err(400, "bad job id")
            return True
        r = ex.reschedule_published_job(app, int(raw_id),
                                        body.get("scheduled_at") if isinstance(body, dict) else None)
        if not r.get("ok"):
            handler._err(400, r.get("error") or "重新排期失败")
            return True
        handler._send(200, r)
        return True
    if path.startswith("/api/expand/schedule/job/") and path.endswith("/update"):
        raw_id = path[len("/api/expand/schedule/job/"):-len("/update")].strip("/")
        if not raw_id.isdigit():
            handler._err(400, "bad job id")
            return True
        jid = int(raw_id)
        job = es.get_job(dbp, jid)
        if not job:
            handler._err(404, "排期任务不存在")
            return True
        if str(job.get("status") or "") != "scheduled":
            handler._err(409, "只有待发布的排期可以编辑")
            return True
        patch = {}
        if "scheduled_at" in body:
            raw_at = str(body.get("scheduled_at") or "").strip().replace("T", " ")
            if len(raw_at) == 16:
                raw_at += ":00"
            try:
                dt = datetime.strptime(raw_at[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                handler._err(400, "排期时间格式不对")
                return True
            if dt < datetime.now() - timedelta(minutes=1):
                handler._err(400, "排期时间不能早于当前时间")
                return True
            patch["scheduled_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
        if "account_uin" in body:
            uin = str(body.get("account_uin") or "").strip()
            acc = next((a for a in cfgmod.accounts(app.cfg) if str(a["uin"]) == uin), None)
            if not acc or not acc.get("enabled"):
                handler._err(400, f"账号不可用：{uin}")
                return True
            if not es.list_memberships(dbp, account_uin=uin,
                                       guild_number=job["guild_number"], state="joined"):
                handler._err(400, "该账号未加入此频道，不能选择")
                return True
            patch["account_uin"] = uin
        job_patch = {}
        if "extra_text" in body:
            # 单卡预设引流文案：普通文本为自定义；"__none__" 表示本卡显式不追加
            job_patch["extra_text"] = str(body.get("extra_text") or "").strip()[:300]
        post_patch = {}
        if "text" in body:
            post_patch["text"] = str(body.get("text") or "").strip()[:1000]
        if "media_urls" in body:
            urls = body.get("media_urls")
            if not isinstance(urls, list):
                handler._err(400, "media_urls 必须是数组")
                return True
            paths = []
            for u in urls:
                p = _url_to_media_path(app, u)
                if not p:
                    handler._err(400, f"图片不存在或路径非法：{u}")
                    return True
                paths.append(p)
            if not paths:
                handler._err(400, "至少保留 1 张图片")
                return True
            post_patch["local_media"] = json.dumps(paths, ensure_ascii=False)
        if post_patch:
            import sqlite3
            conn = sqlite3.connect(dbp, timeout=15)
            try:
                sets = ",".join(f"{k}=?" for k in post_patch)
                conn.execute(f"UPDATE posts SET {sets} WHERE id=?",
                             list(post_patch.values()) + [int(job["post_id"])])
                conn.commit()
            finally:
                conn.close()
        if patch:
            # 只有改时间/账号才钉住排期；仅改本卡文案不固定时间
            if "scheduled_at" in patch or "account_uin" in patch:
                patch["pinned"] = 1
            es.update_job(dbp, jid, **patch)
        if job_patch:
            es.update_job(dbp, jid, **job_patch)
        log.info("[expand] 编辑排期 job=%s：%s", jid,
                 list(patch.keys()) + list(post_patch.keys()) + list(job_patch.keys()))
        handler._send(200, {"ok": True, "job": es.get_job(dbp, jid),
                            "schedule": ex.schedule_state(
                                app, account=str(body.get("account_filter") or "") or None)})
        return True
    if path == "/api/expand/schedule/account_limits":
        limits = body.get("limits")
        if not isinstance(limits, dict):
            limits = {}
            uin = str(body.get("uin") or "").strip()
            if uin and body.get("max_per_day") not in (None, ""):
                limits = {uin: body.get("max_per_day")}
        if not limits:
            handler._err(400, "缺少账号额度")
            return True
        changed = ex.set_account_limits(app.cfg, dbp, limits)
        if not changed:
            handler._err(400, "没有可保存的账号额度")
            return True
        log.info("[expand] 保存账号每日扩展上限：%s", changed)
        handler._send(200, {"ok": True, "changed": changed,
                            "limits": ex.account_limits(app.cfg, dbp),
                            "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/schedule/save":
        patch = {}
        ints = {
            "gap_minutes": (15, 1440), "jitter_minutes": (0, 180),
            "max_per_account_day": (1, 50), "max_total_per_day": (1, 100),
            "inventory_days": (1, 30), "inventory_per_account": (1, 20),
            "lookahead_days": (1, 60), "main_guard_minutes": (0, 360),
            "risk_pause_hours": (1, 72), "stale_grace_minutes": (1, 120),
            "min_lead_minutes": (1, 30),
        }
        for k, (lo, hi) in ints.items():
            if k in body and body.get(k) not in (None, ""):
                try:
                    patch[k] = max(lo, min(hi, int(float(body.get(k)))))
                except (TypeError, ValueError):
                    pass
        if "enabled" in body:
            patch["enabled"] = bool(body.get("enabled"))
        if "respect_account_cap" in body:
            patch["respect_account_cap"] = bool(body.get("respect_account_cap"))
        if "window" in body:
            w = body.get("window")
            if isinstance(w, str):
                parts = re.split(r"[,，\-\s]+", w.strip())
                w = [x for x in parts if x]
            if isinstance(w, list) and len(w) >= 2:
                def _ok_hm(x):
                    return bool(re.match(r"^\d{1,2}:\d{2}$", str(x).strip()))
                if _ok_hm(w[0]) and _ok_hm(w[1]):
                    patch["window"] = [str(w[0]).strip(), str(w[1]).strip()]
        if "retry_delays_minutes" in body:
            v = body.get("retry_delays_minutes")
            if isinstance(v, str):
                v = [x for x in re.split(r"[,，\s]+", v.strip()) if x]
            if isinstance(v, list) and v:
                try:
                    patch["retry_delays_minutes"] = [max(1, min(1440, int(x))) for x in v][:6]
                except (TypeError, ValueError):
                    pass
        ex.save_sched_cfg(dbp, patch)
        handler._send(200, {"ok": True, "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/schedule/plan":
        r = ex.plan_schedule(app)
        handler._send(200, {"ok": True, "result": r, "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/schedule/clear":
        n = es.clear_scheduled_jobs(dbp)
        log.info("[expand] 清空未发排期 %s 条", n)
        handler._send(200, {"ok": True, "cleared": n, "schedule": ex.schedule_state(app)})
        return True
    if path == "/api/expand/channels":
        raw = str(body.get("guild_number") or body.get("url") or "").strip()
        m = re.search(r"/g/([A-Za-z0-9_\-]+)", raw)
        gn = (m.group(1) if m else raw).strip()
        if not gn or len(gn) > 64:
            handler._err(400, "频道号格式不对（填频道号或 https://pd.qq.com/g/<频道号>）")
            return True
        old = es.get_channel(dbp, gn)
        if old and old.get("status") == "joined":
            handler._err(409, "该频道已加入")
            return True
        es.undelete_channel(dbp, gn)
        es.upsert_channel(dbp, {
            "guild_number": gn, "guild_id": str(body.get("guild_id") or ""),
            "name": str(body.get("name") or gn),
            "share_url": f"https://pd.qq.com/g/{gn}",
            "member_count": int(body.get("member_count") or 0),
            "daily_messages": int(body.get("daily_messages") or 0),
            "recent_posts_7d": int(body.get("recent_posts_7d") or 0),
            "score": 100, "score_reason": "手动添加",
            "source_keyword": "manual", "status": "candidate",
        })
        handler._send(200, {"ok": True, "guild_number": gn})
        return True
    if path.startswith("/api/expand/channels/") and path.endswith("/delete"):
        gn = path[len("/api/expand/channels/"):-len("/delete")].strip("/")
        if not gn:
            handler._err(400, "缺少频道号")
            return True
        ch = es.get_channel(dbp, gn)
        if not ch:
            handler._err(404, "频道不存在")
            return True
        res = es.delete_channel(dbp, gn)
        log.info("[expand] 彻底删除频道 %s（%s）：channels=%s memberships=%s jobs=%s",
                 ch.get("name") or gn, gn, res["channels"], res["memberships"],
                 res["jobs"])
        # 若某账号因此失去最后一个已加入频道，自动补加入一个剩余频道并重排库存，
        # 避免该账号在「一键排期」里直接消失/分不到已通过帖子。
        orphans = []
        try:
            for a in cfgmod.accounts(app.cfg):
                if a.get("enabled") and not es.joined_channels_for_account(dbp, str(a["uin"])):
                    orphans.append(str(a["uin"]))
        except Exception:
            orphans = []
        rejoined = _rejoin_orphan_accounts(app, dbp) if orphans else []
        if rejoined:
            try:
                ex.plan_schedule(app)
            except Exception:
                log.warning("[expand] 删除频道补加入后重排失败", exc_info=True)
        handler._send(200, {"ok": True, **res, "orphans": orphans,
                            "rejoined": rejoined})
        return True
    if path.startswith("/api/expand/channels/") and path.endswith("/toggle"):
        gn = path[len("/api/expand/channels/"):-len("/toggle")].strip("/")
        ch = es.get_channel(dbp, gn)
        if not ch:
            handler._err(404, "频道不存在")
            return True
        disabled = bool(body.get("disabled"))
        es.update_channel(dbp, gn, disabled=1 if disabled else 0,
                          status=("blocked" if disabled else
                                  ("joined" if es.channel_account_count(dbp, gn) > 0 else ch.get("status") or "candidate")))
        handler._send(200, {"ok": True, "channel": es.get_channel(dbp, gn)})
        return True
    if path == "/api/expand/account/resume":
        uin = str(body.get("uin") or "").strip()
        if uin:
            ex._set_setting(dbp, f"expand_account_paused_{uin}", "0")
        handler._send(200, {"ok": True})
        return True
    return False
