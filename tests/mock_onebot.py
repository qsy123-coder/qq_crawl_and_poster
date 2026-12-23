#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 mock OneBot 11，用于离线验证 collector.py（不接触 QQ）。"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "testtoken"
SELF = 10001
GROUP = 123456
T0 = 1764600000

# 120 条历史消息，seq 1..120；seq 103 与 77 是合并聊天记录卡片
MESSAGES = {}
for seq in range(1, 121):
    mid = seq
    msg = {
        "message_id": mid,
        "message_seq": seq,
        "time": T0 + seq * 60,
        "sender": {"user_id": 20000 + seq % 7, "nickname": f"用户{seq % 7}"},
        "message": [{"type": "text", "data": {"text": f"普通消息 {seq}"}}],
    }
    if seq in (103, 77):
        msg["message"] = [{"type": "forward", "data": {"id": str(seq)}}]
        msg["sender"] = {"user_id": 30001, "nickname": "涂小"}
    if seq == 99:
        card = {
            "app": "com.tencent.multimsg",
            "meta": {"detail": {"resid": "RESID_JSON_99", "summary": "查看3条转发消息"}},
            "prompt": "[聊天记录]",
        }
        msg["message"] = [{"type": "json", "data": {"data": json.dumps(card, ensure_ascii=False)}}]
    MESSAGES[mid] = msg

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415478da63fcffff3f0300050001a5f645400000000049454e44"
    "ae426082"
)


def nodes_for(seq):
    return {"messages": [
        {"type": "node", "data": {
            "user_id": 30001, "nickname": "涂小", "time": T0 + seq * 60,
            "content": [{"type": "text", "data": {"text": "群主跟群友生出了更..."}}],
        }},
        {"type": "node", "data": {
            "user_id": 30002, "nickname": "群友A", "time": T0 + seq * 60 + 5,
            "content": [{"type": "image", "data": {"file": "a.png", "url": "http://127.0.0.1:3999/img.png"}}],
        }},
        {"type": "node", "data": {
            "user_id": 30003, "nickname": "群友B", "time": T0 + seq * 60 + 9,
            "content": [
                {"type": "text", "data": {"text": "看这个"}},
                {"type": "forward", "data": {"id": "nested-1", "content": [
                    {"type": "node", "data": {"user_id": 30004, "nickname": "深层", "time": T0,
                                              "content": [{"type": "text", "data": {"text": "嵌套内容"}}]}}
                ]}},
            ],
        }},
    ]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/img.png"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._json({"status": "failed", "retcode": 401, "message": "token"}, 401)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            p = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"status": "failed", "retcode": 400, "message": "bad json"})
        action = self.path.strip("/")
        if action == "get_status":
            return self._json({"status": "ok", "retcode": 0, "data": {"online": True, "good": True}})
        if action == "get_login_info":
            return self._json({"status": "ok", "retcode": 0, "data": {"user_id": SELF, "nickname": "测试号"}})
        if action == "get_group_info":
            return self._json({"status": "ok", "retcode": 0,
                               "data": {"group_id": GROUP, "group_name": "测试群", "member_count": 9}})
        if action == "get_group_msg_history":
            seq = int(p.get("message_seq") or 0)
            count = int(p.get("count") or 20)
            if seq:
                pool = [m for m in MESSAGES.values() if m["message_seq"] < seq]
                pool.sort(key=lambda m: m["message_seq"])
                page = pool[-count:]
            else:
                pool = sorted(MESSAGES.values(), key=lambda m: m["message_seq"])
                page = pool[-count:]
            return self._json({"status": "ok", "retcode": 0, "data": {"messages": page}})
        if action == "get_forward_msg":
            ref = str(p.get("id") or p.get("message_id") or "")
            if ref.startswith("RESID_JSON") or ref.isdigit():
                return self._json({"status": "ok", "retcode": 0, "data": nodes_for(99)})
            return self._json({"status": "failed", "retcode": 200, "message": "not found"})
        if action in ("send_private_forward_msg", "send_private_msg", "upload_private_file"):
            with open("mock_sent.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"action": action, "payload": p}, ensure_ascii=False) + "\n")
            return self._json({"status": "ok", "retcode": 0, "data": {"message_id": 999}})
        return self._json({"status": "failed", "retcode": 404, "message": "unknown action"}, 404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 3999
    print(f"mock OneBot on 127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
