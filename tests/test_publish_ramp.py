# -*- coding: utf-8 -*-
"""发帖扩容 PRD 的单测：运营日 / 跨零点重排 / 爬坡 / 风控回退 / 指纹 / 代理。"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qq_feed import accounts as accmod
from qq_feed import browser as browsemod
from qq_feed import config as cfgmod
from qq_feed import fingerprint as fpmod
from qq_feed import opday, ramp
from qq_feed.planner import Planner, parse
from qq_feed.store import Store

CST = timezone(timedelta(hours=8))


def _cfg():
    cfg = cfgmod.load()
    cfg["publish"]["daily_window"] = ["12:30", "01:00"]
    cfg["publish"]["daily_target"] = 16
    cfg["publish"]["ramp"] = {
        "enabled": True, "stages": [8, 10, 12, 14, 16],
        "days_per_stage": 2, "pause_hours": 24,
    }
    return cfg


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqramp_"))
        self.db = self.tmp / "t.db"
        self.store = Store(self.db)
        self.cfg = _cfg()

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_post(self, key, status="pending", published_at=None, scheduled_at=None,
                 account="", text="hello"):
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,text,status,published_at,"
            "scheduled_at,account_uin) VALUES(?,?,?,?,?,?,?)",
            (key, "", text, status, published_at, scheduled_at, account))
        self.store.conn.commit()


class TestOpDay(Base):
    def test_op_day_edges(self):
        cases = [
            (datetime(2026, 12, 15, 0, 0), "2026-12-14"),
            (datetime(2026, 12, 15, 0, 59), "2026-12-14"),
            (datetime(2026, 12, 15, 1, 0), "2026-12-15"),
            (datetime(2026, 12, 15, 12, 29), "2026-12-15"),
            (datetime(2026, 12, 15, 12, 30), "2026-12-15"),
            (datetime(2026, 12, 15, 23, 59), "2026-12-15"),
        ]
        for dt, want in cases:
            self.assertEqual(opday.op_day_of(dt).strftime("%Y-%m-%d"), want, dt)

    def test_window_bounds(self):
        s, e = opday.window_bounds(datetime(2026, 12, 14).date())
        self.assertEqual(s, datetime(2026, 12, 14, 12, 30))
        self.assertEqual(e, datetime(2026, 12, 15, 1, 0))
        self.assertTrue(opday.in_window(datetime(2026, 12, 15, 0, 30)))
        self.assertFalse(opday.in_window(datetime(2026, 12, 15, 1, 0)))
        self.assertFalse(opday.in_window(datetime(2026, 12, 15, 12, 29)))
        self.assertTrue(opday.in_window(datetime(2026, 12, 15, 12, 30)))

    def test_counts_cross_midnight(self):
        self.add_post("a", "published", published_at="2026-12-14 13:00:00", account="u1")
        self.add_post("b", "published", published_at="2026-12-15 00:30:00", account="u2")
        self.add_post("c", "published", published_at="2026-12-15 13:00:00", account="u3")
        self.assertEqual(self.store.count_today("2026-12-14"), 2)
        self.assertEqual(self.store.count_today("2026-12-15"), 1)
        self.assertEqual(self.store.count_day("2026-12-14"), 2)
        self.add_post("d", "scheduled", scheduled_at="2026-12-15 00:50:00", account="u1")
        self.assertEqual(self.store.count_day("2026-12-14"), 3)
        self.assertEqual(self.store.count_day("2026-12-15"), 1)


class TestPlannerReflow(Base):
    def test_reflow_cross_midnight(self):
        ramp.get_state(self.store, self.cfg)
        for i in range(20):
            self.add_post(f"p{i}", status="scheduled",
                          scheduled_at=f"2026-12-20 {10 + i % 10:02d}:00:00")
        now = datetime(2026, 12, 15, 12, 30, tzinfo=CST)
        changed = Planner(self.store, self.cfg).reflow(days=5, now=now)
        self.assertGreater(changed, 0)
        rows = self.store.conn.execute(
            "SELECT id,account_uin,scheduled_at FROM posts WHERE status='scheduled' "
            "ORDER BY scheduled_at").fetchall()
        # 首日目标 8（ramp stage 0），第二天起仍 8
        d0 = [r for r in rows if "2026-12-15 12:30:00" <= r["scheduled_at"] < "2026-12-16 01:00:00"]
        d1 = [r for r in rows if "2026-12-16 12:30:00" <= r["scheduled_at"] < "2026-12-17 01:00:00"]
        self.assertEqual(len(d0), 8)
        self.assertEqual(len(d1), 8)
        for r in d0:
            t = parse(r["scheduled_at"])
            self.assertGreaterEqual(t, now)
            self.assertLess(t, parse("2026-12-16 01:00:00"))
        # 单号额度 ≤ 4，同号间隔 ≥ 90 分钟
        by_acc = {}
        for r in rows:
            by_acc.setdefault(r["account_uin"], []).append(parse(r["scheduled_at"]))
        for uin, ts in by_acc.items():
            ts.sort()
            for a, b in zip(ts, ts[1:]):
                self.assertGreaterEqual((b - a).total_seconds(), 90 * 60, (uin, a, b))
        # 每个运营日单号不超过 4 条
        for day_rows in (d0, d1):
            cnt = {}
            for r in day_rows:
                cnt[r["account_uin"]] = cnt.get(r["account_uin"], 0) + 1
            self.assertTrue(all(v <= 4 for v in cnt.values()), cnt)

    def test_ramp_target_used_by_planner(self):
        ramp.get_state(self.store, self.cfg)
        for i in range(30):
            self.add_post(f"q{i}", status="scheduled",
                          scheduled_at=f"2026-12-22 {10 + i % 10:02d}:00:00")
        now = datetime(2026, 12, 15, 12, 30, tzinfo=CST)
        p = Planner(self.store, self.cfg)
        self.assertEqual(p.day_target, 8)
        st = ramp.get_state(self.store, self.cfg)
        st["stage"] = 1
        st["target"] = 10
        ramp.save_state(self.store, st)
        p2 = Planner(self.store, self.cfg)
        self.assertEqual(p2.day_target, 10)
        p2.reflow(days=2, now=now)
        c = self.store.conn.execute(
            "SELECT COUNT(*) c FROM posts WHERE status='scheduled' AND "
            "scheduled_at>=? AND scheduled_at<?",
            ("2026-12-15 12:30:00", "2026-12-16 01:00:00")).fetchone()["c"]
        self.assertEqual(c, 10)


class TestRamp(Base):
    def test_tick_advance_after_two_days(self):
        ramp.get_state(self.store, self.cfg)
        st = ramp.get_state(self.store, self.cfg)
        cur = opday.op_day_now()
        start = cur - timedelta(days=2)
        st["stage_started_op_day"] = start.strftime("%Y-%m-%d")
        st["stage_started_at"] = "2026-01-01 00:00:00"
        ramp.save_state(self.store, st)
        for off in (0, 1):
            d = start + timedelta(days=off)
            lo, hi = opday.day_range_str(d.strftime("%Y-%m-%d"))
            mid = (opday.day_bounds(d.strftime("%Y-%m-%d"))[0]
                   + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
            self.add_post(f"pub{off}", "published", published_at=mid, account="u1")
        r = ramp.tick_advance(self.store, self.cfg)
        self.assertTrue(r.get("advanced"))
        self.assertEqual(r.get("to"), 10)
        self.assertEqual(ramp.summary(self.store, self.cfg)["target"], 10)

    def test_captcha_rolls_back_and_pauses(self):
        ramp.get_state(self.store, self.cfg)
        st = ramp.get_state(self.store, self.cfg)
        st["stage"] = 2
        st["target"] = 12
        ramp.save_state(self.store, st)
        r = ramp.record_risk(self.store, self.cfg, "captcha", "1420286242", "验证码")
        self.assertTrue(r.get("triggered"))
        self.assertEqual(r.get("to"), 10)
        s = ramp.summary(self.store, self.cfg)
        self.assertTrue(s["hold"])
        self.assertGreater(s["pause_remaining_s"], 23 * 3600)
        # 暂停中再报事件被忽略
        r2 = ramp.record_risk(self.store, self.cfg, "platform_limit", "1420286242", "频繁")
        self.assertTrue(r2.get("ignored"))

    def test_login_out_is_recoverable_not_paused(self):
        ramp.get_state(self.store, self.cfg)
        st = ramp.get_state(self.store, self.cfg)
        st["stage"] = 2
        st["target"] = 12
        ramp.save_state(self.store, st)
        r = ramp.record_risk(self.store, self.cfg, "login_out", "1420286242", "掉线")
        self.assertTrue(r.get("recorded"))
        self.assertFalse(r.get("triggered"))
        s = ramp.summary(self.store, self.cfg)
        self.assertEqual(s["target"], 12)
        self.assertFalse(s["hold"])
        self.assertEqual(s["paused_until"], 0)

    def test_publish_fail_threshold(self):
        ramp.get_state(self.store, self.cfg)
        r1 = ramp.record_risk(self.store, self.cfg, "publish_fail", "u1", "timeout")
        self.assertFalse(r1.get("triggered"))
        r2 = ramp.record_risk(self.store, self.cfg, "publish_fail", "u2", "timeout")
        self.assertTrue(r2.get("triggered"))

    def test_resume_and_manual(self):
        ramp.get_state(self.store, self.cfg)
        ramp.manual_advance(self.store, self.cfg)
        self.assertEqual(ramp.summary(self.store, self.cfg)["target"], 10)
        ramp.manual_rollback(self.store, self.cfg)
        self.assertEqual(ramp.summary(self.store, self.cfg)["target"], 8)
        ramp.resume(self.store, self.cfg)
        s = ramp.summary(self.store, self.cfg)
        self.assertFalse(s["hold"])
        ramp.reset_ramp(self.store, self.cfg)
        self.assertEqual(ramp.summary(self.store, self.cfg)["stage"], 0)

    def test_classify_failure(self):
        self.assertEqual(ramp.classify_failure("页面出现验证码"), "captcha")
        self.assertEqual(ramp.classify_failure("retcode=1 操作频繁，请稍后再试"), "platform_limit")
        self.assertEqual(ramp.classify_failure("TimeoutError: Locator.click"), "infra_fail")
        self.assertEqual(ramp.classify_failure("PublishError: 找不到编辑器（截图 x.png）"),
                         "infra_fail")
        # 服务端瞬时错误/未收到确认/浏览器被关闭：只重试，不触发风控熔断
        self.assertEqual(ramp.classify_failure("retcode=250000 [backend] 服务器错误"), "infra_fail")
        self.assertEqual(ramp.classify_failure("no-confirmation 截图 x.png"), "infra_fail")
        self.assertEqual(ramp.classify_failure(
            "TargetClosedError: Page.goto: Target page, context or browser has been closed"),
            "infra_fail")
        self.assertEqual(ramp.classify_failure("retcode=10086 发布失败"), "publish_fail")

    def test_infra_fail_never_triggers_pause(self):
        ramp.get_state(self.store, self.cfg)
        for i in range(3):
            r = ramp.record_risk(self.store, self.cfg, "infra_fail", f"u{i}",
                                 "找不到编辑器")
            self.assertFalse(r.get("triggered"))
        s = ramp.summary(self.store, self.cfg)
        self.assertFalse(s["hold"])
        self.assertEqual(s["paused_until"], 0)


class TestProxyPool(unittest.TestCase):
    def test_host_port(self):
        from qq_feed import proxy_pool
        self.assertEqual(proxy_pool.host_port("http://127.0.0.1:17891"),
                         ("127.0.0.1", 17891))
        self.assertEqual(proxy_pool.host_port("socks5://1.2.3.4:1080"),
                         ("1.2.3.4", 1080))

    def test_ensure_open_port_noop(self):
        import socket
        from qq_feed import proxy_pool
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        ok, note = proxy_pool.ensure(
            f"http://127.0.0.1:{port}",
            {"proxy_pool": {"controller": "http://127.0.0.1:1",
                            "clash_exe": "Z:/nope.exe"}})
        srv.close()
        self.assertTrue(ok)
        self.assertEqual(note, "")


class TestFingerprintProxy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqfp_"))
        self.old_dir = fpmod.FP_DIR
        fpmod.FP_DIR = self.tmp / "fp"
        self.cfg = _cfg()

    def tearDown(self):
        fpmod.FP_DIR = self.old_dir
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fingerprint_stable_and_distinct(self):
        a1 = fpmod.get_fingerprint(self.cfg, "111111")
        a2 = fpmod.get_fingerprint(self.cfg, "111111")
        b = fpmod.get_fingerprint(self.cfg, "222222")
        self.assertEqual(a1, a2)
        self.assertTrue(a1["user_agent"].startswith("Mozilla/5.0"))
        self.assertEqual(a1["user_agent"], b["user_agent"])
        self.assertNotEqual(a1["viewport"]["width"], b["viewport"]["width"])
        self.assertNotEqual(a1["hardware_concurrency"], b["hardware_concurrency"])
        self.assertNotEqual(a1["gl_renderer"], b["gl_renderer"])
        self.assertNotEqual(a1["canvas_seed"], b["canvas_seed"])
        js = fpmod.build_init_script(a1)
        self.assertIn(a1["canvas_seed"], js)
        self.assertIn("RTCPeerConnection", js)

    def test_proxy_parse_and_check(self):
        p = browsemod.parse_proxy("http://127.0.0.1:7891")
        self.assertEqual(p, {"server": "http://127.0.0.1:7891"})
        p2 = browsemod.parse_proxy("socks5://user:pass@1.2.3.4:1080")
        self.assertEqual(p2["server"], "socks5://1.2.3.4:1080")
        self.assertEqual(p2["username"], "user")
        self.assertEqual(p2["password"], "pass")
        ok, err = browsemod.tcp_check_proxy("http://127.0.0.1:1", timeout=0.5)
        self.assertFalse(ok)
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
