#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""删除非 packet 重建过程中泄漏到会话的散图/文本，只保留记录卡和频道卡。"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def call(cfg, action, **params):
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/" + action,
        data=json.dumps(params, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg.get("token", "")},
        method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", type=int, required=True)
    ap.add_argument("--to", type=int, required=True)
    ap.add_argument("--wait", type=int, default=90)
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    base_path = ROOT / "out" / f"cleanup_base_{args.group}_{args.to}.json"
    if not base_path.is_file():
        raise SystemExit(f"缺少基准 {base_path}")
    base = int(json.loads(base_path.read_text(encoding="utf-8")))

    print(f"[i] 基准 seq={base}，等待 {args.wait}s 让历史刷新 ...")
    time.sleep(args.wait)

    removed = 0
    for round_no in range(10):
        hist = call(cfg, "get_friend_msg_history", user_id=str(args.to), count=500)
        leaks = []
        for m in (hist.get("data") or {}).get("messages") or []:
            segs = m.get("message") or []
            if any(s.get("type") == "json" for s in segs):
                continue
            if any(s.get("type") == "file" for s in segs):
                continue
            seq = 0
            for k in ("real_seq", "message_seq"):
                try:
                    seq = max(seq, int(m.get(k) or 0))
                except Exception:
                    pass
            if seq > base:
                leaks.append(str(m.get("message_id")))
        if not leaks:
            print(f"[+] 第 {round_no + 1} 轮：无泄漏")
            break
        for lid in leaks:
            try:
                call(cfg, "clear_self_msg", user_id=str(args.to), message_ids=[lid])
                removed += 1
            except Exception as e:
                print(f"    [!] {lid}: {str(e)[:60]}")
        print(f"[i] 第 {round_no + 1} 轮：删除 {len(leaks)} 条")
        time.sleep(5)
    print(f"[+] 清理完成，共删除 {removed} 条")


if __name__ == "__main__":
    main()
