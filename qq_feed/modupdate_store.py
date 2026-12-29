# -*- coding: utf-8 -*-
"""MOD 更新群发的 SQLite 存取（复用 data/qq_feed.db，独立 mod_* 表）。"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS mod_batches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date_key TEXT NOT NULL UNIQUE,
  source_name TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS mod_images(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  filename TEXT,
  path TEXT,
  size INTEGER DEFAULT 0,
  width INTEGER DEFAULT 0,
  height INTEGER DEFAULT 0,
  UNIQUE(batch_id, seq)
);
CREATE TABLE IF NOT EXISTS mod_deliveries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date_key TEXT NOT NULL,
  group_id TEXT NOT NULL,
  group_name TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  card_msg_id TEXT,
  at_msg_id TEXT,
  verify TEXT,
  error TEXT,
  started_at TEXT,
  sent_at TEXT,
  UNIQUE(date_key, group_id)
);
CREATE TABLE IF NOT EXISTS mod_group_sel(
  group_id TEXT PRIMARY KEY,
  name TEXT,
  member_count INTEGER DEFAULT 0,
  in_owner INTEGER DEFAULT 0,
  in_sender INTEGER DEFAULT 0,
  selected INTEGER DEFAULT 0,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS settings(
  k TEXT PRIMARY KEY,
  v TEXT
);
"""


def db_path(cfg: dict) -> str:
    return str(Path(cfg["storage"]["db"]).resolve())


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect(path: str | None = None, cfg: dict | None = None) -> sqlite3.Connection:
    if path is None:
        path = db_path(cfg)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# ---------------- settings ----------------

def get_setting(conn, k: str, default: str | None = None) -> str | None:
    try:
        row = conn.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return row[0] if row else default
    except Exception:
        return default


def set_setting(conn, k: str, v: str) -> None:
    conn.execute("INSERT INTO settings(k,v) VALUES(?,?) "
                 "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
    conn.commit()


# ---------------- batches / images ----------------

def upsert_batch(conn, date_key: str, source_name: str = "") -> int:
    ts = now_str()
    row = conn.execute("SELECT id FROM mod_batches WHERE date_key=?", (date_key,)).fetchone()
    if row:
        conn.execute("UPDATE mod_batches SET source_name=?, updated_at=? WHERE id=?",
                     (source_name, ts, row["id"]))
        conn.commit()
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO mod_batches(date_key, source_name, created_at, updated_at) VALUES(?,?,?,?)",
        (date_key, source_name, ts, ts))
    conn.commit()
    return int(cur.lastrowid)


def get_batch(conn, date_key: str) -> dict | None:
    row = conn.execute("SELECT * FROM mod_batches WHERE date_key=?", (date_key,)).fetchone()
    return dict(row) if row else None


def list_batches(conn, limit: int = 30) -> list[dict]:
    rows = conn.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM mod_images i WHERE i.batch_id=b.id) AS image_count "
        "FROM mod_batches b ORDER BY b.date_key DESC LIMIT ?", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def replace_images(conn, batch_id: int, images: list[dict]) -> None:
    conn.execute("DELETE FROM mod_images WHERE batch_id=?", (batch_id,))
    for i, im in enumerate(images, 1):
        conn.execute(
            "INSERT INTO mod_images(batch_id, seq, filename, path, size, width, height) "
            "VALUES(?,?,?,?,?,?,?)",
            (batch_id, int(im.get("seq") or i), im.get("filename") or "", im.get("path") or "",
             int(im.get("size") or 0), int(im.get("width") or 0), int(im.get("height") or 0)))
    conn.execute("UPDATE mod_batches SET updated_at=? WHERE id=?", (now_str(), batch_id))
    conn.commit()


def list_images(conn, batch_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM mod_images WHERE batch_id=? ORDER BY seq ASC", (batch_id,)).fetchall()
    return [dict(r) for r in rows]


def delete_batch(conn, date_key: str) -> bool:
    row = conn.execute("SELECT id FROM mod_batches WHERE date_key=?", (date_key,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM mod_images WHERE batch_id=?", (row["id"],))
    conn.execute("DELETE FROM mod_batches WHERE id=?", (row["id"],))
    conn.commit()
    return True


# ---------------- deliveries ----------------

DELIVERY_FIELDS = ("group_name", "status", "card_msg_id", "at_msg_id", "verify", "error",
                   "started_at", "sent_at")


def get_delivery(conn, date_key: str, group_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM mod_deliveries WHERE date_key=? AND group_id=?",
                       (date_key, str(group_id))).fetchone()
    return dict(row) if row else None


def upsert_delivery(conn, date_key: str, group_id: str, **fields) -> None:
    gid = str(group_id)
    keys = [k for k in DELIVERY_FIELDS if k in fields]
    vals = [fields[k] for k in keys]
    row = conn.execute("SELECT id FROM mod_deliveries WHERE date_key=? AND group_id=?",
                       (date_key, gid)).fetchone()
    if row:
        if keys:
            sets = ", ".join(f"{k}=?" for k in keys)
            conn.execute(f"UPDATE mod_deliveries SET {sets} WHERE id=?", (*vals, row["id"]))
    else:
        cols = ["date_key", "group_id"] + keys
        qs = ",".join("?" for _ in cols)
        conn.execute(f"INSERT INTO mod_deliveries({','.join(cols)}) VALUES({qs})",
                     (date_key, gid, *vals))
    conn.commit()


def reset_delivery(conn, date_key: str, group_id: str) -> None:
    conn.execute(
        "UPDATE mod_deliveries SET status='pending', card_msg_id=NULL, at_msg_id=NULL, "
        "verify=NULL, error=NULL, started_at=NULL, sent_at=NULL "
        "WHERE date_key=? AND group_id=?", (date_key, str(group_id)))
    conn.commit()


def list_deliveries(conn, date_key: str | None = None, limit: int = 500) -> list[dict]:
    if date_key:
        rows = conn.execute(
            "SELECT * FROM mod_deliveries WHERE date_key=? ORDER BY sent_at DESC, id DESC LIMIT ?",
            (date_key, int(limit))).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM mod_deliveries ORDER BY date_key DESC, id DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [dict(r) for r in rows]


# ---------------- group list / selection ----------------

def save_groups(conn, groups: list[dict]) -> None:
    """groups: [{id,name,member_count,in_owner,in_sender}]，保留已有勾选状态。"""
    ts = now_str()
    existing = {str(r["group_id"]): int(r["selected"] or 0)
                for r in conn.execute("SELECT group_id, selected FROM mod_group_sel").fetchall()}
    for g in groups:
        gid = str(g.get("id") or "").strip()
        if not gid:
            continue
        sel = existing.get(gid, 0)
        conn.execute(
            "INSERT INTO mod_group_sel(group_id, name, member_count, in_owner, in_sender, selected, updated_at) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(group_id) DO UPDATE SET name=excluded.name, "
            "member_count=excluded.member_count, in_owner=excluded.in_owner, "
            "in_sender=excluded.in_sender, updated_at=excluded.updated_at",
            (gid, str(g.get("name") or gid), int(g.get("member_count") or 0),
             1 if g.get("in_owner") else 0, 1 if g.get("in_sender") else 0, sel, ts))
    conn.commit()


def prune_groups(conn, keep_ids) -> None:
    """移除已不在 337 群列表里的群。"""
    keep = {str(x) for x in (keep_ids or []) if str(x)}
    rows = conn.execute("SELECT group_id FROM mod_group_sel").fetchall()
    for r in rows:
        gid = str(r["group_id"])
        if gid not in keep:
            conn.execute("DELETE FROM mod_group_sel WHERE group_id=?", (gid,))
    conn.commit()


def list_groups(conn, only_in_owner: bool = True) -> list[dict]:
    if only_in_owner:
        rows = conn.execute(
            "SELECT * FROM mod_group_sel WHERE in_owner=1 "
            "ORDER BY selected DESC, member_count DESC, group_id ASC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM mod_group_sel ORDER BY selected DESC, member_count DESC, group_id ASC").fetchall()
    return [dict(r) for r in rows]


def set_selection(conn, group_ids: list[str]) -> None:
    ids = {str(g).strip() for g in (group_ids or []) if str(g).strip()}
    ts = now_str()
    conn.execute("UPDATE mod_group_sel SET selected=CASE WHEN group_id IN (%s) THEN 1 ELSE 0 END, updated_at=?" % (
        ",".join("?" for _ in ids) if ids else "''"), (*sorted(ids), ts) if ids else (ts,))
    conn.commit()


def seed_test_selection(conn, keywords: list[str]) -> None:
    """首次拉群时默认勾选名称匹配 test_groups 的群（如 test1 / test2）。"""
    if get_setting(conn, "mod_group_seeded") == "1":
        return
    rows = list_groups(conn, only_in_owner=True)
    kws = [str(k).lower() for k in (keywords or []) if str(k).strip()]
    if not rows or not kws:
        return
    keep = {str(r["group_id"]) for r in rows
            if any(k in str(r.get("name") or "").lower() for k in kws)}
    set_selection(conn, sorted(keep))
    set_setting(conn, "mod_group_seeded", "1")


# ---------------- 群列表缓存（与 merged_web._group_info_map 读取的 settings 口径一致） ----------------

def cache_groups(conn, uin: str, groups: list[dict]) -> None:
    arr = [{"id": str(g.get("group_id") or g.get("id") or ""),
            "name": str(g.get("group_name") or g.get("name") or ""),
            "member_count": int(g.get("member_count") or 0)} for g in (groups or [])]
    arr = [g for g in arr if g["id"]]
    set_setting(conn, f"groups_{uin}", json.dumps(arr, ensure_ascii=False))
    set_setting(conn, f"groups_ts_{uin}", str(int(time.time())))
