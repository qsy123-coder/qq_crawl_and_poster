# -*- coding: utf-8 -*-
"""来源池：data/sources.json（QQ 频道 + 抖音作者），可增删改启停、按来源拉取。

首次读取时从 config.yaml 的 source.guilds / douyin.users 导入；之后以
sources.json 为准，config.yaml 不再被改写（删除 sources.json 可回退到旧配置）。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

log = logging.getLogger("qq_feed.sources")

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "data" / "sources.json"
FMT = "%Y-%m-%d %H:%M:%S"
_LOCK = threading.RLock()

QQ_NUM_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")
QQ_G_URL_RE = re.compile(r"pd\.qq\.com/g/([A-Za-z0-9_-]{3,40})")
DY_UID_RE = re.compile(r"/user/([A-Za-z0-9_\-]+)")
DY_UID_BARE_RE = re.compile(r"^[A-Za-z0-9_\-]{12,}$")
_GUILD_PATS = [
    r'guild_number\\?"\s*:\s*\\?"([A-Za-z0-9_-]{3,40})',
    r'pd\.qq\.com/g/([A-Za-z0-9_-]{3,40})',
    r'"guildNum\\?"\s*:\s*\\?"([A-Za-z0-9_-]{3,40})',
]


class SourceError(ValueError):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = int(code)


def now_str() -> str:
    return datetime.now().strftime(FMT)


def _clamp_pages(v, default: int = 5) -> int:
    try:
        n = int(v if v not in (None, "") else default)
    except (TypeError, ValueError):
        n = default
    return max(1, min(20, n))


def _seed_from_config(cfg: dict) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    src = cfg.get("source") or {}
    default_pages = _clamp_pages(src.get("max_pages_per_crawl"), 5)
    guilds = [g for g in (src.get("guilds") or []) if isinstance(g, dict)]
    if not guilds and str(src.get("guild_number") or "").strip():
        guilds = [{
            "name": src.get("name") or "默认源",
            "guild_number": src.get("guild_number"),
            "share_url": src.get("share_url"),
            "enabled": True,
        }]
    for g in guilds:
        gn = str(g.get("guild_number") or "").strip()
        if not gn or f"qq_{gn}" in seen:
            continue
        seen.add(f"qq_{gn}")
        out.append({
            "id": f"qq_{gn}",
            "kind": "qq",
            "name": str(g.get("name") or gn),
            "value": gn,
            "url": str(g.get("share_url") or f"https://pd.qq.com/g/{gn}"),
            "enabled": bool(g.get("enabled", True)),
            "max_pages": _clamp_pages(g.get("max_pages"), default_pages),
            "created_at": now_str(),
        })
    for u in ((cfg.get("douyin") or {}).get("users") or []):
        if not isinstance(u, dict):
            continue
        url = str(u.get("url") or "").strip()
        m = DY_UID_RE.search(url)
        sec = m.group(1) if m else ""
        if not sec or f"dy_{sec}" in seen:
            continue
        seen.add(f"dy_{sec}")
        out.append({
            "id": f"dy_{sec}",
            "kind": "douyin",
            "name": str(u.get("name") or sec[:12]),
            "value": f"douyin:{sec}",
            "url": url or f"https://www.douyin.com/user/{sec}",
            "enabled": bool(u.get("enabled", True)),
            "max_pages": _clamp_pages(u.get("max_pages"), default_pages),
            "created_at": now_str(),
        })
    return out


def _read_raw() -> dict | None:
    if not SOURCES_FILE.is_file():
        return None
    try:
        d = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("sources"), list):
            return d
    except Exception:
        log.warning("读取 sources.json 失败", exc_info=True)
    return None


def _write(data: dict) -> None:
    data["updated_at"] = now_str()
    SOURCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SOURCES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(SOURCES_FILE)


def ensure(cfg: dict) -> dict:
    """确保 sources.json 存在；不存在时从 config 导入现有来源。"""
    with _LOCK:
        d = _read_raw()
        if d is not None:
            return d
        d = {"version": 1, "updated_at": now_str(), "sources": _seed_from_config(cfg)}
        try:
            _write(d)
            log.info("已从 config 导入 %s 个来源到 sources.json", len(d["sources"]))
        except Exception:
            log.warning("写入 sources.json 失败，将使用内存来源表", exc_info=True)
        return d


def _data(cfg: dict) -> dict:
    return ensure(cfg)


def list_all(cfg: dict, include_disabled: bool = True) -> list[dict]:
    items = _data(cfg).get("sources") or []
    out = [dict(x) for x in items if isinstance(x, dict) and x.get("id")]
    if not include_disabled:
        out = [x for x in out if x.get("enabled", True)]
    return out


def list_enabled(cfg: dict) -> list[dict]:
    return list_all(cfg, include_disabled=False)


def get(cfg: dict, sid: str) -> dict | None:
    for s in list_all(cfg):
        if s.get("id") == sid:
            return s
    return None


def resolve_qq_url(url: str, timeout_ms: int = 25000) -> dict:
    """用 Playwright 打开 pd.qq.com 分享链接，解析 guild_number 与标题。"""
    from playwright.sync_api import sync_playwright

    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="chrome", headless=True,
                                args=["--disable-blink-features=AutomationControlled",
                                      "--no-proxy-server"])
        try:
            ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                                 user_agent=ua, viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(6000)
            html = page.content().replace("\\u002F", "/").replace("\\/", "/")
            title = (page.title() or "").strip()
            final = page.url or ""
        finally:
            try:
                br.close()
            except Exception:
                pass
    nums: list[str] = []
    for pat in _GUILD_PATS:
        nums += re.findall(pat, html)
    nums += re.findall(r'pd\.qq\.com/g/([A-Za-z0-9_-]{3,40})', final)
    for n in nums:
        if n:
            return {"guild_number": n, "title": title[:40]}
    return {"guild_number": "", "title": title[:40]}


def normalize_source(kind: str, raw: str, name: str = "", max_pages=5,
                     resolve: bool = True) -> dict:
    """把用户输入规范化为来源记录（不含 id 冲突检查）。"""
    kind = str(kind or "").strip().lower()
    if kind in ("qq_channel", "channel", "qq频道", "频道"):
        kind = "qq"
    if kind in ("dy", "抖音", "douyin_user"):
        kind = "douyin"
    if kind not in ("qq", "douyin"):
        raise SourceError("来源类型只支持 QQ频道 / 抖音作者")
    raw = str(raw or "").strip()
    if not raw:
        raise SourceError("请填写链接或频道号")
    pages = _clamp_pages(max_pages, 5)
    if kind == "qq":
        resolved_title = ""
        if re.match(r"^https?://", raw, re.I):
            if "pd.qq.com/g/" in raw:
                m = QQ_G_URL_RE.search(raw)
                if not m:
                    raise SourceError("频道链接格式不对")
                guild = m.group(1)
                share_url = raw
            elif "pd.qq.com" in raw.lower():
                try:
                    r = resolve_qq_url(raw) if resolve else {"guild_number": ""}
                except Exception as e:
                    raise SourceError(f"短链解析失败（{type(e).__name__}），请直接填写频道号")
                if not r.get("guild_number"):
                    raise SourceError("短链解析不到频道号，请直接填写频道号（如 pd12123123）")
                guild = r["guild_number"]
                resolved_title = r.get("title") or ""
                share_url = raw
            else:
                raise SourceError("只支持 pd.qq.com 频道分享链接或频道号")
        else:
            if not QQ_NUM_RE.match(raw):
                raise SourceError("频道号格式不对（字母/数字/_/-，3~40 位）")
            guild = raw
            share_url = f"https://pd.qq.com/g/{raw}"
        return {
            "id": f"qq_{guild}", "kind": "qq",
            "name": str(name or "").strip() or resolved_title or guild,
            "value": guild, "url": share_url,
            "enabled": True, "max_pages": pages, "created_at": now_str(),
        }
    # douyin
    m = DY_UID_RE.search(raw)
    if m:
        sec = m.group(1)
        url = raw if re.match(r"^https?://", raw, re.I) else f"https://www.douyin.com/user/{sec}"
    elif DY_UID_BARE_RE.match(raw) and not re.search(r"[/.\s]", raw):
        sec = raw
        url = f"https://www.douyin.com/user/{sec}"
    else:
        raise SourceError("抖音链接需包含 /user/<sec_uid>，或直接填写 sec_uid")
    return {
        "id": f"dy_{sec}", "kind": "douyin",
        "name": str(name or "").strip() or sec[:12],
        "value": f"douyin:{sec}", "url": url,
        "enabled": True, "max_pages": pages, "created_at": now_str(),
    }


def add_source(cfg: dict, kind: str, raw: str, name: str = "", max_pages=5,
               resolve: bool = True) -> dict:
    rec = normalize_source(kind, raw, name, max_pages, resolve=resolve)
    with _LOCK:
        d = _read_raw() or ensure(cfg)
        items = [x for x in (d.get("sources") or []) if isinstance(x, dict)]
        if any(x.get("id") == rec["id"] or
               (x.get("kind") == rec["kind"] and x.get("value") == rec["value"])
               for x in items):
            raise SourceError("该来源已存在", 409)
        items.append(rec)
        d["sources"] = items
        _write(d)
    return rec


def update_source(cfg: dict, sid: str, **fields) -> dict:
    with _LOCK:
        d = _read_raw() or ensure(cfg)
        items = [x for x in (d.get("sources") or []) if isinstance(x, dict)]
        cur = next((x for x in items if x.get("id") == sid), None)
        if not cur:
            raise SourceError("来源不存在", 404)
        rec = dict(cur)
        if "raw" in fields and str(fields.get("raw") or "").strip():
            norm = normalize_source(rec["kind"], fields["raw"],
                                    str(fields.get("name") or rec.get("name") or ""),
                                    fields.get("max_pages", rec.get("max_pages", 5)),
                                    resolve=fields.get("resolve", True))
            if norm["id"] != sid and any(x.get("id") == norm["id"] for x in items):
                raise SourceError("该来源已存在", 409)
            norm["created_at"] = rec.get("created_at") or norm["created_at"]
            norm["enabled"] = rec.get("enabled", True)
            rec = norm
        elif "name" in fields and str(fields["name"]).strip():
            rec["name"] = str(fields["name"]).strip()
        if "enabled" in fields:
            rec["enabled"] = bool(fields["enabled"])
        if "max_pages" in fields and fields["max_pages"] not in (None, ""):
            rec["max_pages"] = _clamp_pages(fields["max_pages"], rec.get("max_pages", 5))
        items = [rec if x.get("id") == sid else x for x in items]
        d["sources"] = items
        _write(d)
    return rec


def delete_source(cfg: dict, sid: str) -> bool:
    with _LOCK:
        d = _read_raw() or ensure(cfg)
        items = [x for x in (d.get("sources") or []) if isinstance(x, dict)]
        kept = [x for x in items if x.get("id") != sid]
        if len(kept) == len(items):
            return False
        d["sources"] = kept
        _write(d)
    return True


def set_enabled(cfg: dict, sid: str, enabled: bool) -> dict:
    return update_source(cfg, sid, enabled=enabled)


def qq_sources(cfg: dict, include_disabled: bool = False) -> list[dict]:
    out = []
    for s in list_all(cfg, include_disabled=include_disabled):
        if s.get("kind") != "qq":
            continue
        out.append({
            "name": s.get("name") or s.get("value"),
            "guild_number": s.get("value"),
            "share_url": s.get("url") or f"https://pd.qq.com/g/{s.get('value')}",
            "max_pages": _clamp_pages(s.get("max_pages"), 5),
            "enabled": bool(s.get("enabled", True)),
        })
    return out


def douyin_users(cfg: dict, include_disabled: bool = False) -> list[dict]:
    out = []
    for s in list_all(cfg, include_disabled=include_disabled):
        if s.get("kind") != "douyin":
            continue
        value = str(s.get("value") or "")
        sec = value.split(":", 1)[1] if ":" in value else value
        out.append({
            "name": s.get("name") or sec,
            "sec_uid": sec,
            "value": f"douyin:{sec}",
            "url": s.get("url") or f"https://www.douyin.com/user/{sec}",
            "enabled": bool(s.get("enabled", True)),
        })
    return out


def token_of(src: dict) -> str:
    """传给 crawl_once(only=[...]) 的匹配串。"""
    if src.get("kind") == "douyin":
        v = str(src.get("value") or "")
        return v.split(":", 1)[1] if ":" in v else v
    return str(src.get("value") or "")


def record_status(writer, sid: str, status: dict) -> None:
    writer(sid, status)


def run_pull(cfg: dict, db, targets: list[dict], pages, crawl_fn,
             status_writer, cancel_event=None) -> list[dict]:
    """逐个来源拉取；单个失败不影响其他来源，每个来源写状态。"""
    results = []
    for src in targets:
        if cancel_event is not None and cancel_event.is_set():
            log.info("来源拉取已手动停止，剩余来源跳过")
            break
        sid = src.get("id") or src.get("value")
        p = _clamp_pages(pages if pages not in (None, "") else
                         src.get("max_pages", 5), 5)
        t0 = time.time()
        try:
            new, seen, stats = crawl_fn(cfg, db, p, stop_on_known=False,
                                        only=[token_of(src)], include_disabled=True,
                                        cancel_event=cancel_event)
            errs = [f"{s.get('name')}: {s.get('error')}" for s in (stats or [])
                    if s.get("error")]
            lines = []
            for s in (stats or []):
                ln = f"{s.get('name')}: 新增 {s.get('new', 0)}，跳过 {s.get('seen', 0)}"
                if s.get("error"):
                    ln += f"，失败 {s.get('error')}"
                lines.append(ln)
            stopped = cancel_event is not None and cancel_event.is_set()
            status = {
                "last_at": now_str(), "ok": (not errs) and not stopped, "pages": p,
                "new": int(new or 0), "seen": int(seen or 0),
                "duration_s": round(time.time() - t0, 1),
                "error": ("已手动停止" if stopped else "；".join(errs)[:300]),
                "log_tail": (lines + (["已手动停止"] if stopped else []))[-10:],
            }
        except Exception as e:
            status = {
                "last_at": now_str(), "ok": False, "pages": p,
                "new": 0, "seen": 0,
                "duration_s": round(time.time() - t0, 1),
                "error": f"{type(e).__name__}: {e}"[:300],
                "log_tail": [f"{type(e).__name__}: {e}"[:200]],
            }
        try:
            status_writer(sid, status)
        except Exception:
            log.warning("写入来源状态失败 %s", sid, exc_info=True)
        results.append({"id": sid, "name": src.get("name") or sid, **status})
    return results
