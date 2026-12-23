# -*- coding: utf-8 -*-
"""运营日口径：窗口 12:30 → 次日 01:00 算同一个运营日。

- 运营日 D 的窗口是 [D 12:30:00, D+1 01:00:00)；
- 00:00–01:00 发出的帖子属于前一天 D；
- 01:00–12:30 是窗口外的空档，用于规划当天（D）的 12:30 开窗。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

FMT = "%Y-%m-%d %H:%M:%S"
DEFAULT_START = "12:30"
DEFAULT_END = "01:00"


def parse_hhmm(s: str | None, default: str) -> tuple[int, int]:
    try:
        h, m = str(s or default).split(":")
        return int(h), int(m)
    except Exception:
        h, m = default.split(":")
        return int(h), int(m)


def win_strings(cfg: dict) -> tuple[str, str]:
    w = (cfg.get("publish") or {}).get("daily_window") or [DEFAULT_START, DEFAULT_END]
    try:
        return str(w[0]), str(w[1])
    except Exception:
        return DEFAULT_START, DEFAULT_END


def window_bounds(day: date, ws: str = DEFAULT_START,
                  we: str = DEFAULT_END) -> tuple[datetime, datetime]:
    sh, sm = parse_hhmm(ws, DEFAULT_START)
    eh, em = parse_hhmm(we, DEFAULT_END)
    start = datetime.combine(day, time(sh, sm))
    end = datetime.combine(day, time(eh, em))
    if end <= start:
        end += timedelta(days=1)
    return start, end


def op_day_of(dt: datetime, ws: str = DEFAULT_START,
              we: str = DEFAULT_END) -> date:
    """时间点所属运营日。窗口跨零点时，00:00–窗口结束算前一天。"""
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    sh, sm = parse_hhmm(ws, DEFAULT_START)
    eh, em = parse_hhmm(we, DEFAULT_END)
    t = (dt.hour, dt.minute)
    if (eh, em) <= (sh, sm) and t < (eh, em):
        return dt.date() - timedelta(days=1)
    return dt.date()


def op_day_now(ws: str = DEFAULT_START, we: str = DEFAULT_END) -> date:
    return op_day_of(datetime.now(), ws, we)


def op_day_str(dt: datetime | None = None, ws: str = DEFAULT_START,
               we: str = DEFAULT_END) -> str:
    dt = dt or datetime.now()
    return op_day_of(dt, ws, we).strftime("%Y-%m-%d")


def day_bounds(day, ws: str = DEFAULT_START,
               we: str = DEFAULT_END) -> tuple[datetime, datetime]:
    d = date.fromisoformat(day) if isinstance(day, str) else day
    return window_bounds(d, ws, we)


def day_range_str(day: str, ws: str = DEFAULT_START,
                  we: str = DEFAULT_END) -> tuple[str, str]:
    s, e = day_bounds(day, ws, we)
    return s.strftime(FMT), e.strftime(FMT)


def in_window(dt: datetime, ws: str = DEFAULT_START,
              we: str = DEFAULT_END) -> bool:
    n = dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
    s, e = window_bounds(op_day_of(n, ws, we), ws, we)
    return s <= n < e
