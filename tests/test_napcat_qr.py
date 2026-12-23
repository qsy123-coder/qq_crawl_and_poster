# -*- coding: utf-8 -*-
"""便携 QQ 扫码登录（NapCat WebUI）接口单测。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qq_feed import napcat


def _cfg(tmp):
    return {"merged": {"napcat_dir": str(tmp), "send_uin": "1420286242"}}


class TestNapcatQr(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qqqr_"))
        self.cfg = _cfg(self.tmp)

    def test_qr_launch_missing_uin_or_exe(self):
        r = napcat.qr_launch(self.cfg, "")
        self.assertFalse(r["ok"])
        self.assertIn("uin", r["error"])
        r2 = napcat.qr_launch(self.cfg, "1420286242")
        self.assertFalse(r2["ok"])
        self.assertIn("QQ.exe", r2["error"])

    def test_status_online_target(self):
        st = {"running": True, "online": True, "uin": "1420286242",
              "nickname": "Auila", "packet": True}
        with mock.patch.object(napcat, "status", return_value=st):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertTrue(r["ok"] and r["online"] and r["phase"] == "online")
        self.assertEqual(r["uin"], "1420286242")

    def test_status_online_other(self):
        st = {"running": True, "online": True, "uin": "3372543343",
              "nickname": "zzz7521", "packet": True}
        with mock.patch.object(napcat, "status", return_value=st):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertFalse(r["online"])
        self.assertEqual(r["phase"], "other_online")
        self.assertEqual(r["other_online"], "3372543343")
        self.assertIn("3372543343", r["message"])

    def test_status_offline(self):
        st = {"running": False, "online": False, "uin": "", "packet": False}
        with mock.patch.object(napcat, "status", return_value=st):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertEqual(r["phase"], "offline")
        self.assertIn("未运行", r["message"])

    def test_status_other_running_instance(self):
        st = {"running": True, "online": False, "uin": "", "packet": False}
        with mock.patch.object(napcat, "status", return_value=st), \
                mock.patch.object(napcat, "_qq_commandline_uins", return_value=["1420286242"]):
            r = napcat.qr_status(self.cfg, "3372543343")
        self.assertEqual(r["phase"], "other_running")
        self.assertEqual(r["running_uin"], "1420286242")
        self.assertIn("1420286242", r["message"])

    def test_status_qrcode_from_check_login(self):
        st = {"running": True, "online": False, "uin": "", "packet": False}
        calls = []

        def fake_call(cfg, path, body=None, timeout=5.0):
            calls.append(path)
            if path == "/QQLogin/CheckLoginStatus":
                return {"code": 0, "data": {"isLogin": False, "loginPhase": "qrcode",
                                             "qrcodeurl": "https://example.test/qr"}}
            raise AssertionError(path)

        with mock.patch.object(napcat, "status", return_value=st), \
                mock.patch.object(napcat, "_webui_call", side_effect=fake_call), \
                mock.patch.object(napcat, "_qr_png_b64", return_value="data:image/png;base64,AAA"):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertEqual(r["phase"], "qrcode")
        self.assertEqual(r["qrcode"], "https://example.test/qr")
        self.assertEqual(r["qr_png"], "data:image/png;base64,AAA")
        self.assertEqual(calls, ["/QQLogin/CheckLoginStatus"])

    def test_status_qrcode_fallback_endpoint(self):
        st = {"running": True, "online": False, "uin": "", "packet": False}
        calls = []

        def fake_call(cfg, path, body=None, timeout=5.0):
            calls.append(path)
            if path == "/QQLogin/CheckLoginStatus":
                return {"code": 0, "data": {"isLogin": False, "loginPhase": ""}}
            if path == "/QQLogin/GetQQLoginQrcode":
                return {"code": 0, "data": {"qrcode": "https://example.test/qr2"}}
            raise AssertionError(path)

        with mock.patch.object(napcat, "status", return_value=st), \
                mock.patch.object(napcat, "_webui_call", side_effect=fake_call), \
                mock.patch.object(napcat, "_qr_png_b64", return_value="data:png"):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertEqual(r["qrcode"], "https://example.test/qr2")
        self.assertEqual(r["qr_png"], "data:png")
        self.assertEqual(calls, ["/QQLogin/CheckLoginStatus", "/QQLogin/GetQQLoginQrcode"])

    def test_status_logged_in_waiting_onebot(self):
        st = {"running": True, "online": False, "uin": "", "packet": False}
        with mock.patch.object(napcat, "status", return_value=st), \
                mock.patch.object(napcat, "_webui_call",
                                  return_value={"code": 0, "data": {"isLogin": True}}):
            r = napcat.qr_status(self.cfg, "1420286242")
        self.assertEqual(r["phase"], "logging_in")
        self.assertIn("初始化", r["message"])

    def test_refresh_success_and_failure(self):
        with mock.patch.object(napcat, "_webui_call",
                               return_value={"code": 0, "data": {}}):
            self.assertTrue(napcat.qr_refresh(self.cfg)["ok"])
        with mock.patch.object(napcat, "_webui_call",
                               return_value={"code": -1, "message": "expired"}):
            r = napcat.qr_refresh(self.cfg)
            self.assertFalse(r["ok"])
            self.assertIn("expired", r["error"])


if __name__ == "__main__":
    unittest.main()
