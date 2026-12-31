# -*- coding: utf-8 -*-
import tempfile
import unittest
from unittest import mock

from qq_feed import x_core as xc
from qq_feed import x_store as store
from qq_feed import x_web as xw


class FakeApp:
    def __init__(self, root, profile_base):
        self.cfg = {
            "storage": {"db": str(root / "test.db")},
            "x": {"profile_base": str(profile_base), "chrome_path": "", "ssh_host": "lan-old"},
        }


class TestXPage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = __import__("pathlib").Path(self.tmp.name)
        self.pb = self.root / "_tmp"
        (self.pb / "x_profile" / "Default").mkdir(parents=True)
        (self.pb / "x_profile_jean2" / "Default").mkdir(parents=True)
        (self.pb / "other_dir").mkdir()
        self.app = FakeApp(self.root, self.pb)

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_local_profiles(self):
        got = xc.import_local_profiles(self.app.cfg)
        self.assertEqual(len(got), 2)
        by_h = {a["handle"]: a for a in got}
        self.assertIn("@syq1081871", by_h)
        self.assertIn("@JeanLoganYig", by_h)
        self.assertEqual(by_h["@JeanLoganYig"]["proxy_server"], "socks5://127.0.0.1:10808")
        self.assertEqual(by_h["@syq1081871"]["status"], "limited")
        # 再次导入不重复
        self.assertEqual(len(xc.import_local_profiles(self.app.cfg)), 0)

    def test_add_update_delete_account(self):
        r = xc.add_account(self.app.cfg, {"handle": "newuser", "display_name": "New"})
        self.assertTrue(r["ok"])
        aid = r["account"]["id"]
        self.assertEqual(r["account"]["handle"], "@newuser")
        dup = xc.add_account(self.app.cfg, {"handle": "@newuser"})
        self.assertFalse(dup["ok"])
        r2 = xc.update_account(self.app.cfg, aid, {"note": "测试", "warmup_stage": 3,
                                                    "proxy_server": "socks5://127.0.0.1:10808"})
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["account"]["warmup_stage"], 3)
        self.assertEqual(r2["account"]["note"], "测试")
        xc.delete_account(self.app.cfg, aid)

    def test_warmup_log_and_stage(self):
        aid = xc.add_account(self.app.cfg, {"handle": "wtest"})["account"]["id"]
        r = xc.warmup_log(self.app.cfg, {"account_id": aid, "action": "browse", "note": "8 分钟"})
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["logs"]), 1)
        self.assertEqual(r["logs"][0]["action"], "browse")
        r2 = xc.warmup_stage(self.app.cfg, {"account_id": aid})
        self.assertEqual(r2["account"]["warmup_stage"], 2)
        r3 = xc.warmup_stage(self.app.cfg, {"account_id": aid, "stage": 99})
        self.assertEqual(r3["account"]["warmup_stage"], 4)
        lid = r["id"]
        self.assertTrue(xc.delete_log(self.app.cfg, lid)["ok"])

    def test_tweet_lifecycle(self):
        aid = xc.add_account(self.app.cfg, {"handle": "twtest"})["account"]["id"]
        bad = xc.save_tweet(self.app.cfg, {"account_id": aid, "content": "x" * 300})
        self.assertFalse(bad["ok"])
        r = xc.save_tweet(self.app.cfg, {"account_id": aid, "content": "Hello X",
                                          "status": "queued", "scheduled_at": "2027-01-01 10:00:00"})
        self.assertTrue(r["ok"])
        tid = r["tweet"]["id"]
        self.assertEqual(r["tweet"]["status"], "queued")
        r2 = xc.tweet_status(self.app.cfg, {"id": tid, "status": "published",
                                             "tweet_url": "https://x.com/twtest/status/1"})
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["tweet"]["status"], "published")
        self.assertTrue(r2["tweet"]["published_at"])
        r3 = xc.tweet_status(self.app.cfg, {"id": tid, "status": "failed", "error": "限流"})
        self.assertEqual(r3["tweet"]["error"], "限流")
        r4 = xc.save_tweet(self.app.cfg, {"id": tid, "content": "改文案", "status": "draft"})
        self.assertEqual(r4["tweet"]["content"], "改文案")
        self.assertTrue(xc.delete_tweet(self.app.cfg, tid)["ok"])

    def test_check_account_updates_db(self):
        aid = xc.add_account(self.app.cfg, {
            "handle": "chk", "proxy_server": "socks5://127.0.0.1:10808"})["account"]["id"]
        calls = []

        def fake_curl(url, proxy="", timeout=15, want_status=False):
            calls.append((url, proxy, want_status))
            if "ipinfo" in url:
                return 0, '{"ip":"43.135.10.175","city":"Hong Kong","country":"HK"}', ""
            return 0, "200", ""

        with mock.patch.object(xc, "ensure_proxy_tunnel", lambda cfg, p: {"ok": True}), \
                mock.patch.object(xc, "_curl_get", side_effect=fake_curl):
            r = xc.check_account(self.app.cfg, aid)
        self.assertTrue(r["ok"])
        self.assertEqual(r["ip"], "43.135.10.175")
        self.assertEqual(r["x_status"], 200)
        self.assertEqual(len(calls), 2)
        conn = store.connect(cfg=self.app.cfg)
        try:
            a = store.get_account(conn, aid)
            self.assertEqual(a["last_check_ok"], 1)
            self.assertEqual(a["last_check_ip"], "43.135.10.175")
        finally:
            conn.close()

    def test_state_route(self):
        xc.import_local_profiles(self.app.cfg)
        aid = xc.add_account(self.app.cfg, {"handle": "ruser"})["account"]["id"]
        xc.save_tweet(self.app.cfg, {"account_id": aid, "content": "route test", "status": "queued"})

        class H:
            def __init__(self):
                self.code = None
                self.body = None

            def _send(self, code, body, **kw):
                self.code, self.body = code, body

        h = H()
        self.assertTrue(xw.route_get(h, self.app, "/api/x/state", {}))
        self.assertEqual(h.code, 200)
        self.assertEqual(len(h.body["accounts"]), 3)
        self.assertEqual(h.body["strip"]["queued"], 1)
        self.assertEqual(h.body["strip"]["accounts"], 3)
        self.assertTrue(other_state := h.body["accounts"][0])
        self.assertIn("stage_actions", other_state)


if __name__ == "__main__":
    unittest.main()
