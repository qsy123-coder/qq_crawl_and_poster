# -*- coding: utf-8 -*-
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from qq_feed import accounts as accmod
from qq_feed import config as cfgmod
from qq_feed import ramp
from qq_feed import targets as tmod
from qq_feed import web as webmod
from qq_feed.planner import Planner
from qq_feed.store import Store


class PublishTargetsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qq_targets_"))
        self.dbp = self.tmp / "t.db"
        self.cfg = cfgmod.load()
        self.cfg["storage"]["db"] = str(self.dbp)
        self.db = Store(str(self.dbp))
        for i in range(1, 7):
            self.db.upsert_post({"source_key": f"k{i}", "text": f"post {i}",
                                 "content_hash": f"h{i}"})
            self.db.approve_to_pool(i)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_enabled_targets_and_snapshot(self):
        self.assertEqual(tmod.active_target_count(self.cfg, self.db), 1)
        tmod.upsert_created_target(self.db, "pdTEST1", "gid1", "测试频道",
                                   "https://pd.qq.com/g/pdTEST1", "2175075194", True)
        self.assertEqual(tmod.active_target_count(self.cfg, self.db), 2)
        tgs = tmod.enabled_targets(self.cfg, self.db)
        self.assertEqual(len(tgs), 2)
        self.assertTrue(tgs[0]["is_main"])
        rows = tmod.snapshot_post_targets(self.db, 1, tgs)
        self.assertEqual([r["guild_number"] for r in rows],
                         [tmod.main_target(self.cfg)["guild_number"], "pdTEST1"])
        # 停用后：待发行标记 skipped，active_target_count 回到 1
        tmod.set_created_target_enabled(self.db, "pdTEST1", False)
        self.assertEqual(tmod.active_target_count(self.cfg, self.db), 1)
        rows2 = tmod.get_post_target_rows(self.db, 1)
        extra = next(r for r in rows2 if r["guild_number"] == "pdTEST1")
        self.assertEqual(extra["status"], "skipped")

    def test_quota_divided_by_target_count(self):
        tmod.upsert_created_target(self.db, "pdTEST2", "gid2", "测试频道2",
                                   "https://pd.qq.com/g/pdTEST2", "2175075194", True)
        q = accmod.day_quotas(self.cfg, self.db)
        self.assertTrue(q)
        for uin, cap in q.items():
            self.assertLessEqual(cap, 2)  # max_per_day=4 / 2 个目标
        p = Planner(self.db, self.cfg)
        self.assertEqual(p.target_n, 2)
        self.assertEqual(p.caps, sum(2 for _ in q))

    def test_plan_snapshot_and_legacy_no_snapshot(self):
        # 建附加目标 + 新排期帖写快照
        tmod.upsert_created_target(self.db, "pdTEST3", "gid3", "测试频道3",
                                   "https://pd.qq.com/g/pdTEST3", "2175075194", True)
        # 历史已排期帖（无目标快照）不能被补上新频道
        self.db.upsert_post({"source_key": "legacy", "text": "legacy", "content_hash": "hl"})
        lid = self.db.conn.execute(
            "SELECT id FROM posts WHERE source_key='legacy'").fetchone()[0]
        self.db.set_scheduled(lid, "2026-12-30 20:00:00", "2175075194")
        Planner(self.db, self.cfg).plan_fill()
        new_rows = self.db.conn.execute(
            "SELECT id FROM posts WHERE status='scheduled' AND id<>? ORDER BY id", (lid,)).fetchall()
        self.assertTrue(new_rows)
        tr = tmod.get_post_target_rows(self.db, new_rows[0]["id"])
        self.assertEqual({r["guild_number"] for r in tr},
                         {tmod.main_target(self.cfg)["guild_number"], "pdTEST3"})
        self.assertEqual(tmod.get_post_target_rows(self.db, lid), [])

    def test_ensure_adds_all_enabled_channels(self):
        # 新频道在帖子排期后创建：发布前 ensure 会自动补齐到所有启用频道
        tmod.upsert_created_target(self.db, "pdTEST5", "gid5", "测试频道5",
                                   "https://pd.qq.com/g/pdTEST5", "2175075194", True)
        tgs = tmod.enabled_targets(self.cfg, self.db)
        tmod.snapshot_post_targets(self.db, 1, tgs[:1])  # 只有主频道快照
        rows = tmod.ensure_targets_for_publish(self.cfg, self.db, 1)
        self.assertEqual({r["guild_number"] for r in rows},
                         {tmod.main_target(self.cfg)["guild_number"], "pdTEST5"})
        # 历史无快照排期帖发布时也补齐所有启用频道
        self.db.upsert_post({"source_key": "legacy2", "text": "legacy2", "content_hash": "hl2"})
        lid = self.db.conn.execute(
            "SELECT id FROM posts WHERE source_key='legacy2'").fetchone()[0]
        self.db.set_scheduled(lid, "2026-12-30 21:00:00", "2175075194")
        rows2 = tmod.ensure_targets_for_publish(self.cfg, self.db, lid)
        self.assertEqual(len(rows2), 2)


    def test_daily_posts_override(self):
        tmod.upsert_created_target(self.db, "pdTEST6", "gid6", "测试频道6",
                                   "https://pd.qq.com/g/pdTEST6", "2175075194", True)
        accs = [a for a in cfgmod.accounts(self.cfg) if a.get("enabled")]
        n = max(1, len(accs))
        auto_cap = sum(max(0, int(a["max_per_day"]) // 2) for a in accs)
        want = int(ramp.effective_target(self.db, self.cfg) or 0)
        expect_auto = min(want, auto_cap) if want else auto_cap
        # 自动：受单号上限折算约束
        self.assertEqual(Planner(self.db, self.cfg).day_target, expect_auto)
        self.assertEqual(sum(accmod.day_quotas(self.cfg, self.db).values()), expect_auto)
        # 自定义 12 帖：启用账号均分，不受单号上限限制
        self.db.set_setting(ramp.DAILY_POSTS_KEY, "12")
        self.assertEqual(ramp.effective_target(self.db, self.cfg), 12)
        self.assertEqual(Planner(self.db, self.cfg).day_target, 12)
        q = accmod.day_quotas(self.cfg, self.db)
        self.assertEqual(sum(q.values()), 12)
        self.assertEqual(set(q.values()), {12 // n, 12 - (12 // n) * (n - 1)} - {12 // n} | {12 // n})
        # 恢复自动
        self.db.set_setting(ramp.DAILY_POSTS_KEY, "")
        self.assertEqual(Planner(self.db, self.cfg).day_target, expect_auto)

    def test_partial_failure_retry_only_failed_target(self):
        tmod.upsert_created_target(self.db, "pdTEST4", "gid4", "测试频道4",
                                   "https://pd.qq.com/g/pdTEST4", "2175075194", True)
        tgs = tmod.enabled_targets(self.cfg, self.db)
        tmod.snapshot_post_targets(self.db, 1, tgs)
        post = self.db.get(1)
        app = webmod.App(self.cfg)
        state = {"fail_first": True, "calls": []}

        def fake_publish(ctx, cfg, post, dry_run=False, meta=None, target=None):
            gn = target["guild_number"]
            state["calls"].append(gn)
            if gn == "pdTEST4" and state["fail_first"]:
                state["fail_first"] = False
                return False, "boom"
            meta["poster_id"] = "p-" + gn
            return True, "发布成功 id=fid-" + gn

        orig_pp, orig_vp, orig_sleep = webmod.publish_post, webmod.verify_published, time.sleep
        webmod.publish_post = fake_publish
        webmod.verify_published = lambda *a, **k: (False, "x")
        time.sleep = lambda s: None
        try:
            ok1, _ = app._publish_targets(self.db, object(), post, "2175075194", {})
            self.assertFalse(ok1)
            self.assertEqual(state["calls"],
                             [tmod.main_target(self.cfg)["guild_number"], "pdTEST4"])
            state["calls"].clear()
            meta = {}
            ok2, detail = app._publish_targets(self.db, object(), post, "2175075194", meta)
            self.assertTrue(ok2)
            self.assertEqual(state["calls"], ["pdTEST4"])   # 主频道不重发
            self.assertIn("id=fid-", detail)
            rows = tmod.get_post_target_rows(self.db, 1)
            self.assertTrue(all(r["status"] == "published" for r in rows))
        finally:
            webmod.publish_post, webmod.verify_published, time.sleep = orig_pp, orig_vp, orig_sleep


if __name__ == "__main__":
    unittest.main()
