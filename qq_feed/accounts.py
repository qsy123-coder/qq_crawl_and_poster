# -*- coding: utf-8 -*-
"""多账号发布的选号逻辑。

规则：
- 每个 QQ 号一个独立 profile 目录、独立的每日上限和发帖间隔；
- 选号时先过滤「今日已达上限」「距上次发帖不足 gap_minutes」「未启用」；
- 剩下的按今日已发数最少优先，其次上次发帖最早优先（自然轮转）；
- 指定账号（post.account_uin）优先，但照样受额度和间隔约束。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import config as cfgmod
from . import opday

log = logging.getLogger("qq_feed.accounts")

CST = timezone(timedelta(hours=8))
FMT = "%Y-%m-%d %H:%M:%S"


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, FMT).replace(tzinfo=CST)
    except ValueError:
        return None


def today(cfg: dict | None = None) -> str:
    ws, we = opday.win_strings(cfg) if cfg else (opday.DEFAULT_START, opday.DEFAULT_END)
    return opday.op_day_str(datetime.now(CST).replace(tzinfo=None), ws, we)


def capacity(cfg: dict) -> int:
    """所有启用账号的每日额度上限之和（配置的 max_per_day）。"""
    n = sum(a["max_per_day"] for a in cfgmod.accounts(cfg) if a["enabled"])
    return n or int(cfg["publish"].get("max_per_day", 4))


def target_per_day(cfg: dict, store=None) -> int:
    """当天要发的总条数：publish.daily_target 与账号额度合计取小。

    有附加发布目标时，账号额度按「每频道发布计一次」折算为帖数（max_per_day // 目标数）。
    """
    caps = capacity(cfg)
    if store is not None:
        try:
            from . import targets as tmod
            n = tmod.active_target_count(cfg, store)
            if n > 1:
                caps = sum(max(0, int(a["max_per_day"]) // n)
                           for a in cfgmod.accounts(cfg) if a.get("enabled"))
        except Exception:
            pass
    want = int((cfg.get("publish") or {}).get("daily_target") or 0)
    return min(want, caps) if want else caps


def stage_target(cfg: dict, store=None, target: int | None = None) -> int:
    """当天总目标：优先给定 target，其次爬坡档位目标（无 store 时用 daily_target）。"""
    if target is not None:
        try:
            t = int(target)
            if t > 0:
                return t
        except (TypeError, ValueError):
            pass
    pub = cfg.get("publish") or {}
    base = int(pub.get("daily_target") or 0) or target_per_day(cfg)
    if store is not None:
        try:
            from . import ramp
            t = int(ramp.effective_target(store, cfg) or base)
            if t > 0:
                return t
        except Exception:
            log.debug("读取爬坡档位失败，回退 daily_target", exc_info=True)
    return base


def split_quotas(cfg: dict, target: int, day: str | None = None,
                 target_n: int = 1, ignore_caps: bool = False) -> dict[str, int]:
    """按发帖档位日目标把额度平铺到启用账号。

    尽量均分（任意两号差额 <= 1），余数账号按运营日轮换；单号不超过配置上限 max_per_day。
    多发布目标时按「每频道计一次额度」：单号每日可发帖数 = max_per_day // target_n
    （一条帖会同时发到 target_n 个频道）。
    ignore_caps=True 时（控制台自定义每日发布条数）不受单号 max_per_day 限制。
    """
    accs = [a for a in cfgmod.accounts(cfg) if a.get("enabled")]
    if not accs:
        return {}
    tn = max(1, int(target_n or 1))
    if ignore_caps:
        lim = max(1, int(target or 1))
        caps = {a["uin"]: lim for a in accs}
    else:
        caps = {a["uin"]: max(0, int(a["max_per_day"]) // tn) for a in accs}
    try:
        t = max(0, min(int(target or 0), sum(caps.values())))
    except (TypeError, ValueError):
        t = 0
    order = [a["uin"] for a in accs]
    if day:
        try:
            off = datetime.strptime(str(day)[:10], "%Y-%m-%d").toordinal() % len(order)
            order = order[off:] + order[:off]
        except Exception:
            pass
    q = {u: 0 for u in order}
    guard = 0
    while t > 0 and guard < 10000:
        progressed = False
        for u in order:
            if t <= 0:
                break
            if q[u] < caps[u]:
                q[u] += 1
                t -= 1
                progressed = True
        if not progressed:
            break
        guard += 1
    return q


def day_quotas(cfg: dict, store=None, day: str | None = None,
               target: int | None = None) -> dict[str, int]:
    """当天各账号的有效额度（按发帖档位变化；多目标按频道次数折算成帖数）。

    控制台设置了「每日发布条数」时优先按自定义数量在启用账号间均分（不受单号上限限制）。
    """
    day = day or today(cfg)
    tn = 1
    ov = 0
    if store is not None:
        try:
            from . import targets as tmod
            tn = tmod.active_target_count(cfg, store)
        except Exception:
            tn = 1
        try:
            from . import ramp as rampmod
            ov = rampmod.daily_posts_override(store)
        except Exception:
            ov = 0
    return split_quotas(cfg, stage_target(cfg, store, target), day,
                        target_n=tn, ignore_caps=bool(ov))


def pick_for_day(cfg: dict, store, day: str, target: int | None = None) -> str | None:
    """给某一天排期时选号：当天已排+已发最少的号，且没到自己的当日有效额度。"""
    win = opday.win_strings(cfg)
    quota = day_quotas(cfg, store, day, target)
    best: tuple[int, str] | None = None
    for a in cfgmod.accounts(cfg):
        if not a["enabled"]:
            continue
        # 上次检查明确未登录的号不参与排期，避免排给它却发不出去
        if store.get_setting(f"login_{a['uin']}", "") == "0":
            continue
        used = store.count_day(day, a["uin"], window=win)
        if used >= int(quota.get(a["uin"], 0)):
            continue
        key = (used, a["uin"])
        if best is None or key < best:
            best = key
    return best[1] if best else None


def stats(cfg: dict, store) -> list[dict]:
    """给网页/CLI 用的账号表：配置 + 今日有效额度（随发帖档位变化）+ 今日已发。"""
    win = opday.win_strings(cfg)
    day = today(cfg)
    quota = day_quotas(cfg, store, day)
    out = []
    for a in cfgmod.accounts(cfg):
        out.append({
            "uin": a["uin"],
            "name": a["name"],
            "enabled": a["enabled"],
            "profile_dir": a["profile_dir"],
            "max_per_day": int(quota.get(a["uin"], 0)) if a["enabled"] else a["max_per_day"],
            "configured_max_per_day": a["max_per_day"],
            "gap_minutes": a["gap_minutes"],
            "proxy": a.get("proxy", ""),
            "proxy_expected_ip": a.get("proxy_expected_ip", ""),
            "source": a.get("source", "config"),
            "today": store.count_today(day, a["uin"], window=win),
            "last_published_at": store.last_published_at(a["uin"]) or "",
        })
    return out


def _last_expand_published(store, uin: str) -> datetime | None:
    """频道扩展最近一次发布成功时间（跨频道同账号间隔风控用）。"""
    try:
        row = store.conn.execute(
            "SELECT MAX(published_at) m FROM expand_jobs WHERE account_uin=? "
            "AND status='published'", (str(uin),)).fetchone()
        if row and row["m"]:
            return _parse(row["m"])
    except Exception:
        pass
    return None


def rank(cfg: dict, store, prefer: str | None = None,
         now: datetime | None = None) -> list[dict]:
    """按可用性排序的候选账号：指定账号优先，其余今日少发者优先、上次发帖早者优先。

    当日额度按发帖档位动态分配（day_quotas），而非固定 max_per_day。
    间隔检查同时看主频道 posts 和频道扩展 expand_jobs 的最近发布，
    避免主频道和扩展频道对同一账号短时间内连续发帖。
    """
    now = now or datetime.now(CST)
    win = opday.win_strings(cfg)
    day = opday.op_day_of(now, *win).strftime("%Y-%m-%d")
    quota = day_quotas(cfg, store, day)
    cands: list[tuple[int, datetime, dict]] = []
    for a in cfgmod.accounts(cfg):
        if not a["enabled"]:
            continue
        cnt = store.count_today(day, a["uin"], window=win)
        q = int(quota.get(a["uin"], 0))
        if cnt >= q:
            log.debug("账号 %s 今日已发 %s/%s（档位额度），跳过", a["uin"], cnt, q)
            continue
        lasts = [x for x in (_parse(store.last_published_at(a["uin"])),
                             _last_expand_published(store, a["uin"])) if x]
        last = max(lasts) if lasts else None
        if last and (now - last).total_seconds() < a["gap_minutes"] * 60:
            log.debug("账号 %s 距上次发帖不足 %s 分钟（含扩展频道）",
                      a["uin"], a["gap_minutes"])
            continue
        cands.append((cnt, last or datetime.min.replace(tzinfo=CST), a))
    cands.sort(key=lambda x: (x[0], x[1]))
    out = [c[2] for c in cands]
    if prefer:
        # 显式指定账号 = 严格模式：只返回这个号；它额度/间隔不满足就返回空，
        # 由调用方改期或报错，绝不偷偷换号发。
        known = {a["uin"] for a in cfgmod.accounts(cfg) if a["enabled"]}
        if prefer in known:
            return [a for a in out if a["uin"] == prefer]
    return out


def next_available(cfg: dict, store, now: datetime | None = None) -> datetime | None:
    """最早有账号可发帖的时间（额度未满 + 跨主频道/扩展间隔满足）。

    所有号都在间隔冷却里时，调度器用它把到期帖移到最早可用时间，
    而不是留在原时间等成「超时未发」。
    """
    now = now or datetime.now(CST)
    win = opday.win_strings(cfg)
    day = opday.op_day_of(now, *win).strftime("%Y-%m-%d")
    quota = day_quotas(cfg, store, day)
    best: datetime | None = None
    for acc in cfgmod.accounts(cfg):
        if not acc["enabled"]:
            continue
        if store.count_today(day, acc["uin"], window=win) >= int(quota.get(acc["uin"], 0)):
            continue
        lasts = [x for x in (_parse(store.last_published_at(acc["uin"])),
                             _last_expand_published(store, acc["uin"])) if x]
        last = max(lasts) if lasts else None
        free = now
        if last is not None:
            gap_t = last + timedelta(minutes=int(acc["gap_minutes"]))
            if gap_t > free:
                free = gap_t
        if best is None or free < best:
            best = free
    return best


def pick(cfg: dict, store, prefer: str | None = None,
         now: datetime | None = None) -> dict | None:
    """挑一个现在可以发帖的账号；都不满足返回 None。"""
    r = rank(cfg, store, prefer, now)
    return r[0] if r else None
