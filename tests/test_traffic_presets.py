# -*- coding: utf-8 -*-
"""合并记录引流预设 CRUD 单测。"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from qq_feed import merged_store as ms


class TestTrafficPresets(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqpreset_"))
        self.db = self.tmp / "t.db"
        ms.ensure_schema(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create_update_delete_preset(self):
        card = {"app": "com.tencent.channel.invite",
                "meta": {"contact": {"title": "频道A", "jumpUrl": "https://pd.qq.com/s/a"}}}
        pid = ms.save_preset(self.db, "渠道A", {
            "header_text": "头部A", "footer_text": "尾部A",
            "links": ["https://pd.qq.com/s/a"], "card": card, "send_card": True,
        })
        rows = ms.list_presets(self.db)
        self.assertEqual(len(rows), 1)
        p = rows[0]
        self.assertEqual(p["id"], pid)
        self.assertEqual(p["name"], "渠道A")
        self.assertEqual(p["header_text"], "头部A")
        self.assertEqual(p["footer_text"], "尾部A")
        self.assertEqual(p["links"], ["https://pd.qq.com/s/a"])
        self.assertEqual(p["card"]["meta"]["contact"]["title"], "频道A")
        self.assertEqual(p["send_card"], 1)

        # 同名保存 = 覆盖更新（不新增行）
        pid2 = ms.save_preset(self.db, "渠道A", {
            "header_text": "头部A2", "footer_text": "尾部A2",
            "links": [], "card": card, "send_card": False,
        })
        self.assertEqual(pid2, pid)
        rows = ms.list_presets(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["header_text"], "头部A2")
        self.assertEqual(rows[0]["send_card"], 0)

        # 按 id 改名 + 不同 id 重名报错
        pid3 = ms.save_preset(self.db, "渠道B", {
            "header_text": "B", "footer_text": "B", "links": [], "card": card,
        }, preset_id=pid)
        self.assertEqual(pid3, pid)
        self.assertEqual(ms.get_preset(self.db, pid)["name"], "渠道B")
        with self.assertRaises(ValueError):
            ms.save_preset(self.db, "", {"header_text": "x"})
        pid_other = ms.save_preset(self.db, "渠道C", {"header_text": "C"})
        with self.assertRaises(ValueError):
            ms.save_preset(self.db, "渠道C", {"header_text": "C2"}, preset_id=pid)
        self.assertIsNotNone(ms.get_preset(self.db, pid_other))

        self.assertTrue(ms.delete_preset(self.db, pid))
        self.assertFalse(ms.delete_preset(self.db, pid))
        self.assertEqual(len(ms.list_presets(self.db)), 1)

    def test_presets_do_not_change_global_traffic(self):
        # 预设只存模板，不影响现有全局引流配置
        before = ms.get_traffic(self.db)
        self.assertIsNone(before)
        ms.save_preset(self.db, "P", {"header_text": "h", "footer_text": "f",
                                      "links": ["u"], "card": {}})
        self.assertIsNone(ms.get_traffic(self.db))


if __name__ == "__main__":
    unittest.main()
