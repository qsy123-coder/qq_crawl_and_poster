# -*- coding: utf-8 -*-
"""合并记录投递历史 + 防重复排期 单测。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from qq_feed import merged_sched as sched
from qq_feed import merged_store as ms
from qq_feed.store import Store


def _add_record(store, sender="x", status="approved", account="1420286242"):
    cur = store.conn.execute(
        "INSERT INTO merged_records(source_group,card_msg_id,title,sender,status,"
        "account_uin,nodes_json,images_json) VALUES(?,?,?,?,?,?,?,?)",
        ("g1", f"m{store.conn.total_changes}{sender}{status}", sender, sender,
         status, account, "[]", "[]"))
    store.conn.commit()
    return int(cur.lastrowid)


class TestMergedDeliveries(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqmdel_"))
        self.dbp = str(self.tmp / "t.db")
        ms.ensure_schema(self.dbp)
        self.store = Store(self.dbp)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _add_del(self, rid, gid, when, uin="1420286242"):
        ms.add_delivery(self.dbp, rid, "group", gid, account_uin=uin,
                        msg_id="m" + gid, sent_at=when, source="auto")

    def test_backfill_idempotent(self):
        self.store.conn.execute(
            "DELETE FROM settings WHERE k='merged_deliveries_backfill_v1'")
        cur = self.store.conn.execute(
            "INSERT INTO merged_records(source_group,card_msg_id,title,status,"
            "target_type,target_id,sent_at,sent_msg_id,sent_by,account_uin) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("g1", "c1", "旧记录", "sent", "group", "342432956",
             "2026-12-15 12:33:18", "1096588832", "1420286242", "1420286242"))
        rid = int(cur.lastrowid)
        self.store.conn.commit()
        self.store.close()
        ms.ensure_schema(self.dbp)   # 第一次：回填
        self.store = Store(self.dbp)
        row = ms.get_record(self.dbp, rid)
        self.assertEqual(row["status"], "approved")
        dels = ms.list_deliveries(self.dbp, rid)
        self.assertEqual(len(dels), 1)
        d = dels[0]
        self.assertEqual(d["target_type"], "group")
        self.assertEqual(d["target_id"], "342432956")
        self.assertEqual(d["account_uin"], "1420286242")
        self.assertEqual(d["msg_id"], "1096588832")
        self.assertEqual(d["source"], "backfill")
        # 第二次 ensure_schema 不重复回填
        ms.ensure_schema(self.dbp)
        self.assertEqual(len(ms.list_deliveries(self.dbp, rid)), 1)

    def test_delivery_summary_and_virtual_sent(self):
        a = _add_record(self.store, "A", status="approved")
        b = _add_record(self.store, "B", status="pending")
        self._add_del(a, "100", "2026-12-18 10:00:00")
        self._add_del(a, "100", "2026-12-18 11:00:00")
        self._add_del(a, "200", "2026-12-18 12:00:00")
        ms.add_delivery(self.dbp, a, "self", "1420286242",
                        account_uin="1420286242", sent_at="2026-12-18 12:30:00")
        summ = ms.delivery_summary(self.dbp, a)
        self.assertEqual(summ["delivery_count"], 4)
        self.assertEqual(summ["delivery_group_count"], 2)
        self.assertEqual(summ["last_delivery_at"], "2026-12-18 12:30:00")
        # 虚拟「已投递」只返回有群投递历史的记录
        rows = ms.list_records(self.dbp, status="sent")
        self.assertEqual([r["id"] for r in rows], [a])
        self.assertEqual(ms.counts(self.dbp)["sent"], 1)
        # 今日群投递次数只算 group，且按账号过滤
        self.assertEqual(ms.today_delivery_count(self.dbp, "1420286242", "2026-12-18"), 3)
        self.assertEqual(ms.today_delivery_count(self.dbp, "999", "2026-12-18"), 0)
        # 群维度统计
        stats = ms.delivery_stats_by_target(self.dbp)
        self.assertEqual(stats["100"]["delivered_records"], 1)
        self.assertEqual(stats["200"]["last_delivered_at"], "2026-12-18 12:00:00")
        self.assertNotIn("1420286242", stats)   # self 不计入群统计

    def test_record_priority_never_sent_first(self):
        a = _add_record(self.store, "A", status="approved")
        b = _add_record(self.store, "B", status="approved")
        c = _add_record(self.store, "C", status="approved")
        # C 发过 3 个群，B 发过 1 个群，A 没发过
        for g in ("1", "2", "3"):
            self._add_del(c, g, "2026-12-18 10:00:00")
        self._add_del(b, "1", "2026-12-18 09:00:00")
        self.assertEqual(sched.pick_record_id(self.store, "1420286242"), a)
        # A 也发过 1 个群（更晚）之后：B（1 群更早）优先于 A，再是 C
        self._add_del(a, "5", "2026-12-18 12:00:00")
        self.assertEqual(sched.pick_record_id(self.store, "1420286242"), b)
        # 同群数按最近投递时间升序：B 最老
        self._add_del(b, "2", "2026-12-18 13:00:00")  # B 变 2 群
        self.assertEqual(sched.pick_record_id(self.store, "1420286242"), a)

    def test_group_priority_unsent_then_oldest(self):
        groups = [{"id": "100", "name": "G100"}, {"id": "200", "name": "G200"},
                  {"id": "300", "name": "G300"}]
        rid = _add_record(self.store, "A", status="approved")
        # 游标 0：没发过 → 100
        g, idx = sched.pick_group_for_record(self.store, groups, 0, rid)
        self.assertEqual(g["id"], "100")
        # 发过 100 后，游标 0 从 100 开始找第一个没发过的 → 200
        self._add_del(rid, "100", "2026-12-18 10:00:00")
        self.assertEqual(sched.pick_group_for_record(self.store, groups, 0, rid)[0]["id"], "200")
        # 游标 1：从 200 开始，200 没发过 → 200
        self.assertEqual(sched.pick_group_for_record(self.store, groups, 1, rid)[0]["id"], "200")
        # 100、200 都发过 → 300
        self._add_del(rid, "200", "2026-12-18 11:00:00")
        self.assertEqual(sched.pick_group_for_record(self.store, groups, 0, rid)[0]["id"], "300")
        # 全部发过：选最久没发过的（100 最早）
        self._add_del(rid, "300", "2026-12-18 12:00:00")
        self.assertEqual(sched.pick_group_for_record(self.store, groups, 1, rid)[0]["id"], "100")
        # 同时间：按轮换顺序靠前者（游标 1 → 200 先）
        self._add_del(rid, "100", "2026-12-18 13:00:00")
        self.assertEqual(sched.pick_group_for_record(self.store, groups, 1, rid)[0]["id"], "200")


    def test_record_priority_recently_approved_first(self):
        a = _add_record(self.store, "A", status="approved")
        b = _add_record(self.store, "B", status="approved")
        self.store.conn.execute("UPDATE merged_records SET reviewed_at=? WHERE id=?",
                                ("2026-12-18 10:00:00", a))
        self.store.conn.execute("UPDATE merged_records SET reviewed_at=? WHERE id=?",
                                ("2026-12-18 12:00:00", b))
        self.store.conn.commit()
        self._add_del(a, "1", "2026-12-18 09:00:00")
        self._add_del(b, "1", "2026-12-18 13:00:00")
        # 同为已发 1 个群：最新通过的 B 优先于 A（对齐 /merged 已通过列表顺序）
        self.assertEqual(sched.pick_record_id(self.store, "1420286242"), b)

    def test_snapshot_overdue_warning_and_recovery(self):
        import json as _json
        import time as _time
        from types import SimpleNamespace
        from qq_feed import merged_web
        from unittest.mock import patch

        rid = _add_record(self.store, "A", status="approved")
        self.store.conn.execute(
            "INSERT OR REPLACE INTO settings(k,v) VALUES(?,?)",
            ("groups_1420286242", _json.dumps([{"id": "100", "name": "G100", "member_count": 50}])))
        self.store.conn.commit()
        cfg = {
            "storage": {"db": self.dbp, "media_dir": str(self.tmp / "media")},
            "merged": {
                "attribution_uin": "3092213701", "source_uin": "3372543343",
                "send_uin": "1420286242",
                "schedule": {"enabled": True, "uin": "1420286242",
                             "accounts": ["1420286242"], "gap_minutes": 90,
                             "jitter_minutes": 0, "window": ["00:00", "23:59"],
                             "max_per_day": 6},
            },
        }
        dbp = self.dbp
        class FakeApp:
            def __init__(self, c): self.cfg = c
            def db(self): return Store(dbp)
        app = FakeApp(cfg)
        db = app.db()
        db.set_setting("merged_sched_enabled_1420286242", "1")
        db.set_setting("merged_sched_next_1420286242", str(int(_time.time() + 3600)))
        db.set_setting("merged_sched_error_1420286242", "切换到署名号 3092213701 失败：等待超时")
        db.set_setting("merged_sched_fail_since_1420286242", str(int(_time.time() - 900)))
        db.close()
        snap = sched.snapshot(app, "1420286242")
        self.assertTrue(snap["overdue"])
        self.assertEqual(snap["overdue_kind"], "error")
        self.assertGreaterEqual(snap["overdue_seconds"], 800)
        self.assertIn("切换", snap["last_error"])

        # 无 error、但 next_at 已过期 3 分钟以上 → missed
        db = app.db()
        db.set_setting("merged_sched_error_1420286242", "")
        db.set_setting("merged_sched_fail_since_1420286242", "")
        db.set_setting("merged_sched_next_1420286242", str(int(_time.time() - 600)))
        db.close()
        snap2 = sched.snapshot(app, "1420286242")
        self.assertTrue(snap2["overdue"])
        self.assertEqual(snap2["overdue_kind"], "missed")

        # 失败写入 fail_since；成功后清除
        db = app.db()
        db.set_setting("merged_sched_next_1420286242", "0")
        db.close()
        with patch.object(merged_web, "_send_one",
                          return_value={"ok": False, "error": "切换到署名号失败"}):
            r1 = sched._tick_one(app, "1420286242", force=True)
        self.assertFalse(r1.get("ok"))
        db = app.db()
        self.assertTrue(db.get_setting("merged_sched_fail_since_1420286242"))
        self.assertTrue(db.get_setting("merged_sched_error_1420286242"))
        db.set_setting("merged_sched_next_1420286242", "0")
        db.close()
        with patch.object(merged_web, "_send_one",
                          return_value={"ok": True, "rid": rid, "group": "100",
                                        "msg_id": "m1"}):
            r2 = sched._tick_one(app, "1420286242", force=True)
        self.assertTrue(r2.get("ok"))
        db = app.db()
        self.assertFalse(db.get_setting("merged_sched_fail_since_1420286242"))
        self.assertFalse(db.get_setting("merged_sched_error_1420286242"))
        db.close()



if __name__ == "__main__":
    unittest.main()
