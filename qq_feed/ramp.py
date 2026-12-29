# -*- coding: utf-8 -*-
"""发帖扩容爬坡 + 风控熔断。

- 档位：stages [8,10,12,14,16]，每档满 days_per_stage 个有发布产出的运营日后晋级；
- 风控事件：publish_fail(当日≥2)、login_out/captcha/platform_limit(单次)；
- 触发后：回退一档 + 暂停 pause_hours（默认 24h）+ 冻结爬坡（hold），需人工「继续爬坡」；
- 状态存 settings.publish_ramp，事件存 publish_risk_events。
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta

from . import opday

log = logging.getLogger("qq_feed.ramp")

FMT = "%Y-%m-%d %H:%M:%S"
DEFAULTS = {
    "enabled": True,
    "stages": [8, 10, 12, 14, 16],
    "days_per_stage": 2,
    "pause_hours": 24,
}
STATE_KEY = "publish_ramp"
PAUSE_KEY = "publish_pause_until"
DAILY_POSTS_KEY = "publish_daily_posts"   # 控制台「每日发布数量」自定义覆盖（1..500）；空=按档位/账号额度自动
DEDUPE_SECONDS = 600
HISTORY_MAX = 50

LIMIT_WORDS = re.compile(r"频繁|限制|封禁|违规|稍后再试|操作过快|异常操作")
CHALLENGE_WORDS = re.compile(r"gcaptcha|TEO|验证码|滑块|安全验证|人机验证|captcha", re.I)


def ramp_cfg(cfg: dict) -> dict:
    r = dict(DEFAULTS)
    raw = (cfg.get("publish") or {}).get("ramp") or {}
    for k, v in raw.items():
        if v is not None:
            r[k] = v
    try:
        r["stages"] = [int(x) for x in (r.get("stages") or DEFAULTS["stages"])]
    except Exception:
        r["stages"] = list(DEFAULTS["stages"])
    r["days_per_stage"] = max(1, int(r.get("days_per_stage") or 2))
    r["pause_hours"] = max(1, int(r.get("pause_hours") or 24))
    r["enabled"] = bool(r.get("enabled", True))
    return r


def _now_str() -> str:
    return datetime.now().strftime(FMT)


def get_state(store, cfg: dict, rcfg: dict | None = None) -> dict:
    rcfg = rcfg or ramp_cfg(cfg)
    stages = rcfg["stages"] or [int((cfg.get("publish") or {}).get("daily_target") or 8)]
    raw = store.get_setting(STATE_KEY, "")
    st: dict | None = None
    if raw:
        try:
            st = json.loads(raw)
        except Exception:
            st = None
    if not isinstance(st, dict):
        now = _now_str()
        st = {
            "stage": 0,
            "stages": stages,
            "target": stages[0],
            "stage_started_op_day": opday.op_day_str(),
            "stage_started_at": now,
            "days_in_stage": 0,
            "completed": False,
            "hold": False,
            "history": [{"at": now, "from": stages[0], "to": stages[0],
                         "reason": "初始化爬坡（起始档）"}],
        }
        save_state(store, st)
    st["stages"] = stages
    st.setdefault("history", [])
    st.setdefault("hold", False)
    st.setdefault("completed", False)
    st.setdefault("days_in_stage", 0)
    st.setdefault("target", stages[min(int(st.get("stage") or 0), len(stages) - 1)])
    st.setdefault("stage_started_at", _now_str())
    st.setdefault("stage_started_op_day", opday.op_day_str())
    return st


def save_state(store, st: dict) -> None:
    if len(st.get("history") or []) > HISTORY_MAX:
        st["history"] = st["history"][-HISTORY_MAX:]
    store.set_setting(STATE_KEY, json.dumps(st, ensure_ascii=False))


def daily_posts_override(store) -> int:
    """控制台手动设置的「每日发布条数」（0=未设置，走档位/账号额度自动）。"""
    if store is None:
        return 0
    try:
        v = int(str(store.get_setting(DAILY_POSTS_KEY, "") or "0").strip() or 0)
    except (TypeError, ValueError):
        return 0
    return v if 1 <= v <= 500 else 0


def effective_target(store, cfg: dict) -> int:
    """Planner 使用的有效日目标：优先控制台自定义条数，其次爬坡档位。"""
    ov = daily_posts_override(store)
    if ov > 0:
        return ov
    pub = cfg.get("publish") or {}
    base = int(pub.get("daily_target") or 0)
    rcfg = ramp_cfg(cfg)
    if not rcfg["enabled"]:
        return base
    st = get_state(store, cfg, rcfg)
    return int(st.get("target") or base or 8)


def pause_until(store) -> float:
    try:
        return float(store.get_setting(PAUSE_KEY, "0") or 0)
    except (TypeError, ValueError):
        return 0.0


def pause_remaining(store) -> int:
    return max(0, int(pause_until(store) - time.time()))


def _good_days(store, st: dict, window) -> int:
    """档位开始以来，实际有发布产出的完整运营日数量。"""
    start_s = str(st.get("stage_started_op_day") or "")
    try:
        start = datetime.strptime(start_s, "%Y-%m-%d").date()
    except ValueError:
        return 0
    cur = opday.op_day_now()
    n = 0
    d = start
    while d < cur:
        ds = d.strftime("%Y-%m-%d")
        try:
            if store.count_today(ds, window=window) > 0:
                n += 1
        except Exception:
            pass
        d += timedelta(days=1)
    return n


def _risk_events_since(store, ts: str, limit: int = 1) -> list[dict]:
    try:
        rows = store.risk_events(limit=limit)
    except Exception:
        return []
    return [r for r in rows if str(r.get("ts") or "") >= ts]


def tick_advance(store, cfg: dict) -> dict:
    """调度线程周期调用：满观察期且无风控事件则自动晋级一档。"""
    rcfg = ramp_cfg(cfg)
    if not rcfg["enabled"]:
        return {"advanced": False, "reason": "disabled"}
    st = get_state(store, cfg, rcfg)
    if st.get("hold"):
        return {"advanced": False, "reason": "hold"}
    if st.get("completed"):
        return {"advanced": False, "reason": "completed"}
    if time.time() < pause_until(store):
        return {"advanced": False, "reason": "paused"}
    days = _good_days(store, st, None)
    if days != int(st.get("days_in_stage") or 0):
        st["days_in_stage"] = days
        save_state(store, st)
    if days < rcfg["days_per_stage"]:
        return {"advanced": False, "reason": "observing", "days": days}
    if _risk_events_since(store, str(st.get("stage_started_at") or "")):
        return {"advanced": False, "reason": "recent_risk"}
    stages = st["stages"]
    idx = int(st.get("stage") or 0)
    now = _now_str()
    if idx >= len(stages) - 1:
        st["completed"] = True
        save_state(store, st)
        return {"advanced": False, "reason": "max_stage"}
    old = int(st.get("target") or stages[idx])
    st["stage"] = idx + 1
    st["target"] = stages[idx + 1]
    st["stage_started_op_day"] = opday.op_day_str()
    st["stage_started_at"] = now
    st["days_in_stage"] = 0
    st["history"].append({"at": now, "from": old, "to": stages[idx + 1],
                          "reason": f"{days} 个运营日无风控，自动晋级"})
    save_state(store, st)
    log.warning("发帖爬坡晋级：%s → %s 条/日（stage %s）", old, stages[idx + 1], st["stage"])
    return {"advanced": True, "from": old, "to": stages[idx + 1], "stage": st["stage"]}


def _rollback_inplace(store, cfg: dict, rcfg: dict, st: dict, reason: str,
                      pause: bool, hold: bool = True) -> dict:
    stages = st["stages"]
    idx = int(st.get("stage") or 0)
    old = int(st.get("target") or stages[idx])
    if idx > 0:
        st["stage"] = idx - 1
    st["target"] = stages[max(0, int(st.get("stage") or 0))]
    now = _now_str()
    st["stage_started_op_day"] = opday.op_day_str()
    st["stage_started_at"] = now
    st["days_in_stage"] = 0
    st["completed"] = False
    if hold:
        st["hold"] = True
    st["history"].append({"at": now, "from": old, "to": st["target"], "reason": reason})
    save_state(store, st)
    if pause:
        until = int(time.time() + rcfg["pause_hours"] * 3600)
        store.set_setting(PAUSE_KEY, str(until))
    log.warning("发帖爬坡回退：%s → %s 条/日（%s，暂停=%s）", old, st["target"], reason, pause)
    return {"from": old, "to": st["target"], "stage": st["stage"],
            "paused_until": int(pause_until(store)) if pause else 0}


INFRA_WORDS = re.compile(
    r"找不到编辑器|no_editor|编辑器|页面未就绪|TimeoutError|timeout|ERR_|net::|"
    r"浏览器启动失败|打开首页失败|Target page|TargetClosed|browser has been closed|"
    r"Locator\.click|retcode=250000|服务器错误|请求失败|稍后重试|no-confirmation|"
    r"点击发表按钮失败|no_publish_btn|ERR_CONNECTION", re.I)


def classify_failure(detail: str) -> str:
    """把发布失败文本归类：captcha / platform_limit / infra_fail / publish_fail。

    infra_fail = 页面没加载出来/超时这类基础设施问题，只重试、不触发风控熔断，
    避免自家页面加载失败把整个发帖停 24h。
    """
    s = str(detail or "")
    if CHALLENGE_WORDS.search(s):
        return "captcha"
    if LIMIT_WORDS.search(s):
        return "platform_limit"
    if INFRA_WORDS.search(s):
        return "infra_fail"
    return "publish_fail"


def _dedupe_hit(store, kind: str, account: str) -> bool:
    since = (datetime.now() - timedelta(seconds=DEDUPE_SECONDS)).strftime(FMT)
    try:
        return store.recent_risk_event(kind, account, since) is not None
    except Exception:
        return False


def record_risk(store, cfg: dict, kind: str, account: str = "",
                detail: str = "") -> dict:
    """记录风控事件；达到阈值则回退一档 + 暂停。返回处理结果。"""
    rcfg = ramp_cfg(cfg)
    st = get_state(store, cfg, rcfg)
    now_ts = time.time()
    if now_ts < pause_until(store):
        return {"ignored": True, "reason": "already_paused"}
    if _dedupe_hit(store, kind, account or ""):
        return {"ignored": True, "reason": "dedupe"}
    stage = int(st.get("stage") or 0)
    store.add_risk_event(kind, detail, account or "", stage)
    if not rcfg["enabled"]:
        return {"recorded": True, "triggered": False, "reason": "ramp_disabled"}
    if kind in ("infra_fail", "login_out"):
        # 基础设施/页面加载失败、账号掉线/票据过期：记录但不熔断、不暂停。
        # 登录恢复（重新扫码）后调度器自动继续，避免明明已登录却被 24h 暂停卡住。
        return {"recorded": True, "triggered": False, "kind": kind,
                "reason": "recoverable"}
    immediate = kind in ("captcha", "platform_limit")
    threshold = 1 if immediate else 2
    today = opday.op_day_str()
    # 同一运营日累计次数按全账号合计（PRD：发布失败 ≥2 次）
    cnt = store.count_risk_events(today, kind)
    if cnt < threshold:
        return {"recorded": True, "triggered": False, "kind": kind, "count_today": cnt}
    reason = f"{kind} 触发风控熔断（{detail or account or ''}）"[:200]
    res = _rollback_inplace(store, cfg, rcfg, st, reason, pause=True, hold=True)
    return {"recorded": True, "triggered": True, "kind": kind, **res}


def manual_advance(store, cfg: dict) -> dict:
    rcfg = ramp_cfg(cfg)
    st = get_state(store, cfg, rcfg)
    stages = st["stages"]
    idx = int(st.get("stage") or 0)
    old = int(st.get("target") or stages[idx])
    if idx >= len(stages) - 1:
        st["completed"] = True
        save_state(store, st)
        return {"ok": True, "changed": False, "reason": "max_stage", "target": old}
    now = _now_str()
    st["stage"] = idx + 1
    st["target"] = stages[idx + 1]
    st["stage_started_op_day"] = opday.op_day_str()
    st["stage_started_at"] = now
    st["days_in_stage"] = 0
    st["completed"] = False
    st["history"].append({"at": now, "from": old, "to": stages[idx + 1],
                          "reason": "手动晋级"})
    save_state(store, st)
    return {"ok": True, "changed": True, "from": old, "to": stages[idx + 1],
            "stage": st["stage"]}


def manual_rollback(store, cfg: dict, pause: bool = False) -> dict:
    rcfg = ramp_cfg(cfg)
    st = get_state(store, cfg, rcfg)
    res = _rollback_inplace(store, cfg, rcfg, st, "手动回退", pause=pause, hold=True)
    return {"ok": True, **res}


def resume(store, cfg: dict) -> dict:
    """暂停到期后人工点「继续爬坡」：解除 hold、清暂停、重置 2 天观察期。"""
    rcfg = ramp_cfg(cfg)
    st = get_state(store, cfg, rcfg)
    now = _now_str()
    old_hold = bool(st.get("hold"))
    st["hold"] = False
    st["stage_started_op_day"] = opday.op_day_str()
    st["stage_started_at"] = now
    st["days_in_stage"] = 0
    st["history"].append({"at": now, "from": st["target"], "to": st["target"],
                          "reason": "人工继续爬坡（重置观察期）"})
    save_state(store, st)
    store.set_setting(PAUSE_KEY, "0")
    return {"ok": True, "was_hold": old_hold, "target": int(st.get("target") or 0)}


def reset_ramp(store, cfg: dict) -> dict:
    rcfg = ramp_cfg(cfg)
    stages = rcfg["stages"]
    now = _now_str()
    st = {
        "stage": 0, "stages": stages, "target": stages[0],
        "stage_started_op_day": opday.op_day_str(), "stage_started_at": now,
        "days_in_stage": 0, "completed": False, "hold": False,
        "history": [{"at": now, "from": stages[0], "to": stages[0],
                     "reason": "手动重置爬坡"}],
    }
    save_state(store, st)
    store.set_setting(PAUSE_KEY, "0")
    return {"ok": True, "target": stages[0]}


def inventory_days(store, target: int) -> float:
    try:
        now = _now_str()
        c = store.conn.execute(
            "SELECT COUNT(*) c FROM posts WHERE status='scheduled' AND scheduled_at>=?",
            (now,)).fetchone()["c"]
        return round(float(c) / max(1, int(target)), 1)
    except Exception:
        return 0.0


def summary(store, cfg: dict) -> dict:
    from . import config as cfgmod
    rcfg = ramp_cfg(cfg)
    st = get_state(store, cfg, rcfg)
    days = _good_days(store, st, None)
    try:
        store.prune_risk_events(90)
    except Exception:
        pass
    events = store.risk_events(limit=20)
    pu = int(pause_until(store))
    target = int(st.get("target") or 0)
    caps = sum(a["max_per_day"] for a in cfgmod.accounts(cfg) if a["enabled"])
    return {
        "enabled": rcfg["enabled"],
        "stage": int(st.get("stage") or 0),
        "stage_count": len(st["stages"]),
        "stages": st["stages"],
        "target": target,
        "effective_target": min(target, caps) if target else target,
        "days_in_stage": days,
        "days_per_stage": rcfg["days_per_stage"],
        "completed": bool(st.get("completed")),
        "hold": bool(st.get("hold")),
        "stage_started_op_day": st.get("stage_started_op_day"),
        "stage_started_at": st.get("stage_started_at"),
        "paused_until": pu,
        "pause_remaining_s": max(0, pu - int(time.time())) if pu else 0,
        "history": st.get("history") or [],
        "events": events,
        "inventory_days": inventory_days(store, target),
        "op_day": opday.op_day_str(),
    }
