# -*- coding: utf-8 -*-
"""tg_feed 单测：去重入库、媒体处理、文案/追踪、发布器、Bot、采集分组。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
import yaml
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from tg_feed import bot as tg_bot
from tg_feed import collector_tg
from tg_feed import config as tgcfg
from tg_feed import processor, publisher_tg, scheduler as tg_sched, tracker, web as tg_web
from tg_feed.store import TgStore


def _cfg(tmp: Path) -> dict:
    return {
        "db": str(tmp / "tg_feed.db"),
        "media_dir": str(tmp / "media"),
        "channel": {
            "id": "-1001234567890", "username": "my_channel", "bot_token": "TEST",
            "website_url": "https://ai.example.com/", "signature": "频道签名",
            "ad_text": "广告：AI 酒馆",
        },
        "publish": {"retry_max": 2, "retry_delay_minutes": 5, "interval_seconds": 0},
        "track": {"prefix": "ch_main"},
        "bot": {"welcome_text": "欢迎", "admin_ids": ["42"]},
    }


class TgBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tgfeed_"))
        self._old_secrets = tgcfg.SECRETS_FILE
        tgcfg.SECRETS_FILE = self.tmp / "no_secrets.yaml"
        self.cfg = _cfg(self.tmp)
        self.store = TgStore(self.tmp / "tg_feed.db")

    def tearDown(self):
        tgcfg.SECRETS_FILE = self._old_secrets
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestStore(TgBase):
    def test_dedupe_and_counts(self):
        base = {"source_channel": "@src", "source_msg_id": 1, "content_hash": "h1",
                "caption": "one", "local_media": ["a.jpg"]}
        pid, st = self.store.add_post(base)
        self.assertEqual(st, "inserted")
        pid2, st2 = self.store.add_post(dict(base))
        self.assertEqual((pid2, st2), (pid, "duplicate_source"))
        # 不同 source/msg 但内容哈希相同 -> 跨源去重
        pid3, st3 = self.store.add_post(dict(base, source_channel="@other", source_msg_id=9))
        self.assertEqual((pid3, st3), (pid, "duplicate_hash"))
        self.assertEqual(self.store.counts()["pending"], 1)

    def test_review_workflow(self):
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 2,
                                      "content_hash": "h2", "caption": "two"})
        self.assertTrue(self.store.approve(pid))
        self.assertEqual(self.store.get(pid)["status"], "approved")
        when = "2026-01-01 00:00:00"
        self.assertTrue(self.store.schedule(pid, when))
        due = self.store.due("2026-01-02 00:00:00")
        self.assertEqual([p["id"] for p in due], [pid])
        self.assertTrue(self.store.reject(pid))
        self.assertEqual(self.store.get(pid)["status"], "rejected")
        self.assertTrue(self.store.reset(pid))
        p = self.store.get(pid)
        self.assertEqual(p["status"], "pending")
        self.assertIsNone(p["scheduled_at"])

    def test_failed_retry_and_final(self):
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 3,
                                      "content_hash": "h3", "caption": "x",
                                      "status": "scheduled", "scheduled_at": "2026-01-01 00:00:00"})
        self.store.mark_failed(pid, "boom", retry=True, retry_minutes=5)
        p = self.store.get(pid)
        self.assertEqual(p["status"], "scheduled")
        self.assertEqual(p["attempts"], 1)
        self.assertGreater(p["scheduled_at"], "2026-01-01 00:00:00")
        self.store.mark_failed(pid, "boom2", retry=False)
        self.assertEqual(self.store.get(pid)["status"], "failed")


class TestProcessor(TgBase):
    def test_hash_and_caption_clean(self):
        self.assertEqual(processor.content_hash(" a ", ["x", "y"]),
                         processor.content_hash("a", ["x", "y"]))
        self.assertNotEqual(processor.content_hash("a", ["x", "y"]),
                            processor.content_hash("a", ["y", "x"]))
        raw = "标题  https://t.me/other/1  加入频道 每日更新资源\n第二行"
        clean = processor.clean_caption(raw)
        self.assertNotIn("https://", clean)
        self.assertNotIn("加入频道", clean)
        self.assertIn("标题", clean)
        self.assertIn("第二行", clean)

    def test_clean_caption_strips_source_ads(self):
        raw = """标题 #tags
看里番不如玩里番！来探索属于自己的里番世界吧！——春水live
第二段广告"""
        self.assertEqual(processor.clean_caption(raw), "标题 #tags")
        ad_only = """💖【桃花岛】—— AI 角色扮演,无审查,主人今晚想翻谁的牌子？
更多..."""
        self.assertEqual(processor.clean_caption(ad_only), "")
        normal = """ノゾミ LIVE 2D 2
#蔚蓝档案 #橘希望"""
        self.assertEqual(processor.clean_caption(normal), normal)

    def test_banned_keywords(self):
        self.assertTrue(processor.check_banned("some loli content"))
        self.assertTrue(processor.check_banned("真人照片"))
        self.assertEqual(processor.check_banned("二次元美少女 cosplay"), "")

    def test_prepare_media_compress_and_thumb(self):
        src = self.tmp / "big.png"
        Image.new("RGB", (3200, 2000), (120, 80, 200)).save(src)
        local, meta, hashes = processor.prepare_media([src], self.tmp / "media", "src/1",
                                                      max_side=800, quality=80)
        self.assertEqual(len(local), 1)
        self.assertEqual(meta[0]["kind"], "photo")
        self.assertLessEqual(max(meta[0]["width"], meta[0]["height"]), 800)
        self.assertTrue((self.tmp / "media" / meta[0]["thumb"]).is_file())
        self.assertEqual(len(hashes), 1)

    def test_build_caption_adds_signature_ad_and_start_link(self):
        cap = processor.build_caption(self.cfg, {"id": 7, "caption": "正文"}, tok="ch_main_main_7")
        self.assertIn("正文", cap)
        self.assertIn("频道签名", cap)
        self.assertIn("AI 酒馆", cap)
        self.assertIn("https://ai.example.com/?start=ch_main_main_7", cap)
        self.assertLessEqual(len(cap), 1024)


class TestTracker(TgBase):
    def test_token_link_and_stats(self):
        tok = tracker.make_token(self.cfg, 12)
        self.assertEqual(tok, "ch_main_main_12")
        self.assertEqual(tracker.parse_token(tok), ("ch_main", "main", 12))
        self.assertEqual(tracker.build_link("https://a.com/x?b=1", tok),
                         "https://a.com/x?b=1&start=ch_main_main_12")
        self.assertEqual(tracker.parse_start_payload("/start ch_main_main_12"), "ch_main_main_12")
        self.assertEqual(tracker.parse_start_payload("/start@mybot abc"), "abc")
        self.assertEqual(tracker.parse_start_payload("/start"), "")
        tracker.record_event(self.store, tok, user_id="1", kind="click")
        tracker.record_event(self.store, tok, user_id="1", kind="click")
        tracker.record_event(self.store, tok, user_id="1", kind="register")
        s = tracker.stats(self.store)
        self.assertEqual(s["clicks"], 2)
        self.assertEqual(s["registers"], 1)
        self.assertEqual(s["click_to_register_pct"], 50.0)
        self.assertEqual(s["by_post"][0]["post_id"], 12)


class TestPublisher(TgBase):
    def _make_post(self, n_media=2, status="approved"):
        media_dir = self.tmp / "media" / "src" / "1"
        media_dir.mkdir(parents=True, exist_ok=True)
        rels, metas = [], []
        for i in range(n_media):
            p = media_dir / f"{i:02d}.jpg"
            Image.new("RGB", (64, 64), (i * 20, 30, 60)).save(p)
            rel = p.relative_to(self.tmp / "media").as_posix()
            rels.append(rel)
            metas.append({"kind": "photo", "file": rel, "thumb": rel})
        pid, _ = self.store.add_post({
            "source_channel": "@src", "source_msg_id": 100 + n_media,
            "content_hash": f"pub{n_media}", "caption": "测试正文",
            "media": metas, "local_media": rels, "status": status,
        })
        return pid

    def test_dry_run_does_not_mutate(self):
        pid = self._make_post(2)
        r = publisher_tg.publish_post(self.cfg, self.store, pid, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertEqual(r["preview"]["media_count"], 2)
        self.assertIn("start=ch_main_main_", r["preview"]["caption"])
        self.assertEqual(self.store.get(pid)["status"], "approved")

    def test_publish_album_with_fake_sender(self):
        pid = self._make_post(2)
        calls = []

        def sender(method, params, files=None):
            calls.append((method, params, files))
            return [{"message_id": 501}, {"message_id": 502}]

        r = publisher_tg.publish_post(self.cfg, self.store, pid, sender=sender)
        self.assertTrue(r["ok"])
        self.assertEqual(calls[0][0], "sendMediaGroup")
        self.assertEqual(calls[0][1]["chat_id"], "-1001234567890")
        self.assertEqual(len(calls[0][2]), 2)
        self.assertIn("caption", calls[0][1]["media"])
        p = self.store.get(pid)
        self.assertEqual(p["status"], "published")
        self.assertEqual(p["published_msg_id"], "501,502")

    def test_publish_single_and_failure_retry(self):
        pid = self._make_post(1)
        calls = []

        def sender_ok(method, params, files=None):
            calls.append(method)
            return {"message_id": 777}

        r = publisher_tg.publish_post(self.cfg, self.store, pid, sender=sender_ok)
        self.assertTrue(r["ok"])
        self.assertEqual(calls, ["sendPhoto"])

        pid2 = self._make_post(1, status="approved")
        pid2, _ = self.store.add_post({
            "source_channel": "@src", "source_msg_id": 999, "content_hash": "pubfail",
            "caption": "fail", "local_media": ["src/1/00.jpg"], "status": "approved",
        })
        def sender_bad(method, params, files=None):
            raise publisher_tg.TgAPIError("boom")
        r = publisher_tg.publish_post(self.cfg, self.store, pid2, sender=sender_bad)
        self.assertFalse(r["ok"])
        self.assertEqual(self.store.get(pid2)["status"], "scheduled")
        self.assertEqual(self.store.get(pid2)["attempts"], 1)

    def test_publish_due(self):
        pid = self._make_post(1, status="approved")
        self.store.schedule(pid, "2026-01-01 00:00:00")
        r = publisher_tg.publish_due(self.cfg, self.store, now="2026-01-02 00:00:00", dry_run=True)
        self.assertEqual(r["count"], 1)
        self.assertEqual(self.store.get(pid)["status"], "scheduled")


class TestBot(TgBase):
    def test_start_records_click_and_keyboard(self):
        sent = []

        class FakeBot:
            def call(self, method, params, files=None):
                sent.append((method, params))
                return {"message_id": 1}

        r = tg_bot.handle_start(self.cfg, self.store, "88", "/start ch_main_main_5",
                                bot=FakeBot())
        self.assertTrue(r["ok"])
        self.assertEqual(r["tok"], "ch_main_main_5")
        self.assertEqual(tracker.stats(self.store)["clicks"], 1)
        kb = sent[0][1]["reply_markup"]["inline_keyboard"]
        self.assertIn("start=ch_main_main_5", kb[0][0]["url"])

    def test_stats_admin_only(self):
        class FakeBot:
            def call(self, method, params, files=None):
                return {}

        r = tg_bot.handle_update(self.cfg, self.store, {"message": {
            "text": "/stats", "from": {"id": 42}, "chat": {"id": 42}}}, bot=FakeBot())
        self.assertTrue(r["ok"])
        r2 = tg_bot.handle_update(self.cfg, self.store, {"message": {
            "text": "/stats", "from": {"id": 99}, "chat": {"id": 99}}}, bot=FakeBot())
        self.assertFalse(r2["ok"])


class TestCollectorHelpers(unittest.TestCase):
    def test_normalize_channel(self):
        self.assertEqual(collector_tg.normalize_channel("@abc"), "@abc")
        self.assertEqual(collector_tg.normalize_channel("https://t.me/abc"), "@abc")
        self.assertEqual(collector_tg.normalize_channel("t.me/s/abc"), "@abc")
        self.assertEqual(collector_tg.normalize_channel("-100123"), "-100123")
        self.assertEqual(collector_tg.normalize_channel("  "), "")

    def test_group_messages_albums(self):
        msgs = [
            SimpleNamespace(id=5, grouped_id=77),
            SimpleNamespace(id=4, grouped_id=77),
            SimpleNamespace(id=3, grouped_id=None),
            SimpleNamespace(id=8, grouped_id=None),
        ]
        groups = collector_tg.group_messages(msgs)
        self.assertEqual([[m.id for m in g] for g in groups], [[3], [4, 5], [8]])


class TestWebJson(TgBase):
    def test_post_json(self):
        pid, _ = self.store.add_post({
            "source_channel": "@src", "source_msg_id": 1, "content_hash": "w1",
            "caption": "cap", "media": [{"kind": "photo", "file": "src/1/00.jpg",
                                         "thumb": "src/1/thumbs/00.jpg"}],
            "raw": {"source_url": "https://t.me/src/1"},
        })
        p = self.store.get(pid)
        app = SimpleNamespace(cfg=self.cfg)
        j = tg_web.post_json(app, p)
        self.assertEqual(j["media_count"], 1)
        self.assertIn("/api/tg/media/", j["thumb_url"])
        self.assertEqual(j["start_token"], f"ch_main_main_{pid}")


class TestCollectorPipeline(TgBase):
    def test_collect_album_dedupe_and_min_id(self):
        import asyncio

        class FakeMsg:
            def __init__(self, mid, gid, text, media=True):
                self.id = mid
                self.grouped_id = gid
                self.message = text
                self.media = SimpleNamespace(photo=object()) if media else None
                self.date = datetime(2026, 1, 1, 12, 0, 0)

        class FakeClient:
            def __init__(self):
                self.msgs = [FakeMsg(10, 55, "第一行"), FakeMsg(11, 55, "第一行"),
                             FakeMsg(12, None, "第二张")]
                self.calls = []

            async def get_entity(self, spec):
                return SimpleNamespace(username="demo_src", title="Demo", id=12345)

            async def iter_messages(self, entity, limit=0, min_id=0):
                for m in self.msgs:
                    if m.id > min_id:
                        yield m

            async def download_media(self, m, file=""):
                out = Path(file + ".jpg")
                Image.new("RGB", (40, 40), (10, 20, 30)).save(out)
                return str(out)

        fc = FakeClient()
        r = asyncio.run(collector_tg._collect_one(self.cfg, self.store, fc, "@demo_src", 20))
        self.assertEqual(r["scanned"], 3)
        self.assertEqual(r["groups"], 2)
        self.assertEqual(r["inserted"], 2)      # 相册合并为一条 + 单图一条
        self.assertEqual(self.store.counts()["pending"], 2)
        p1 = next(p for p in self.store.list_posts("pending") if p["source_msg_id"] == 10)
        self.assertEqual(len(p1["local_media"]), 2)
        # 第二次采集：min_id 已推进到 12，无新增
        r2 = asyncio.run(collector_tg._collect_one(self.cfg, self.store, fc, "@demo_src", 20))
        self.assertEqual(r2["scanned"], 0)
        self.assertEqual(r2["inserted"], 0)


class TestScheduler(TgBase):
    def _due_posts(self, n=3):
        media_dir = self.tmp / "media" / "src" / "s"
        media_dir.mkdir(parents=True, exist_ok=True)
        img = media_dir / "00.jpg"
        Image.new("RGB", (32, 32), (1, 2, 3)).save(img)
        rel = img.relative_to(self.tmp / "media").as_posix()
        ids = []
        for i in range(n):
            pid, _ = self.store.add_post({
                "source_channel": "@s", "source_msg_id": 200 + i,
                "content_hash": f"sched{i}", "caption": f"p{i}",
                "local_media": [rel], "status": "approved",
            })
            self.store.schedule(pid, "2026-01-01 00:00:00")
            ids.append(pid)
        return ids

    def test_tick_respects_daily_limit(self):
        app = SimpleNamespace(cfg=dict(self.cfg, publish={"retry_max": 2, "max_per_run": 5,
                                                          "max_per_day": 2, "interval_seconds": 0}))
        self._due_posts(3)
        calls = []
        def sender(method, params, files=None):
            calls.append(method)
            return {"message_id": 900 + len(calls)}
        r = tg_sched.tick(app, now="2026-01-02 00:00:00", sender=sender)
        self.assertEqual(r["count"], 2)
        self.assertEqual(r["published_today"], 2)
        self.assertEqual(tg_sched.published_today(self.store, "2026-01-02"), 0)  # published_at 是当前时间
        self.assertEqual(self.store.counts()["published"], 2)
        self.assertEqual(self.store.counts()["scheduled"], 1)

    def test_tick_skips_without_channel_or_token(self):
        app = SimpleNamespace(cfg=dict(self.cfg, channel={"id": "", "username": ""}))
        self.assertEqual(tg_sched.tick(app)["skipped"], "no_channel")
        app2 = SimpleNamespace(cfg=dict(self.cfg, channel={"id": "-100", "bot_token": ""}))
        self.assertEqual(tg_sched.tick(app2)["skipped"], "no_token")


class TestTrackApi(TgBase):
    def _handler(self, headers=None):
        class H:
            def __init__(self):
                self.sent = None
                self.headers = headers or {}
            def _send(self, code, body, ctype="application/json", **kw):
                self.sent = (code, body)
            def _err(self, code, msg):
                self.sent = (code, {"ok": False, "error": msg})
        return H()

    def test_track_register_and_pay(self):
        cfg = {"tg": dict(self.cfg, track={"prefix": "ch_main", "api_key": ""})}
        app = SimpleNamespace(cfg=cfg)
        h = self._handler()
        ok = tg_web.route_post(h, app, "/api/tg/track",
                               {"tok": "ch_main_main_3", "kind": "register", "user_id": "u1"})
        self.assertTrue(ok)
        self.assertEqual(h.sent[0], 200)
        st = tracker.stats(self.store)
        self.assertEqual(st["registers"], 1)
        h2 = self._handler()
        tg_web.route_post(h2, app, "/api/tg/track", {"tok": "x", "kind": "bad"})
        self.assertEqual(h2.sent[0], 400)

    def test_track_api_key(self):
        cfg = {"tg": dict(self.cfg, track={"prefix": "ch_main", "api_key": "sekret"})}
        app = SimpleNamespace(cfg=cfg)
        h = self._handler()
        tg_web.route_post(h, app, "/api/tg/track", {"tok": "ch_main_main_1", "kind": "click"})
        self.assertEqual(h.sent[0], 401)
        h2 = self._handler({"X-TG-Key": "sekret"})
        tg_web.route_post(h2, app, "/api/tg/track", {"tok": "ch_main_main_1", "kind": "click"})
        self.assertEqual(h2.sent[0], 200)
        self.assertEqual(tracker.stats(self.store)["clicks"], 1)


class TestConfigSecrets(unittest.TestCase):
    def test_secrets_file_overrides_config(self):
        tmp = Path(tempfile.mkdtemp(prefix="tgsec_"))
        old = tgcfg.SECRETS_FILE
        try:
            sec = tmp / "tg_secrets.yaml"
            sec.write_text("""tg:
  channel:
    bot_token: "SECRET-TOKEN"
  track:
    api_key: "k1"
""", encoding="utf-8")
            tgcfg.SECRETS_FILE = sec
            cfg = tgcfg.tg_cfg({"tg": {"channel": {"id": "-1001", "bot_token": ""}, "publish": {"max_per_day": 5}}})
            self.assertEqual(cfg["channel"]["bot_token"], "SECRET-TOKEN")
            self.assertEqual(cfg["channel"]["id"], "-1001")
            self.assertEqual(cfg["track"]["api_key"], "k1")
            self.assertEqual(cfg["publish"]["max_per_day"], 5)
        finally:
            tgcfg.SECRETS_FILE = old
            shutil.rmtree(tmp, ignore_errors=True)

    def test_collect_once_skips_without_api(self):
        old = tgcfg.SECRETS_FILE
        tgcfg.SECRETS_FILE = Path(tempfile.gettempdir()) / "no_such_tg_secrets.yaml"
        try:
            app = SimpleNamespace(cfg={"tg": {"api": {"api_id": 0, "api_hash": ""}}})
            r = tg_sched.collect_once(app)
            self.assertFalse(r["ok"])
            self.assertEqual(r["skipped"], "no_api")
        finally:
            tgcfg.SECRETS_FILE = old


class TestVideoSupport(TgBase):
    def test_collect_small_videos_and_skip_large(self):
        import asyncio

        class FakeMsg:
            def __init__(self, mid, size=None, photo=False, text="cap"):
                self.id = mid
                self.grouped_id = None
                self.message = text
                self.date = datetime(2026, 1, 1, 12, 0, 0)
                if photo:
                    self.media = SimpleNamespace(photo=object())
                else:
                    self.media = SimpleNamespace(document=SimpleNamespace(size=size))
                self._photo = photo
                self._size = size

        class FakeClient:
            def __init__(self):
                self.msgs = [FakeMsg(10, photo=True), FakeMsg(11, size=32000),
                             FakeMsg(12, size=13 * 1024 * 1024)]
                self.calls = []

            async def get_entity(self, spec):
                return SimpleNamespace(username="demo_src", title="Demo", id=12345)

            async def iter_messages(self, entity, limit=0, min_id=0):
                for m in self.msgs:
                    if m.id > min_id:
                        yield m

            async def download_media(self, m, file=""):
                if m._photo:
                    out = Path(file + ".jpg")
                    Image.new("RGB", (32, 32), (1, 2, 3)).save(out)
                else:
                    out = Path(file + ".mp4")
                    out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
                return str(out)

        cfg = dict(self.cfg)
        cfg["collect"] = {"include_videos": True, "max_video_mb": 1}
        fc = FakeClient()
        r = asyncio.run(collector_tg._collect_one(cfg, self.store, fc, "@demo_src", 20))
        self.assertEqual(r["inserted"], 2)       # 1 张图 + 1 个小视频
        self.assertEqual(r["video_skipped"], 1)  # 13MB 视频被跳过
        posts = self.store.list_posts("pending")
        kinds = sorted(m["kind"] for p in posts for m in p["media"])
        self.assertEqual(kinds, ["photo", "video"])

    def test_needs_user_upload_threshold(self):
        f = self.tmp / "v.mp4"
        f.write_bytes(b"0" * 4096)
        self.assertTrue(publisher_tg._needs_user_upload([(f, ("video", "video/mp4", b""))], limit_mb=0.001))
        self.assertFalse(publisher_tg._needs_user_upload([(f, ("video", "video/mp4", b""))], limit_mb=45))


class TestBatch(TgBase):
    def _mk(self, n=3):
        ids = []
        for i in range(n):
            pid, _ = self.store.add_post({
                "source_channel": "@s", "source_msg_id": 300 + i,
                "content_hash": f"b{i}", "caption": f"post {i}", "status": "pending"})
            ids.append(pid)
        return ids

    def test_bulk_approve(self):
        self._mk(3)
        n = self.store.bulk_approve(limit=2)
        self.assertEqual(n, 2)
        self.assertEqual(self.store.counts()["approved"], 2)
        self.assertEqual(self.store.counts()["pending"], 1)

    def test_auto_schedule_spacing_and_statuses(self):
        self._mk(3)
        cfg = dict(self.cfg, publish={"auto_gap_minutes": 5, "max_per_day": 40,
                                      "max_per_run": 5, "interval_seconds": 0})
        r = tg_sched.auto_schedule_pending(self.store, cfg, now="2026-02-01 10:00:00",
                                           statuses=("pending", "approved"))
        self.assertEqual(r["scheduled"], 3)
        rows = self.store.list_posts("scheduled")
        times = sorted(x["scheduled_at"] for x in rows)
        self.assertEqual(times, ["2026-02-01 10:01:00", "2026-02-01 10:06:00", "2026-02-01 10:11:00"])

    def test_priority_views_then_newest(self):
        ids = {}
        cases = [(10, 100, 100), (11, 500, 50), (12, 500, 200), (13, 50, 999)]
        for smid, views, cts in cases:
            pid, _ = self.store.add_post({
                "source_channel": "@s", "source_msg_id": smid,
                "content_hash": f"v{smid}", "caption": f"p{smid}",
                "status": "pending", "views": views, "created_ts": cts})
            ids[smid] = pid
        rows = self.store.pending_rows(10)
        self.assertEqual([r["source_msg_id"] for r in rows], [12, 11, 10, 13])

    def test_auto_schedule_daily_limit(self):
        self._mk(3)
        cfg = dict(self.cfg, publish={"auto_gap_minutes": 5, "max_per_day": 2})
        r = tg_sched.auto_schedule_pending(self.store, cfg, now="2026-02-01 10:00:00")
        self.assertEqual(r["scheduled"], 2)
        self.assertEqual(self.store.counts()["pending"], 1)

    def test_backfill_ignores_last_msg_id(self):
        import asyncio

        class FakeMsg:
            def __init__(self, mid):
                self.id = mid
                self.grouped_id = None
                self.message = f"cap {mid}"
                self.media = SimpleNamespace(photo=object())
                self.date = datetime(2026, 1, 1, 12, 0, 0)

        class FakeClient:
            def __init__(self):
                self.seen_min_id = None

            async def get_entity(self, spec):
                return SimpleNamespace(username="demo", title="Demo", id=1)

            async def iter_messages(self, entity, limit=0, min_id=0):
                self.seen_min_id = min_id
                for mid in (101, 102):
                    yield FakeMsg(mid)

            async def download_media(self, m, file=""):
                out = Path(file + ".jpg")
                Image.new("RGB", (16, 16), (2, 3, 4)).save(out)
                return str(out)

        self.store.ensure_source("@demo")
        self.store.mark_source_scanned("@demo", last_msg_id=999)
        fc = FakeClient()
        r = asyncio.run(collector_tg._collect_one(self.cfg, self.store, fc, "@demo", 50,
                                                  backfill=True))
        self.assertEqual(fc.seen_min_id, 0)
        self.assertEqual(r["inserted"], 2)
        # last_msg_id 不会被回填的旧消息拉低
        self.assertEqual(self.store.get_source("@demo")["last_msg_id"], 999)


class TestForwardMode(TgBase):
    def test_collect_forward_mode_without_download(self):
        import asyncio

        class FakeMsg:
            def __init__(self, mid, size):
                self.id = mid
                self.grouped_id = None
                self.message = f"video {mid}"
                self.date = datetime(2026, 1, 1, 12, 0, 0)
                self.media = SimpleNamespace(document=SimpleNamespace(size=size))

        class FakeClient:
            async def get_entity(self, spec):
                return SimpleNamespace(username="demo_src", title="Demo", id=1)

            async def iter_messages(self, entity, limit=0, min_id=0):
                yield FakeMsg(500, 200 * 1024 * 1024)

            async def download_media(self, m, file="", thumb=None):
                raise AssertionError("forward mode should not download media")

        cfg = dict(self.cfg, collect={"video_mode": "forward"})
        r = asyncio.run(collector_tg._collect_one(cfg, self.store, FakeClient(), "@demo_src", 10))
        self.assertEqual(r["inserted"], 1)
        self.assertEqual(r["video_forwarded"], 1)
        post = self.store.get(self.store.list_posts("pending")[0]["id"])
        self.assertEqual(post["local_media"], [])
        self.assertTrue(post["raw"]["forward"])
        self.assertEqual(post["raw"]["msg_ids"], [500])

    def test_publisher_forward_dry_run(self):
        pid, _ = self.store.add_post({
            "source_channel": "@demo_src", "source_msg_id": 501,
            "content_hash": "fwd1", "caption": "video cap", "status": "pending",
            "media": [{"kind": "video", "forward": True, "bytes": 123456}],
            "raw": {"forward": True, "msg_ids": [501]},
        })
        p = self.store.get(pid)
        self.assertTrue(publisher_tg.is_forward_post(p))
        r = publisher_tg.send_post(self.cfg, self.store, p, dry_run=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["preview"]["forward"])
        self.assertEqual(r["preview"]["msg_ids"], [501])


class TestCronWindowBackup(TgBase):
    def test_window_helper(self):
        self.assertTrue(tg_sched.in_window("2026-01-01 08:10:00", ["08:10", "23:00"]))
        self.assertTrue(tg_sched.in_window("2026-01-01 22:59:00", ["08:10", "23:00"]))
        self.assertFalse(tg_sched.in_window("2026-01-01 23:00:00", ["08:10", "23:00"]))
        self.assertFalse(tg_sched.in_window("2026-01-01 03:00:00", ["08:10", "23:00"]))
        self.assertTrue(tg_sched.in_window("2026-01-01 23:30:00", ["23:00", "01:00"]))
        self.assertTrue(tg_sched.in_window("2026-01-01 00:30:00", ["23:00", "01:00"]))
        self.assertTrue(tg_sched.in_window("2026-01-01 03:00:00", []))

    def test_tick_outside_window_skips(self):
        cfg = dict(self.cfg, publish={"window": ["08:10", "23:00"], "max_per_day": 5})
        app = SimpleNamespace(cfg=cfg)
        r = tg_sched.tick(app, now="2026-01-01 03:00:00")
        self.assertEqual(r["skipped"], "outside_window")

    def test_backup_creates_tar_and_prunes(self):
        from types import SimpleNamespace
        from tg_feed import cron as tg_cron
        self.store.add_post({"source_channel": "@s", "source_msg_id": 1,
                             "content_hash": "bk", "caption": "x"})
        args = SimpleNamespace(backup_dir=str(self.tmp / "bk"), keep=1)
        r1 = tg_cron.cmd_backup(self.cfg, args)
        self.assertTrue(r1["ok"])
        self.assertTrue(Path(r1["backup"]).is_file())
        import time as _time
        _time.sleep(1.1)
        r2 = tg_cron.cmd_backup(self.cfg, args)
        self.assertTrue(r2["ok"])
        self.assertEqual(len(list((self.tmp / "bk").glob("tg_feed-*.tgz"))), 1)


class TestDashboard(TgBase):
    def test_dashboard_payload_sections(self):
        from unittest import mock
        from types import SimpleNamespace
        from tg_feed import cron as tg_cron
        # published today, scheduled, pending
        p1, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 1,
                                     "content_hash": "d1", "caption": "第一行\n第二行",
                                     "status": "published", "views": 100})
        self.store.update(p1, published_at="2026-02-01 10:00:00", published_msg_id="77")
        p2, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 2,
                                     "content_hash": "d2", "caption": "second",
                                     "status": "scheduled", "views": 10})
        self.store.update(p2, scheduled_at="2026-02-01 12:00:00")
        p3, _ = self.store.add_post({"source_channel": "@b", "source_msg_id": 3,
                                     "content_hash": "d3", "caption": "pending hi",
                                     "status": "pending", "views": 500, "created_ts": 100})
        st = {"ok": True, "server_time": "2026-02-01 11:00:00", "published_today": 1,
              "max_per_day": 40, "gap_minutes": 20, "window": ["08:10", "23:00"],
              "schedule_paused": False, "subscribers": 123,
              "sources": [{"channel": "@a", "total": 2}], "cron_log_tail": ["log1"],
              "recent_runs": [{"kind": "collect", "ok": 1}], "next": {"tick": "2026-02-01 11:02"},
              "last_control": None}
        app = SimpleNamespace(cfg=self.cfg)
        with mock.patch.object(tg_web.remote, "read_remote_status", return_value=st), \
             mock.patch.object(tg_web.remote, "read_status", return_value={"ok": True, "at": "2026-02-01 11:00:05"}):
            d = tg_web.dashboard_payload(app)
        self.assertTrue(d["ok"])
        self.assertEqual(d["today"], "2026-02-01")
        self.assertEqual(d["published_today"], 1)
        self.assertEqual(len(d["today_published"]), 1)
        self.assertEqual(d["today_published"][0]["published_url"], "https://t.me/my_channel/77")
        self.assertEqual(d["today_published"][0]["title"], "第一行")
        self.assertEqual(len(d["scheduled"]), 1)
        self.assertEqual(d["next_queue"], [])
        self.assertEqual(d["sources"][0]["channel"], "@a")
        self.assertEqual(d["health"]["subscribers"], 123)
        self.assertEqual(d["channel"], "my_channel")

    def test_dashboard_next_queue_when_no_scheduled(self):
        from unittest import mock
        from types import SimpleNamespace
        p1, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 1,
                                     "content_hash": "q1", "caption": "low",
                                     "status": "pending", "views": 10})
        p2, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 2,
                                     "content_hash": "q2", "caption": "high",
                                     "status": "pending", "views": 900})
        st = {"ok": True, "server_time": "2026-02-01 11:00:00", "published_today": 0,
              "max_per_day": 40, "gap_minutes": 20, "schedule_paused": True}
        app = SimpleNamespace(cfg=self.cfg)
        with mock.patch.object(tg_web.remote, "read_remote_status", return_value=st), \
             mock.patch.object(tg_web.remote, "read_status", return_value={}):
            d = tg_web.dashboard_payload(app)
        self.assertEqual(d["scheduled"], [])
        self.assertEqual([x["id"] for x in d["next_queue"]], [p2, p1])
        self.assertTrue(d["schedule_paused"])

    def test_build_status_json_shape(self):
        from unittest import mock
        from types import SimpleNamespace
        from tg_feed import cron as tg_cron
        self.store.ensure_source("@a", name="Source A")
        self.store.add_post({"source_channel": "@a", "source_msg_id": 1,
                             "content_hash": "s1", "caption": "cap", "status": "pending",
                             "views": 42})
        app = SimpleNamespace(cfg=self.cfg)
        with mock.patch.object(tg_cron, "_subscribers", return_value=321):
            r = tg_cron.build_status(self.cfg)
        self.assertTrue(r["ok"])
        self.assertEqual(r["counts"]["pending"], 1)
        self.assertEqual(r["subscribers"], 321)
        self.assertEqual(r["sources"][0]["channel"], "@a")
        self.assertEqual(r["sources"][0]["max_views"], 42)
        self.assertIn("tick", r["next"])
        self.assertIn("cron_log_tail", r)


class TestControl(TgBase):
    def test_local_action_validation(self):
        from tg_feed import control
        self.assertEqual(control.build_action_args("pause", {})[0], ["pause"])
        self.assertEqual(control.build_action_args("resume", {})[0], ["resume"])
        self.assertEqual(control.build_action_args("collect_now", {})[0], ["collect-now"])
        a, _ = control.build_action_args("update_config", {
            "max_per_day": 30, "gap_minutes": 15, "window_start": "09:00", "window_end": "22:00"})
        self.assertEqual(a, ["set-config", "--max-per-day", "30", "--gap-minutes", "15",
                             "--window-start", "09:00", "--window-end", "22:00"])
        with self.assertRaises(ValueError):
            control.build_action_args("update_config", {"max_per_day": 999})
        with self.assertRaises(ValueError):
            control.build_action_args("update_config", {"window_start": "25:00"})
        self.assertEqual(control.build_action_args("source_toggle", {"channel": "@abc", "enabled": 0})[0],
                         ["source-toggle", "--channel", "@abc", "--enabled", "0"])
        self.assertEqual(control.build_action_args("source_toggle", {"channel": "@abc", "enabled": 1})[0],
                         ["source-toggle", "--channel", "@abc", "--enabled", "1"])
        with self.assertRaises(ValueError):
            control.build_action_args("source_add", {"channel": "@bad channel; rm -rf /"})
        with self.assertRaises(ValueError):
            control.build_action_args("drop_database", {})

    def test_server_control_pause_resume_and_source_toggle(self):
        from types import SimpleNamespace
        from tg_feed import cron as tg_cron
        self.store.ensure_source("@abc", name="ABC")
        cfg = self.cfg
        r = tg_cron.cmd_control(cfg, SimpleNamespace(action="pause", config=None))
        self.assertTrue(r["ok"]); self.assertTrue(r["schedule_paused"])
        self.assertEqual(self.store.get_setting("schedule_paused"), "1")
        r = tg_cron.cmd_control(cfg, SimpleNamespace(action="resume", config=None))
        self.assertEqual(self.store.get_setting("schedule_paused"), "0")
        r = tg_cron.cmd_control(cfg, SimpleNamespace(action="source-toggle", config=None,
                                                     channel="@abc", enabled=0))
        self.assertTrue(r["ok"]); self.assertFalse(r["enabled"])
        self.assertEqual(self.store.get_source("@abc")["enabled"], 0)

    def test_server_control_set_config_and_backup(self):
        from types import SimpleNamespace
        from tg_feed import cron as tg_cron
        tmp = Path(tempfile.mkdtemp(prefix="tgcfg_"))
        try:
            cfg_path = tmp / "config.yaml"
            cfg = {"tg": {"db": str(self.tmp / "tg_feed.db"), "media_dir": str(self.tmp / "media"),
                          "channel": {"id": "-1001", "bot_token": "T"},
                          "publish": {"max_per_day": 40, "auto_gap_minutes": 20,
                                      "window": ["08:10", "23:00"]}}}
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
            args = SimpleNamespace(action="set-config", config=str(cfg_path),
                                   max_per_day=30, gap_minutes=10,
                                   window_start="09:00", window_end="22:00")
            r = tg_cron.cmd_control(cfg, args)
            self.assertTrue(r["ok"], r)
            new = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            pub = new["tg"]["publish"]
            self.assertEqual(pub["max_per_day"], 30)
            self.assertEqual(pub["auto_gap_minutes"], 10)
            self.assertEqual(pub["window"], ["09:00", "22:00"])
            self.assertTrue(any(x.name.startswith("config.yaml.bak_") for x in tmp.iterdir()))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_pick_next_post_prefers_scheduled_then_views(self):
        from tg_feed import cron as tg_cron
        p1, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 1,
                                     "content_hash": "c1", "caption": "pending high",
                                     "status": "pending", "views": 900})
        p2, _ = self.store.add_post({"source_channel": "@a", "source_msg_id": 2,
                                     "content_hash": "c2", "caption": "sched",
                                     "status": "scheduled", "views": 10})
        self.store.update(p2, scheduled_at="2026-02-01 10:00:00")
        self.assertEqual(tg_cron._pick_next_post(self.store)["id"], p2)
        self.store.update(p2, status="pending")
        self.assertEqual(tg_cron._pick_next_post(self.store)["id"], p1)


class _FakeDiscussionClient:
    def __init__(self):
        self.sent = []

    async def get_entity(self, spec):
        return spec

    async def send_message(self, group, text, comment_to=None, link_preview=True):
        self.sent.append((group, text, comment_to))
        return SimpleNamespace(id=900 + len(self.sent))


class TestDiscussion(TgBase):
    def _cfg(self):
        cfg = dict(self.cfg)
        cfg["channel"] = dict(cfg["channel"], discussion_group="@sese_talk")
        return cfg

    def test_comment_text_and_first_msg_id(self):
        from tg_feed import discussion
        cfg = self._cfg()
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 11,
                                      "content_hash": "hd1", "caption": "标题第一行\n正文"})
        p = self.store.get(pid)
        txt = discussion.comment_text(cfg, p, "ch_main_main_7")
        self.assertIn("https://ai.example.com/?start=ch_main_main_7", txt)
        self.assertIn("@my_channel", txt)
        self.assertIn("@sese_talk", txt)
        self.assertEqual(discussion._first_msg_id("45,46"), 45)
        self.assertEqual(discussion._first_msg_id([0, 77]), 77)
        self.assertEqual(discussion._first_msg_id(""), 0)

    def test_sync_post_comment_and_dedupe(self):
        from tg_feed import discussion
        cfg = self._cfg()
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 12,
                                      "content_hash": "hd2", "caption": "hello"})
        fake = _FakeDiscussionClient()
        r = discussion.sync_post(cfg, self.store, pid, [123], client=fake)
        self.assertTrue(r["ok"])
        self.assertEqual(r["group_msg_id"], 901)
        self.assertEqual(len(fake.sent), 1)
        group, text, cid = fake.sent[0]
        self.assertEqual((group, cid), (-1001234567890, 123))
        self.assertIn("?start=ch_main_main_", text)
        self.assertTrue(self.store.discussion_done(pid, 123, "comment"))
        r2 = discussion.sync_post(cfg, self.store, pid, [123], client=fake)
        self.assertEqual(r2.get("skipped"), "already")
        self.assertEqual(len(fake.sent), 1)

    def test_sync_recent_backfill(self):
        from tg_feed import discussion
        cfg = self._cfg()
        p1, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 21,
                                     "content_hash": "hd21", "caption": "one"})
        p2, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 22,
                                     "content_hash": "hd22", "caption": "two"})
        self.store.mark_published(p1, "201")
        self.store.mark_published(p2, "202,203")
        fake = _FakeDiscussionClient()
        r = discussion.sync_recent(cfg, self.store, limit=10, client=fake)
        self.assertTrue(r["ok"])
        self.assertEqual(r["ok_count"], 2)
        self.assertEqual([c for _, _, c in fake.sent], [202, 201])
        r2 = discussion.sync_recent(cfg, self.store, limit=10, client=fake)
        self.assertEqual(r2.get("skipped"), "none")

    def test_disabled_skips(self):
        from tg_feed import discussion
        cfg = self._cfg()
        cfg["discussion"] = {"enabled": False}
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 31,
                                      "content_hash": "hd31", "caption": "x"})
        r = discussion.sync_post(cfg, self.store, pid, [301], client=_FakeDiscussionClient())
        self.assertEqual(r.get("skipped"), "disabled")

    def test_publish_post_triggers_discussion_sync(self):
        from unittest.mock import patch
        cfg = self._cfg()
        pid, _ = self.store.add_post({"source_channel": "@src", "source_msg_id": 41,
                                      "content_hash": "hd41", "caption": "publish me"})
        with patch.object(publisher_tg, "send_post",
                          return_value={"ok": True, "msg_ids": [501]}), \
             patch("tg_feed.discussion.sync_post",
                   return_value={"ok": True, "group_msg_id": 901}) as m:
            r = publisher_tg.publish_post(cfg, self.store, pid)
        self.assertTrue(r["ok"])
        m.assert_called_once()
        self.assertEqual(m.call_args[0][2:4], (pid, [501]))


if __name__ == "__main__":
    unittest.main()
