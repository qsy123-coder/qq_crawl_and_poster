# -*- coding: utf-8 -*-
"""媒体校验/压缩、内容哈希、文案清洗与发布文案组装。"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from PIL import Image

from . import tracker

IMAGE_MAGIC = {
    b"\xff\xd8\xff": "jpg",
    b"\x89PNG\r\n\x1a\n": "png",
    b"GIF87a": "gif",
    b"GIF89a": "gif",
    b"RIFF": "webp",
    b"BM": "bmp",
}
VIDEO_EXT = {".mp4", ".m4v", ".mov", ".webm", ".mkv"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

# 不搬运的内容（未成年/真人/非自愿等），命中直接拒绝
BANNED_KEYWORDS = [
    "loli", "萝莉", "幼女", "未成年", "儿童", "child", "kid",
    "强奸", "迷奸", "偷拍", "nonconsensual", "真人",
]

_URL_RE = re.compile(r"(https?://\S+|www\.\S+|t\.me/\S+)", re.I)
_PROMO_RE = re.compile(
    r"(加入频道|订阅频道|关注频道|广告合作|投稿|商务合作|频道推荐|点击链接加入|"
    r"Telegram频道|TG频道|频道ID|更多资源|每日更新资源)", re.I)
_SPACE_RE = re.compile(r"[ \t]+")
# 源频道常附带的站外广告文案：从命中行开始整段丢弃
_AD_START_RE = re.compile(
    r"(春水\s*live|桃花岛|看里番|里番世界|AI\s*角色扮演|无审查|网页预览|"
    r"点击下载|下载\s*App|新人注册|体验积分|福利放送|创作节|奖池|"
    r"哦齁齁|母猪|肉偶|催眠洗脑|异种触手|公共露出|常识修改|家教沦陷)", re.I)


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def content_hash(caption: str, file_hashes: list[str]) -> str:
    """正文 + 媒体哈希（保持顺序）计算内容指纹，用于跨源去重。"""
    h = hashlib.sha256()
    h.update((caption or "").strip().encode("utf-8"))
    for x in file_hashes:
        h.update(b"\0")
        h.update(str(x).encode("ascii"))
    return h.hexdigest()


def sniff_ext(path: str | Path) -> str:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return ""
    for magic, ext in IMAGE_MAGIC.items():
        if head.startswith(magic):
            return ext
    p = Path(path)
    if p.suffix.lower() in VIDEO_EXT:
        return p.suffix.lower().lstrip(".")
    return ""


def media_kind(path: str | Path) -> str:
    ext = sniff_ext(path)
    if ext in ("jpg", "jpeg", "png", "gif", "webp", "bmp"):
        return "photo"
    if ext in ("mp4", "m4v", "mov", "webm", "mkv"):
        return "video"
    return ""


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "media"


def _save_jpeg(src: Path, dest: Path, max_side: int, quality: int) -> tuple[int, int, int]:
    with Image.open(src) as im:
        w, h = im.size
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        if im.mode in ("RGBA", "LA", "P"):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        dest.parent.mkdir(parents=True, exist_ok=True)
        im.save(dest, "JPEG", quality=quality, optimize=True)
        return im.size[0], im.size[1], dest.stat().st_size


def _make_thumb(src: Path, dest: Path, side: int = 360) -> bool:
    try:
        with Image.open(src) as im:
            w, h = im.size
            scale = min(1.0, side / float(max(w, h) or 1))
            if scale < 1.0:
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            im = im.convert("RGB")
            dest.parent.mkdir(parents=True, exist_ok=True)
            im.save(dest, "JPEG", quality=78, optimize=True)
        return True
    except Exception:
        return False


def check_banned(text: str) -> str:
    low = (text or "").lower()
    for kw in BANNED_KEYWORDS:
        if kw.lower() in low:
            return f"命中禁止关键词：{kw}"
    return ""


def clean_caption(text: str, limit: int = 900) -> str:
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw in t.split("\n"):
        if _AD_START_RE.search(raw):
            break  # 源站广告从这一行开始整段丢弃
        ln = _URL_RE.sub("", raw)
        ln = _PROMO_RE.sub("", ln)
        ln = _SPACE_RE.sub(" ", ln).strip()
        if ln:
            lines.append(ln)
    t = "\n".join(lines).strip()
    if len(t) > limit:
        t = t[:limit].rstrip()
    return t


def prepare_media(src_paths: list[str | Path], media_dir: str | Path, subdir: str,
                  max_side: int = 1600, quality: int = 86,
                  max_media_mb: int = 20) -> tuple[list[str], list[dict], list[str]]:
    """把下载的媒体规范化到 media_dir/subdir。

    返回 (local_media 相对路径列表, media 元信息列表, 源文件哈希列表)。
    """
    root = Path(media_dir)
    sub = root / subdir
    sub.mkdir(parents=True, exist_ok=True)
    thumb_dir = sub / "thumbs"
    local: list[str] = []
    meta: list[dict] = []
    hashes: list[str] = []
    limit_bytes = int(max_media_mb) * 1024 * 1024

    for i, sp in enumerate(src_paths):
        src = Path(sp)
        if not src.is_file():
            continue
        kind = media_kind(src)
        if not kind:
            continue
        if src.stat().st_size > limit_bytes:
            continue
        hashes.append(sha256_file(src))
        ext = sniff_ext(src)
        if kind == "photo" and ext != "gif":
            dest = sub / f"{i:02d}.jpg"
            try:
                w, h, size = _save_jpeg(src, dest, max_side, quality)
            except Exception:
                # 解不开的图片先跳过，避免整条失败
                continue
            rel = dest.relative_to(root).as_posix()
            thumb_rel = ""
            tdest = thumb_dir / f"{i:02d}.jpg"
            if _make_thumb(dest, tdest):
                thumb_rel = tdest.relative_to(root).as_posix()
            local.append(rel)
            meta.append({"kind": "photo", "file": rel, "thumb": thumb_rel,
                         "width": w, "height": h, "bytes": size})
        else:
            safe_ext = ext if ext in ("gif", "mp4", "m4v", "mov", "webm", "mkv") else "bin"
            dest = sub / f"{i:02d}.{safe_ext}"
            shutil.copy2(src, dest)
            rel = dest.relative_to(root).as_posix()
            thumb_rel = ""
            if kind == "photo":
                tdest = thumb_dir / f"{i:02d}.jpg"
                if _make_thumb(dest, tdest):
                    thumb_rel = tdest.relative_to(root).as_posix()
            local.append(rel)
            meta.append({"kind": kind, "file": rel, "thumb": thumb_rel,
                         "width": 0, "height": 0, "bytes": dest.stat().st_size})
    return local, meta, hashes


def build_caption(cfg: dict, post: dict, tok: str = "") -> str:
    """发布文案 = 清洗正文 + 固定签名 + 固定广告 + 带 start 的网站入口。"""
    tg = cfg.get("tg") if isinstance(cfg.get("tg"), dict) else cfg
    tg = tg or {}
    ch = tg.get("channel") or {}
    text = clean_caption(post.get("caption") or "", limit=800)
    parts = [text] if text else []
    sig = str(ch.get("signature") or "").strip()
    if sig and sig not in text:
        parts.append(sig)
    ad = str(ch.get("ad_text") or "").strip()
    if ad and ad not in text:
        parts.append(ad)
    url = str(ch.get("website_url") or "").strip()
    if url:
        if not tok and post.get("id"):
            tok = tracker.make_token(tg, int(post["id"]))
        link = tracker.build_link(url, tok)
        if link and link not in text:
            parts.append(link)
    out = "\n".join(p for p in parts if p).strip()
    if len(out) > 1024:
        out = out[:1021].rstrip() + "..."
    return out
