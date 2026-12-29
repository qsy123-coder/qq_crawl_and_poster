# -*- coding: utf-8 -*-
"""tg_feed SQLite 存取：源频道、待审帖、频道、点击事件、运行记录。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS tg_sources(
  channel TEXT PRIMARY KEY,
  name TEXT DEFAULT '',
  chat_id TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1,
  last_msg_id INTEGER DEFAULT 0,
  last_scanned_at TEXT,
  last_error TEXT DEFAULT '',
  created_at TEXT
);

CREATE TABLE IF NOT EXISTS tg_posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_channel TEXT DEFAULT '',
  source_msg_id INTEGER DEFAULT 0,
  content_hash TEXT DEFAULT '',
  caption TEXT DEFAULT '',
  media_json TEXT DEFAULT '[]',
  local_media TEXT DEFAULT '[]',
  tags TEXT DEFAULT '',
  status TEXT DEFAULT 'pending',
  scheduled_at TEXT,
  published_at TEXT,
  published_msg_id TEXT DEFAULT '',
  attempts INTEGER DEFAULT 0,
  last_error TEXT DEFAULT '',
  created_at TEXT,
  created_ts INTEGER DEFAULT 0,
  views INTEGER DEFAULT 0,
  reviewed_at TEXT,
  rejected_at TEXT,
  raw_json TEXT DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tg_source_msg ON tg_posts(source_channel, source_msg_id);
CREATE INDEX IF NOT EXISTS idx_tg_hash ON tg_posts(content_hash);
CREATE INDEX IF NOT EXISTS idx_tg_status ON tg_posts(status);
CREATE INDEX IF NOT EXISTS idx_tg_sched ON tg_posts(status, scheduled_at);

CREATE TABLE IF NOT EXISTS tg_channels(
  username TEXT PRIMARY KEY,
  title TEXT DEFAULT '',
  role TEXT DEFAULT 'main',
  chat_id TEXT DEFAULT '',
  invite_link TEXT DEFAULT '',
  subscribers INTEGER DEFAULT 0,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS tg_clicks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tok TEXT DEFAULT '',
  channel TEXT DEFAULT '',
  post_id INTEGER DEFAULT 0,
  kind TEXT DEFAULT 'click',
  user_id TEXT DEFAULT '',
  ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_tg_clicks_tok ON tg_clicks(tok);
CREATE INDEX IF NOT EXISTS idx_tg_clicks_ts ON tg_clicks(ts);

CREATE TABLE IF NOT EXISTS tg_runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, started_at TEXT, finished_at TEXT, ok INTEGER, detail TEXT
);

CREATE TABLE IF NOT EXISTS tg_settings(
  k TEXT PRIMARY KEY,
  v TEXT
);

CREATE TABLE IF NOT EXISTS tg_discussion_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  post_id INTEGER DEFAULT 0,
  channel_msg_id INTEGER DEFAULT 0,
  group_name TEXT DEFAULT '',
  action TEXT DEFAULT '',
  status TEXT DEFAULT '',
  group_msg_id INTEGER DEFAULT 0,
  detail TEXT DEFAULT '',
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tg_disc_post ON tg_discussion_log(post_id, action);
"""

POST_FIELDS = {
    "caption", "tags", "status", "scheduled_at", "published_at", "published_msg_id",
    "attempts", "last_error", "reviewed_at", "rejected_at", "media_json", "local_media",
    "content_hash", "raw_json", "views",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_json(s: Any, default):
    if isinstance(s, (list, dict)):
        return s
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


class TgStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.Error:
            pass
        self.conn.executescript(SCHEMA)
        try:
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(tg_posts)")}
            if "views" not in cols:
                self.conn.execute("ALTER TABLE tg_posts ADD COLUMN views INTEGER DEFAULT 0")
        except sqlite3.Error:
            pass
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- settings ----------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        r = self.conn.execute("SELECT v FROM tg_settings WHERE k=?", (key,)).fetchone()
        return r["v"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO tg_settings(k, v) VALUES(?,?) "
            "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))
        self.conn.commit()

    # ---------- sources ----------
    def ensure_source(self, channel: str, name: str = "", chat_id: str = "",
                      enabled: bool = True) -> dict:
        channel = channel.strip()
        row = self.conn.execute("SELECT * FROM tg_sources WHERE channel=?", (channel,)).fetchone()
        if row:
            if name or chat_id:
                self.conn.execute(
                    "UPDATE tg_sources SET name=COALESCE(NULLIF(?,''),name), "
                    "chat_id=COALESCE(NULLIF(?,''),chat_id) WHERE channel=?",
                    (name, chat_id, channel))
                self.conn.commit()
            return self.get_source(channel) or {}
        self.conn.execute(
            "INSERT INTO tg_sources(channel, name, chat_id, enabled, created_at) "
            "VALUES(?,?,?,?,?)",
            (channel, name, chat_id, 1 if enabled else 0, now_str()))
        self.conn.commit()
        return self.get_source(channel) or {}

    def get_source(self, channel: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM tg_sources WHERE channel=?", (channel,)).fetchone()
        return dict(r) if r else None

    def list_sources(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM tg_sources ORDER BY enabled DESC, channel ASC").fetchall()
        return [dict(r) for r in rows]

    def delete_source(self, channel: str) -> bool:
        cur = self.conn.execute("DELETE FROM tg_sources WHERE channel=?", (channel,))
        self.conn.commit()
        return cur.rowcount > 0

    def mark_source_scanned(self, channel: str, last_msg_id: int = 0,
                            error: str = "") -> None:
        if error:
            self.conn.execute(
                "UPDATE tg_sources SET last_scanned_at=?, last_error=? WHERE channel=?",
                (now_str(), error[:500], channel))
        else:
            self.conn.execute(
                "UPDATE tg_sources SET last_scanned_at=?, last_error='', "
                "last_msg_id=MAX(last_msg_id, ?) WHERE channel=?",
                (now_str(), int(last_msg_id or 0), channel))
        self.conn.commit()

    # ---------- posts ----------
    def add_post(self, post: dict) -> tuple[int, str]:
        """入库并去重。返回 (post_id, 'inserted'|'duplicate_source'|'duplicate_hash')。"""
        src = str(post.get("source_channel") or "")
        smid = int(post.get("source_msg_id") or 0)
        row = self.conn.execute(
            "SELECT id FROM tg_posts WHERE source_channel=? AND source_msg_id=?",
            (src, smid)).fetchone()
        if row:
            return int(row["id"]), "duplicate_source"
        chash = str(post.get("content_hash") or "")
        if chash:
            row = self.conn.execute(
                "SELECT id FROM tg_posts WHERE content_hash=? LIMIT 1", (chash,)).fetchone()
            if row:
                return int(row["id"]), "duplicate_hash"
        cur = self.conn.execute("""
            INSERT INTO tg_posts(source_channel, source_msg_id, content_hash, caption,
                                 media_json, local_media, tags, status, scheduled_at,
                                 created_at, created_ts, views, raw_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            src, smid, chash, str(post.get("caption") or ""),
            json.dumps(post.get("media") or [], ensure_ascii=False),
            json.dumps(post.get("local_media") or [], ensure_ascii=False),
            str(post.get("tags") or ""),
            str(post.get("status") or "pending"),
            post.get("scheduled_at"),
            now_str(), int(post.get("created_ts") or 0),
            int(post.get("views") or 0),
            json.dumps(post.get("raw") or {}, ensure_ascii=False),
        ))
        self.conn.commit()
        return int(cur.lastrowid), "inserted"

    def get(self, post_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM tg_posts WHERE id=?", (int(post_id),)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["media"] = parse_json(d.get("media_json"), [])
        d["local_media"] = parse_json(d.get("local_media"), [])
        d["raw"] = parse_json(d.get("raw_json"), {})
        return d

    def list_posts(self, status: str | None = None, q: str = "", limit: int = 200,
                   offset: int = 0) -> list[dict]:
        where, args = [], []
        if status and status != "all":
            where.append("status=?")
            args.append(status)
        if q:
            where.append("(caption LIKE ? OR source_channel LIKE ? OR tags LIKE ?)")
            like = f"%{q}%"
            args.extend([like, like, like])
        sql = "SELECT * FROM tg_posts"
        if where:
            sql += " WHERE " + " AND ".join(where)
        if status in ("pending", "approved"):
            sql += " ORDER BY COALESCE(views,0) DESC, COALESCE(created_ts,0) DESC, id ASC LIMIT ? OFFSET ?"
        else:
            sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        args.extend([int(limit), int(offset)])
        out = []
        for r in self.conn.execute(sql, args).fetchall():
            d = dict(r)
            d["media"] = parse_json(d.get("media_json"), [])
            d["local_media"] = parse_json(d.get("local_media"), [])
            out.append(d)
        return out

    def counts(self) -> dict:
        out = {k: 0 for k in ("pending", "approved", "scheduled", "publishing",
                              "published", "failed", "rejected", "all")}
        for r in self.conn.execute("SELECT status, COUNT(*) c FROM tg_posts GROUP BY status"):
            out[r["status"]] = int(r["c"])
            out["all"] += int(r["c"])
        return out

    def update(self, post_id: int, **fields) -> bool:
        sets, args = [], []
        for k, v in fields.items():
            if k not in POST_FIELDS:
                continue
            if k in ("media_json", "local_media", "raw_json") and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            sets.append(f"{k}=?")
            args.append(v)
        if not sets:
            return False
        args.append(int(post_id))
        cur = self.conn.execute(f"UPDATE tg_posts SET {', '.join(sets)} WHERE id=?", args)
        self.conn.commit()
        return cur.rowcount > 0

    def approve(self, post_id: int) -> bool:
        return self.update(post_id, status="approved", reviewed_at=now_str(),
                           rejected_at=None, last_error="")

    def reject(self, post_id: int) -> bool:
        return self.update(post_id, status="rejected", rejected_at=now_str())

    def reset(self, post_id: int) -> bool:
        return self.update(post_id, status="pending", scheduled_at=None,
                           published_at=None, published_msg_id="", last_error="",
                           attempts=0)

    def schedule(self, post_id: int, when: str) -> bool:
        return self.update(post_id, status="scheduled", scheduled_at=when,
                           reviewed_at=now_str(), last_error="")

    def pending_rows(self, limit: int = 100, statuses: tuple = ("pending",)) -> list[dict]:
        """待审/已通过队列：按播放量降序 → 发布时间最新 → id 升序。"""
        marks = ",".join("?" for _ in statuses)
        rows = self.conn.execute(
            f"SELECT * FROM tg_posts WHERE status IN ({marks}) "
            f"ORDER BY COALESCE(views,0) DESC, COALESCE(created_ts,0) DESC, id ASC LIMIT ?",
            (*statuses, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def bulk_approve(self, limit: int = 100, statuses: tuple = ("pending",)) -> int:
        marks = ",".join("?" for _ in statuses)
        cur = self.conn.execute(
            f"UPDATE tg_posts SET status='approved', reviewed_at=?, rejected_at=NULL, last_error='' "
            f"WHERE id IN (SELECT id FROM tg_posts WHERE status IN ({marks}) ORDER BY id ASC LIMIT ?)",
            (now_str(), *statuses, int(limit)))
        self.conn.commit()
        return int(cur.rowcount or 0)

    def due(self, now: str | None = None, limit: int = 10) -> list[dict]:
        now = now or now_str()
        rows = self.conn.execute(
            "SELECT * FROM tg_posts WHERE status='scheduled' AND scheduled_at<=? "
            "ORDER BY scheduled_at ASC, id ASC LIMIT ?", (now, int(limit))).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["media"] = parse_json(d.get("media_json"), [])
            d["local_media"] = parse_json(d.get("local_media"), [])
            out.append(d)
        return out

    def mark_published(self, post_id: int, msg_id: str) -> bool:
        return self.update(post_id, status="published", published_at=now_str(),
                           published_msg_id=str(msg_id), last_error="")

    def mark_failed(self, post_id: int, error: str, retry: bool = True,
                    retry_minutes: int = 10) -> bool:
        p = self.get(post_id)
        if not p:
            return False
        attempts = int(p.get("attempts") or 0) + 1
        if retry:
            from datetime import timedelta
            when = (datetime.now() + timedelta(minutes=max(1, retry_minutes))).strftime(
                "%Y-%m-%d %H:%M:%S")
            return self.update(post_id, status="scheduled", scheduled_at=when,
                               attempts=attempts, last_error=str(error)[:1000])
        return self.update(post_id, status="failed", attempts=attempts,
                           last_error=str(error)[:1000])

    # ---------- runs ----------
    def log_run(self, kind: str, ok: bool, detail: str = "",
                started_at: str = "") -> None:
        self.conn.execute(
            "INSERT INTO tg_runs(kind, started_at, finished_at, ok, detail) VALUES(?,?,?,?,?)",
            (kind, started_at or now_str(), now_str(), 1 if ok else 0, str(detail)[:2000]))
        self.conn.commit()

    def recent_runs(self, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM tg_runs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ---------- discussion ----------
    def discussion_done(self, post_id: int, channel_msg_id: int,
                        action: str = "comment") -> bool:
        r = self.conn.execute(
            "SELECT 1 FROM tg_discussion_log WHERE post_id=? AND channel_msg_id=? "
            "AND action=? AND status='ok' LIMIT 1",
            (int(post_id), int(channel_msg_id), str(action))).fetchone()
        return bool(r)

    def log_discussion(self, post_id: int, channel_msg_id: int, group_name: str,
                       action: str, status: str, group_msg_id: int = 0,
                       detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO tg_discussion_log(post_id, channel_msg_id, group_name, action, "
            "status, group_msg_id, detail, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (int(post_id), int(channel_msg_id), str(group_name), str(action),
             str(status), int(group_msg_id or 0), str(detail)[:500], now_str()))
        self.conn.commit()
