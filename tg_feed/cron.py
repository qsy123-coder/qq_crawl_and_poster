# -*- coding: utf-8 -*-
"""无 Web 的 cron 入口：python -m tg_feed.cron <tick|collect|backup|health>

适合服务器 /etc/cron.d 单次任务：每个子命令执行完即退出，用文件锁防重入。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import yaml

from . import collector_tg as collector
from . import config as tgcfg
from . import publisher_tg as publisher
from . import scheduler
from .store import TgStore, now_str

log = logging.getLogger("tg_feed.cron")

ROOT = Path(__file__).resolve().parent.parent


def _load_full_cfg(path: str | None = None) -> dict:
    p = Path(path) if path else tgcfg.DEFAULT_CONFIG
    if not p.is_file():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def _lock_path() -> Path:
    tg = tgcfg.tg_cfg(_load_full_cfg())
    db = tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db")
    return db.parent / ".cron.lock"


def acquire_lock(path: Path | None = None):
    """非阻塞独占锁；拿不到返回 None（说明已有 tg_feed cron 在跑）。"""
    p = path or _lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, "a+")
    try:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except ImportError:
        pass
    except (BlockingIOError, OSError):
        f.close()
        return None
    try:
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except Exception:
        f.close()
        return None


def cmd_tick(cfg: dict, args) -> dict:
    full = json.loads(json.dumps(cfg)) if cfg else {}
    if args.max_run:
        full.setdefault("tg", {}).setdefault("publish", {})["max_per_run"] = int(args.max_run)
    if args.dry_run:
        # 干跑只读：不排期、不发送
        tg = tgcfg.tg_cfg(full)
        store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
        try:
            due = store.due(now_str(), 10)
            pending = store.pending_rows(20)
            return {"ok": True, "dry_run": True, "pending": len(pending),
                    "due": [(p["id"], p["scheduled_at"]) for p in due],
                    "window": (tg.get("publish") or {}).get("window") or []}
        finally:
            store.close()
    app = SimpleNamespace(cfg=full)
    return scheduler.tick(app)


def cmd_collect(cfg: dict, args) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        return collector.run_collect(cfg, store, source=args.source or None,
                                     limit=args.limit or None,
                                     dry_run=bool(args.dry_run),
                                     backfill=int(args.backfill or 0),
                                     photos_only=bool(args.photos_only))
    finally:
        store.close()


def cmd_backup(cfg: dict, args) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    db_path = tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db")
    backup_dir = Path(args.backup_dir) if args.backup_dir else (ROOT / "backups")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = backup_dir / f"tg_feed-{stamp}.tgz"
    tmp_db = backup_dir / f".tg_feed-{stamp}.db"
    if not db_path.is_file():
        return {"ok": False, "error": f"db not found: {db_path}"}
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(tmp_db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        with tarfile.open(out, "w:gz") as tf:
            tf.add(tmp_db, arcname="tg_feed.db")
            secrets = tgcfg.SECRETS_FILE
            if secrets.is_file():
                tf.add(secrets, arcname="tg_secrets.yaml")
            sess = tgcfg.resolve_path((tg.get("api") or {}).get("session"), "data/tg/main")
            sp = Path(str(sess) + ".session")
            if sp.is_file():
                tf.add(sp, arcname="main.session")
    finally:
        try:
            tmp_db.unlink()
        except OSError:
            pass
    keep = max(1, int(args.keep or 7))
    old = sorted(backup_dir.glob("tg_feed-*.tgz"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for p in old[keep:]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            pass
    return {"ok": True, "backup": str(out), "bytes": out.stat().st_size,
            "kept": min(len(old), keep), "removed": removed}


async def _health_async(cfg: dict) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    ch = tg.get("channel") or {}
    api = tg.get("api") or {}
    out = {"ok": True, "enabled": bool(tg.get("enabled", True)),
           "channel": ch.get("username") or ch.get("id") or "",
           "bot_configured": bool(str(ch.get("bot_token") or "").strip()),
           "session": str(tgcfg.resolve_path(api.get("session"), "data/tg/main")),
           "proxy": api.get("proxy") or ""}
    problems = []
    if not out["channel"]:
        problems.append("no_channel")
    if not out["bot_configured"]:
        problems.append("no_bot_token")
    if not (api.get("api_id") and api.get("api_hash")):
        problems.append("no_api")
    try:
        from telethon import TelegramClient
        from .collector_tg import _parse_proxy
        client = TelegramClient(out["session"], int(api.get("api_id") or 0),
                                str(api.get("api_hash") or ""),
                                proxy=_parse_proxy(api.get("proxy") or ""))
        await client.connect()
        try:
            out["authorized"] = await client.is_user_authorized()
            if out["authorized"]:
                me = await client.get_me()
                out["user"] = {"id": getattr(me, "id", None),
                               "name": getattr(me, "first_name", "")}
            else:
                problems.append("session_unauthorized")
        finally:
            await client.disconnect()
    except Exception as e:
        out["telethon_error"] = f"{type(e).__name__}: {e}"
        problems.append("telethon_error")
    if out["bot_configured"] and out["channel"]:
        try:
            cli = publisher._client_for(cfg)
            me = cli.call("getMe")
            out["bot"] = me.get("username")
            chinfo = cli.call("getChat", {"chat_id": publisher._chat_id(cfg)})
            out["chat_title"] = chinfo.get("title")
        except Exception as e:
            out["bot_error"] = f"{type(e).__name__}: {e}"
            problems.append("bot_error")
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        out["counts"] = store.counts()
        out["published_today"] = scheduler.published_today(store)
        out["last_runs"] = store.recent_runs(5)
    finally:
        store.close()
    out["problems"] = problems
    out["ok"] = not problems
    return out


def cmd_health(cfg: dict, args) -> dict:
    return asyncio.run(_health_async(cfg))


TICK_MINUTES = [2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57]


def _next_time(now: datetime, hhmm: str) -> str:
    try:
        h, m = [int(x) for x in str(hhmm)[:5].split(":")]
        target = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if target <= now:
            target = target + timedelta(days=1)
        return target.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _next_tick(now: datetime) -> str:
    for m in TICK_MINUTES:
        if m > now.minute:
            return now.replace(minute=m, second=0, microsecond=0).strftime("%Y-%m-%d %H:%M")
    nxt = (now + timedelta(hours=1)).replace(minute=TICK_MINUTES[0], second=0, microsecond=0)
    return nxt.strftime("%Y-%m-%d %H:%M")


async def _fetch_subscribers(tg: dict) -> int | None:
    try:
        from telethon import TelegramClient
        from telethon.tl.functions.channels import GetFullChannelRequest
        from .collector_tg import _parse_proxy
    except ImportError:
        return None
    api = tg.get("api") or {}
    ch = tg.get("channel") or {}
    cid = str(ch.get("id") or "").strip()
    uname = str(ch.get("username") or "").strip()
    if not (api.get("api_id") and api.get("api_hash")):
        return None
    if not cid and not uname:
        return None
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    client = TelegramClient(session, int(api.get("api_id") or 0), str(api.get("api_hash") or ""),
                            proxy=_parse_proxy(api.get("proxy") or ""))
    try:
        await client.connect()
        try:
            ent = await client.get_entity(int(cid) if cid.lstrip("-").isdigit() else ("@" + uname.lstrip("@")))
            res = await client(GetFullChannelRequest(ent))
            return int(getattr(res.full_chat, "participants_count", 0) or 0)
        finally:
            await client.disconnect()
    except Exception as e:
        log.warning("获取订阅数失败: %s", e)
        return None


def _subscribers(tg: dict, store: TgStore) -> int | None:
    now = time.time()
    try:
        cache = json.loads(store.get_setting("subscribers_cache", "{}") or "{}")
    except Exception:
        cache = {}
    if cache.get("count") is not None and now - float(cache.get("ts") or 0) < 600:
        return int(cache["count"])
    cnt = asyncio.run(_fetch_subscribers(tg))
    if cnt is not None:
        store.set_setting("subscribers_cache", json.dumps({"count": cnt, "ts": now}))
        return cnt
    return int(cache["count"]) if cache.get("count") is not None else None


def build_status(cfg: dict) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    now = datetime.now()
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    today = now.strftime("%Y-%m-%d")
    pub = tg.get("publish") or {}
    col = tg.get("collect") or {}
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        counts = store.counts()
        try:
            paused = store.get_setting("schedule_paused", "0") == "1"
        except Exception:
            paused = False
        try:
            last_control = json.loads(store.get_setting("last_control", "") or "null")
        except Exception:
            last_control = store.get_setting("last_control", "") or None
        # source stats
        stats_rows = {r["source_channel"]: dict(r) for r in store.conn.execute("""
            SELECT source_channel,
              COUNT(*) total,
              SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending,
              SUM(CASE WHEN status='approved' THEN 1 ELSE 0 END) approved,
              SUM(CASE WHEN status='scheduled' THEN 1 ELSE 0 END) scheduled,
              SUM(CASE WHEN status='published' THEN 1 ELSE 0 END) published,
              SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) failed,
              SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) rejected,
              SUM(CASE WHEN substr(created_at,1,10)=? THEN 1 ELSE 0 END) today_new,
              COALESCE(AVG(views),0) avg_views,
              COALESCE(MAX(views),0) max_views
            FROM tg_posts GROUP BY source_channel
        """, (today,))}
        sources = []
        for srow in store.list_sources():
            ch = srow["channel"]
            st = stats_rows.get(ch, {})
            last = store.conn.execute(
                "SELECT caption FROM tg_posts WHERE source_channel=? ORDER BY id DESC LIMIT 1",
                (ch,)).fetchone()
            last_title = ((last["caption"] or "").split("\n")[0][:60] if last else "")
            sources.append({
                "channel": ch, "name": srow.get("name") or "", "enabled": bool(srow.get("enabled")),
                "total": int(st.get("total") or 0),
                "pending": int(st.get("pending") or 0),
                "approved": int(st.get("approved") or 0),
                "scheduled": int(st.get("scheduled") or 0),
                "published": int(st.get("published") or 0),
                "failed": int(st.get("failed") or 0),
                "rejected": int(st.get("rejected") or 0),
                "today_new": int(st.get("today_new") or 0),
                "avg_views": int(round(float(st.get("avg_views") or 0))),
                "max_views": int(st.get("max_views") or 0),
                "last_scanned_at": srow.get("last_scanned_at") or "",
                "last_msg_id": int(srow.get("last_msg_id") or 0),
                "last_error": srow.get("last_error") or "",
                "last_title": last_title,
            })
        subs = _subscribers(tg, store)
        recent_runs = store.recent_runs(10)
        counts = counts
        published_today = scheduler.published_today(store, today)
    finally:
        store.close()
    cron_log = []
    logp = ROOT / "logs" / "cron.log"
    try:
        if logp.is_file():
            lines = logp.read_text(encoding="utf-8", errors="replace").splitlines()
            cron_log = [x[-300:] for x in lines[-8:]]
    except OSError:
        pass
    cron_active = None
    try:
        if os.name != "nt":
            cp = subprocess.run(["systemctl", "is-active", "cron"], capture_output=True, text=True, timeout=4)
            cron_active = (cp.stdout or "").strip() or None
    except Exception:
        cron_active = None
    cron_file = Path("/etc/cron.d/tg-feed").is_file() if os.name != "nt" else None
    return {
        "ok": True,
        "server_time": now_s,
        "counts": counts,
        "published_today": published_today,
        "max_per_day": int(pub.get("max_per_day", 40) or 0),
        "gap_minutes": int(pub.get("auto_gap_minutes", 5) or 0),
        "window": pub.get("window") or [],
        "auto_approve": bool(pub.get("auto_approve")),
        "video_mode": col.get("video_mode") or "",
        "schedule_paused": paused,
        "subscribers": subs,
        "sources": sources,
        "recent_runs": recent_runs,
        "cron_log_tail": cron_log,
        "cron_active": cron_active,
        "cron_file": cron_file,
        "next": {
            "tick": _next_tick(now),
            "collect": _next_time(now, "08:23"),
            "backup": _next_time(now, "02:40"),
            "health": _next_time(now, "09:12"),
        },
        "last_control": last_control,
    }


def cmd_status(cfg: dict, args) -> dict:
    return build_status(cfg)


def _cfg_path(args) -> Path:
    return Path(getattr(args, "config", None) or tgcfg.DEFAULT_CONFIG)


def _backup_cfg(args) -> str:
    src = _cfg_path(args)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = src.with_name(src.name + f".bak_{ts}")
    try:
        shutil.copy2(src, dst)
        return str(dst)
    except OSError:
        return ""


def _update_cfg_yaml(args, mutate) -> tuple[bool, str]:
    path = _cfg_path(args)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as e:
        return False, f"读取配置失败: {e}"
    tg = raw.setdefault("tg", {})
    mutate(tg)
    backup = _backup_cfg(args)
    try:
        path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    except Exception as e:
        return False, f"写入配置失败: {e}"
    return True, backup


def _record_control(store: TgStore, action: str, ok: bool, detail) -> None:
    rec = {"action": action, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "ok": bool(ok), "detail": detail}
    try:
        store.set_setting("last_control", json.dumps(rec, ensure_ascii=False, default=str))
    except Exception:
        pass


def _pick_next_post(store: TgStore):
    """立即发布候选：最早到期 scheduled，其次 pending/approved 按 views/时间优先。"""
    row = store.conn.execute(
        "SELECT * FROM tg_posts WHERE status='scheduled' "
        "ORDER BY scheduled_at ASC, id ASC LIMIT 1").fetchone()
    if row:
        return store.get(row["id"])
    cands = store.pending_rows(1, statuses=("pending", "approved"))
    return store.get(cands[0]["id"]) if cands else None


async def _join_channel_async(tg: dict, channel: str) -> bool:
    try:
        from telethon import TelegramClient
        from telethon.tl.functions.channels import JoinChannelRequest
        from .collector_tg import _parse_proxy
    except ImportError:
        return False
    api = tg.get("api") or {}
    if not (api.get("api_id") and api.get("api_hash")):
        return False
    client = TelegramClient(str(tgcfg.resolve_path(api.get("session"), "data/tg/main")),
                            int(api.get("api_id") or 0), str(api.get("api_hash") or ""),
                            proxy=_parse_proxy(api.get("proxy") or ""))
    try:
        await client.connect()
        try:
            if not await client.is_user_authorized():
                return False
            ent = await client.get_entity(channel)
            await client(JoinChannelRequest(ent))
            return True
        finally:
            await client.disconnect()
    except Exception as e:
        log.warning("加入频道失败 %s: %s", channel, e)
        return False


def cmd_control(cfg: dict, args) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    action = getattr(args, "action", "")
    store = TgStore(tgcfg.resolve_path(tg.get("db"), "data/tg_feed.db"))
    try:
        if action in ("pause", "resume"):
            paused = "1" if action == "pause" else "0"
            store.set_setting("schedule_paused", paused)
            _record_control(store, action, True, {"schedule_paused": paused == "1"})
            return {"ok": True, "action": action, "schedule_paused": paused == "1"}
        if action == "collect-now":
            r = collector.run_collect(cfg, store)
            _record_control(store, action, bool(r.get("ok")), r)
            return {"ok": bool(r.get("ok")), "action": action, "result": r,
                    **({"error": r.get("error")} if r.get("error") else {})}
        if action == "publish-next":
            p = _pick_next_post(store)
            if not p:
                _record_control(store, action, False, "no_candidate")
                return {"ok": False, "action": action, "error": "没有可立即发布的帖子"}
            r = publisher.publish_post(cfg, store, p["id"])
            detail = {"post_id": p["id"], "source": p.get("source_channel"),
                      "views": p.get("views") or 0, "result": r}
            _record_control(store, action, bool(r.get("ok")), detail)
            return {"ok": bool(r.get("ok")), "action": action, "post_id": p["id"],
                    "msg_ids": r.get("msg_ids") or [], "views": p.get("views") or 0,
                    **({"error": r.get("error")} if r.get("error") else {})}
        if action == "set-config":
            if args.max_per_day is not None and not (1 <= int(args.max_per_day) <= 200):
                return {"ok": False, "error": "每日上限范围 1-200"}
            if args.gap_minutes is not None and not (1 <= int(args.gap_minutes) <= 240):
                return {"ok": False, "error": "间隔范围 1-240 分钟"}
            import re
            for v in (args.window_start, args.window_end):
                if v and not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", v):
                    return {"ok": False, "error": "窗口时间格式 HH:MM"}
            def mutate(t):
                pub = t.setdefault("publish", {})
                if args.max_per_day is not None:
                    pub["max_per_day"] = int(args.max_per_day)
                if args.gap_minutes is not None:
                    pub["auto_gap_minutes"] = int(args.gap_minutes)
                w = list(pub.get("window") or ["08:10", "23:00"])
                if args.window_start:
                    w[0] = args.window_start
                if args.window_end:
                    w[1] = args.window_end
                pub["window"] = w
            ok, info = _update_cfg_yaml(args, mutate)
            if not ok:
                return {"ok": False, "error": info}
            # 同步服务器 DB 里的可读配置（status 直接读 yaml，无需写 DB）
            _record_control(store, action, True, {
                "max_per_day": args.max_per_day, "gap_minutes": args.gap_minutes,
                "window": [args.window_start, args.window_end], "backup": info})
            return {"ok": True, "action": action, "backup": info}
        if action == "source-toggle":
            ch = collector.normalize_channel(args.channel or "")
            if not ch:
                return {"ok": False, "error": "频道不能为空"}
            src = store.ensure_source(ch)
            en = 1 if int(args.enabled) else 0
            store.conn.execute("UPDATE tg_sources SET enabled=? WHERE channel=?", (en, ch))
            store.conn.commit()
            _record_control(store, action, True, {"channel": ch, "enabled": bool(en)})
            return {"ok": True, "action": action, "channel": ch, "enabled": bool(en)}
        if action == "source-add":
            ch = collector.normalize_channel(args.channel or "")
            if not ch:
                return {"ok": False, "error": "频道不能为空"}
            name = args.name or ""
            joined = asyncio.run(_join_channel_async(tg, ch))
            src = store.ensure_source(ch, name=name)
            def mutate(t):
                arr = t.get("sources") or []
                have = {str(x.get("channel") if isinstance(x, dict) else x) for x in arr}
                if ch not in have:
                    arr.append({"channel": ch, "name": name, "enabled": True})
                t["sources"] = arr
            ok, info = _update_cfg_yaml(args, mutate)
            _record_control(store, action, True, {"channel": ch, "name": name, "joined": joined})
            return {"ok": True, "action": action, "channel": ch, "name": name,
                    "joined": joined, "source": src}
        return {"ok": False, "error": f"未知控制动作: {action}"}
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="tg_feed cron 单次任务入口")
    ap.add_argument("-c", "--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tick", help="自动排期 + 发布到期排期")
    p.add_argument("--max-run", type=int, default=0)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("collect", help="采集源频道增量/回填")
    p.add_argument("--source", default=None)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--backfill", type=int, default=0)
    p.add_argument("--photos-only", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("backup", help="备份 DB + secrets + session")
    p.add_argument("--backup-dir", default=None)
    p.add_argument("--keep", type=int, default=7)
    sub.add_parser("health", help="检查 session/Bot/频道/代理和计数")
    sub.add_parser("status", help="输出控制台看板状态 JSON（只读、不加锁）")
    pc = sub.add_parser("control", help="控制台白名单控制命令")
    cs = pc.add_subparsers(dest="action", required=True)
    cs.add_parser("pause")
    cs.add_parser("resume")
    cs.add_parser("collect-now")
    cs.add_parser("publish-next")
    psc = cs.add_parser("set-config")
    psc.add_argument("--max-per-day", type=int, default=None)
    psc.add_argument("--gap-minutes", type=int, default=None)
    psc.add_argument("--window-start", default=None)
    psc.add_argument("--window-end", default=None)
    pst = cs.add_parser("source-toggle")
    pst.add_argument("--channel", required=True)
    pst.add_argument("--enabled", type=int, required=True, choices=[0, 1])
    psa = cs.add_parser("source-add")
    psa.add_argument("--channel", required=True)
    psa.add_argument("--name", default="")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    full_cfg = _load_full_cfg(args.config)
    if args.cmd == "status":
        r = cmd_status(full_cfg, args)
        print(json.dumps(r, ensure_ascii=False, default=str))
        return 0
    lock = acquire_lock()
    if lock is None:
        print(json.dumps({"ok": True, "skipped": "lock_busy"}, ensure_ascii=False))
        return 0
    try:
        if args.cmd == "tick":
            r = cmd_tick(full_cfg, args)
        elif args.cmd == "collect":
            r = cmd_collect(full_cfg, args)
        elif args.cmd == "backup":
            r = cmd_backup(full_cfg, args)
        elif args.cmd == "control":
            r = cmd_control(full_cfg, args)
        else:
            r = cmd_health(full_cfg, args)
        print(json.dumps(r, ensure_ascii=False, default=str))
        return 0 if r.get("ok", True) else 1
    except Exception as e:
        log.exception("cron %s 失败", args.cmd)
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1
    finally:
        try:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            lock.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
