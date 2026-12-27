# -*- coding: utf-8 -*-
"""TG 定时发布线程：每 30s 检查到期排期并按每日上限发布。"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from . import collector_tg as collector
from . import config as tgcfg
from . import publisher_tg as publisher
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.scheduler")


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
    max_day = int(pub.get("max_per_day", 40) or 0)
    max_run = max(1, int(pub.get("max_per_run", 5) or 5))
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        today_done = published_today(store, (now or now_str())[:10])
        if max_day and today_done >= max_day:
            return {"ok": True, "skipped": "daily_limit", "count": 0,
                    "published_today": today_done, "max_per_day": max_day}
        remain = (max_day - today_done) if max_day else max_run
        limit = min(remain, max_run)
        if not store.due(now or now_str(), limit):
            return {"ok": True, "skipped": "none_due", "count": 0,
                    "published_today": today_done, "max_per_day": max_day}
        r = publisher.publish_due(app.cfg, store, limit=limit, dry_run=False,
                                  sender=sender, now=now)
        ok_n = sum(1 for x in r.get("results", []) if x.get("ok"))
        r["published_today"] = today_done + ok_n
        r["max_per_day"] = max_day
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
    def loop():
        time.sleep(15)
        last_collect = 0.0
        while True:
            try:
                cint = int((tgcfg.tg_cfg(app.cfg).get("collect") or {}).get("interval_minutes", 30) or 0)
                now_ts = time.time()
                if cint > 0 and now_ts - last_collect >= cint * 60:
                    last_collect = now_ts
                    collect_once(app)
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
