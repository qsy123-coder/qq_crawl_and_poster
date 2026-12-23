#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
QQ 群合并聊天记录（合并转发 / 聊天记录卡片）采集器
协议端：NapCat / Lagrange.OneBot 等 OneBot 11 实现

用法:
  python collector.py check
  python collector.py scan    --group 1127523449 --pages 50
  python collector.py collect --group 1127523449 --pages 200 --since 2026-01-01
  python collector.py send    --group 1127523449 --to 1420286242 --mode both
  python collector.py run     --group 1127523449 --pages 200 --send
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "out"
NAPCAT_DEFAULT_DIR = Path(r"F:\Projects\bots\napcat")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


# --------------------------------------------------------------------------
# 配置 / HTTP
# --------------------------------------------------------------------------

def _find_napcat_http() -> dict | None:
    cfg_dir = NAPCAT_DEFAULT_DIR / "config"
    if not cfg_dir.is_dir():
        return None
    for p in sorted(cfg_dir.glob("onebot11_*.json")):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for s in (obj.get("network") or {}).get("httpServers") or []:
            if s.get("enable", True) and s.get("port"):
                return {
                    "base_url": f"http://{s.get('host') or '127.0.0.1'}:{s['port']}",
                    "token": s.get("token") or "",
                }
    return None


def load_config(args) -> dict:
    cfg = {
        "base_url": "http://127.0.0.1:3000",
        "token": "",
        "out": str(DEFAULT_OUT),
        "send_to": None,
    }
    path = Path(args.config) if getattr(args, "config", None) else ROOT / "config.json"
    if path.is_file():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[!] 读取 {path} 失败: {e}")
    else:
        found = _find_napcat_http()
        if found:
            cfg.update(found)
    if getattr(args, "base_url", None):
        cfg["base_url"] = args.base_url
    if getattr(args, "token", None) is not None and getattr(args, "token", None) != "":
        cfg["token"] = args.token
    if getattr(args, "out", None):
        cfg["out"] = args.out
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


class OneBotError(RuntimeError):
    pass


class OneBot:
    def __init__(self, base_url: str, token: str = "", timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.token = token or ""
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, action: str, **params):
        url = f"{self.base_url}/{action}"
        body = json.dumps(params, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "qq-multimsg-collector/1.0",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read()[:500].decode("utf-8", "replace")
            raise OneBotError(f"{action}: HTTP {e.code} {detail}") from e
        except urllib.error.URLError as e:
            raise OneBotError(f"{action}: 无法连接 {self.base_url} ({e.reason})") from e
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except Exception as e:
            raise OneBotError(f"{action}: 返回不是 JSON: {raw[:300]!r}") from e
        ret = obj.get("retcode", 0)
        if obj.get("status") in ("failed", "error") or ret not in (0, None):
            msg = obj.get("message") or obj.get("wording") or obj.get("data")
            raise OneBotError(f"{action}: retcode={ret} {msg}")
        return obj.get("data")

    # ---- 常用封装 ----
    def login_info(self):
        return self.call("get_login_info") or {}

    def group_info(self, group_id):
        return self.call("get_group_info", group_id=group_id) or {}

    def history(self, group_id, message_seq=None, count=50, reverse=False):
        p = {
            "group_id": group_id,
            "count": count,
            "parse_mult_msg": False,
            "disable_get_url": True,
            "reverseOrder": bool(reverse),
            "reverse_order": bool(reverse),
        }
        p["message_seq"] = str(message_seq) if message_seq else "0"
        return self.call("get_group_msg_history", **p) or {}

    def forward(self, ref):
        return self.call("get_forward_msg", id=str(ref)) or {}


# --------------------------------------------------------------------------
# 记录解析
# --------------------------------------------------------------------------

def _json_card(seg) -> dict | None:
    if not isinstance(seg, dict) or seg.get("type") != "json":
        return None
    raw = (seg.get("data") or {}).get("data")
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def extract_resid(seg) -> str | None:
    """从 json/xml 卡片里取 multimsg resid。"""
    card = _json_card(seg)
    if card:
        if card.get("app") != "com.tencent.multimsg":
            return None
        return ((card.get("meta") or {}).get("detail") or {}).get("resid")
    if seg.get("type") == "xml":
        raw = (seg.get("data") or {}).get("data") or ""
        m = re.search(r'm_resid\s*=\s*["\']([^"\']+)["\']', raw)
        return m.group(1) if m else None
    return None


def card_title(seg, sender_name: str) -> str:
    card = _json_card(seg)
    if card:
        detail = (card.get("meta") or {}).get("detail") or {}
        for k in ("title", "summary", "desc"):
            if detail.get(k):
                return str(detail[k])
        for item in detail.get("news") or []:
            if item.get("text"):
                return str(item["text"])
    if seg.get("type") == "xml":
        raw = (seg.get("data") or {}).get("data") or ""
        m = re.search(r"<title[^>]*>([^<]+)</title>", raw)
        if m:
            return html.unescape(m.group(1))
    return f"{sender_name}的聊天记录"


def forward_refs(seg, card_msg) -> tuple[list[str], str | None]:
    """返回可尝试的 get_forward_msg id 列表与 resid。"""
    ids: list[str] = []
    resid = extract_resid(seg)
    if isinstance(seg, dict) and seg.get("type") == "forward":
        fid = (seg.get("data") or {}).get("id")
        if fid:
            ids.append(str(fid))
    if card_msg.get("message_id") is not None:
        ids.append(str(card_msg["message_id"]))
    if resid:
        ids.append(str(resid))
    # 去重保序
    return list(dict.fromkeys(ids)), resid


def is_forward_card(seg, card_msg) -> bool:
    if isinstance(seg, dict) and seg.get("type") == "forward":
        return True
    if extract_resid(seg):
        return True
    return False


def normalize_nodes(messages) -> list[dict]:
    """把 get_forward_msg 返回的 node/message 统一成带 message 数组的节点。"""
    out = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "node":
            d = item.get("data") or {}
            content = d.get("content") or d.get("message") or []
            node = {
                "user_id": d.get("user_id") or d.get("uin") or 0,
                "nickname": d.get("nickname") or d.get("name") or "",
                "time": int(d.get("time") or 0),
                "message": content,
            }
        else:
            sender = item.get("sender") or {}
            node = {
                "user_id": sender.get("user_id") or item.get("user_id") or 0,
                "nickname": sender.get("card") or sender.get("nickname") or item.get("nickname") or "",
                "time": int(item.get("time") or 0),
                "message": item.get("message") or [],
                "message_id": item.get("message_id"),
            }
        node["message"] = _normalize_segments(node["message"])
        out.append(node)
    return out


def _normalize_segments(segs):
    if isinstance(segs, str):
        return [{"type": "text", "data": {"text": segs}}]
    return segs if isinstance(segs, list) else []


def expand_nested(ob: OneBot, nodes, depth=0, max_depth=3, log=print):
    """递归展开节点里的嵌套 forward；优先用已内嵌 content。"""
    if depth >= max_depth:
        return nodes
    for node in nodes:
        for seg in node.get("message") or []:
            if not isinstance(seg, dict) or seg.get("type") != "forward":
                continue
            d = seg.get("data") or {}
            content = d.get("content")
            if content:
                children = normalize_nodes(content)
            else:
                children = []
                for ref in [d.get("id")]:
                    if not ref:
                        continue
                    try:
                        children = normalize_nodes(ob.forward(ref).get("messages"))
                        break
                    except OneBotError as e:
                        log(f"    [!] 嵌套转发 {ref} 获取失败: {e}")
            if children:
                seg["data"]["children"] = expand_nested(ob, children, depth + 1, max_depth, log)
    return nodes


# --------------------------------------------------------------------------
# 扫描 / 采集
# --------------------------------------------------------------------------

def parse_date(s: str | None) -> int:
    if not s:
        return 0
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return int(dt.datetime.strptime(s, fmt).timestamp())
        except ValueError:
            pass
    raise SystemExit(f"无法解析日期: {s}")


def scan_cards(ob: OneBot, group_id: int, pages: int, page_size: int,
               since: int, until: int, max_cards: int = 0) -> list[dict]:
    seen: dict[str, dict] = {}
    anchor = None
    cards: list[dict] = []
    for page in range(1, pages + 1):
        try:
            data = ob.history(group_id, anchor, page_size, reverse=bool(anchor))
        except OneBotError as e:
            if page == 1:
                raise
            print(f"  [i] 第 {page} 页结束: {e}")
            break
        msgs = data.get("messages") or []
        if not msgs:
            break
        new = 0
        for m in msgs:
            mid = str(m.get("message_id"))
            if mid in seen:
                continue
            seen[mid] = m
            new += 1
            ts = int(m.get("time") or 0)
            if since and ts and ts < since:
                continue
            if until and ts and ts > until:
                continue
            segs = m.get("message") or []
            for seg in segs:
                if is_forward_card(seg, m):
                    refs, resid = forward_refs(seg, m)
                    sender = m.get("sender") or {}
                    name = sender.get("card") or sender.get("nickname") or str(sender.get("user_id") or "")
                    cards.append({
                        "card_message_id": str(m.get("message_id")),
                        "card_seq": m.get("message_seq"),
                        "time": ts,
                        "sender": sender,
                        "sender_name": name,
                        "title": card_title(seg, name),
                        "refs": refs,
                        "resid": resid,
                        "seg_type": seg.get("type"),
                    })
        msgs_sorted = sorted(msgs, key=lambda x: int(x.get("time") or 0))
        oldest = msgs_sorted[0]
        oldest_ts = int(oldest.get("time") or 0)
        print(f"  [扫描] 第 {page} 页: {len(msgs)} 条, 新增 {new}, 累计卡片 {len(cards)}, "
              f"最旧 {oldest_ts and dt.datetime.fromtimestamp(oldest_ts).strftime('%Y-%m-%d %H:%M')}")
        if max_cards and len(cards) >= max_cards:
            break
        if new == 0:
            break
        if since and oldest_ts and oldest_ts < since:
            break
        anchor = oldest.get("message_id")
    # 按时间排序、去重
    uniq = {}
    for c in sorted(cards, key=lambda x: (x["time"], int(x["card_seq"] or 0))):
        uniq[c["card_message_id"]] = c
    return list(uniq.values())


def fetch_card(ob: OneBot, card: dict, max_depth: int, log=print) -> list[dict]:
    errors = []
    for ref in card["refs"]:
        try:
            data = ob.forward(ref)
            nodes = normalize_nodes(data.get("messages"))
            if nodes:
                return expand_nested(ob, nodes, 0, max_depth, log)
            errors.append(f"{ref}: 空结果")
        except OneBotError as e:
            errors.append(f"{ref}: {e}")
    raise OneBotError("; ".join(errors) or "无可用引用")


# --------------------------------------------------------------------------
# 媒体下载 / 渲染
# --------------------------------------------------------------------------

MEDIA_TYPES = {"image", "video", "record", "file"}


def _safe_name(name: str, fallback: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", name or "").strip(" .")
    return (name[:80] or fallback)


def download_media(nodes, media_dir: Path, log=print, max_bytes=200 * 1024 * 1024):
    media_dir.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener()
    n_ok = n_fail = 0

    def walk(ns):
        nonlocal n_ok, n_fail
        for node in ns:
            for seg in node.get("message") or []:
                if not isinstance(seg, dict):
                    continue
                t = seg.get("type")
                if t == "forward" and (seg.get("data") or {}).get("children"):
                    walk(seg["data"]["children"])
                    continue
                if t not in MEDIA_TYPES:
                    continue
                d = seg.get("data") or {}
                url = d.get("url")
                if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                    continue
                base = os.path.basename(urllib.parse.urlparse(url).path) or f"{t}.bin"
                name = _safe_name(d.get("name") or base, f"{t}.bin")
                digest = hashlib.sha1(url.encode()).hexdigest()[:10]
                dest = media_dir / f"{digest}_{name}"
                if dest.exists() and dest.stat().st_size > 0:
                    d["local_path"] = str(dest.relative_to(media_dir.parent))
                    n_ok += 1
                    continue
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://q.qq.com/"})
                    with opener.open(req, timeout=60) as r:
                        size = int(r.headers.get("Content-Length") or 0)
                        if size > max_bytes:
                            raise ValueError(f"超过 {max_bytes} 字节")
                        data = r.read()
                    dest.write_bytes(data)
                    d["local_path"] = str(dest.relative_to(media_dir.parent))
                    d["local_size"] = len(data)
                    n_ok += 1
                except Exception as e:
                    n_fail += 1
                    log(f"    [媒体] 失败 {t}: {e}")
    walk(nodes)
    return n_ok, n_fail


def seg_text(seg) -> str:
    if not isinstance(seg, dict):
        return str(seg)
    t = seg.get("type")
    d = seg.get("data") or {}
    if t == "text":
        return d.get("text", "")
    if t == "at":
        return f"@{d.get('name') or d.get('qq')}"
    if t == "image":
        return "[图片]"
    if t == "face":
        return "[表情]"
    if t == "mface":
        return f"[{d.get('summary') or '表情'}]"
    if t == "record":
        return "[语音]"
    if t == "video":
        return "[视频]"
    if t == "file":
        return f"[文件 {d.get('name') or d.get('file') or ''}]"
    if t == "forward":
        n = len((d.get("children") or []))
        return f"[聊天记录 {n}条]" if n else "[聊天记录]"
    if t == "json":
        return "[卡片]"
    if t == "xml":
        return "[XML卡片]"
    if t == "reply":
        return ""
    if t == "node":
        return "[节点]"
    return f"[{t}]"


def node_time(node) -> str:
    ts = int(node.get("time") or 0)
    if not ts:
        return ""
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def render_text(record: dict) -> str:
    lines = [f"群 {record['group_id']} / {record.get('title') or ''}",
             f"卡片消息ID: {record['card'].get('message_id')}  采集时间: {record.get('fetched_at')}",
             "=" * 60]

    def walk(nodes, indent=0):
        for n in nodes:
            text = "".join(seg_text(s) for s in n.get("message") or [])
            prefix = "  " * indent
            lines.append(f"{prefix}{node_time(n)} {n.get('nickname')}({n.get('user_id')}): {text}")
            for s in n.get("message") or []:
                if isinstance(s, dict) and s.get("type") == "forward":
                    ch = (s.get("data") or {}).get("children") or []
                    if ch:
                        lines.append(f"{prefix}  -- 嵌套聊天记录 {len(ch)} 条 --")
                        walk(ch, indent + 2)
    walk(record.get("nodes") or [])
    return "\n".join(lines)


CSS = """
body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;background:#f2f3f5;margin:0;padding:24px;color:#222}
.wrap{max-width:900px;margin:0 auto}
.card{background:#fff;border-radius:12px;padding:20px 24px;box-shadow:0 1px 4px rgba(0,0,0,.08);margin-bottom:16px}
h1{font-size:18px;margin:0 0 4px}.meta{color:#888;font-size:12px}
.msg{display:flex;gap:10px;padding:6px 0;border-bottom:1px solid #f0f0f0}
.msg:last-child{border-bottom:0}
.avatar{width:34px;height:34px;border-radius:50%;background:#d9e7ff;color:#3a6fd8;display:flex;align-items:center;justify-content:center;font-size:14px;flex:0 0 34px}
.body{min-width:0}.who{font-size:12px;color:#666;margin-bottom:2px}.who b{color:#3a6fd8;font-weight:600}
.txt{white-space:pre-wrap;word-break:break-word;font-size:14px;line-height:1.6}
img{max-width:260px;max-height:260px;border-radius:8px;margin-top:4px;display:block}
details{margin:6px 0 6px 44px;background:#f7f8fa;border-radius:8px;padding:8px 12px}
summary{cursor:pointer;color:#3a6fd8;font-size:13px}
"""


def render_html(record: dict) -> str:
    def msg_html(n, indent=0):
        text_parts, imgs, nested = [], [], []
        for s in n.get("message") or []:
            if not isinstance(s, dict):
                continue
            t = s.get("type")
            d = s.get("data") or {}
            if t == "image":
                src = d.get("local_path") or d.get("url") or ""
                if src:
                    imgs.append(f'<img src="{html.escape(src)}" loading="lazy">')
                else:
                    text_parts.append("[图片]")
            elif t == "forward":
                ch = d.get("children") or []
                if ch:
                    inner = "".join(msg_html(x, indent + 1) for x in ch)
                    nested.append(f"<details><summary>聊天记录 {len(ch)} 条</summary>{inner}</details>")
                else:
                    text_parts.append("[聊天记录]")
            else:
                text_parts.append(seg_text(s))
        who = html.escape(str(n.get("nickname") or ""))
        uid = html.escape(str(n.get("user_id") or ""))
        initial = html.escape((str(n.get("nickname") or "?"))[:1])
        body = html.escape("".join(text_parts))
        return (f'<div class="msg"><div class="avatar">{initial}</div><div class="body">'
                f'<div class="who"><b>{who}</b> ({uid}) · {node_time(n)}</div>'
                f'<div class="txt">{body}</div>{"".join(imgs)}</div></div>{"".join(nested)}')

    inner = "".join(msg_html(n) for n in record.get("nodes") or [])
    title = html.escape(record.get("title") or "聊天记录")
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title}</title><style>{CSS}</style></head><body><div class="wrap">'
            f'<div class="card"><h1>{title}</h1><div class="meta">群 {record["group_id"]} · '
            f'卡片消息 {record["card"].get("message_id")} · 采集于 {record.get("fetched_at")}</div></div>'
            f'<div class="card">{inner or "<i>空记录</i>"}</div></div></body></html>')


# --------------------------------------------------------------------------
# 存储
# --------------------------------------------------------------------------

def open_db(out: Path) -> sqlite3.Connection:
    out.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(out / "state.db")
    db.execute("""CREATE TABLE IF NOT EXISTS cards(
        gid INTEGER, card_id TEXT, status TEXT, dir TEXT, title TEXT,
        n_nodes INTEGER, fetched_at TEXT, error TEXT,
        PRIMARY KEY(gid, card_id))""")
    db.commit()
    return db


def record_dir(out: Path, gid: int, card: dict) -> Path:
    ts = dt.datetime.fromtimestamp(card["time"]).strftime("%Y%m%d_%H%M%S") if card.get("time") else "unknown"
    cid = re.sub(r"[^0-9A-Za-z_-]", "_", str(card["card_message_id"]))
    return out / f"group_{gid}" / "records" / f"{ts}_{cid}"


def save_record(out: Path, record: dict) -> Path:
    d = record_dir(out, record["group_id"], {
        "time": record["card"].get("time"),
        "card_message_id": record["card"].get("message_id"),
    })
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    (d / "record.txt").write_text(render_text(record), encoding="utf-8")
    (d / "record.html").write_text(render_html(record), encoding="utf-8")
    return d


def rebuild_index(out: Path, gid: int):
    d = out / f"group_{gid}"
    rows = []
    for p in sorted((d / "records").glob("*/record.json")) if (d / "records").is_dir() else []:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
            rows.append({
                "card_message_id": r["card"].get("message_id"),
                "time": r["card"].get("time"),
                "title": r.get("title"),
                "nodes": len(r.get("nodes") or []),
                "dir": p.parent.name,
            })
        except Exception:
            continue
    (d / "index.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return rows


# --------------------------------------------------------------------------
# 发送给自己
# --------------------------------------------------------------------------

def seg_for_send(seg, media_base: Path, depth: int):
    """把一个消息段转换成可重发的段；嵌套转发压平成文本。"""
    if not isinstance(seg, dict):
        return None
    t = seg.get("type")
    d = seg.get("data") or {}
    if t == "text":
        return {"type": "text", "data": {"text": d.get("text", "")}}
    if t == "at":
        return {"type": "at", "data": {"qq": d.get("qq", "")}}
    if t == "face":
        return {"type": "face", "data": {"id": d.get("id", "")}}
    if t == "image":
        f = d.get("local_path") or d.get("url")
        if not f:
            return None
        if not str(f).startswith(("http://", "https://", "file://", "base64://")):
            f = str((media_base / f).resolve()).replace("\\", "/")
        return {"type": "image", "data": {"file": f}}
    if t in ("video", "record", "file"):
        f = d.get("url") or d.get("local_path")
        if not f:
            return None
        return {"type": t, "data": {"file": f}}
    if t == "forward":
        ch = d.get("children") or []
        if ch and depth < 1:
            text = "\n".join(f"{x.get('nickname')}: {''.join(seg_text(s) for s in x.get('message') or [])}" for x in ch)
            return {"type": "text", "data": {"text": f"[嵌套聊天记录 {len(ch)}条]\n{text}"}}
        return {"type": "text", "data": {"text": "[聊天记录]"}}
    if t in ("json", "xml", "reply", "node"):
        return None
    return {"type": "text", "data": {"text": seg_text(seg)}}


def build_send_nodes(nodes, media_base: Path) -> list[dict]:
    out = []
    for n in nodes:
        content = []
        for s in n.get("message") or []:
            c = seg_for_send(s, media_base, 0)
            if c:
                content.append(c)
        if not content:
            content = [{"type": "text", "data": {"text": "[空消息]"}}]
        out.append({
            "type": "node",
            "data": {
                "user_id": str(n.get("user_id") or 0),
                "uin": str(n.get("user_id") or 0),
                "nickname": n.get("nickname") or "QQ用户",
                "name": n.get("nickname") or "QQ用户",
                "time": int(n.get("time") or 0) or int(time.time()),
                "content": content,
                "message": content,
            },
        })
    return out


def send_record(ob: OneBot, rec: dict, rec_dir: Path, to_uin: int, mode: str,
                dry_run=False, log=print):
    media_base = rec_dir
    nodes = build_send_nodes(rec.get("nodes") or [], media_base)
    if not nodes:
        log("    [发送] 无节点，跳过")
        return False
    ok = True
    if mode in ("forward", "both") and nodes:
        # 单条合并转发最多 100 节点，按 40 分片
        for i in range(0, len(nodes), 40):
            chunk = nodes[i:i + 40]
            if dry_run:
                log(f"    [dry-run] send_private_forward_msg user={to_uin} nodes={len(chunk)}")
                continue
            try:
                r = ob.call("send_private_forward_msg", user_id=str(to_uin), messages=chunk, news=[{"text": "聊天记录"}], summary="聊天记录", prompt="[聊天记录]")
                log(f"    [发送] 合并转发 {len(chunk)} 节点 -> {to_uin}: {r}")
            except OneBotError as e:
                ok = False
                log(f"    [!] 合并转发送失败: {e}")
    if mode in ("file", "both"):
        zpath = (rec_dir / "record_bundle.zip").resolve()
        if not zpath.exists():
            with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
                for p in rec_dir.rglob("*"):
                    if p.is_file() and p != zpath:
                        z.write(p, p.relative_to(rec_dir))
        if dry_run:
            log(f"    [dry-run] upload_private_file user={to_uin} file={zpath}")
        else:
            try:
                r = ob.call("upload_private_file", user_id=str(to_uin), file=str(zpath).replace("\\", "/"),
                            name=f"聊天记录_{rec['card'].get('message_id')}.zip")
                log(f"    [发送] 压缩包 -> {to_uin}: {r}")
            except OneBotError as e:
                ok = False
                log(f"    [!] 文件发送失败: {e}")
    return ok


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------

def cmd_check(ob: OneBot, args):
    st = ob.call("get_status") or {}
    li = ob.login_info()
    print(f"[+] 协议端在线: {st}")
    print(f"[+] 登录账号: {li.get('user_id')} ({li.get('nickname')})")
    if args.group:
        gi = ob.group_info(args.group)
        print(f"[+] 群 {args.group}: {gi.get('group_name')} 成员 {gi.get('member_count')}")
    return 0


def cmd_scan(ob: OneBot, args):
    if not args.group:
        raise SystemExit("请用 --group 指定群号")
    cards = scan_cards(ob, args.group, args.pages, args.page_size,
                       parse_date(args.since), parse_date(args.until), args.limit)
    print(f"[+] 共发现 {len(cards)} 条合并聊天记录卡片")
    for c in cards:
        print(f"  {dt.datetime.fromtimestamp(c['time']).strftime('%Y-%m-%d %H:%M')} "
              f"{c['sender_name']}: {c['title']}  (msg_id={c['card_message_id']}, refs={c['refs'][:2]})")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[+] 已写入 {args.json_out}")
    return 0


def cmd_collect(ob: OneBot, args, cfg) -> int:
    if not args.group:
        raise SystemExit("请用 --group 指定群号")
    out = Path(cfg["out"])
    db = open_db(out)
    cards = scan_cards(ob, args.group, args.pages, args.page_size,
                       parse_date(args.since), parse_date(args.until), args.limit)
    print(f"[+] 发现 {len(cards)} 条卡片，开始抓取内容")
    done = failed = 0
    for idx, card in enumerate(cards, 1):
        cid = str(card["card_message_id"])
        row = db.execute("SELECT status FROM cards WHERE gid=? AND card_id=?", (args.group, cid)).fetchone()
        if row and row[0] == "ok" and not args.force:
            print(f"  [{idx}/{len(cards)}] {cid} 已采集，跳过")
            done += 1
            continue
        print(f"  [{idx}/{len(cards)}] {card['title']} msg_id={cid} ...")
        try:
            nodes = fetch_card(ob, card, args.max_depth)
            rec = {
                "schema": 1,
                "group_id": args.group,
                "title": card["title"],
                "resid": card.get("resid"),
                "card": {
                    "message_id": card["card_message_id"],
                    "message_seq": card.get("card_seq"),
                    "time": card["time"],
                    "sender": card.get("sender"),
                },
                "fetched_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "nodes": nodes,
            }
            d = save_record(out, rec)
            if not args.no_media:
                ok_n, bad_n = download_media(nodes, d / "media")
                print(f"      节点 {len(nodes)}，媒体 {ok_n} 成功 / {bad_n} 失败")
                # 媒体路径补写回 json
                (d / "record.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            db.execute("INSERT OR REPLACE INTO cards VALUES(?,?,?,?,?,?,?,?)",
                       (args.group, cid, "ok", str(d), card["title"], len(nodes),
                        rec["fetched_at"], None))
            db.commit()
            done += 1
        except Exception as e:
            failed += 1
            print(f"      [!] 失败: {e}")
            db.execute("INSERT OR REPLACE INTO cards VALUES(?,?,?,?,?,?,?,?)",
                       (args.group, cid, "error", None, card["title"], 0,
                        dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), str(e)))
            db.commit()
    rows = rebuild_index(out, args.group)
    print(f"[+] 完成: 成功 {done} / 失败 {failed}，索引 {len(rows)} 条 -> {out / f'group_{args.group}'}")
    return 0 if failed == 0 else 1


def iter_records(out: Path, gid: int):
    d = out / f"group_{gid}" / "records"
    if not d.is_dir():
        return
    for p in sorted(d.glob("*/record.json")):
        try:
            yield p, json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue


def cmd_cards(ob: OneBot, args, cfg):
    """按原消息整条转发（不展开），需要先 scan --json-out cards.json。"""
    if not args.group:
        raise SystemExit("请用 --group 指定群号")
    out = Path(cfg["out"])
    to = int(args.to or cfg.get("send_to") or (ob.login_info().get("user_id") or 0))
    cards = json.loads(Path(args.cards).read_text(encoding="utf-8"))
    mp = {str(c["card_message_id"]): (c.get("refs") or [None])[0] for c in cards}
    recs = list(iter_records(out, args.group))
    ok = fail = missing = 0
    for i, (p, rec) in enumerate(recs, 1):
        mid = str(rec["card"].get("message_id"))
        ref = mp.get(mid)
        if not ref:
            missing += 1
            print(f"  [{i}/{len(recs)}] {mid} 无长ID映射，跳过")
            continue
        if args.dry_run:
            print(f"  [dry-run] forward_card msg_id={ref} group={args.group} -> {to}")
            continue
        try:
            r = ob.call("forward_card", user_id=str(to), msg_id=ref, group_id=str(args.group))
            if r.get("result") == 0:
                ok += 1
            else:
                fail += 1
                print(f"  [{i}] {mid} 失败: {r}")
        except OneBotError as e:
            fail += 1
            print(f"  [{i}] {mid} 失败: {e}")
    print(f"[+] 原卡片转发完成: 成功 {ok} / 失败 {fail} / 无映射 {missing}")
    return 0 if fail == 0 else 1


def cmd_bundle(ob: OneBot, args, cfg):
    out = Path(cfg["out"])
    gdir = out / f"group_{args.group}"
    recs = list(iter_records(out, args.group))
    if not recs:
        raise SystemExit("没有可打包的记录，先运行 collect")
    to = int(args.to or cfg.get("send_to") or (ob.login_info().get("user_id") or 0))
    zpath = gdir / f"merged_records_{args.group}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p, _ in recs:
            for f in p.parent.rglob("*"):
                if f.is_file() and f.suffix != ".zip":
                    z.write(f, f.relative_to(gdir))
        idx = gdir / "index.json"
        if idx.is_file():
            z.write(idx, idx.relative_to(gdir))
    size = zpath.stat().st_size
    print(f"[+] 打包 {len(recs)} 条记录 -> {zpath} ({size/1024/1024:.1f} MB)")
    if args.dry_run:
        print(f"    [dry-run] upload_private_file user={to}")
        return 0
    try:
        r = ob.call("upload_private_file", user_id=str(to), file=str(zpath).replace("\\", "/"),
                    name=f"群{args.group}_合并聊天记录_{len(recs)}条.zip")
        print(f"[+] 已上传给 {to}: {r}")
    except OneBotError as e:
        print(f"[!] 上传失败: {e}")
        return 1
    try:
        ob.call("send_private_msg", user_id=str(to), message=[
            {"type": "text", "data": {"text": f"群 {args.group} 合并聊天记录共 {len(recs)} 条，已打包上传。"}}])
    except OneBotError as e:
        print(f"[!] 提示消息发送失败: {e}")
    return 0


def cmd_send(ob: OneBot, args, cfg):
    if not args.group:
        raise SystemExit("请用 --group 指定群号")
    out = Path(cfg["out"])
    to = int(args.to or cfg.get("send_to") or (ob.login_info().get("user_id") or 0))
    if not to:
        raise SystemExit("无法确定发送目标，请用 --to 指定 QQ 号")
    sent_path = out / f"sent_{args.group}.json"
    sent = set()
    if sent_path.is_file():
        try:
            sent = set(json.loads(sent_path.read_text(encoding="utf-8")).get(str(to), []))
        except Exception:
            sent = set()
    recs = list(iter_records(out, args.group))
    if not args.force:
        recs = [r for r in recs if str(r[1]["card"].get("message_id")) not in sent]
    if args.limit:
        recs = recs[:args.limit]
    print(f"[+] 待发送 {len(recs)} 条记录 -> {to} (模式 {args.mode}, 已发送 {len(sent)})")
    ok = 0
    for i, (p, rec) in enumerate(recs, 1):
        print(f"  [{i}/{len(recs)}] {rec.get('title')} ({p.parent.name})")
        try:
            if send_record(ob, rec, p.parent, to, args.mode, args.dry_run):
                ok += 1
                if not args.dry_run:
                    sent.add(str(rec["card"].get("message_id")))
        except Exception as e:
            print(f"      [!] 发送异常: {e}")
    if not args.dry_run:
        all_sent = {}
        if sent_path.is_file():
            try:
                all_sent = json.loads(sent_path.read_text(encoding="utf-8"))
            except Exception:
                all_sent = {}
        all_sent[str(to)] = sorted(sent)
        sent_path.write_text(json.dumps(all_sent, ensure_ascii=False), encoding="utf-8")
    print(f"[+] 发送完成 {ok}/{len(recs)}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="QQ 群合并聊天记录采集/转发")
    ap.add_argument("--config", help="配置文件路径")
    ap.add_argument("--base-url", help="OneBot HTTP 地址，如 http://127.0.0.1:3000")
    ap.add_argument("--token", default=None, help="OneBot access token")
    ap.add_argument("--out", help="输出目录")
    ap.add_argument("--group", type=int, default=0, help="群号（除 check 外必填）")
    ap.add_argument("--pages", type=int, default=50, help="最多翻页数")
    ap.add_argument("--page-size", type=int, default=50)
    ap.add_argument("--since", help="起始日期 YYYY-MM-DD")
    ap.add_argument("--until", help="结束日期 YYYY-MM-DD")
    ap.add_argument("--limit", type=int, default=0, help="最多处理卡片数")
    ap.add_argument("--max-depth", type=int, default=3, help="嵌套转发展开层数")
    ap.add_argument("--no-media", action="store_true", help="不下载图片/视频")
    ap.add_argument("--force", action="store_true", help="忽略已采集状态")
    ap.add_argument("--json-out", help="scan 结果写入文件")

    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "scan", "collect"):
        sub.add_parser(name)
    ps = sub.add_parser("send")
    ps.add_argument("--to", type=int, help="发送目标 QQ（默认自己）")
    ps.add_argument("--mode", choices=["forward", "file", "both"], default="both")
    ps.add_argument("--dry-run", action="store_true")
    pc = sub.add_parser("cards")
    pc.add_argument("--cards", required=True, help="scan --json-out 生成的卡片清单")
    pc.add_argument("--to", type=int, help="发送目标 QQ（默认自己）")
    pc.add_argument("--dry-run", action="store_true")
    pb = sub.add_parser("bundle")
    pb.add_argument("--to", type=int, help="发送目标 QQ（默认自己）")
    pb.add_argument("--dry-run", action="store_true")
    pr = sub.add_parser("run")
    pr.add_argument("--to", type=int, help="发送目标 QQ（默认自己）")
    pr.add_argument("--mode", choices=["forward", "file", "both"], default="both")
    pr.add_argument("--dry-run", action="store_true")
    pr.add_argument("--no-send", action="store_true")

    args = ap.parse_args()
    cfg = load_config(args)
    ob = OneBot(cfg["base_url"], cfg.get("token", ""))
    print(f"[i] 协议端 {cfg['base_url']}" + (" (token 已配置)" if cfg.get("token") else " (无 token)"))
    try:
        if args.cmd == "check":
            return cmd_check(ob, args)
        if args.cmd == "scan":
            return cmd_scan(ob, args)
        if args.cmd == "collect":
            return cmd_collect(ob, args, cfg)
        if args.cmd == "send":
            return cmd_send(ob, args, cfg)
        if args.cmd == "bundle":
            return cmd_bundle(ob, args, cfg)
        if args.cmd == "cards":
            return cmd_cards(ob, args, cfg)
        if args.cmd == "run":
            rc = cmd_collect(ob, args, cfg)
            if not args.no_send:
                rc2 = cmd_send(ob, args, cfg)
                rc = rc or rc2
            return rc
    except OneBotError as e:
        print(f"[x] OneBot 调用失败: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
