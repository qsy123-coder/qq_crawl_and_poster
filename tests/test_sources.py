# -*- coding: utf-8 -*-
"""来源池 data/sources.json 单测：seed / CRUD / 规范化 / config 读取 / 拉取失败隔离。"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from qq_feed import sources as srcmod


def _cfg():
    return {
        "source": {
            "max_pages_per_crawl": 5,
            "guilds": [
                {"name": "频道A", "guild_number": "pd111", "share_url": "https://pd.qq.com/s/a"},
                {"name": "频道B", "guild_number": "Cosplay001"},
            ],
        },
        "douyin": {
            "users": [
                {"name": "鹿鹿", "url": "https://www.douyin.com/user/MS4wABC123xyz"},
            ],
        },
    }


class SourceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqsrc_"))
        self.old_file = srcmod.SOURCES_FILE
        srcmod.SOURCES_FILE = self.tmp / "sources.json"
        self.cfg = _cfg()

    def tearDown(self):
        srcmod.SOURCES_FILE = self.old_file
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSeedAndCrud(SourceBase):
    def test_seed_from_config(self):
        items = srcmod.list_all(self.cfg)
        self.assertEqual(len(items), 3)
        ids = {x["id"] for x in items}
        self.assertEqual(ids, {"qq_pd111", "qq_Cosplay001", "dy_MS4wABC123xyz"})
        self.assertTrue(srcmod.SOURCES_FILE.is_file())
        qq = srcmod.qq_sources(self.cfg)
        self.assertEqual(len(qq), 2)
        self.assertEqual(qq[0]["guild_number"], "pd111")
        self.assertEqual(qq[1]["share_url"], "https://pd.qq.com/g/Cosplay001")
        dy = srcmod.douyin_users(self.cfg)
        self.assertEqual(dy[0]["value"], "douyin:MS4wABC123xyz")
        self.assertEqual(dy[0]["name"], "鹿鹿")
        # 第二次 ensure 不重复 seed
        self.assertEqual(len(srcmod.list_all(self.cfg)), 3)

    def test_config_sources_reads_file(self):
        from qq_feed import config as cfgmod
        srcmod.ensure(self.cfg)
        self.assertEqual([s["guild_number"] for s in cfgmod.sources(self.cfg)],
                         ["pd111", "Cosplay001"])
        self.assertEqual(cfgmod.douyin_sources(self.cfg)[0]["value"],
                         "douyin:MS4wABC123xyz")
        # 停用一个 qq 来源后默认列表不再包含，include_disabled 包含
        srcmod.set_enabled(self.cfg, "qq_pd111", False)
        self.assertEqual([s["guild_number"] for s in cfgmod.sources(self.cfg)],
                         ["Cosplay001"])
        self.assertEqual(len(cfgmod.sources(self.cfg, include_disabled=True)), 2)
        # 删除 sources.json 回退 config.yaml 原始来源
        srcmod.SOURCES_FILE.unlink()
        self.assertEqual([s["guild_number"] for s in cfgmod.sources(self.cfg)],
                         ["pd111", "Cosplay001"])

    def test_add_manual_and_duplicate(self):
        rec = srcmod.add_source(self.cfg, "qq", "pd999")
        self.assertEqual(rec["id"], "qq_pd999")
        self.assertEqual(rec["value"], "pd999")
        self.assertEqual(rec["name"], "pd999")
        self.assertEqual(rec["max_pages"], 5)
        rec2 = srcmod.add_source(self.cfg, "qq", "https://pd.qq.com/g/Cosplay002", name="手动频道", max_pages=99)
        self.assertEqual(rec2["value"], "Cosplay002")
        self.assertEqual(rec2["name"], "手动频道")
        self.assertEqual(rec2["max_pages"], 20)
        rec3 = srcmod.add_source(self.cfg, "douyin", "https://www.douyin.com/user/MS4wXYZ999?from=x", name="作者X")
        self.assertEqual(rec3["value"], "douyin:MS4wXYZ999")
        with self.assertRaises(srcmod.SourceError) as cm:
            srcmod.add_source(self.cfg, "qq", "pd999")
        self.assertEqual(cm.exception.code, 409)
        with self.assertRaises(srcmod.SourceError):
            srcmod.add_source(self.cfg, "qq", "")
        with self.assertRaises(srcmod.SourceError):
            srcmod.add_source(self.cfg, "douyin", "https://example.com/nope")
        with self.assertRaises(srcmod.SourceError):
            srcmod.add_source(self.cfg, "qq", "https://pd.qq.com/s/shortlink", resolve=False)

    def test_update_and_delete(self):
        srcmod.ensure(self.cfg)
        rec = srcmod.update_source(self.cfg, "qq_pd111", name="改名", max_pages=0)
        self.assertEqual(rec["name"], "改名")
        self.assertEqual(rec["max_pages"], 1)
        srcmod.update_source(self.cfg, "qq_pd111", enabled=False)
        self.assertEqual(len(srcmod.list_enabled(self.cfg)), 2)
        with self.assertRaises(srcmod.SourceError) as cm:
            srcmod.update_source(self.cfg, "nope", name="x")
        self.assertEqual(cm.exception.code, 404)
        self.assertTrue(srcmod.delete_source(self.cfg, "qq_pd111"))
        self.assertFalse(srcmod.delete_source(self.cfg, "qq_pd111"))
        self.assertEqual(len(srcmod.list_all(self.cfg)), 2)


class TestRunPull(unittest.TestCase):
    def test_failure_isolation_and_tokens(self):
        cfg = _cfg()
        calls = []
        written = {}

        def crawl_fn(cfg_, db, pages, **kw):
            calls.append((pages, kw.get("only"), kw.get("include_disabled")))
            if kw["only"] == ["Cosplay001"]:
                raise RuntimeError("接口超时")
            return 2, 5, [{"name": "频道A", "new": 2, "seen": 5}]

        targets = [
            {"id": "qq_pd111", "kind": "qq", "name": "频道A", "value": "pd111", "max_pages": 5},
            {"id": "qq_Cosplay001", "kind": "qq", "name": "频道B", "value": "Cosplay001", "max_pages": 3},
            {"id": "dy_MS4w", "kind": "douyin", "name": "鹿鹿", "value": "douyin:MS4w"},
        ]
        res = srcmod.run_pull(cfg, None, targets, None, crawl_fn,
                              lambda sid, st: written.__setitem__(sid, st))
        self.assertEqual(len(res), 3)
        self.assertTrue(written["qq_pd111"]["ok"])
        self.assertEqual(written["qq_pd111"]["new"], 2)
        self.assertFalse(written["qq_Cosplay001"]["ok"])
        self.assertIn("接口超时", written["qq_Cosplay001"]["error"])
        self.assertEqual(written["qq_Cosplay001"]["pages"], 3)
        self.assertEqual(written["dy_MS4w"]["pages"], 5)
        self.assertEqual(calls[2][1], ["MS4w"])
        self.assertTrue(all(c[2] is True for c in calls))
        # 指定页数覆盖默认值
        written.clear()
        srcmod.run_pull(cfg, None, targets[:1], 8, crawl_fn,
                        lambda sid, st: written.__setitem__(sid, st))
        self.assertEqual(written["qq_pd111"]["pages"], 8)

    def test_cancel_event_skips_sources(self):
        import threading
        cfg = _cfg()
        ev = threading.Event()
        ev.set()
        calls = []

        def crawl_fn(*a, **kw):
            calls.append(1)
            return 0, 0, []

        res = srcmod.run_pull(cfg, None, [{"id": "x", "kind": "qq", "value": "pd1"}],
                              None, crawl_fn, lambda sid, st: None, cancel_event=ev)
        self.assertEqual(res, [])
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
