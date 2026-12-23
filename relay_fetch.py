#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取消息中转群里的合并记录，下载媒体，保存到 out/relay_<gid>/records。"""
import json, os, sys
from pathlib import Path
import collector as C

ROOT = Path(__file__).resolve().parent
GROUP = int(sys.argv[1]) if len(sys.argv) > 1 else 1126407594
COUNT = int(sys.argv[2]) if len(sys.argv) > 2 else 30

def main():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    ob = C.OneBot(cfg["base_url"], cfg.get("token", ""))
    data = ob.history(GROUP, None, COUNT)
    msgs = data.get("messages") or []
    cards = []
    for m in msgs:
        for seg in m.get("message") or []:
            if isinstance(seg, dict) and seg.get("type") == "forward":
                refs, resid = C.forward_refs(seg, m)
                cards.append((m, refs, resid))
    print("cards", len(cards))
    outdir = ROOT / "out" / f"relay_{GROUP}"
    (outdir / "records").mkdir(parents=True, exist_ok=True)
    for m, refs, resid in cards:
        cid = str(m.get("message_id"))
        nodes = None
        for ref in refs:
            try:
                nodes = C.normalize_nodes(ob.forward(ref).get("messages"))
                if nodes:
                    break
            except Exception as e:
                print("  ref fail", ref, e)
        if not nodes:
            print("  no nodes", cid)
            continue
        nodes = C.expand_nested(ob, nodes, 0, 3)
        rec = {
            "group_id": GROUP,
            "card": {"message_id": cid, "time": m.get("time"), "sender": m.get("sender")},
            "title": "",
            "nodes": nodes,
        }
        d = outdir / "records" / f"{cid}"
        d.mkdir(parents=True, exist_ok=True)
        ok, bad = C.download_media(nodes, d / "media")
        (d / "record.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        print("saved", cid, "nodes", len(nodes), "media", ok, "/", bad)

if __name__ == "__main__":
    main()
