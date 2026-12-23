# -*- coding: utf-8 -*-
"""排期超时未发布提醒：overdue_posts / _row_overdue。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from qq_feed.store import Store
from qq_feed import web as webmod


class TestOverdue(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqoverdue_"))
        self.store = Store(self.tmp / "t.db")
        self.now = datetime(2026, 12, 16, 14, 10, 0)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, key, status, scheduled_at=None, account="1420286242", err=""):
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,text,status,scheduled_at,"
            "account_uin,last_error) VALUES(?,?,?,?,?,?,?)",
            (key, "", key, status, scheduled_at, account, err))
        self.store.conn.commit()

    def test_overdue_lists_only_late_unpublished(self):
        # 超过 60 秒仍未发：提醒
        self.add("late", "scheduled", "2026-12-16 13:01:12", err="发布失败，15 分钟后重试(2/3)")
        # 刚过时间还在 60 秒宽限内：不提醒
        self.add("grace", "scheduled", "2026-12-16 14:09:40")
        # 未来排期：不提醒
        self.add("future", "scheduled", "2026-12-16 15:22:41")
        # 已发布：不提醒
        self.add("done", "published", "2026-12-16 13:00:00")
        # 永久失败：提醒
        self.add("failed", "failed", "2026-12-16 12:30:00", err="失败原因")
        # 曾发布失败、已排到 15 分钟后重试：也要提醒
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,text,status,scheduled_at,"
            "account_uin,last_error,attempts) VALUES(?,?,?,?,?,?,?,?)",
            ("retry", "", "retry", "scheduled", "2026-12-16 14:25:00",
             "1420286242", "发布失败，15 分钟后重试(1/3)：timeout", 1))
        self.store.conn.commit()
        out = webmod.overdue_posts(self.store, now_local=self.now)
        keys = [r["text"] for r in out]
        self.assertEqual(keys, ["failed", "late", "retry"])
        late = next(r for r in out if r["text"] == "late")
        self.assertEqual(late["id"], 1)
        self.assertEqual(late["overdue_seconds"], 4128)
        self.assertIn("重试", late["last_error"])

    def test_post_json_overdue_flag(self):
        now_local = datetime.now()
        old = (now_local - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
        fut = (now_local + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
        self.add("a", "scheduled", old)
        self.add("b", "scheduled", fut)
        rows = self.store.conn.execute(
            "SELECT * FROM posts ORDER BY id").fetchall()
        cfg = {"storage": {"media_dir": str(self.tmp / "media")}}
        pa = webmod.post_json(cfg, dict(rows[0]))
        pb = webmod.post_json(cfg, dict(rows[1]))
        self.assertTrue(pa["overdue"])
        self.assertFalse(pb["overdue"])


if __name__ == "__main__":
    unittest.main()
