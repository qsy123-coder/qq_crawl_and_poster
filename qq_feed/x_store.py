# -*- coding: utf-8 -*-
"""推特（X）运营页的 SQLite 存取（复用 data/qq_feed.db，独立 x_* 表）。"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handle TEXT NOT NULL UNIQUE,
  display_name TEXT DEFAULT '',
  profile_dir TEXT DEFAULT '',
  proxy_server TEXT DEFAULT '',
  status TEXT DEFAULT 'warming',
  warmup_stage INTEGER DEFAULT 1,
  note TEXT DEFAULT '',
  last_check_at TEXT DEFAULT '',
  last_check_ok INTEGER DEFAULT 0,
  last_check_ip TEXT DEFAULT '',
  last_check_country TEXT DEFAULT '',
  last_check_x INTEGER DEFAULT 0,
  last_check_latency_ms INTEGER DEFAULT 0,
  last_check_error TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS x_warmup_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  date TEXT DEFAULT '',
  action TEXT DEFAULT '',
  note TEXT DEFAULT '',
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS x_tweets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER DEFAULT 0,
  content TEXT DEFAULT '',
  scheduled_at TEXT DEFAULT '',
  status TEXT DEFAULT 'draft',
  note TEXT DEFAULT '',
  published_at TEXT DEFAULT '',
  tweet_url TEXT DEFAULT '',
  error TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT ''
);
"""

ACC_FIELDS = ("handle", "display_name", "profile_dir", "proxy_server", "status",
              "warmup_stage", "note", "last_check_at", "last_check_ok", "last_check_ip",
              "last_check_country", "last_check_x", "last_check_latency_ms",
              "last_check_error")
TWEET_FIELDS = ("account_id", "content", "scheduled_at", "status", "note",
                "published_at", "tweet_url", "error")


def db_path(cfg: dict) -> str:
    return str(Path(cfg["storage"]["db"]).resolve())


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return time.strftime("%Y-%m-%d")


def connect(path: str | None = None, cfg: dict | None = None) -> sqlite3.Connection:
    if path is None:
        path = db_path(cfg)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# ---------------- accounts ----------------

def list_accounts(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM x_accounts ORDER BY id ASC").fetchall()
    return [dict(r) for r in rows]


def get_account(conn, aid: int) -> dict | None:
    row = conn.execute("SELECT * FROM x_accounts WHERE id=?", (int(aid),)).fetchone()
    return dict(row) if row else None


def find_account_by_handle(conn, handle: str) -> dict | None:
    h = str(handle or "").strip()
    if h and not h.startswith("@"):
        h = "@" + h
    row = conn.execute("SELECT * FROM x_accounts WHERE lower(handle)=lower(?)", (h,)).fetchone()
    return dict(row) if row else None


def insert_account(conn, data: dict) -> int:
    ts = now_str()
    handle = str(data.get("handle") or "").strip()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    cur = conn.execute(
        "INSERT INTO x_accounts(handle, display_name, profile_dir, proxy_server, status, "
        "warmup_stage, note, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (handle, data.get("display_name") or "", data.get("profile_dir") or "",
         data.get("proxy_server") or "", data.get("status") or "warming",
         int(data.get("warmup_stage") or 1), data.get("note") or "", ts, ts))
    conn.commit()
    return int(cur.lastrowid)


def update_account(conn, aid: int, **fields) -> None:
    keys = [k for k in ACC_FIELDS if k in fields]
    if not keys:
        return
    vals = [fields[k] for k in keys]
    if "handle" in fields and vals[keys.index("handle")]:
        h = str(fields["handle"]).strip()
        if not h.startswith("@"):
            h = "@" + h
        vals[keys.index("handle")] = h
    conn.execute(
        f"UPDATE x_accounts SET {', '.join(k + '=?' for k in keys)}, updated_at=? WHERE id=?",
        (*vals, now_str(), int(aid)))
    conn.commit()


def delete_account(conn, aid: int) -> bool:
    cur = conn.execute("DELETE FROM x_accounts WHERE id=?", (int(aid),))
    conn.execute("DELETE FROM x_warmup_logs WHERE account_id=?", (int(aid),))
    conn.execute("DELETE FROM x_tweets WHERE account_id=?", (int(aid),))
    conn.commit()
    return cur.rowcount > 0


# ---------------- warmup logs ----------------

def add_warmup_log(conn, account_id: int, action: str, note: str = "",
                   date: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO x_warmup_logs(account_id, date, action, note, created_at) VALUES(?,?,?,?,?)",
        (int(account_id), date or today_str(), str(action or ""), str(note or ""), now_str()))
    conn.commit()
    return int(cur.lastrowid)


def list_warmup_logs(conn, account_id: int | None = None, limit: int = 200) -> list[dict]:
    if account_id:
        rows = conn.execute(
            "SELECT * FROM x_warmup_logs WHERE account_id=? ORDER BY id DESC LIMIT ?",
            (int(account_id), int(limit))).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM x_warmup_logs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def delete_warmup_log(conn, lid: int) -> bool:
    cur = conn.execute("DELETE FROM x_warmup_logs WHERE id=?", (int(lid),))
    conn.commit()
    return cur.rowcount > 0


# ---------------- tweets ----------------

def list_tweets(conn, limit: int = 300) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM x_tweets ORDER BY COALESCE(scheduled_at,'') DESC, id DESC LIMIT ?",
        (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def get_tweet(conn, tid: int) -> dict | None:
    row = conn.execute("SELECT * FROM x_tweets WHERE id=?", (int(tid),)).fetchone()
    return dict(row) if row else None


def save_tweet(conn, data: dict) -> int:
    ts = now_str()
    tid = int(data.get("id") or 0)
    if tid:
        keys = [k for k in TWEET_FIELDS if k in data]
        vals = [data[k] for k in keys]
        if keys:
            conn.execute(
                f"UPDATE x_tweets SET {', '.join(k + '=?' for k in keys)}, updated_at=? WHERE id=?",
                (*vals, ts, tid))
            conn.commit()
        return tid
    cur = conn.execute(
        "INSERT INTO x_tweets(account_id, content, scheduled_at, status, note, published_at, "
        "tweet_url, error, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (int(data.get("account_id") or 0), data.get("content") or "",
         data.get("scheduled_at") or "", data.get("status") or "draft",
         data.get("note") or "", data.get("published_at") or "",
         data.get("tweet_url") or "", data.get("error") or "", ts, ts))
    conn.commit()
    return int(cur.lastrowid)


def delete_tweet(conn, tid: int) -> bool:
    cur = conn.execute("DELETE FROM x_tweets WHERE id=?", (int(tid),))
    conn.commit()
    return cur.rowcount > 0
