# -*- coding: utf-8 -*-
"""合并记录定时排期（多账号）。

- 每个投递账号一份独立排期：开关、间隔、窗口、每日上限、轮换群、游标、下轮时间都按 uin 存；
- 内容归属：approved 记录带 account_uin，按账号各自排队；未归属的自动分给队列最短的号；
- 测试模式：merged_sched_self_<uin>=1 时投给该账号自己（私聊），验证通过后再发群。
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from . import merged_store as ms
from . import napcat

log = logging.getLogger("qq_feed.merged_sched")

DEFAULTS = {
    "enabled": False,
    "uin": "3372543343",
    "gap_minutes": 90,
    "jitter_minutes": 20,
    "window": ["12:30", "23:00"],
    "max_per_day": 6,
}
_TICK_LOCK = threading.Lock()


def _setting(db, base: str, uin: str, default: str = "") -> str:
    v = db.get_setting(f"{base}_{uin}", "")
    if v not in ("", None):
        return v
    v = db.get_setting(base, "")
    return default if v in ("", None) else v


def _write(db, base: str, uin: str, value) -> None:
    db.set_setting(f"{base}_{uin}", str(value))


def _default_uin(app) -> str:
    m = (app.cfg.get("merged") or {}).get("schedule") or {}
    return str(m.get("uin") or "")


def _enabled(db, app, uin: str, cfg_enabled: bool) -> bool:
    v = db.get_setting(f"merged_sched_enabled_{uin}", "")
    if v not in ("", None):
        return v == "1"
    if uin == _default_uin(app):
        g = db.get_setting("merged_sched_enabled", "")
        if g not in ("", None):
            return g == "1"
        return bool(cfg_enabled)
    return False


def _acc_get(db, base: str, app, uin: str, default: str = "") -> str:
    """按账号取设置：有 _uin 后缀就用；只有默认账号回退到全局键。"""
    v = db.get_setting(f"{base}_{uin}", "")
    if v not in ("", None):
        return v
    if uin == _default_uin(app):
        g = db.get_setting(base, "")
        if g not in ("", None):
            return g
    return default


def sched_uins(app) -> list[str]:
    """参与排期的投递账号：配置列表 + 已单独开启过的账号；署名号不能投递。"""
    m = (app.cfg.get("merged") or {}).get("schedule") or {}
    attr = str((app.cfg.get("merged") or {}).get("attribution_uin") or "")
    out: list[str] = []
    for x in (m.get("accounts") or []):
        u = str(x or "").strip()
        if u and u not in out:
            out.append(u)
    u = str(m.get("uin") or "").strip()
    if u and u not in out:
        out.insert(0, u)
    db = app.db()
    try:
        for r in db.conn.execute("SELECT k,v FROM settings WHERE k LIKE 'merged_sched_enabled_%'"):
            if str(r["v"]) == "1":
                u2 = r["k"][len("merged_sched_enabled_"):]
                if u2 and u2 not in out:
                    out.append(u2)
    finally:
        db.close()
    return [x for x in out if x and x != attr]


def cfg_of(app, uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    m = (app.cfg.get("merged") or {}).get("schedule") or {}
    out = dict(DEFAULTS)
    for k, v in m.items():
        if v is not None and k != "accounts":
            out[k] = v
    db = app.db()
    try:
        def as_int(base, dflt):
            v = _setting(db, base, uin, "")
            try:
                return int(v) if v not in ("", None) else int(dflt)
            except (TypeError, ValueError):
                return int(dflt)

        out["gap_minutes"] = as_int("sched_gap", out["gap_minutes"])
        out["jitter_minutes"] = as_int("sched_jitter", out["jitter_minutes"])
        out["max_per_day"] = as_int("sched_max", out["max_per_day"])
        # 仅当日生效的上限覆盖：settings sched_max_day_<uin> = "YYYY-MM-DD:N"
        day_override = _setting(db, "sched_max_day", uin, "")
        if day_override:
            try:
                day_s, val_s = str(day_override).split(":", 1)
                if day_s.strip() == ms.now_str()[:10]:
                    out["max_per_day"] = max(1, int(val_s))
            except (TypeError, ValueError):
                pass
        ws = _setting(db, "sched_win_start", uin, "")
        we = _setting(db, "sched_win_end", uin, "")
        if ws and we:
            out["window"] = [ws, we]
        out["self"] = db.get_setting(f"merged_sched_self_{uin}", "0") == "1"
        out["self_to"] = (db.get_setting(f"merged_sched_self_to_{uin}", "") or uin)
    finally:
        db.close()
    out["uin"] = uin
    return out


def _thumb(app, images) -> str:
    try:
        p = (images or [{}])[0].get("path")
        if not p:
            return ""
        root = Path(app.cfg["storage"]["media_dir"]).resolve()
        rel = Path(p).resolve().relative_to(root)
        return "/media/" + urllib.parse.quote(rel.as_posix())
    except Exception:
        return ""


def _brief(app, row, gmap=None, ginfo=None, is_self=False) -> dict:
    try:
        imgs = json.loads(row["images_json"] or "[]")
    except Exception:
        imgs = []
    tid = str(row["target_id"] or "")
    keys = row.keys()
    gid = "" if is_self else tid
    gi = (ginfo or {}).get(gid) or {}
    return {
        "id": row["id"],
        "sender": row["sender"] or "",
        "title": row["title"] or "",
        "images": len(imgs),
        "thumb": _thumb(app, imgs),
        "sent_at": row["sent_at"] or "",
        "account": (row["account_uin"] if "account_uin" in keys else "") or "",
        "group": (gmap or {}).get(tid) or tid,
        "group_id": gid if gid.isdigit() else "",
        "group_member_count": int(gi.get("member_count") or 0),
    }


def _hhmm(s: str) -> tuple[int, int]:
    try:
        h, m = str(s).split(":")
        return int(h), int(m)
    except Exception:
        return 9, 30


def allowed_groups(app, uin: str) -> list[dict]:
    db = app.db()
    try:
        try:
            groups = json.loads(db.get_setting(f"groups_{uin}", "") or "[]")
        except Exception:
            groups = []
        try:
            disabled = set(json.loads(db.get_setting(f"disabled_groups_{uin}", "") or "[]"))
        except Exception:
            disabled = set()
    finally:
        db.close()
    if not groups:
        try:
            ob = napcat.client(app.cfg, timeout=10)
            raw = ob.call("get_group_list") or []
            groups = [{"id": str(g.get("group_id")), "name": g.get("group_name") or "",
                       "member_count": int(g.get("member_count") or 0)} for g in raw]
        except Exception as e:
            log.warning("拉取群列表失败: %s", e)
            groups = []
    out = [g for g in groups if str(g.get("id")) not in disabled and str(g.get("id"))]
    out.sort(key=lambda g: (-(g.get("member_count") or 0), str(g.get("id"))))
    return out


def _window_bounds(cfg) -> tuple[datetime, datetime]:
    now = datetime.now()
    sh, sm = _hhmm(cfg["window"][0] if cfg.get("window") else "12:30")
    eh, em = _hhmm(cfg["window"][1] if cfg.get("window") else "23:00")
    return (now.replace(hour=sh, minute=sm, second=0, microsecond=0),
            now.replace(hour=eh, minute=em, second=0, microsecond=0))


def _today_count(db, uin: str) -> int:
    today = ms.now_str()[:10]
    row = db.conn.execute(
        "SELECT COUNT(*) c FROM merged_deliveries WHERE target_type='group' "
        "AND account_uin=? AND sent_at LIKE ?",
        (uin, today + "%")).fetchone()
    return int(row["c"] if row else 0)


# 排期选记录优先级：已通过（approved）记录里
# 1) 从未发过任何群的优先；2) 已发群数少的优先；
# 3) 同群数优先「最新通过」的（reviewed_at 倒序、id 倒序，对齐 /merged 已通过列表），
#    让刚通过的合并消息优先投递，而不是老记录反复重试。
_RECORD_ORDER_SQL = (
    "(SELECT COUNT(DISTINCT d.target_id) FROM merged_deliveries d "
    " WHERE d.record_id=r.id AND d.target_type='group') ASC, "
    "COALESCE(r.reviewed_at,'') DESC, "
    "r.id DESC"
)
_OVERDUE_GRACE_SECONDS = 180


def pick_record_id(db, uin: str) -> int | None:
    """按优先级选该账号队列里的下一条 approved 记录 id。

    未发过任何群 → 已发群数少 → 最新通过（reviewed_at/id 倒序）。
    """
    row = db.conn.execute(
        "SELECT r.id FROM merged_records r WHERE r.status='approved' AND "
        "(r.account_uin=? OR r.account_uin IS NULL OR r.account_uin='') "
        f"ORDER BY {_RECORD_ORDER_SQL} LIMIT 1", (uin,)).fetchone()
    return int(row["id"]) if row else None


def pick_group_for_record(db, groups: list[dict], cursor: int,
                          record_id: int) -> tuple[dict | None, int]:
    """按现有游标轮换顺序，优先选该记录没发过的群；全发过则选最久没发过的群。"""
    n = len(groups)
    if not n:
        return None, -1
    order = [(int(cursor or 0) + i) % n for i in range(n)]
    rows = db.conn.execute(
        "SELECT target_id, MAX(sent_at) last_at FROM merged_deliveries "
        "WHERE record_id=? AND target_type='group' GROUP BY target_id",
        (int(record_id),)).fetchall()
    hist = {str(r["target_id"]): (r["last_at"] or "") for r in rows}
    for idx in order:
        gid = str(groups[idx].get("id"))
        if gid not in hist:
            return groups[idx], idx
    best_idx, best_key = None, None
    for pos, idx in enumerate(order):
        gid = str(groups[idx].get("id"))
        key = (hist.get(gid, ""), pos)
        if best_key is None or key < best_key:
            best_key, best_idx = key, idx
    return groups[best_idx], best_idx


def snapshot(app, uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    cfg = cfg_of(app, uin)
    db = app.db()
    try:
        enabled = _enabled(db, app, uin, cfg["enabled"])
        next_at = float(_acc_get(db, "merged_sched_next", app, uin, "0") or 0)
        cursor = int(db.get_setting(f"merged_sched_cursor_{uin}", "0") or 0)
        last = _acc_get(db, "merged_sched_last", app, uin, "") or ""
        last_err = _acc_get(db, "merged_sched_error", app, uin, "") or ""
        last_msg = _acc_get(db, "merged_sched_last_msg", app, uin, "") or ""
        today_n = _today_count(db, uin)
        fail_since = float(_acc_get(db, "merged_sched_fail_since", app, uin, "0") or 0)
        now_ts = time.time()
        win_s, win_e = _window_bounds(cfg)
        in_window = win_s <= datetime.fromtimestamp(now_ts) <= win_e
        overdue_kind = ""
        overdue_since = 0.0
        if (enabled and in_window and int(cfg["max_per_day"]) > 0
                and today_n < int(cfg["max_per_day"])):
            if last_err:
                overdue_kind = "error"
                overdue_since = fail_since or (
                    next_at if next_at and next_at <= now_ts else now_ts)
            elif next_at and now_ts > next_at + _OVERDUE_GRACE_SECONDS:
                overdue_kind = "missed"
                overdue_since = next_at
        qcond = "r.status='approved' AND (r.account_uin=? OR r.account_uin IS NULL OR r.account_uin='')"
        nrow = db.conn.execute(
            "SELECT r.id,r.sender,r.title,r.card_msg_id,r.images_json,r.sent_at,"
            "r.target_id,r.account_uin "
            f"FROM merged_records r WHERE {qcond} ORDER BY {_RECORD_ORDER_SQL} LIMIT 1",
            (uin,)).fetchone()
        rows = db.conn.execute(
            "SELECT r.id,r.sender,r.title,r.card_msg_id,r.images_json,"
            "d.sent_at,d.target_id,r.account_uin "
            "FROM merged_deliveries d JOIN merged_records r ON r.id=d.record_id "
            "WHERE d.target_type='group' AND d.account_uin=? "
            "ORDER BY d.sent_at DESC, d.id DESC LIMIT 6", (uin,)).fetchall()
        qrow = db.conn.execute(
            f"SELECT COUNT(*) c FROM merged_records r WHERE {qcond}", (uin,)).fetchone()
        queue_n = int(qrow["c"] if qrow else 0)
        acc_rows = [{"uin": u, "enabled": _enabled(db, app, u, cfg["enabled"])}
                    for u in uins]
        gstats = ms.delivery_stats_by_target(str(db.path))
    finally:
        db.close()
    if cfg.get("self"):
        group = {"id": cfg["self_to"], "name": "自己（测试）", "member_count": 0}
        groups = []
        gi = -1
        gmap = {cfg["self_to"]: "自己（测试）"}
        ginfo = {}
    else:
        groups = allowed_groups(app, uin)
        group = groups[cursor % len(groups)] if groups else None
        gi = (cursor % len(groups)) if groups else -1
        gmap = {str(x.get("id")): (x.get("name") or str(x.get("id"))) for x in groups}
        ginfo = {str(x.get("id")): x for x in groups}
    return {
        "enabled": enabled,
        "uin": uin,
        "accounts": acc_rows,
        "self": bool(cfg.get("self")),
        "self_to": cfg.get("self_to") or uin,
        "next_at": next_at,
        "next_text": datetime.fromtimestamp(next_at).strftime("%m-%d %H:%M") if next_at else "",
        "cursor": cursor,
        "group": group,
        "group_count": len(groups),
        "today": today_n,
        "queue": queue_n,
        "max_per_day": int(cfg["max_per_day"]),
        "gap_minutes": int(cfg["gap_minutes"]),
        "jitter_minutes": int(cfg["jitter_minutes"]),
        "window": cfg["window"],
        "last": last,
        "last_msg": last_msg,
        "last_error": last_err,
        "overdue": bool(overdue_kind),
        "overdue_kind": overdue_kind,
        "overdue_since": int(overdue_since) if overdue_since else 0,
        "overdue_seconds": int(max(0, time.time() - overdue_since)) if overdue_kind else 0,
        "overdue_grace_seconds": _OVERDUE_GRACE_SECONDS,
        "next_record": (_brief(app, nrow, gmap, ginfo, bool(cfg.get("self")))
                        if nrow else None),
        "recent": [_brief(app, x, gmap, ginfo, bool(cfg.get("self"))) for x in rows],
        "current_index": gi,
        "groups": [{"id": str(x.get("id")), "name": x.get("name") or "",
                    "member_count": int(x.get("member_count") or 0),
                    "delivered_records": int((gstats.get(str(x.get("id"))) or {}).get("delivered_records") or 0),
                    "last_delivered_at": (gstats.get(str(x.get("id"))) or {}).get("last_delivered_at") or ""}
                   for x in groups],
    }


def set_enabled(app, on: bool, uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    attr = str((app.cfg.get("merged") or {}).get("attribution_uin") or "")
    if on and uin == attr:
        return {"ok": False, "error": f"{uin} 是署名专用账号，不能用于排期投递"}
    db = app.db()
    try:
        db.set_setting(f"merged_sched_enabled_{uin}", "1" if on else "0")
        _write(db, "merged_sched_next", uin, int(time.time()) if on else 0)
        if on:
            _write(db, "merged_sched_error", uin, "")
            _write(db, "merged_sched_fail_since", uin, "")
    finally:
        db.close()
    return {"ok": True, "schedule": snapshot(app, uin)}


def _plan_next(db, cfg, from_ts: float | None = None) -> float:
    uin = str(cfg["uin"])
    base = from_ts or time.time()
    gap = max(1, int(cfg["gap_minutes"])) * 60
    jitter = max(0, int(cfg["jitter_minutes"])) * 60
    ts = base + gap + random.randint(-jitter, jitter) if jitter else base + gap
    win_s, win_e = _window_bounds(cfg)
    t = datetime.fromtimestamp(ts)
    if t < win_s:
        t = win_s
    elif t > win_e:
        t = win_s + timedelta(days=1)
    ts = t.timestamp()
    _write(db, "merged_sched_next", uin, int(ts))
    return ts


def assign_record(app, rid: int) -> str | None:
    """把一条已通过记录分给当前队列最短的排期账号。"""
    uins = sched_uins(app)
    if not uins:
        return None
    db = app.db()
    try:
        best = None
        for u in uins:
            n = db.conn.execute(
                "SELECT COUNT(*) c FROM merged_records WHERE status='approved' AND account_uin=?",
                (u,)).fetchone()["c"]
            if best is None or n < best[0]:
                best = (n, u)
        if not best:
            return None
        db.conn.execute(
            "UPDATE merged_records SET account_uin=? WHERE id=? AND "
            "(account_uin IS NULL OR account_uin='')", (best[1], rid))
        db.conn.commit()
        return best[1]
    finally:
        db.close()


def backfill_assign(app) -> int:
    try:
        ms.ensure_schema(app.cfg["storage"]["db"])
    except Exception:
        log.exception("合并表结构检查失败")
    db = app.db()
    try:
        rows = db.conn.execute(
            "SELECT id FROM merged_records WHERE status='approved' AND "
            "(account_uin IS NULL OR account_uin='') ORDER BY id ASC").fetchall()
    finally:
        db.close()
    n = 0
    for r in rows:
        if assign_record(app, int(r["id"])):
            n += 1
    return n


def _tick_one(app, uin: str, force: bool = False) -> dict:
    cfg = cfg_of(app, uin)
    db = app.db()
    try:
        enabled = _enabled(db, app, uin, cfg["enabled"])
        if not enabled and not force:
            return {"ok": False, "uin": uin, "skipped": "disabled"}
        now = time.time()
        if napcat.op_busy():
            # MOD 群发正在占用便携 QQ（217 → 337），本轮让路，30 秒后再试
            _write(db, "merged_sched_next", uin, int(now + 30))
            return {"ok": False, "uin": uin, "skipped": "onebot_busy"}
        win_s, win_e = _window_bounds(cfg)
        if not force:
            next_at = float(_acc_get(db, "merged_sched_next", app, uin, "0") or 0)
            if next_at and now < next_at:
                return {"ok": False, "uin": uin, "skipped": "not_due", "next_at": next_at}
            nt = datetime.fromtimestamp(now)
            if nt < win_s:
                _write(db, "merged_sched_next", uin, int(win_s.timestamp()) + 5)
                return {"ok": False, "uin": uin, "skipped": "outside_window"}
            if nt > win_e:
                _write(db, "merged_sched_next", uin,
                       int((win_s + timedelta(days=1)).timestamp()) + 5)
                return {"ok": False, "uin": uin, "skipped": "outside_window"}
            if _today_count(db, uin) >= int(cfg["max_per_day"]):
                _write(db, "merged_sched_next", uin, int((win_s + timedelta(days=1)).timestamp()))
                return {"ok": False, "uin": uin, "skipped": "daily_quota"}
            act = float(db.get_setting("merged_last_activity", "0") or 0)
            if act and now - act < 120:
                _write(db, "merged_sched_next", uin, int(now + 120))
                return {"ok": False, "uin": uin, "skipped": "recent_activity"}

        cursor = int(db.get_setting(f"merged_sched_cursor_{uin}", "0") or 0)
        groups = [] if cfg.get("self") else allowed_groups(app, uin)
        dry = db.get_setting("merged_sched_dry", "0") == "1"
        fail_since = float(_acc_get(db, "merged_sched_fail_since", app, uin, "0") or 0)
    finally:
        db.close()

    if not cfg.get("self") and not groups:
        return {"ok": False, "uin": uin, "skipped": "no_groups"}

    from . import merged_web

    auto_rejected: list[int] = []
    for _try in range(30):
        db = app.db()
        try:
            rid = pick_record_id(db, uin)
            if rid is None:
                g = None
            elif cfg.get("self"):
                g = {"id": cfg.get("self_to") or uin, "name": "自己（测试）"}
            else:
                g, _pick_idx = pick_group_for_record(db, groups, cursor, rid)
        finally:
            db.close()
        if rid is None:
            res_skip = {"ok": False, "uin": uin, "skipped": "no_records"}
            if auto_rejected:
                res_skip["auto_rejected"] = auto_rejected
            return res_skip
        gid = str(g.get("id")) if g else ""
        ttype = "self" if cfg.get("self") else "group"

        if dry:
            log.info("[dry] %s 排期将投递 record=%s -> %s(%s)", uin, rid, g.get("name"), gid)
            dbx = app.db()
            try:
                _write(dbx, "merged_sched_last_msg", uin, f"[dry] #{rid} → {g.get('name') or gid}")
                _write(dbx, "merged_sched_next", uin, int(time.time() + 60))
            finally:
                dbx.close()
            return {"ok": True, "dry": True, "uin": uin, "rid": rid, "group": gid,
                    "group_name": g.get("name") or ""}

        if not napcat.begin_op(f"merged_{uin}", wait=0, ttl=300):
            db = app.db()
            try:
                _write(db, "merged_sched_next", uin, int(time.time() + 30))
            finally:
                db.close()
            return {"ok": False, "uin": uin, "skipped": "onebot_busy", "rid": rid}
        log.info("%s 排期投递 record=%s -> %s(%s)", uin, rid, g.get("name"), gid)
        try:
            res = merged_web._send_one(app, rid, {"send_uin": uin, "target_type": ttype,
                                                  "target_id": gid, "_from_sched": True})
        finally:
            napcat.end_op(f"merged_{uin}")
        err = str(res.get("error") or "")
        # 纯视频/无有效图片记录永远发不出去：自动标 rejected 并继续尝试下一条，
        # 否则队首一条坏记录会把整个合并排期卡死（每 10 分钟重试同一条）。
        if not res.get("ok") and "没有有效图片" in err:
            db = app.db()
            try:
                db.conn.execute(
                    "UPDATE merged_records SET status='rejected', reject_reason=?, error=? "
                    "WHERE id=?", ("纯视频/无有效图片，无法投递（自动跳过）", err, rid))
                db.conn.commit()
                _write(db, "merged_sched_last_msg", uin,
                       f"自动跳过 #{rid}：没有有效图片")
                _write(db, "merged_sched_error", uin, "")
            finally:
                db.close()
            log.warning("%s 合并排期自动跳过 record=%s -> %s：%s",
                        uin, rid, g.get("name"), err)
            auto_rejected.append(rid)
            continue

        db = app.db()
        try:
            if res.get("ok"):
                db.conn.execute(
                    "UPDATE merged_records SET account_uin=? WHERE id=? AND "
                    "(account_uin IS NULL OR account_uin='')", (uin, rid))
                db.conn.commit()
                if not cfg.get("self"):
                    _write(db, "merged_sched_cursor", uin, cursor + 1)
                _write(db, "merged_sched_last", uin, ms.now_str())
                _write(db, "merged_sched_last_msg", uin, f"#{rid} → {g.get('name') or gid}")
                _write(db, "merged_sched_error", uin, "")
                _write(db, "merged_sched_fail_since", uin, "")
                _plan_next(db, cfg)
            else:
                db.conn.execute("UPDATE merged_records SET status='approved' WHERE id=? AND status='failed'",
                                (rid,))
                db.conn.commit()
                _write(db, "merged_sched_error", uin, str(res.get("error") or "")[:300])
                if not fail_since:
                    _write(db, "merged_sched_fail_since", uin, int(time.time()))
                _write(db, "merged_sched_next", uin, int(time.time() + 600))
        finally:
            db.close()
        out = {"ok": bool(res.get("ok")), "uin": uin, "rid": rid, "group": gid, "result": res}
        if auto_rejected:
            out["auto_rejected"] = auto_rejected
        return out
    return {"ok": False, "uin": uin, "skipped": "too_many_unsendable",
            "auto_rejected": auto_rejected}


def tick(app, force: bool = False, uin: str | None = None) -> dict:
    if not _TICK_LOCK.acquire(blocking=False):
        return {"ok": False, "skipped": "busy"}
    try:
        uins = [uin] if uin else sched_uins(app)
        results = []
        for u in uins:
            try:
                results.append(_tick_one(app, str(u), force))
            except Exception as e:
                log.exception("排期 %s 异常", u)
                results.append({"ok": False, "uin": str(u), "error": str(e)})
        done = [r for r in results if r.get("ok") and not r.get("dry")]
        return {"ok": bool(done), "results": results}
    finally:
        _TICK_LOCK.release()


def set_config(app, body: dict, uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    db = app.db()
    try:
        for key, skey in (("gap_minutes", "sched_gap"), ("jitter_minutes", "sched_jitter"),
                          ("max_per_day", "sched_max")):
            if body.get(key) not in (None, ""):
                _write(db, skey, uin, int(body[key]))
        if body.get("window_start"):
            _write(db, "sched_win_start", uin, body["window_start"])
        if body.get("window_end"):
            _write(db, "sched_win_end", uin, body["window_end"])
        cfg = cfg_of(app, uin)
        if _enabled(db, app, uin, cfg["enabled"]):
            _plan_next(db, cfg)
    finally:
        db.close()
    return {"ok": True, "schedule": snapshot(app, uin)}


def set_self_test(app, on: bool, uin: str | None = None, to_uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    db = app.db()
    try:
        db.set_setting(f"merged_sched_self_{uin}", "1" if on else "0")
        if to_uin:
            db.set_setting(f"merged_sched_self_to_{uin}", str(to_uin))
        if on:
            _write(db, "merged_sched_next", uin, int(time.time()))
    finally:
        db.close()
    return {"ok": True, "schedule": snapshot(app, uin)}


def move_cursor(app, delta: int = 0, reset: bool = False, uin: str | None = None) -> dict:
    uins = sched_uins(app)
    uin = str(uin or (uins[0] if uins else ""))
    groups = allowed_groups(app, uin)
    db = app.db()
    try:
        cur = 0 if reset else int(db.get_setting(f"merged_sched_cursor_{uin}", "0") or 0) + int(delta)
        if groups:
            cur %= len(groups)
        db.set_setting(f"merged_sched_cursor_{uin}", str(cur))
    finally:
        db.close()
    return {"ok": True, "schedule": snapshot(app, uin)}


def run_now(app, uin: str | None = None) -> dict:
    return tick(app, force=True, uin=uin)


def start(app) -> None:
    def loop():
        time.sleep(20)
        try:
            n = backfill_assign(app)
            if n:
                log.info("合并排期：给 %s 条已通过记录分配了投递账号", n)
        except Exception:
            log.exception("合并排期初始分配失败")
        while True:
            try:
                tick(app)
            except Exception:
                log.exception("合并排期线程异常")
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="merged-sched").start()
