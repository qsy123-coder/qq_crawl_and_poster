# -*- coding: utf-8 -*-
"""本地发布管理台：python -m qq_feed.web

- 只监听 127.0.0.1
- 待审核帖子必须人工「通过」才会进入发布队列
- 调度线程每 15s 检查到期队列；发布线程串行执行，每条独立起停浏览器
"""
from __future__ import annotations

import base64
import hashlib
import os
import json
import logging
import queue
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import accounts as accmod
from . import browser as browsemod
from . import config as cfgmod
from .login_session import LoginSession
from . import opday
from . import proxy_pool
from . import ramp
from . import sources as srcmod
from .planner import (Planner, backfill_accounts, catch_up_overdue, now_cst,
                      parse as parse_dt, get_inventory, save_inventory,
                      inventory_summary)
from .publisher import (LoginRequired, PublishError, RiskBlocked, detect_challenge,
                        publish_post, verify_published)
from .store import Store, now_str
from . import merged_web
from . import modupdate_web
from . import x_web
from . import expand as expandmod
from . import expand_web
from tg_feed import web as tgweb
from tg_feed import scheduler as tgsched
from tg_feed import remote_sync as tgremote
from . import violation as violmod
from . import guild_create as guildcreatemod
from . import targets as tmod

log = logging.getLogger("qq_feed.web")

STATIC = Path(__file__).resolve().parent / "static"
CTYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4",
    ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".flv": "video/x-flv", ".mkv": "video/x-matroska",
    ".ico": "image/x-icon",
}
POST_ACTIONS = {"approve", "reject", "publish", "reset", "schedule_at",
                "dryrun", "delete", "mark_deleted", "violation"}

_UIN_RE = re.compile(r"^\d{5,12}$")
OVERDUE_GRACE_SECONDS = 180  # 超过排期时间 3 分钟仍未发布 → 界面标红提醒（上传大图本身要 1 分钟）


def _retry_delay_minutes(pub: dict, attempts: int) -> int:
    """第 attempts 次失败后的重试间隔：优先 retry_delays_minutes 序列，否则固定值。"""
    delays = pub.get("retry_delays_minutes")
    if isinstance(delays, (list, tuple)) and delays:
        try:
            idx = max(0, min(int(attempts) - 1, len(delays) - 1))
            return max(1, int(delays[idx]))
        except (TypeError, ValueError):
            pass
    return max(1, int(pub.get("retry_delay_minutes", 15)))
_AVATAR_URL = "https://q1.qlogo.cn/g?b=sdk&nk={uin}&s=140"
_AVATAR_TTL = 7 * 86400          # 服务端缓存 7 天
_AVATAR_FAIL_COOLDOWN = 600      # 拉取失败后 10 分钟内不重试


def _media_root(cfg: dict) -> Path:
    return Path(cfg["storage"]["media_dir"]).resolve()


def _avatar_dir(cfg: dict) -> Path:
    return Path(cfg["storage"]["db"]).resolve().parent / "avatars"


def _avatar_svg(uin: str) -> bytes:
    """离线/拉取失败时的兜底头像：按 QQ 号取色的剪影。"""
    colors = ["#8b9d77", "#d4a373", "#75a191", "#b08977", "#9c8b6e"]
    h = int(hashlib.md5(uin.encode()).hexdigest()[:8], 16)
    color = colors[h % len(colors)]
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" fill="{color}"/>'
        '<circle cx="50" cy="37" r="17" fill="#faf6f1" opacity=".9"/>'
        '<path d="M18 96c4-21 17-31 32-31s28 10 32 31" fill="#faf6f1" opacity=".9"/>'
        '</svg>'
    )
    return svg.encode()


def media_url(cfg: dict, p: str) -> str:
    try:
        rel = Path(p).resolve().relative_to(_media_root(cfg))
        return "/media/" + str(rel).replace("\\", "/")
    except (ValueError, OSError):
        return ""


def source_pool(cfg: dict, db: Store) -> list[dict]:
    """来源池：QQ频道 / 抖音两类，含配置名和库里出现过的历史来源。"""
    out: list[dict] = []
    seen: set[str] = set()
    for s in cfgmod.sources(cfg):
        out.append({"value": s["guild_number"], "kind": "qq",
                    "kind_label": "QQ频道", "name": s["name"]})
        seen.add(s["guild_number"])
    for u in cfgmod.douyin_sources(cfg):
        out.append({"value": u["value"], "kind": "douyin",
                    "kind_label": "抖音", "name": u["name"]})
        seen.add(u["value"])

    # 配置里被禁用/删除、但库里还有历史帖的来源：给个可读名字
    names: dict[str, str] = {}
    src = cfg.get("source") or {}
    for item in (src.get("guilds") or []):
        if isinstance(item, dict):
            gn = str(item.get("guild_number") or "").strip()
            if gn:
                names[gn] = str(item.get("name") or gn)
    legacy = str(src.get("guild_number") or "").strip()
    if legacy:
        names.setdefault(legacy, str(src.get("name") or "默认源"))
    for u in cfgmod.douyin_sources(cfg, include_disabled=True):
        names[u["value"]] = u["name"]

    extra: list[tuple[int, dict]] = []
    for val, n in db.source_counts().items():
        if not val or val in seen:
            continue
        kind = "douyin" if val.startswith("douyin:") else "qq"
        default = "抖音作者" if kind == "douyin" else val
        extra.append((n, {"value": val, "kind": kind,
                          "kind_label": "抖音" if kind == "douyin" else "QQ频道",
                          "name": names.get(val, default)}))
    extra.sort(key=lambda x: (-x[0], x[1]["value"]))
    out.extend(item for _, item in extra)
    return out


def _row_overdue(row: dict, now_local: datetime | None = None,
                 grace: int = OVERDUE_GRACE_SECONDS) -> bool:
    st = str(row.get("status") or "")
    if st not in ("scheduled", "publishing", "failed"):
        return False
    # 曾经发布失败、正在等待重试的帖子同样提醒
    if st in ("scheduled", "publishing") and int(row.get("attempts") or 0) > 0             and (row.get("last_error") or "").strip():
        return True
    s = str(row.get("scheduled_at") or "")
    if not s:
        return st == "failed"
    try:
        t = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    now = now_local or datetime.now()
    if st == "failed":
        return t <= now - timedelta(seconds=grace)
    return t <= now - timedelta(seconds=grace)


def overdue_posts(db: Store, now_local: datetime | None = None,
                  grace: int = OVERDUE_GRACE_SECONDS, limit: int = 100) -> list[dict]:
    """到排期时间仍未正常发布的帖子（供发布台界面逐条提醒）。"""
    now = now_local or datetime.now()
    cutoff = (now - timedelta(seconds=grace)).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.conn.execute(
        "SELECT id,status,scheduled_at,account_uin,attempts,last_error,text FROM posts "
        "WHERE (status IN ('scheduled','publishing') AND ("
        "         (scheduled_at IS NOT NULL AND scheduled_at<>'' AND scheduled_at<=?) "
        "         OR (attempts>0 AND last_error IS NOT NULL AND last_error<>'')"
        "      )) "
        "   OR (status='failed' AND (scheduled_at IS NULL OR scheduled_at='' "
        "       OR scheduled_at<=?)) "
        "ORDER BY scheduled_at ASC, id ASC LIMIT ?",
        (cutoff, cutoff, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["text"] = (d.get("text") or "")[:40]
        try:
            t = datetime.strptime(str(d.get("scheduled_at") or ""), "%Y-%m-%d %H:%M:%S")
            d["overdue_seconds"] = int((now - t).total_seconds())
        except ValueError:
            d["overdue_seconds"] = 0
        out.append(d)
    return out


def requeue_overdue_posts(db: Store, now_local: datetime | None = None,
                          grace: int = OVERDUE_GRACE_SECONDS) -> dict:
    """把「超时未发」的帖子全部放回共享「已通过」池（status=approved），供重新排期。

    范围与 overdue_posts / _row_overdue 一致：到点未发的 scheduled、等待重试的
    scheduled、以及 failed 帖；正在 publishing 的不动。
    """
    now = now_local or datetime.now()
    now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    cutoff = (now - timedelta(seconds=grace)).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.conn.execute(
        "SELECT id, COALESCE(violation,0) v FROM posts "
        "WHERE status IN ('scheduled','failed') AND ("
        "  (status='scheduled' AND ("
        "     (scheduled_at IS NOT NULL AND scheduled_at<>'' AND scheduled_at<=?) "
        "     OR (attempts>0 AND last_error IS NOT NULL AND last_error<>''))) "
        "  OR (status='failed' AND (scheduled_at IS NULL OR scheduled_at='' "
        "      OR scheduled_at<=?))"
        ")", (cutoff, cutoff)).fetchall()
    ids = [int(r["id"]) for r in rows]
    if ids:
        q = ",".join("?" * len(ids))
        db.conn.execute(
            f"UPDATE posts SET status='approved', scheduled_at=NULL, account_uin=NULL, "
            f"pinned=0, last_error=NULL, attempts=0, "
            f"violation=0, violation_reason=NULL, violation_at=NULL, "
            f"violation_source=NULL, violation_checked_at=NULL, "
            f"reviewed_at=COALESCE(reviewed_at, ?) WHERE id IN ({q})",
            [now_s, *ids])
        db.conn.executemany(
            "INSERT OR IGNORE INTO post_pool(post_id, added_at, added_by) VALUES(?,?,?)",
            [(i, now_s, "requeue_overdue") for i in ids])
        db.conn.executemany(
            "DELETE FROM post_target_results WHERE post_id=?", [(i,) for i in ids])
        db.conn.commit()
    return {"requeued": len(ids),
            "cleared_violation": sum(1 for r in rows if int(r["v"] or 0))}


def post_json(cfg: dict, row: dict, *, full: bool = True) -> dict:
    d = dict(row)
    d["overdue"] = _row_overdue(d)
    for key in ("images_json", "videos_json", "local_media"):
        if isinstance(d.get(key), str):
            try:
                d[key] = json.loads(d[key])
            except Exception:
                d[key] = []
    media = []
    for p in d.get("local_media") or []:
        media.append({"path": p, "url": media_url(cfg, p), "exists": Path(p).is_file()})
    d["media"] = media
    if not full:
        d.pop("raw_json", None)
    d.pop("images_json", None)
    d.pop("videos_json", None)
    d.pop("local_media", None)
    return d


class App:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.q: queue.Queue[int] = queue.Queue()
        self.qids: set[int] = set()
        self.qlock = threading.Lock()
        self.status = "idle"          # idle | publishing | crawling
        self.last_log = ""
        self.last_error = ""
        # 多账号：每号一个 profile + 一把锁 + 一个扫码会话
        self.accounts = {a["uin"]: a for a in cfgmod.accounts(cfg)}
        self.login: dict[str, bool | None] = {uin: None for uin in self.accounts}
        self.crawl_running = False
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self.qr_login: dict[str, LoginSession] = {}
        self._avatar_lock = threading.Lock()
        self._avatar_fail: dict[str, float] = {}
        self._proxy_watch_ts = 0.0
        self._crawl_lock = threading.Lock()
        self._crawl_cancel = threading.Event()
        db = self.db()
        n = db.recover_stale(5)
        if n:
            log.warning("回收僵死发布任务 %s 条", n)
        # 上次进程中断时卡在「删除中」的，放回已发布
        row = db.conn.execute(
            "UPDATE posts SET status='published' WHERE status='deleting'")
        db.conn.commit()
        if row.rowcount:
            log.warning("回收中断的删除任务 %s 条", row.rowcount)
        # 初始化来源池（首次自动从 config 导入到 data/sources.json）
        try:
            srcmod.ensure(self.cfg)
        except Exception:
            log.exception("初始化来源池失败")
        # 初始化爬坡状态并清理过期风控事件
        try:
            ramp.get_state(db, self.cfg)
            db.prune_risk_events(90)
        except Exception:
            log.exception("初始化爬坡状态失败")
        # 开机：把逾期排期压进今天剩余窗口，并把当天补满到每日目标条数。
        # 风控熔断暂停中：冻结排期；所有账号掉线也不动排期。
        pu_until = ramp.pause_until(db)
        if pu_until and time.time() < pu_until:
            self.last_error = ("风控熔断暂停中，恢复时间 "
                               + time.strftime("%m-%d %H:%M", time.localtime(pu_until)))
            self.last_log = self.last_error
            log.warning(self.last_error)
        elif self._all_logged_out(db):
            self.last_error = ("所有频道账号未登录：请在发布台「账号」里扫码；"
                               "排期保持不动，登录后自动补齐")
            self.last_log = self.last_error
            log.warning(self.last_error)
        else:
            late = catch_up_overdue(self.cfg, db)
            packed = Planner(db, self.cfg).reflow()
            if late or packed:
                self.last_log = f"开机补排：重排 {packed} 条，当天目标 " \
                                f"{Planner(db, self.cfg).day_target} 条"
                log.warning("开机补排 %s 条（逾期 %s 条）", packed, late)
        # 启动时把 NapCat 各账号配置的 token 同步成 config.json 的值，避免切号后 403
        try:
            from . import napcat as _napcat
            ch = _napcat.sync_tokens(self.cfg)
            if ch:
                log.info("已同步 OneBot token：%s", ch)
        except Exception:
            log.warning("同步 OneBot token 失败", exc_info=True)

        # 历史 scheduled 没写账号的，按当天余量补上，多账号页面才有归属
        filled = backfill_accounts(self.cfg, db)
        if filled:
            log.info("给 %s 条排期补了发布账号", filled)
        self.paused = db.get_setting("paused", "0") == "1"
        db.close()
        threading.Thread(target=self._scheduler, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._login_guard, daemon=True).start()
        try:
            from . import merged_sched
            merged_sched.start(self)
        except Exception:
            log.exception("合并排期启动失败")
        try:
            expandmod.start(self)
        except Exception:
            log.exception("频道扩展启动失败")
        try:
            violmod.start(self)
        except Exception:
            log.exception("违规巡检启动失败")
        try:
            tgsched.start(self)
        except Exception:
            log.exception("TG 定时发布启动失败")
        try:
            tgremote.start(self)
        except Exception:
            log.exception("TG 远程状态同步启动失败")

    # ---------- 基础 ----------
    def reload_accounts(self) -> None:
        """网页新增/移除账号后热加载，不用重启服务。"""
        accs = cfgmod.accounts(self.cfg)
        self.accounts = {a["uin"]: a for a in accs}
        for uin in self.accounts:
            self.login.setdefault(uin, None)

    # ---------- 新频道 / 新账号自动加入频道（避免暂无发帖权限） ----------
    def join_accounts_to_channel_async(self, guild_number: str, name: str = "",
                                       share_url: str = "", skip_uins=()) -> None:
        threading.Thread(target=self._join_accounts_to_channel,
                         args=(str(guild_number), str(name or ""), str(share_url or ""),
                               tuple(skip_uins or ())), daemon=True).start()

    def _join_accounts_to_channel(self, guild_number: str, name: str,
                                  share_url: str, skip_uins: tuple) -> None:
        try:
            time.sleep(2)
            ch = {"guild_number": guild_number, "name": name or guild_number,
                  "share_url": share_url or f"https://pd.qq.com/g/{guild_number}"}
            for a in cfgmod.accounts(self.cfg):
                if not a.get("enabled") or a["uin"] in skip_uins:
                    continue
                for attempt in (1, 2):
                    try:
                        ok, detail = expandmod.join_channel(self, a, ch)
                    except Exception as e:
                        ok, detail = False, f"{type(e).__name__}: {e}"
                    if ok:
                        log.info("新频道 %s：账号 %s 已加入（%s）", guild_number, a["uin"], detail)
                        break
                    if "被占用" in str(detail) and attempt == 1:
                        time.sleep(15)
                        continue
                    log.warning("新频道 %s：账号 %s 自动加入失败：%s",
                                guild_number, a["uin"], detail)
                    break
        except Exception:
            log.exception("新频道自动加入账号失败：%s", guild_number)

    def join_account_to_targets_async(self, uin: str) -> None:
        threading.Thread(target=self._join_account_to_targets,
                         args=(str(uin),), daemon=True).start()

    def _join_account_to_targets(self, uin: str) -> None:
        try:
            time.sleep(3)
            db = self.db()
            try:
                tgs = tmod.enabled_targets(self.cfg, db)
            finally:
                db.close()
            acc = next((a for a in cfgmod.accounts(self.cfg)
                        if str(a["uin"]) == str(uin)), None)
            if not acc:
                return
            for t in tgs:
                gn = str(t.get("guild_number") or "")
                if not gn:
                    continue
                ch = {"guild_number": gn, "guild_id": t.get("guild_id") or "",
                      "name": t.get("name") or gn,
                      "share_url": t.get("share_url") or f"https://pd.qq.com/g/{gn}"}
                try:
                    ok, detail = expandmod.join_channel(self, acc, ch)
                except Exception as e:
                    ok, detail = False, f"{type(e).__name__}: {e}"
                if ok:
                    log.info("新账号 %s 已加入频道 %s（%s）", uin, gn, detail)
                else:
                    log.warning("新账号 %s 加入频道 %s 失败：%s", uin, gn, detail)
        except Exception:
            log.exception("新账号自动加入发布频道失败：%s", uin)

    def _join_target_with_ctx(self, ctx, tcfg: dict) -> bool:
        """用发布账号当前浏览器上下文打开目标频道并点「加入频道」。"""
        try:
            page = browsemod.first_page(ctx)
            url = tcfg.get("share_url") or f"https://pd.qq.com/g/{tcfg.get('guild_number')}"
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            state: dict = {}
            deadline = time.time() + 15
            while time.time() < deadline:
                page.wait_for_timeout(800)
                state = expandmod._join_page_state(page)
                if state.get("my") or state.get("join_visible"):
                    page.wait_for_timeout(1500)
                    state = expandmod._join_page_state(page)
                    break
            name = str(tcfg.get("name") or state.get("title") or "")
            if expandmod._is_joined_state(state, name):
                return True
            if not expandmod._click_join_button(page):
                return False
            for i in range(10):
                page.wait_for_timeout(800)
                if i == 1:
                    try:
                        expandmod._click_confirm_dialog(page)
                    except Exception:
                        pass
                st = expandmod._join_page_state(page)
                if expandmod._is_joined_state(st, str(tcfg.get("name") or st.get("title") or "")):
                    return True
                if not st.get("join_visible") and i >= 2:
                    return True
            return False
        except Exception as e:
            log.warning("当前浏览器加入目标 %s 失败：%s", tcfg.get("guild_number"), e)
            return False

    def lock_for(self, uin: str) -> threading.Lock:
        """按 profile 目录取锁：同一账号的发布/扫码串行，不同账号互不影响。"""
        a = self.accounts.get(uin)
        key = a["profile_dir"] if a else uin
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def db(self) -> Store:
        """每个线程/请求独立连接（sqlite3 默认不允许跨线程）。"""
        return Store(self.cfg["storage"]["db"])

    def enqueue(self, post_id: int, kind: str = "publish") -> bool:
        """kind: publish | dryrun | delete"""
        with self.qlock:
            if post_id in self.qids:
                return False
            self.qids.add(post_id)
        self.q.put((kind, post_id))
        return True

    # ---------- 发布线程 ----------
    def _worker(self) -> None:
        while True:
            kind, pid = self.q.get()
            # 每个任务独立线程：即使某个任务把线程里的 Playwright event loop
            # 弄坏了（launch 失败残留等），也不会影响后续任务。
            t = threading.Thread(target=self._run_job, args=(kind, pid), daemon=True)
            try:
                t.start()
                t.join()
            finally:
                with self.qlock:
                    self.qids.discard(pid)

    def _ordered_cands(self, db, prefer: str) -> list[dict]:
        """发布候选账号：指定账号优先，失败的号（未登录）排到最后。

        旧逻辑在指定账号「额度/间隔可用但没登录」时直接改期重试，不会换号，
        导致钉在该号上的帖子一直漏发。这里把其余可用账号接在后面兜底。
        """
        first = accmod.rank(self.cfg, db, prefer or None)
        strict = bool(self.cfg["publish"].get("strict_account", False))
        cands = list(first)
        if not strict:
            seen = {a["uin"] for a in cands}
            cands += [a for a in accmod.rank(self.cfg, db, None)
                      if a["uin"] not in seen]
        bad = {u for u in self.accounts
               if self.login.get(u) is False
               or db.get_setting(f"login_{u}", "") == "0"}
        if bad:
            cands.sort(key=lambda a: 1 if a["uin"] in bad else 0)
        return cands

    def _known_out(self, db, uin: str) -> bool:
        if self.login.get(uin) is True:
            return False
        if self.login.get(uin) is False:
            return True
        return db.get_setting(f"login_{uin}", "") == "0"

    def _all_logged_out(self, db) -> bool:
        """所有启用账号都确认掉线：暂停推进，排期保持原样，登录后自动补齐。"""
        accs = [a for a in self.accounts.values() if a.get("enabled")]
        return bool(accs) and all(self._known_out(db, a["uin"]) for a in accs)

    def _set_proxy_status(self, db, uin: str, ok: bool, err: str = "",
                          ip: str = "") -> None:
        try:
            raw = db.get_setting("publish_proxy_status", "{}") or "{}"
            d = json.loads(raw)
            if not isinstance(d, dict):
                d = {}
            prev = d.get(uin) or {}
            d[uin] = {
                "ok": bool(ok), "error": str(err or "")[:160],
                "ip": ip or prev.get("ip", ""),
                "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            db.set_setting("publish_proxy_status", json.dumps(d, ensure_ascii=False))
        except Exception:
            pass

    def _heal_proxy(self, db, uin: str, acc: dict) -> tuple[bool, str]:
        """账号代理监听不可用时自动重连（启动 Clash / 热重载配置）。"""
        proxy = (acc.get("proxy") or "").strip()
        if not proxy:
            return True, ""
        okp, perr = browsemod.tcp_check_proxy(proxy)
        if okp:
            return True, ""
        ok2, note = proxy_pool.ensure(proxy, self.cfg)
        if ok2:
            self._set_proxy_status(db, uin, True)
            log.warning("账号 %s 代理已自动重连（%s）", uin, note)
            return True, note
        self._set_proxy_status(db, uin, False, f"{perr}；{note}")
        return False, f"{perr}；{note}"

    def _proxy_watchdog(self, db) -> None:
        """每 60 秒巡检各账号代理监听，挂了自动重连。"""
        now = time.time()
        if now - getattr(self, "_proxy_watch_ts", 0.0) < 60:
            return
        self._proxy_watch_ts = now
        for acc in list(self.accounts.values()):
            if not acc.get("enabled") or not (acc.get("proxy") or "").strip():
                continue
            proxy = acc["proxy"].strip()
            if browsemod.tcp_check_proxy(proxy, timeout=1.5)[0]:
                continue
            ok2, note = proxy_pool.ensure(proxy, self.cfg)
            self._set_proxy_status(db, acc["uin"], ok2, "" if ok2 else note)
            if ok2:
                log.warning("代理巡检：账号 %s 已自动恢复（%s）", acc["uin"], note)
                self.last_log = f"代理自愈：{acc['name']}（{note}）"
            else:
                log.warning("代理巡检：账号 %s 仍不可用（%s）", acc["uin"], note)

    def _all_at_cap(self, db) -> bool:
        """所有启用账号都发满了今天的档位额度 = 今天已经排满，帖子该滚到明天。"""
        accs = [a for a in self.accounts.values() if a.get("enabled")]
        if not accs:
            return True
        win = opday.win_strings(self.cfg)
        today = opday.op_day_str(now_cst(), *win)
        quota = accmod.day_quotas(self.cfg, db, today)
        return all(db.count_today(today, a["uin"], window=win) >= int(quota.get(a["uin"], 0))
                   for a in accs)

    def _fail_or_retry(self, db, pid: int, detail: str, account: str = "") -> str:
        """发布失败：记风控事件 + 按 retry_max 重试；彻底失败时从后续队列补位。"""
        pub = self.cfg["publish"]
        retry_max = max(1, int(pub.get("retry_max", 3)))
        risk_note = ""
        try:
            kind = ramp.classify_failure(detail)
            rr = ramp.record_risk(db, self.cfg, kind, account or "", str(detail)[:300])
            if rr.get("triggered"):
                hours = ramp.ramp_cfg(self.cfg)["pause_hours"]
                risk_note = (f"；风控熔断（{kind}）：回退到 {rr.get('to')} 条/日，"
                             f"暂停 {hours}h")
                log.warning("#%s %s", pid, risk_note.strip("；"))
        except Exception:
            log.exception("记录风控事件失败")
        row = db.get(pid) or {}
        attempts = int(row.get("attempts") or 0) + 1
        delay = _retry_delay_minutes(pub, attempts)
        if attempts < retry_max:
            when = (now_cst() + timedelta(minutes=delay)).strftime("%Y-%m-%d %H:%M:%S")
            db.set_scheduled(pid, when)
            db.set_attempts(pid, attempts)
            db.set_error(pid, f"发布失败，{delay} 分钟后重试({attempts}/{retry_max})：{detail}")
            return f"#{pid} 发布失败，{delay} 分钟后重试（{attempts}/{retry_max}）{risk_note}"
        db.mark_failed(pid, detail, retry=False)
        db.set_attempts(pid, attempts)
        if not self._all_logged_out(db):
            try:
                # 永久失败会空出一个位置：从后面几天拉一条补进今天
                Planner(db, self.cfg).reflow()
            except Exception:
                log.warning("失败补位重排失败", exc_info=True)
        return f"#{pid} 发布失败（{attempts}/{retry_max} 次），已从队列补位{risk_note}"

    def _run_job(self, kind: str, pid: int) -> None:
        try:
            if kind == "delete":
                self._do_delete(pid)
            else:
                self._do_publish(pid, dry=(kind == "dryrun"))
        except Exception as e:  # 兜底，绝不让线程退出
            log.exception("发布线程异常")
            self.last_error = str(e)
            self.status = "idle"

    def _publish_targets(self, db, ctx, post: dict, uin: str, meta: dict) -> tuple[bool, str]:
        """按帖子目标快照依次发到所有频道（主频道 + 启用中的新建频道）。

        - 已 published / skipped 的目标跳过（重试不重复发）；
        - 单个目标失败继续发其它目标；全部目标完成才算成功；
        - 内容违规时立即停止并把剩余目标标 skipped；
        - 成功时把主频道回执写进 meta，外层沿用 db.mark_published 兼容旧字段。
        """
        pid = int(post["id"])
        rows = tmod.ensure_targets_for_publish(self.cfg, db, pid)
        if not rows:
            return False, "没有可用的发布目标"
        errors: list[str] = []
        executed = 0
        for idx, row in enumerate(rows):
            gn = str(row.get("guild_number") or "")
            st = str(row.get("status") or "pending")
            if st in ("published", "skipped"):
                continue
            if not tmod.row_target_enabled(db, row):
                tmod.update_post_target(db, pid, gn, status="skipped",
                                        last_error="目标已停用", updated_at=tmod.now_str())
                continue
            tcfg = tmod.resolve_target_cfg(self.cfg, db, row)
            tname = str(row.get("name") or gn)
            if not tcfg.get("guild_number") or not tcfg.get("share_url"):
                tmod.update_post_target(
                    db, pid, gn, status="failed", account_uin=uin,
                    attempts=int(row.get("attempts") or 0) + 1,
                    last_error="缺少目标 share_url/guild_number",
                    updated_at=tmod.now_str())
                errors.append(f"{tname}: 缺少目标配置")
                continue
            if executed > 0:
                # 同帖多频道之间短暂停顿，降低接口频控；不要求 90 分钟
                try:
                    time.sleep(5 + ((pid + executed) % 11))
                except Exception:
                    pass
            executed += 1
            tmeta: dict = {}
            joined_try = False
            while True:
                tmeta.clear()
                ok, detail = publish_post(ctx, self.cfg, post, dry_run=False,
                                          meta=tmeta, target=tcfg)
                if ok or joined_try or not (
                        "no-permission" in str(detail)
                        or "暂无发帖权限" in str(detail)):
                    break
                joined_try = True
                log.info("目标 %s 提示暂无发帖权限，账号 %s 尝试加入频道后重试",
                         tname, uin)
                if not self._join_target_with_ctx(ctx, tcfg):
                    break
            if not ok and ("no-request" in detail or "no-confirmation" in detail):
                try:
                    vok, vid = verify_published(self.cfg, post.get("text") or "",
                                               tries=1, delay=0, target=tcfg)
                except Exception:
                    vok, vid = False, ""
                if vok:
                    ok, detail = True, f"verified id={vid}"
            if ok:
                fid = detail.split("id=")[-1].strip() if "id=" in detail else ""
                if not fid and "verified" not in detail:
                    try:
                        vok, vid = verify_published(self.cfg, post.get("text") or "",
                                                   tries=2, delay=10, target=tcfg)
                    except Exception:
                        vok, vid = False, ""
                    fid = vid if vok else ""
                poster = tmeta.get("poster_id") or tmeta.get("feed_poster_id") or ""
                tmod.update_post_target(
                    db, pid, gn, status="published", account_uin=uin,
                    target_feed_id=fid, target_poster_id=poster,
                    feed_create_time=str(tmeta.get("feed_create_time") or ""),
                    feed_poster_id=str(tmeta.get("feed_poster_id") or poster),
                    feed_guild_id=str(tmeta.get("feed_guild_id") or ""),
                    feed_channel_id=str(tmeta.get("feed_channel_id") or ""),
                    last_error="", published_at=tmod.now_str(),
                    updated_at=tmod.now_str())
                continue
            # 失败
            tmod.update_post_target(
                db, pid, gn, status="failed", account_uin=uin,
                attempts=int(row.get("attempts") or 0) + 1,
                last_error=str(detail)[:500], updated_at=tmod.now_str())
            if violmod.is_violation_text(detail):
                for r2 in rows[idx + 1:]:
                    if r2.get("status") in ("pending", "failed"):
                        tmod.update_post_target(db, pid, r2["guild_number"],
                                                status="skipped",
                                                last_error="内容违规终止",
                                                updated_at=tmod.now_str())
                return False, f"[{tname}] {detail}"
            errors.append(f"{tname}: {str(detail)[:160]}")

        rows2 = tmod.get_post_target_rows(db, pid)
        remaining = [r for r in rows2 if r.get("status") in ("pending", "failed", "publishing")]
        if errors or remaining:
            if not errors:
                errors = [f"{r.get('name') or r.get('guild_number')}: 状态 {r.get('status')}"
                          for r in remaining]
            return False, "多目标发布未完成：" + "；".join(errors[:4])
        main_row = next((r for r in rows2
                         if int(r.get("is_main") or 0) and r.get("status") == "published"), None)
        if main_row:
            meta["poster_id"] = main_row.get("target_poster_id") or ""
            meta["feed_poster_id"] = (main_row.get("feed_poster_id")
                                      or main_row.get("target_poster_id") or "")
            meta["feed_create_time"] = main_row.get("feed_create_time") or ""
            meta["feed_guild_id"] = main_row.get("feed_guild_id") or ""
            meta["feed_channel_id"] = main_row.get("feed_channel_id") or ""
            fid = main_row.get("target_feed_id") or ""
        else:
            fid = ""
        n_extra = sum(1 for r in rows2
                      if not int(r.get("is_main") or 0) and r.get("status") == "published")
        extra = f"（含 {n_extra} 个新建频道）" if n_extra else ""
        return True, (f"id={fid}" if fid else f"发布成功{extra}")

    def _do_publish(self, pid: int, dry: bool = False) -> None:
        db = self.db()
        try:
            post = db.get(pid)
            if not post:
                return
            # 所有排期帖都走多目标发布：每个启用频道都要发（历史无快照帖发布时补齐）
            use_fanout = not dry
            cands = self._ordered_cands(db, post.get("account_uin") or "")
            if cands and post.get("account_uin") \
                    and cands[0]["uin"] != post.get("account_uin") \
                    and not self.cfg["publish"].get("strict_account", False):
                # 排期时分配的号临时不可用（额度满/间隔没到/没登录）：换可用号，
                # 避免这一条一直往后顺延。strict_account=true 时保持严格绑定。
                self.last_log = f"#{pid} 指定账号暂不可用，改用 {cands[0]['name']}"
                log.info("#%s 指定账号 %s 不可用，回退到 %s",
                         pid, post.get("account_uin"), cands[0]["uin"])
            if not cands:
                wait_m = max(1, int(self.cfg["publish"].get("no_account_retry_minutes", 3)))
                now_dt = now_cst()
                when_dt = now_dt + timedelta(minutes=wait_m)
                nt = accmod.next_available(self.cfg, db)
                if nt is not None and nt > now_dt:
                    when_dt = max(when_dt, nt + timedelta(seconds=2))
                when = when_dt.strftime("%Y-%m-%d %H:%M:%S")
                if not dry:
                    if self._all_at_cap(db):
                        # 今天已经发满：重排到明天，不占用今天的重试次数
                        db.set_scheduled(pid, (now_dt + timedelta(minutes=1))
                                         .strftime("%Y-%m-%d %H:%M:%S"))
                        Planner(db, self.cfg).reflow()
                        when = db.get(pid)["scheduled_at"] or when
                    else:
                        db.set_scheduled(pid, when)
                self.last_log = f"#{pid} 账号今日额度/间隔都不可用，改期到 {when}"
                self.last_error = "没有可用账号（额度用完或间隔未到）"
                return

            self.status = "publishing"
            self.last_error = ""
            reasons: list[str] = []

            for acc in cands:
                uin = acc["uin"]
                lock = self.lock_for(uin)
                if not lock.acquire(timeout=0.5):
                    reasons.append(f"{acc['name']} 浏览器忙")
                    continue
                pw = ctx = None
                try:
                    proxy = (acc.get("proxy") or "").strip()
                    if proxy:
                        okp, perr = self._heal_proxy(db, uin, acc)
                        if not okp:
                            reasons.append(f"{acc['name']} 代理不可用")
                            log.warning("账号 %s 代理不可用：%s", uin, perr)
                            continue
                        self._set_proxy_status(db, uin, True)
                    headless_pub = bool((self.cfg.get("browser") or {}).get(
                        "headless_publish", False))
                    try:
                        pw, ctx = browsemod.launch(
                            self.cfg, headless=headless_pub, offscreen=not headless_pub,
                            profile_dir=acc["profile_dir"], uin=uin, proxy=proxy)
                    except Exception as e:
                        log.warning("账号 %s 浏览器启动失败: %s", uin, e)
                        reasons.append(f"{acc['name']} 浏览器启动失败")
                        continue

                    page = browsemod.first_page(ctx)
                    try:
                        page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
                    except Exception as e:
                        log.warning("账号 %s 打开首页失败: %s", uin, e)
                        reasons.append(f"{acc['name']} 打开首页失败")
                        continue
                    page.wait_for_timeout(2500)
                    st = browsemod.wait_session(ctx, page, timeout=15)
                    if st == "out":
                        self.login[uin] = False
                        try:
                            db.set_setting(f"login_{uin}", "0")
                        except Exception:
                            pass
                        try:
                            rr = ramp.record_risk(db, self.cfg, "login_out", uin,
                                                  f"账号 {uin} 未登录/掉线")
                            if rr.get("triggered"):
                                self.last_log = (f"风控熔断：账号 {uin} 掉登录，回退到 "
                                                 f"{rr.get('to')} 条/日并暂停")
                                self.last_error = self.last_log
                        except Exception:
                            log.exception("记录掉登录风控事件失败")
                        reasons.append(f"账号 {uin} 未登录")
                        continue
                    if st == "unknown":
                        ch = detect_challenge(page)
                        if ch:
                            try:
                                rr = ramp.record_risk(db, self.cfg, "captcha", uin,
                                                      f"校验页：{ch}")
                                if rr.get("triggered"):
                                    self.last_log = (f"风控熔断：{ch}，回退到 "
                                                     f"{rr.get('to')} 条/日并暂停")
                                    self.last_error = self.last_log
                            except Exception:
                                log.exception("记录验证码风控事件失败")
                            reasons.append(f"账号 {uin} 触发验证码（{ch}）")
                        else:
                            # 网络没起来 / 校验页没过：不判掉线、不写 login_0
                            reasons.append(f"账号 {uin} 页面未就绪（网络/校验页）")
                        continue
                    self.login[uin] = True
                    try:
                        db.set_setting(f"login_{uin}", "1")
                    except Exception:
                        pass
                    browsemod.save_auth(ctx, uin)

                    if not dry:
                        db.set_publishing(pid)
                    self.last_log = f"#{pid} {'演练' if dry else '开始发布'}（账号 {acc['name']}）"

                    meta: dict = {}
                    if dry:
                        ok, detail = publish_post(ctx, self.cfg, post, dry_run=True, meta=meta)
                    elif use_fanout:
                        ok, detail = self._publish_targets(db, ctx, post, uin, meta)
                    else:
                        ok, detail = publish_post(ctx, self.cfg, post, dry_run=False,
                                                  meta=meta)
                    if dry:
                        self.last_log = f"#{pid} 演练完成（账号 {acc['name']}）：{detail}"
                    elif ok:
                        fid = detail.split("id=")[-1].strip() if "id=" in detail else ""
                        if not fid:
                            vok, vid = verify_published(self.cfg, post.get("text") or "",
                                                        tries=2, delay=10)
                            fid = vid if vok else ""
                        poster = meta.get("poster_id") or meta.get("feed_poster_id") or ""
                        if poster:
                            db.set_setting("target_poster_id", poster)
                        db.mark_published(
                            pid, fid, poster, uin,
                            feed_create_time=str(meta.get("feed_create_time") or ""),
                            feed_poster_id=str(meta.get("feed_poster_id") or poster),
                            feed_guild_id=str(meta.get("feed_guild_id") or ""),
                            feed_channel_id=str(meta.get("feed_channel_id") or ""))
                        browsemod.save_auth(ctx, uin)   # 发布后 cookie 可能已续期，存最新
                        self.last_log = f"#{pid} 发布成功 {fid}（账号 {acc['name']}）".strip()
                    else:
                        self.last_error = detail
                        if not dry:
                            if violmod.is_violation_text(detail):
                                db.mark_failed_violation(pid, detail, source="publish")
                                try:
                                    Planner(db, self.cfg).reflow()
                                except Exception:
                                    log.warning("违规失败后补位重排失败", exc_info=True)
                                self.last_log = f"#{pid} 内容违规，发布失败（不重试）：{detail[:160]}"
                                log.warning(self.last_log)
                                return
                            # 点击后没拿到回执时，先在频道侧核对是不是其实已发出，
                            # 避免“已发出却判失败→重试→重复发帖”。
                            if not use_fanout and ("no-request" in detail or "no-confirmation" in detail):
                                try:
                                    vok, vid = verify_published(
                                        self.cfg, post.get("text") or "",
                                        tries=1, delay=0)
                                except Exception:
                                    vok, vid = False, ""
                                if vok:
                                    poster = meta.get("poster_id") or ""
                                    db.mark_published(pid, vid, poster, uin)
                                    browsemod.save_auth(ctx, uin)
                                    self.last_error = ""
                                    self.last_log = (f"#{pid} 发布成功（核对到 {vid}）"
                                                     f"（账号 {acc['name']}）")
                                    return
                            self.last_log = self._fail_or_retry(db, pid, detail, uin)
                        else:
                            self.last_log = f"#{pid} 演练失败（账号 {acc['name']}）"
                    return
                except LoginRequired as e:
                    self.login[uin] = False
                    reasons.append(f"账号 {uin}：{e}")
                    continue
                except Exception as e:
                    log.exception("发布 #%s 失败（账号 %s）", pid, uin)
                    self.last_error = str(e)
                    if not dry:
                        err_text = f"{type(e).__name__}: {e}"
                        if violmod.is_violation_text(err_text):
                            db.mark_failed_violation(pid, err_text, source="publish")
                            try:
                                Planner(db, self.cfg).reflow()
                            except Exception:
                                log.warning("违规失败后补位重排失败", exc_info=True)
                            self.last_log = f"#{pid} 内容违规，发布失败（不重试）：{err_text[:160]}"
                            log.warning(self.last_log)
                            return
                        self.last_log = self._fail_or_retry(db, pid, err_text, uin)
                    else:
                        self.last_log = f"#{pid} 发布失败（账号 {acc['name']}）"
                    return
                finally:
                    if pw is not None:
                        browsemod.close(pw, ctx)
                    lock.release()

            summary = "；".join(reasons) or "没有可用账号"
            if not dry:
                login_only = bool(reasons) and all(
                    ("未登录" in r or "未就绪" in r) for r in reasons)
                proxy_only = bool(reasons) and all(
                    ("代理不可用" in r) for r in reasons)
                attempts = int(post.get("attempts") or 0) + 1
                if proxy_only:
                    # 代理掉线：自动重连已尝试过；3 分钟后重试，不扣失败次数
                    when = (now_cst() + timedelta(minutes=3)).strftime(
                        "%Y-%m-%d %H:%M:%S")
                    db.set_scheduled(pid, when)
                    db.set_error(pid, f"代理不可用，3 分钟后自动重试：{summary}")
                    self.last_log = f"#{pid} 代理不可用，3 分钟后自动重试"
                elif login_only:
                    # 纯粹是账号掉线：不算失败次数、不判死，5 分钟后重试；
                    # 登录恢复后调度器会压缩重排，把今天的空位补满。
                    when = (now_cst() + timedelta(minutes=5)).strftime(
                        "%Y-%m-%d %H:%M:%S")
                    db.set_scheduled(pid, when)
                    db.set_error(pid, f"账号未登录，登录后自动补发：{summary}")
                    self.last_log = f"#{pid} 账号未登录，等待扫码后补发"
                elif self._all_at_cap(db):
                    # 今天发满：滚到明天，不判死
                    db.set_scheduled(pid, (now_cst() + timedelta(minutes=1))
                                     .strftime("%Y-%m-%d %H:%M:%S"))
                    Planner(db, self.cfg).reflow()
                    self.last_log = f"#{pid} 今日已排满，改期到 " \
                                    f"{db.get(pid)['scheduled_at']}"
                elif attempts >= 6:
                    db.mark_failed(pid, summary, retry=False)
                    self.last_log = f"#{pid} 发布失败：{summary}"
                else:
                    # 浏览器/网络等可恢复问题：不判死，按重试序列快速重试
                    delay = _retry_delay_minutes(self.cfg["publish"], attempts)
                    when = (now_cst() + timedelta(minutes=delay)).strftime("%Y-%m-%d %H:%M:%S")
                    db.set_scheduled(pid, when)
                    db.set_attempts(pid, attempts)
                    db.set_error(pid, f"发布未执行，{delay} 分钟后重试：{summary}")
                    self.last_log = f"#{pid} 无可用账号，已改期到 {when}"
            else:
                self.last_log = f"#{pid} 演练失败：{summary}"
            self.last_error = summary
        finally:
            self.status = "idle"
            db.close()

    def _do_delete(self, pid: int) -> None:
        db = self.db()
        try:
            post = db.get(pid)
            if not post:
                return
            uin = post.get("account_uin") or ""
            acc = self.accounts.get(uin) or next(
                (a for a in self.accounts.values() if a["enabled"]), None)
            if not acc:
                db.set_status(pid, "published")
                db.set_error(pid, "删除失败：没有可用账号")
                self.last_log = f"#{pid} 删除失败：没有可用账号"
                return
            lock = self.lock_for(acc["uin"])
            if not lock.acquire(timeout=1.0):
                db.set_status(pid, "published")
                db.set_error(pid, f"删除失败：账号 {acc['uin']} 浏览器被占用，稍后重试")
                self.last_log = f"#{pid} 删除跳过：账号 {acc['uin']} 浏览器忙"
                return
            try:
                self.status = "publishing"
                self.last_log = f"#{pid} 删除中（账号 {acc['name']}）"
                self.last_error = ""
                feed_id = post.get("target_feed_id") or ""
                author_id = (post.get("target_poster_id")
                             or db.get_setting("target_poster_id", "") or "")
                if feed_id and not author_id:
                    try:
                        from .deleter import resolve_poster_id
                        author_id = resolve_poster_id(self.cfg, feed_id) or ""
                    except Exception as e:
                        log.warning("解析 poster id 失败: %s", e)

                pw = ctx = None
                try:
                    proxy = (acc.get("proxy") or "").strip()
                    if proxy:
                        okp, perr = self._heal_proxy(db, acc["uin"], acc)
                        if not okp:
                            raise PublishError(f"代理不可用：{perr}")
                    hp = bool((self.cfg.get("browser") or {}).get("headless_publish", False))
                    pw, ctx = browsemod.launch(
                        self.cfg, headless=hp, offscreen=not hp,
                        profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=proxy)
                    page = browsemod.first_page(ctx)
                    page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(2000)
                    st = browsemod.wait_session(ctx, page, timeout=15)
                    if st == "out":
                        self.login[acc["uin"]] = False
                        raise LoginRequired(f"账号 {acc['uin']} 未登录：先扫码登录")
                    if st == "unknown":
                        raise PublishError("页面未就绪（网络/校验页），稍后重试删除")
                    self.login[acc["uin"]] = True
                    browsemod.save_auth(ctx, acc["uin"])

                    from .deleter import delete_feed
                    ok, detail = delete_feed(ctx, self.cfg, feed_id, author_id)
                    if ok:
                        db.mark_deleted(pid)
                        self.last_log = f"#{pid} 已删除 {feed_id}（账号 {acc['name']}）"
                    else:
                        db.set_status(pid, "published")
                        db.set_error(pid, f"删除失败：{detail}")
                        self.last_error = detail
                        self.last_log = f"#{pid} 删除失败"
                except (LoginRequired, PublishError) as e:
                    db.set_status(pid, "published")
                    db.set_error(pid, f"删除失败：{e}")
                    self.last_error = str(e)
                    self.last_log = f"#{pid} 删除失败"
                except Exception as e:
                    log.exception("删除 #%s 失败", pid)
                    db.set_status(pid, "published")
                    db.set_error(pid, f"删除异常：{type(e).__name__}: {e}")
                    self.last_error = str(e)
                    self.last_log = f"#{pid} 删除失败"
                finally:
                    if pw is not None:
                        browsemod.close(pw, ctx)
            finally:
                lock.release()
        finally:
            self.status = "idle"
            db.close()

    # ---------- 调度线程 ----------
    def _scheduler(self) -> None:
        while True:
            time.sleep(15)
            try:
                db = self.db()
                try:
                    win = opday.win_strings(self.cfg)
                    pu = ramp.pause_until(db)
                    if pu and time.time() < pu:
                        msg = ("风控熔断暂停中，恢复时间 "
                               + time.strftime("%m-%d %H:%M", time.localtime(pu)))
                        if self.last_error != msg:
                            self.last_error = msg
                            self.last_log = msg
                            log.warning(msg)
                        continue
                    self._proxy_watchdog(db)
                    adv = ramp.tick_advance(db, self.cfg)
                    if adv.get("advanced"):
                        try:
                            Planner(db, self.cfg).reflow()
                        except Exception:
                            log.warning("晋级后重排失败", exc_info=True)
                        self.last_log = (f"发帖爬坡晋级：{adv.get('from')} → "
                                         f"{adv.get('to')} 条/日")
                        log.warning(self.last_log)
                    if self._all_logged_out(db):
                        self._was_all_out = True
                        msg = ("所有频道账号未登录：请在发布台「账号」里扫码；"
                               "排期保持不动，登录后自动补齐")
                        if self.last_error != msg:
                            self.last_error = msg
                            self.last_log = msg
                            log.warning(msg)
                        continue
                    if getattr(self, "_was_all_out", False):
                        # 登录恢复：清掉掉线期间累计的重试次数，避免一恢复就被判失败
                        db.conn.execute(
                            "UPDATE posts SET attempts=0, last_error=NULL "
                            "WHERE status='scheduled' AND "
                            "(last_error LIKE '%未登录%' OR last_error LIKE '%未就绪%')")
                        db.conn.commit()
                        self._was_all_out = False
                        log.warning("频道账号登录已恢复，排期将自动补齐")

                    planner = Planner(db, self.cfg)
                    target = planner.day_target
                    today = opday.op_day_str(now_cst(), *win)
                    busy = (self.paused or self.status == "publishing"
                            or not self.q.empty())
                    due_id = None

                    # 到点/逾期重试的帖子优先直接发。不能先 reflow：过期超过
                    # grace 的帖子会被重排到更晚的空槽，界面一直显示“超时未发”。
                    if not busy and db.count_today(today, window=win) < target \
                            and accmod.rank(self.cfg, db):
                        due = db.due(now_str(), limit=1)
                        if due:
                            due_id = due[0]["id"]

                    # 到点帖子存在，但所有账号都在跨频道间隔/额度冷却里：
                    # 直接把这条移到最早有账号可发的时间，避免留在原时间变成超时未发。
                    if not busy and due_id is None \
                            and db.count_today(today, window=win) < target:
                        due_probe = db.due(now_str(), limit=1)
                        if due_probe and not accmod.rank(self.cfg, db):
                            nt = accmod.next_available(self.cfg, db)
                            if nt is not None and nt > now_cst():
                                when = (nt + timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
                                db.set_scheduled(due_probe[0]["id"], when)
                                self.last_log = (f"#{due_probe[0]['id']} 所有账号间隔冷却中，"
                                                 f"已移到最早可用时间 {when[11:16]}")
                                log.info(self.last_log)
                            else:
                                n = planner.reflow()
                                if n:
                                    self.last_log = f"账号间隔冲突，已重排 {n} 条到可用时段"

                    if due_id is None:
                        grace = int(self.cfg["publish"].get("stale_grace_minutes", 5))
                        cutoff = (now_cst() - timedelta(minutes=grace)).strftime(
                            "%Y-%m-%d %H:%M:%S")
                        late = db.conn.execute(
                            "SELECT 1 FROM posts WHERE status='scheduled' AND scheduled_at<? "
                            "AND COALESCE(pinned,0)=0 LIMIT 1", (cutoff,)).fetchone()
                        if late:
                            n = planner.reflow()
                            if n:
                                self.last_log = f"逾期排期已压缩重排 {n} 条"

                    if busy:
                        continue
                    if db.count_today(today, window=win) >= target:
                        continue
                    # 今天还有额度但今天已经没有待发排期了：从后面几天拉过来补满
                    lo, hi = opday.day_range_str(today, *win)
                    pending_today = db.conn.execute(
                        "SELECT COUNT(*) c FROM posts WHERE status='scheduled' "
                        "AND scheduled_at>=? AND scheduled_at<? AND scheduled_at>?",
                        (lo, hi, now_str())).fetchone()["c"]
                    if pending_today == 0 and db.count_day(today, window=win) < target:
                        opd = opday.op_day_of(now_cst(), *win)
                        start_w, end_w = planner._window(opd, True, now_cst())
                        if start_w < end_w - timedelta(minutes=2):
                            planner.reflow()
                    # 只要有一个号满足自己的额度/间隔就推进；逐条选号在发布线程里做
                    if due_id is None and accmod.rank(self.cfg, db):
                        due = db.due(now_str(), limit=1)
                        if due:
                            due_id = due[0]["id"]
                finally:
                    db.close()
                if due_id:
                    self.enqueue(due_id)
            except Exception:
                log.exception("调度线程异常")

    # ---------- 登录态守卫 ----------
    def _login_guard(self) -> None:
        """启动后检测一次，之后每 check_hours 小时复查，掉线及时暴露。"""
        hours = float((self.cfg.get("login") or {}).get("check_hours", 6))
        time.sleep(60)   # 开机后给网络/代理 60 秒再碰浏览器，避免 ERR_INTERNET_DISCONNECTED
        while True:
            results: dict[str, bool | None] = {}
            for uin, acc in list(self.accounts.items()):
                if not acc.get("enabled") or self.status != "idle":
                    continue
                try:
                    results[uin] = self.check_login(uin)
                except Exception:
                    log.exception("登录检测异常 %s", uin)
                    results[uin] = None
                time.sleep(3)
            bad = [u for u, ok in results.items() if ok is False]
            unknown = [u for u, ok in results.items() if ok is None]
            if bad:
                log.warning("账号登录失效：%s", "、".join(bad))
                self.last_error = f"账号未登录：{'、'.join(bad)}，请扫码"
            if unknown and len(unknown) == len(results) and results:
                # 全部未知 = 网络/校验页没起来，3 分钟后重试，不按 6 小时算
                log.warning("全部账号登录态未知（网络/校验页），3 分钟后重试")
                time.sleep(180)
                continue
            time.sleep(max(1800.0, hours * 3600))

    def set_account_proxy(self, uin: str, proxy: str, expected_ip: str = "") -> dict:
        uin = str(uin or "").strip()
        if uin not in self.accounts:
            return {"ok": False, "error": f"未知账号 {uin}"}
        try:
            cfgmod.set_proxy_override(uin, proxy, expected_ip)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if not str(proxy or "").strip():
            try:
                db = self.db()
                raw = db.get_setting("publish_proxy_status", "{}") or "{}"
                d = json.loads(raw) if isinstance(raw, str) else {}
                if isinstance(d, dict) and uin in d:
                    d.pop(uin, None)
                    db.set_setting("publish_proxy_status", json.dumps(d, ensure_ascii=False))
                db.close()
            except Exception:
                pass
        self.reload_accounts()
        return {"ok": True, "uin": uin, "proxy": str(proxy or "").strip(),
                "proxy_expected_ip": str(expected_ip or "").strip()}

    def clear_all_proxies(self) -> dict:
        for uin in list(self.accounts.keys()):
            try:
                cfgmod.set_proxy_override(uin, "", "")
            except Exception:
                pass
        try:
            db = self.db()
            db.set_setting("publish_proxy_status", "{}")
            db.close()
        except Exception:
            pass
        self.reload_accounts()
        return {"ok": True, "proxies": {u: "" for u in self.accounts}}

    def set_account_proxy_batch(self, text: str) -> dict:
        """批量设置代理：每行 `QQ号 代理地址 [期望IP]`；纯代理行按账号顺序分配。"""
        lines = [ln.strip() for ln in str(text or "").splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            return {"ok": False, "error": "内容为空"}
        ordered = list(self.accounts.keys())
        out, errs = [], []
        idx = 0
        for ln in lines:
            m = re.match(r"^(\d{5,12})[\s=,:]+(.+)$", ln)
            if m:
                uin = m.group(1)
                rest = m.group(2).strip()
                parts = rest.split()
                proxy = parts[0]
                expected = parts[1] if len(parts) > 1 else ""
            elif re.match(r"^(https?|socks5?)://", ln):
                if idx >= len(ordered):
                    errs.append(f"行 {ln[:30]}… 没有对应账号（请写 QQ号 代理地址）")
                    continue
                uin, proxy, expected = ordered[idx], ln, ""
                idx += 1
            else:
                errs.append(f"无法识别：{ln[:40]}")
                continue
            if uin not in self.accounts:
                errs.append(f"未知账号 {uin}")
                continue
            try:
                cfgmod.set_proxy_override(uin, proxy, expected)
                out.append({"uin": uin, "proxy": proxy, "proxy_expected_ip": expected})
            except Exception as e:
                errs.append(f"{uin}: {e}")
        if out:
            self.reload_accounts()
        return {"ok": bool(out), "updated": out, "errors": errs}

    def proxy_check(self, uin: str) -> dict:
        """用该账号的代理+指纹起一次浏览器，访问 ipify 核对出口 IP（fail-closed 测试用）。"""
        acc = self.accounts.get(uin)
        if not acc:
            return {"ok": False, "error": "未知账号"}
        proxy = (acc.get("proxy") or "").strip()
        if not proxy:
            return {"ok": False, "error": "未配置代理（当前直连）", "direct": True}
        if any(x in proxy for x in ("1.2.3.4", "5.6.7.8", "9.10.11.12",
                                    "13.14.15.16")) or "user:pass@" in proxy:
            return {"ok": False, "error": "这是示例占位符，请填真实代理地址"}
        dbh = self.db()
        try:
            okp, perr = self._heal_proxy(dbh, uin, acc)
        finally:
            dbh.close()
        if not okp:
            return {"ok": False, "error": f"代理不可达：{perr}"}
        lock = self.lock_for(uin)
        if not lock.acquire(timeout=5.0):
            return {"ok": False, "error": "浏览器正被占用，稍后再测"}
        pw = ctx = None
        db = self.db()
        try:
            hp = bool((self.cfg.get("browser") or {}).get("headless_publish", False))
            pw, ctx = browsemod.launch(
                self.cfg, headless=hp, offscreen=not hp,
                profile_dir=acc["profile_dir"], uin=uin, proxy=proxy)
            ip, err = browsemod.probe_egress(ctx)
            if not ip:
                self._set_proxy_status(db, uin, False, err)
                return {"ok": False, "error": f"出口探测失败：{err}"}
            exp = (acc.get("proxy_expected_ip") or "").strip()
            fallback = bool(exp and ip != exp)
            self._set_proxy_status(db, uin, True, "", ip)
            out = {"ok": True, "ip": ip}
            if fallback:
                out.update({"fallback": True, "expected": exp})
            return out
        except Exception as e:
            self._set_proxy_status(db, uin, False, str(e))
            return {"ok": False, "error": str(e)}
        finally:
            if pw is not None:
                browsemod.close(pw, ctx)
            db.close()
            lock.release()

    # ---------- 手动操作 ----------
    def check_login(self, uin: str | None = None) -> bool | None:
        acc = self.accounts.get(uin or "") or next(
            (a for a in self.accounts.values() if a["enabled"]), None)
        if not acc:
            self.last_error = "没有配置账号"
            return None
        lock = self.lock_for(acc["uin"])
        if not lock.acquire(timeout=5.0):
            self.last_error = f"账号 {acc['uin']} 的浏览器正被占用，稍后再检测"
            return None
        pw = ctx = None
        try:
            proxy = (acc.get("proxy") or "").strip()
            if proxy:
                dbl = self.db()
                try:
                    okp, perr = self._heal_proxy(dbl, acc["uin"], acc)
                finally:
                    dbl.close()
                if not okp:
                    self.login[acc["uin"]] = None
                    self.last_error = f"账号 {acc['uin']} 代理不可用：{perr}"
                    return None
            hp = bool((self.cfg.get("browser") or {}).get("headless_publish", False))
            pw, ctx = browsemod.launch(
                self.cfg, headless=hp, offscreen=not hp,
                profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=proxy)
            page = browsemod.first_page(ctx)
            page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(2000)
            st = browsemod.wait_session(ctx, page, timeout=15)
            if st == "unknown":
                # 开机网络没起来 / 校验页：不写 login_0，额度与排期保持可用
                self.login[acc["uin"]] = None
                ch = detect_challenge(page)
                if ch:
                    try:
                        db2 = self.db()
                        ramp.record_risk(db2, self.cfg, "captcha", acc["uin"],
                                         f"登录检测页：{ch}")
                        db2.close()
                    except Exception:
                        log.exception("记录验证码风控事件失败")
                    self.last_error = f"账号 {acc['uin']} 触发验证码（{ch}）"
                else:
                    self.last_error = (f"账号 {acc['uin']} 登录态未知"
                                       f"（网络/校验页），稍后复查")
            else:
                self.login[acc["uin"]] = (st == "in")
                try:
                    db2 = self.db()
                    db2.set_setting(f"login_{acc['uin']}",
                                    "1" if self.login[acc["uin"]] else "0")
                    if not self.login[acc["uin"]]:
                        ramp.record_risk(db2, self.cfg, "login_out", acc["uin"],
                                         f"登录检测：账号 {acc['uin']} 未登录/掉线")
                    db2.close()
                except Exception:
                    log.warning("记录登录状态失败", exc_info=True)
                if self.login[acc["uin"]]:
                    browsemod.save_auth(ctx, acc["uin"])
                    if proxy:
                        try:
                            db3 = self.db()
                            self._set_proxy_status(db3, acc["uin"], True)
                            db3.close()
                        except Exception:
                            pass
                self.last_error = "" if self.login[acc["uin"]] else \
                    f"账号 {acc['uin']} 未登录，请扫码"
        except Exception as e:
            log.exception("登录检测失败")
            self.last_error = str(e)
            self.login[acc["uin"]] = None
        finally:
            if pw is not None:
                browsemod.close(pw, ctx)
            lock.release()
        return self.login[acc["uin"]]

    # ---------- 扫码登录（按账号） ----------
    def login_start(self, uin: str, timeout: float = 240.0,
                    force: bool = True) -> dict:
        acc = self.accounts.get(uin)
        if not acc:
            return {"ok": False, "error": f"未知账号 {uin}"}
        cur = self.qr_login.get(uin)
        if cur and cur.running:
            return {"ok": True, "already": True, **cur.snapshot()}
        lock = self.lock_for(uin)
        if not lock.acquire(blocking=False):
            return {"ok": False,
                    "error": f"账号 {acc['name']} 的浏览器正被发布/检测占用，等它结束再扫码"}

        def on_success() -> None:
            self.login[uin] = True
            self.last_error = ""
            self.last_log = f"账号 {acc['name']} 扫码登录成功"
            try:
                d = self.db()
                d.set_setting(f"login_{uin}", "1")
                d.close()
            except Exception:
                log.warning("记录扫码登录状态失败", exc_info=True)

        def on_exit() -> None:
            try:
                lock.release()
            except RuntimeError:
                log.warning("账号 %s 的锁已被释放", uin)

        s = LoginSession(self.cfg, account=acc, on_success=on_success,
                         on_exit=on_exit, timeout=timeout, force=force)
        self.qr_login[uin] = s
        if not s.start():
            lock.release()
            return {"ok": False, "error": "上一轮扫码还没结束"}
        return {"ok": True, **s.snapshot()}

    def login_start_new(self, name: str = "", max_per_day: int = 4,
                        gap_minutes: int = 90, timeout: float = 240.0) -> dict:
        """扫码添加新账号：不输入 QQ 号，扫完从 cookie 识别 uin 自动建账号并保存登录态。"""
        key = "__new__"
        cur = self.qr_login.get(key)
        if cur and cur.running:
            return {"ok": True, "already": True, **cur.snapshot()}
        lock = self.lock_for(key)
        if not lock.acquire(blocking=False):
            return {"ok": False, "error": "正在添加其他账号，请稍候"}
        import uuid
        pending = cfgmod.ROOT / "data" / f"tmp_profile_new_{uuid.uuid4().hex[:8]}"
        acc = {"uin": "", "name": str(name or ""), "profile_dir": str(pending), "proxy": ""}
        holder: dict = {}

        def on_success() -> None:
            s = holder.get("s")
            uin = s.new_uin if s else ""
            if not uin:
                return
            self.login[uin] = True
            self.last_error = ""
            if not s.new_existing:
                self.reload_accounts()
                self.last_log = f"已通过扫码添加账号 {uin}"
                try:
                    self.join_account_to_targets_async(uin)
                except Exception:
                    log.warning("启动新账号自动加入频道失败", exc_info=True)
            else:
                self.last_log = f"账号 {uin} 已存在，已更新登录态"
            try:
                d = self.db()
                d.set_setting(f"login_{uin}", "1")
                d.close()
            except Exception:
                log.warning("记录扫码登录状态失败", exc_info=True)

        def on_exit() -> None:
            try:
                lock.release()
            except RuntimeError:
                log.warning("新账号扫码锁已被释放")

        s = LoginSession(self.cfg, account=acc, on_success=on_success,
                         on_exit=on_exit, timeout=timeout, force=True,
                         new_account=True, new_name=name,
                         new_cap=max_per_day, new_gap=gap_minutes)
        holder["s"] = s
        self.qr_login[key] = s
        if not s.start():
            lock.release()
            return {"ok": False, "error": "上一轮扫码还没结束"}
        return {"ok": True, **s.snapshot()}

    def login_status(self, uin: str) -> dict:
        s = self.qr_login.get(uin)
        if not s:
            return {"ok": True, "uin": uin, "state": "idle", "running": False,
                    "qr_ts": 0, "qr_source": "", "expires_in": 0, "message": "", "error": ""}
        return {"ok": True, **s.snapshot()}

    def login_qr(self, uin: str) -> bytes | None:
        s = self.qr_login.get(uin)
        return s.qr_bytes if s else None

    def avatar(self, uin: str) -> tuple[bytes | None, str]:
        """QQ 头像：磁盘缓存 7 天，失败时用旧缓存或剪影 SVG。"""
        uin = (uin or "").strip()
        if not _UIN_RE.match(uin):
            return None, "text/plain"
        d = _avatar_dir(self.cfg)
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{uin}.jpg"
        with self._avatar_lock:
            if p.is_file() and time.time() - p.stat().st_mtime < _AVATAR_TTL:
                return p.read_bytes(), "image/jpeg"
            now = time.time()
            if now - self._avatar_fail.get(uin, 0) >= _AVATAR_FAIL_COOLDOWN:
                try:
                    req = urllib.request.Request(
                        _AVATAR_URL.format(uin=uin),
                        headers={
                            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                                           "Chrome/158.0.0.0 Safari/537.36"),
                            "Referer": "https://user.qzone.qq.com/",
                        })
                    with urllib.request.urlopen(req, timeout=6) as r:
                        data = r.read(1024 * 1024)
                        ctype = r.headers.get_content_type()
                    if data and ctype.startswith("image/"):
                        tmp = p.with_suffix(".tmp")
                        tmp.write_bytes(data)
                        tmp.replace(p)
                        self._avatar_fail.pop(uin, None)
                        return data, ctype
                except Exception as e:
                    log.warning("头像拉取失败 %s: %s", uin, e)
                    self._avatar_fail[uin] = now
            if p.is_file():           # 过期但还能用
                return p.read_bytes(), "image/jpeg"
            return _avatar_svg(uin), "image/svg+xml"

    # ---------- 来源池 / 拉取 ----------
    def _source_status_map(self, db) -> dict:
        try:
            d = json.loads(db.get_setting("source_status", "{}") or "{}")
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _write_source_status(self, db, sid: str, status: dict) -> None:
        raw = db.get_setting("source_status", "{}") or "{}"
        try:
            d = json.loads(raw)
            if not isinstance(d, dict):
                d = {}
        except Exception:
            d = {}
        d[sid] = status
        db.set_setting("source_status", json.dumps(d, ensure_ascii=False))

    def sources_state(self) -> dict:
        db = self.db()
        try:
            status = self._source_status_map(db)
            items = srcmod.list_all(self.cfg, include_disabled=True)
            for it in items:
                it["status"] = status.get(it.get("id")) or {}
            return {"ok": True, "sources": items, "status": status,
                    "crawl_running": bool(self.crawl_running)}
        finally:
            db.close()

    def pull_sources(self, ids: list[str] | None = None, pages=None) -> dict:
        if not self._crawl_lock.acquire(blocking=False):
            return {"ok": False, "error": "已有采集任务在进行中，请稍候"}
        all_src = srcmod.list_all(self.cfg, include_disabled=True)
        if ids:
            want = {str(x) for x in ids}
            targets = [s for s in all_src if s.get("id") in want]
        else:
            targets = [s for s in all_src if s.get("enabled", True)]
        if not targets:
            self._crawl_lock.release()
            return {"ok": False, "error": "没有可拉取的来源"}
        self._crawl_cancel.clear()
        self.crawl_running = True
        names = [s.get("name") or s.get("id") for s in targets]

        def run():
            from .cli import crawl_once
            db = self.db()
            try:
                results = srcmod.run_pull(
                    self.cfg, db, targets, pages, crawl_once,
                    lambda sid, st: self._write_source_status(db, sid, st),
                    cancel_event=self._crawl_cancel)
                new = sum(int(r.get("new") or 0) for r in results)
                seen = sum(int(r.get("seen") or 0) for r in results)
                bad = [r for r in results if not r.get("ok")]
                tail = "、".join(names[:4]) + ("…" if len(names) > 4 else "")
                msg = f"来源拉取完成：{len(targets)} 个来源（{tail}），新增 {new}，跳过 {seen}"
                if bad:
                    msg += f"，失败 {len(bad)} 个"
                    self.last_error = "；".join(
                        f"{r.get('name')}: {r.get('error')}" for r in bad)[:500]
                    log.warning("来源拉取部分失败：%s", self.last_error)
                self.last_log = msg
                log.info(msg)
            except Exception as e:
                log.exception("来源拉取失败")
                self.last_error = str(e)
                self.last_log = f"来源拉取失败：{e}"
            finally:
                db.close()
                was_cancelled = self._crawl_cancel.is_set()
                self.crawl_running = False
                if was_cancelled:
                    self.last_log = "采集已手动停止"
                    log.warning("采集已手动停止")
                try:
                    self._crawl_lock.release()
                except RuntimeError:
                    pass

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "started": True, "count": len(targets),
                "ids": [s.get("id") for s in targets]}

    def crawl_async(self) -> bool:
        r = self.pull_sources(None, None)
        if not r.get("ok"):
            self.last_error = r.get("error") or "采集任务启动失败"
        return bool(r.get("ok"))

    def stop_crawl(self) -> dict:
        """请求停止当前采集：当前页/当前帖处理完后退出。"""
        if not self.crawl_running:
            return {"ok": True, "stop_requested": False, "running": False}
        self._crawl_cancel.set()
        self.last_log = "已请求停止采集，当前页处理完后停止…"
        log.warning("收到手动停止采集请求")
        return {"ok": True, "stop_requested": True, "running": True}

    def add_source(self, body: dict) -> dict:
        kind = str(body.get("kind") or "qq")
        raw = str(body.get("url") or body.get("value") or body.get("raw") or "").strip()
        name = str(body.get("name") or "").strip()
        max_pages = body.get("max_pages") or body.get("pages") or 5
        resolve = body.get("resolve", True)
        rec = srcmod.add_source(self.cfg, kind, raw, name, max_pages, resolve=resolve)
        pull = body.get("pull", True)
        started = False
        if pull:
            r = self.pull_sources([rec["id"]],
                                  body.get("pages") or rec.get("max_pages"))
            started = bool(r.get("ok"))
            if not started:
                self.last_error = r.get("error") or ""
        return {"ok": True, "source": rec, "pull_started": started}

    def update_source(self, sid: str, body: dict) -> dict:
        fields = {}
        if "name" in body:
            fields["name"] = body.get("name")
        if "enabled" in body:
            fields["enabled"] = bool(body.get("enabled"))
        if "max_pages" in body:
            fields["max_pages"] = body.get("max_pages")
        raw = body.get("url") or body.get("value") or body.get("raw")
        if raw is not None and str(raw).strip():
            fields["raw"] = str(raw).strip()
        rec = srcmod.update_source(self.cfg, sid, **fields)
        return {"ok": True, "source": rec}

    def delete_source(self, sid: str) -> bool:
        return srcmod.delete_source(self.cfg, sid)

    def state(self) -> dict:
        db = self.db()
        try:
            counts = db.counts()
            win = opday.win_strings(self.cfg)
            today = opday.op_day_str(now_cst(), *win)
            accs = accmod.stats(self.cfg, db)
            try:
                ramp_sum = ramp.summary(db, self.cfg)
            except Exception:
                log.exception("读取爬坡状态失败")
                ramp_sum = {}
            try:
                pstat = json.loads(db.get_setting("publish_proxy_status", "{}") or "{}")
                if not isinstance(pstat, dict):
                    pstat = {}
            except Exception:
                pstat = {}
            warn_h = float((self.cfg.get("login") or {}).get("expire_warn_hours", 12))
            now_ts = time.time()
            for a in accs:
                lv = self.login.get(a["uin"])
                if lv is None:
                    # 进程刚启动/还没检测：用上次持久化的登录态，面板能立刻显示掉线
                    v = db.get_setting(f"login_{a['uin']}", "")
                    if v in ("0", "1"):
                        lv = (v == "1")
                a["login_ok"] = lv
                exp = browsemod.auth_expiry(a["uin"])
                a["auth_expires_at"] = int(exp)
                a["auth_hours_left"] = (round((exp - now_ts) / 3600, 1) if exp else None)
                a["counts"] = db.counts(account=a["uin"])
                a["avatar"] = f"/api/avatar?uin={a['uin']}"
                a["proxy_status"] = pstat.get(a["uin"]) or {}
            offline = [a["uin"] for a in accs if a["enabled"] and a["login_ok"] is False]
            expiring = [a["uin"] for a in accs if a["enabled"]
                        and a.get("auth_hours_left") is not None
                        and 0 < a["auth_hours_left"] <= warn_h]
            flags = [a["login_ok"] for a in accs if a["enabled"]]
            overall = True if any(f is True for f in flags) else (
                False if flags and all(f is False for f in flags) else None)
            try:
                od_list = overdue_posts(db)
            except Exception:
                log.exception("读取逾期未发布帖子失败")
                od_list = []
            try:
                tg_all = tmod.all_targets(self.cfg, db)
                try:
                    src_ids = {str(x.get("id") or "") for x in srcmod.list_all(self.cfg)}
                except Exception:
                    src_ids = set()
                tg_list = []
                for t in tg_all:
                    gn = str(t.get("guild_number") or "")
                    tg_list.append({
                        "guild_number": gn,
                        "guild_id": t.get("guild_id") or "",
                        "name": t.get("name") or gn,
                        "share_url": t.get("share_url") or (f"https://pd.qq.com/g/{gn}" if gn else ""),
                        "owner_uin": t.get("owner_uin") or "",
                        "is_main": bool(t.get("is_main")),
                        "enabled": bool(t.get("enabled", True)),
                        "in_sources": f"qq_{gn}" in src_ids,
                        "created_at": t.get("created_at") or "",
                    })
                tg_info = {
                    "targets": tg_list,
                    "main": tmod.main_target(self.cfg, db),
                    "extra": [t for t in tg_list if not t.get("is_main")],
                    "target_count": tmod.active_target_count(self.cfg, db),
                }
            except Exception:
                log.exception("读取发布目标概况失败")
                tg_info = {"targets": [], "main": tmod.main_target(self.cfg),
                           "extra": [], "target_count": 1}
            try:
                inv_info = inventory_summary(db, self.cfg)
            except Exception:
                inv_info = {}
            daily_ov = ramp.daily_posts_override(db)
            return {
                "ok": True,
                "paused": self.paused,
                "queue": len(self.qids),
                "status": self.status,
                "crawl_running": self.crawl_running,
                "last_log": self.last_log,
                "last_error": self.last_error,
                "login_ok": overall,
                "login_offline": offline,
                "login_expiring": expiring,
                "expire_warn_hours": warn_h,
                "accounts": accs,
                "sources": source_pool(self.cfg, db),
                "capacity_per_day": sum(accmod.day_quotas(self.cfg, db, today).values()),
                "configured_capacity_per_day": accmod.capacity(self.cfg),
                "daily_target": (ramp_sum.get("effective_target")
                                 or accmod.target_per_day(self.cfg)),
                "daily_posts": int(inv_info.get("target_per_day") or 0),
                "daily_posts_override": int(daily_ov),
                "inventory": inv_info,
                "ramp": ramp_sum,
                "risk_paused_until": ramp_sum.get("paused_until", 0),
                "today_op_day": today,
                "counts": counts,
                "unassigned_counts": db.counts(unassigned=True),
                "today_published": db.count_today(today, window=win),
                "today_planned": db.conn.execute(
                    "SELECT COUNT(*) c FROM posts WHERE status='scheduled' "
                    "AND scheduled_at>=? AND scheduled_at<?",
                    opday.day_range_str(today, *win)).fetchone()["c"],
                "next_due": (db.due("9999-12-31 23:59:59", 1) or [{}])[0].get("scheduled_at", ""),
                "overdue_posts": od_list,
                "overdue_count": len(od_list),
                "overdue_grace_seconds": OVERDUE_GRACE_SECONDS,
                "publish_targets": tg_info,
            }
        finally:
            db.close()


class Handler(BaseHTTPRequestHandler):
    app: App = None  # type: ignore
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音访问日志
        pass

    # ---------- 基础 ----------
    def _send(self, code: int, body, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None, cache: str = "no-store") -> None:
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return {}

    def _err(self, code: int, msg: str) -> None:
        self._send(code, {"ok": False, "error": msg})

    # ---------- 路由 ----------
    def do_GET(self):
        try:
            self._route_get()
        except Exception as e:
            log.exception("GET %s", self.path)
            self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self):
        try:
            self._route_post()
        except Exception as e:
            log.exception("POST %s", self.path)
            self._err(500, f"{type(e).__name__}: {e}")

    def do_PATCH(self):
        try:
            self._route_patch()
        except Exception as e:
            log.exception("PATCH %s", self.path)
            self._err(500, f"{type(e).__name__}: {e}")

    def _route_get(self):
        u = urllib.parse.urlparse(self.path)
        path, qs = u.path, urllib.parse.parse_qs(u.query)

        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path in ("/merged", "/merged.html"):
            return self._static("merged.html")
        if path in ("/traffic", "/traffic.html"):
            return self._static("traffic.html")
        if path in ("/expand", "/expand.html"):
            return self._static("expand.html")
        if path in ("/tg", "/tg.html"):
            return self._static("tg.html")
        if path in ("/modupdate", "/modupdate.html"):
            return self._static("modupdate.html")
        if path in ("/x", "/x.html"):
            return self._static("x.html")
        if path in ("/app.js", "/style.css", "/merged.js", "/traffic.js", "/expand.js", "/tg.js",
                    "/modupdate.js", "/x.js"):
            return self._static(path.lstrip("/"))
        if merged_web.route_get(self, self.app, path, qs):
            return
        if expand_web.route_get(self, self.app, path, qs):
            return
        if tgweb.route_get(self, self.app, path, qs):
            return
        if modupdate_web.route_get(self, self.app, path, qs):
            return
        if x_web.route_get(self, self.app, path, qs):
            return
        if path == "/favicon.ico":
            return self._send(204, b"", "text/plain")
        if path.startswith("/media/"):
            return self._media(path[len("/media/"):])
        if path == "/api/state":
            return self._send(200, self.app.state())
        if path == "/api/sources":
            return self._send(200, self.app.sources_state())
        if path == "/api/publish/ramp":
            db = self.app.db()
            try:
                return self._send(200, {"ok": True,
                                        "ramp": ramp.summary(db, self.app.cfg)})
            finally:
                db.close()
        if path == "/api/login/status":
            return self._send(200, self.app.login_status((qs.get("uin") or [""])[0]))
        if path == "/api/login/qr":
            data = self.app.login_qr((qs.get("uin") or [""])[0])
            if not data:
                return self._err(404, "二维码还没生成")
            return self._send(200, data, "image/png")
        if path == "/api/avatar":
            data, ctype = self.app.avatar((qs.get("uin") or [""])[0])
            if data is None:
                return self._err(404, "bad uin")
            return self._send(200, data, ctype, cache="public, max-age=86400")
        if path == "/api/posts":
            return self._list_posts(qs)
        if path.startswith("/api/posts/"):
            pid = path.rsplit("/", 1)[-1]
            if not pid.isdigit():
                return self._err(400, "bad id")
            db = self.app.db()
            try:
                row = db.get(int(pid))
                trows = tmod.target_rows_state(db, int(pid)) if row else []
            finally:
                db.close()
            if not row:
                return self._err(404, "not found")
            return self._send(200, {"ok": True, "post": post_json(self.app.cfg, row),
                                    "targets": trows})
        if path == "/api/guild/targets":
            db = self.app.db()
            try:
                rows = tmod.all_targets(self.app.cfg, db)
                out = [{
                    "guild_number": r.get("guild_number"),
                    "guild_id": r.get("guild_id") or "",
                    "name": r.get("name") or r.get("guild_number"),
                    "share_url": r.get("share_url") or "",
                    "owner_uin": r.get("owner_uin") or "",
                    "is_main": bool(r.get("is_main")),
                    "enabled": bool(r.get("enabled", True)),
                    "created_at": r.get("created_at") or "",
                } for r in rows]
                main = tmod.main_target(self.app.cfg, db)
                cnt = tmod.active_target_count(self.app.cfg, db)
            finally:
                db.close()
            return self._send(200, {"ok": True, "main": main, "targets": out,
                                    "target_count": cnt, "total": len(out)})
        return self._err(404, "not found")

    def _route_post(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._json()

        if merged_web.route_post(self, self.app, path, body):
            return
        if expand_web.route_post(self, self.app, path, body):
            return
        if tgweb.route_post(self, self.app, path, body):
            return
        if modupdate_web.route_post(self, self.app, path, body):
            return
        if x_web.route_post(self, self.app, path, body):
            return
        if path == "/api/crawl":
            started = self.app.crawl_async()
            return self._send(200 if started else 409, {"ok": started})
        if path == "/api/crawl/stop":
            return self._send(200, self.app.stop_crawl())
        if path == "/api/sources":
            try:
                r = self.app.add_source(body)
            except srcmod.SourceError as e:
                return self._err(e.code, str(e))
            return self._send(200 if r.get("ok") else 409, r)
        if path == "/api/sources/pull_all":
            r = self.app.pull_sources(None, body.get("pages"))
            return self._send(200 if r.get("ok") else 409, r)
        if path.startswith("/api/sources/") and path.endswith("/pull"):
            sid = urllib.parse.unquote(path[len("/api/sources/"):-len("/pull")]).strip("/")
            if not srcmod.get(self.app.cfg, sid):
                return self._err(404, "来源不存在")
            r = self.app.pull_sources([sid], body.get("pages"))
            return self._send(200 if r.get("ok") else 409, r)
        if path == "/api/posts/plan":
            # 发布台一键排期独立：只排主频道，不再联动频道扩展排期。
            db = self.app.db()
            try:
                res = Planner(db, self.app.cfg).plan_fill()
                inv = inventory_summary(db, self.app.cfg)
            finally:
                db.close()
            return self._send(200, {"ok": True, **res, "inventory": inv})
        if path == "/api/posts/requeue_overdue":
            db = self.app.db()
            try:
                r = requeue_overdue_posts(db)
            finally:
                db.close()
            return self._send(200, {"ok": True, **r})
        if path == "/api/guild/create":
            uin = str(body.get("uin") or "").strip()
            name = str(body.get("name") or "").strip()
            desc = str(body.get("desc") or body.get("description") or "").strip()
            gtype = 2 if str(body.get("type") or "1").strip() == "2" else 1
            acc = self.app.accounts.get(uin)
            if not acc:
                return self._err(404, f"未知账号 {uin}")
            if not name:
                return self._err(400, "缺少频道名称")
            avatar_bytes = None
            avatar_ext = ".png"
            avatar_url = str(body.get("avatar") or "")
            if avatar_url:
                m = re.match(r"^data:image/(png|jpe?g|gif);base64,(.+)$", avatar_url, re.S)
                if not m:
                    return self._err(400, "头像仅支持 jpg/png/gif")
                try:
                    avatar_bytes = base64.b64decode(m.group(2))
                except Exception:
                    return self._err(400, "头像数据解析失败")
                if not avatar_bytes or len(avatar_bytes) > 8 * 1024 * 1024:
                    return self._err(400, "头像文件过大（最多 8MB）")
                avatar_ext = ".jpg" if m.group(1).lower() in ("jpeg", "jpg") else "." + m.group(1).lower()
            r = guildcreatemod.create_guild(self.app, acc, name, desc, gtype=gtype,
                                            avatar_bytes=avatar_bytes, avatar_ext=avatar_ext)
            if r.get("ok"):
                warns: list[str] = []
                gn = str(r.get("guild_number") or "").strip()
                out_name = str(r.get("name") or name)
                share = str(r.get("share_url") or (f"https://pd.qq.com/g/{gn}" if gn else ""))
                if gn:
                    db = self.app.db()
                    try:
                        r["target"] = tmod.upsert_created_target(
                            db, gn, str(r.get("guild_id") or ""), out_name, share,
                            uin, enabled=True)
                    except Exception as e:
                        log.warning("创建频道后登记发布目标失败：%s", e)
                        warns.append(f"发布目标接入失败：{e}")
                    finally:
                        db.close()
                    try:
                        sid = f"qq_{gn}"
                        existing = srcmod.get(self.app.cfg, sid)
                        if existing:
                            src = srcmod.update_source(self.app.cfg, sid,
                                                       name=out_name, enabled=True)
                        else:
                            src = srcmod.add_source(self.app.cfg, "qq", gn,
                                                    name=out_name, max_pages=5,
                                                    resolve=False)
                        r["source"] = src
                    except Exception as e:
                        log.warning("创建频道后登记采集来源失败：%s", e)
                        warns.append(f"采集来源接入失败：{e}")
                else:
                    warns.append("未返回频道号，无法接入发布台")
                if warns:
                    r["warnings"] = warns
                if gn:
                    try:
                        self.app.join_accounts_to_channel_async(
                            gn, out_name, share, skip_uins=[uin])
                    except Exception:
                        log.warning("启动新频道自动加入账号失败", exc_info=True)
            return self._send(200 if r.get("ok") else 400, r)
        if path.startswith("/api/guild/targets/") and path.endswith("/enabled"):
            gn = urllib.parse.unquote(
                path[len("/api/guild/targets/"):-len("/enabled")]).strip("/")
            if not gn:
                return self._err(400, "缺少频道号")
            enabled = bool(body.get("enabled", True))
            db = self.app.db()
            try:
                try:
                    row = tmod.set_created_target_enabled(db, gn, enabled,
                                                          cfg=self.app.cfg)
                except ValueError as e:
                    return self._err(400, str(e))
                cnt = tmod.active_target_count(self.app.cfg, db)
            finally:
                db.close()
            if not row:
                return self._err(404, "目标频道不存在")
            return self._send(200, {"ok": True, "target": row,
                                    "target_count": cnt})
        if path == "/api/publish/daily_posts":
            raw = body.get("posts")
            auto = bool(body.get("auto")) or raw in (None, "")
            db = self.app.db()
            try:
                if auto:
                    db.set_setting(ramp.DAILY_POSTS_KEY, "")
                else:
                    try:
                        n = int(raw)
                    except (TypeError, ValueError):
                        return self._err(400, "每日发布条数必须是数字")
                    if n < 1 or n > 500:
                        return self._err(400, "每日发布条数范围 1–500")
                    db.set_setting(ramp.DAILY_POSTS_KEY, str(n))
                pl = Planner(db, self.app.cfg)
                inv = inventory_summary(db, self.app.cfg)
                quotas = accmod.day_quotas(self.app.cfg, db, accmod.today(self.app.cfg))
                return self._send(200, {
                    "ok": True,
                    "daily_posts": pl.day_target,
                    "daily_posts_override": int(ramp.daily_posts_override(db)),
                    "quotas": quotas,
                    "inventory": inv,
                })
            finally:
                db.close()
        if path == "/api/publish/inventory":
            db = self.app.db()
            try:
                if "days" in body or "per_account_limit" in body:
                    save_inventory(db, body)
                inv = inventory_summary(db, self.app.cfg)
                return self._send(200, {"ok": True, "inventory": inv})
            finally:
                db.close()
        if path == "/api/control":
            self.app.paused = bool(body.get("paused"))
            db = self.app.db()
            try:
                db.set_setting("paused", "1" if self.app.paused else "0")
            finally:
                db.close()
            return self._send(200, {"ok": True, "paused": self.app.paused})
        if path.startswith("/api/publish/ramp/"):
            act = path.rsplit("/", 1)[-1]
            db = self.app.db()
            try:
                if act == "advance":
                    r = ramp.manual_advance(db, self.app.cfg)
                elif act == "rollback":
                    r = ramp.manual_rollback(db, self.app.cfg)
                elif act == "resume":
                    r = ramp.resume(db, self.app.cfg)
                elif act == "reset":
                    r = ramp.reset_ramp(db, self.app.cfg)
                else:
                    return self._err(400, "bad action")
                try:
                    Planner(db, self.app.cfg).reflow()
                except Exception:
                    log.warning("ramp 操作后重排失败", exc_info=True)
                return self._send(200, {"ok": True, **r,
                                        "ramp": ramp.summary(db, self.app.cfg)})
            finally:
                db.close()
        if path == "/api/publish/proxy_check":
            uin = str(body.get("uin") or "")
            return self._send(200, self.app.proxy_check(uin))
        if path == "/api/accounts/proxy":
            return self._send(200, self.app.set_account_proxy(
                str(body.get("uin") or ""), str(body.get("proxy") or ""),
                str(body.get("proxy_expected_ip") or body.get("expected_ip") or "")))
        if path == "/api/accounts/proxy_clear":
            return self._send(200, self.app.clear_all_proxies())
        if path == "/api/accounts/proxy_batch":
            txt = body.get("text")
            if txt is None and isinstance(body.get("lines"), list):
                txt = chr(10).join(str(x) for x in body["lines"])
            return self._send(200, self.app.set_account_proxy_batch(str(txt or "")))
        if path == "/api/check_login":
            uin = str(body.get("uin") or "")
            ok = self.app.check_login(uin or None)
            out = {"ok": True, "login_ok": ok, "uin": uin}
            if ok is None and self.app.last_error:
                out["error"] = self.app.last_error
            return self._send(200, out)
        if path == "/api/login/start":
            try:
                tmo = int(body.get("timeout") or 240)
            except (TypeError, ValueError):
                tmo = 240
            tmo = max(60, min(900, tmo))
            if body.get("new_account"):
                try:
                    cap = max(1, min(100, int(body.get("max_per_day") or 4)))
                    gap = max(5, min(1440, int(body.get("gap_minutes") or 90)))
                except (TypeError, ValueError):
                    cap, gap = 4, 90
                r = self.app.login_start_new(str(body.get("name") or ""), cap, gap, tmo)
                return self._send(200 if r.get("ok") else 409, r)
            uin = str(body.get("uin") or "")
            if not uin:
                return self._err(400, "缺少 uin")
            force = body.get("force")
            force = True if force is None else bool(force)
            r = self.app.login_start(uin, tmo, force=force)
            return self._send(200 if r.get("ok") else 409, r)
        if path == "/api/login/stop":
            uin = str(body.get("uin") or "")
            s = self.app.qr_login.get(uin)
            if s is not None:
                s.stop()
            return self._send(200, {"ok": True})
        if path == "/api/accounts/add":
            uin = str(body.get("uin") or "").strip()
            if not (uin.isdigit() and 5 <= len(uin) <= 12):
                return self._err(400, "QQ 号格式不对（5-12 位数字）")
            if uin in self.app.accounts:
                return self._err(409, f"账号 {uin} 已存在")
            try:
                cap = max(1, min(50, int(body.get("max_per_day") or 4)))
                gap = max(5, min(1440, int(body.get("gap_minutes") or 90)))
            except (TypeError, ValueError):
                return self._err(400, "额度和间隔必须是数字")
            try:
                cfgmod.add_extra_account(uin, str(body.get("name") or "").strip(), cap, gap)
            except ValueError as e:
                return self._err(409, str(e))
            self.app.reload_accounts()
            return self._send(200, {"ok": True, "uin": uin})
        if path == "/api/accounts/limits":
            uin = str(body.get("uin") or "").strip()
            acc = self.app.accounts.get(uin)
            if not acc:
                return self._err(404, "没找到该账号")
            try:
                cap = int(body.get("max_per_day"))
                gap = int(body.get("gap_minutes"))
            except (TypeError, ValueError):
                return self._err(400, "每日上限和间隔必须是数字")
            if not (1 <= cap <= 100):
                return self._err(400, "每日上限范围 1–100")
            if not (5 <= gap <= 1440):
                return self._err(400, "间隔范围 5–1440 分钟")
            ok = cfgmod.set_account_limits(self.app.cfg, uin, cap, gap)
            if not ok:
                return self._err(404, "没找到该账号配置")
            self.app.reload_accounts()
            return self._send(200, {"ok": True, "uin": uin,
                                    "max_per_day": cap, "gap_minutes": gap})
        if path == "/api/accounts/remove":
            uin = str(body.get("uin") or "").strip()
            acc = self.app.accounts.get(uin)
            if not acc:
                return self._err(404, "没找到该账号")
            if acc.get("source") != "extra":
                return self._err(400, "config.yaml 里的账号请直接改配置文件")
            s = self.app.qr_login.get(uin)
            if s is not None:
                s.stop()
            if not cfgmod.remove_extra_account(uin):
                return self._err(404, "没找到该账号")
            self.app.reload_accounts()
            return self._send(200, {"ok": True})
        if path == "/api/violations/audit":
            import threading as _th
            dbp = str(Path(self.app.cfg["storage"]["db"]).resolve())
            force = bool(body.get("force"))
            _th.Thread(target=violmod.audit_published,
                       args=(self.app.cfg, dbp), kwargs={"force_all": force},
                       daemon=True).start()
            return self._send(200, {"ok": True, "started": True})
        if path == "/api/sync":
            from .sync import sync_target_meta
            db = self.app.db()
            try:
                updated, scanned = sync_target_meta(self.app.cfg, db)
            finally:
                db.close()
            return self._send(200, {"ok": True, "updated": updated, "scanned": scanned})

        parts = path.strip("/").split("/")
        # api/posts/<id>/<action>
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "posts" and parts[3] in POST_ACTIONS:
            if not parts[2].isdigit():
                return self._err(400, "bad id")
            return self._post_action(int(parts[2]), parts[3], body)
        return self._err(404, "not found")

    def _route_patch(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._json()
        if merged_web.route_patch(self, self.app, path, body):
            return
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "posts" and parts[2].isdigit():
            return self._patch_post(int(parts[2]), body)
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "sources":
            sid = urllib.parse.unquote(parts[2])
            try:
                r = self.app.update_source(sid, body)
            except srcmod.SourceError as e:
                return self._err(e.code, str(e))
            return self._send(200, r)
        return self._err(404, "not found")

    def do_DELETE(self):
        try:
            self._route_delete()
        except Exception as e:
            log.exception("DELETE %s", self.path)
            self._err(500, f"{type(e).__name__}: {e}")

    def _route_delete(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/sources/"):
            sid = urllib.parse.unquote(path[len("/api/sources/"):]).strip("/")
            if not self.app.delete_source(sid):
                return self._err(404, "来源不存在")
            return self._send(200, {"ok": True,
                                    "sources": self.app.sources_state()["sources"]})
        return self._err(404, "not found")

    # ---------- 业务 ----------
    def _list_posts(self, qs):
        status = (qs.get("status") or [None])[0] or None
        q = (qs.get("q") or [None])[0] or None
        acc = (qs.get("account") or [""])[0]
        source = (qs.get("source") or [""])[0] or None
        kind = (qs.get("kind") or [""])[0] or None
        if kind not in ("qq", "douyin"):
            kind = None
        sort = (qs.get("sort") or ["newest"])[0]
        try:
            page = max(1, int((qs.get("page") or ["1"])[0]))
        except ValueError:
            page = 1
        account = acc if acc and acc != "none" else None
        unassigned = acc == "none"
        db = self.app.db()
        try:
            # 搜索「美少女鉴赏家 / 鹿鹿」这类来源显示名时，映射到 source_guild
            sources: list[str] = []
            if q:
                ql = q.lower()
                for s in source_pool(self.app.cfg, db):
                    if ql in str(s.get("name", "")).lower() or ql in str(s.get("value", "")).lower():
                        sources.append(str(s["value"]))
            rows, total = db.list_page(
                status=status, q=q, page=page, per=20,
                account=account, unassigned=unassigned,
                source=source, kind=kind, sources=sources, sort=sort)
            source_counts = db.source_counts(
                status=status, q=q, account=account, unassigned=unassigned,
                sources=sources)
        finally:
            db.close()
        return self._send(200, {"ok": True, "total": total, "page": page,
                                "source_counts": source_counts,
                                "posts": [post_json(self.app.cfg, r, full=False) for r in rows]})

    def _patch_post(self, pid: int, body: dict):
        if not body:
            return self._err(400, "空请求体")
        db = self.app.db()
        try:
            row = db.get(pid)
            if not row:
                return self._err(404, "not found")
            fields = {}
            if "text" in body:
                text = str(body["text"] or "")
                if len(text) > 1000:
                    return self._err(400, "正文超过 1000 字")
                fields["text"] = text
            if "publish_section" in body:
                fields["publish_section"] = str(body["publish_section"] or "")[:40]
            if "account_uin" in body:
                u = str(body["account_uin"] or "").strip()
                if u and u not in self.app.accounts:
                    return self._err(400, f"未知账号 {u}")
                fields["account_uin"] = u
            if "media" in body:
                root = _media_root(self.app.cfg)
                paths = []
                for p in body["media"] or []:
                    rp = Path(p).resolve()
                    if root not in rp.parents and rp != root:
                        return self._err(400, f"非法媒体路径: {p}")
                    if not rp.is_file():
                        return self._err(400, f"图片不存在: {p}")
                    paths.append(str(rp))
                fields["local_media"] = json.dumps(paths, ensure_ascii=False)
            db.update_fields(pid, **fields)
        finally:
            db.close()
        return self._send(200, {"ok": True})

    def _post_action(self, pid: int, action: str, body: dict):
        db = self.app.db()
        try:
            row = db.get(pid)
            if not row:
                return self._err(404, "not found")

            if action == "approve":
                # 「通过」只进入共享「已通过」池，由发布台/频道扩展的一键排期再分配；
                # 不在这里直接占主频道排期位。
                if row.get("status") in ("scheduled", "publishing", "published",
                                         "deleting", "deleted"):
                    return self._err(409, f"当前状态 {row.get('status')}，不能重复通过")
                db.approve_to_pool(pid)
                return self._send(200, {"ok": True, "status": "approved",
                                        "in_pool": True})

            if action == "schedule_at":
                at = (body.get("at") or "").strip()
                if not at:
                    return self._err(400, "缺少时间")
                when = Planner(db, self.app.cfg).schedule_one(pid, at)
                return self._send(200, {"ok": True, "scheduled_at": when})

            if action == "reject":
                db.reject(pid)
                return self._send(200, {"ok": True})

            if action == "reset":
                db.reset(pid)
                return self._send(200, {"ok": True})

            if action == "publish":
                if row["status"] == "publishing":
                    return self._err(409, "正在发布中")
                queued = self.app.enqueue(pid)
                return self._send(200, {"ok": True, "queued": queued})

            if action == "dryrun":
                if row["status"] == "publishing":
                    return self._err(409, "正在发布中")
                queued = self.app.enqueue(pid, kind="dryrun")
                return self._send(200, {"ok": True, "queued": queued})

            if action == "delete":
                if row["status"] == "publishing":
                    return self._err(409, "正在发布中")
                if not row.get("target_feed_id"):
                    return self._err(400, "这条没有目标 feed id（不是本工具发布的），无法删除")
                if row["status"] == "deleted":
                    return self._err(409, "已经删过了")
                if row["status"] == "deleting":
                    return self._err(409, "正在删除中")
                queued = self.app.enqueue(pid, kind="delete")
                if not queued:
                    return self._err(409, "已在队列中")
                # 立刻离开「已发布」，避免删除期间还显示
                db.mark_deleting(pid)
                return self._send(200, {"ok": True, "queued": True})

            if action == "mark_deleted":
                db.mark_deleted(pid)
                return self._send(200, {"ok": True})

            if action == "violation":
                flag = body.get("violation")
                flag = True if flag is None else bool(flag)
                if flag:
                    db.set_violation(pid, str(body.get("reason") or "人工标记违规"),
                                     source="manual")
                else:
                    db.clear_violation(pid)
                return self._send(200, {"ok": True, "violation": 1 if flag else 0})
        finally:
            db.close()
        return self._err(400, "unknown action")

    # ---------- 静态 / 媒体 ----------
    def _static(self, name: str):
        p = (STATIC / name).resolve()
        if STATIC.resolve() not in p.parents and p.parent != STATIC.resolve():
            return self._err(403, "forbidden")
        if not p.is_file():
            return self._err(404, "not found")
        ctype = CTYPES.get(p.suffix.lower(), "application/octet-stream")
        self._send(200, p.read_bytes(), ctype)

    def _media(self, rel: str):
        rel = urllib.parse.unquote(rel)
        root = _media_root(self.app.cfg)
        p = (root / rel).resolve()
        if root not in p.parents or not p.is_file():
            return self._err(404, "not found")
        ctype = CTYPES.get(p.suffix.lower(), "application/octet-stream")
        size = p.stat().st_size

        # Range 支持：<video> 拖动进度条、部分浏览器分段加载都要 206
        rng = (self.headers.get("Range") or "").strip()
        if rng.startswith("bytes="):
            try:
                spec = rng[len("bytes="):].split(",")[0].strip()
                a, _, b = spec.partition("-")
                start = int(a) if a else 0
                end = int(b) if b else size - 1
                if start < 0 or start >= size or end < start:
                    raise ValueError
                end = min(end, size - 1)
                with p.open("rb") as f:
                    f.seek(start)
                    chunk = f.read(end - start + 1)
                return self._send(206, chunk, ctype, extra={
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes {start}-{end}/{size}",
                })
            except (ValueError, OSError):
                pass

        self._send(200, p.read_bytes(), ctype, extra={"Accept-Ranges": "bytes"})


def main(host: str | None = None, port: int | None = None) -> None:
    cfg = cfgmod.load()
    log_dir = Path(cfg["storage"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-5s %(name)s | %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(log_dir / "qq_feed.log",
                                                      encoding="utf-8")],
                        force=True)
    h = host or cfg["web"]["host"]
    p = int(port or cfg["web"]["port"])
    # 单实例锁：Windows 上 SO_REUSEADDR 可能允许重复绑定，用文件锁兜底，
    # 避免守护进程和开机自启同时拉起两个实例，各跑一遍 reflow。
    lock_path = Path(cfg["storage"]["db"]).resolve().parent / f".web_{p}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_f = open(lock_path, "a+")
    try:
        import msvcrt
        lock_f.seek(0)
        msvcrt.locking(lock_f.fileno(), msvcrt.LK_NBLCK, 1)
        lock_f.seek(0)
        lock_f.truncate()
        lock_f.write(str(os.getpid()) + chr(10))
        lock_f.flush()
    except Exception:
        print(f"[web] 已有实例在监听 {h}:{p}，本实例退出")
        return
    # 先占端口再初始化 App：重复启动的第二个实例会在这里直接失败退出，
    # 不会先跑一遍开机补排/reflow 把排期又推后一轮。
    srv = ThreadingHTTPServer((h, p), Handler)
    app = App(cfg)
    Handler.app = app
    print(f"[web] 发布管理台: http://{h}:{p}  (Ctrl+C 停止)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[web] 已停止")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
