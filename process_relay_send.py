#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, os, sys, time
from pathlib import Path
import send_cards_with_channel as S

ROOT = Path(__file__).resolve().parent
GROUP = 1126407594
TARGET = 741167997  # 聊天记录手动筛选群
SELF = 1420286242
LINK = "点击链接加入腾讯频道【Cosplay美少女鉴赏频道】：https://pd.qq.com/s/glupvevtc7"

def is_traffic(seg):
    t = seg.get("type")
    if t in ("json", "xml", "forward"):
        return True
    if t == "text":
        s = (seg.get("data") or {}).get("text", "")
        bad = ("http://", "https://", "pd.qq.com", "点击链接", "腾讯频道", "加入频道", "频道", "加群", "群号", "关注")
        return any(b in s for b in bad)
    return False

def main():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    api = S.Api(cfg)
    st = api.call("nc_get_packet_status")
    if st.get("status") != "ok":
        raise SystemExit("packet 后端不可用，拒绝发送")
    ids = [x.strip() for x in (ROOT / "relay_keep_ids.txt").read_text().splitlines() if x.strip()]
    print("records", len(ids))
    for i, mid in enumerate(ids, 1):
        d = ROOT / "out" / f"relay_{GROUP}" / "records" / mid
        rec = json.loads((d / "record.json").read_text(encoding="utf-8"))
        for node in rec.get("nodes") or []:
            node["message"] = [s for s in node.get("message") or [] if not is_traffic(s)]
        nodes = S.build_nodes(rec, str(d), SELF)
        r = api.call("send_group_forward_msg", group_id=str(TARGET), messages=nodes)
        if r.get("status") != "ok":
            print(f"  [{i}] {mid} FAIL {str(r.get('message'))[:120]}")
            continue
        api.call("send_group_msg", group_id=str(TARGET), message=[S.channel_card()])
        print(f"  [{i}] {mid} ok nodes={len(nodes)}")
        time.sleep(0.6)

if __name__ == "__main__":
    main()
