# -*- coding: utf-8 -*-
"""把帖子排进发布时间表：每日固定目标条数 + 按当日剩余窗口动态铺槽。

设计要点（2026-12-13 重写，解决「开机在 12 点后当天永远排不满」）：

- 每日目标 ``publish.daily_target`` 是权威值（默认 8），实际执行条数取
  ``min(目标, 各账号额度之和)``；
- 每天按「目标 - 当天已发」计算还需要几条，把队列里最早的帖子压进
  「现在之后到当天窗口结束」的剩余时间，12:30 开机也能把 8 条铺到 12:30–23:00；
- 当天窗口不够时，多出来的顺延到后面几天；当天排期不足时，从后面几天拉帖子补满；
- 不再随机空槽，不再因为错过 45 分钟就把整条排期推到未来；
- 排期时间用固定的「写库阈值」判断，重复调用不会把时间越推越远。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from . import opday
from . import targets as tmod

log = logging.getLogger("qq_feed.planner")

CST = timezone(timedelta(hours=8))
FMT = "%Y-%m-%d %H:%M:%S"

MIN_LEAD = timedelta(minutes=2)      # 重排后的第一条至少留 2 分钟准备
MIN_SPACING = timedelta(minutes=15)  # 两条帖子之间的最低间隔（所有账号合计）
WRITE_EPS = 60                       # 时间变化小于 60 秒就不写库，避免反复微调
INVENTORY_KEY = "publish_inventory"
INVENTORY_DEFAULT = {"days": 7, "per_account_limit": 0}


def _clamp_int(v, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return default


def get_inventory(store, cfg: dict | None = None) -> dict:
    """发布台库存配置：库存天数 + 每号库存上限（0=不限）。"""
    inv = dict(INVENTORY_DEFAULT)
    try:
        cfg_inv = ((cfg or {}).get("publish") or {}).get("inventory") or {}
        if isinstance(cfg_inv, dict):
            inv.update(cfg_inv)
    except Exception:
        pass
    try:
        raw = store.get_setting(INVENTORY_KEY, "") if store is not None else ""
        if raw:
            ov = json.loads(raw)
            if isinstance(ov, dict):
                inv.update(ov)
    except Exception:
        pass
    return {
        "days": _clamp_int(inv.get("days", 7), 1, 60, 7),
        "per_account_limit": _clamp_int(inv.get("per_account_limit", 0), 0, 1000, 0),
    }


def save_inventory(store, patch: dict) -> dict:
    cur = get_inventory(store)
    if "days" in (patch or {}):
        cur["days"] = _clamp_int(patch.get("days"), 1, 60, cur["days"])
    if "per_account_limit" in (patch or {}):
        cur["per_account_limit"] = _clamp_int(patch.get("per_account_limit"), 0, 1000,
                                               cur["per_account_limit"])
    store.set_setting(INVENTORY_KEY, json.dumps(cur, ensure_ascii=False))
    return cur


def _visible_pool_count(store) -> int:
    try:
        has_exp = bool(store.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='expand_jobs'"
        ).fetchone())
        extra = ""
        if has_exp:
            extra = (" AND NOT EXISTS (SELECT 1 FROM expand_jobs ej WHERE ej.post_id=p.id "
                     "AND ej.status IN ('scheduled','publishing','published'))")
        r = store.conn.execute(
            "SELECT COUNT(*) c FROM posts p JOIN post_pool pp ON pp.post_id=p.id "
            "WHERE p.status='approved' AND COALESCE(p.violation,0)=0" + extra).fetchone()
        return int(r["c"] if r else 0)
    except Exception:
        return 0


def inventory_summary(store, cfg: dict, now: datetime | None = None) -> dict:
    """发布台库存概况（供 /api/state、库存设置接口和 UI 展示）。"""
    now = now or now_cst()
    inv = get_inventory(store, cfg)
    try:
        from . import accounts as accmod
        from . import ramp
        target_per_day = int(ramp.effective_target(store, cfg)
                             or accmod.stage_target(cfg, store) or 1)
        if not target_per_day:
            target_per_day = max(1, accmod.target_per_day(cfg))
        # 多发布目标时账号额度按频道发布次数折算成帖数（每帖发 N 个频道）；
        # 控制台自定义了每日条数时以自定义值为准
        tn = tmod.active_target_count(cfg, store)
        if tn > 1 and ramp.daily_posts_override(store) <= 0:
            from . import config as cfgmod
            cap_posts = sum(max(0, int(a["max_per_day"]) // tn)
                            for a in cfgmod.accounts(cfg) if a.get("enabled"))
            if cap_posts > 0:
                target_per_day = min(target_per_day, cap_posts)
    except Exception:
        target_per_day = 14
    now_s = now.strftime(FMT)
    row = store.conn.execute(
        "SELECT COUNT(*) c FROM posts WHERE status='scheduled' "
        "AND scheduled_at IS NOT NULL AND scheduled_at>=?", (now_s,)).fetchone()
    scheduled = int(row["c"] if row else 0)
    target = int(inv["days"] * target_per_day)
    return {
        "days": int(inv["days"]),
        "per_account_limit": int(inv["per_account_limit"]),
        "target_per_day": int(target_per_day),
        "target": target,
        "scheduled": scheduled,
        "days_actual": round(scheduled / max(1, target_per_day), 1),
        "pool_available": _visible_pool_count(store),
    }


def now_cst() -> datetime:
    return datetime.now(CST)


def parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, FMT).replace(tzinfo=CST)
    except ValueError:
        return None


def _at(d: datetime, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return d.replace(hour=int(h), minute=int(m), second=0, microsecond=0)


def catch_up_overdue(cfg: dict, store) -> int:
    """把逾期排期重新压进今天剩余窗口，保证当天仍能补满目标条数。

    旧版：错过超过宽限期就整体推到未来几天，导致当天永远少几条。
    新版：只在确认有逾期时才重排；重排会保留「今天发够 daily_target 条」。
    """
    grace = int(cfg["publish"].get("stale_grace_minutes", 5))
    cutoff = (now_cst() - timedelta(minutes=grace)).strftime(FMT)
    rows = store.overdue_before(cutoff)
    if not rows:
        return 0
    n = Planner(store, cfg).reflow()
    if n:
        log.info("压缩重排 %s 条排期（逾期 %s 条，宽限 %s 分钟）", n, len(rows), grace)
    return n


class Planner:
    def __init__(self, store, cfg: dict):
        self.store = store
        self.cfg = cfg
        pub = cfg["publish"]
        self.gap = timedelta(minutes=int(pub["gap_minutes"]))
        self.window = opday.win_strings(cfg)
        self.win_start_s, self.win_end_s = self.window
        self.jitter = timedelta(minutes=int(pub.get("jitter_minutes", 0)))

        from . import config as cfgmod
        # 排期面向「启用」账号；登录状态只影响实际发布时的选号，
        # 不能因为某号暂时标记未登录就把当天目标额降下来。
        self.accs = [a for a in cfgmod.accounts(cfg) if a["enabled"]]
        # 每频道计一次额度：一条排期帖会发到 N 个频道（主频道 + 启用的新建频道），
        # 单号每日可发帖数 = max_per_day // N
        self.target_n = tmod.active_target_count(cfg, store)
        from . import ramp
        self.daily_override = int(ramp.daily_posts_override(store) or 0)
        caps = sum(max(0, int(a["max_per_day"]) // self.target_n) for a in self.accs)
        want = int(ramp.effective_target(store, cfg) or pub.get("daily_target") or 0)
        if self.daily_override > 0:
            # 控制台「每日发布数量」：直接作为帖数目标，按账号均分（不受单号上限限制）
            self.caps = self.daily_override
            self.day_target = self.daily_override
        else:
            self.caps = caps
            self.day_target = min(want, caps) if want else caps
            if want and caps < want:
                log.warning("每日目标 %s 条 > 账号额度折算后合计 %s 条（%s 个发布目标），按 %s 条执行",
                            want, caps, self.target_n, caps)
        # 频道扩展的已排/发布中/已发布时间：主频道排期必须避开同账号间隔，
        # 否则会像 12-23 #302 那样：扩展 12:31 发过，主频道 13:50 排进去后
        # 账号间隔未到，所有号都被堵住导致帖子超时未发。
        self.expand_busy: dict[str, list[datetime]] = {}
        try:
            rows = self.store.conn.execute(
                "SELECT account_uin, published_at FROM expand_jobs "
                "WHERE status='published'").fetchall()
            for r in rows:
                u = str(r["account_uin"] or "")
                dt = parse(r["published_at"]) if r.get("published_at") else None
                if u and dt is not None:
                    self.expand_busy.setdefault(u, []).append(dt)
        except Exception:
            pass

    # ---------- 基础查询 ----------
    def _day_dt(self, d) -> datetime:
        return datetime(d.year, d.month, d.day, tzinfo=CST)

    def _published(self, day: str) -> int:
        return self.store.count_today(day, window=self.window)

    def _total(self, day: str) -> int:
        return self.store.count_day(day, window=self.window)

    def _usage(self, day: str, exclude: frozenset[int] = frozenset()) -> dict[str, int]:
        """当天各账号已发/已占用的数量。

        正在重排的普通 scheduled 帖子不算占用（它们马上会被重新铺槽），
        但 published 和手动钉住的排期要算，否则会突破账号每日额度。
        """
        lo, hi = opday.day_range_str(day, *self.window)
        rows = self.store.conn.execute(
            "SELECT id, account_uin, status, pinned FROM posts WHERE "
            "((status='published' AND published_at>=? AND published_at<?) OR "
            " (status='scheduled' AND scheduled_at>=? AND scheduled_at<?))",
            (lo, hi, lo, hi)).fetchall()
        out: dict[str, int] = {}
        for r in rows:
            if r["id"] in exclude:
                continue
            if r["status"] == "scheduled" and not int(r["pinned"] or 0):
                continue
            u = (r["account_uin"] or "").strip()
            if u:
                out[u] = out.get(u, 0) + 1
        return out

    def _gap_ok(self, u: str, t: datetime,
                last_seen: dict[str, datetime | None],
                busy_by_acc: dict[str, list[datetime]] | None = None) -> bool:
        gaps = {a["uin"]: a["gap_minutes"] for a in self.accs}
        g = int(gaps.get(u, 90))
        last = last_seen.get(u) if last_seen else None
        if last is not None and (t - last) < timedelta(minutes=g):
            return False
        for et in self.expand_busy.get(u, []):
            if abs((t - et).total_seconds()) < g * 60:
                return False
        for et in (busy_by_acc or {}).get(u, []):
            if abs((t - et).total_seconds()) < g * 60:
                return False
        return True

    def _pick_account(self, usage: dict[str, int], t: datetime,
                      last_seen: dict[str, datetime | None],
                      prefer: str = "", quotas: dict[str, int] | None = None,
                      busy_by_acc: dict[str, list[datetime]] | None = None,
                      strict_gap: bool = False) -> str:
        caps = quotas if quotas is not None else {
            a["uin"]: a["max_per_day"] for a in self.accs}
        floor = datetime.min.replace(tzinfo=CST)
        cands = [u for u, c in caps.items() if usage.get(u, 0) < c]
        if not cands:
            # 当天已超排：仍然挑用量最少的号，别保留原来那个（可能更糟）
            if strict_gap:
                return ""
            return min(caps, key=lambda u: usage.get(u, 0)) if caps else ""

        def gap_ok(u: str) -> bool:
            return self._gap_ok(u, t, last_seen, busy_by_acc)

        if prefer and prefer in cands and gap_ok(prefer):
            # 继承旧账号偏好，但别让当天分布失衡（允许超出最少者 1 条以内）
            min_u = min(usage.get(u, 0) for u in cands)
            if usage.get(prefer, 0) == min_u:
                return prefer
        good = [u for u in cands if gap_ok(u)]
        if not good and strict_gap:
            return ""
        pool = good or cands
        return min(pool, key=lambda u: (usage.get(u, 0), last_seen.get(u) or floor))

    # ---------- 铺槽 ----------
    def _place(self, posts: list[dict], day: str, start: datetime,
               end: datetime, target: int | None = None) -> tuple[int, list[dict]]:
        """把 posts 均匀铺到 [start, end]，返回 (改写的条数, 实际用到的帖子)。

        target 为当天总目标（含已发/钉住），用于按发帖档位平铺各账号额度；
        不传时按「已有占用 + 本次帖子数」计算。
        装不下时只放能放下的部分，剩下的交回调用方顺延到下一日。
        """
        if not posts or start >= end:
            return 0, []
        span = (end - start).total_seconds()
        if span <= 0:
            return 0, []
        fit = len(posts)
        if span / fit < MIN_SPACING.total_seconds():
            fit = int(span // MIN_SPACING.total_seconds())
        if fit <= 0:
            return 0, []
        chosen = posts[:fit]
        n = len(chosen)
        spacing = span / n

        exclude = frozenset(int(p["id"]) for p in chosen)
        usage = self._usage(day, exclude)
        last_seen = self._last_seen_map()
        from . import accounts as accmod
        day_target = target if target is not None else (sum(usage.values()) + n)
        quotas = accmod.split_quotas(self.cfg, day_target, day, target_n=self.target_n,
                                     ignore_caps=self.daily_override > 0)
        if not quotas:
            quotas = {a["uin"]: a["max_per_day"] for a in self.accs}

        # 钉住的手动排期时间不能撞槽
        lo, hi = opday.day_range_str(day, *self.window)
        pinned_times = []
        for pr in self.store.conn.execute(
                "SELECT scheduled_at FROM posts WHERE status='scheduled' AND pinned=1 "
                "AND scheduled_at>=? AND scheduled_at<?", (lo, hi)).fetchall():
            pdt = parse(pr["scheduled_at"])
            if pdt is not None:
                pinned_times.append(pdt)
        min_gap_s = MIN_SPACING.total_seconds()

        amp = min(self.jitter.total_seconds(), spacing * 0.15)
        changed = 0
        for i, r in enumerate(chosen):
            t = start + timedelta(seconds=spacing * (i + 0.5))
            if amp:
                # 用 id 决定抖动方向，重排时不会来回跳
                t += timedelta(seconds=((int(r["id"]) % 7) - 3) / 3.0 * amp)
            t = t.replace(second=int(r["id"]) % 60)
            if pinned_times:
                def _hit(x):
                    return any(abs((x - b).total_seconds()) < min_gap_s for b in pinned_times)
                if _hit(t):
                    fwd = t
                    for _ in range(200):
                        if not _hit(fwd):
                            break
                        fwd += MIN_SPACING
                    if fwd <= end:
                        t = fwd
                    else:
                        back = t
                        for _ in range(200):
                            if back <= start or not _hit(back):
                                break
                            back -= MIN_SPACING
                        t = back
            if t < start:
                t = start
            if t > end:
                t = end
            prefer_u = (r.get("account_uin") or "").strip()
            uin = self._pick_account(usage, t, last_seen, prefer=prefer_u,
                                     quotas=quotas, strict_gap=True)
            if not uin:
                probe = t
                for _ in range(48):
                    probe += timedelta(minutes=5)
                    if probe > end:
                        break
                    if pinned_times:
                        def _hitp(x):
                            return any(abs((x - b).total_seconds()) < min_gap_s
                                       for b in pinned_times)
                        if _hitp(probe):
                            continue
                    cand_u = self._pick_account(usage, probe, last_seen,
                                                prefer=prefer_u, quotas=quotas,
                                                strict_gap=True)
                    if cand_u:
                        t, uin = probe, cand_u
                        break
            if not uin:
                uin = self._pick_account(usage, t, last_seen, prefer=prefer_u,
                                         quotas=quotas)
            if uin:
                usage[uin] = usage.get(uin, 0) + 1
                last_seen[uin] = t
            old = parse(r.get("scheduled_at"))
            old_u = r.get("account_uin") or ""
            if old is None or abs((t - old).total_seconds()) > WRITE_EPS \
                    or (uin and uin != old_u):
                self.store.set_scheduled(r["id"], t.strftime(FMT), uin or None)
                changed += 1
            # 新排进来的帖子（来自已通过池/待审）按当前启用目标写快照；
            # 已在排期里的旧帖（status=scheduled）不补新频道，满足「只对之后新排期生效」
            if r.get("_is_new") or r.get("status") in ("approved", "pending"):
                self._snapshot_targets(int(r["id"]))
        return changed, chosen

    def _snapshot_targets(self, post_id: int) -> None:
        """按当前启用的发布目标给帖子写目标快照。"""
        try:
            tg = tmod.enabled_targets(self.cfg, self.store)
            tmod.snapshot_post_targets(self.store, int(post_id), tg)
        except Exception:
            log.warning("写帖子目标快照失败 post=%s", post_id, exc_info=True)

    def _last_seen_map(self) -> dict[str, datetime | None]:
        """各账号最近一次发布：主频道 + 扩展频道取较晚者（跨频道间隔风控）。"""
        out = {a["uin"]: parse(self.store.last_published_at(a["uin"]))
               for a in self.accs}
        try:
            rows = self.store.conn.execute(
                "SELECT account_uin, MAX(published_at) m FROM expand_jobs "
                "WHERE status='published' GROUP BY account_uin").fetchall()
            for r in rows:
                u = str(r["account_uin"] or "")
                dt = parse(r["m"]) if r["m"] else None
                if u in out and dt and (out[u] is None or dt > out[u]):
                    out[u] = dt
        except Exception:
            pass
        return out

    def _window(self, day, is_today: bool, now: datetime) -> tuple[datetime, datetime]:
        ws_n, we_n = opday.window_bounds(day, *self.window)
        ws = ws_n.replace(tzinfo=CST)
        we = we_n.replace(tzinfo=CST)
        start = max(ws, now + MIN_LEAD) if is_today else ws
        # 常规排期槽都落在自然日 12:30–24:00 内：避免 00:xx 的槽跑到下一天，
        # 造成页面上按日期数某天 13/14 条对不上档位额度。只有今天已过 0 点
        # （仍属前一运营日）时才继续使用 00:00–01:00 的窗口尾巴。
        midnight = datetime(day.year, day.month, day.day, tzinfo=CST) + timedelta(days=1)
        if start < midnight < we:
            we = midnight
        return start, we

    # ---------- 重排 ----------
    def _reflow_today(self, take: list[dict], ds: str, start: datetime,
                      end: datetime, cutoff: datetime, target: int | None = None):
        """今天：保留仍在有效时间内的排期，只把逾期/失效/账号冲突的挪进空槽。

        保留排期时同时检查与频道扩展已排/已发时间的同账号间隔；冲突的帖子
        当作 missed 重新找「最早有可用账号」的槽，避免排进去才发现所有账号
        都在间隔期而超时未发。
        返回 (改写条数, 今天用的帖子, 今天放不下的帖子)。
        """
        keep_all: list[tuple[datetime, dict]] = []
        missed: list[dict] = []
        for r in take:
            pdt = parse(r.get("scheduled_at"))
            if pdt is not None and cutoff <= pdt <= end:
                keep_all.append((pdt, r))
            else:
                missed.append(r)
        keep_all.sort(key=lambda x: x[0])

        lo, hi = opday.day_range_str(ds, *self.window)
        last_seen = self._last_seen_map()
        busy_by_acc: dict[str, list[datetime]] = {}
        pinned_times: list[datetime] = []
        for row in self.store.conn.execute(
                "SELECT id, account_uin, scheduled_at FROM posts WHERE status='scheduled' "
                "AND pinned=1 AND scheduled_at>=? AND scheduled_at<?",
                (lo, hi)).fetchall():
            pdt = parse(row["scheduled_at"])
            u = (row["account_uin"] or "").strip()
            if pdt:
                pinned_times.append(pdt)
                if u:
                    busy_by_acc.setdefault(u, []).append(pdt)

        # 校验保留排期是否与扩展/已发/其他保留排期冲突
        keep_pairs: list[tuple[datetime, dict]] = []
        for t, r in keep_all:
            u = (r.get("account_uin") or "").strip()
            if not u or self._gap_ok(u, t, last_seen, busy_by_acc):
                keep_pairs.append((t, r))
                if u:
                    busy_by_acc.setdefault(u, []).append(t)
            else:
                missed.append(r)
        if not missed:
            return 0, [r for _, r in keep_pairs], []

        keep_rows = [r for _, r in keep_pairs]
        keep_ids = {int(r["id"]) for r in keep_rows}
        missed_ids = {int(r["id"]) for r in missed}

        # 当天已发布 + 钉住 + 保留排期占用的账号额度
        rows = self.store.conn.execute(
            "SELECT id, account_uin, status, pinned, scheduled_at FROM posts WHERE "
            "((status='published' AND published_at>=? AND published_at<?) OR "
            " (status='scheduled' AND scheduled_at>=? AND scheduled_at<?))",
            (lo, hi, lo, hi)).fetchall()
        usage: dict[str, int] = {}
        busy: list[datetime] = [t for t, _ in keep_pairs] + pinned_times
        for row in rows:
            rid = int(row["id"])
            if rid in missed_ids:
                continue
            if row["status"] == "scheduled":
                if int(row["pinned"] or 0):
                    pass
                elif rid not in keep_ids:
                    continue
            u = (row["account_uin"] or "").strip()
            if u:
                usage[u] = usage.get(u, 0) + 1

        from . import accounts as accmod
        day_target = target if target is not None else self.day_target
        quotas = accmod.split_quotas(self.cfg, day_target, ds, target_n=self.target_n,
                                     ignore_caps=self.daily_override > 0)
        if not quotas:
            quotas = {a["uin"]: a["max_per_day"] for a in self.accs}

        n = max(1, len(take))
        span = (end - start).total_seconds()
        spacing = span / n
        candidates = [start + timedelta(seconds=spacing * i) for i in range(n)]

        changed = 0
        placed: list[dict] = []
        unplaced: list[dict] = []
        min_gap = MIN_SPACING.total_seconds()

        def _pick_at(ts: datetime, prefer: str, strict: bool) -> str:
            return self._pick_account(usage, ts, last_seen, prefer=prefer,
                                      quotas=quotas, busy_by_acc=busy_by_acc,
                                      strict_gap=strict)

        for r in missed:
            prefer = (r.get("account_uin") or "").strip()
            t = None
            uin = ""
            # 先按 3 分钟步进找最早「槽位空闲 + 有间隔可用账号」
            probe = start
            for _ in range(800):
                if probe > end:
                    break
                conflicts = [b for b in busy
                             if abs((probe - b).total_seconds()) < min_gap]
                if conflicts:
                    probe = max(conflicts) + MIN_SPACING
                    continue
                cand_u = _pick_at(probe, prefer, True)
                if cand_u:
                    t, uin = probe, cand_u
                    break
                probe += timedelta(minutes=3)
            if t is None:
                for cand in list(candidates):
                    if cand > end:
                        break
                    if any(abs((cand - b).total_seconds()) < min_gap for b in busy):
                        continue
                    cand_u = _pick_at(cand, prefer, True)
                    if not cand_u:
                        continue
                    t, uin = cand, cand_u
                    candidates.remove(cand)
                    break
            if t is None:
                for cand in list(candidates):
                    if cand > end:
                        break
                    if any(abs((cand - b).total_seconds()) < min_gap for b in busy):
                        continue
                    t, uin = cand, _pick_at(cand, prefer, False)
                    candidates.remove(cand)
                    break
            if t is None or t > end:
                unplaced.append(r)
                continue
            t = t.replace(microsecond=0)
            if uin:
                usage[uin] = usage.get(uin, 0) + 1
                if last_seen.get(uin) is None or t > last_seen[uin]:
                    last_seen[uin] = t
                busy_by_acc.setdefault(uin, []).append(t)
            old = parse(r.get("scheduled_at"))
            old_u = r.get("account_uin") or ""
            if old is None or abs((t - old).total_seconds()) > WRITE_EPS \
                    or (uin and uin != old_u):
                self.store.set_scheduled(r["id"], t.strftime(FMT), uin or None)
                changed += 1
            busy.append(t)
            placed.append(r)
        return changed, keep_rows + placed, unplaced

    def reflow(self, days: int = 14, now: datetime | None = None) -> int:
        """按「每天目标 - 已发」重新铺排未来 days 天。

        - 今天仍在有效窗口内的排期原样保留（幂等，不随 now 滑动）；
        - 逾期/被漏掉的帖子压进今天剩余空槽，放不下的顺延到明天；
        - 今天不够目标条数时，从后面几天拉帖子补满；
        - 后面几天按窗口起点确定性铺槽。
        """
        now = now or now_cst()
        rows = self.store.scheduled_all()   # 按 scheduled_at 升序
        if not rows:
            return 0
        # 手动指定时间的排期钉住不动，但照样占当天的名额和账号额度
        pinned_day: dict[str, int] = {}
        pool: list[dict] = []
        for r in rows:
            if int(r.get("pinned") or 0):
                pdt = parse(r.get("scheduled_at")) or now
                ds = opday.op_day_of(pdt, *self.window).strftime("%Y-%m-%d")
                pinned_day[ds] = pinned_day.get(ds, 0) + 1
            else:
                pool.append(r)
        changed = 0
        base = opday.op_day_of(now, *self.window)
        grace = int(self.cfg["publish"].get("stale_grace_minutes", 5))
        cutoff = now - timedelta(minutes=grace)
        target_for = self._plan_day_targets(now)
        for off in range(days):
            if not pool:
                break
            day = base + timedelta(days=off)
            ds = day.strftime("%Y-%m-%d")
            day_target = int(target_for(off) or self.day_target)
            need = day_target - self._published(ds) - pinned_day.get(ds, 0)
            if need <= 0:
                continue
            start, end = self._window(day, off == 0, now)
            if start >= end - MIN_LEAD:
                continue
            take = pool[:need]
            rest = pool[need:]
            if off == 0:
                n, used, unplaced = self._reflow_today(
                    take, ds, start, end, cutoff, target=day_target)
            else:
                n, used = self._place(take, ds, start, end, target=day_target)
                unplaced = take[len(used):]
            changed += n
            used_ids = {int(r["id"]) for r in used}
            pool = [r for r in take if int(r["id"]) not in used_ids] + rest
        return changed

    def reschedule(self, posts: list[dict]) -> int:
        """把指定帖子放回队列头部后整体重排（保留原账号偏好）。"""
        if not posts:
            return 0
        base = now_cst() + MIN_LEAD
        for i, p in enumerate(posts):
            self.store.set_scheduled(
                p["id"], (base + timedelta(seconds=i)).strftime(FMT),
                p.get("account_uin") or None)
        return self.reflow()

    # ---------- 单条排期 ----------
    def next_valid_slot(self, cursor: datetime) -> datetime:
        """兼容旧接口：返回 cursor 之后第一个当天还没排满的日子窗口起点。"""
        slot = max(cursor, now_cst())
        for _ in range(60):
            day = opday.op_day_of(slot, *self.window)
            ds = day.strftime("%Y-%m-%d")
            start, end = self._window(day, True, now_cst())
            if slot < start:
                slot = start
            elif slot > end or self._total(ds) >= self.day_target:
                nxt = day + timedelta(days=1)
                slot = opday.window_bounds(nxt, *self.window)[0].replace(tzinfo=CST)
                continue
            return slot
        return slot

    def _account_for(self, slot: datetime, pinned: str = "") -> str:
        from . import accounts as accmod

        if pinned:
            return pinned
        ds = opday.op_day_of(slot, *self.window).strftime("%Y-%m-%d")
        return accmod.pick_for_day(self.cfg, self.store, ds) or ""

    def schedule_one(self, post_id: int, at: str | None = None) -> str:
        """审核通过：指定时间优先；否则插进最近一个还有空位的那天并整体重排。"""
        post = self.store.get(post_id) or {}
        if at:
            slot = parse(at) or now_cst()
            if slot < now_cst():
                slot = now_cst() + MIN_LEAD
            uin = self._account_for(slot, post.get("account_uin") or "")
            self.store.approve(post_id, slot.strftime(FMT), uin)
            self.store.set_pinned(post_id, True)   # 手动时间：自动重排不再覆盖
            self._snapshot_targets(int(post_id))
            return slot.strftime(FMT)

        self.store.set_pinned(post_id, False)
        now = now_cst()
        placeholder = now + MIN_LEAD
        base_day0 = opday.op_day_of(now, *self.window)
        target_for = self._plan_day_targets(now)
        for off in range(90):
            day = base_day0 + timedelta(days=off)
            ds = day.strftime("%Y-%m-%d")
            start, end = self._window(day, off == 0, now)
            if start >= end - MIN_LEAD:
                continue
            if self._total(ds) >= int(target_for(off) or self.day_target):
                continue
            # 放到当天窗口末尾占位，reflow 会把它排到该天最后一个槽
            self.store.approve(post_id, (end - timedelta(seconds=30)).strftime(FMT),
                               post.get("account_uin") or "")
            placeholder = parse(self.store.get(post_id)["scheduled_at"]) or placeholder
            break
        else:
            self.store.approve(post_id, placeholder.strftime(FMT),
                               post.get("account_uin") or "")
        self._snapshot_targets(int(post_id))
        self.reflow()
        row = self.store.get(post_id) or {}
        return row.get("scheduled_at") or placeholder.strftime(FMT)

    # ---------- 批量排期 ----------
    def plan(self, limit: int = 100) -> int:
        posts = self.store.pending(limit=limit)
        if not posts:
            return 0
        return self.plan_spread(posts)

    def plan_spread(self, posts: list[dict]) -> int:
        """把 pending 帖子按天填满每日目标条数。

        - 每天可排条数 = daily_target - 当天已发/已排；
        - 不再随机空槽（旧版故意空掉 0~2 个槽，直接导致达不到目标条数）；
        - 账号按当天用量轮转，同号两条之间满足自己的 gap_minutes；
        - 与已发布/已排期内容重复的帖子自动跳过。
        """
        now = now_cst()

        # 跨账号去重：同一内容只发一次
        seen = {r["content_hash"] for r in self.store.conn.execute(
            "SELECT content_hash FROM posts WHERE status IN ('published','scheduled') "
            "AND content_hash IS NOT NULL AND content_hash<>''")}
        kept: list[dict] = []
        dup = 0
        for p in posts:
            h = p.get("content_hash") or ""
            if h and h in seen:
                self.store.reject(p["id"])
                self.store.set_error(p["id"], "与本频道已发内容重复，自动跳过")
                dup += 1
                continue
            if h:
                seen.add(h)
            kept.append(p)
        if dup:
            log.info("跳过 %s 条重复内容", dup)
        posts = kept
        if not posts:
            return 0

        days: list[tuple[datetime, str, int, int]] = []
        base_day0 = opday.op_day_of(now, *self.window)
        target_for = self._plan_day_targets(now)
        for off in range(0, 90):
            day = base_day0 + timedelta(days=off)
            ds = day.strftime("%Y-%m-%d")
            day_target = int(target_for(off) or self.day_target)
            free = day_target - self._total(ds)
            if free > 0:
                days.append((day, ds, free, day_target))
        if not days:
            return 0

        i = 0
        n = 0
        for day, ds, free, day_target in days:
            if i >= len(posts):
                break
            start, end = self._window(day, day == base_day0, now)
            if start >= end - MIN_LEAD:
                continue
            take = posts[i:i + free]
            changed, used = self._place(take, ds, start, end, target=day_target)
            n += changed
            i += len(used)
        log.info("按每日目标 %s 条平铺 %s 条（跳过重复 %s 条）",
                 self.day_target, len(posts[:i]), dup)
        return n

    # ---------- 一键排期：按发帖档位铺满未来每日名额 ----------
    def _plan_day_targets(self, now: datetime):
        """返回 off -> 当日目标条数的函数。

        每天的目标统一等于「当前发帖档位额度」（self.day_target，受账号额度合计上限约束）；
        档位晋级/回退后调度器的 reflow 或再次一键排期会把每一天重新铺成新额度。
        未到档位的日期不提前猜测未来档位，避免某天 14、某天 13 对不上当前额度。
        """
        t = int(self.day_target or 0)
        return lambda off: t

    def _return_to_pool(self, post_id: int, added_by: str = "inventory_trim") -> None:
        """把未钉住的排期退回共享「已通过」池（status=approved），供两边重新分配。"""
        now_s = now_cst().strftime(FMT)
        self.store.conn.execute(
            "UPDATE posts SET status='approved', scheduled_at=NULL, account_uin=NULL, "
            "pinned=0, last_error=NULL, reviewed_at=COALESCE(reviewed_at, ?) WHERE id=?",
            (now_s, int(post_id)))
        self.store.conn.execute(
            "INSERT OR IGNORE INTO post_pool(post_id, added_at, added_by) VALUES(?,?,?)",
            (int(post_id), now_s, str(added_by or "inventory_trim")[:30]))
        self.store.conn.execute(
            "DELETE FROM post_target_results WHERE post_id=?", (int(post_id),))
        self.store.conn.commit()

    def _main_pool_candidates(self, limit: int = 5000) -> list[dict]:
        """发布台一键排期只从共享「已通过」取未分配的 approved 帖。"""
        has_exp = False
        try:
            has_exp = bool(self.store.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='expand_jobs'"
            ).fetchone())
        except Exception:
            pass
        extra = ""
        if has_exp:
            extra = (" AND NOT EXISTS (SELECT 1 FROM expand_jobs ej "
                     "WHERE ej.post_id=p.id AND ej.status IN "
                     "('scheduled','publishing','published'))")
        rows = self.store.conn.execute(
            "SELECT p.* FROM posts p WHERE p.status='approved' "
            "AND COALESCE(p.violation,0)=0 "
            "AND EXISTS (SELECT 1 FROM post_pool pp WHERE pp.post_id=p.id)" + extra +
            " ORDER BY p.created_ts ASC, p.id ASC LIMIT ?", (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["_is_new"] = True
            d["account_uin"] = ""
            out.append(d)
        return out

    def plan_fill(self, now: datetime | None = None, days: int | None = None) -> dict:
        """一键排期（发布台，独立）：按库存天数把共享「已通过」分配到主频道排期。

        - 库存目标 = 库存天数 × 当前档位日目标（默认 7 天 × 14 = 98 条未发排期）；
        - 只从共享「已通过」里 status='approved' 且未被扩展占用的帖子分配；
        - 现有非钉住排期全部参与重铺，超出库存的部分退回「已通过」；
        - 钉住排期不动且占库存/当天名额；
        - 每号库存上限 >0 时，超出账号的排期（优先最晚的非钉住）退回「已通过」；
        - 重复内容自动跳过；幂等。
        """
        now = now or now_cst()
        inv = get_inventory(self.store, self.cfg)
        inv_days = int(days) if days else int(inv["days"])
        inv_days = max(1, min(60, inv_days))
        per_acc_limit = int(inv.get("per_account_limit") or 0)
        inventory_target = inv_days * int(self.day_target)

        pinned_rows = [dict(r) for r in self.store.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' AND COALESCE(pinned,0)=1 "
            "ORDER BY scheduled_at ASC, id ASC").fetchall()]
        pinned_future = 0
        for r in pinned_rows:
            pdt = parse(r.get("scheduled_at"))
            if pdt is not None and pdt >= now:
                pinned_future += 1

        existing = [dict(r) for r in self.store.conn.execute(
            "SELECT * FROM posts WHERE status='scheduled' AND COALESCE(pinned,0)=0 "
            "ORDER BY scheduled_at ASC, id ASC").fetchall()]
        existing_ids = {int(r["id"]) for r in existing}
        for r in existing:
            r["_is_new"] = False

        approved = self._main_pool_candidates(limit=5000)

        seen: set[str] = set()
        rows_seen = self.store.conn.execute(
            "SELECT id, status, content_hash FROM posts "
            "WHERE status IN ('published','scheduled') "
            "AND content_hash IS NOT NULL AND content_hash<>''").fetchall()
        for r in rows_seen:
            if int(r["id"]) in existing_ids:
                continue
            seen.add((r["content_hash"] or "").strip())
        kept_approved: list[dict] = []
        dup = 0
        for pitem in approved:
            h = (pitem.get("content_hash") or "").strip()
            if h and h in seen:
                self.store.reject(pitem["id"])
                self.store.set_error(pitem["id"], "与本频道已发内容重复，自动跳过")
                dup += 1
                continue
            if h:
                seen.add(h)
            kept_approved.append(pitem)

        pool = existing + kept_approved
        slots_needed = max(0, inventory_target - pinned_future)

        base = opday.op_day_of(now, *self.window)
        target_for = self._plan_day_targets(now)
        new_scheduled = 0
        repacked = 0
        filled_days = 0
        returned = 0
        idx = 0
        placed_total = 0
        max_off = inv_days + 7
        for off in range(max_off + 1):
            if idx >= len(pool) or placed_total >= slots_needed:
                break
            day = base + timedelta(days=off)
            ds = day.strftime("%Y-%m-%d")
            start, end = self._window(day, off == 0, now)
            if start >= end - MIN_LEAD:
                continue
            lo, hi = opday.day_range_str(ds, *self.window)
            pub_n = int(self.store.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE status='published' AND "
                "published_at>=? AND published_at<?", (lo, hi)).fetchone()["c"])
            pinned_n = int(self.store.conn.execute(
                "SELECT COUNT(*) c FROM posts WHERE status='scheduled' AND "
                "COALESCE(pinned,0)=1 AND scheduled_at>=? AND scheduled_at<?",
                (lo, hi)).fetchone()["c"])
            day_target = int(target_for(off) or 0)
            capacity = day_target - pub_n - pinned_n
            max_fit = int((end - start).total_seconds() // MIN_SPACING.total_seconds())
            capacity = min(capacity, max_fit)
            if capacity <= 0:
                continue
            take = min(capacity, slots_needed - placed_total, len(pool) - idx)
            if take <= 0:
                break
            chunk = pool[idx:idx + take]
            new_rows = [r for r in chunk if r.get("_is_new")]
            for r in new_rows:
                self.store.approve(r["id"], (end - timedelta(seconds=30)).strftime(FMT), "")
                self.store.set_pinned(r["id"], False)
            changed, used = self._place(chunk, ds, start, end, target=day_target)
            if len(used) < len(chunk):
                used_ids = {int(u["id"]) for u in used}
                for r in chunk:
                    if int(r["id"]) not in used_ids:
                        self._return_to_pool(int(r["id"]), "inventory_overflow")
                        returned += 1
                chunk = [r for r in chunk if int(r["id"]) in used_ids]
            n_new_used = sum(1 for r in used if r.get("_is_new"))
            new_scheduled += n_new_used
            repacked += changed
            filled_days += 1 if used else 0
            idx += len(used)
            placed_total += len(used)
            if len(used) == 0:
                break

        if idx < len(pool):
            rest = pool[idx:]
            for r in rest:
                if not r.get("_is_new"):
                    self._return_to_pool(int(r["id"]), "inventory_trim")
                    returned += 1
        pool_left = len(kept_approved) - new_scheduled
        if per_acc_limit > 0:
            srows = self.store.conn.execute(
                "SELECT id, account_uin, scheduled_at, pinned FROM posts "
                "WHERE status='scheduled' ORDER BY scheduled_at DESC, id DESC").fetchall()
            counts: dict[str, int] = {}
            for r in srows:
                u = str(r["account_uin"] or "")
                counts[u] = counts.get(u, 0) + 1
            for r in srows:
                u = str(r["account_uin"] or "")
                if counts.get(u, 0) <= per_acc_limit:
                    continue
                if int(r["pinned"] or 0):
                    continue
                self._return_to_pool(int(r["id"]), "account_inventory_trim")
                counts[u] -= 1
                returned += 1
        inv_after = inventory_summary(self.store, self.cfg, now=now)
        log.info("一键排期(发布台)：新排 %s，重铺 %s，退回已通过 %s，剩余已通过 %s，"
                 "重复跳过 %s，库存 %s/%s 条（%s 天）",
                 new_scheduled, repacked, returned, max(0, pool_left),
                 dup, inv_after.get("scheduled"), inventory_target, inv_days)
        return {"scheduled": new_scheduled, "repacked": repacked,
                "days": filled_days, "pending_left": max(0, pool_left),
                "returned": returned, "dup": dup,
                "inventory_days": inv_days, "inventory_target": inventory_target,
                "inventory_scheduled": inv_after.get("scheduled", 0),
                "per_account_limit": per_acc_limit}


def backfill_accounts(cfg: dict, store) -> int:
    """给历史 scheduled 帖子补 account_uin（按当天余量分配），返回补了几条。"""
    from . import accounts as accmod

    n = 0
    for r in store.scheduled_all():
        if (r.get("account_uin") or "").strip():
            continue
        pdt = parse(r.get("scheduled_at"))
        if not pdt:
            continue
        day = opday.op_day_of(pdt, *opday.win_strings(cfg)).strftime("%Y-%m-%d")
        uin = accmod.pick_for_day(cfg, store, day)
        if not uin:
            continue
        store.set_account(r["id"], uin)
        n += 1
    return n
