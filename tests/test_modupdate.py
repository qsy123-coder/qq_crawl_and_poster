# -*- coding: utf-8 -*-
import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from qq_feed import merged_core as core
from qq_feed import modupdate_core as mc
from qq_feed import modupdate_store as store
from qq_feed import modupdate_web as mw


def make_png(w=64, h=96, noise=40) -> bytes:
    im = Image.effect_noise((w, h), noise).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def make_zip(entries: list[tuple[str, bytes]]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return base64.b64encode(buf.getvalue()).decode()


class FakeApp:
    def __init__(self, root: Path):
        self.cfg = {
            "storage": {"db": str(root / "test.db"), "media_dir": str(root / "media")},
            "mod_update": {
                "sender_uin": "2175075194", "owner_uin": "3372543343",
                "at_all_text": " 今日 MOD 更新", "interval_seconds": 0,
                "max_node_kb": 1400, "media_dir": str(root / "media" / "modupdate"),
                "test_groups": ["test1", "test2"], "require_packet": True,
            },
        }


class FakeOB:
    """模拟 NapCat OneBot：按账号记录调用并维护群历史。"""

    def __init__(self, uin: str, world: "FakeWorld"):
        self.uin = uin
        self.w = world

    def packet_ok(self):
        return self.w.packet_ok

    def login_info(self):
        return {"user_id": self.uin, "nickname": self.w.nicks.get(self.uin, self.uin)}

    def call(self, action, **params):
        self.w.calls.append((self.uin, action, params))
        gid = str(params.get("group_id") or "")
        if action == "get_group_member_info":
            uin = str(params.get("user_id") or "")
            if (gid, uin) in self.w.not_members:
                raise core.OneBotError("not in group")
            info = {"user_id": uin, "nickname": "x", "last_sent_time": self.w.last_sent.get((gid, uin), 100)}
            return info
        if action == "get_group_msg_history":
            return {"messages": list(self.w.history.get(gid, []))}
        if action == "send_group_forward_msg":
            if gid in self.w.fail_forward:
                raise core.OneBotError("send failed")
            self.w.msg_seq += 1
            mid = f"card{gid}_{self.w.msg_seq}"
            msgs = self.w.history.setdefault(gid, [])
            self.w.seq[gid] = self.w.seq.get(gid, 10) + 1
            if not self.w.echo_mode:
                msgs.append({"message_id": mid, "real_seq": self.w.seq[gid],
                             "sender": {"user_id": self.uin},
                             "message": [{"type": "forward", "data": {"id": mid}}],
                             "nodes": params.get("messages")})
                self.w.last_sent[(gid, self.uin)] = self.w.last_sent.get((gid, self.uin), 100) + 1
            self.w.forwarded.append((self.uin, gid, params.get("messages")))
            return {"message_id": mid}
        if action == "send_group_msg":
            if gid in self.w.fail_at:
                raise core.OneBotError("at failed")
            self.w.msg_seq += 1
            mid = f"at{gid}_{self.w.msg_seq}"
            self.w.seq[gid] = self.w.seq.get(gid, 10) + 1
            self.w.history.setdefault(gid, []).append({
                "message_id": mid, "real_seq": self.w.seq[gid], "sender": {"user_id": self.uin},
                "message": params.get("message") or [],
            })
            self.w.at_msgs.append((self.uin, gid, params.get("message")))
            return {"message_id": mid}
        raise core.OneBotError(f"unknown action {action}")


class FakeWorld:
    def __init__(self):
        self.calls = []
        self.msg_seq = 0
        self.forwarded = []
        self.at_msgs = []
        self.history = {}
        self.seq = {}
        self.last_sent = {}
        self.not_members = set()
        self.fail_forward = set()
        self.fail_at = set()
        self.echo_mode = False
        self.packet_ok = True
        self.switches = []
        self.nicks = {"2175075194": "Xoo", "3372543343": "zzz7521"}

    def switch(self, cfg, uin):
        self.switches.append(str(uin))
        return {"ok": True, "uin": str(uin)}

    def client(self, cfg, timeout=30):
        return FakeOB(self.switches[-1] if self.switches else "", self)


class ModUpdateTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = FakeApp(self.root)
        self.world = FakeWorld()
        self.sleep_patch = mock.patch("qq_feed.modupdate_core.time.sleep", lambda s: None)
        self.sleep_patch.start()
        self.core_sleep = mock.patch("qq_feed.merged_core.time.sleep", lambda s: None)
        self.core_sleep.start()
        conn = store.connect(cfg=self.app.cfg)
        try:
            store.save_groups(conn, [
                {"id": "9001", "name": "test1 测试群", "member_count": 2, "in_owner": True, "in_sender": True},
                {"id": "9002", "name": "test2 测试群", "member_count": 3, "in_owner": True, "in_sender": True},
                {"id": "9003", "name": "普通群", "member_count": 10, "in_owner": True, "in_sender": True},
            ])
            store.set_selection(conn, ["9001", "9002"])
        finally:
            conn.close()

    def tearDown(self):
        self.sleep_patch.stop()
        self.core_sleep.stop()
        self.tmp.cleanup()

    def upload(self, date_key="2026-12-29", n=3):
        entries = [(f"{i}.png", make_png()) for i in range(n)]
        r = mc.save_zip_upload(self.app.cfg, f"每日更新-{date_key.replace('-', '.')}.zip",
                               make_zip(entries))
        self.assertTrue(r["ok"], r)
        return r

    def run_send(self, gids=None, date_key="2026-12-29", **kw):
        return mc.start_broadcast(
            self.app, date_key, gids or ["9001", "9002"], background=False,
            switch_fn=self.world.switch, client_fn=self.world.client, **kw)


class TestImport(ModUpdateTestBase):
    def test_parse_date_and_natural_sort(self):
        self.assertEqual(mc.parse_date_key("每日更新-2026.12.9.zip"), "2026-12-09")
        self.assertEqual(mc.parse_date_key("每日更新-2026-01-02.zip"), "2026-01-02")
        self.assertEqual(mc.parse_date_key("random.zip"), "")
        names = ["10.png", "2.png", "1.png", "a2.png", "a10.png"]
        self.assertEqual(sorted(names, key=mc.natural_key),
                         ["1.png", "2.png", "10.png", "a2.png", "a10.png"])

    def test_zip_upload_filters_and_sorts(self):
        good = make_png()
        tiny = b"\x89PNG\r\n\x1a\n" + b"0" * 10
        z64 = make_zip([
            ("__MACOSX/._1.png", good),
            ("../evil.png", good),
            ("10.png", good),
            ("2.png", good),
            ("readme.txt", b"hello"),
            ("tiny.png", tiny),
        ])
        r = mc.save_zip_upload(self.app.cfg, "每日更新-2026.12.29.zip", z64)
        self.assertTrue(r["ok"])
        self.assertEqual(r["date_key"], "2026-12-29")
        self.assertEqual(r["count"], 3)
        self.assertEqual([im["filename"] for im in r["images"]], ["2.png", "10.png", "evil.png"])
        self.assertEqual(len(r["skipped"]), 1)
        for im in r["images"]:
            p = Path(mc.image_abs(self.app.cfg, im["path"]))
            self.assertTrue(p.is_file())
            self.assertEqual(p.parent.name, "2026-12-29")

    def test_reupload_overwrites_images(self):
        self.upload(n=3)
        r = self.upload(n=1)
        conn = store.connect(cfg=self.app.cfg)
        try:
            b = store.get_batch(conn, "2026-12-29")
            imgs = store.list_images(conn, b["id"])
        finally:
            conn.close()
        self.assertEqual(len(imgs), 1)
        self.assertEqual(r["date_key"], "2026-12-29")

    def test_bad_zip(self):
        r = mc.save_zip_upload(self.app.cfg, "x.zip", base64.b64encode(b"not a zip").decode())
        self.assertFalse(r["ok"])


class TestSendFlow(ModUpdateTestBase):
    def test_build_nodes_one_image_each(self):
        res = self.upload(n=3)
        imgs = res["images"]
        nodes = mc.build_nodes(self.app.cfg, imgs, "2175075194", "Xoo")
        self.assertEqual(len(nodes), 3)
        for i, n in enumerate(nodes):
            d = n["data"]
            self.assertEqual(n["type"], "node")
            self.assertEqual(d["user_id"], "2175075194")
            self.assertEqual(d["nickname"], "Xoo")
            self.assertEqual(len(d["content"]), 1)
            self.assertEqual(d["content"][0]["type"], "image")
            self.assertTrue(Path(d["content"][0]["data"]["file"]).is_absolute())
            self.assertEqual(d["content"][0], d["message"][0])

    def test_full_send_two_groups(self):
        self.upload(n=3)
        r = self.run_send(["9001", "9002"])
        self.assertTrue(r["ok"])
        self.assertFalse(mc.state_snapshot()["running"])
        # 切号顺序：先 217 发合并消息，再 337 @全体
        self.assertEqual(self.world.switches[:2], ["2175075194", "3372543343"])
        self.assertEqual(len(self.world.forwarded), 2)
        for uin, gid, nodes in self.world.forwarded:
            self.assertEqual(uin, "2175075194")
            self.assertEqual(len(nodes), 3)
            self.assertEqual({n["data"]["user_id"] for n in nodes}, {"2175075194"})
        self.assertEqual(len(self.world.at_msgs), 2)
        for uin, gid, msg in self.world.at_msgs:
            self.assertEqual(uin, "3372543343")
            self.assertEqual(msg[0]["type"], "at")
            self.assertEqual(msg[0]["data"]["qq"], "all")
        conn = store.connect(cfg=self.app.cfg)
        try:
            for gid in ("9001", "9002"):
                d = store.get_delivery(conn, "2026-12-29", gid)
                self.assertEqual(d["status"], "sent")
                self.assertTrue(d["card_msg_id"].startswith(f"card{gid}_"))
                self.assertTrue(d["at_msg_id"].startswith(f"at{gid}_"))
                self.assertTrue(d["verify"])
        finally:
            conn.close()

    def test_dedup_and_force(self):
        self.upload(n=2)
        self.run_send(["9001", "9002"])
        self.assertEqual(len(self.world.forwarded), 2)
        r2 = self.run_send(["9001", "9002"])
        self.assertEqual(len(self.world.forwarded), 2)  # 没重发
        self.assertIn("没有需要发送", r2["error"])
        self.run_send(["9001", "9002"], force=True)
        self.assertEqual(len(self.world.forwarded), 4)
        self.assertEqual(len(self.world.at_msgs), 4)

    def test_not_member_skipped(self):
        self.upload(n=1)
        self.world.not_members.add(("9001", "2175075194"))
        self.run_send(["9001", "9002"])
        self.assertEqual([g for _, g, _ in self.world.forwarded], ["9002"])
        self.assertEqual([g for _, g, _ in self.world.at_msgs], ["9002"])
        conn = store.connect(cfg=self.app.cfg)
        try:
            d1 = store.get_delivery(conn, "2026-12-29", "9001")
            self.assertEqual(d1["status"], "skipped")
            self.assertIn("不在群", d1["error"])
        finally:
            conn.close()

    def test_local_echo_verify_fail_no_at(self):
        self.upload(n=1)
        self.world.echo_mode = True
        self.run_send(["9001"])
        self.assertEqual(len(self.world.at_msgs), 0)
        conn = store.connect(cfg=self.app.cfg)
        try:
            d = store.get_delivery(conn, "2026-12-29", "9001")
            self.assertEqual(d["status"], "failed")
            self.assertIn("未确认", d["error"])
        finally:
            conn.close()

    def test_at_fail_then_retry_at(self):
        self.upload(n=1)
        self.world.fail_at.add("9001")
        self.run_send(["9001", "9002"])
        conn = store.connect(cfg=self.app.cfg)
        try:
            d1 = store.get_delivery(conn, "2026-12-29", "9001")
            self.assertEqual(d1["status"], "sent_at_failed")
            self.assertTrue(d1["card_msg_id"].startswith("card9001_"))
            self.assertFalse(d1["at_msg_id"])
        finally:
            conn.close()
        self.world.fail_at.clear()
        fwd_before = len(self.world.forwarded)
        self.run_send(["9001", "9002"], retry_at=True)
        self.assertEqual(len(self.world.forwarded), fwd_before)  # 不重发卡片
        self.assertEqual([g for _, g, _ in self.world.at_msgs if g == "9001"], ["9001"])
        conn = store.connect(cfg=self.app.cfg)
        try:
            d1 = store.get_delivery(conn, "2026-12-29", "9001")
            self.assertEqual(d1["status"], "sent")
            self.assertTrue(d1["at_msg_id"].startswith("at9001_"))
        finally:
            conn.close()

    def test_packet_not_ready_refuses(self):
        self.upload(n=1)
        self.world.packet_ok = False
        r = self.run_send(["9001"])
        self.assertEqual(len(self.world.forwarded), 0)
        self.assertIn("packet", r["error"])
        conn = store.connect(cfg=self.app.cfg)
        try:
            d = store.get_delivery(conn, "2026-12-29", "9001")
            self.assertEqual(d["status"], "failed")
        finally:
            conn.close()

    def test_switch_recovers_from_qr_wait(self):
        self.upload(n=1)
        calls = []

        def sw(cfg, uin):
            calls.append(uin)
            if len(calls) == 1:
                return {"ok": False, "error": "便携 QQ 当前正在等待 1420286242 扫码登录"}
            self.world.switches.append(uin)
            return {"ok": True, "uin": uin}

        stopped = []
        with mock.patch.object(mc.napcat, "stop", lambda cfg: stopped.append(1) or {"ok": True}):
            r = mc.start_broadcast(self.app, "2026-12-29", ["9001"], background=False,
                                   switch_fn=sw, client_fn=self.world.client)
        self.assertTrue(r["results"] and r["results"][0]["ok"], r)
        self.assertEqual(stopped, [1])
        self.assertEqual(self.world.switches, ["2175075194", "3372543343"])
        self.assertEqual(mc.napcat.exclusive_owner(), "")

    def test_switch_failure_marks_failed(self):
        self.upload(n=1)
        bad = lambda cfg, uin: {"ok": False, "error": "timeout"}
        r = mc.start_broadcast(self.app, "2026-12-29", ["9001"], background=False,
                               switch_fn=bad, client_fn=self.world.client)
        self.assertIn("切换", r["error"])


class TestRoutes(ModUpdateTestBase):
    class H:
        def __init__(self):
            self.code = None
            self.body = None

        def _send(self, code, body, **kw):
            self.code = code
            self.body = body

    def test_state_route(self):
        self.upload(n=2)
        h = self.H()
        ok = mw.route_get(h, self.app, "/api/modupdate/state", {})
        self.assertTrue(ok)
        self.assertEqual(h.code, 200)
        self.assertEqual(h.body["date_key"], "2026-12-29")
        self.assertEqual(len(h.body["batch"]["images"]), 2)
        self.assertTrue(h.body["batch"]["images"][0]["url"].startswith("/media/modupdate/2026-12-29/"))
        self.assertEqual(len(h.body["groups"]), 3)
        self.assertEqual({g["id"] for g in h.body["groups"] if g["selected"]}, {"9001", "9002"})

    def test_select_and_upload_route(self):
        h = self.H()
        z64 = make_zip([("1.png", make_png())])
        mw.route_post(h, self.app, "/api/modupdate/upload",
                      {"filename": "每日更新-2026.12.30.zip", "data_b64": z64})
        self.assertEqual(h.code, 200)
        self.assertEqual(h.body["date_key"], "2026-12-30")
        mw.route_post(h, self.app, "/api/modupdate/groups/select", {"group_ids": ["9003"]})
        self.assertEqual(h.code, 200)
        conn = store.connect(cfg=self.app.cfg)
        try:
            self.assertEqual([g["group_id"] for g in store.list_groups(conn) if g["selected"]], ["9003"])
        finally:
            conn.close()

    def test_refresh_groups_uses_owner_and_sender(self):
        gl = {
            "3372543343": [{"group_id": 9001, "group_name": "test1", "member_count": 2},
                           {"group_id": 9002, "group_name": "test2", "member_count": 3}],
            "2175075194": [{"group_id": 9001, "group_name": "test1", "member_count": 2}],
        }
        w = self.world

        class OB:
            def __init__(self, uin):
                self.uin = uin

            def call(self, action, **params):
                if action == "get_group_list":
                    return gl[self.uin]
                raise AssertionError(action)

        r = mc.refresh_groups(
            self.app,
            switch_fn=lambda cfg, u: (w.switches.append(u) or {"ok": True}),
            client_fn=lambda cfg, timeout=30: OB(w.switches[-1]))
        self.assertTrue(r["ok"])
        self.assertEqual(w.switches, ["3372543343", "2175075194"])
        g1 = [g for g in r["groups"] if g["group_id"] == "9001"][0]
        g2 = [g for g in r["groups"] if g["group_id"] == "9002"][0]
        self.assertEqual(g1["in_sender"], 1)
        self.assertEqual(g2["in_sender"], 0)
        self.assertEqual(r["count"], 2)


if __name__ == "__main__":
    unittest.main()
