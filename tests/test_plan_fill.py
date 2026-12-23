# -*- coding: utf-8 -*-
"""一键排期 plan_fill 单测：填满每日名额 / 账号平铺 / 钉住不撞槽 / 重复跳过 / 幂等。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qq_feed import accounts as accmod
from qq_feed import config as cfgmod
from qq_feed import opday, ramp
from qq_feed.planner import Planner, parse
from qq_feed.store import Store
from qq_feed import expand_store as es

CST = timezone(timedelta(hours=8))
UINS = ["u1", "u2", "u3", "u4"]


def _cfg():
    cfg = cfgmod.load()
    cfg["publish"]["daily_window"] = ["12:30", "01:00"]
    cfg["publish"]["daily_target"] = 8
    cfg["publish"]["ramp"] = {"enabled": False}
    cfg["accounts"] = [
        {"uin": u, "name": u, "max_per_day": 4, "gap_minutes": 90, "enabled": True}
        for u in UINS
    ]
    return cfg


class Base(unittest.TestCase):
    def setUp(self):
        self._old_extra = cfgmod.extra_accounts
        cfgmod.extra_accounts = lambda: []
        self.tmp = Path(tempfile.mkdtemp(prefix="qqplanfill_"))
        self.store = Store(self.tmp / "t.db")
        self.cfg = _cfg()

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        cfgmod.extra_accounts = self._old_extra
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_post(self, key, status="approved", content_hash="", published_at=None,
                 scheduled_at=None, account="", pinned=0, in_pool=None):
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,text,status,published_at,"
            "scheduled_at,account_uin,pinned) VALUES(?,?,?,?,?,?,?,?)",
            (key, content_hash, "hi", status, published_at, scheduled_at, account, pinned))
        self.store.conn.commit()
        row = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key=?", (key,)).fetchone()
        pid = int(row["id"])
        if in_pool is None:
            in_pool = (status == "approved")
        if in_pool:
            es.pool_add(str(self.tmp / "t.db"), [pid], "test")
        return pid

    def rows(self, status="scheduled"):
        return [dict(r) for r in self.store.conn.execute(
            "SELECT * FROM posts WHERE status=? ORDER BY scheduled_at", (status,)).fetchall()]

    def opday_of(self, s):
        return opday.op_day_of(parse(s), *opday.win_strings(self.cfg)).strftime("%Y-%m-%d")


class TestPlanFill(Base):
    def test_fill_days_and_balance_accounts(self):
        for i in range(20):
            self.add_post(f"p{i}")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        # 库存 7 天 × 8 条 = 56：20 条已通过全部排入（今天 8 + 明天 8 + 后天 4）
        self.assertEqual(res["scheduled"], 20)
        self.assertEqual(res["pending_left"], 0)
        sched = self.rows("scheduled")
        byday = {}
        for r in sched:
            byday.setdefault(self.opday_of(r["scheduled_at"]), []).append(r)
        self.assertEqual([len(byday[d]) for d in sorted(byday)], [8, 8, 4])
        for d in sorted(byday):
            counts = {u: sum(1 for r in byday[d] if r["account_uin"] == u) for u in UINS}
            self.assertLessEqual(max(counts.values()) - min(counts.values()), 1, (d, counts))
            self.assertTrue(all(r["scheduled_at"][11:16] != "00:00" for r in byday[d]))
        today = [r for r in sched if self.opday_of(r["scheduled_at"]) == "2026-12-15"]
        self.assertTrue(all(parse(r["scheduled_at"]) >= now + timedelta(minutes=2) for r in today))
        # 共享已通过池被排期消费后为空
        self.assertEqual(self.store.list_page(status="pool")[1], 0)
        res2 = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res2["scheduled"], 0)
        self.assertEqual(res2["returned"], 0)
        self.assertEqual(len(self.rows("scheduled")), 20)

    def test_duplicate_content_hash_skipped(self):
        self.add_post("pub", status="published", content_hash="DUP",
                      published_at="2026-12-15 13:00:00", account="u1", in_pool=False)
        self.add_post("p1", content_hash="DUP")
        self.add_post("p2", content_hash="X")
        res = Planner(self.store, self.cfg).plan_fill(
            now=datetime(2026, 12, 15, 20, 0, tzinfo=CST))
        self.assertEqual(res["dup"], 1)
        self.assertEqual(res["scheduled"], 1)
        self.assertEqual(res["pending_left"], 0)
        rej = self.rows("rejected")
        self.assertEqual([r["source_key"] for r in rej], ["p1"])
        self.assertEqual([r["source_key"] for r in self.rows("scheduled")], ["p2"])

    def test_pinned_kept_and_balanced(self):
        # 当天已发 2 条（u1/u2），另有一条钉在 22:00（u3）
        for i, u in enumerate(["u1", "u2"]):
            self.add_post(f"pub{i}", status="published", content_hash=f"H{i}",
                          published_at=f"2026-12-15 13:2{i}:00", account=u, in_pool=False)
        self.add_post("pin", status="scheduled", content_hash="PIN",
                      scheduled_at="2026-12-15 22:00:00", account="u3", pinned=1, in_pool=False)
        for i in range(12):
            self.add_post(f"p{i}", content_hash=f"P{i}")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        # 今日剩 5 个名额（8 - 2 已发 - 1 钉住）；余 7 条排到明天
        self.assertEqual(res["scheduled"], 12)
        self.assertEqual(res["pending_left"], 0)
        sched = self.rows("scheduled")
        pin = next(r for r in sched if r["source_key"] == "pin")
        self.assertEqual(pin["scheduled_at"], "2026-12-15 22:00:00")
        self.assertEqual(pin["account_uin"], "u3")
        self.assertEqual(pin["pinned"], 1)
        today = [r for r in sched if self.opday_of(r["scheduled_at"]) == "2026-12-15"]
        tomorrow = [r for r in sched if self.opday_of(r["scheduled_at"]) == "2026-12-16"]
        self.assertEqual(len(today), 6)   # 1 钉住 + 5 新排
        self.assertEqual(len(tomorrow), 7)
        start = now + timedelta(minutes=2)
        end = datetime(2026, 12, 16, 1, 0, tzinfo=CST)
        for r in today:
            if r["source_key"] == "pin":
                continue
            t = parse(r["scheduled_at"])
            self.assertTrue(start <= t <= end, t)
            self.assertGreaterEqual(abs((t - parse(pin["scheduled_at"])).total_seconds()),
                                    15 * 60 - 1, t)
        # 今日账号占用 = 2 published(u1,u2) + pinned(u3) + 5 new，尽量每号 2 条
        total = {u: 0 for u in UINS}
        total["u1"] += 1; total["u2"] += 1
        for r in today:
            total[r["account_uin"]] = total.get(r["account_uin"], 0) + 1
        self.assertEqual(sum(total.values()), 8)
        self.assertLessEqual(max(total.values()) - min(total.values()), 1, total)


class TestStageQuotaAndProjectedPlan(Base):
    def _enable_ramp(self, stage=0, target=8, days_in_stage=0, start_day="2026-12-15"):
        self.cfg["publish"]["ramp"] = {
            "enabled": True, "stages": [8, 10, 12, 14, 16],
            "days_per_stage": 2, "pause_hours": 24,
        }
        ramp.save_state(self.store, {
            "stage": stage, "stages": [8, 10, 12, 14, 16], "target": target,
            "stage_started_op_day": start_day, "stage_started_at": start_day + " 12:30:00",
            "days_in_stage": days_in_stage, "completed": False, "hold": False, "history": [],
        })

    def test_stage_quotas_split_across_accounts(self):
        self._enable_ramp(stage=0, target=8)
        for target, want_sum in [(8, 8), (10, 10), (12, 12), (14, 14), (16, 16)]:
            q = accmod.split_quotas(self.cfg, target, "2026-12-15")
            self.assertEqual(sum(q.values()), want_sum, q)
            self.assertLessEqual(max(q.values()) - min(q.values()), 1, q)
            self.assertTrue(all(v <= 4 for v in q.values()), q)
        # 10 条：3/3/2/2；余数账号随运营日轮换
        q1 = accmod.split_quotas(self.cfg, 10, "2026-12-15")
        q2 = accmod.split_quotas(self.cfg, 10, "2026-12-16")
        self.assertEqual(sorted(q1.values()), [2, 2, 3, 3])
        self.assertEqual(sorted(q2.values()), [2, 2, 3, 3])
        self.assertNotEqual(q1, q2)
        self.assertEqual(sorted(accmod.split_quotas(self.cfg, 16, "2026-12-15").values()),
                         [4, 4, 4, 4])

    def test_stats_and_rank_follow_stage_quota(self):
        self._enable_ramp(stage=1, target=10)
        st = accmod.stats(self.cfg, self.store)
        self.assertEqual(sum(a["max_per_day"] for a in st), 10)
        self.assertEqual(sorted(a["max_per_day"] for a in st), [2, 2, 3, 3])
        self.assertTrue(all(a["configured_max_per_day"] == 4 for a in st))
        # 达到 2 条的号（额度 2）不再出现在候选；额度 3 的还可发
        today = accmod.today(self.cfg)
        q = accmod.day_quotas(self.cfg, self.store, today)
        quota2 = next(u for u, v in q.items() if v == 2)
        for i in range(2):
            self.add_post(f"pub_{quota2}_{i}", status="published",
                          published_at=f"{today} 13:0{i}:00", account=quota2)
        uins = {a["uin"] for a in accmod.rank(self.cfg, self.store)}
        self.assertNotIn(quota2, uins)
        q3 = next(u for u, v in q.items() if v == 3)
        self.assertIn(q3, uins)

    def test_plan_fill_uses_current_stage_target_every_day(self):
        self._enable_ramp(stage=0, target=8, days_in_stage=0)
        for i in range(60):
            self.add_post(f"p{i}")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        # 当前档位 8：只排完整天 7*8=56，余 4 条待审
        self.assertEqual(res["scheduled"], 56)
        self.assertEqual(res["pending_left"], 4)
        rows = self.rows("scheduled")
        byday = {}
        for r in rows:
            byday.setdefault(self.opday_of(r["scheduled_at"]), []).append(r)
        counts = [len(byday[d]) for d in sorted(byday)]
        self.assertEqual(counts, [8] * 7)
        # 每天账号平铺 + 全部落在自然日 12:30-24:00（无 00:xx）
        for d in sorted(byday):
            acc = {}
            for r in byday[d]:
                acc[r["account_uin"]] = acc.get(r["account_uin"], 0) + 1
                self.assertTrue("12:30" <= r["scheduled_at"][11:16] <= "23:59", r["scheduled_at"])
                self.assertEqual(r["scheduled_at"][:10], d, r["scheduled_at"])
            self.assertLessEqual(max(acc.values()) - min(acc.values()), 1, (d, acc))
            self.assertEqual(set(acc), set(UINS), (d, acc))
        # 档位晋级到 10（每号额度 3/3/2/2）后重排：每天 10 条
        ramp.save_state(self.store, {
            "stage": 1, "stages": [8, 10, 12, 14, 16], "target": 10,
            "stage_started_op_day": "2026-12-15", "stage_started_at": "2026-12-15 20:00:00",
            "days_in_stage": 0, "completed": False, "hold": False, "history": [],
        })
        res2 = Planner(self.store, self.cfg).plan_fill(now=now)
        rows2 = self.rows("scheduled")
        byday2 = {}
        for r in rows2:
            byday2.setdefault(self.opday_of(r["scheduled_at"]), []).append(r)
        self.assertEqual([len(byday2[d]) for d in sorted(byday2)], [10] * 6)
        self.assertEqual(res2["pending_left"], 0)  # 56 排期 + 4 待审 = 60 → 6 个完整天

    def test_plan_fill_repacks_existing_schedule_without_pending(self):
        self._enable_ramp(stage=0, target=8, days_in_stage=0)
        # 20 条旧排期挤在 12-16 一天（非钉住），无待审
        for i in range(20):
            self.add_post(f"s{i}", status="scheduled",
                          scheduled_at=f"2026-12-16 13:{i:02d}:00", account=UINS[i % 4])
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res["scheduled"], 0)
        rows = self.rows("scheduled")
        byday = {}
        for r in rows:
            byday.setdefault(self.opday_of(r["scheduled_at"]), []).append(r)
        counts = [len(byday[d]) for d in sorted(byday)]
        # 20 条已通过排期：今天 8 + 明天 8，剩下 4 条仍保持已排期放尾天，不退回待审
        self.assertEqual(counts, [8, 8, 4])
        self.assertEqual(sum(counts), 20)
        self.assertEqual(res["pending_left"], 0)
        self.assertEqual(len(self.rows("pending")), 0)


class TestInventoryAllocation(Base):
    def test_inventory_days_and_return_to_pool(self):
        from qq_feed.planner import save_inventory
        for i in range(30):
            self.add_post(f"pool{i}", content_hash=f"IH{i}")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        save_inventory(self.store, {"days": 2, "per_account_limit": 0})
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res["inventory_target"], 16)
        self.assertEqual(res["scheduled"], 16)
        self.assertEqual(len(self.rows("scheduled")), 16)
        self.assertEqual(self.store.list_page(status="pool")[1], 14)
        # 缩小库存到 1 天（8 条）：多出的 8 条排期退回已通过池
        save_inventory(self.store, {"days": 1, "per_account_limit": 0})
        res2 = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res2["inventory_target"], 8)
        self.assertEqual(res2["returned"], 8)
        self.assertEqual(len(self.rows("scheduled")), 8)
        self.assertEqual(self.store.list_page(status="pool")[1], 22)
        # 放大库存到 3 天（24 条）：从共享已通过继续补满
        save_inventory(self.store, {"days": 3, "per_account_limit": 0})
        res3 = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res3["inventory_target"], 24)
        self.assertEqual(len(self.rows("scheduled")), 24)
        self.assertEqual(res3["inventory_scheduled"], 24)

    def test_main_per_account_inventory_limit(self):
        from qq_feed.planner import save_inventory
        for i in range(24):
            self.add_post(f"pa{i}", content_hash=f"PH{i}")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        save_inventory(self.store, {"days": 2, "per_account_limit": 2})
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        sched = self.rows("scheduled")
        self.assertEqual(len(sched), 8)
        self.assertEqual(res["returned"], 8)
        for u in UINS:
            self.assertLessEqual(sum(1 for r in sched if r["account_uin"] == u), 2)

    def test_main_skips_post_allocated_to_expand(self):
        es.ensure_schema(str(self.tmp / "t.db"))
        pid1 = self.add_post("shared1", content_hash="S1")
        pid2 = self.add_post("shared2", content_hash="S2")
        es.create_job(str(self.tmp / "t.db"), pid1, "pd-x", "u1",
                      scheduled_at="2026-12-15 21:00:00")
        now = datetime(2026, 12, 15, 20, 0, tzinfo=CST)
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res["scheduled"], 1)
        sched = self.rows("scheduled")
        self.assertEqual([r["id"] for r in sched], [pid2])
        row = self.store.conn.execute("SELECT status FROM posts WHERE id=?", (pid1,)).fetchone()
        self.assertEqual(row["status"], "approved")


if __name__ == "__main__":
    unittest.main()


class TestApprovedPoolScheduling(Base):
    def test_approved_partial_tail_scheduled_while_pending_stays(self):
        # 已通过 1 条 + 待审 1 条，都不足一天额度(8)：已通过必须排入并离开已通过，
        # 普通待审仍保持待审不创建零头天。
        self.add_post("appr", status="approved", content_hash="A1")
        self.add_post("pend", status="pending", content_hash="P1")
        es.pool_add(str(self.tmp / "t.db"), [1], "manual")
        self.add_post("appr2", status="approved", content_hash="A2")
        es.pool_add(str(self.tmp / "t.db"), [3], "manual")
        from datetime import timezone
        now = datetime(2026, 12, 20, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res["scheduled"], 2)
        self.assertEqual(res["pending_left"], 0)
        sched = {r["source_key"]: r for r in self.rows("scheduled")}
        self.assertIn("appr", sched)
        self.assertIn("appr2", sched)
        # 待审(不在已通过池)不会被一键排期直接排入
        self.assertEqual([r["source_key"] for r in self.rows("pending")], ["pend"])
        # 已通过在发布台「已通过」列表里被过滤掉（可见数为 0）
        self.assertEqual(self.store.counts().get("pool", 0), 0)
        self.assertEqual(self.store.list_page(status="pool")[1], 0)

    def test_approved_scheduled_without_creating_pending_tail(self):
        # 只有 1 条已通过：也直接排期，不留在待审/已通过
        self.add_post("only_appr", status="approved", content_hash="ONLY")
        es.pool_add(str(self.tmp / "t.db"), [1], "manual")
        now = datetime(2026, 12, 20, 20, 0, tzinfo=timezone(timedelta(hours=8)))
        res = Planner(self.store, self.cfg).plan_fill(now=now)
        self.assertEqual(res["scheduled"], 1)
        self.assertEqual(res["pending_left"], 0)
        self.assertEqual(len(self.rows("scheduled")), 1)
        self.assertEqual(self.store.list_page(status="pool")[1], 0)


class TestAccountGapAvoidance(Base):
    def add_expand_published(self, uin, ts, key):
        es.ensure_schema(self.tmp / "t.db")
        self.store.conn.execute(
            "INSERT INTO expand_jobs(post_id,guild_number,account_uin,status,"
            "scheduled_at,published_at) VALUES(?,?,?,?,?,?)",
            (9000 + len(key), key, uin, "published", ts, ts))
        self.store.conn.commit()

    def test_reflow_moves_post_out_of_recent_expand_gap(self):
        # 四个账号刚发过（主号/扩展），13:50 的主频道帖子不能卡在间隔里超时
        self.add_expand_published("u1", "2026-12-23 12:31:00", "g1")
        self.add_expand_published("u2", "2026-12-23 12:45:00", "g2")
        self.add_expand_published("u3", "2026-12-23 12:47:00", "g3")
        self.add_post("pub4", status="published", content_hash="H4",
                      published_at="2026-12-23 12:58:00", account="u4", in_pool=False)
        pid = self.add_post("p1", status="scheduled", content_hash="H1",
                            scheduled_at="2026-12-23 13:50:02", account="u1")
        now = datetime(2026, 12, 23, 13, 58, tzinfo=CST)
        n = Planner(self.store, self.cfg).reflow(days=1, now=now)
        self.assertGreaterEqual(n, 1)
        row = self.store.get(pid)
        self.assertEqual(row["status"], "scheduled")
        self.assertGreaterEqual(row["scheduled_at"], "2026-12-23 14:01:00")
        self.assertEqual(row["account_uin"], "u1")

    def test_next_available_uses_cross_channel_gap(self):
        self.add_expand_published("u1", "2026-12-23 12:31:00", "g1")
        self.add_expand_published("u2", "2026-12-23 12:45:00", "g2")
        self.add_expand_published("u3", "2026-12-23 12:47:00", "g3")
        self.add_post("pub4", status="published", content_hash="H4",
                      published_at="2026-12-23 12:58:00", account="u4", in_pool=False)
        now = datetime(2026, 12, 23, 13, 58, tzinfo=CST)
        self.assertEqual(accmod.rank(self.cfg, self.store, None, now=now), [])
        nt = accmod.next_available(self.cfg, self.store, now=now)
        self.assertEqual(nt.strftime("%Y-%m-%d %H:%M:%S"), "2026-12-23 14:01:00")
