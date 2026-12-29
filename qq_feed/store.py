# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_key      TEXT UNIQUE NOT NULL,
  content_hash    TEXT,
  source_guild    TEXT,
  source_url      TEXT,
  author          TEXT,
  author_id       TEXT,
  section         TEXT,
  title           TEXT,
  text            TEXT,
  images_json     TEXT,
  videos_json     TEXT,
  local_media     TEXT,
  like_count      INTEGER DEFAULT 0,
  comment_count   INTEGER DEFAULT 0,
  view_count      INTEGER DEFAULT 0,
  collect_count   INTEGER DEFAULT 0,
  created_at      TEXT,
  created_ts      INTEGER DEFAULT 0,
  fetched_at      TEXT,
  status          TEXT DEFAULT 'pending',
  scheduled_at    TEXT,
  published_at    TEXT,
  target_feed_id  TEXT,
  attempts        INTEGER DEFAULT 0,
  last_error      TEXT,
  raw_json        TEXT,
  publish_section TEXT,
  reviewed_at     TEXT,
  rejected_at     TEXT,
  deleted_at      TEXT,
  target_poster_id TEXT,
  account_uin     TEXT,
  pinned          INTEGER DEFAULT 0,
  violation       INTEGER DEFAULT 0,
  violation_reason TEXT,
  violation_at    TEXT,
  violation_source TEXT,
  feed_poster_id  TEXT,
  feed_create_time TEXT,
  feed_guild_id   TEXT,
  feed_channel_id TEXT,
  violation_checked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status);
CREATE INDEX IF NOT EXISTS idx_posts_sched  ON posts(status, scheduled_at);

CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, started_at TEXT, finished_at TEXT, ok INTEGER, detail TEXT
);

CREATE TABLE IF NOT EXISTS settings(
  k TEXT PRIMARY KEY,
  v TEXT
);

CREATE TABLE IF NOT EXISTS publish_risk_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT, op_day TEXT, kind TEXT, account_uin TEXT, detail TEXT, stage INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_risk_ts ON publish_risk_events(ts);

-- 共享帖子池：发布台和频道扩展共用同一份池子（post_id 指向 posts.id）
CREATE TABLE IF NOT EXISTS post_pool(
  post_id INTEGER PRIMARY KEY,
  added_at TEXT,
  added_by TEXT DEFAULT 'manual'
);

-- 创建频道后接入的附加发布目标（主频道仍来自 config.yaml target）
CREATE TABLE IF NOT EXISTS publish_targets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  guild_number TEXT UNIQUE NOT NULL,
  guild_id TEXT,
  name TEXT,
  share_url TEXT,
  owner_uin TEXT,
  section TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1,
  created_at TEXT,
  updated_at TEXT
);

-- 每条帖子 × 每个发布目标的排期快照与发布结果
CREATE TABLE IF NOT EXISTS post_target_results(
  post_id INTEGER NOT NULL,
  guild_number TEXT NOT NULL,
  guild_id TEXT,
  name TEXT,
  is_main INTEGER DEFAULT 0,
  status TEXT DEFAULT 'pending',
  account_uin TEXT,
  target_feed_id TEXT,
  target_poster_id TEXT,
  feed_create_time TEXT,
  feed_poster_id TEXT,
  feed_guild_id TEXT,
  feed_channel_id TEXT,
  attempts INTEGER DEFAULT 0,
  last_error TEXT,
  published_at TEXT,
  updated_at TEXT,
  PRIMARY KEY(post_id, guild_number)
);
CREATE INDEX IF NOT EXISTS idx_ptr_status ON post_target_results(status);
CREATE INDEX IF NOT EXISTS idx_ptr_guild ON post_target_results(guild_number);
"""

# 老库补列：CREATE TABLE 已包含，迁移只处理已存在的表
_MIGRATE_COLUMNS = {
    "publish_section": "TEXT",
    "reviewed_at": "TEXT",
    "rejected_at": "TEXT",
    "deleted_at": "TEXT",
    "target_poster_id": "TEXT",
    "account_uin": "TEXT",
    "pinned": "INTEGER DEFAULT 0",
    "violation": "INTEGER DEFAULT 0",
    "violation_reason": "TEXT",
    "violation_at": "TEXT",
    "violation_source": "TEXT",
    "feed_poster_id": "TEXT",
    "feed_create_time": "TEXT",
    "feed_guild_id": "TEXT",
    "feed_channel_id": "TEXT",
    "violation_checked_at": "TEXT",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# 列表排序白名单：值直接拼进 ORDER BY，只能来自这里
_SORTS = {
    "newest": "id DESC",
    "oldest": "id ASC",
    "scheduled_asc": ("CASE WHEN scheduled_at IS NULL OR scheduled_at='' THEN 1 ELSE 0 END, "
                      "scheduled_at ASC, id ASC"),
    "scheduled_desc": ("CASE WHEN scheduled_at IS NULL OR scheduled_at='' THEN 1 ELSE 0 END, "
                       "scheduled_at DESC, id DESC"),
    "published_desc": ("CASE WHEN published_at IS NULL OR published_at='' THEN 1 ELSE 0 END, "
                       "published_at DESC, id DESC"),
    "published_asc": ("CASE WHEN published_at IS NULL OR published_at='' THEN 1 ELSE 0 END, "
                      "published_at ASC, id ASC"),
    "created_desc": ("CASE WHEN created_at IS NULL OR created_at='' THEN 1 ELSE 0 END, "
                     "created_at DESC, id DESC"),
    "created_asc": ("CASE WHEN created_at IS NULL OR created_at='' THEN 1 ELSE 0 END, "
                    "created_at ASC, id ASC"),
}


class Store:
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
        self.conn.commit()
        self._migrate()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(posts)")}
        for name, typ in _MIGRATE_COLUMNS.items():
            if name not in cols:
                self.conn.execute(f"ALTER TABLE posts ADD COLUMN {name} {typ}")
        self.conn.commit()

    # ---------- posts ----------
    def upsert_post(self, post: dict) -> bool:
        """返回 True 表示新插入。"""
        cur = self.conn.execute("SELECT id FROM posts WHERE source_key=?", (post["source_key"],))
        if cur.fetchone():
            return False
        self.conn.execute("""
            INSERT INTO posts(source_key, content_hash, source_guild, source_url, author, author_id,
                              section, title, text, images_json, videos_json, local_media,
                              like_count, comment_count, view_count, collect_count,
                              created_at, created_ts, fetched_at, status, raw_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)
        """, (
            post["source_key"], post.get("content_hash"), post.get("source_guild"), post.get("source_url"),
            post.get("author"), post.get("author_id"), post.get("section"), post.get("title"),
            post.get("text"), json.dumps(post.get("images") or [], ensure_ascii=False),
            json.dumps(post.get("videos") or [], ensure_ascii=False),
            json.dumps(post.get("local_media") or [], ensure_ascii=False),
            post.get("like_count", 0), post.get("comment_count", 0), post.get("view_count", 0),
            post.get("collect_count", 0), post.get("created_at"), post.get("created_ts", 0),
            now_str(), json.dumps(post.get("raw"), ensure_ascii=False),
        ))
        self.conn.commit()
        return True

    def set_media(self, post_id: int, media: list[str]) -> None:
        self.conn.execute("UPDATE posts SET local_media=? WHERE id=?",
                          (json.dumps(media, ensure_ascii=False), post_id))
        self.conn.commit()

    def get(self, post_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT p.*, EXISTS(SELECT 1 FROM post_pool pp WHERE pp.post_id=p.id) AS in_pool "
            "FROM posts p WHERE p.id=?", (post_id,)).fetchone()
        return dict(row) if row else None

    def pending(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status IN ('pending','approved') "
            "ORDER BY created_ts ASC, id ASC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def scheduled_all(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' ORDER BY scheduled_at ASC").fetchall()
        return [dict(r) for r in rows]

    def scheduled(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' ORDER BY scheduled_at ASC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def overdue_before(self, cutoff: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' AND scheduled_at < ? "
            "ORDER BY scheduled_at ASC", (cutoff,)).fetchall()
        return [dict(r) for r in rows]

    def due(self, now: str, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' AND scheduled_at<=? "
            "ORDER BY scheduled_at ASC LIMIT ?", (now, limit)).fetchall()
        return [dict(r) for r in rows]

    def _win(self, window) -> tuple[str, str]:
        if window:
            return str(window[0]), str(window[1])
        from . import opday
        return opday.DEFAULT_START, opday.DEFAULT_END

    def count_today(self, day: str, uin: str | None = None, window=None) -> int:
        """运营日 day 已发布条数（窗口按 daily_window，跨零点算前一天）。"""
        from . import opday
        lo, hi = opday.day_range_str(day, *self._win(window))
        if uin:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE status='published' AND "
                "published_at>=? AND published_at<? AND account_uin=?",
                (lo, hi, uin)).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE status='published' AND "
                "published_at>=? AND published_at<?", (lo, hi)).fetchone()
        return row["c"]

    def count_day(self, day: str, uin: str | None = None, window=None) -> int:
        """运营日 day 已发布 + 已排期的总量；给了 uin 就只算这个号。"""
        from . import opday
        lo, hi = opday.day_range_str(day, *self._win(window))
        if uin:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE account_uin=? AND ("
                "(status='published' AND published_at>=? AND published_at<?) OR "
                "(status='scheduled' AND scheduled_at>=? AND scheduled_at<?))",
                (uin, lo, hi, lo, hi)).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE "
                "(status='published' AND published_at>=? AND published_at<?) OR "
                "(status='scheduled' AND scheduled_at>=? AND scheduled_at<?)",
                (lo, hi, lo, hi)).fetchone()
        return row["c"]

    def get_by_source_key(self, source_key: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM posts WHERE source_key=?",
                                (source_key,)).fetchone()
        return dict(row) if row else None

    def exists(self, source_key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM posts WHERE source_key=?",
                                 (source_key,)).fetchone() is not None

    def last_published_at(self, uin: str | None = None) -> str | None:
        vals: list[str] = []
        if uin:
            row = self.conn.execute(
                "SELECT MAX(published_at) m FROM posts WHERE status='published' "
                "AND account_uin=?", (uin,)).fetchone()
            if row and row["m"]:
                vals.append(row["m"])
            try:
                row2 = self.conn.execute(
                    "SELECT MAX(published_at) m FROM post_target_results "
                    "WHERE status='published' AND account_uin=?", (uin,)).fetchone()
                if row2 and row2["m"]:
                    vals.append(row2["m"])
            except sqlite3.Error:
                pass
        else:
            row = self.conn.execute(
                "SELECT MAX(published_at) m FROM posts WHERE status='published'").fetchone()
            if row and row["m"]:
                vals.append(row["m"])
            try:
                row2 = self.conn.execute(
                    "SELECT MAX(published_at) m FROM post_target_results "
                    "WHERE status='published'").fetchone()
                if row2 and row2["m"]:
                    vals.append(row2["m"])
            except sqlite3.Error:
                pass
        return max(vals) if vals else None

    def last_publish_at(self) -> str | None:
        row = self.conn.execute(
            "SELECT MAX(COALESCE(published_at, scheduled_at)) m FROM posts "
            "WHERE status IN ('published','scheduled')").fetchone()
        return row["m"] if row and row["m"] else None

    def set_scheduled(self, post_id: int, when: str, account_uin: str | None = None) -> None:
        if account_uin is not None:
            self.conn.execute(
                "UPDATE posts SET status='scheduled', scheduled_at=?, "
                "account_uin=COALESCE(NULLIF(?,''), account_uin) WHERE id=?",
                (when, account_uin, post_id))
        else:
            self.conn.execute("UPDATE posts SET status='scheduled', scheduled_at=? WHERE id=?",
                              (when, post_id))
        self.conn.commit()

    def set_account(self, post_id: int, uin: str) -> None:
        self.conn.execute("UPDATE posts SET account_uin=? WHERE id=?", (uin, post_id))
        self.conn.commit()

    def set_pinned(self, post_id: int, pinned: bool = True) -> None:
        """手动指定时间的排期钉住，自动重排不再动它。"""
        self.conn.execute("UPDATE posts SET pinned=? WHERE id=?",
                          (1 if pinned else 0, post_id))
        self.conn.commit()

    def mark_published(self, post_id: int, target_feed_id: str = "",
                       target_poster_id: str = "", account_uin: str = "",
                       feed_create_time: str = "", feed_poster_id: str = "",
                       feed_guild_id: str = "", feed_channel_id: str = "") -> None:
        self.conn.execute(
            "UPDATE posts SET status='published', published_at=?, "
            "target_feed_id=COALESCE(NULLIF(?,''), target_feed_id), "
            "target_poster_id=COALESCE(NULLIF(?,''), target_poster_id), "
            "account_uin=COALESCE(NULLIF(?,''), account_uin), "
            "feed_create_time=COALESCE(NULLIF(?,''), feed_create_time), "
            "feed_poster_id=COALESCE(NULLIF(?,''), feed_poster_id), "
            "feed_guild_id=COALESCE(NULLIF(?,''), feed_guild_id), "
            "feed_channel_id=COALESCE(NULLIF(?,''), feed_channel_id), "
            "violation=0, violation_reason=NULL, violation_at=NULL, "
            "violation_source=NULL, violation_checked_at=NULL, "
            "last_error=NULL WHERE id=?",
            (now_str(), target_feed_id, target_poster_id, account_uin,
             feed_create_time, feed_poster_id, feed_guild_id, feed_channel_id,
             post_id))
        self.conn.execute(
            "INSERT OR IGNORE INTO post_pool(post_id, added_at, added_by) VALUES(?,?,?)",
            (int(post_id), now_str(), "publish"))
        self.conn.commit()

    def mark_failed_violation(self, post_id: int, error: str,
                              source: str = "publish") -> None:
        row = self.conn.execute("SELECT attempts FROM posts WHERE id=?", (post_id,)).fetchone()
        attempts = (row["attempts"] if row else 0) + 1
        now = now_str()
        self.conn.execute(
            "UPDATE posts SET attempts=?, last_error=?, status='failed', "
            "violation=1, violation_reason=?, violation_at=?, violation_source=? WHERE id=?",
            (attempts, str(error)[:2000], str(error)[:500], now, source, post_id))
        self.conn.commit()

    def set_violation(self, post_id: int, reason: str, source: str = "manual") -> None:
        self.conn.execute(
            "UPDATE posts SET violation=1, violation_reason=?, violation_at=?, "
            "violation_source=? WHERE id=?",
            (str(reason)[:500], now_str(), source, int(post_id)))
        self.conn.commit()

    def clear_violation(self, post_id: int) -> None:
        self.conn.execute(
            "UPDATE posts SET violation=0, violation_reason=NULL, violation_at=NULL, "
            "violation_source=NULL WHERE id=?", (int(post_id),))
        self.conn.commit()

    def mark_failed(self, post_id: int, error: str, retry: bool = True) -> None:
        row = self.conn.execute("SELECT attempts FROM posts WHERE id=?", (post_id,)).fetchone()
        attempts = (row["attempts"] if row else 0) + 1
        status = "scheduled" if retry else "failed"
        self.conn.execute(
            "UPDATE posts SET attempts=?, last_error=?, status=? WHERE id=?",
            (attempts, error[:2000], status, post_id))
        self.conn.commit()

    def unschedule_all(self, clear_account: bool = False) -> int:
        if clear_account:
            cur = self.conn.execute(
                "UPDATE posts SET status='pending', scheduled_at=NULL, account_uin=NULL "
                "WHERE status='scheduled'")
        else:
            cur = self.conn.execute(
                "UPDATE posts SET status='pending', scheduled_at=NULL WHERE status='scheduled'")
        self.conn.commit()
        return cur.rowcount

    def reset(self, post_id: int) -> None:
        self.conn.execute(
            "UPDATE posts SET status='pending', scheduled_at=NULL, published_at=NULL, "
            "attempts=0, last_error=NULL, pinned=0 WHERE id=?", (post_id,))
        # 回到待审就不再是「已通过」
        self.conn.execute("DELETE FROM post_pool WHERE post_id=?", (int(post_id),))
        self.conn.execute("DELETE FROM post_target_results WHERE post_id=?", (int(post_id),))
        self.conn.commit()

    def list(self, status: str | None = None, limit: int = 30) -> list[dict]:
        if status:
            rows = self.conn.execute(
                "SELECT id,source_key,author,section,substr(text,1,60) t,status,scheduled_at,"
                "published_at,attempts,created_at FROM posts WHERE status=? "
                "ORDER BY id DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT id,source_key,author,section,substr(text,1,60) t,status,scheduled_at,"
                "published_at,attempts,created_at FROM posts ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        rows = self.conn.execute("SELECT status, COUNT(*) c FROM posts GROUP BY status").fetchall()
        return {r["status"]: r["c"] for r in rows}

    def _has_expand_jobs(self) -> bool:
        try:
            return self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='expand_jobs'"
            ).fetchone() is not None
        except Exception:
            return False

    def _pool_visible_sql(self, alias: str = "posts") -> str:
        """「已通过」可见条件：未排期/发布，且没有被扩展排期消费。"""
        cond = (f"{alias}.status NOT IN "
                "('scheduled','publishing','published','deleting','deleted','rejected')")
        if self._has_expand_jobs():
            cond += (f" AND NOT EXISTS (SELECT 1 FROM expand_jobs ej "
                     f"WHERE ej.post_id={alias}.id AND ej.status IN "
                     "('scheduled','publishing','published'))")
        return cond

    # ---------- 管理台 ----------
    def _post_filters(self, status: str | None = None, q: str | None = None,
                      account: str | None = None, unassigned: bool = False,
                      source: str | None = None, kind: str | None = None,
                      sources: list[str] | None = None) -> tuple[str, list]:
        where, args = [], []
        if status == "pool":
            # 已通过：池子里且尚未排期/发布（一键排期后从这里过滤掉）
            where.append("id IN (SELECT post_id FROM post_pool) AND "
                         + self._pool_visible_sql("posts"))
        elif status:
            where.append("status=?")
            args.append(status)
        if q:
            like = f"%{q}%"
            parts = ["text LIKE ?", "author LIKE ?", "section LIKE ?", "source_guild LIKE ?"]
            args += [like] * 4
            if sources:
                parts.append("source_guild IN (" + ",".join("?" * len(sources)) + ")")
                args += sources
            where.append("(" + " OR ".join(parts) + ")")
        if account:
            where.append("account_uin=?")
            args.append(account)
        elif unassigned:
            where.append("(account_uin IS NULL OR account_uin='')")
        if source:
            where.append("source_guild=?")
            args.append(source)
        elif kind == "douyin":
            where.append("source_guild LIKE 'douyin:%'")
        elif kind == "qq":
            where.append("(source_guild IS NOT NULL AND source_guild!='' "
                         "AND source_guild NOT LIKE 'douyin:%')")
        w = (" WHERE " + " AND ".join(where)) if where else ""
        return w, args

    def list_page(self, status: str | None = None, q: str | None = None,
                  page: int = 1, per: int = 20,
                  account: str | None = None, unassigned: bool = False,
                  source: str | None = None, kind: str | None = None,
                  sources: list[str] | None = None,
                  sort: str = "newest") -> tuple[list[dict], int]:
        w, args = self._post_filters(status, q, account, unassigned, source, kind, sources)
        order = _SORTS.get(sort or "newest", _SORTS["newest"])
        total = self.conn.execute(f"SELECT COUNT(*) c FROM posts{w}", args).fetchone()["c"]
        rows = self.conn.execute(
            f"SELECT posts.*, EXISTS(SELECT 1 FROM post_pool pp WHERE pp.post_id=posts.id) "
            f"AS in_pool FROM posts{w} ORDER BY {order} LIMIT ? OFFSET ?",
            args + [per, (page - 1) * per]).fetchall()
        return [dict(r) for r in rows], total

    def source_counts(self, status: str | None = None, q: str | None = None,
                      account: str | None = None, unassigned: bool = False,
                      sources: list[str] | None = None) -> dict[str, int]:
        """当前 状态/搜索/账号 条件下，每个来源各有多少条（不受来源筛选影响）。"""
        w, args = self._post_filters(status, q, account, unassigned, sources=sources)
        rows = self.conn.execute(
            f"SELECT COALESCE(source_guild,'') s, COUNT(*) c FROM posts{w} "
            "GROUP BY COALESCE(source_guild,'')", args).fetchall()
        return {r["s"]: r["c"] for r in rows}

    def counts(self, account: str | None = None, unassigned: bool = False) -> dict:
        if account:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) c FROM posts WHERE account_uin=? GROUP BY status",
                (account,)).fetchall()
            pool_c = self.conn.execute(
                "SELECT COUNT(*) c FROM post_pool pp JOIN posts p ON p.id=pp.post_id "
                "WHERE p.account_uin=? AND " + self._pool_visible_sql("p"),
                (account,)).fetchone()["c"]
        elif unassigned:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) c FROM posts WHERE account_uin IS NULL OR "
                "account_uin='' GROUP BY status").fetchall()
            pool_c = self.conn.execute(
                "SELECT COUNT(*) c FROM post_pool pp JOIN posts p ON p.id=pp.post_id "
                "WHERE (p.account_uin IS NULL OR p.account_uin='') AND "
                + self._pool_visible_sql("p")).fetchone()["c"]
        else:
            rows = self.conn.execute(
                "SELECT status, COUNT(*) c FROM posts GROUP BY status").fetchall()
            pool_c = self.conn.execute(
                "SELECT COUNT(*) c FROM post_pool pp JOIN posts p ON p.id=pp.post_id "
                "WHERE " + self._pool_visible_sql("p")).fetchone()["c"]
        out = {r["status"]: r["c"] for r in rows}
        out["pool"] = int(pool_c or 0)
        return out

    def update_fields(self, post_id: int, **fields) -> None:
        allowed = {"text", "local_media", "publish_section", "title", "account_uin"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        cols = ", ".join(f"{k}=?" for k in sets)
        self.conn.execute(f"UPDATE posts SET {cols} WHERE id=?", (*sets.values(), post_id))
        self.conn.commit()

    def approve_to_pool(self, post_id: int) -> None:
        """通过审核：只进入共享「已通过」池（status=approved），不立刻排主频道。"""
        now = now_str()
        self.conn.execute(
            "UPDATE posts SET status='approved', scheduled_at=NULL, reviewed_at=?, "
            "rejected_at=NULL, pinned=0, last_error=NULL WHERE id=?",
            (now, int(post_id)))
        self.conn.execute(
            "INSERT OR IGNORE INTO post_pool(post_id, added_at, added_by) VALUES(?,?,?)",
            (int(post_id), now, "approve"))
        # 重新进入池子后，下次排期按当时启用的目标重新做快照
        self.conn.execute("DELETE FROM post_target_results WHERE post_id=?", (int(post_id),))
        self.conn.commit()

    def approve(self, post_id: int, when: str, account_uin: str = "") -> None:
        self.conn.execute(
            "UPDATE posts SET status='scheduled', scheduled_at=?, reviewed_at=?, "
            "account_uin=COALESCE(NULLIF(?,''), account_uin), "
            "last_error=NULL WHERE id=?", (when, now_str(), account_uin, post_id))
        # 通过审核的帖子自动进入共享帖子池（发布台/频道扩展共用）
        self.conn.execute(
            "INSERT OR IGNORE INTO post_pool(post_id, added_at, added_by) VALUES(?,?,?)",
            (int(post_id), now_str(), "approve"))
        self.conn.commit()

    def reject(self, post_id: int) -> None:
        self.conn.execute(
            "UPDATE posts SET status='rejected', rejected_at=?, scheduled_at=NULL, pinned=0 "
            "WHERE id=?", (now_str(), post_id))
        self.conn.execute("DELETE FROM post_pool WHERE post_id=?", (int(post_id),))
        self.conn.execute("DELETE FROM post_target_results WHERE post_id=?", (int(post_id),))
        self.conn.commit()

    def set_target_meta(self, post_id: int, feed_id: str, poster_id: str) -> None:
        self.conn.execute(
            "UPDATE posts SET target_feed_id=?, target_poster_id=? WHERE id=?",
            (feed_id, poster_id, post_id))
        self.conn.commit()

    def fill_target_poster(self, poster_id: str) -> int:
        cur = self.conn.execute(
            "UPDATE posts SET target_poster_id=? WHERE status IN ('published','deleted') "
            "AND (target_poster_id IS NULL OR target_poster_id='')", (poster_id,))
        self.conn.commit()
        return cur.rowcount

    def published_missing_feed(self, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM posts WHERE status='published' "
            "AND (target_feed_id IS NULL OR target_feed_id='') ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def mark_deleting(self, post_id: int) -> None:
        self.conn.execute("UPDATE posts SET status='deleting' WHERE id=?", (post_id,))
        self.conn.commit()

    def set_status(self, post_id: int, status: str) -> None:
        self.conn.execute("UPDATE posts SET status=? WHERE id=?", (status, post_id))
        self.conn.commit()

    def mark_deleted(self, post_id: int) -> None:
        self.conn.execute(
            "UPDATE posts SET status='deleted', deleted_at=?, last_error=NULL WHERE id=?",
            (now_str(), post_id))
        self.conn.execute("DELETE FROM post_pool WHERE post_id=?", (int(post_id),))
        self.conn.commit()

    def set_error(self, post_id: int, error: str) -> None:
        self.conn.execute("UPDATE posts SET last_error=? WHERE id=?",
                          (error[:2000], post_id))
        self.conn.commit()

    def set_publishing(self, post_id: int) -> None:
        self.conn.execute("UPDATE posts SET status='publishing' WHERE id=?", (post_id,))
        self.conn.commit()

    def recover_stale(self, minutes: int = 5) -> int:
        """服务重启后，把卡在 publishing 的条目放回队列。"""
        cutoff = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = self.conn.execute(
            "UPDATE posts SET status='scheduled', scheduled_at=COALESCE(scheduled_at, ?) "
            "WHERE status='publishing'", (cutoff,))
        self.conn.commit()
        return cur.rowcount

    def set_attempts(self, post_id: int, attempts: int) -> None:
        self.conn.execute("UPDATE posts SET attempts=? WHERE id=?", (attempts, post_id))
        self.conn.commit()

    # ---------- settings ----------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        return row["v"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, value))
        self.conn.commit()

    # ---------- runs ----------
    def start_run(self, kind: str) -> int:
        cur = self.conn.execute("INSERT INTO runs(kind,started_at,ok) VALUES(?,?,0)",
                                (kind, now_str()))
        self.conn.commit()
        return cur.lastrowid

    def end_run(self, run_id: int, ok: bool, detail: str = "") -> None:
        self.conn.execute("UPDATE runs SET finished_at=?, ok=?, detail=? WHERE id=?",
                          (now_str(), 1 if ok else 0, detail[:2000], run_id))
        self.conn.commit()

    # ---------- 风控事件 ----------
    def add_risk_event(self, kind: str, detail: str = "", account_uin: str = "",
                       stage: int = 0, ts: str | None = None) -> int:
        from . import opday
        ts = ts or now_str()
        try:
            od = opday.op_day_str(datetime.strptime(ts, "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            od = ts[:10]
        cur = self.conn.execute(
            "INSERT INTO publish_risk_events(ts, op_day, kind, account_uin, detail, stage) "
            "VALUES(?,?,?,?,?,?)",
            (ts, od, kind, account_uin or "", (detail or "")[:1000], int(stage or 0)))
        self.conn.commit()
        return int(cur.lastrowid)

    def risk_events(self, day: str | None = None, kind: str | None = None,
                    account_uin: str | None = None, limit: int = 50) -> list[dict]:
        where, args = [], []
        if day:
            where.append("op_day=?")
            args.append(day)
        if kind:
            where.append("kind=?")
            args.append(kind)
        if account_uin:
            where.append("account_uin=?")
            args.append(account_uin)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self.conn.execute(
            f"SELECT * FROM publish_risk_events{w} ORDER BY id DESC LIMIT ?",
            (*args, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def count_risk_events(self, day: str, kind: str,
                          account_uin: str | None = None) -> int:
        if account_uin:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM publish_risk_events WHERE op_day=? AND kind=? "
                "AND account_uin=?", (day, kind, account_uin)).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) c FROM publish_risk_events WHERE op_day=? AND kind=?",
                (day, kind)).fetchone()
        return int(row["c"] if row else 0)

    def recent_risk_event(self, kind: str, account_uin: str,
                          since_ts: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM publish_risk_events WHERE kind=? AND account_uin=? "
            "AND ts>=? ORDER BY id DESC LIMIT 1",
            (kind, account_uin or "", since_ts)).fetchone()
        return dict(row) if row else None

    def prune_risk_events(self, days: int = 90) -> int:
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.conn.execute("DELETE FROM publish_risk_events WHERE ts<?", (cutoff,))
        self.conn.commit()
        return cur.rowcount

    def close(self) -> None:
        self.conn.close()
