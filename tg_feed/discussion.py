# -*- coding: utf-8 -*-
"""讨论群自动评论 + 群资料/置顶导航配置。

发布成功后用 Telethon 用户账号在关联讨论群（channel.discussion_group）里给
频道帖自动发一条带归因链接的评论，提升帖子的评论数并把流量导向网站/群。

用法：
  python -m tg_feed.discussion sync --limit 50   # 给最近已发帖补评论（幂等）
  python -m tg_feed.discussion setup             # 改群标题/简介 + 置顶导航
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging

from . import config as tgcfg
from . import tracker
from .store import TgStore

log = logging.getLogger("tg_feed.discussion")

DEFAULT_COMMENT_TEMPLATE = "更多福利/合集 👉 {link}\n频道 @{channel}｜交流群 {group}"
DEFAULT_CFG = {
    "enabled": True,
    "auto_comment": True,
    "comment_template": DEFAULT_COMMENT_TEMPLATE,
    "group_title": "",
    "group_about": "",
    "pinned_nav_text": "",
    "delay_seconds": 0,
}


def discussion_cfg(tg: dict) -> dict:
    out = dict(DEFAULT_CFG)
    raw = tg.get("discussion")
    if isinstance(raw, dict):
        out.update(raw)
    return out


def _group_spec(tg: dict) -> str:
    d = discussion_cfg(tg)
    ch = tg.get("channel") or {}
    return str(d.get("group") or ch.get("discussion_group") or "").strip()


def _channel_username(tg: dict) -> str:
    ch = tg.get("channel") or {}
    return str(ch.get("username") or "").strip().lstrip("@")


def comment_text(cfg: dict, post: dict, tok: str) -> str:
    """按模板生成评论正文。占位符：{link} {website} {channel} {group} {title}"""
    tg = tgcfg.tg_cfg(cfg)
    d = discussion_cfg(tg)
    ch = tg.get("channel") or {}
    website = str(ch.get("website_url") or "").strip()
    link = tracker.build_link(website, tok) if website else (
        f"https://t.me/{_channel_username(tg)}?start={tok}" if tok else "")
    group = _group_spec(tg)
    lines = str(post.get("caption") or "").strip().splitlines()
    title = lines[0][:40] if lines else ""
    tpl = str(d.get("comment_template") or DEFAULT_COMMENT_TEMPLATE)
    repl = {
        "{link}": link,
        "{website}": website,
        "{channel}": _channel_username(tg),
        "{group}": group,
        "{title}": title,
    }
    out = tpl
    for k, v in repl.items():
        out = out.replace(k, v)
    return out.strip()


def _parse_proxy(proxy: str):
    from .collector_tg import _parse_proxy as pp
    return pp(proxy)


def _make_client(cfg: dict):
    from telethon import TelegramClient
    tg = tgcfg.tg_cfg(cfg)
    api = tg.get("api") or {}
    api_id = int(api.get("api_id") or 0)
    api_hash = str(api.get("api_hash") or "")
    if not api_id or not api_hash:
        raise RuntimeError("tg.api.api_id/api_hash 未配置")
    session = str(tgcfg.resolve_path(api.get("session"), "data/tg/main"))
    return TelegramClient(session, api_id, api_hash,
                          proxy=_parse_proxy(api.get("proxy") or ""))


def _channel_spec(tg: dict):
    ch = tg.get("channel") or {}
    cid = str(ch.get("id") or "").strip()
    if cid:
        return int(cid) if cid.lstrip("-").isdigit() else cid
    name = _channel_username(tg)
    return f"@{name}" if name else ""


def _first_msg_id(msg_ids) -> int:
    if isinstance(msg_ids, (int, str)):
        parts = str(msg_ids).split(",")
    else:
        parts = [str(x) for x in (msg_ids or [])]
    for x in parts:
        s = str(x).strip()
        if s.lstrip("-").isdigit() and int(s) > 0:
            return int(s)
    return 0


async def _send_comments_async(cfg: dict, store: TgStore, targets: list[dict],
                               client=None) -> list[dict]:
    """targets: [{"post_id", "channel_msg_id", "text"}]；返回每条结果。"""
    tg = tgcfg.tg_cfg(cfg)
    d = discussion_cfg(tg)
    group_spec = _group_spec(tg)
    if not group_spec:
        return [{"ok": False, "error": "未配置讨论群（channel.discussion_group）"}
                for _ in targets]
    own = client is None
    if own:
        client = _make_client(cfg)
    results = []
    connected = False
    try:
        if own:
            await client.connect()
            connected = True
            if not await client.is_user_authorized():
                raise RuntimeError("Telethon session 未登录")
        # Telethon 的 comment_to 需要传频道实体（内部先解析关联讨论群再发到群里）
        chan_spec = _channel_spec(tg)
        channel = await client.get_entity(chan_spec) if chan_spec else None
        if channel is None:
            raise RuntimeError("未配置目标频道（channel.id/username）")
        delay = float(d.get("delay_seconds") or 0)
        for i, t in enumerate(targets):
            pid = int(t.get("post_id") or 0)
            cid = int(t.get("channel_msg_id") or 0)
            if not cid:
                results.append({"ok": False, "post_id": pid, "error": "缺少 channel_msg_id"})
                continue
            if store.discussion_done(pid, cid, "comment"):
                results.append({"ok": True, "post_id": pid, "skipped": "already",
                                "channel_msg_id": cid})
                continue
            if i and delay:
                await asyncio.sleep(delay)
            try:
                sent = await client.send_message(channel, t.get("text") or "",
                                                 comment_to=cid, link_preview=True)
                gid = int(getattr(sent, "id", 0) or 0)
                store.log_discussion(pid, cid, group_spec, "comment", "ok", gid)
                results.append({"ok": True, "post_id": pid, "channel_msg_id": cid,
                                "group_msg_id": gid})
            except Exception as e:
                store.log_discussion(pid, cid, group_spec, "comment", "failed", 0,
                                     str(e)[:300])
                results.append({"ok": False, "post_id": pid, "error": str(e)[:300]})
        return results
    finally:
        if own and connected:
            await client.disconnect()


def _targets(cfg: dict, store: TgStore, targets: list[tuple[int, int]]) -> list[dict]:
    out = []
    for pid, cid in targets:
        post = store.get(int(pid)) or {"id": int(pid), "caption": ""}
        tok = tracker.make_token(tgcfg.tg_cfg(cfg), int(pid))
        out.append({"post_id": int(pid), "channel_msg_id": int(cid),
                    "text": comment_text(cfg, post, tok)})
    return out


def sync_post(cfg: dict, store: TgStore, post_id: int, msg_ids,
              client=None) -> dict:
    """发布后调用：给刚发布的频道帖发讨论群评论。失败不影响发布结果。"""
    tg = tgcfg.tg_cfg(cfg)
    d = discussion_cfg(tg)
    if not d.get("enabled", True) or not d.get("auto_comment", True):
        return {"ok": True, "skipped": "disabled"}
    if not _group_spec(tg):
        return {"ok": True, "skipped": "no_group"}
    cid = _first_msg_id(msg_ids)
    if not cid:
        return {"ok": False, "error": "缺少频道消息 id"}
    if store.discussion_done(int(post_id), cid, "comment"):
        return {"ok": True, "skipped": "already", "channel_msg_id": cid}
    targets = _targets(cfg, store, [(int(post_id), cid)])
    try:
        res = asyncio.run(_send_comments_async(cfg, store, targets, client=client))
        r = res[0] if res else {"ok": False, "error": "empty"}
        store.log_run("discussion", bool(r.get("ok")),
                      f"post={post_id} msg={cid} {r.get('error') or ''}".strip())
        return r
    except Exception as e:
        store.log_run("discussion", False, f"post={post_id} {e}")
        return {"ok": False, "error": str(e)[:300]}


def sync_recent(cfg: dict, store: TgStore, limit: int = 50, client=None) -> dict:
    """回填：给最近已发布、尚未评论的帖子补评论。"""
    tg = tgcfg.tg_cfg(cfg)
    d = discussion_cfg(tg)
    if not d.get("enabled", True) or not _group_spec(tg):
        return {"ok": True, "skipped": "disabled", "count": 0}
    rows = store.conn.execute(
        "SELECT id, published_msg_id FROM tg_posts WHERE status='published' "
        "AND published_msg_id != '' ORDER BY published_at DESC, id DESC LIMIT ?",
        (int(limit),)).fetchall()
    pairs = []
    for r in rows:
        cid = _first_msg_id(r["published_msg_id"])
        if cid and not store.discussion_done(int(r["id"]), cid, "comment"):
            pairs.append((int(r["id"]), cid))
    if not pairs:
        return {"ok": True, "count": 0, "skipped": "none"}
    targets = _targets(cfg, store, pairs)
    try:
        res = asyncio.run(_send_comments_async(cfg, store, targets, client=client))
        ok_n = sum(1 for x in res if x.get("ok"))
        store.log_run("discussion", ok_n == len(res),
                      f"backfill {ok_n}/{len(res)}")
        return {"ok": ok_n == len(res), "count": len(res), "ok_count": ok_n,
                "results": res}
    except Exception as e:
        store.log_run("discussion", False, f"backfill {e}")
        return {"ok": False, "error": str(e)[:300], "count": 0}


async def _setup_async(cfg: dict, store: TgStore, client=None) -> dict:
    from telethon.tl.functions.channels import EditTitleRequest
    from telethon.tl.functions.messages import EditChatAboutRequest
    tg = tgcfg.tg_cfg(cfg)
    d = discussion_cfg(tg)
    spec = _group_spec(tg)
    if not spec:
        return {"ok": False, "error": "未配置讨论群"}
    own = client is None
    if own:
        client = _make_client(cfg)
    connected = False
    out = {"ok": True, "group": spec}
    try:
        if own:
            await client.connect()
            connected = True
            if not await client.is_user_authorized():
                raise RuntimeError("Telethon session 未登录")
        group = await client.get_entity(spec)
        if d.get("group_title"):
            try:
                await client(EditTitleRequest(channel=group, title=str(d["group_title"])[:128]))
                out["title"] = d["group_title"]
            except Exception as e:
                out["title_error"] = str(e)[:200]
        if d.get("group_about"):
            try:
                await client(EditChatAboutRequest(peer=group, about=str(d["group_about"])[:255]))
                out["about"] = d["group_about"]
            except Exception as e:
                out["about_error"] = str(e)[:200]
        nav = str(d.get("pinned_nav_text") or "").strip()
        if nav:
            try:
                old_id = int(store.get_setting("discussion_nav_msg_id", "0") or 0)
                if old_id:
                    try:
                        await client.edit_message(group, old_id, nav)
                        out["nav_msg_id"] = old_id
                    except Exception:
                        old_id = 0
                if not old_id:
                    sent = await client.send_message(group, nav, link_preview=True)
                    out["nav_msg_id"] = int(getattr(sent, "id", 0) or 0)
                if out.get("nav_msg_id"):
                    store.set_setting("discussion_nav_msg_id", str(out["nav_msg_id"]))
                    try:
                        await client.pin_message(group, int(out["nav_msg_id"]))
                        out["nav_pinned"] = True
                    except Exception as e:
                        out["pin_error"] = str(e)[:200]
            except Exception as e:
                out["nav_error"] = str(e)[:200]
        return out
    finally:
        if own and connected:
            await client.disconnect()


def setup_group(cfg: dict, store: TgStore, client=None) -> dict:
    try:
        return asyncio.run(_setup_async(cfg, store, client=client))
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="TG 讨论群自动评论/群配置")
    ap.add_argument("-c", "--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ps = sub.add_parser("sync", help="给最近已发布帖补讨论群评论（幂等）")
    ps.add_argument("--limit", type=int, default=50)
    sub.add_parser("setup", help="更新讨论群标题/简介+置顶导航")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = tgcfg.load(args.config)
    store = TgStore(tgcfg.resolve_path(tgcfg.tg_cfg(cfg).get("db"), "data/tg_feed.db"))
    try:
        if args.cmd == "sync":
            r = sync_recent(cfg, store, limit=args.limit)
        else:
            r = setup_group(cfg, store)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
