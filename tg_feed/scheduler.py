# -*- coding: utf-8 -*-
"""TG 定时发布线程：每 30s 检查到期排期并按每日上限发布。"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

from . import collector_tg as collector
from . import config as tgcfg
from . import publisher_tg as publisher
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.scheduler")


def _parse_dt(s: str) -> datetime | None:
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def auto_schedule_pending(store: TgStore, cfg: dict, now: str | None = None,
                          statuses: tuple = ("pending",), limit: int | None = None,
                          gap_minutes: int | None = None) -> dict:
    """把待审/已通过帖子按间隔自动排期，受 publish.max_per_day 和 auto_gap_minutes 约束。"""
    tg = tgcfg.tg_cfg(cfg)
    pub = tg.get("publish") or {}
    gap = int(gap_minutes if gap_minutes is not None else pub.get("auto_gap_minutes", 5) or 0)
    max_day = int(pub.get("max_per_day", 40) or 0)
    now_s = now or now_str()
    now_dt = _parse_dt(now_s) or datetime.now()
    today = now_dt.strftime("%Y-%m-%d")
    done = published_today(store, today)
    sched_today = int(store.conn.execute(
        "SELECT COUNT(*) c FROM tg_posts WHERE status='scheduled' AND substr(scheduled_at,1,10)=?",
        (today,)).fetchone()["c"] or 0)
    remain = (max_day - done - sched_today) if max_day else 999
    if remain <= 0:
        return {"ok": True, "scheduled": 0, "skipped": "daily_limit", "published_today": done}
    want = min(remain, int(limit if limit is not None else remain))
    cands = store.pending_rows(want, statuses=statuses)
    if not cands:
        return {"ok": True, "scheduled": 0}
    last_row = store.conn.execute(
        "SELECT MAX(scheduled_at) m FROM tg_posts WHERE status='scheduled'"
    ).fetchone()
    base = now_dt + timedelta(minutes=1)
    last_dt = _parse_dt(last_row["m"]) if last_row and last_row["m"] else None
    if last_dt and last_dt >= now_dt:
        base = max(base, last_dt + timedelta(minutes=gap))
    ids = []
    for i, p in enumerate(cands):
        when = (base + timedelta(minutes=i * gap)).strftime("%Y-%m-%d %H:%M:%S")
        if store.schedule(p["id"], when):
            ids.append(p["id"])
    return {"ok": True, "scheduled": len(ids), "ids": ids}


def in_window(now_s: str, window) -> bool:
    """发布窗口；window=[start,end]（HH:MM），空/缺省=不限制；支持跨零点。"""
    if not window or not isinstance(window, (list, tuple)) or len(window) < 2:
        return True
    try:
        t = str(now_s)[11:16]
        start, end = str(window[0])[:5], str(window[1])[:5]
        if start <= end:
            return start <= t < end
        return t >= start or t < end
    except Exception:
        return True


def published_today(store: TgStore, day: str | None = None) -> int:
    day = day or datetime.now().strftime("%Y-%m-%d")
    r = store.conn.execute(
        "SELECT COUNT(*) c FROM tg_posts WHERE status='published' "
        "AND substr(published_at,1,10)=?", (day,)).fetchone()
    return int(r["c"] or 0)


def tick(app, now: str | None = None, sender=None) -> dict:
    tg = tgcfg.tg_cfg(app.cfg)
    if not tg.get("enabled", True):
        return {"ok": False, "skipped": "disabled"}
    ch = tg.get("channel") or {}
    if not (str(ch.get("id") or "").strip() or str(ch.get("username") or "").strip()):
        return {"ok": False, "skipped": "no_channel"}
    if not str(ch.get("bot_token") or "").strip():
        return {"ok": False, "skipped": "no_token"}
    pub = tg.get("publish") or {}
    now_s = now or now_str()
    if not in_window(now_s, pub.get("window")):
        return {"ok": True, "skipped": "outside_window", "count": 0,
                "window": pub.get("window")}
    max_day = int(pub.get("max_per_day", 40) or 0)
    max_run = max(1, int(pub.get("max_per_run", 5) or 5))
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        if store.get_setting("schedule_paused", "0") == "1":
            return {"ok": True, "skipped": "paused", "count": 0, "auto_scheduled": 0,
                    "published_today": published_today(store, (now or now_str())[:10]),
                    "max_per_day": max_day}
        auto_sched = 0
        if pub.get("auto_approve", False):
            ar = auto_schedule_pending(store, app.cfg, now=now or now_str(),
                                       statuses=("pending",))
            auto_sched = int(ar.get("scheduled") or 0)
            if auto_sched:
                log.info("TG 自动排期 %s 条待审帖", auto_sched)
        today_done = published_today(store, (now or now_str())[:10])
        if max_day and today_done >= max_day:
            return {"ok": True, "skipped": "daily_limit", "count": 0,
                    "auto_scheduled": auto_sched,
                    "published_today": today_done, "max_per_day": max_day}
        remain = (max_day - today_done) if max_day else max_run
        limit = min(remain, max_run)
        if not store.due(now or now_str(), limit):
            return {"ok": True, "skipped": "none_due", "count": 0,
                    "auto_scheduled": auto_sched,
                    "published_today": today_done, "max_per_day": max_day}
        r = publisher.publish_due(app.cfg, store, limit=limit, dry_run=False,
                                  sender=sender, now=now)
        ok_n = sum(1 for x in r.get("results", []) if x.get("ok"))
        r["published_today"] = today_done + ok_n
        r["max_per_day"] = max_day
        r["auto_scheduled"] = auto_sched
        return r
    finally:
        store.close()


def collect_once(app) -> dict:
    """跑一轮启用源频道的增量采集（跳过视频，只收图片）。"""
    tg = tgcfg.tg_cfg(app.cfg)
    if not tg.get("enabled", True):
        return {"ok": False, "skipped": "disabled"}
    api = tg.get("api") or {}
    if not (api.get("api_id") and api.get("api_hash")):
        return {"ok": False, "skipped": "no_api"}
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        r = collector.run_collect(app.cfg, store)
        if r.get("ok") and r.get("results"):
            ins = sum(int(x.get("inserted") or 0) for x in r["results"])
            if ins:
                log.info("TG 定时采集：新增 %s 条待审", ins)
        elif r.get("error"):
            log.warning("TG 定时采集失败：%s", r.get("error"))
        return r
    finally:
        store.close()


def start(app, interval: int = 30) -> None:
    """挂到 qq_feed.web.App 启动时调用；没有配置 TG 时静默跳过。"""
    collect_busy = threading.Event()

    def _collect_bg():
        if collect_busy.is_set():
            return
        collect_busy.set()
        try:
            collect_once(app)
        except Exception:
            log.exception("TG 后台采集异常")
        finally:
            collect_busy.clear()

    def loop():
        time.sleep(15)
        last_collect = 0.0
        while True:
            try:
                cint = int((tgcfg.tg_cfg(app.cfg).get("collect") or {}).get("interval_minutes", 30) or 0)
                now_ts = time.time()
                if cint > 0 and now_ts - last_collect >= cint * 60:
                    last_collect = now_ts
                    if not collect_busy.is_set():
                        threading.Thread(target=_collect_bg, daemon=True,
                                         name="tg-collector").start()
                r = tick(app)
                if r.get("count"):
                    log.info("TG 定时发布：%s 条，今日 %s/%s",
                             r.get("count"), r.get("published_today"),
                             r.get("max_per_day"))
                elif r.get("error"):
                    log.warning("TG 定时发布失败：%s", r.get("error"))
            except Exception:
                log.exception("TG 定时发布线程异常")
            time.sleep(max(5, int(interval)))

    threading.Thread(target=loop, daemon=True, name="tg-scheduler").start()
