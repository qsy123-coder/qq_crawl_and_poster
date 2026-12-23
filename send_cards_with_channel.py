#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已采集的合并记录重建为一张转发卡片，末尾追加频道邀请卡，发给指定账号自己。

同一条原始消息被 QQ 拆成多个节点时（相同发送者 + 相同时间、且为纯媒体节点），
这里会先合并成一个节点，避免多图被拆成多条消息。
"""
import argparse
import json
import os
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHANNEL = {
    "app": "com.tencent.channel.invite",
    "config": {"autosize": 1, "ctime": 0, "forward": 1, "type": "normal"},
    "desc": "[频道邀请]",
    "meta": {
        "contact": {
            "title": "Cosplay美少女鉴赏频道",
            "name": "Cosplay美少女鉴赏频道",
            "iconImage": "https://q.qlogo.cn/headimg_dl?dst_uin=1420286242&spec=100",
            "buttonDesc": "点击加入",
            "qunTagIcon": "",
            "url": "https://pd.qq.com/s/glupvevtc7",
        }
    },
    "prompt": "[频道邀请]",
    "ver": "0.0.0.1",
    "view": "contact",
}


class Api:
    def __init__(self, cfg):
        self.base = cfg["base_url"].rstrip("/")
        self.token = cfg.get("token", "")

    def call(self, action, **params):
        data = json.dumps(params, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/" + action, data=data,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.token},
            method="POST")
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8", "replace"))


def seg_for_send(seg, base):
    t = seg.get("type")
    d = seg.get("data") or {}
    if t == "text":
        return {"type": "text", "data": {"text": d.get("text", "")}}
    if t == "at":
        return {"type": "at", "data": {"qq": d.get("qq", "")}}
    if t == "face":
        return {"type": "face", "data": {"id": d.get("id", "")}}
    if t == "image":
        p = d.get("local_path") or d.get("url")
        if not p:
            return None
        p = str(p)
        if not p.startswith(("http://", "https://", "base64://", "file://")):
            p = os.path.join(base, p).replace("\\", "/")
        return {"type": "image", "data": {"file": p}}
    if t in ("video", "record", "file"):
        p = d.get("url") or d.get("local_path")
        return {"type": t, "data": {"file": str(p)}} if p else None
    if t == "forward":
        return {"type": "text", "data": {"text": "[嵌套聊天记录]"}}
    if t in ("json", "xml", "reply", "node"):
        return None
    return {"type": "text", "data": {"text": ""}}


def is_channel_card(msg):
    for seg in msg.get("message") or []:
        if seg.get("type") == "json":
            try:
                app = json.loads((seg.get("data") or {}).get("data", "{}")).get("app")
            except Exception:
                app = None
            if app == "com.tencent.channel.invite":
                return True
    return False


def _image_ok(seg, base):
    lp = (seg.get("data") or {}).get("local_path")
    if not lp:
        return False
    path = os.path.join(base, lp)
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < 4096:
            return False
        b = open(path, "rb").read(16)
        return (b[:3] == bytes.fromhex("ffd8ff")
                or b[:8] == bytes.fromhex("89504e470d0a1a0a")
                or b[:6] in (b"GIF87a", b"GIF89a")
                or (b[:4] == b"RIFF" and b[8:12] == b"WEBP")
                or b[:2] == b"BM")
    except Exception:
        return False


def count_valid_images(nodes, base):
    n = 0
    for node in nodes or []:
        for seg in node.get("message") or []:
            t = seg.get("type")
            if t == "image" and _image_ok(seg, base):
                n += 1
    return n


def has_preview_image(nodes, base):
    merged = merge_nodes(nodes)
    return any(count_valid_images([n], base) > 0 for n in merged[:4])


def count_images(nodes):
    n = 0
    for node in nodes or []:
        for seg in node.get("message") or []:
            t = seg.get("type")
            if t == "image":
                n += 1
            elif t == "forward":
                n += count_images((seg.get("data") or {}).get("children") or [])
    return n


def flatten_nodes(nodes):
    """把嵌套转发的内容直接展开成普通节点，不再输出 [嵌套聊天记录] 占位。"""
    out = []
    for n in nodes:
        buf = []

        def flush():
            if buf:
                out.append({
                    "user_id": n.get("user_id"),
                    "nickname": n.get("nickname") or "QQ用户",
                    "time": int(n.get("time") or 0),
                    "message": list(buf),
                })
                buf.clear()

        for seg in n.get("message") or []:
            if seg.get("type") == "forward":
                children = (seg.get("data") or {}).get("children") or []
                if children:
                    flush()
                    out.extend(flatten_nodes(children))
            else:
                buf.append(seg)
        flush()
    return out


def merge_nodes(nodes):
    """合并 QQ 拆开的同一消息：相同发送者 + 相同时间 + 前一条是纯媒体。"""
    out = []
    for n in nodes:
        msg = list(n.get("message") or [])
        if out:
            prev = out[-1]
            media_only = prev["message"] and all(
                s.get("type") in ("image", "video", "face", "mface") for s in prev["message"])
            if (prev["user_id"] == n.get("user_id")
                    and int(prev["time"] or 0) == int(n.get("time") or 0)
                    and media_only):
                prev["message"].extend(msg)
                continue
        out.append({
            "user_id": n.get("user_id"),
            "nickname": n.get("nickname") or "QQ用户",
            "time": int(n.get("time") or 0),
            "message": msg,
        })
    return out


def build_nodes(record, base, self_uin, media=True):
    nodes = merge_nodes(flatten_nodes(record.get("nodes") or []))
    send = []
    for n in nodes:
        content = []
        for seg in n["message"]:
            if not media and seg.get("type") in ("image", "video", "record", "file"):
                label = {"image": "[图片]", "video": "[视频]", "record": "[语音]", "file": "[文件]"}[seg["type"]]
                content.append({"type": "text", "data": {"text": label}})
            else:
                content.append(seg_for_send(seg, base))
        content = [c for c in content if c]
        if not content:
            content = [{"type": "text", "data": {"text": "[空消息]"}}]
        send.append({"type": "node", "data": {
            "user_id": str(n["user_id"] or 0),
            "nickname": n["nickname"],
            "time": n["time"] or int(time.time()),
            "content": content,
            "message": content,
        }})
    # 记录末尾追加频道邀请文案（ARK 卡片无法放进 packet 转发，改为紧跟一条卡片消息）
    send.append({"type": "node", "data": {
        "user_id": str(self_uin),
        "nickname": "Cosplay美少女鉴赏频道",
        "time": int(time.time()),
        "content": [{"type": "text", "data": {
            "text": "点击链接加入腾讯频道【Cosplay美少女鉴赏频道】：https://pd.qq.com/s/glupvevtc7"
        }}],
    }})
    return send


def channel_card():
    card = json.loads(json.dumps(CHANNEL))
    card["config"]["ctime"] = int(time.time())
    return {"type": "json", "data": {"data": json.dumps(card, ensure_ascii=False)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", type=int, required=True)
    ap.add_argument("--to", type=int, required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--record", default="", help="只发包含该消息ID的记录")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delay", type=float, default=0.6)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--min-images", type=int, default=0, help="至少包含多少张图片，0=不过滤")
    ap.add_argument("--valid-images", action="store_true", help="只统计本地真实可读的图片文件")
    ap.add_argument("--preview-image", action="store_true", help="要求前 4 个节点内至少有一张有效图片")
    ap.add_argument("--ids-file", help="只发送该文件列出的 card_message_id（每行一个）")
    ap.add_argument("--purge-first", action="store_true", help="发送前清空该会话的本地+漫游记录")
    ap.add_argument("--relay-group", type=int, default=0, help="失败时把重建散消息发到该中转群，再把合并卡转给目标")
    ap.add_argument("--require-packet", action="store_true", help="要求 packet 后端可用，避免向目标会话泄漏散消息")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    api = Api(cfg)
    if args.require_packet:
        try:
            st = api.call("nc_get_packet_status")
            ok = st.get("status") == "ok"
        except Exception:
            ok = False
        if not ok:
            raise SystemExit("packet 后端不可用，拒绝发送（避免散消息进入目标会话）")
        print("[i] packet 后端可用：重建不会产生散消息")
    recs = sorted((ROOT / "out" / f"group_{args.group}" / "records").glob("*/record.json"))
    items = []
    for p in recs:
        r = json.loads(p.read_text(encoding="utf-8"))
        if args.record and args.record not in str(r["card"].get("message_id")):
            continue
        items.append((p, r))
    if args.ids_file:
        wanted = {line.strip() for line in Path(args.ids_file).read_text(encoding="utf-8").splitlines() if line.strip()}
        before = len(items)
        items = [(p, r) for p, r in items if str(r["card"].get("message_id")) in wanted]
        print(f"[i] 清单过滤：{before} -> {len(items)}")
    if args.min_images > 0:
        before = len(items)
        if args.valid_images:
            items = [(p, r) for p, r in items
                     if count_valid_images(flatten_nodes(r.get("nodes")), str(p.parent)) >= args.min_images]
            if args.preview_image:
                items = [(p, r) for p, r in items
                         if has_preview_image(flatten_nodes(r.get("nodes")), str(p.parent))]
            print(f"[i] 有效图片过滤：{before} -> {len(items)}（至少 {args.min_images} 张本地可读图片"
                  + ("，且前 4 节点内有图" if args.preview_image else "") + "）")
        else:
            items = [(p, r) for p, r in items if count_images(r.get("nodes")) >= args.min_images]
            print(f"[i] 图片过滤：{before} -> {len(items)}（要求至少 {args.min_images} 张图）")
    if args.limit:
        items = items[:args.limit]
    state_path = ROOT / "out" / f"sent_with_card_{args.group}_{args.to}.json"
    done = set()
    if state_path.is_file() and not args.force:
        done = set(json.loads(state_path.read_text(encoding="utf-8")))
    items = [(p, r) for p, r in items if p.parent.name not in done]
    if args.purge_first and not args.dry_run:
        print("[i] 清空会话（本地 + 漫游）...")
        try:
            r = api.call("clear_self_msg", user_id=str(args.to), purge=True)
            print("[i] purge:", json.dumps(r.get("data"), ensure_ascii=False)[:200])
        except Exception as e:
            print("[!] purge 失败:", str(e)[:100])
        time.sleep(2)
    print(f"[+] 待发送 {len(items)} 条 -> {args.to}（已成功 {len(done)}）")
    base_seq = 0
    try:
        h0 = api.call("get_friend_msg_history", user_id=str(args.to), count=50)
        for m in (h0.get("data") or {}).get("messages") or []:
            for k in ("real_seq", "message_seq"):
                try:
                    base_seq = max(base_seq, int(m.get(k) or 0))
                except Exception:
                    pass
    except Exception:
        pass
    (ROOT / "out" / f"cleanup_base_{args.group}_{args.to}.json").write_text(json.dumps(base_seq), encoding="utf-8")
    ok = fail = 0
    for i, (p, rec) in enumerate(items, 1):
        nodes = build_nodes(rec, str(p.parent), args.to)
        if args.dry_run:
            print(f"  [{i}] {p.parent.name} nodes={len(nodes)}")
            continue
        try:
            base_seq = 0
            try:
                h0 = api.call("get_friend_msg_history", user_id=str(args.to), count=50)
                for m in (h0.get("data") or {}).get("messages") or []:
                    for k in ("real_seq", "message_seq"):
                        try:
                            base_seq = max(base_seq, int(m.get(k) or 0))
                        except Exception:
                            pass
            except Exception:
                pass
            r = api.call("send_private_forward_msg", user_id=str(args.to), messages=nodes)
            if r.get("status") != "ok":
                if args.relay_group:
                    # 降级：散消息只进中转群，合并卡片再转给目标
                    nodes2 = build_nodes(rec, str(p.parent), args.to, media=False)
                    r2 = api.call("send_group_forward_msg", group_id=str(args.relay_group), messages=nodes2)
                    mid2 = (r2.get("data") or {}).get("message_id")
                    if r2.get("status") == "ok" and mid2:
                        rf = api.call("forward_friend_single_msg", message_id=str(mid2), user_id=str(args.to))
                        if rf.get("status") == "ok":
                            r = {"status": "ok"}
                            print(f"  [{i}] {p.parent.name} relay-fallback via {args.relay_group}")
                if r.get("status") != "ok":
                    fail += 1
                    print(f"  [{i}] {p.parent.name} FORWARD FAIL {str(r.get('message'))[:110]}")
                    continue
            card_mid = (r.get("data") or {}).get("message_id")
            api.call("send_private_msg", user_id=str(args.to), message=[channel_card()])
            ok += 1
            done.add(p.parent.name)
            state_path.write_text(json.dumps(sorted(done), ensure_ascii=False), encoding="utf-8")
            print(f"  [{i}] {p.parent.name} ok nodes={len(nodes)}")
        except Exception as e:
            fail += 1
            print(f"  [{i}] {p.parent.name} ERR {str(e)[:120]}")
        time.sleep(args.delay)
    # 最终清理：删除本次发送产生的所有非卡片消息
    if not args.dry_run and base_seq > 0:
        removed = 0
        time.sleep(25)
        for attempt in range(6):
            time.sleep(2.0)
            try:
                hist = api.call("get_friend_msg_history", user_id=str(args.to), count=500)
            except Exception:
                continue
            leaks = []
            for m in (hist.get("data") or {}).get("messages") or []:
                segs = m.get("message") or []
                if any(s.get("type") == "json" for s in segs):
                    continue  # 记录卡 / 频道卡 / 其他卡片保留
                if any(s.get("type") == "file" for s in segs):
                    continue
                seq = 0
                for k in ("real_seq", "message_seq"):
                    try:
                        seq = max(seq, int(m.get(k) or 0))
                    except Exception:
                        pass
                if seq > base_seq:
                    leaks.append(str(m.get("message_id")))
            if not leaks:
                break
            for lid in leaks:
                try:
                    api.call("clear_self_msg", user_id=str(args.to), message_ids=[lid])
                    removed += 1
                except Exception:
                    pass
        print(f"[i] 泄漏清理：删除 {removed} 条")
    print(f"[+] 完成 ok={ok} fail={fail}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
