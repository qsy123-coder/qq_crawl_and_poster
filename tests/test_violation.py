# -*- coding: utf-8 -*-
"""Violation detection / marking tests."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from qq_feed import expand as expandmod
from qq_feed import expand_store as es
from qq_feed import merged_web  # noqa: F401  (keep module import order stable)
from qq_feed import violation as violmod
from qq_feed.store import Store


def _make_image(path: str) -> None:
    from PIL import Image
    im = Image.new("RGB", (320, 320), (120, 140, 160))
    im.save(path, "JPEG", quality=80)


class TestViolationText(unittest.TestCase):
    def test_matches_violation_messages(self):
        for s in ("帖子违规", "内容违规，已被屏蔽", "违反平台规则",
                  "审核未通过", "已被平台屏蔽", "涉嫌违规内容"):
            self.assertTrue(violmod.is_violation_text(s), s)
        for s in ("发布成功", "暂无发帖权限", "点击发表超时", "", None):
            self.assertFalse(violmod.is_violation_text(s), s)

    def test_detail_and_publish_response_parsing(self):
        detail_resp = {
            "retcode": 0,
            "data": {
                "feed_violation_reason": "违反平台规则",
                "feed": {
                    "id": "B_xxx",
                    "feed_violation_type": 1,
                    "feed_violation_text": "由用户反馈并经平台审核，你的帖子涉嫌违反平台规则内容，已被平台屏蔽",
                    "feed_risk_info": {"risk_content": None, "declaration_type": 0},
                },
            },
        }
        self.assertIn("违反平台规则", violmod.detail_violation_reason(detail_resp))
        self.assertIn("违反平台规则", violmod.response_violation_reason(detail_resp))
        normal = {"retcode": 0, "data": {"feed_violation_reason": "",
                                         "feed": {"feed_violation_type": None,
                                                  "feed_violation_text": None,
                                                  "feed_risk_info": {"risk_content": None}}}}
        self.assertEqual(violmod.detail_violation_reason(normal), "")
        ret_err = {"retcode": 10015, "message": "内容违规，禁止发布"}
        self.assertIn("内容违规", violmod.response_violation_reason(ret_err))


class TestViolationStorage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dbp = str(Path(self.tmp.name) / "t.db")
        self.store = Store(self.dbp)
        es.ensure_schema(self.dbp)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        self.tmp.cleanup()

    def _add_post(self, text="hello"):
        cur = self.store.conn.execute(
            "INSERT INTO posts(source_key,title,text,status,local_media) "
            "VALUES(?,?,?,?,?)",
            (f"k{self.store.conn.total_changes}{text}", text, text, "pending", "[]"))
        self.store.conn.commit()
        return int(cur.lastrowid)

    def test_mark_failed_violation_and_mark_published_clears(self):
        pid = self._add_post("违规内容")
        self.store.mark_failed_violation(pid, "violation: 内容违规")
        row = self.store.get(pid)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(int(row["violation"]), 1)
        self.assertIn("内容违规", row["violation_reason"])
        self.assertEqual(row["violation_source"], "publish")
        self.assertGreaterEqual(int(row["attempts"]), 1)

        self.store.mark_published(pid, "B_feed", "144", "1420286242",
                                  feed_create_time="1797000000",
                                  feed_guild_id="7276701783484492",
                                  feed_channel_id="736154998")
        row = self.store.get(pid)
        self.assertEqual(row["status"], "published")
        self.assertEqual(int(row["violation"] or 0), 0)
        self.assertEqual(row["feed_create_time"], "1797000000")
        self.assertEqual(row["feed_channel_id"], "736154998")

    def test_expand_job_violation_and_pool_eligibility(self):
        pid = self._add_post("bad post")
        img = str(Path(self.tmp.name) / "a.jpg")
        _make_image(img)
        self.store.conn.execute("UPDATE posts SET local_media=? WHERE id=?",
                                (json.dumps([img]), pid))
        self.store.conn.commit()
        jid = es.create_job(self.dbp, pid, "pd0001", "1420286242")
        es.update_job(self.dbp, jid, status="published", target_feed_id="B_x")
        es.update_job(self.dbp, jid, status="failed", violation=1,
                      violation_reason="违反平台规则", violation_source="publish")
        job = es.get_job(self.dbp, jid)
        self.assertEqual(int(job["violation"]), 1)
        self.assertEqual(job["violation_reason"], "违反平台规则")

        # pool_list marks violation as ineligible
        self.store.conn.execute(
            "INSERT OR IGNORE INTO post_pool(post_id,added_at,added_by) VALUES(?,?,?)",
            (pid, "2026-12-22 10:00:00", "test"))
        self.store.conn.execute("UPDATE posts SET status='approved', violation=1, "
                                "violation_reason='违反平台规则' WHERE id=?", (pid,))
        self.store.conn.commit()
        rows = expandmod.pool_list(self.dbp)
        row = next(x for x in rows if x["id"] == pid)
        self.assertTrue(row["violation"])
        self.assertFalse(row["eligible"])
        self.assertIn("违规", row["ineligible_reason"])

        # pick_content_post must not select violating posts
        self.assertIsNone(expandmod.pick_content_post(self.dbp, "pd0001"))


class _FakeLoc:
    def count(self):
        return 0

    def nth(self, i):
        return self

    def is_visible(self):
        return False

    def inner_text(self, timeout=0):
        return ""


class _FakePage:
    def wait_for_timeout(self, ms):
        pass

    def get_by_text(self, txt):
        return _FakeLoc()

    def locator(self, sel):
        return _FakeLoc()

    def inner_text(self, sel, timeout=0):
        return ""


class TestPublisherWaitResult(unittest.TestCase):
    def setUp(self):
        from qq_feed import publisher
        self.publisher = publisher

    def test_api_violation_marks_failure_and_captures_meta(self):
        body = json.dumps({"retcode": 0, "data": {
            "feed": {"id": "B_viol", "createTime": "1797000001",
                     "feed_violation_text": "内容违规，已被屏蔽",
                     "feed_violation_type": 1}}}, ensure_ascii=False)
        meta = {}
        ok, detail = self.publisher._wait_result(
            _FakePage(), [("https://pd.qq.com/qunng/x/PublishFeed", body)],
            timeout_s=1, meta=meta)
        self.assertFalse(ok)
        self.assertTrue(detail.startswith("violation:"))
        self.assertIn("内容违规", detail)
        self.assertEqual(meta.get("feed_id"), "B_viol")
        self.assertEqual(meta.get("feed_create_time"), "1797000001")

    def test_api_success_captures_meta(self):
        body = json.dumps({"retcode": 0, "data": {
            "feed": {"id": "B_ok", "createTime": "1797000002",
                     "feed_violation_text": None, "feed_violation_type": None}}})
        meta = {}
        ok, detail = self.publisher._wait_result(
            _FakePage(), [("https://pd.qq.com/qunng/x/PublishFeed", body)],
            timeout_s=1, meta=meta)
        self.assertTrue(ok, detail)
        self.assertEqual(meta.get("feed_id"), "B_ok")
        self.assertEqual(meta.get("feed_create_time"), "1797000002")


if __name__ == "__main__":
    unittest.main()
