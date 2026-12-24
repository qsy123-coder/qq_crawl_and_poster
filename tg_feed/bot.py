# -*- coding: utf-8 -*-
"""讨论群/私聊 Bot：处理 /start 链接归因、欢迎菜单、/stats 统计。

用法：python -m tg_feed.bot
"""
from __future__ import annotations

import argparse
import json
import logging
import time

from . import config as tgcfg
from . import publisher_tg as pub
from . import tracker
from .store import TgStore

log = logging.getLogger("tg_feed.bot")


def _welcome_keyboard(cfg: dict, tok: str = "") -> dict | None:
    tg = tgcfg.tg_cfg(cfg)
    ch = tg.get("channel") or {}
    rows = []
    url = str(ch.get("website_url") or "").strip()
    if url:
        btn = {"text": "进入网站", "url": tracker.build_link(url, tok)}
        rows.append([btn])
    username = str(ch.get("username") or "").strip().lstrip("@")
    if username:
        rows.append([{"text": "返回频道", "url": f"https://t.me/{username}"}])
    return {"inline_keyboard": rows} if rows else None


def handle_start(cfg: dict, store: TgStore, user_id: str, text: str,
                 bot=None, chat_id: str | None = None) -> dict:
    """处理 /start [payload]：记录点击事件并回复欢迎语。bot 为 BotClient 或可注入。"""
    tok = tracker.parse_start_payload(text)
    if tok is None:
        return {"ok": False, "ignored": True}
    if tok:
        tracker.record_event(store, tok, user_id=str(user_id), kind="click")
    tg = tgcfg.tg_cfg(cfg)
    welcome = str((tg.get("bot") or {}).get("welcome_text")
                  or "欢迎来到本频道讨论群。")
    kb = _welcome_keyboard(cfg, tok)
    result = {"ok": True, "tok": tok, "text": welcome}
    if bot is not None:
        params = {"chat_id": chat_id or user_id, "text": welcome}
        if kb:
            params["reply_markup"] = kb
        try:
            res = bot.call("sendMessage", params)
            result["message_id"] = res.get("message_id") if isinstance(res, dict) else 0
        except Exception as e:
            result["ok"] = False
            result["error"] = str(e)
    return result


def handle_update(cfg: dict, store: TgStore, update: dict, bot=None) -> dict:
    msg = update.get("message") or update.get("edited_message") or {}
    if not msg:
        return {"ok": False, "ignored": True}
    text = msg.get("text") or ""
    uid = str((msg.get("from") or {}).get("id") or "")
    chat_id = str((msg.get("chat") or {}).get("id") or uid)
    if text.startswith("/start"):
        return handle_start(cfg, store, uid, text, bot=bot, chat_id=chat_id)
    if text.startswith("/stats"):
        tg = tgcfg.tg_cfg(cfg)
        admins = {str(x) for x in ((tg.get("bot") or {}).get("admin_ids") or [])}
        if admins and uid not in admins:
            return {"ok": False, "error": "not admin"}
        rep = tracker.format_report(store)
        if bot is not None:
            bot.call("sendMessage", {"chat_id": chat_id, "text": rep})
        return {"ok": True, "text": rep}
    if text.startswith("/ping"):
        if bot is not None:
            bot.call("sendMessage", {"chat_id": chat_id, "text": "pong"})
        return {"ok": True}
    return {"ok": False, "ignored": True}


def poll_once(cfg: dict, store: TgStore, bot=None, timeout: int | None = None) -> int:
    tg = tgcfg.tg_cfg(cfg)
    bot = bot or pub._client_for(cfg)
    tmo = int(timeout if timeout is not None else (tg.get("bot") or {}).get("poll_timeout", 25))
    offset = int(store.get_setting("bot_offset", "0") or 0)
    updates = bot.call("getUpdates", {"offset": offset, "timeout": tmo,
                                      "allowed_updates": json.dumps(["message"])})
    n = 0
    for u in (updates or []):
        n += 1
        uid = int(u.get("update_id") or 0)
        if uid >= offset:
            offset = uid + 1
        try:
            handle_update(cfg, store, u, bot=bot)
        except Exception:
            log.exception("处理 update 失败")
    if n:
        store.set_setting("bot_offset", str(offset))
    return n


def poll_forever(cfg: dict, store: TgStore) -> None:
    log.info("TG bot 开始轮询")
    while True:
        try:
            poll_once(cfg, store)
        except Exception as e:
            log.warning("poll 出错: %s", e)
            time.sleep(3)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="TG 讨论群/私聊 Bot")
    ap.add_argument("-c", "--config", default=None)
    ap.add_argument("--once", action="store_true", help="只轮询一次")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = tgcfg.load(args.config)
    store = TgStore(tgcfg.resolve_path(tgcfg.tg_cfg(cfg).get("db"), "data/tg_feed.db"))
    try:
        if args.once:
            print(poll_once(cfg, store))
        else:
            poll_forever(cfg, store)
    finally:
        store.close()


if __name__ == "__main__":
    main()
