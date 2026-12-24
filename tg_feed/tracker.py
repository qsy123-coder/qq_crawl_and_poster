# -*- coding: utf-8 -*-
"""引流链接与 start 参数归因。"""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta

from .store import TgStore, now_str

_PAYLOAD_RE = re.compile(r"^/start(?:@\w+)?(?:\s+(\S+))?", re.I)


def make_token(cfg: dict, post_id: int, channel: str = "main") -> str:
    prefix = str((cfg.get("track") or {}).get("prefix") or "ch_main")
    return f"{prefix}_{channel}_{int(post_id)}"


def parse_token(tok: str) -> tuple[str, str, int]:
    """ch_main_main_12 -> (prefix, channel, post_id)。解析失败返回 ('','',0)。"""
    parts = str(tok or "").rsplit("_", 2)
    if len(parts) == 3 and parts[2].isdigit():
        return parts[0], parts[1], int(parts[2])
    return "", "", 0


def build_link(url: str, tok: str = "") -> str:
    if not url:
        return ""
    if not tok:
        return url
    u = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    q = [(k, v) for k, v in q if k != "start"]
    q.append(("start", tok))
    return urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q)))


def build_bot_link(bot_username: str, tok: str = "") -> str:
    name = str(bot_username or "").lstrip("@")
    if not name:
        return ""
    base = f"https://t.me/{name}"
    return f"{base}?start={urllib.parse.quote(tok)}" if tok else base


def parse_start_payload(text: str) -> str | None:
    m = _PAYLOAD_RE.match((text or "").strip())
    if not m:
        return None
    return m.group(1) or ""


def record_event(store: TgStore, tok: str, user_id: str = "",
                 kind: str = "click", ts: str | None = None) -> None:
    _, channel, post_id = parse_token(tok)
    store.conn.execute(
        "INSERT INTO tg_clicks(tok, channel, post_id, kind, user_id, ts) VALUES(?,?,?,?,?,?)",
        (str(tok or ""), channel, int(post_id), str(kind or "click"),
         str(user_id or ""), ts or now_str()))
    store.conn.commit()


def stats(store: TgStore, days: int = 7) -> dict:
    since = (datetime.now() - timedelta(days=max(1, days))).strftime("%Y-%m-%d %H:%M:%S")
    by_kind = {r["kind"]: int(r["c"]) for r in store.conn.execute(
        "SELECT kind, COUNT(*) c FROM tg_clicks GROUP BY kind")}
    total = sum(by_kind.values())
    clicks = by_kind.get("click", 0)
    conv = round(by_kind.get("register", 0) / clicks * 100, 1) if clicks else 0.0
    by_post = [dict(r) for r in store.conn.execute(
        "SELECT post_id, tok, COUNT(*) clicks, "
        "SUM(CASE WHEN kind='register' THEN 1 ELSE 0 END) registers, "
        "SUM(CASE WHEN kind='pay' THEN 1 ELSE 0 END) pays "
        "FROM tg_clicks GROUP BY post_id, tok ORDER BY clicks DESC LIMIT 20").fetchall()]
    by_day = [dict(r) for r in store.conn.execute(
        "SELECT substr(ts,1,10) day, "
        "SUM(CASE WHEN kind='click' THEN 1 ELSE 0 END) clicks, "
        "SUM(CASE WHEN kind='register' THEN 1 ELSE 0 END) registers, "
        "SUM(CASE WHEN kind='pay' THEN 1 ELSE 0 END) pays "
        "FROM tg_clicks WHERE ts>=? GROUP BY substr(ts,1,10) "
        "ORDER BY day DESC LIMIT 14", (since,)).fetchall()]
    return {"total": total, "by_kind": by_kind, "clicks": clicks,
            "registers": by_kind.get("register", 0), "pays": by_kind.get("pay", 0),
            "click_to_register_pct": conv, "by_post": by_post, "by_day": by_day}


def format_report(store: TgStore) -> str:
    s = stats(store)
    lines = [
        "📊 TG 引流统计",
        f"点击 {s['clicks']} · 注册 {s['registers']} · 付费 {s['pays']} · 点击→注册 {s['click_to_register_pct']}%",
    ]
    for row in s["by_post"][:10]:
        lines.append(f"#{row['post_id']} ({row['tok']}): 点击 {row['clicks']} / 注册 {row['registers']}")
    return "\n".join(lines)
