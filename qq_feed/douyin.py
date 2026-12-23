# -*- coding: utf-8 -*-
"""抖音作者主页采集。

思路：抖音 web 的 aweme/post 接口要 a_bogus 签名，自己拼参数过不了；
这里用屏外有头 Chrome 打开作者主页，页面自己发请求，我们拦截响应拿 aweme_list。
（headless 会被抖音风控，必须 headless=False + 窗口挪出屏幕。）

产物：视频/图文帖子 → 封面图（可选视频）落盘 → 进同一个 posts 待审队列。
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

log = logging.getLogger("qq_feed.douyin")

CST = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

_SEC_UID_RE = re.compile(r"/user/([A-Za-z0-9_\-]+)")
_TAG_RE = re.compile(r"#[^\s#]+")


def clean_desc(desc: str) -> str:
    """去掉抖音话题标签（#原神 #cos ...），保留正文。"""
    s = _TAG_RE.sub(" ", desc or "")
    lines = [ln.strip() for ln in s.splitlines()]
    s = " ".join(ln for ln in lines if ln)
    return s.strip().strip("#").strip()


def sec_uid_of(url: str) -> str:
    m = _SEC_UID_RE.search(url or "")
    return m.group(1) if m else ""


def _launch(pw, cfg: dict):
    dcfg = cfg.get("douyin") or {}
    profile = Path(dcfg.get("profile_dir") or "data/profile_douyin")
    profile.mkdir(parents=True, exist_ok=True)
    return pw.chromium.launch_persistent_context(
        user_data_dir=str(profile),
        channel=(cfg.get("browser") or {}).get("channel") or "chrome",
        headless=False,
        args=["--window-position=-32000,-32000", "--window-size=1280,900",
              "--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        user_agent=UA,
        viewport={"width": 1280, "height": 900},
    )


def fetch_user_videos(cfg: dict, url: str, *, scrolls: int = 6,
                      wait_ms: int = 2500) -> list[dict]:
    """打开作者主页，滚动触发翻页，收集所有 aweme 条目（按 aweme_id 去重）。"""
    items: dict[str, dict] = {}

    with sync_playwright() as pw:
        ctx = _launch(pw, cfg)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def on_resp(r):
                if "/aweme/v1/web/aweme/post/" not in r.url:
                    return
                try:
                    data = r.json()
                except Exception:
                    return
                for a in data.get("aweme_list") or []:
                    aid = str(a.get("aweme_id") or "")
                    if aid:
                        items[aid] = a

            page.on("response", on_resp)
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(wait_ms)
            for _ in range(scrolls):
                try:
                    page.mouse.wheel(0, 1400)
                except Exception:
                    pass
                page.wait_for_timeout(wait_ms)
            title = ""
            try:
                title = page.title()
            except Exception:
                pass
            log.info("抖音主页 %s 抓到 %s 条（title=%s）", url, len(items), title[:30])
        finally:
            ctx.close()

    rows = list(items.values())
    rows.sort(key=lambda a: int(a.get("create_time") or 0), reverse=True)
    return rows


# ---------------------------------------------------------------- 落盘
def _http_get(url: str, out: Path, referer: str) -> bool:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "*/*",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        if not data:
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return True
    except Exception as e:
        log.warning("下载失败 %s: %s", url[:80], e)
        return False


def _pick(url_list) -> str:
    if not url_list:
        return ""
    urls = [u for u in url_list if isinstance(u, str) and u.startswith("http")]
    return urls[0] if urls else ""


def _http_get_any(urls: list[str], out: Path, referer: str) -> bool:
    """依次尝试多个 CDN 地址（抖音每个清晰度给 3 个镜像，常有一条超时）。"""
    for u in urls:
        if _http_get(u, out, referer):
            return True
    return False


def _best_video_urls(item: dict) -> tuple[list[str], str]:
    """取原画质：先比分辨率（高→低），同分辨率下优先 h264，再比码率。

    video.play_addr 只是默认清晰度（常见 540p），bit_rate[] 才是完整阶梯，
    里面可能有 1080p / 4K。QQ 上传对 h264 兼容性最好，所以同分辨率优先 h264；
    但如果更高分辨率只有 h265，也照取（原画优先）。
    """
    v = item.get("video") or {}
    cands: list[tuple[int, int, int, int, list[str], str]] = []
    for br in v.get("bit_rate") or []:
        pa = br.get("play_addr") or {}
        urls = [u for u in (pa.get("url_list") or [])
                if isinstance(u, str) and u.startswith("http")]
        if not urls:
            continue
        w = int(pa.get("width") or br.get("width") or 0)
        h = int(pa.get("height") or br.get("height") or 0)
        cands.append((h, w, 1 if not br.get("is_h265") else 0,
                      int(br.get("bit_rate") or 0), urls,
                      str(br.get("gear_name") or "")))
    if cands:
        cands.sort(key=lambda c: (c[0], c[1], c[2], c[3]), reverse=True)
        return cands[0][4], cands[0][5]
    for key in ("play_addr_h264", "play_addr_265", "play_addr"):
        urls = [u for u in ((v.get(key) or {}).get("url_list") or [])
                if isinstance(u, str) and u.startswith("http")]
        if urls:
            return urls, key
    return [], ""


def _best_video_url(item: dict) -> tuple[str, str]:
    urls, gear = _best_video_urls(item)
    return (urls[0] if urls else ""), gear


def _video_url(item: dict) -> str:
    return _best_video_url(item)[0]


def fill_existing_videos(cfg: dict, store, rows: list[dict], media_root: Path) -> int:
    """给已入库但没有 mp4 的抖音帖子补视频（crawl 时顺带做）。"""
    if not (cfg.get("target") or {}).get("attach_video"):
        return 0
    n = 0
    for item in rows:
        aid = str(item.get("aweme_id") or "")
        post = store.get_by_source_key(f"dy_{aid}")
        if not post:
            continue
        try:
            paths = json.loads(post.get("local_media") or "[]")
        except Exception:
            paths = []
        if any(str(x).lower().endswith(".mp4") for x in paths):
            continue
        urls, _gear = _best_video_urls(item)
        if not urls:
            continue
        p = media_root / "douyin" / f"{aid}.mp4"
        if p.is_file() or _http_get_any(urls, p, f"https://www.douyin.com/video/{aid}"):
            paths.append(str(p))
            store.set_media(post["id"], paths)
            n += 1
            log.info("[抖音] 补视频 %s (%.1f MB)", aid, p.stat().st_size / 1048576)
    return n


def save_media(cfg: dict, item: dict, media_root: Path) -> list[str]:
    """封面/图文图片必存；视频仅在 target.attach_video 时下载。"""
    aid = str(item.get("aweme_id") or "")
    referer = f"https://www.douyin.com/video/{aid}"
    d = media_root / "douyin"
    saved: list[str] = []

    images = item.get("images") or []
    if images:  # 图文帖
        for i, im in enumerate(images[:9]):
            url = _pick((im or {}).get("url_list"))
            if not url:
                continue
            p = d / f"{aid}_{i}.jpg"
            if p.is_file() or _http_get(url, p, referer):
                saved.append(str(p))
        return saved

    video = item.get("video") or {}
    cover = _pick((video.get("cover") or {}).get("url_list")) or \
        _pick((video.get("origin_cover") or {}).get("url_list"))
    if cover:
        p = d / f"{aid}.jpg"
        if p.is_file() or _http_get(cover, p, referer):
            saved.append(str(p))

    if (cfg.get("target") or {}).get("attach_video"):
        urls, _gear = _best_video_urls(item)
        if urls:
            p = d / f"{aid}.mp4"
            if p.is_file() or _http_get_any(urls, p, referer):
                saved.append(str(p))
    return saved


def fetch_aweme_detail(cfg: dict, aid: str) -> dict | None:
    """单条作品详情：分享页会跳到 douyin.com/video/<id>，拦 aweme/detail 响应。

    主页只加载前 20 条，更早的作品用这个补。
    """
    got: dict = {}
    with sync_playwright() as pw:
        ctx = _launch(pw, cfg)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def on_resp(r):
                if "aweme/detail" not in r.url:
                    return
                try:
                    a = (r.json() or {}).get("aweme_detail")
                except Exception:
                    return
                if a:
                    got.update(a)

            page.on("response", on_resp)
            page.goto(f"https://www.iesdouyin.com/share/video/{aid}/",
                      wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(6000)
        except Exception as e:
            log.warning("抓详情失败 %s: %s", aid, e)
        finally:
            ctx.close()
    return got or None


def redownload(cfg: dict, store, *, name: str | None = None,
               statuses: tuple[str, ...] = ("scheduled", "pending"),
               media_root: Path | None = None) -> list[dict]:
    """把指定作者的视频按最高清晰度重下并替换本地文件（排期时间不动）。

    只有新文件比旧文件大才替换；返回每条的 {id, gear, old_mb, new_mb, replaced}。
    """
    media_root = media_root or Path(cfg["storage"]["media_dir"])
    users = [u for u in (cfg.get("douyin") or {}).get("users") or []
             if u.get("url") and (name is None or u.get("name") == name)]
    out: list[dict] = []
    for u in users:
        log.info("重下视频：%s", u.get("name") or u["url"])
        items = fetch_user_videos(cfg, u["url"], scrolls=6)
        by_id = {str(a.get("aweme_id")): a for a in items}
        guild = f"douyin:{sec_uid_of(u['url'])}"
        marks = ",".join("?" * len(statuses))
        rows = store.conn.execute(
            f"SELECT * FROM posts WHERE source_guild=? AND status IN ({marks}) ORDER BY id",
            (guild, *statuses)).fetchall()
        for p in rows:
            aid = str(p["source_key"])[3:]
            rec = {"id": p["id"], "aweme": aid, "gear": "", "old_mb": 0.0,
                   "new_mb": 0.0, "replaced": False}
            item = by_id.get(aid)
            if not item:
                # 主页只给前 20 条，更早的单条抓详情
                item = fetch_aweme_detail(cfg, aid)
            if not item:
                rec["gear"] = "未找到该作品（可能已删除）"
                out.append(rec)
                continue
            urls, gear = _best_video_urls(item)
            rec["gear"] = gear
            dest = media_root / "douyin" / f"{aid}.mp4"
            if dest.exists():
                rec["old_mb"] = round(dest.stat().st_size / 1048576, 2)
            if not urls:
                rec["gear"] = "无可用地址"
                out.append(rec)
                continue
            tmp = dest.with_name(dest.stem + ".new.mp4")
            if not _http_get_any(urls, tmp, f"https://www.douyin.com/video/{aid}"):
                rec["gear"] += "（下载失败）"
                out.append(rec)
                continue
            new_size = tmp.stat().st_size
            rec["new_mb"] = round(new_size / 1048576, 2)
            old_size = dest.stat().st_size if dest.exists() else 0
            if new_size > old_size:
                tmp.replace(dest)
                try:
                    paths = json.loads(p["local_media"] or "[]")
                except Exception:
                    paths = []
                paths = [x for x in paths if not str(x).lower().endswith(".mp4")]
                paths.append(str(dest.resolve()))
                store.set_media(p["id"], paths)
                rec["replaced"] = True
            else:
                tmp.unlink(missing_ok=True)
            out.append(rec)
            log.info("[重下] #%s %s  %.2fMB -> %.2fMB %s", p["id"], gear,
                     rec["old_mb"], rec["new_mb"], "已替换" if rec["replaced"] else "跳过")
    return out


def to_post(item: dict, user: dict) -> dict:
    """aweme 条目 → posts 行结构（和 QQ parse_feed 对齐）。"""
    aid = str(item.get("aweme_id") or "")
    author = item.get("author") or {}
    stats = item.get("statistics") or {}
    ts = int(item.get("create_time") or 0)
    created = datetime.fromtimestamp(ts, CST) if ts else None
    raw_desc = (item.get("desc") or "").strip()
    desc = clean_desc(raw_desc) or "分享视频"
    topics = re.findall(r"#([^\s#]+)", raw_desc)
    return {
        "source_key": f"dy_{aid}",
        "source_guild": f"douyin:{author.get('sec_uid') or sec_uid_of(user.get('url', ''))}",
        "source_url": f"https://www.douyin.com/video/{aid}",
        "author_id": str(author.get("uid") or author.get("sec_uid") or ""),
        "author": author.get("nickname") or user.get("name") or "抖音作者",
        "section": "抖音",
        "title": desc[:80],
        "text": desc,
        "images": [],
        "videos": [],
        "topics": topics,
        "like_count": int(stats.get("digg_count") or 0),
        "comment_count": int(stats.get("comment_count") or 0),
        "view_count": int(stats.get("play_count") or 0),
        "collect_count": int(stats.get("collect_count") or 0),
        "created_at": created.strftime("%Y-%m-%d %H:%M:%S") if created else "",
        "created_ts": ts,
        "feed_type": "douyin",
        "raw": {"aweme_id": aid, "desc": raw_desc, "create_time": ts,
                "author": author.get("nickname"), "url": user.get("url", "")},
    }


def clean_stored_text(store) -> int:
    """把已入库抖音帖的正文里的话题标签去掉（已发布的历史记录也一起清，仅本地显示）。"""
    n = 0
    rows = store.conn.execute(
        "SELECT id,text,title FROM posts WHERE source_guild LIKE 'douyin:%'").fetchall()
    for r in rows:
        old = (r["text"] or "").strip()
        new = clean_desc(old) or old
        if new != old:
            store.update_fields(r["id"], text=new, title=(clean_desc(r["title"] or old) or new)[:80])
            n += 1
    return n


def crawl(cfg: dict, store, *, since_ts: int = 0, only: list[str] | None = None,
          media_root: Path | None = None,
          include_disabled: bool = False, cancel_event=None) -> list[dict]:
    """采集来源池里的抖音作者。返回每作者的 {name, guild, new, seen, old}。"""
    from . import config as cfgmod
    dcfg = cfg.get("douyin") or {}
    if not dcfg.get("enabled", True):
        return []
    users = [u for u in cfgmod.douyin_sources(cfg, include_disabled=include_disabled)
             if isinstance(u, dict) and u.get("url")]
    if only:
        want = {x.lower() for x in only}
        users = [u for u in users
                 if str(u.get("name") or "").lower() in want
                 or sec_uid_of(u.get("url", "")).lower() in want
                 or "douyin" in want or "抖音" in want]
    if not users:
        return []

    media_root = media_root or Path(cfg["storage"]["media_dir"])
    cleaned = clean_stored_text(store)
    if cleaned:
        log.info("[抖音] 清理了 %s 条旧帖的 #标签", cleaned)
    limit = int(dcfg.get("max_videos_per_user") or 20)
    stats: list[dict] = []
    for u in users:
        if cancel_event is not None and cancel_event.is_set():
            log.info("[抖音] 采集已手动停止")
            break
        st_new = st_seen = st_old = 0
        try:
            rows = fetch_user_videos(cfg, u["url"])
        except Exception as e:
            log.exception("抖音采集失败 %s", u.get("url"))
            stats.append({"name": f"抖音·{u.get('name') or ''}", "guild": "douyin",
                          "new": 0, "seen": 0, "old": 0, "error": str(e)})
            continue
        filled = fill_existing_videos(cfg, store, rows, media_root)
        if filled:
            log.info("[抖音·%s] 给 %s 条旧帖补了视频", u.get("name") or "", filled)

        for item in rows:
            if cancel_event is not None and cancel_event.is_set():
                log.info("[抖音] 采集已手动停止")
                break
            post = to_post(item, u)
            if not post["source_key"] or post["source_key"] == "dy_":
                continue
            if since_ts and post["created_ts"] and post["created_ts"] < since_ts:
                st_old += 1
                continue
            if store.exists(post["source_key"]):
                st_seen += 1
                continue
            if st_new >= limit:
                break
            post["local_media"] = save_media(cfg, item, media_root)
            from .normalize import content_hash
            post["content_hash"] = content_hash(post)
            if store.upsert_post(post):
                st_new += 1
                log.info("[抖音·%s] 新增 %s | %s", u.get("name") or "", post["author"],
                         post["text"][:40].replace("\n", " "))
        stats.append({"name": f"抖音·{u.get('name') or sec_uid_of(u['url'])[:8]}",
                      "guild": "douyin", "new": st_new, "seen": st_seen, "old": st_old})
    return stats
