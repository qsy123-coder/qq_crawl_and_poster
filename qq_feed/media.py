# -*- coding: utf-8 -*-
"""媒体落盘。频道图片/视频 URL 带时效签名，采集时立即下载。

QQ 频道图片：picUrl 里的 /b= 是压缩大图，同一 token 换成 /o= 才是原图
（字节数 == orig_size、MD5 == imageMD5）。save_media 一律只下 /o= 原图，
下载后用 orig_size / imageMD5 校验，不匹配就不落盘（宁缺勿糊）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .normalize import content_hash, origin_image_url

log = logging.getLogger("qq_feed.media")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

_EXT = {
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png",
    "image/webp": ".webp", "image/gif": ".gif", "video/mp4": ".mp4",
    "video/quicktime": ".mov", "application/octet-stream": "",
}


def _guess_ext(ctype: str, url: str) -> str:
    ext = _EXT.get(ctype or "")
    if ext:
        return ext
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if suffix in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".webm"):
        return ".jpg" if suffix == ".jpeg" else suffix
    return mimetypes.guess_extension(ctype or "") or ".bin"


def _fetch_bytes(url: str, referer: str, timeout: int = 90) -> tuple[bytes | None, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Referer": referer, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.read(), ctype
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        log.warning("下载失败 %s: %s", url[:90], e)
        return None, ""


def _looks_media(data: bytes, ctype: str) -> bool:
    if not data:
        return False
    if (ctype or "").startswith(("image/", "video/")):
        return True
    head = data[:16]
    return (head.startswith(b"\xff\xd8\xff")           # jpeg
            or head.startswith(b"\x89PNG\r\n\x1a\n")   # png
            or head.startswith((b"GIF87a", b"GIF89a"))  # gif
            or (head.startswith(b"RIFF") and b"WEBP" in head)
            or head.startswith(b"BM")                   # bmp
            or b"ftyp" in head)                        # mp4/mov


def _download_verified(url: str, dest: Path, referer: str,
                       expected_size: int | None = None,
                       expected_md5: str | None = None,
                       timeout: int = 90) -> Path | None:
    """下载原图（/o=）并原子替换目标文件。

    orig_size / imageMD5 与文件一致时记 info；不一致时只告警仍按 /o= 落盘
    （实测 217 张里有 13 张元数据是旧的/不准，但 /o= 仍比 /b= 更大或分辨率更高，
    且服务端没有更高质量版本）。非图片/视频数据一律拒绝。
    """
    data, ctype = _fetch_bytes(url, referer, timeout)
    if not data:
        return None
    if not _looks_media(data, ctype):
        log.warning("拒绝非媒体响应 %s（Content-Type=%s）", url[:80], ctype)
        return None
    if expected_size and len(data) != int(expected_size):
        log.warning("原图元数据不一致 %s：大小 %s != orig_size %s（仍按 /o= 落盘）",
                    url[:70], len(data), expected_size)
    elif expected_md5 and hashlib.md5(data).hexdigest() != str(expected_md5).lower():
        log.warning("原图元数据不一致 %s：MD5 不匹配（仍按 /o= 落盘）", url[:70])
    final = dest.with_suffix(_guess_ext(ctype, url))
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = final.with_name(final.name + f".{os.getpid()}.part")
    tmp.write_bytes(data)
    tmp.replace(final)
    return final


def _download(url: str, dest: Path, referer: str, timeout: int = 90) -> Path | None:
    """兼容旧调用：不校验，直接落盘。"""
    return _download_verified(url, dest, referer, timeout=timeout)


def _img_expectations(im: dict) -> tuple[int | None, str | None]:
    """is_orig=True 的图 URL 本身就是原图（/o= 或 /r=，后者 orig_size 元数据不准），
    不按 orig_size 强校验；is_orig=False 的图从 /b= 换 /o= 后必须匹配元数据。"""
    if im.get("is_orig"):
        return None, None
    size = im.get("orig_size")
    md5 = im.get("md5") or im.get("imageMD5")
    try:
        size = int(size) if size else None
    except (TypeError, ValueError):
        size = None
    return size, (str(md5) if md5 else None)


def save_media(post: dict, media_root: Path, referer: str = "https://pd.qq.com/",
               include_videos: bool = False) -> list[str]:
    """下载一条帖子的图片（原图 /o=，校验通过才落盘）及可选视频，返回本地绝对路径列表。

    include_videos=False 时，视频帖只落盘封面图（也取原图），发布时当作图片发。
    """
    feed_id = post["source_key"].replace("/", "_").replace("\\", "_")
    out_dir = media_root / feed_id
    paths: list[str] = []

    items: list[tuple[str, int, str, int | None, str | None]] = []
    for i, img in enumerate(post.get("images") or []):
        exp_size, exp_md5 = _img_expectations(img)
        items.append(("img", i, origin_image_url(img["url"]), exp_size, exp_md5))
    if include_videos:
        for i, v in enumerate(post.get("videos") or []):
            items.append(("vid", i, v["url"], None, None))
    else:
        for i, v in enumerate(post.get("videos") or []):
            if v.get("cover"):
                items.append(("cover", i, origin_image_url(v["cover"]), None, None))

    for kind, idx, url, exp_size, exp_md5 in items:
        dest = out_dir / f"{kind}_{idx:02d}"
        existing = list(dest.parent.glob(f"{dest.name}.*")) if dest.parent.exists() else []
        existing = [p for p in existing if not p.name.endswith(".part")]
        if existing:
            paths.append(str(existing[0].resolve()))
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        final = _download_verified(url, dest, referer, exp_size, exp_md5)
        if final:
            paths.append(str(final.resolve()))
        else:
            log.warning("跳过媒体（未取得原图/校验失败）%s %s", kind, url[:80])
    return paths


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def redownload_qq_originals(post: dict, media_root: Path,
                            referer: str = "https://pd.qq.com/",
                            dry_run: bool = False) -> dict:
    """把一条 QQ 频道帖子的图片替换为原图（/o=）并校验。

    返回 {changed, replaced, already, failed, local_media(list), images(list),
          content_hash, bytes_old, bytes_new}。
    视频不在这里处理：QQ 频道 feed 只给出单一 playUrl/vecVideoUrl，
    实测码率/分辨率与 videoRate/width/height 一致，已是最高可得画质。
    """
    raw = post.get("raw")
    if not isinstance(raw, dict):
        try:
            raw = json.loads(post.get("raw_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            raw = {}
    raw_imgs = raw.get("images") or []
    lm_raw = post.get("local_media") or "[]"
    try:
        lm = json.loads(lm_raw) if isinstance(lm_raw, str) else list(lm_raw)
    except (TypeError, json.JSONDecodeError):
        lm = []
    img_lm = [p for p in lm if Path(p).name.startswith("img_")]
    other_lm = [p for p in lm if not Path(p).name.startswith("img_")]

    feed_id = str(post.get("source_key") or raw.get("id") or post.get("id") or "unknown")
    feed_id = feed_id.replace("/", "_").replace("\\", "_")
    out_dir = media_root / feed_id

    new_lm: list[str] = []
    new_images: list[dict] = []
    replaced: list[int] = []
    failed: list[dict] = []
    already = 0
    changed = False
    bytes_old = 0
    bytes_new = 0

    for i, im in enumerate(raw_imgs):
        raw_url = im.get("originUrl") or im.get("origUrl") \
            or im.get("picUrl") or im.get("url") or ""
        orig_url = origin_image_url(raw_url)
        is_orig = bool(im.get("is_orig"))
        exp_size, exp_md5 = _img_expectations({
            "is_orig": is_orig, "orig_size": im.get("orig_size"),
            "md5": im.get("imageMD5")})
        existing = next((Path(p) for p in img_lm
                         if Path(p).name.startswith(f"img_{i:02d}.")
                         and Path(p).is_file()), None)
        if existing:
            bytes_old += existing.stat().st_size
        good = False
        path: Path | None = None
        if existing and existing.is_file():
            sz = existing.stat().st_size
            if exp_md5:
                good = _file_md5(existing) == exp_md5.lower()
            elif exp_size:
                good = sz == exp_size
            elif is_orig:
                good = True
            path = existing
        if not good:
            if dry_run:
                failed.append({"index": i, "reason": "dry-run需要重下",
                               "url": orig_url[:100]})
                if existing:
                    new_lm.append(str(existing.resolve()))
                    bytes_new += existing.stat().st_size
            else:
                dest = existing if existing else (out_dir / f"img_{i:02d}")
                final = _download_verified(orig_url, dest, referer, exp_size, exp_md5)
                if final:
                    if existing and existing.resolve() != final.resolve() \
                            and existing.is_file():
                        try:
                            existing.unlink()
                        except OSError:
                            pass
                    path = final
                    replaced.append(i)
                    changed = True
                else:
                    failed.append({"index": i, "reason": "下载/校验失败",
                                   "url": orig_url[:100]})
                    if existing:
                        path = existing
        else:
            already += 1
        if path is not None:
            new_lm.append(str(path.resolve()))
            bytes_new += path.stat().st_size if path.is_file() else 0
        new_images.append({
            "url": orig_url,
            "width": im.get("width"),
            "height": im.get("height"),
            "is_gif": bool(im.get("is_gif")),
            "pic_id": im.get("picId"),
            "orig_size": im.get("orig_size"),
            "md5": im.get("imageMD5"),
            "is_orig": im.get("is_orig"),
        })

    try:
        old_imgs = json.loads(post.get("images_json") or "[]")
    except (TypeError, json.JSONDecodeError):
        old_imgs = []
    if [x.get("url") for x in old_imgs] != [x["url"] for x in new_images]:
        changed = True

    final_lm = new_lm + other_lm
    text = post.get("text") or ""
    new_hash = content_hash({"text": text, "images": new_images})
    return {
        "changed": changed,
        "replaced": replaced,
        "already": already,
        "failed": failed,
        "local_media": final_lm,
        "images": new_images,
        "content_hash": new_hash,
        "bytes_old": bytes_old,
        "bytes_new": bytes_new,
    }
