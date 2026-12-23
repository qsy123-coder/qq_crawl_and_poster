# -*- coding: utf-8 -*-
"""帖子违规检测 / 标记。

- 发布时：PublishFeed 响应 / 页面 toast 含违规提示 -> 立即标记违规。
- 发布后：后台巡检用发帖账号的登录 cookie 调 `GetFeedDetail`（auth,
  uint32_service_type=6），读 `feed_violation_text` / `feed_violation_reason`，
  发现帖子后续被平台屏蔽时回写 posts / expand_jobs.violation。
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("qq_feed.violation")

ROOT = Path(__file__).resolve().parent.parent
LOGS_DIR = ROOT / "logs"

VIOLATION_RE = re.compile(
    r"(帖子违规|内容违规|违规内容|涉嫌违规|违反平台规则|违反社区|违反规范|违反相关|"
    r"不合规|审核不通过|审核未通过|未通过审核|审核失败|审核未过|内容被屏蔽|已被平台屏蔽|"
    r"已被屏蔽|禁止发布|不予发布|禁发|敏感词|敏感内容|含违规|违规信息|违法违规|"
    r"恶意营销|垃圾广告|引流广告|低俗|色情|涉政|封禁|违规|"
    r"内容不符合|不符合规范|不符合社区|违规推广|站外引流|导流|含广告)")

_SQLITE_FEED_META = (
    "feed_poster_id=CASE WHEN feed_poster_id IS NULL OR feed_poster_id='' THEN ? ELSE feed_poster_id END, "
    "feed_create_time=CASE WHEN feed_create_time IS NULL OR feed_create_time='' THEN ? ELSE feed_create_time END, "
    "feed_guild_id=CASE WHEN feed_guild_id IS NULL OR feed_guild_id='' THEN ? ELSE feed_guild_id END, "
    "feed_channel_id=CASE WHEN feed_channel_id IS NULL OR feed_channel_id='' THEN ? ELSE feed_channel_id END"
)

_DETAIL_JS = """async ({url, body}) => {
  const skey = (document.cookie.match(/p_skey=([^;]+)/) || [])[1] || '';
  let bkn = 0;
  if (skey) { let h = 5381; for (let i=0;i<skey.length;i++) h += (h<<5) + skey.charCodeAt(i); bkn = h & 0x7fffffff; }
  const r = await fetch(url + '?bkn=' + bkn, {
    method: 'POST', credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      'Origin': 'https://pd.qq.com',
      'Referer': 'https://pd.qq.com/',
      'x-oidb': '{"uint32_service_type":6}',
      'x-qq-client-appid': '537246381',
    },
    body: JSON.stringify(body),
  });
  return {status: r.status, text: (await r.text()).slice(0, 120000)};
}"""


def is_violation_text(value) -> bool:
    if value is None:
        return False
    s = str(value)
    if not s.strip():
        return False
    return bool(VIOLATION_RE.search(s))


def detail_violation_reason(resp: dict) -> str:
    """从 GetFeedDetail / PublishFeed 响应中提取违规原因（空串=正常）。"""
    if not isinstance(resp, dict):
        return ""
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    feed = data.get("feed") if isinstance(data.get("feed"), dict) else {}
    for v in (
            feed.get("feed_violation_text"),
            data.get("feed_violation_reason"),
            ((feed.get("feed_risk_info") or {}).get("risk_content")
             if isinstance(feed.get("feed_risk_info"), dict) else ""),
    ):
        if v and str(v).strip():
            return str(v).strip()
    vtype = feed.get("feed_violation_type")
    if vtype not in (None, "", 0, "0"):
        return f"平台判定违规（类型 {vtype}）"
    return ""


def response_violation_reason(resp: dict) -> str:
    """PublishFeed 响应里的违规提示；retcode!=0 且文案命中违规词也返回文案。"""
    if not isinstance(resp, dict):
        return ""
    reason = detail_violation_reason(resp)
    if reason:
        return reason
    msg = " ".join(str(x or "") for x in (
        resp.get("message"), resp.get("tipMsg"),
        (resp.get("error") or {}).get("message") if isinstance(resp.get("error"), dict) else "",
    ))
    if is_violation_text(msg):
        return msg.strip()
    return ""


def _auth_cookies(uin: str) -> list[dict]:
    p = ROOT / "data" / "auth" / f"{uin}.json"
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    now = time.time()
    cookies = [c for c in (data.get("cookies") or [])
               if float(c.get("expires") or 0) > now
               and ("qq.com" in str(c.get("domain") or "") or "qq.cn" in str(c.get("domain") or ""))]
    names = {c.get("name") for c in cookies}
    if "p_skey" not in names and "skey" not in names:
        return []
    return cookies


def _log_meta_map() -> dict[str, dict]:
    """从 logs/publish_api_*.json 提取 feed 的 createTime / poster / guild_id / channel_id。"""
    out: dict[str, dict] = {}
    for fp in sorted(glob.glob(str(LOGS_DIR / "publish_api_*.json"))):
        try:
            d = json.loads(Path(fp).read_text(encoding="utf-8"))
            resp = json.loads(d.get("resp") or "{}")
        except Exception:
            continue
        try:
            feed = ((resp.get("data") or {}).get("feed") or {}) if isinstance(resp, dict) else {}
        except Exception:
            feed = {}
        fid = str(feed.get("id") or "")
        if not fid:
            continue
        try:
            req = json.loads(d.get("req") or "{}")
            f = req.get("feed") or {}
            sign = ((f.get("channelInfo") or {}).get("sign") or {})
        except Exception:
            f, sign = {}, {}
        out[fid] = {
            "ct": str(feed.get("createTime") or ""),
            "poster": str((f.get("poster") or {}).get("id") or ""),
            "gid": str(sign.get("guild_id") or ""),
            "cid": str(sign.get("channel_id") or ""),
        }
    return out


def _detail_url() -> str:
    return "/qunng/guild/gotrpc/auth/trpc.qchannel.commreader.ComReader/GetFeedDetail"


def _open_context(cfg: dict, uin: str, cookies: list[dict]):
    from playwright.sync_api import sync_playwright
    from . import browser as browsemod

    try:
        from . import config as cfgmod
        acc = next((a for a in cfgmod.accounts(cfg) if str(a.get("uin")) == str(uin)), None)
    except Exception:
        acc = None
    proxy = str((acc or {}).get("proxy") or "").strip()
    if proxy:
        okp, perr = browsemod.tcp_check_proxy(proxy)
        if not okp:
            raise RuntimeError(f"代理不可用：{perr}")
    bcfg = cfg.get("browser") or {}
    pw = sync_playwright().start()
    try:
        args = ["--disable-blink-features=AutomationControlled", "--mute-audio"]
        pproxy = browsemod.parse_proxy(proxy) if proxy else None
        if pproxy:
            args += ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                     "--webrtc-ip-handling-policy=disable_non_proxied_udp"]
        else:
            args += ["--no-proxy-server", "--disable-quic"]
        kw = dict(channel=bcfg.get("channel") or "chrome", headless=True, args=args)
        if pproxy:
            kw["proxy"] = pproxy
        br = pw.chromium.launch(**kw)
        ctx = br.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                             viewport={"width": 1280, "height": 900})
        ctx.add_cookies(cookies)
        page = ctx.new_page()
        page.goto("https://pd.qq.com/", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(2500)
        return pw, br, ctx, page
    except Exception:
        try:
            pw.stop()
        except Exception:
            pass
        raise


def _close_context(pw, br, ctx) -> None:
    for fn in (lambda: ctx and ctx.close(), lambda: br and br.close(), lambda: pw and pw.stop()):
        try:
            fn()
        except Exception:
            pass


def _due(row, now_ts: float, force_all: bool) -> bool:
    if force_all:
        return True
    if int(row["violation"] or 0) == 1:
        return False
    checked = str(row["violation_checked_at"] or "")
    if not checked:
        return True
    try:
        ct = datetime.strptime(checked, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return True
    try:
        pub = datetime.strptime(str(row["published_at"] or ""), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        pub = 0.0
    age = now_ts - pub
    if age < 2 * 86400:
        return now_ts - ct >= 1800
    if age < 7 * 86400:
        return now_ts - ct >= 7200
    return now_ts - ct >= 12 * 3600


def _update_meta_sql(table: str) -> str:
    return f"UPDATE {table} SET {_SQLITE_FEED_META}, violation_checked_at=? WHERE id=?"


def audit_published(cfg: dict, dbp: str, *, force_all: bool = False,
                    max_rows: int = 400) -> dict:
    """巡检已发布帖子/扩展任务是否被平台标记违规，回写 violation 字段。"""
    from .store import Store, now_str
    from . import expand_store as es

    # 确保两张表都有新列
    st = Store(dbp)
    try:
        st.conn.commit()
    finally:
        st.close()
    es.ensure_schema(dbp)

    meta_map = _log_meta_map()
    now_ts = time.time()
    now_s = now_str()
    items: list[dict] = []
    con = sqlite3_connect(dbp)
    try:
        post_rows = con.execute(
            "SELECT id,target_feed_id,feed_poster_id,target_poster_id,feed_create_time,"
            "feed_guild_id,feed_channel_id,account_uin,published_at,violation,violation_checked_at "
            "FROM posts WHERE status='published' AND target_feed_id IS NOT NULL "
            "AND target_feed_id<>'' ORDER BY published_at DESC LIMIT ?", (int(max_rows),)).fetchall()
        job_rows = con.execute(
            "SELECT id,post_id,guild_number,target_feed_id,feed_poster_id,feed_create_time,"
            "feed_guild_id,feed_channel_id,account_uin,published_at,violation,violation_checked_at "
            "FROM expand_jobs WHERE status='published' AND target_feed_id IS NOT NULL "
            "AND target_feed_id<>'' ORDER BY published_at DESC LIMIT ?", (int(max_rows),)).fetchall()
        poster_map: dict[str, str] = {}
        for sql in (
                "SELECT DISTINCT target_poster_id,account_uin FROM posts "
                "WHERE target_poster_id IS NOT NULL AND target_poster_id<>'' "
                "AND account_uin IS NOT NULL AND account_uin<>''",
                "SELECT DISTINCT feed_poster_id,account_uin FROM posts "
                "WHERE feed_poster_id IS NOT NULL AND feed_poster_id<>'' "
                "AND account_uin IS NOT NULL AND account_uin<>''",
                "SELECT DISTINCT feed_poster_id,account_uin FROM expand_jobs "
                "WHERE feed_poster_id IS NOT NULL AND feed_poster_id<>'' "
                "AND account_uin IS NOT NULL AND account_uin<>''"):
            for pr in con.execute(sql).fetchall():
                poster_map.setdefault(str(pr[0]), str(pr[1]))
    finally:
        con.close()

    default_guild = str((cfg.get("target") or {}).get("guild_number") or "")

    def _add(kind: str, r) -> bool:
        if not _due(r, now_ts, force_all):
            return False
        fid = str(r["target_feed_id"] or "").strip()
        if not fid:
            return False
        m = meta_map.get(fid) or {}
        poster = str(r["feed_poster_id"] or (r["target_poster_id"] if kind == "post" else "")
                     or m.get("poster") or "").strip()
        ct = str(r["feed_create_time"] or m.get("ct") or "").strip()
        gid = str(r["feed_guild_id"] or m.get("gid") or "").strip()
        cid = str(r["feed_channel_id"] or m.get("cid") or "").strip()
        gn = str(r["guild_number"] or "") if kind == "job" else default_guild
        if not (poster and ct and (gid or gn)):
            return False
        uin = str(r["account_uin"] or "").strip() or poster_map.get(poster, "")
        if not uin:
            return False
        items.append({
            "kind": kind, "id": int(r["id"]),
            "post_id": int(r["post_id"]) if kind == "job" else int(r["id"]),
            "feed_id": fid, "uin": uin, "poster": poster, "ct": ct,
            "gid": gid, "cid": cid, "guild_number": gn,
        })
        return True

    for r in post_rows:
        _add("post", r)
    for r in job_rows:
        _add("job", r)

    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it["uin"], []).append(it)

    checked = violated = marked_jobs = marked_posts = skipped = 0
    for uin, group in groups.items():
        cookies = _auth_cookies(uin)
        if not cookies:
            skipped += len(group)
            log.info("[violation] 账号 %s 没有有效登录 cookie，跳过 %s 条巡检",
                     uin, len(group))
            continue
        pw = br = ctx = page = None
        try:
            pw, br, ctx, page = _open_context(cfg, uin, cookies)
        except Exception as e:
            skipped += len(group)
            log.warning("[violation] 账号 %s 打开巡检浏览器失败：%s", uin, e)
            continue
        pending = []
        try:
            for it in group:
                body = {
                    "feedId": it["feed_id"],
                    "userId": it["poster"],
                    "createTime": it["ct"],
                    "from": 2, "detail_type": 1,
                    "channelSign": ({**({"guild_id": it["gid"]} if it["gid"] else {}),
                                     **({"channel_id": it["cid"]} if it["cid"] else {}),
                                     **({"guild_number": it["guild_number"]}
                                        if not it["gid"] and it["guild_number"] else {})}),
                    "extInfo": {"mapInfo": [{"key": "qc-tabid", "value": "ark"},
                                            {"key": "qc-pageid", "value": "pc"}]},
                }
                try:
                    res = page.evaluate(_DETAIL_JS, {"url": _detail_url(), "body": body})
                    resp = json.loads((res or {}).get("text") or "{}")
                except Exception as e:
                    log.debug("[violation] 查询 feed %s 失败：%s", it["feed_id"], e)
                    continue
                checked += 1
                ret = resp.get("retcode")
                reason = response_violation_reason(resp) if ret == 0 else ""
                if ret == 0 and reason:
                    violated += 1
                    pending.append(("violation", it, reason[:500]))
                    log.warning("[violation] 巡检发现违规 %s#%s feed=%s 账号=%s：%s",
                                it["kind"], it["id"], it["feed_id"], uin, reason[:200])
                else:
                    pending.append(("ok", it, ""))
                    if ret not in (0, 10014, 10015):
                        log.debug("[violation] %s#%s retcode=%s %s",
                                  it["kind"], it["id"], ret, resp.get("message"))
        finally:
            _close_context(pw, br, ctx)
            if pending:
                con = sqlite3_connect(dbp)
                try:
                    con.execute("PRAGMA busy_timeout=30000")
                    for upd_kind, it, reason in pending:
                        now_item = now_str()
                        if upd_kind == "violation":
                            if it["kind"] == "post":
                                con.execute(
                                    "UPDATE posts SET violation=1, violation_reason=?, violation_at=?, "
                                    "violation_source='audit', violation_checked_at=?, "
                                    + _SQLITE_FEED_META + " WHERE id=?",
                                    (reason, now_item, now_item,
                                     it["poster"], it["ct"], it["gid"], it["cid"], it["id"]))
                                marked_posts += 1
                            else:
                                con.execute(
                                    "UPDATE expand_jobs SET violation=1, violation_reason=?, violation_at=?, "
                                    "violation_source='audit', violation_checked_at=?, "
                                    + _SQLITE_FEED_META + " WHERE id=?",
                                    (reason, now_item, now_item,
                                     it["poster"], it["ct"], it["gid"], it["cid"], it["id"]))
                                con.execute(
                                    "UPDATE posts SET violation=1, violation_reason=?, violation_at=?, "
                                    "violation_source='expand_audit' WHERE id=? "
                                    "AND (violation IS NULL OR violation=0)",
                                    (reason, now_item, it["post_id"]))
                                marked_jobs += 1
                        else:
                            table = "posts" if it["kind"] == "post" else "expand_jobs"
                            con.execute(_update_meta_sql(table),
                                        (it["poster"], it["ct"], it["gid"], it["cid"],
                                         now_item, it["id"]))
                        con.commit()
                except Exception:
                    log.exception("[violation] 回写违规结果失败")
                    try:
                        con.rollback()
                    except Exception:
                        pass
                finally:
                    con.close()
    out = {"ok": True, "checked": checked, "violated": violated,
           "marked_posts": marked_posts, "marked_jobs": marked_jobs,
           "skipped": skipped, "candidates": len(items)}
    if checked or skipped:
        log.info("[violation] 巡检完成：%s", out)
    return out


def sqlite3_connect(dbp: str):
    import sqlite3
    con = sqlite3.connect(str(dbp), timeout=30)
    con.row_factory = sqlite3.Row
    return con


def set_post_violation(dbp: str, post_id: int, reason: str = "",
                       source: str = "manual", violation: bool = True) -> None:
    from .store import now_str
    con = sqlite3_connect(dbp)
    try:
        if violation:
            con.execute(
                "UPDATE posts SET violation=1, violation_reason=?, violation_at=?, "
                "violation_source=? WHERE id=?",
                (str(reason or "人工标记违规")[:500], now_str(), source, int(post_id)))
        else:
            con.execute(
                "UPDATE posts SET violation=0, violation_reason=NULL, violation_at=NULL, "
                "violation_source=NULL WHERE id=?", (int(post_id),))
        con.commit()
    finally:
        con.close()


def set_job_violation(dbp: str, job_id: int, reason: str = "",
                      source: str = "manual", violation: bool = True,
                      post_id: int | None = None) -> None:
    from .store import now_str
    con = sqlite3_connect(dbp)
    try:
        if violation:
            con.execute(
                "UPDATE expand_jobs SET violation=1, violation_reason=?, violation_at=?, "
                "violation_source=? WHERE id=?",
                (str(reason or "人工标记违规")[:500], now_str(), source, int(job_id)))
            if post_id is not None:
                con.execute(
                    "UPDATE posts SET violation=1, violation_reason=?, violation_at=?, "
                    "violation_source=? WHERE id=? AND (violation IS NULL OR violation=0)",
                    (str(reason or "人工标记违规")[:500], now_str(), source, int(post_id)))
        else:
            con.execute(
                "UPDATE expand_jobs SET violation=0, violation_reason=NULL, violation_at=NULL, "
                "violation_source=NULL WHERE id=?", (int(job_id),))
        con.commit()
    finally:
        con.close()


_STARTED: set[str] = set()


def start(app) -> None:
    dbp = str(Path(app.cfg["storage"]["db"]).resolve())
    if dbp in _STARTED:
        return
    _STARTED.add(dbp)

    def loop():
        time.sleep(20)
        while True:
            try:
                enabled = bool((app.cfg.get("publish") or {}).get("violation_audit_enabled", True))
                if enabled:
                    audit_published(app.cfg, dbp)
            except Exception:
                log.exception("[violation] 巡检线程异常")
            try:
                interval = int((app.cfg.get("publish") or {}).get(
                    "violation_audit_interval_seconds", 600))
            except Exception:
                interval = 600
            time.sleep(max(60, interval))

    threading.Thread(target=loop, name="violation-audit", daemon=True).start()
    log.info("[violation] 违规巡检线程已启动")
