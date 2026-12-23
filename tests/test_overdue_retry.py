# -*- coding: utf-8 -*-
"""超时/发布失败快速重试 + 空点击判定 单测。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from qq_feed import publisher, web as webmod
from qq_feed.store import Store


class _FakeLoc:
    def count(self):
        return 0


class _FakePage:
    url = "https://pd.qq.com/"

    def wait_for_timeout(self, ms):
        pass

    def get_by_text(self, txt):
        return _FakeLoc()

    def evaluate(self, *a, **k):
        return ""


def _cfg(tmp: Path) -> dict:
    return {
        "storage": {"db": str(tmp / "t.db"), "media_dir": str(tmp / "media"),
                    "log_dir": str(tmp / "logs")},
        "publish": {
            "gap_minutes": 90, "jitter_minutes": 0, "daily_target": 4,
            "retry_max": 4, "retry_delay_minutes": 15,
            "retry_delays_minutes": [2, 5, 15], "publish_click_retries": 3,
            "daily_window": ["12:30", "01:00"],
            "ramp": {"enabled": False},
        },
        "accounts": [{"uin": "1420286242", "name": "三号", "enabled": True,
                      "max_per_day": 4, "gap_minutes": 90,
                      "profile_dir": str(tmp / "p1")}],
    }


class TestOverdueRetry(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqretry_"))
        self.store = Store(self.tmp / "t.db")
        self.cfg = _cfg(self.tmp)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_retry_delay_sequence(self):
        pub = self.cfg["publish"]
        self.assertEqual(webmod._retry_delay_minutes(pub, 1), 2)
        self.assertEqual(webmod._retry_delay_minutes(pub, 2), 5)
        self.assertEqual(webmod._retry_delay_minutes(pub, 3), 15)
        self.assertEqual(webmod._retry_delay_minutes(pub, 9), 15)
        self.assertEqual(webmod._retry_delay_minutes({"retry_delay_minutes": 7}, 1), 7)

    def test_fail_or_retry_uses_short_delays_and_gives_up(self):
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,text,status,scheduled_at,"
            "account_uin,attempts) VALUES(?,?,?,?,?,?,?)",
            ("k", "", "hello", "scheduled", "2026-12-17 13:45:00",
             "1420286242", 0))
        self.store.conn.commit()
        app = webmod.App.__new__(webmod.App)
        app.cfg = self.cfg
        app.accounts = {}
        pid = 1
        expected = [2, 5, 15]
        for i, mins in enumerate(expected, start=1):
            before = datetime.now()
            msg = app._fail_or_retry(self.store, pid, "no-confirmation 截图 x")
            row = self.store.get(pid)
            after = datetime.now()
            self.assertEqual(row["attempts"], i)
            self.assertEqual(row["status"], "scheduled")
            self.assertIn(f"{mins} 分钟后重试（{i}/4）", msg)
            t = datetime.strptime(row["scheduled_at"], "%Y-%m-%d %H:%M:%S")
            self.assertGreaterEqual(t, before + timedelta(minutes=mins) - timedelta(seconds=3))
            self.assertLessEqual(t, after + timedelta(minutes=mins) + timedelta(seconds=3))
        # 第 4 次失败达到 retry_max，判 failed 并补位
        msg = app._fail_or_retry(self.store, pid, "no-confirmation 截图 x")
        row = self.store.get(pid)
        self.assertEqual(row["attempts"], 4)
        self.assertEqual(row["status"], "failed")
        self.assertIn("已从队列补位", msg)

    def test_wait_result_distinguishes_no_request(self):
        page = _FakePage()
        ok, detail = publisher._wait_result(page, [], 1, "", sent=[], no_req_s=0)
        self.assertFalse(ok)
        self.assertEqual(detail, "no-request")
        # 请求已发出但一直没回执：超时后是 no-confirmation（不能重复点）
        ok, detail = publisher._wait_result(
            page, [], 0.2, "", sent=["https://pd.qq.com/qunng/PublishFeed"],
            no_req_s=0)
        self.assertFalse(ok)
        self.assertEqual(detail, "no-confirmation")

    def test_wait_result_success_response(self):
        page = _FakePage()
        cap = [("https://pd.qq.com/qunng/PublishFeed",
                '{"retcode":0,"data":{"feed":{"id":"B_abc"}}}')]
        ok, detail = publisher._wait_result(page, cap, 1, "", sent=[cap[0][0]])
        self.assertTrue(ok)
        self.assertIn("id=B_abc", detail)


if __name__ == "__main__":
    unittest.main()
