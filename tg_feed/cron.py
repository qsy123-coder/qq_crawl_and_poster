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
import sqlite3
import sys
import tarfile
import time
from datetime import datetime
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
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    full_cfg = _load_full_cfg(args.config)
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
