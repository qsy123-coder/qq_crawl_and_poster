# -*- coding: utf-8 -*-
"""Stage freshness + server-side delivery verification tests."""
from __future__ import annotations

import time
import unittest

from qq_feed import merged_core as core
from qq_feed import merged_web as web


class FakeOB:
    def __init__(self, history_batches=None, member_last=None, history_error=None):
        self.history_batches = list(history_batches or [])
        self.member_last = list(member_last or [])
        self.history_error = history_error
        self.calls = []

    def call(self, action, **kwargs):
        self.calls.append((action, kwargs))
        if action == "get_group_msg_history":
            if self.history_error:
                raise RuntimeError(self.history_error)
            if len(self.history_batches) > 1:
                return {"messages": self.history_batches.pop(0)}
            if self.history_batches:
                return {"messages": self.history_batches[0]}
            return {"messages": []}
        if action == "get_group_member_info":
            if len(self.member_last) > 1:
                value = self.member_last.pop(0)
            elif self.member_last:
                value = self.member_last[0]
            else:
                value = 0
            return {"last_sent_time": value}
        if action == "send_group_forward_msg":
            return {"message_id": "9001"}
        if action == "send_private_forward_msg":
            return {"message_id": "9002"}
        if action in ("send_group_msg", "send_private_msg"):
            return {"message_id": "9003"}
        return {}


class TestStageFreshness(unittest.TestCase):
    traffic = {"header_text": "", "footer_text": "", "links": [], "card": {}, "send_card": True}

    def test_old_stage_is_not_reused(self):
        now = 1797944000
        r = {"stage_t0": now - 7200, "stage_count": 5, "stage_attr": "3092213701",
             "stage_sig": web._traffic_sig("3092213701", "Fiona", self.traffic)}
        ok, why = web._stage_fresh(r, "3092213701", "Fiona", self.traffic, now=now)
        self.assertFalse(ok)
        self.assertEqual(why, "expired")

    def test_fresh_stage_with_matching_signature(self):
        now = 1797944000
        r = {"stage_t0": now - 30, "stage_count": 4, "stage_attr": "3092213701",
             "stage_sig": web._traffic_sig("3092213701", "Fiona", self.traffic)}
        ok, why = web._stage_fresh(r, "3092213701", "Fiona", self.traffic, now=now)
        self.assertTrue(ok, why)

    def test_changed_traffic_or_attr_forces_restage(self):
        now = 1797944000
        r = {"stage_t0": now - 30, "stage_count": 4, "stage_attr": "3092213701",
             "stage_sig": web._traffic_sig("3092213701", "Fiona", self.traffic)}
        traffic2 = dict(self.traffic, footer_text="changed")
        ok, why = web._stage_fresh(r, "3092213701", "Fiona", traffic2, now=now)
        self.assertFalse(ok)
        self.assertEqual(why, "sig")
        ok, why = web._stage_fresh(r, "3372543343", "Fiona", self.traffic, now=now)
        self.assertFalse(ok)
        self.assertEqual(why, "attr")


class TestVerifyGroupForward(unittest.TestCase):
    def test_accepts_fresh_real_seq(self):
        msgs = [
            {"message_id": "1", "real_seq": 100},
            {"message_id": "9001", "real_seq": 101},
        ]
        ob = FakeOB(history_batches=[msgs], member_last=[100, 200])
        out = core.verify_group_forward(ob, "123", "9001", "1420286242",
                                        before_max=100, before_last_sent=100,
                                        tries=2, interval=0)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["verified"], "history_real_seq")

    def test_rejects_local_echo_duplicate_real_seq(self):
        msgs = [
            {"message_id": "1", "real_seq": 100},
            {"message_id": "9001", "real_seq": 100},
        ]
        # member last_sent_time did not change; local echo must never be accepted.
        ob = FakeOB(history_batches=[msgs], member_last=[100])
        out = core.verify_group_forward(ob, "123", "9001", "1420286242",
                                        before_max=100, before_last_sent=100,
                                        tries=2, interval=0)
        self.assertFalse(out["ok"])
        self.assertIn("local echo", out["error"])

    def test_rejects_card_not_exceeding_before_max(self):
        msgs = [
            {"message_id": "1", "real_seq": 105},
            {"message_id": "9001", "real_seq": 104},
        ]
        ob = FakeOB(history_batches=[msgs], member_last=[100, 200])
        # Member info changed but history explicitly shows an old real_seq, so fail closed.
        out = core.verify_group_forward(ob, "123", "9001", "1420286242",
                                        before_max=105, before_last_sent=100,
                                        tries=2, interval=0)
        self.assertFalse(out["ok"])

    def test_member_last_sent_fallback_when_history_unavailable(self):
        ob = FakeOB(history_error="not in AIO", member_last=[100, 200])
        out = core.verify_group_forward(ob, "123", "9001", "1420286242",
                                        before_max=None, before_last_sent=100,
                                        tries=2, interval=0)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["verified"], "member_last_sent_time")


class TestSendCardDeferred(unittest.TestCase):
    traffic = {"header_text": "", "footer_text": "", "links": [],
               "card": {}, "send_card": True}

    def test_send_by_ids_without_card_then_card(self):
        ob = FakeOB()
        res = core.send_by_ids(ob, "group", "123", ["1", "2"], self.traffic, send_card=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["msg_id"], "9001")
        actions = [c[0] for c in ob.calls]
        self.assertIn("send_group_forward_msg", actions)
        self.assertNotIn("send_group_msg", actions)
        core.send_channel_card(ob, "group", "123", self.traffic)
        actions = [c[0] for c in ob.calls]
        self.assertEqual(actions.count("send_group_msg"), 1)


class TestPrepareStageMedia(unittest.TestCase):
    def test_oversized_image_node_is_shrunk_without_touching_original(self):
        import os
        import tempfile
        from PIL import Image
        from qq_feed import merged_core as core

        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "big.png")
            im = Image.frombytes("RGB", (600, 600), os.urandom(600 * 600 * 3))
            im.save(src, "PNG")
            orig_size = os.path.getsize(src)
            self.assertGreater(orig_size, 250000)
            nodes = [{"user_id": "1", "time": 1, "message": [
                {"type": "image", "data": {"local_path": src, "file": src}},
            ]}]
            out = core.prepare_stage_media(nodes, max_node_bytes=250000)
            new_path = out[0]["message"][0]["data"]["local_path"]
            self.assertNotEqual(new_path, src)
            self.assertTrue(os.path.isfile(new_path))
            self.assertLessEqual(os.path.getsize(new_path), 250000)
            self.assertEqual(os.path.getsize(src), orig_size)
            self.assertEqual(nodes[0]["message"][0]["data"]["local_path"], src)

    def test_default_threshold_compresses_15mb_node(self):
        import os
        import tempfile
        from PIL import Image
        from qq_feed import merged_core as core

        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "big.png")
            im = Image.frombytes("RGB", (720, 720), os.urandom(720 * 720 * 3))
            im.save(src, "PNG")
            orig_size = os.path.getsize(src)
            self.assertGreater(orig_size, 1400 * 1024)
            nodes = [{"user_id": "1", "time": 1, "message": [
                {"type": "image", "data": {"local_path": src, "file": src}},
            ]}]
            out = core.prepare_stage_media(nodes)
            new_path = out[0]["message"][0]["data"]["local_path"]
            self.assertNotEqual(new_path, src)
            self.assertLessEqual(os.path.getsize(new_path), 1400 * 1024)


if __name__ == "__main__":
    unittest.main()
