# -*- coding: utf-8 -*-
"""频道扩展：发现解析/筛选/打分与内容复用队列 单测。"""
from __future__ import annotations

import base64
import sqlite3
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from qq_feed import expand as ex
from qq_feed import expand_store as es
from qq_feed.store import Store


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _item(gn, gid, name, desc, labels):
    inner = {
        "icon": {"icon_link": "https://x/icon.png"},
        "title": {"text": name, "jump_link": {"type": 2, "guild_jump": {
            "guild_id": int(gid), "join_guild_sig": "SIG",
            "join_status": 1, "guild_number": gn}}},
        "sub_title": {"text": desc},
        "top_label": [{"text": {"text": t}} for t in labels],
        "button": {"title": "加入"},
    }
    outer = {"template_id": 9, "data": _b64(json.dumps(inner, ensure_ascii=False))}
    return {"biz_id": 20, "id": str(gid), "name": name,
            "layout_content": _b64(json.dumps(outer, ensure_ascii=False))}


class TestExpand(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqexpand_"))
        self.db = str(self.tmp / "t.db")
        self.store = Store(self.db)
        es.ensure_schema(self.db)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_member_active(self):
        self.assertEqual(ex.parse_member_count("4.9万成员"), 49000)
        self.assertEqual(ex.parse_member_count("7336成员"), 7336)
        self.assertEqual(ex.parse_member_count("1.2亿成员"), 120000000)
        self.assertEqual(ex.parse_member_count("abc"), 0)
        self.assertEqual(ex.parse_active("单天636人活跃｜516条发言"), (636, 516))
        self.assertEqual(ex.parse_active("单天 12 人活跃 | 30 条发言"), (12, 30))
        self.assertEqual(ex.parse_active("7336成员"), (0, 0))

    def test_parse_search_items(self):
        items = [
            _item("pd1", "111", "Galgame小屋", "galgame 交流 二次元",
                  ["1200成员", "单天50人活跃｜30条发言"]),
            {"biz_id": 1, "name": "", "layout_content": _b64(json.dumps({"template_id": 6}))},
        ]
        got = ex.parse_search_items(items, "galgame")
        self.assertEqual(len(got), 1)
        c = got[0]
        self.assertEqual(c["guild_number"], "pd1")
        self.assertEqual(c["guild_id"], "111")
        self.assertEqual(c["name"], "Galgame小屋")
        self.assertEqual(c["member_count"], 1200)
        self.assertEqual(c["daily_active"], 50)
        self.assertEqual(c["daily_messages"], 30)
        self.assertEqual(c["recent_posts_7d"], 210)
        self.assertEqual(c["join_sig"], "SIG")

    def test_filter_and_score(self):
        cfg = ex.cfg_expand({})
        cfg["discover"]["keywords"].append("galgame")
        self.assertIn("galgame", ex.cfg_expand({})["discover"]["keywords"])
        cands = [
            {  # 达标：1200 人、日发言 5（周 35）、galgame 关键词
                "guild_number": "ok1", "name": "Galgame交流", "description": "二次元",
                "member_count": 1200, "daily_messages": 5, "recent_posts_7d": 35},
            {  # 成员太小
                "guild_number": "small", "name": "Galgame小窝", "description": "",
                "member_count": 100, "daily_messages": 50, "recent_posts_7d": 350},
            {  # 成员太大（超过 10 万上限）
                "guild_number": "big", "name": "Galgame大站", "description": "",
                "member_count": 150000, "daily_messages": 900, "recent_posts_7d": 6300},
            {  # 不活跃：周帖 7 < 10
                "guild_number": "dead", "name": "Galgame养老", "description": "",
                "member_count": 800, "daily_messages": 1, "recent_posts_7d": 7},
            {  # 主频道排除
                "guild_number": "main", "name": "Galgame", "description": "",
                "member_count": 800, "daily_messages": 20, "recent_posts_7d": 140},
            {  # 负向关键词
                "guild_number": "neg", "name": "女装宝妈交流", "description": "",
                "member_count": 500, "daily_messages": 20, "recent_posts_7d": 140},
        ]
        out = ex.filter_candidates(cands, cfg, main_guild="main")
        gns = [c["guild_number"] for c in out]
        self.assertIn("ok1", gns)
        self.assertNotIn("small", gns)
        self.assertNotIn("big", gns)
        self.assertNotIn("dead", gns)
        self.assertNotIn("main", gns)
        self.assertNotIn("neg", gns)
        ok = next(c for c in out if c["guild_number"] == "ok1")
        self.assertGreaterEqual(ok["score"], 40)
        self.assertIn("galgame", ok["score_reason"].lower())

    def test_channel_store_and_cooldown(self):
        es.upsert_channel(self.db, {
            "guild_number": "pd1", "guild_id": "1", "name": "测试频道",
            "member_count": 500, "score": 80, "score_reason": "x",
            "source_keyword": "galgame", "status": "candidate"})
        self.assertEqual(es.get_channel(self.db, "pd1")["name"], "测试频道")
        es.update_channel(self.db, "pd1", status="joined")
        # 候选数据再更新不覆盖 joined 状态
        es.upsert_channel(self.db, {
            "guild_number": "pd1", "guild_id": "1", "name": "测试频道2",
            "member_count": 600, "status": "candidate"})
        ch = es.get_channel(self.db, "pd1")
        self.assertEqual(ch["status"], "joined")
        self.assertEqual(ch["name"], "测试频道2")
        # 加入关系
        es.upsert_membership(self.db, "1420286242", "pd1", "joined")
        self.assertEqual(es.join_count_today(self.db, "1420286242"), 1)
        self.assertEqual(len(es.joined_channels_for_account(self.db, "1420286242")), 1)
        # 同号同频道冷却
        es.create_job(self.db, 1, "pd1", "1420286242")
        es.update_job(self.db, 1, status="published", published_at=es.now_str())
        self.assertFalse(es.account_channel_cooldown_ok(self.db, "1420286242", "pd1", days=7))
        old = (datetime.now() - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S")
        es.update_job(self.db, 1, published_at=old)
        self.assertTrue(es.account_channel_cooldown_ok(self.db, "1420286242", "pd1", days=7))

    def test_pick_content_post_and_dedupe(self):
        img = self.tmp / "a.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("k1", "h1", "测试帖", "正文", "approved",
             json.dumps([str(img)]), "[]"))
        self.store.conn.commit()
        es.pool_add(self.db, [1], "test")
        p = ex.pick_content_post(self.db, "pd1")
        self.assertIsNotNone(p)
        self.assertEqual(p["id"], 1)
        es.create_job(self.db, 1, "pd1", "1420286242")
        self.assertIsNone(ex.pick_content_post(self.db, "pd1"))
        # 共享已通过独占分配：已被扩展排期占用的帖子不会再分给其他频道
        self.assertIsNone(ex.pick_content_post(self.db, "pd2"))
        # 另有一条已通过时可以继续分配
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("k2", "h2", "测试帖2", "正文", "approved",
             json.dumps([str(img)]), "[]"))
        self.store.conn.commit()
        pid2 = self.store.conn.execute("SELECT id FROM posts WHERE source_key='k2'").fetchone()["id"]
        es.pool_add(self.db, [pid2], "test")
        p2 = ex.pick_content_post(self.db, "pd2")
        self.assertIsNotNone(p2)
        self.assertEqual(p2["id"], pid2)

    def test_pick_content_post_reuses_main_scheduled_and_published(self):
        img = self.tmp / "reuse.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        for key, status in [("main_sched", "scheduled"), ("main_pub", "published")]:
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (key, key, key, "正文", status, media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts").fetchall()]
        es.pool_add(self.db, ids, "test")
        picked = ex.pick_content_post(self.db, "pd-reuse")
        self.assertIsNotNone(picked)
        self.assertIn(picked["status"], ("scheduled", "published"))
        # 扩展占用一次后不会再被其它扩展频道重复分配，但主频道排期入口不受影响
        es.create_job(self.db, picked["id"], "pd-reuse", "u1")
        picked2 = ex.pick_content_post(self.db, "pd-other")
        self.assertIsNotNone(picked2)
        self.assertNotEqual(picked2["id"], picked["id"])

    def test_pick_content_post_skips_video(self):
        img = self.tmp / "b.jpg"
        vid = self.tmp / "b.mp4"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        vid.write_bytes(b"0" * 5000)
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("k2", "h2", "视频帖", "正文", "approved",
             json.dumps([str(img), str(vid)]), "[]"))
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("k3", "h3", "图文帖", "正文", "approved",
             json.dumps([str(img)]), "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts").fetchall()]
        es.pool_add(self.db, ids, "test")
        p = ex.pick_content_post(self.db, "pd9")
        self.assertIsNotNone(p)
        self.assertEqual(p["source_key"], "k3")

    def test_join_state_detection(self):
        st = {"title": "galgame分享交流", "my": ["Cosplay美少女鉴赏频道", "galgame分享交流"],
              "join_visible": False}
        self.assertTrue(ex._is_joined_state(st, "galgame分享交流"))
        st2 = {"title": "美女瑜伽裤紧身牛仔裤穿搭",
               "my": ["Cosplay美少女鉴赏频道", "galgame分享交流"],
               "join_visible": True}
        self.assertFalse(ex._is_joined_state(st2, "美女瑜伽裤紧身牛仔裤穿搭"))

    def test_delete_channel_completely_and_blacklist(self):
        es.upsert_channel(self.db, {
            "guild_number": "pd-del", "guild_id": "9", "name": "待删除频道",
            "member_count": 500, "score": 80, "score_reason": "x",
            "source_keyword": "test", "status": "joined"})
        es.upsert_membership(self.db, "1420286242", "pd-del", "joined")
        es.create_job(self.db, 1, "pd-del", "1420286242")
        self.assertIn("pd-del", [c["guild_number"] for c in es.list_channels(self.db)])
        res = es.delete_channel(self.db, "pd-del")
        self.assertEqual(res["channels"], 1)
        self.assertEqual(res["memberships"], 1)
        self.assertEqual(res["jobs"], 1)
        self.assertIsNone(es.get_channel(self.db, "pd-del"))
        self.assertEqual(es.list_memberships(self.db, guild_number="pd-del"), [])
        self.assertEqual(es.list_jobs(self.db), [])
        self.assertIn("pd-del", es.deleted_channel_numbers(self.db))
        es.undelete_channel(self.db, "pd-del")
        self.assertNotIn("pd-del", es.deleted_channel_numbers(self.db))

    def test_schedule_plan_window_cap_and_cooldown(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime as dt
        from qq_feed import config as cfgmod
        img = self.tmp / "sched.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(4):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"sp{i}", f"sh{i}", "t", "排期测试", "approved", media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts").fetchall()]
        es.pool_add(self.db, ids, "test")
        es.upsert_channel(self.db, {
            "guild_number": "pd-sched", "guild_id": "9", "name": "排期频道",
            "member_count": 500, "score": 80, "score_reason": "x",
            "source_keyword": "galgame", "status": "joined"})
        es.upsert_membership(self.db, "u1", "pd-sched", "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["schedule"] = {
            "enabled": True, "lookahead_days": 3, "window": ["12:30", "23:00"],
            "max_per_account_day": 1, "max_total_per_day": 1,
            "respect_account_cap": False,
        }
        app = SimpleNamespace(cfg=cfg)
        acct = {"uin": "u1", "name": "u1", "enabled": True, "max_per_day": 4,
                "gap_minutes": 90, "profile_dir": str(self.tmp), "proxy": ""}
        now = dt(2026, 12, 20, 16, 0, 0)
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]), \
                patch.object(ex.browsemod, "auth_expiry", return_value=0):
            r = ex.plan_schedule(app, now=now, days=3)
            self.assertTrue(r.get("ok"), r)
            # 1 个可用账号 × 每号每日 1 条 × 3 天库存 = 3 条（每天 1 条）
            self.assertEqual(r["created"], 3)
            self.assertEqual(r["inventory_count"], 3)
            self.assertEqual(r["inventory_target"], 3)
            sched = es.list_scheduled(self.db)
            self.assertEqual(len(sched), 3)
            self.assertEqual(sched[0]["account_uin"], "u1")
            t = ex._parse_local(sched[0]["scheduled_at"])
            self.assertIsNotNone(t)
            self.assertGreaterEqual(t, now)
            self.assertEqual(t.hour >= 12 and t.hour <= 23, True)
            days_used = {ex._parse_local(j["scheduled_at"]).date() for j in sched}
            self.assertEqual(len(days_used), 3)
            r2 = ex.plan_schedule(app, now=now, days=3)
            self.assertEqual(r2["created"], 0)
            self.assertEqual(r2["kept"], 3)
            # 发布后库存空出 1 个位置：一键排期把库存补回 3/3
            es.update_job(self.db, sched[0]["id"], status="published",
                          published_at=sched[0]["scheduled_at"])
            r3 = ex.plan_schedule(app, now=now, days=3)
            self.assertEqual(r3["created"], 1)
            sched3 = es.list_scheduled(self.db)
            self.assertEqual(len(sched3), 3)

    def test_expand_consumed_post_hidden_from_visible_pool(self):
        img = self.tmp / "consumed.jpg"
        img.write_bytes(bytes([0xff,0xd8,0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("cv1", "ch1", "已通过帖", "正文", "approved", media, "[]"))
        self.store.conn.commit()
        pid = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='cv1'").fetchone()["id"]
        es.pool_add(self.db, [pid], "manual")
        self.assertEqual(es.pool_count(self.db), 1)
        self.assertEqual(self.store.counts().get("pool", 0), 1)
        # 频道扩展一键排期生成 scheduled job 后，已通过 UI 立即过滤掉；
        # 底层 post_pool 仍保留，供其他频道继续复用。
        es.create_job(self.db, pid, "pd-consume", "u1",
                      scheduled_at="2026-12-21 13:00:00")
        self.assertEqual(es.pool_count(self.db), 0)
        self.assertEqual(es.stats(self.db).get("pool"), 0)
        self.assertEqual(self.store.counts().get("pool", 0), 0)
        self.assertEqual(self.store.list_page(status="pool")[1], 0)
        self.assertIn(pid, es.pool_ids(self.db))

    def test_schedule_inventory_days_and_per_account_cap(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime as dt
        from qq_feed import config as cfgmod
        img = self.tmp / "inv.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(30):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"iv{i}", f"ih{i}", "t", "库存测试", "approved", media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts").fetchall()]
        es.pool_add(self.db, ids, "test")
        es.upsert_channel(self.db, {
            "guild_number": "pd-inv", "guild_id": "9", "name": "库存频道",
            "member_count": 500, "score": 80, "score_reason": "x",
            "source_keyword": "galgame", "status": "joined"})
        uins = ["u1", "u2", "u3", "u4"]
        for u in uins:
            es.upsert_membership(self.db, u, "pd-inv", "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["channel_republish_days"] = 0
        cfg["expand"]["schedule"] = {
            "enabled": True, "inventory_days": 3,
            "window": ["12:30", "23:00"], "max_per_account_day": 2,
            "max_total_per_day": 8, "respect_account_cap": False,
        }
        app = SimpleNamespace(cfg=cfg)
        accs = [{"uin": u, "name": u, "enabled": True, "max_per_day": 4,
                 "gap_minutes": 30, "profile_dir": str(self.tmp), "proxy": ""} for u in uins]
        now = dt(2026, 12, 20, 12, 0, 0)
        with patch.object(ex.cfgmod, "accounts", return_value=accs),                 patch.object(ex.browsemod, "auth_expiry", return_value=0):
            r = ex.plan_schedule(app, now=now)
            self.assertTrue(r.get("ok"), r)
            # 4 个号 × 每号每天 2 条 = 8 条/天；3 天库存 = 24 条
            self.assertEqual(r["inventory_days"], 3)
            self.assertEqual(r["max_per_account_day"], 2)
            self.assertEqual(r["daily_total"], 8)
            self.assertEqual(r["inventory_target"], 24)
            self.assertEqual(r["inventory_count"], 24)
            self.assertEqual(r["created"], 24)
            sched = es.list_scheduled(self.db)
            self.assertEqual(len(sched), 24)
            per_acc = {}
            per_day = {}
            for j in sched:
                per_acc[j["account_uin"]] = per_acc.get(j["account_uin"], 0) + 1
                t = ex._parse_local(j["scheduled_at"])
                self.assertIsNotNone(t)
                self.assertGreaterEqual(t.date(), now.date())
                self.assertLessEqual(t.date(), (now + timedelta(days=2)).date())
                key = (t.date().isoformat(), j["account_uin"])
                per_day[key] = per_day.get(key, 0) + 1
            self.assertTrue(all(v == 6 for v in per_acc.values()), per_acc)
            self.assertEqual(set(per_acc), set(uins))
            self.assertTrue(all(v == 2 for v in per_day.values()), per_day)
            # 缩减库存天数到 2 天：目标 16 条，多出的排期释放回共享已通过池
            cfg["expand"]["schedule"]["inventory_days"] = 2
            r2 = ex.plan_schedule(app, now=now)
            self.assertEqual(r2["inventory_target"], 16)
            self.assertEqual(r2["inventory_count"], 16)
            self.assertEqual(r2["dropped"], 8)
            self.assertEqual(len(es.list_scheduled(self.db)), 16)

    def test_rejoin_orphan_account_after_channel_delete(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from qq_feed import config as cfgmod
        from qq_feed import expand_web as ew
        es.upsert_channel(self.db, {
            "guild_number": "pd-keep", "guild_id": "1", "name": "保留频道",
            "member_count": 500, "status": "joined"})
        es.upsert_membership(self.db, "u1", "pd-keep", "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        accs = [{"uin": "u1", "name": "u1", "enabled": True},
                {"uin": "u2", "name": "u2", "enabled": True}]
        app = SimpleNamespace(cfg=cfg)
        with patch.object(ew.cfgmod, "accounts", return_value=accs),                 patch.object(ex, "join_channel", return_value=(True, "加入成功")):
            got = ew._rejoin_orphan_accounts(app, self.db)
        self.assertEqual(got, ["u2"])
        self.assertTrue(es.list_memberships(self.db, account_uin="u2",
                                            guild_number="pd-keep", state="joined"))

    def test_acg_filter_and_post_restriction(self):
        cfg = ex.cfg_expand({})
        # 发帖限制文本识别
        for txt in ["加入频道满7天后才能发帖", "新成员加入7天内不能发言",
                    "加入7天后才可发帖", "仅管理员可发帖", "发帖需审核"]:
            self.assertTrue(ex.detect_post_restriction(txt), txt)
        self.assertEqual(ex.detect_post_restriction("禁止发黄赌毒、违规引流"), "")
        self.assertEqual(ex.detect_post_restriction("欢迎galgame同好加入"), "")
        # 内容规则（禁止打广告发布 / 不允许开黄腔，发布 / 禁止发布广告）不能误判为发帖权限受限
        self.assertEqual(ex.detect_post_restriction("禁止一切打广告发布"), "")
        self.assertEqual(ex.detect_post_restriction("不允许开黄腔，发布"), "")
        self.assertEqual(ex.detect_post_restriction("禁止发布广告"), "")
        self.assertEqual(ex.detect_post_restriction("违者禁言"), "")
        self.assertFalse(ex.detect_post_restriction("违者禁言"))
        self.assertTrue(ex.detect_post_restriction("禁言中，约9小时4分钟后可"))
        # 帖子/评论正文里带「1天前……不能……评论」不能被当成发帖时长限制
        self.assertEqual(ex.detect_post_restriction(
            "1天前某家的车速能不能赶上冲浪手速，频道才评论"), "")
        self.assertEqual(ex.detect_post_restriction(
            "4小时前不战斗就无法生存吗，你这家伙2评论"), "")
        self.assertTrue(ex.detect_post_restriction("加入7天后不能发帖"))
        for txt in ["禁止发帖", "不允许发布内容", "在本频道禁止发言", "暂无发帖权限"]:
            self.assertTrue(ex.detect_post_restriction(txt), txt)
        # 未加入频道时编辑器默认显示「暂无发帖权限」，加入前不能据此过滤
        self.assertEqual(ex.detect_post_restriction("暂无发帖权限", include_no_permission=False), "")
        # 新增的发帖/加入门槛规则
        for txt in ["申请加入", "加入需审核", "仅限管理员发帖", "频道等级达到5级才能发帖",
                    "需绑定手机号后才能发帖", "全员禁言中", "发帖需要先申请审核",
                    "付费加入", "邀请码才能加入"]:
            self.assertTrue(ex.detect_post_restriction(txt), txt)
        self.assertTrue(ex._is_permission_text("no-permission: 页面提示「暂无发帖权限」，发表请求未发出"))
        self.assertTrue(ex._is_permission_text("发布失败：暂无发帖权限 截图 x.png"))
        self.assertFalse(ex._is_permission_text("no-request 截图 x.png"))
        self.assertFalse(ex._is_permission_text("retcode=250000 服务器错误"))
        cands = [
            {"guild_number": "acg", "name": "galgame资源分享",
             "description": "二次元美少女游戏交流", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "real", "name": "高清美女壁纸8k",
             "description": "真人写真 美女壁纸", "member_count": 800,
             "daily_messages": 20, "recent_joins": 180, "raw_labels": []},
            {"guild_number": "near", "name": "附近人单身美女交流",
             "description": "欢迎大家加入", "member_count": 369,
             "daily_messages": 10, "recent_joins": 421, "raw_labels": []},
            {"guild_number": "restrict", "name": "二次元交流",
             "description": "加入7天后才能发帖", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "yuri", "name": "百合二次元交流",
             "description": "美少女百合向动漫", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "otome", "name": "乙女游戏交流",
             "description": "女性向恋爱游戏", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "applyjoin", "name": "二次元美图",
             "description": "美少女动漫壁纸", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "button_title": "申请加入",
             "raw_labels": []},
            {"guild_number": "levelgate", "name": "二次元动漫社",
             "description": "频道等级达到5级才能发帖", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "shortdrama", "name": "免费看全网短剧电影动漫",
             "description": "二次元动漫", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
            {"guild_number": "commission", "name": "画师约稿接稿联盟",
             "description": "二次元插画", "member_count": 800,
             "daily_messages": 20, "recent_joins": 50, "raw_labels": []},
        ]
        got = ex.filter_candidates(cands, cfg)
        self.assertEqual([c["guild_number"] for c in got], ["acg"])
        self.assertIn("二次元命中", got[0]["score_reason"])

    def test_discover_yield_member_cap_and_active_parsing(self):
        # 「单天/近期 N 人活跃」解析
        self.assertEqual(ex.parse_active("单天856人活跃"), (856, 0))
        self.assertEqual(ex.parse_active("近期841人活跃｜120条发言"), (841, 120))
        self.assertEqual(ex.parse_active("4.5万成员"), (0, 0))
        # 成员上限已放宽到 100000：大频道 + 活跃人数达标可以入库
        cfg = ex.cfg_expand({})
        cands = [
            {"guild_number": "big_ok", "name": "galgame资源分享站",
             "description": "二次元美少女游戏交流", "member_count": 49000,
             "daily_messages": 0, "recent_joins": 0, "daily_active": 640,
             "recent_posts_7d": 0, "raw_labels": ["4.9万成员", "单天640人活跃"]},
            {"guild_number": "too_big", "name": "二次元动漫社区",
             "description": "动漫交流", "member_count": 150000,
             "daily_messages": 0, "recent_joins": 0, "daily_active": 900,
             "recent_posts_7d": 0, "raw_labels": ["15万成员", "单天900人活跃"]},
            {"guild_number": "dead", "name": "galgame交流",
             "description": "二次元美少女游戏", "member_count": 800,
             "daily_messages": 0, "recent_joins": 0, "daily_active": 0,
             "recent_posts_7d": 0, "raw_labels": ["800成员"]},
        ]
        got = ex.filter_candidates(cands, cfg)
        self.assertEqual([c["guild_number"] for c in got], ["big_ok"])

    def test_publish_overview_overdue_and_accounts(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from qq_feed import config as cfgmod
        img = self.tmp / "ov.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(3):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"ov{i}", f"ovh{i}", "t", "概况测试", "approved", media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key LIKE 'ov%' ORDER BY id").fetchall()]
        es.upsert_channel(self.db, {"guild_number": "pd-ov", "guild_id": "1",
                                    "name": "概况频道", "status": "joined", "member_count": 500})
        es.upsert_membership(self.db, "u1", "pd-ov", "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["schedule"] = {"enabled": True, "inventory_days": 3,
                                     "max_per_account_day": 3, "max_total_per_day": 12}
        app = SimpleNamespace(cfg=cfg)
        acct = {"uin": "u1", "name": "测试号", "enabled": True, "max_per_day": 4,
                "profile_dir": str(self.tmp), "proxy": ""}
        now = datetime.now()
        overdue_t = (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
        future_t = (now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        past_pub = now.strftime("%Y-%m-%d %H:%M:%S")
        j_future = es.create_job(self.db, ids[0], "pd-ov", "u1", scheduled_at=future_t)
        j_over = es.create_job(self.db, ids[1], "pd-ov", "u1", scheduled_at=overdue_t)
        j_fail = es.create_job(self.db, ids[2], "pd-ov", "u1", scheduled_at=overdue_t)
        es.update_job(self.db, j_fail, status="failed", attempts=3,
                      last_error="no-request 发布失败", updated_at=past_pub)
        es.update_job(self.db, j_over, attempts=1, last_error="上次失败，等待重试")
        # 今日已发 1 条（用单独 job 记录 published）
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("ovpub", "ovpubh", "t", "已发", "published", media, "[]"))
        pub_pid = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='ovpub'").fetchone()["id"]
        self.store.conn.execute(
            "INSERT INTO expand_jobs(post_id,guild_number,account_uin,status,scheduled_at,"
            "published_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (pub_pid, "pd-ov", "u1", "published", past_pub, past_pub, past_pub, past_pub))
        self.store.conn.commit()
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]), \
                patch.object(ex.browsemod, "auth_expiry", return_value=now.timestamp() + 3600 * 30):
            ov = ex.publish_overview(app)
        self.assertTrue(ov["extension_enabled"])
        self.assertEqual(ov["today_published"], 1)
        self.assertEqual(ov["today_quota"], 3)
        self.assertEqual(ov["scheduled_count"], 2)
        self.assertEqual(ov["next_at"], future_t)
        self.assertEqual(ov["failed_count"], 1)
        self.assertGreaterEqual(ov["overdue_count"], 2)
        kinds = {j["id"]: j["kind"] for j in ov["overdue_jobs"]}
        self.assertEqual(kinds.get(j_over), "overdue")
        self.assertEqual(kinds.get(j_fail), "failed")
        self.assertNotIn(j_future, kinds)
        self.assertEqual(len(ov["accounts"]), 1)
        self.assertTrue(ov["accounts"][0]["login_ok"])
        self.assertTrue(ov["accounts"][0]["proxy_ok"])
        self.assertTrue(ov["accounts"][0]["has_channel"])
        self.assertTrue(ov["overdue_jobs"][0]["guild_name"])
        # 频道被禁用/拉黑后，该频道的失败任务不再作为未发布预警
        es.update_channel(self.db, "pd-ov", status="blocked", disabled=1)
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]), \
                patch.object(ex.browsemod, "auth_expiry", return_value=now.timestamp() + 3600 * 30):
            ov2 = ex.publish_overview(app)
        self.assertEqual(ov2["failed_count"], 0)
        self.assertNotIn(j_fail, {x["id"] for x in ov2["overdue_jobs"]})

    def test_attach_job_media_includes_trailer_for_published(self):
        img = self.tmp / "pub.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        job = {"status": "published", "post_media": json.dumps([str(img)])}
        ex.attach_job_media(job)
        self.assertGreaterEqual(len(job["media_paths"]), 2)
        self.assertTrue(job["media_paths"][-1].endswith("link_white_center.png"))
        self.assertEqual(job["thumb_path"], str(img))
        # 失败/已删除等状态不追加引流图
        job2 = {"status": "failed", "post_media": json.dumps([str(img)])}
        ex.attach_job_media(job2)
        self.assertEqual(len(job2["media_paths"]), 1)

    def test_effective_traffic_text_per_job(self):
        self.assertEqual(ex.effective_traffic_text({"extra_text": ""}, "全局预设"), "全局预设")
        self.assertEqual(ex.effective_traffic_text({"extra_text": "本卡文案"}, "全局预设"), "本卡文案")
        self.assertEqual(ex.effective_traffic_text({"extra_text": ex.TRAFFIC_NONE}, "全局预设"), "")
        self.assertEqual(ex.effective_traffic_text({}, ""), "")

    def test_reschedule_published_job(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from qq_feed import config as cfgmod
        img = self.tmp / "rs.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("rs1", "rsh1", "重排帖", "正文", "approved", media, "[]"))
        self.store.conn.commit()
        pid = self.store.conn.execute("SELECT id FROM posts WHERE source_key='rs1'").fetchone()["id"]
        es.upsert_channel(self.db, {"guild_number": "pd-rs", "guild_id": "1",
                                    "name": "重排频道", "status": "joined", "member_count": 500})
        es.upsert_membership(self.db, "u-rs", "pd-rs", "joined")
        jid = es.create_job(self.db, pid, "pd-rs", "u-rs", scheduled_at="2026-12-21 12:30:00")
        es.update_job(self.db, jid, status="published", published_at="2026-12-21 12:30:30",
                      target_feed_id="B_testfeed", extra_text="本卡预设↓", pinned=0, attempts=1)
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        app = SimpleNamespace(cfg=cfg)
        acct = {"uin": "u-rs", "name": "重排号", "enabled": True, "max_per_day": 4,
                "profile_dir": str(self.tmp), "proxy": ""}
        future = (datetime.now() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]), \
                patch.object(ex.browsemod, "auth_expiry", return_value=0):
            r = ex.reschedule_published_job(app, jid, future)
            self.assertTrue(r.get("ok"), r)
            j = es.get_job(self.db, jid)
            self.assertEqual(j["status"], "scheduled")
            self.assertEqual(j["scheduled_at"], future)
            self.assertIsNone(j["published_at"])
            self.assertEqual(j["target_feed_id"], "")
            self.assertEqual(j["attempts"], 0)
            self.assertEqual(j["pinned"], 1)
            self.assertEqual(j["extra_text"], "本卡预设↓")
            # 非 published 状态不能再重排
            r2 = ex.reschedule_published_job(app, jid, future)
            self.assertFalse(r2.get("ok"))
            # 过去时间拒绝
            es.update_job(self.db, jid, status="published", published_at="2026-12-21 12:30:30")
            r3 = ex.reschedule_published_job(app, jid, "2020-01-01 00:00:00")
            self.assertFalse(r3.get("ok"))

    def test_approve_to_pool_does_not_schedule(self):
        img = self.tmp / "appr.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("ap1", "ah1", "待审帖", "正文", "pending", json.dumps([str(img)]), "[]"))
        self.store.conn.commit()
        pid = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='ap1'").fetchone()["id"]
        self.store.approve_to_pool(pid)
        row = dict(self.store.conn.execute(
            "SELECT * FROM posts WHERE id=?", (pid,)).fetchone())
        self.assertEqual(row["status"], "approved")
        self.assertIsNone(row["scheduled_at"])
        self.assertIn(pid, es.pool_ids(self.db))
        self.assertEqual(self.store.list_page(status="pool")[1], 1)

    def test_traffic_text_append_and_apply(self):
        self.assertEqual(ex.append_traffic_text("正文", "（AI角色女友/漫画）↓"),
                         "正文\n（AI角色女友/漫画）↓")
        # 已有相同结尾不重复追加
        once = ex.append_traffic_text("正文", "（AI角色女友/漫画）↓")
        self.assertEqual(ex.append_traffic_text(once, "（AI角色女友/漫画）↓"), once)
        # 长度超过 1000 时截断原正文保留引流文案
        long = ex.append_traffic_text("字" * 1200, "（AI角色女友/漫画）↓")
        self.assertLessEqual(len(long), 1000)
        self.assertTrue(long.endswith("（AI角色女友/漫画）↓"))
        es.upsert_channel(self.db, {"guild_number": "pd-tr", "guild_id": "1",
                                    "name": "测试", "status": "joined"})
        es.upsert_membership(self.db, "u1", "pd-tr", "joined")
        img = self.tmp / "tr.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)",
            ("tr1", "trh", "t", "正文", "approved", json.dumps([str(img)]), "[]"))
        self.store.conn.commit()
        pid = self.store.conn.execute("SELECT id FROM posts WHERE source_key='tr1'").fetchone()["id"]
        jid = es.create_job(self.db, pid, "pd-tr", "u1")
        ex._set_setting(self.db, "expand_traffic_text", "（AI角色女友/漫画）↓")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE expand_jobs SET extra_text=? WHERE status='scheduled'",
                     ("（AI角色女友/漫画）↓",))
        conn.commit(); conn.close()
        j = es.get_job(self.db, jid)
        self.assertEqual(j.get("extra_text"), "（AI角色女友/漫画）↓")
        self.assertEqual(ex.get_traffic_text({}, self.db), "（AI角色女友/漫画）↓")
        # 保存空预设可停用（不能回退到 config 默认）
        ex._set_setting(self.db, "expand_traffic_text", "")
        self.assertEqual(ex.get_traffic_text({}, self.db), "")
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE expand_jobs SET extra_text='' WHERE status='scheduled'")
        conn.commit(); conn.close()
        self.assertEqual((es.get_job(self.db, jid) or {}).get("extra_text") or "", "")

    def test_rebalance_scheduled_jobs_across_channels(self):
        img = self.tmp / "bal.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(6):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"bal{i}", f"balh{i}", "t", "平衡", "approved", media, "[]"))
        self.store.conn.commit()
        pids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts WHERE source_key LIKE 'bal%'").fetchall()]
        for ci in range(2):
            gn = f"pd-bal{ci}"
            es.upsert_channel(self.db, {"guild_number": gn, "guild_id": str(ci+1),
                                        "name": f"平衡频道{ci}", "status": "joined"})
            es.upsert_membership(self.db, "u-bal", gn, "joined")
        # 6 条排期全堆在频道0
        for i, pid in enumerate(pids):
            es.create_job(self.db, pid, "pd-bal0", "u-bal",
                          scheduled_at=f"2026-12-25 {10+i:02d}:00:00")
        acc_channels = {"u-bal": es.joined_channels_for_account(self.db, "u-bal")}
        moved = ex._rebalance_scheduled_channels(self.db, acc_channels)
        self.assertGreater(moved, 0)
        counts = {}
        for j in es.list_scheduled(self.db):
            counts[j["guild_number"]] = counts.get(j["guild_number"], 0) + 1
        self.assertEqual(sorted(counts.values()), [3, 3])
        # 幂等
        self.assertEqual(ex._rebalance_scheduled_channels(self.db, acc_channels), 0)

    def test_recover_stale_task_status_after_restart(self):
        ex._set_setting(self.db, "expand_status", json.dumps({
            "running": True, "paused": False, "phase": "discover",
            "progress": 9, "detail": "stuck"}))
        ex._TASK_PAUSE.clear()
        self.assertTrue(ex.recover_stale_task(self.db))
        st = ex._read_task_status(self.db)
        self.assertFalse(st.get("running"))
        self.assertFalse(st.get("paused"))
        self.assertEqual(st.get("phase"), "task_interrupted")
        self.assertIn("重新点击", st.get("error") or "")

    def test_schedule_fills_today_until_midnight(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime as dt
        from qq_feed import config as cfgmod
        img = self.tmp / "today.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(12):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"td{i}", f"tdh{i}", "t", "今日补位", "approved", media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key LIKE 'td%' ORDER BY id").fetchall()]
        es.pool_add(self.db, ids, "test")
        es.upsert_channel(self.db, {
            "guild_number": "pd-today", "guild_id": "9", "name": "今日频道",
            "member_count": 500, "status": "joined"})
        es.upsert_membership(self.db, "u1", "pd-today", "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["channel_republish_days"] = 0
        cfg["expand"]["schedule"] = {
            "enabled": True, "inventory_days": 2,
            "window": ["12:30", "00:00"], "max_per_account_day": 3,
            "max_total_per_day": 3, "respect_account_cap": False,
        }
        app = SimpleNamespace(cfg=cfg)
        acct = {"uin": "u1", "name": "u1", "enabled": True, "max_per_day": 4,
                "gap_minutes": 30, "profile_dir": str(self.tmp), "proxy": ""}
        # 手工铺满 6 条库存：今天 1 发 + 1 排，明天 4 排；今天还剩 1 个额度（20:00 后到 0 点）
        es.create_job(self.db, ids[0], "pd-today", "u1",
                      scheduled_at="2026-12-20 12:30:00")
        j_pub = [j for j in es.list_jobs(self.db, limit=50) if j["post_id"] == ids[0]][0]
        es.update_job(self.db, j_pub["id"], status="published",
                      published_at="2026-12-20 12:30:30")
        es.create_job(self.db, ids[1], "pd-today", "u1",
                      scheduled_at="2026-12-20 20:00:00")
        for i, (dstr, hm) in enumerate([("2026-12-21", "13:00"),
                                        ("2026-12-21", "16:00"),
                                        ("2026-12-21", "19:00"),
                                        ("2026-12-22", "13:00"),
                                        ("2026-12-22", "16:00")]):
            es.create_job(self.db, ids[2 + i], "pd-today", "u1",
                          scheduled_at=f"{dstr} {hm}:00")
        now = dt(2026, 12, 20, 18, 0, 0)
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]), \
                patch.object(ex.browsemod, "auth_expiry", return_value=0):
            r = ex.plan_schedule(app, now=now)
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(r["created"], 1, r)
            self.assertEqual(r["trimmed"], 1, r)
            self.assertEqual(r["inventory_count"], r["inventory_target"])
            sched = es.list_scheduled(self.db)
            self.assertEqual(len(sched), 6)
            today_jobs = [j for j in sched
                          if str(j.get("scheduled_at") or "").startswith("2026-12-20")]
            self.assertEqual(len(today_jobs), 2)
            t = ex._parse_local(max(j["scheduled_at"] for j in today_jobs))
            t0 = ex._parse_local(min(j["scheduled_at"] for j in today_jobs))
            self.assertGreaterEqual(t.hour, 18)
            self.assertLessEqual(t.hour, 23)
            self.assertGreaterEqual((t - t0).total_seconds(), 90 * 60)
            # 幂等：再排一次不新增、不回收
            r2 = ex.plan_schedule(app, now=now)
            self.assertEqual(r2["created"], 0, r2)
            self.assertEqual(r2["trimmed"], 0, r2)
            self.assertEqual(r2["inventory_count"], r2["inventory_target"])
            self.assertEqual(len(es.list_scheduled(self.db)), 6)

    def test_plan_skips_when_no_eligible_accounts(self):
        """代理/登录态暂不可用导致账号全部不可用时，不能释放已有排期。"""
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime as dt
        from qq_feed import config as cfgmod
        img = self.tmp / "skip.jpg"
        img.write_bytes(bytes([0xff,0xd8,0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("sk1", "skh1", "t", "跳过测试", "approved", media, "[]"))
        self.store.conn.commit()
        pid = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='sk1'").fetchone()["id"]
        es.pool_add(self.db, [pid], "test")
        es.upsert_channel(self.db, {
            "guild_number": "pd-skip", "guild_id": "9", "name": "跳过频道",
            "member_count": 500, "status": "joined"})
        es.upsert_membership(self.db, "u1", "pd-skip", "joined")
        es.create_job(self.db, pid, "pd-skip", "u1",
                      scheduled_at="2026-12-20 15:00:00")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["schedule"] = {"enabled": True, "inventory_days": 5}
        app = SimpleNamespace(cfg=cfg)
        acct = {"uin": "u1", "name": "u1", "enabled": True, "max_per_day": 4,
                "gap_minutes": 90, "profile_dir": str(self.tmp), "proxy": ""}
        ex._set_setting(self.db, "login_u1", "0")
        with patch.object(ex.cfgmod, "accounts", return_value=[acct]),                 patch.object(ex.browsemod, "auth_expiry", return_value=0):
            r = ex.plan_schedule(app, now=dt(2026, 12, 20, 14, 55, 0))
        self.assertFalse(r.get("ok"), r)
        self.assertEqual(r.get("skipped"), "no_eligible_accounts")
        self.assertEqual(len(es.list_scheduled(self.db)), 1)

    def test_risk_text_detection(self):
        self.assertTrue(ex._is_risk_text("RiskBlocked: 页面出现风控校验（验证码）"))
        self.assertTrue(ex._is_risk_text("操作过于频繁，请稍后重试"))
        self.assertFalse(ex._is_risk_text("附件上传未完成：期望 1 个，编辑器内 0 个"))

    def test_shared_post_pool_with_main_console(self):
        img = self.tmp / "pool.jpg"
        img.write_bytes(b"\xff\xd8\xff" + b"x" * 5000)
        media = json.dumps([str(img)])
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("p1", "h1", "t1", "图文一", "pending", media, "[]"))
        self.store.conn.execute(
            "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
            "VALUES(?,?,?,?,?,?,?)", ("p2", "h2", "t2", "图文二", "published", media, "[]"))
        self.store.conn.commit()
        pid1 = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='p1'").fetchone()["id"]
        pid2 = self.store.conn.execute(
            "SELECT id FROM posts WHERE source_key='p2'").fetchone()["id"]
        # 标记为已通过（approved）：在共享帖子池里可见、可被一键排期消费
        es.pool_add(self.db, [pid1], "manual")
        self.store.conn.execute("UPDATE posts SET status='approved' WHERE id=?", (pid1,))
        self.store.conn.commit()
        self.assertIn(pid1, es.pool_ids(self.db))
        self.assertGreaterEqual(self.store.counts().get("pool", 0), 1)
        rows, total = self.store.list_page(status="pool")
        self.assertGreaterEqual(total, 1)
        self.assertTrue(all(r["in_pool"] for r in rows))
        # 通过并排期/发布后状态变成 scheduled/published → 自动从可见的「已通过」过滤
        self.store.approve(pid1, "2026-12-20 21:00:00")
        self.assertEqual(self.store.counts().get("pool", 0), 0)
        self.assertEqual(self.store.list_page(status="pool")[1], 0)
        self.assertIn(pid1, es.pool_ids(self.db))
        # 频道扩展只从已通过里挑；不再自动把历史全部帖子灌进来
        ex.ensure_pool_seeded(self.db)
        self.assertNotIn(pid2, es.pool_ids(self.db))
        es.pool_remove(self.db, pid1)
        es.pool_remove(self.db, pid2)
        self.assertIsNone(ex.pick_content_post(self.db, "pd-x"))
        # 再手动加回池子，可以正常选中且带扩展统计字段
        self.store.conn.execute("UPDATE posts SET status='approved' WHERE id=?", (pid2,))
        self.store.conn.commit()
        es.pool_add(self.db, [pid2], "manual")
        picked = ex.pick_content_post(self.db, "pd-x")
        self.assertIsNotNone(picked)
        self.assertEqual(picked["id"], pid2)
        items = ex.pool_list(self.db)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["eligible"])
        # 发布台跳过这条 -> 自动移出共享池
        self.store.reject(pid1)
        self.assertNotIn(pid1, es.pool_ids(self.db))


class TestCandidateFilterRules(unittest.TestCase):
    def test_candidate_filter_reason_and_join_methods(self):
        ok = {"guild_number": "ok", "name": "二次元动漫壁纸",
              "description": "分享美少女壁纸"}
        self.assertEqual(ex.candidate_filter_reason(ok), "")
        for name, desc, word in [
            ("原神公益服", "原神玩家交流群", "公益服"),
            ("画师接稿", "二次元约稿", "约稿"),
            ("免费看全网短剧电影动漫", "二次元", "短剧"),
            ("男生头像动漫男头", "动漫头像", "男生头像"),
        ]:
            reason = ex.candidate_filter_reason(
                {"guild_number": "x", "name": name, "description": desc})
            self.assertIn(word, reason)
        reason = ex.candidate_filter_reason(
            {"guild_number": "y", "name": "原神", "description": "二次元",
             "button_title": "正确回答问题后加入频道"})
        self.assertIn("回答问题", reason)
        self.assertTrue(ex.JOIN_METHOD_BLOCK_RE.search("由管理员审核"))
        self.assertTrue(ex.JOIN_METHOD_BLOCK_RE.search("发送验证消息"))
        self.assertTrue(ex.JOIN_ANSWER_BLOCK_RE.search("正确回答问题后，即可加入本频道"))


if __name__ == "__main__":
    unittest.main()


class TestExpandPerAccountLimitAndChannelSpread(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqexpandq_"))
        self.db = str(self.tmp / "t.db")
        self.store = Store(self.db)
        es.ensure_schema(self.db)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_per_account_limit_editable_and_channels_covered(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from datetime import datetime as dt
        from qq_feed import config as cfgmod
        img = self.tmp / "a.jpg"
        img.write_bytes(bytes([0xff, 0xd8, 0xff]) + b"x" * 5000)
        media = json.dumps([str(img)])
        for i in range(30):
            self.store.conn.execute(
                "INSERT INTO posts(source_key,content_hash,title,text,status,local_media,images_json) "
                "VALUES(?,?,?,?,?,?,?)", (f"pq{i}", f"qh{i}", "t", "平铺测试", "approved", media, "[]"))
        self.store.conn.commit()
        ids = [r["id"] for r in self.store.conn.execute("SELECT id FROM posts").fetchall()]
        es.pool_add(self.db, ids, "test")
        chans = {"c1": "u1", "c2": "u1", "c3": "u1", "c4": "u2"}
        for gn, u in chans.items():
            es.upsert_channel(self.db, {
                "guild_number": gn, "guild_id": gn, "name": gn,
                "member_count": 500, "score": 80, "score_reason": "x",
                "source_keyword": "galgame", "status": "joined"})
            es.upsert_membership(self.db, u, gn, "joined")
        cfg = cfgmod.load()
        cfg["storage"]["db"] = self.db
        cfg["expand"] = dict(cfg.get("expand") or {})
        cfg["expand"]["enabled"] = True
        cfg["expand"]["channel_republish_days"] = 0
        cfg["expand"]["schedule"] = {
            "enabled": True, "inventory_days": 2,
            "window": ["12:30", "23:00"], "max_per_account_day": 2,
            "max_total_per_day": 4, "respect_account_cap": False,
        }
        app = SimpleNamespace(cfg=cfg)
        accs = [{"uin": u, "name": u, "enabled": True, "max_per_day": 4,
                 "gap_minutes": 30, "profile_dir": str(self.tmp), "proxy": ""}
                for u in ("u1", "u2")]
        now = dt(2026, 12, 20, 12, 0, 0)
        with patch.object(ex.cfgmod, "accounts", return_value=accs), \
                patch.object(ex.browsemod, "auth_expiry", return_value=0):
            changed = ex.set_account_limits(cfg, self.db, {"u1": 4, "u2": 1})
            self.assertEqual(changed, {"u1": 4, "u2": 1})
            self.assertEqual(ex.effective_limit_for(cfg, self.db, "u1"), 4)
            self.assertEqual(ex.effective_limit_for(cfg, self.db, "u2"), 1)
            sc = ex.sched_cfg(cfg, self.db)
            self.assertEqual(sc["max_total_per_day"], 5)
            r = ex.plan_schedule(app, now=now)
            self.assertTrue(r.get("ok"), r)
            self.assertEqual(r["account_limits"], {"u1": 4, "u2": 1})
            self.assertEqual(r["daily_total"], 5)
            self.assertEqual(r["inventory_target"], 10)
            self.assertEqual(r["inventory_count"], 10)
            self.assertEqual(r["channels_total"], 4)
            self.assertEqual(r["channels_covered"], 4)
            sched = es.list_scheduled(self.db)
            self.assertEqual(len(sched), 10)
            per_acc = {}
            per_ch = {}
            for j in sched:
                per_acc[j["account_uin"]] = per_acc.get(j["account_uin"], 0) + 1
                per_ch[j["guild_number"]] = per_ch.get(j["guild_number"], 0) + 1
            self.assertEqual(per_acc, {"u1": 8, "u2": 2})
            # u1 的 3 个频道均匀铺开（3/3/2），u2 唯一频道 2
            self.assertEqual(sorted(per_ch.values()), [2, 2, 3, 3])
            self.assertEqual(set(per_ch), {"c1", "c2", "c3", "c4"})
