# -*- coding: utf-8 -*-
"""QQ 频道扩展发布的数据存取：发现的频道、账号加入关系、新频道发帖任务。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS expand_channels(
  guild_number TEXT PRIMARY KEY,
  guild_id TEXT,
  name TEXT,
  share_url TEXT,
  icon TEXT,
  description TEXT,
  member_count INTEGER DEFAULT 0,
  daily_active INTEGER DEFAULT 0,
  daily_messages INTEGER DEFAULT 0,
  recent_posts_7d INTEGER DEFAULT 0,
  last_post_at TEXT,
  score INTEGER DEFAULT 0,
  score_reason TEXT,
  source_keyword TEXT,
  status TEXT DEFAULT 'candidate',
  join_sig TEXT,
  disabled INTEGER DEFAULT 0,
  fail_count INTEGER DEFAULT 0,
  last_error TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_expand_channels_status ON expand_channels(status);

CREATE TABLE IF NOT EXISTS expand_memberships(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_uin TEXT NOT NULL,
  guild_number TEXT NOT NULL,
  state TEXT DEFAULT 'joined',
  joined_at TEXT,
  last_attempt_at TEXT,
  error TEXT,
  UNIQUE(account_uin, guild_number)
);
CREATE INDEX IF NOT EXISTS idx_expand_mem_guild ON expand_memberships(guild_number);
CREATE INDEX IF NOT EXISTS idx_expand_mem_uin ON expand_memberships(account_uin);

CREATE TABLE IF NOT EXISTS expand_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id INTEGER NOT NULL,
  guild_number TEXT NOT NULL,
  account_uin TEXT,
  status TEXT DEFAULT 'scheduled',
  scheduled_at TEXT,
  published_at TEXT,
  attempts INTEGER DEFAULT 0,
  last_error TEXT,
  target_feed_id TEXT,
  created_at TEXT,
  updated_at TEXT,
  pinned INTEGER DEFAULT 0,
  extra_text TEXT DEFAULT '',
  violation INTEGER DEFAULT 0,
  violation_reason TEXT,
  violation_at TEXT,
  violation_source TEXT,
  feed_poster_id TEXT,
  feed_create_time TEXT,
  feed_guild_id TEXT,
  feed_channel_id TEXT,
  violation_checked_at TEXT,
  UNIQUE(guild_number, post_id)
);
CREATE INDEX IF NOT EXISTS idx_expand_jobs_status ON expand_jobs(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_expand_jobs_uin ON expand_jobs(account_uin, published_at);

CREATE TABLE IF NOT EXISTS expand_deleted_channels(
  guild_number TEXT PRIMARY KEY,
  name TEXT,
  deleted_at TEXT
);

-- 共享帖子池：发布台和频道扩展共用同一个池子
CREATE TABLE IF NOT EXISTS post_pool(
  post_id INTEGER PRIMARY KEY,
  added_at TEXT,
  added_by TEXT DEFAULT 'manual'
);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(db_path: str | Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        # 老库补列：手动编辑过排期的任务 pinned=1（自动排期不再覆盖其时间）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(expand_jobs)")}
        for name, typ in (("pinned", "INTEGER DEFAULT 0"),
                          ("extra_text", "TEXT DEFAULT ''"),
                          ("violation", "INTEGER DEFAULT 0"),
                          ("violation_reason", "TEXT"),
                          ("violation_at", "TEXT"),
                          ("violation_source", "TEXT"),
                          ("feed_poster_id", "TEXT"),
                          ("feed_create_time", "TEXT"),
                          ("feed_guild_id", "TEXT"),
                          ("feed_channel_id", "TEXT"),
                          ("violation_checked_at", "TEXT")):
            if name not in cols:
                conn.execute(f"ALTER TABLE expand_jobs ADD COLUMN {name} {typ}")
        conn.commit()
    finally:
        conn.close()


# ---------------- channels ----------------

def _row(r) -> dict:
    return dict(r) if r else {}


def get_channel(db_path, guild_number: str) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM expand_channels WHERE guild_number=?",
                         (str(guild_number),)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def upsert_channel(db_path, ch: dict) -> None:
    """新增/更新发现结果；已 joined/blocked 的频道不会被候选数据覆盖状态。"""
    gn = str(ch.get("guild_number") or "").strip()
    if not gn:
        return
    conn = connect(db_path)
    try:
        old = conn.execute("SELECT * FROM expand_channels WHERE guild_number=?",
                           (gn,)).fetchone()
        now = now_str()
        vals = dict(
            guild_id=str(ch.get("guild_id") or ""),
            name=str(ch.get("name") or "")[:120],
            share_url=str(ch.get("share_url") or f"https://pd.qq.com/g/{gn}"),
            icon=str(ch.get("icon") or "")[:300],
            description=str(ch.get("description") or "")[:400],
            member_count=int(ch.get("member_count") or 0),
            daily_active=int(ch.get("daily_active") or 0),
            daily_messages=int(ch.get("daily_messages") or 0),
            recent_posts_7d=int(ch.get("recent_posts_7d") or 0),
            last_post_at=str(ch.get("last_post_at") or ""),
            score=int(ch.get("score") or 0),
            score_reason=str(ch.get("score_reason") or "")[:300],
            source_keyword=str(ch.get("source_keyword") or "")[:60],
            join_sig=str(ch.get("join_sig") or "")[:500],
            updated_at=now,
        )
        if old:
            sets = ",".join(f"{k}=?" for k in vals)
            conn.execute(f"UPDATE expand_channels SET {sets} WHERE guild_number=?",
                         list(vals.values()) + [gn])
        else:
            vals.update(guild_number=gn,
                        status=str(ch.get("status") or "candidate"),
                        created_at=now)
            keys = ",".join(vals)
            qs = ",".join("?" for _ in vals)
            conn.execute(f"INSERT INTO expand_channels({keys}) VALUES({qs})",
                         list(vals.values()))
        conn.commit()
    finally:
        conn.close()


def update_channel(db_path, guild_number: str, **fields) -> None:
    if not fields:
        return
    fields.setdefault("updated_at", now_str())
    conn = connect(db_path)
    try:
        sets = ",".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE expand_channels SET {sets} WHERE guild_number=?",
                     list(fields.values()) + [str(guild_number)])
        conn.commit()
    finally:
        conn.close()


def list_channels(db_path, status: str | None = None, include_disabled: bool = True,
                  limit: int = 500) -> list[dict]:
    conn = connect(db_path)
    try:
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        if not include_disabled:
            where.append("disabled=0")
        sql = "SELECT * FROM expand_channels"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY score DESC, member_count ASC LIMIT ?"
        args.append(limit)
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


# ---------------- memberships ----------------

def upsert_membership(db_path, account_uin: str, guild_number: str,
                      state: str = "joined", error: str = "") -> None:
    conn = connect(db_path)
    try:
        now = now_str()
        row = conn.execute(
            "SELECT id FROM expand_memberships WHERE account_uin=? AND guild_number=?",
            (str(account_uin), str(guild_number))).fetchone()
        if row:
            conn.execute(
                "UPDATE expand_memberships SET state=?, last_attempt_at=?, "
                "joined_at=CASE WHEN ?='joined' AND (joined_at IS NULL OR joined_at='') "
                "THEN ? ELSE joined_at END, error=? WHERE id=?",
                (state, now, state, now, str(error or "")[:300], row["id"]))
        else:
            conn.execute(
                "INSERT INTO expand_memberships(account_uin,guild_number,state,"
                "joined_at,last_attempt_at,error) VALUES(?,?,?,?,?,?)",
                (str(account_uin), str(guild_number), state,
                 now if state == "joined" else "", now, str(error or "")[:300]))
        conn.commit()
    finally:
        conn.close()


def list_memberships(db_path, account_uin: str | None = None,
                     guild_number: str | None = None, state: str | None = None) -> list[dict]:
    conn = connect(db_path)
    try:
        where, args = [], []
        if account_uin:
            where.append("m.account_uin=?")
            args.append(str(account_uin))
        if guild_number:
            where.append("m.guild_number=?")
            args.append(str(guild_number))
        if state:
            where.append("m.state=?")
            args.append(state)
        sql = ("SELECT m.*, c.name AS guild_name, c.member_count AS member_count, "
               "c.score AS score, c.disabled AS disabled, c.status AS channel_status "
               "FROM expand_memberships m LEFT JOIN expand_channels c "
               "ON c.guild_number=m.guild_number")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY m.last_attempt_at DESC, m.id DESC"
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def joined_channels_for_account(db_path, account_uin: str) -> list[dict]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT c.* FROM expand_memberships m JOIN expand_channels c "
            "ON c.guild_number=m.guild_number WHERE m.account_uin=? AND m.state='joined' "
            "AND COALESCE(c.disabled,0)=0 AND c.status NOT IN ('blocked') "
            "ORDER BY c.score DESC", (str(account_uin),)).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def join_count_today(db_path, account_uin: str, day: str | None = None) -> int:
    day = day or now_str()[:10]
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM expand_memberships WHERE account_uin=? "
            "AND state='joined' AND joined_at LIKE ?",
            (str(account_uin), day + "%")).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


def joined_account_count(db_path, account_uin: str) -> int:
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM expand_memberships WHERE account_uin=? "
            "AND state='joined'", (str(account_uin),)).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


def channel_account_count(db_path, guild_number: str) -> int:
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM expand_memberships WHERE guild_number=? "
            "AND state='joined'", (str(guild_number),)).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


# ---------------- jobs / deliveries ----------------

def job_exists(db_path, guild_number: str, post_id: int) -> bool:
    conn = connect(db_path)
    try:
        return conn.execute(
            "SELECT 1 FROM expand_jobs WHERE guild_number=? AND post_id=?",
            (str(guild_number), int(post_id))).fetchone() is not None
    finally:
        conn.close()


def create_job(db_path, post_id: int, guild_number: str, account_uin: str,
               scheduled_at: str | None = None) -> int | None:
    conn = connect(db_path)
    try:
        now = now_str()
        try:
            cur = conn.execute(
                "INSERT INTO expand_jobs(post_id,guild_number,account_uin,status,"
                "scheduled_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (int(post_id), str(guild_number), str(account_uin), "scheduled",
                 scheduled_at or now, now, now))
            conn.commit()
            return int(cur.lastrowid)
        except sqlite3.IntegrityError:
            return None
    finally:
        conn.close()


def update_job(db_path, job_id: int, **fields) -> None:
    if not fields:
        return
    fields.setdefault("updated_at", now_str())
    conn = connect(db_path)
    try:
        sets = ",".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE expand_jobs SET {sets} WHERE id=?",
                     list(fields.values()) + [int(job_id)])
        conn.commit()
    finally:
        conn.close()


def delete_job(db_path, job_id: int) -> int:
    """删除未发排期任务，让对应帖子回到共享已通过池等待重新分配。"""
    conn = connect(db_path)
    try:
        cur = conn.execute("DELETE FROM expand_jobs WHERE id=? AND status='scheduled'",
                           (int(job_id),))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_job(db_path, job_id: int) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM expand_jobs WHERE id=?", (int(job_id),)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def list_jobs(db_path, status: str | None = None, limit: int = 200) -> list[dict]:
    conn = connect(db_path)
    try:
        where, args = [], []
        if status:
            where.append("j.status=?")
            args.append(status)
        sql = ("SELECT j.*, c.name AS guild_name, p.title AS post_title, "
               "p.text AS post_text, p.author AS post_author, "
               "p.local_media AS post_media FROM expand_jobs j "
               "LEFT JOIN expand_channels c ON c.guild_number=j.guild_number "
               "LEFT JOIN posts p ON p.id=j.post_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY j.id DESC LIMIT ?"
        args.append(limit)
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def recover_stale_jobs(db_path) -> int:
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "UPDATE expand_jobs SET status='scheduled', updated_at=? "
            "WHERE status='publishing'", (now_str(),))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def count_expand_today(db_path, account_uin: str, day: str | None = None) -> int:
    day = day or now_str()[:10]
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM expand_jobs WHERE account_uin=? AND status='published' "
            "AND published_at LIKE ?", (str(account_uin), day + "%")).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


def count_expand_day(db_path, account_uin: str, day: str,
                     ws: str = "12:30", we: str = "01:00") -> int:
    """某运营日该账号扩展帖数（已发 + 正在发 + 已排期），用于共享额度风控。"""
    from . import opday
    lo, hi = opday.day_range_str(day, ws, we)
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM expand_jobs WHERE account_uin=? AND status IN "
            "('scheduled','publishing','published') AND ("
            "(status='published' AND published_at>=? AND published_at<?) OR "
            "(status<>'published' AND scheduled_at>=? AND scheduled_at<?))",
            (str(account_uin), lo, hi, lo, hi)).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


def list_scheduled(db_path, limit: int = 500) -> list[dict]:
    """排期中的扩展任务，按 scheduled_at 升序。"""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT j.*, c.name AS guild_name, p.title AS post_title, "
            "p.text AS post_text, p.author AS post_author, "
            "p.local_media AS post_media FROM expand_jobs j "
            "LEFT JOIN expand_channels c ON c.guild_number=j.guild_number "
            "LEFT JOIN posts p ON p.id=j.post_id "
            "WHERE j.status='scheduled' ORDER BY j.scheduled_at ASC, j.id ASC LIMIT ?",
            (int(limit),)).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def clear_scheduled_jobs(db_path) -> int:
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "DELETE FROM expand_jobs WHERE status='scheduled'")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def last_expand_published_at(db_path, account_uin: str | None = None) -> str:
    conn = connect(db_path)
    try:
        if account_uin:
            r = conn.execute(
                "SELECT MAX(published_at) m FROM expand_jobs WHERE account_uin=? "
                "AND status='published'", (str(account_uin),)).fetchone()
        else:
            r = conn.execute(
                "SELECT MAX(published_at) m FROM expand_jobs WHERE status='published'"
            ).fetchone()
        return (r["m"] if r and r["m"] else "") or ""
    finally:
        conn.close()


def account_channel_cooldown_ok(db_path, account_uin: str, guild_number: str,
                                days: int = 7, now: datetime | None = None) -> bool:
    """同一账号对同一频道，最近 days 天内是否已发过。"""
    now = now or datetime.now()
    cutoff = (now - timedelta(days=max(0, int(days)))).strftime("%Y-%m-%d %H:%M:%S")
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT 1 FROM expand_jobs WHERE account_uin=? AND guild_number=? "
            "AND status='published' AND published_at>=? LIMIT 1",
            (str(account_uin), str(guild_number), cutoff)).fetchone()
        return r is None
    finally:
        conn.close()


def channel_last_delivery(db_path, guild_number: str) -> str:
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT MAX(published_at) m FROM expand_jobs WHERE guild_number=? "
            "AND status='published'", (str(guild_number),)).fetchone()
        return (r["m"] if r and r["m"] else "") or ""
    finally:
        conn.close()


# ---------------- shared post pool ----------------

def pool_add(db_path, post_ids, added_by: str = "manual") -> int:
    conn = connect(db_path)
    try:
        now = now_str()
        n = 0
        for pid in post_ids or []:
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO post_pool(post_id,added_at,added_by) "
                "VALUES(?,?,?)", (pid, now, str(added_by or "manual")[:30]))
            n += cur.rowcount
        conn.commit()
        return n
    finally:
        conn.close()


def pool_remove(db_path, post_id: int) -> int:
    conn = connect(db_path)
    try:
        cur = conn.execute("DELETE FROM post_pool WHERE post_id=?", (int(post_id),))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def pool_ids(db_path) -> set[int]:
    conn = connect(db_path)
    try:
        return {int(r["post_id"]) for r in conn.execute(
            "SELECT post_id FROM post_pool").fetchall()}
    finally:
        conn.close()


POOL_VISIBLE_SQL = (
    "p.status NOT IN ('scheduled','publishing','published','deleting','deleted','rejected') "
    "AND NOT EXISTS (SELECT 1 FROM expand_jobs ej WHERE ej.post_id=p.id "
    "AND ej.status IN ('scheduled','publishing','published'))"
)


def pool_count(db_path) -> int:
    """「已通过」可见数量（排期/发布/被扩展排期消费后自动过滤）。"""
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM post_pool pp JOIN posts p ON p.id=pp.post_id "
            "WHERE " + POOL_VISIBLE_SQL).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


def pool_rows(db_path, q: str = "", limit: int = 500) -> list[dict]:
    """帖子池里的帖子（带扩展发布次数/频道数），原始字段未解析。"""
    conn = connect(db_path)
    try:
        where, args = [], []
        if q:
            like = f"%{q}%"
            try:
                qid = int(q)
            except ValueError:
                qid = -1
            where.append("(p.text LIKE ? OR p.title LIKE ? OR p.author LIKE ? "
                         "OR p.id=?)")
            args += [like, like, like, qid]
        w = (" WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            "SELECT p.id, p.status, p.title, p.text, p.author, p.source_guild, "
            "p.source_url, p.created_at, p.fetched_at, p.scheduled_at, "
            "p.published_at, p.account_uin, p.local_media, p.last_error, "
            "p.violation, p.violation_reason, p.violation_at, p.violation_source, "
            "pp.added_at, pp.added_by, "
            "(SELECT COUNT(*) FROM expand_jobs ej WHERE ej.post_id=p.id) AS expand_jobs, "
            "(SELECT COUNT(*) FROM expand_jobs ej WHERE ej.post_id=p.id "
            " AND ej.status='published') AS expand_published, "
            "(SELECT COUNT(DISTINCT ej.guild_number) FROM expand_jobs ej "
            " WHERE ej.post_id=p.id AND ej.status='published') AS expand_channels, "
            "(SELECT MAX(ej.published_at) FROM expand_jobs ej "
            " WHERE ej.post_id=p.id) AS last_expand_at "
            f"FROM post_pool pp JOIN posts p ON p.id=pp.post_id{w} "
            "ORDER BY pp.added_at DESC, p.id DESC LIMIT ?",
            args + [int(limit)]).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def pool_candidate_rows(db_path, q: str = "", limit: int = 100) -> list[dict]:
    """还没进帖子池的内容库帖子（供「加入帖子池」选择）。"""
    conn = connect(db_path)
    try:
        where = ["p.status IN ('pending','approved','failed','rejected')",
                 "COALESCE(p.violation,0)=0",
                 "NOT EXISTS (SELECT 1 FROM post_pool pp WHERE pp.post_id=p.id)",
                 "p.local_media IS NOT NULL AND p.local_media<>'' AND p.local_media<>'[]'"]
        args: list = []
        if q:
            like = f"%{q}%"
            try:
                qid = int(q)
            except ValueError:
                qid = -1
            where.append("(p.text LIKE ? OR p.title LIKE ? OR p.author LIKE ? "
                         "OR p.id=?)")
            args += [like, like, like, qid]
        rows = conn.execute(
            "SELECT p.id, p.status, p.title, p.text, p.author, p.source_guild, "
            "p.created_at, p.published_at, p.scheduled_at, p.local_media, "
            "p.violation, p.violation_reason, p.violation_at, p.violation_source "
            "FROM posts p WHERE " + " AND ".join(where) +
            " ORDER BY p.id DESC LIMIT ?", args + [int(limit)]).fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


# ---------------- deletion / blacklist ----------------

def delete_channel(db_path, guild_number: str) -> dict:
    """彻底删除频道：频道记录 + 账号加入记录 + 发布/任务记录，并加入删除黑名单，
    以后自动发现不会再把它加回来。"""
    gn = str(guild_number or "").strip()
    conn = connect(db_path)
    try:
        old = conn.execute("SELECT name FROM expand_channels WHERE guild_number=?",
                           (gn,)).fetchone()
        name = (old["name"] if old else "") or ""
        n_mem = conn.execute(
            "DELETE FROM expand_memberships WHERE guild_number=?", (gn,)).rowcount
        n_jobs = conn.execute(
            "DELETE FROM expand_jobs WHERE guild_number=?", (gn,)).rowcount
        n_ch = conn.execute(
            "DELETE FROM expand_channels WHERE guild_number=?", (gn,)).rowcount
        conn.execute(
            "INSERT INTO expand_deleted_channels(guild_number,name,deleted_at) "
            "VALUES(?,?,?) ON CONFLICT(guild_number) DO UPDATE SET "
            "name=excluded.name, deleted_at=excluded.deleted_at",
            (gn, name[:120], now_str()))
        conn.commit()
        return {"guild_number": gn, "channels": n_ch, "memberships": n_mem,
                "jobs": n_jobs}
    finally:
        conn.close()


def deleted_channel_numbers(db_path) -> set[str]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT guild_number FROM expand_deleted_channels").fetchall()
        return {str(r["guild_number"]) for r in rows}
    finally:
        conn.close()


def undelete_channel(db_path, guild_number: str) -> None:
    """手动重新添加频道时解除删除黑名单。"""
    conn = connect(db_path)
    try:
        conn.execute("DELETE FROM expand_deleted_channels WHERE guild_number=?",
                     (str(guild_number),))
        conn.commit()
    finally:
        conn.close()


def stats(db_path) -> dict:
    conn = connect(db_path)
    try:
        def _c(sql, args=()):
            r = conn.execute(sql, args).fetchone()
            return int(r["c"] or 0) if r else 0
        return {
            "channels": _c("SELECT COUNT(*) c FROM expand_channels"),
            "candidate": _c("SELECT COUNT(*) c FROM expand_channels WHERE status='candidate'"),
            "joined_channels": _c("SELECT COUNT(*) c FROM expand_channels WHERE status='joined'"),
            "blocked": _c("SELECT COUNT(*) c FROM expand_channels WHERE status='blocked'"),
            "memberships": _c("SELECT COUNT(*) c FROM expand_memberships WHERE state='joined'"),
            "scheduled": _c("SELECT COUNT(*) c FROM expand_jobs WHERE status='scheduled'"),
            "published": _c("SELECT COUNT(*) c FROM expand_jobs WHERE status='published'"),
            "failed": _c("SELECT COUNT(*) c FROM expand_jobs WHERE status='failed'"),
            "rejected": _c("SELECT COUNT(*) c FROM expand_jobs WHERE status='rejected'"),
            "pool": _c("SELECT COUNT(*) c FROM post_pool pp JOIN posts p ON p.id=pp.post_id "
                       "WHERE " + POOL_VISIBLE_SQL),
        }
    finally:
        conn.close()
