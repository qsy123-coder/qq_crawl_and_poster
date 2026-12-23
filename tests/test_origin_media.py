# -*- coding: utf-8 -*-
"""QQ 频道原图 (/o=) 地址转换、校验落盘与排期替换 单测。"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from qq_feed import media as mediamod
from qq_feed.normalize import origin_image_url, parse_feed


IMG_RAW = "https://channel.qpic.cn/psc?/channel/TOKEN!/b=&bo=AQWABwEFgAcWADA!&ek=1&tl=1"
IMG_ORIG = "https://channel.qpic.cn/psc?/channel/TOKEN!/o=&bo=AQWABwEFgAcWADA!&ek=1&tl=1"
IMG_R = "https://channelr.photo.store.qq.com/psc?/channel/TOKEN!/r=&bo=AQWABwEFgAcWADA!"


class TestOriginMedia(unittest.TestCase):
    def test_origin_image_url(self):
        self.assertEqual(origin_image_url(IMG_RAW), IMG_ORIG)
        self.assertEqual(origin_image_url(IMG_ORIG), IMG_ORIG)
        self.assertEqual(origin_image_url(IMG_R),
                         IMG_R.replace("!/r=", "!/o="))
        self.assertEqual(origin_image_url(
            "https://channel.qpic.cn/psc?/channel/T!/c=&bo=x"),
            "https://channel.qpic.cn/psc?/channel/T!/o=&bo=x")
        self.assertEqual(origin_image_url("https://example.com/a.jpg"),
                         "https://example.com/a.jpg")
        self.assertEqual(origin_image_url(""), "")

    def test_parse_feed_prefers_original_url(self):
        feed = {
            "id": "B_test", "createTimeNs": "1700000000000000000",
            "channelInfo": {"guild_number": "g1"},
            "poster": {"id": "1", "nick": "n"},
            "contents": {"contents": [{"type": 1, "text_content": {"text": "hi"}}]},
            "images": [{
                "picUrl": IMG_RAW, "width": 100, "height": 200,
                "is_gif": False, "picId": "p1", "orig_size": 12345,
                "imageMD5": "abc", "is_orig": False,
            }, {
                "picUrl": IMG_R, "width": 50, "height": 60,
                "is_gif": False, "picId": "p2", "orig_size": 99,
                "imageMD5": None, "is_orig": True,
            }],
        }
        p = parse_feed(feed, "g1")
        self.assertEqual(p["images"][0]["url"], IMG_ORIG)
        self.assertEqual(p["images"][0]["orig_size"], 12345)
        self.assertEqual(p["images"][0]["md5"], "abc")
        self.assertEqual(p["images"][1]["url"],
                         IMG_R.replace("!/r=", "!/o="))

    def test_save_media_rejects_non_image_and_accepts_orig(self):
        tmp = Path(tempfile.mkdtemp(prefix="qqmedia_"))
        try:
            good = b"\xff\xd8\xff" + b"x" * 100
            md5 = hashlib.md5(good).hexdigest()
            orig_fetch = mediamod._fetch_bytes
            # 第一次返回错误页 HTML（非图片），之后返回原图
            calls = {"n": 0}

            def fake_fetch(url, referer, timeout=90):
                calls["n"] += 1
                if calls["n"] == 1:
                    return b"<html>error</html>", "text/html"
                return good, "image/jpeg"

            mediamod._fetch_bytes = fake_fetch
            try:
                post = {"source_key": "B_x", "images": [
                    {"url": IMG_ORIG, "orig_size": len(good), "md5": md5,
                     "is_orig": False}]}
                paths = mediamod.save_media(post, tmp)
                self.assertEqual(paths, [])        # 非图片不落盘
                paths = mediamod.save_media(post, tmp)
                self.assertEqual(len(paths), 1)
                self.assertEqual(Path(paths[0]).read_bytes(), good)
            finally:
                mediamod._fetch_bytes = orig_fetch
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_metadata_mismatch_still_accepts_o_url(self):
        """实测部分老帖 orig_size/imageMD5 是旧元数据，/o= 仍是原图，应告警但落盘。"""
        tmp = Path(tempfile.mkdtemp(prefix="qqmedia2_"))
        try:
            good = b"\xff\xd8\xff" + b"z" * 200
            orig_fetch = mediamod._fetch_bytes
            mediamod._fetch_bytes = lambda url, referer, timeout=90: (good, "image/jpeg")
            try:
                final = mediamod._download_verified(
                    IMG_ORIG, tmp / "img_00", "https://pd.qq.com/",
                    expected_size=123, expected_md5="deadbeef")
                self.assertIsNotNone(final)
                self.assertEqual(final.read_bytes(), good)
            finally:
                mediamod._fetch_bytes = orig_fetch
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_redownload_replaces_lossy_file(self):
        tmp = Path(tempfile.mkdtemp(prefix="qqredl_"))
        try:
            d = tmp / "B_x"
            d.mkdir(parents=True)
            old = d / "img_00.jpg"
            old.write_bytes(b"oldlossy")
            good = b"\xff\xd8\xff" + b"z" * 50
            md5 = hashlib.md5(good).hexdigest()
            orig_fetch = mediamod._fetch_bytes
            mediamod._fetch_bytes = lambda url, referer, timeout=90: (good, "image/jpeg")
            try:
                post = {
                    "id": 1, "source_key": "B_x", "text": "hi",
                    "raw_json": json.dumps({"id": "B_x", "images": [{
                        "picUrl": IMG_RAW, "width": 10, "height": 20,
                        "is_gif": False, "picId": "p", "orig_size": len(good),
                        "imageMD5": md5, "is_orig": False}]}),
                    "images_json": json.dumps([{"url": IMG_RAW}]),
                    "local_media": json.dumps([str(old)]),
                }
                res = mediamod.redownload_qq_originals(post, tmp)
                self.assertTrue(res["changed"])
                self.assertEqual(res["replaced"], [0])
                self.assertEqual(res["failed"], [])
                self.assertEqual(old.read_bytes(), good)
                self.assertEqual(res["images"][0]["url"], IMG_ORIG)
                self.assertEqual(res["local_media"], [str(old.resolve())])
            finally:
                mediamod._fetch_bytes = orig_fetch
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
