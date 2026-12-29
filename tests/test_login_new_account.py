# -*- coding: utf-8 -*-
import tempfile
import shutil
import unittest
from pathlib import Path

from qq_feed import config as cfgmod
from qq_feed.login_session import LoginSession


class _Ctx:
    def __init__(self, cookies):
        self._cookies = cookies

    def cookies(self):
        return list(self._cookies)


class LoginNewAccountTest(unittest.TestCase):
    def test_detect_uin_and_nick(self):
        ctx = _Ctx([
            {"name": "skey", "value": "abc", "domain": ".qq.com"},
            {"name": "p_uin", "value": "o12345678", "domain": ".pd.qq.com"},
            {"name": "ptnick_12345678", "value": "586f6f", "domain": ".ptlogin2.qq.com"},
        ])
        self.assertEqual(LoginSession._detect_uin(ctx), "12345678")
        self.assertEqual(LoginSession._detect_nick(ctx, "12345678"), "Xoo")
        self.assertEqual(LoginSession._detect_uin(_Ctx([])), "")

    def test_finalize_existing_account(self):
        tmp = Path(tempfile.mkdtemp(prefix="qq_newacct_"))
        pending = tmp / "tmp_profile_new_x"
        pending.mkdir()
        try:
            cfg = cfgmod.load()
            s = LoginSession(cfg, account={"uin": "", "profile_dir": str(pending)},
                             new_account=True)
            s.new_uin = "2175075194"
            s._finalize_new_account()
            self.assertTrue(s.new_existing)
            self.assertFalse(pending.exists())
            self.assertIn("已存在", s.message)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_finalize_new_account_moves_profile_and_saves(self):
        tmp = Path(tempfile.mkdtemp(prefix="qq_newacct_"))
        orig_root, orig_acc = cfgmod.ROOT, cfgmod.ACCOUNTS_FILE
        try:
            cfgmod.ROOT = tmp
            cfgmod.ACCOUNTS_FILE = tmp / "data" / "accounts.yaml"
            pending = tmp / "data" / "tmp_profile_new_x"
            pending.mkdir(parents=True)
            (pending / "marker.txt").write_text("ok", encoding="utf-8")
            cfg = {"account": {"uin": ""}, "accounts": []}
            s = LoginSession(cfg, account={"uin": "", "profile_dir": str(pending)},
                             new_account=True, new_name="", new_cap=6, new_gap=120)
            s.new_uin = "123456789"
            s.new_nickname = "测试昵称"
            s._finalize_new_account()
            self.assertFalse(s.new_existing)
            target = tmp / "data" / "profile_123456789"
            self.assertTrue(target.is_dir())
            self.assertTrue((target / "marker.txt").is_file())
            self.assertFalse(pending.exists())
            items = cfgmod.extra_accounts()
            self.assertEqual(len(items), 1)
            self.assertEqual(str(items[0]["uin"]), "123456789")
            self.assertEqual(items[0]["name"], "测试昵称")
            self.assertEqual(items[0]["max_per_day"], 6)
            self.assertEqual(items[0]["gap_minutes"], 120)
        finally:
            cfgmod.ROOT, cfgmod.ACCOUNTS_FILE = orig_root, orig_acc
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
