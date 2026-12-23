# -*- coding: utf-8 -*-
"""合并聊天记录核心：OneBot 读取、展开/合并、过滤、媒体、节点构建、投递。

不依赖 Web 层，可被脚本和发布台共用。
"""
from __future__ import annotations

import hashlib
import json
import time
import random
import logging
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger("qq_feed.merged")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

CHANNEL_URL = "https://pd.qq.com/s/glupvevtc7"
CHANNEL_TITLE = "Cosplay美少女鉴赏频道"

DEFAULT_TRAFFIC = {
    "header_text": "",
    "footer_text": "点击链接加入腾讯频道【Cosplay美少女鉴赏频道】：",
    "links": [CHANNEL_URL],
    "send_card": True,
    "card": {
        "app": "com.tencent.channel.invite",
        "config": {"autosize": 1, "ctime": 0, "forward": 1, "type": "normal", "round": 1},
        "desc": "[频道邀请]",
        "meta": {"contact": {
            "title": CHANNEL_TITLE,
            "tag": "QQ频道",
            "hostUin": "1420286242",
            "expire": "0",
            "jumpUrl": CHANNEL_URL,
            "hostUrl": CHANNEL_URL,
            "iconImage": "https://q.qlogo.cn/headimg_dl?dst_uin=1420286242&spec=100",
            "buttonDesc": "点击加入",
            "qunTagIcon": "",
        }},
        "prompt": "[频道邀请]",
        "ver": "0.0.0.1",
        "view": "contact",
    },
}

TRAFFIC_TEXT_BAD = ("http://", "https://", "pd.qq.com", "点击链接", "腾讯频道",
                    "加入频道", "频道", "加群", "群号", "关注")


class OneBotError(RuntimeError):
    pass


oblog = logging.getLogger("qq_feed.onebot")


class OneBot:
    def __init__(self, base_url: str, token: str = "", timeout: float = 60.0,
                 token_reload=None):
        self.base_url = base_url.rstrip("/")
        self.token = token or ""
        self.timeout = timeout
        self.token_reload = token_reload
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, action: str, body: bytes):
        headers = {"Content-Type": "application/json", "User-Agent": "qq_feed/1.0"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base_url + "/" + action, data=body,
                                     headers=headers, method="POST")
        with self._opener.open(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def call(self, action: str, **params):
        body = json.dumps(params, ensure_ascii=False).encode("utf-8")
        try:
            obj = self._request(action, body)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:200]
            except Exception:
                pass
            if e.code == 403 and self.token_reload:
                try:
                    new = self.token_reload()
                except Exception:
                    new = ""
                if new and new != self.token:
                    oblog.warning("OneBot 403（token 不符），已重新读取 token 重试：%s", action)
                    self.token = new
                    try:
                        obj = self._request(action, body)
                    except urllib.error.HTTPError as e2:
                        raise OneBotError(f"{action}: HTTP {e2.code} {detail}".strip()) from e2
                    except Exception as e2:
                        raise OneBotError(f"{action}: {e2}") from e2
                    return self._after(obj, action)
            oblog.warning("OneBot %s 失败：HTTP %s %s (token_len=%s)",
                        action, e.code, detail.strip(), len(self.token))
            raise OneBotError(f"{action}: HTTP {e.code} {detail.strip()}".strip()) from e
        except Exception as e:
            raise OneBotError(f"{action}: {e}") from e
        return self._after(obj, action)

    def _after(self, obj, action: str = ""):
        if obj.get("status") in ("failed", "error") or obj.get("retcode", 0) not in (0, None):
            msg = obj.get("message") or obj.get("wording") or obj.get("retcode")
            raise OneBotError(f"{action}: {msg}" if action else str(msg))
        return obj.get("data")
        if obj.get("status") in ("failed", "error") or obj.get("retcode", 0) not in (0, None):
            raise OneBotError(f"{action}: {obj.get('message') or obj.get('wording') or obj.get('retcode')}")
        return obj.get("data")

    def login_info(self):
        return self.call("get_login_info") or {}

    def history(self, group_id, count=50, message_seq="0", reverse=False):
        return self.call("get_group_msg_history", group_id=group_id, message_seq=str(message_seq),
                         count=count, parse_mult_msg=False, disable_get_url=False,
                         reverseOrder=bool(reverse), reverse_order=bool(reverse)) or {}

    def forward(self, ref):
        return self.call("get_forward_msg", id=str(ref)) or {}

    def packet_ok(self):
        try:
            # 该接口成功时 data 为 null，失败时 status=failed 会抛异常
            self.call("nc_get_packet_status")
            return True
        except Exception:
            return False


# ---------------- 节点 ----------------

def normalize_nodes(messages) -> list[dict]:
    out = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "node":
            d = item.get("data") or {}
            content = d.get("content") or d.get("message") or []
            node = {"user_id": d.get("user_id") or d.get("uin") or 0,
                    "nickname": d.get("nickname") or d.get("name") or "",
                    "time": int(d.get("time") or 0), "message": content}
        else:
            sender = item.get("sender") or {}
            node = {"user_id": sender.get("user_id") or item.get("user_id") or 0,
                    "nickname": sender.get("card") or sender.get("nickname") or "",
                    "time": int(item.get("time") or 0),
                    "message": item.get("message") or [],
                    "message_id": item.get("message_id")}
        if isinstance(node["message"], str):
            node["message"] = [{"type": "text", "data": {"text": node["message"]}}]
        out.append(node)
    return out


def flatten_nodes(nodes) -> list[dict]:
    """嵌套转发展开为普通节点，绝不保留 [嵌套聊天记录] 占位。"""
    out = []
    for n in nodes or []:
        buf = []

        def flush():
            if buf:
                out.append({"user_id": n.get("user_id"), "nickname": n.get("nickname") or "QQ用户",
                            "time": int(n.get("time") or 0), "message": list(buf)})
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


def merge_nodes(nodes) -> list[dict]:
    """同发送者 + 同时间 + 前一条纯媒体 → 合并，保证一条消息多图不被拆开。"""
    out = []
    for n in nodes or []:
        msg = list(n.get("message") or [])
        if out:
            prev = out[-1]
            media_only = prev["message"] and all(
                s.get("type") in ("image", "video", "face", "mface") for s in prev["message"])
            if (prev.get("user_id") == n.get("user_id")
                    and int(prev.get("time") or 0) == int(n.get("time") or 0)
                    and media_only):
                prev["message"].extend(msg)
                continue
        out.append({"user_id": n.get("user_id"), "nickname": n.get("nickname") or "QQ用户",
                    "time": int(n.get("time") or 0), "message": msg})
    return out


def clean_nodes(nodes) -> list[dict]:
    return merge_nodes(flatten_nodes(nodes))


# 网站链接：http(s)、www.、裸域名（link3.cc/xxx、qm.qq.com/q/...、9.acfan.com）、邮箱
_URL_RE = re.compile(
    r"(?:https?://[^\s<>\"'，。！？；：、）】》]+"
    r"|www\.[^\s<>\"'，。！？；：、）】》]+"
    r"|(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:com|cn|net|org|tv|cc|me|io|top|xyz|info|link|vip|app|site|club|shop|"
    r"live|fun|icu|gg|co|so|to|ly|be|la|us|ru|jp|shop|work|store|online|tech)"
    r"(?:/[^\s<>\"'，。！？；：、）】》]*)?"
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE)


def clean_text_links(s: str) -> str:
    """把文本里的网址/裸域名/邮箱删掉，保留其余文字。"""
    if not s:
        return ""
    s2 = _URL_RE.sub("", s)
    s2 = re.sub(r"[ \t　]{2,}", " ", s2)
    s2 = re.sub(r"[ \t]+([，。！？；：])", r"\1", s2)
    s2 = re.sub(r"\n{2,}", "\n", s2).strip()
    # 删完只剩标点/箭头/表情的段落整段丢弃
    if not re.search(r"[0-9A-Za-z一-鿿]", s2):
        return ""
    return s2


def strip_traffic(nodes) -> list[dict]:
    """剔除旧引流与网站链接：卡片段、频道/加群文案整段丢，普通文本只删网址。"""
    out = []
    for n in nodes or []:
        msg = []
        for seg in n.get("message") or []:
            t = seg.get("type")
            if t in ("json", "xml", "ark", "share", "link", "miniapp"):
                continue
            if t == "text":
                s = (seg.get("data") or {}).get("text", "")
                if any(b in s for b in TRAFFIC_TEXT_BAD):
                    continue
                s2 = clean_text_links(s)
                if s2 != s:
                    if not s2:
                        continue
                    seg = {**seg, "data": {**(seg.get("data") or {}), "text": s2}}
            msg.append(seg)
        if msg:
            out.append({**n, "message": msg})
    return out


def image_ok(seg, base: str) -> bool:
    lp = (seg.get("data") or {}).get("local_path")
    if not lp:
        return False
    path = lp if os.path.isabs(lp) else os.path.join(base, lp)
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


def count_images(nodes, base="", valid=False) -> int:
    n = 0
    for node in nodes or []:
        for seg in node.get("message") or []:
            if seg.get("type") != "image":
                continue
            if not valid or image_ok(seg, base):
                n += 1
    return n


def count_videos(nodes) -> int:
    n = 0
    for node in flatten_nodes(nodes):
        for seg in node.get("message") or []:
            if seg.get("type") == "video":
                n += 1
    return n


def playable_videos(nodes) -> int:
    """有本地可读文件（已成功下载/复制）的视频段数量。"""
    n = 0
    for node in flatten_nodes(nodes):
        for seg in node.get("message") or []:
            if seg.get("type") != "video":
                continue
            d = seg.get("data") or {}
            lp = d.get("local_path") or ""
            try:
                if lp and os.path.isfile(lp):
                    n += 1
            except Exception:
                pass
    return n


def has_preview_image(nodes) -> bool:
    return any(seg.get("type") == "image" and image_ok(seg, "") for node in merge_nodes(flatten_nodes(nodes))[:4]
               for seg in node.get("message") or [])


def text_stats(nodes) -> tuple[int, int]:
    n = chars = 0
    for node in flatten_nodes(nodes):
        for seg in node.get("message") or []:
            if seg.get("type") == "text":
                n += 1
                chars += len((seg.get("data") or {}).get("text", ""))
    return n, chars


def filter_reason(nodes, base: str) -> str | None:
    """返回 None 表示通过；否则返回拒绝原因。

    视频也算有效媒体：只有视频的合并记录不再按「纯文字/无图片」丢弃。
    """
    imgs = count_images(nodes)
    vids = count_videos(nodes)
    if imgs == 0 and vids == 0:
        return "纯文字/无图片"
    if vids > 0 and playable_videos(nodes) == 0:
        valid_img = count_images(nodes, base, valid=True) if imgs > 0 else 0
        if valid_img == 0:
            return "视频源文件已过期，无法下载"
    if imgs > 0:
        valid = count_images(nodes, base, valid=True)
        if valid == 0 and vids == 0:
            return "图片文件无效"
    text_n, chars = text_stats(nodes)
    if (text_n > 20 and chars > 300) or (chars > 300 and (imgs + vids) < 5):
        return "聊天文字占比过高"
    return None


# ---------------- 媒体 ----------------

_EXT = ((bytes.fromhex("ffd8ff"), ".jpg"), (bytes.fromhex("89504e470d0a1a0a"), ".png"),
        (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))


def _ext_for(data: bytes) -> str:
    for magic, ext in _EXT:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:2] == b"BM":
        return ".bmp"
    return ".jpg"


def _local_file(v) -> Path | None:
    """把 NapCat 给的本地路径/file:// 解析成存在的文件。"""
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip()
    if s.startswith("file://"):
        try:
            s = urllib.parse.unquote(urllib.request.url2pathname(
                urllib.parse.urlparse(s).path))
        except Exception:
            return None
    if os.path.isabs(s) and os.path.isfile(s):
        return Path(s)
    return None


def _video_ext(path: Path, data: bytes = b"") -> str:
    suf = path.suffix.lower()
    if suf in (".mp4", ".m4v", ".mov", ".webm", ".mkv", ".flv"):
        return suf
    if data[4:8] == b"ftyp":
        return ".mp4"
    if data[:3] == b"FLV":
        return ".flv"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"
    return ".mp4"


def _compat_uuids(raw: str) -> list[str]:
    """拆 NTV2COMPAT 兼容 fileUuid，返回里面真实的 fileUuid 列表。

    结构：外层 protobuf 若干 field1 子消息，每个子消息 field3 是真实 fileUuid。
    旧视频（源群/转发里的老消息）用的就是这种包装，包直接丢给 packet 会报
    illegal tag / premature EOF，拆开就能正常换 URL。
    """
    if not raw:
        return []
    if not raw.startswith("NTV2COMPAT."):
        return [raw]
    import base64
    try:
        b = raw.split(".", 1)[1]
        buf = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4))
    except Exception:
        return []

    def rd(b, i):
        key = shift = 0
        while True:
            x = b[i]
            i += 1
            key |= (x & 0x7f) << shift
            shift += 7
            if not x & 0x80:
                break
        wt, field = key & 7, key >> 3
        if wt == 0:
            while True:
                x = b[i]
                i += 1
                if not x & 0x80:
                    break
            return field, None, i
        if wt == 2:
            ln = shift = 0
            while True:
                x = b[i]
                i += 1
                ln |= (x & 0x7f) << shift
                shift += 7
                if not x & 0x80:
                    break
            return field, b[i:i + ln], i + ln
        raise ValueError("bad wire type")

    out: list[str] = []
    i = 0
    try:
        while i < len(buf):
            f, sub, i = rd(buf, i)
            if f != 1 or not sub:
                continue
            j = 0
            while j < len(sub):
                f2, v, j = rd(sub, j)
                if f2 == 3 and v:
                    try:
                        s2 = v.decode("utf-8")
                    except Exception:
                        continue
                    if len(s2) >= 20 and s2 not in out:
                        out.append(s2)
    except Exception:
        pass
    return out


def resolve_video_urls(ob: OneBot, file_uuid: str, peers: list[str], log=print,
                       data: dict | None = None) -> list[str]:
    """用 fileUuid + 群号向 NapCat 换视频 CDN 地址，返回多个候选 URL。

    优先 packet 的 GetGroupVideoUrl（nc_get_rkey + peer_uid=群号 + file_uuid）；
    失败再尝试消息维度的 getVideoPlayUrlV2（msg_id / parent_msg_ids + element_id）。
    """
    if not (ob and file_uuid):
        return []
    cands = _compat_uuids(file_uuid)
    urls: list[str] = []
    for peer in peers or []:
        peer = str(peer or "").strip()
        if not peer:
            continue
        for cu in cands:
            try:
                d = ob.call("nc_get_rkey", peer_uid=peer, file_uuid=cu, timeout=8000)
                u = d if isinstance(d, str) else (
                    (d.get("url") or d.get("data") or "") if isinstance(d, dict) else "")
                if isinstance(u, str) and u.startswith("http") and u not in urls:
                    urls.append(u)
            except Exception as e:
                msg = str(e)
                log(f"[media] 视频URL解析失败 peer={peer} uuid={str(cu)[:14]}: {msg[:120]}")
                # 资源过期时换群号重试没有意义，只会增加请求量
                if any(k in msg for k in ("premature EOF", "disabled",
                                          "reading 'info'", "过期")):
                    if "disabled" in msg:
                        return urls
            time.sleep(random.uniform(0.25, 0.5))
        if urls:
            break
    if urls:
        return urls
    # 回退：消息维度换 URL（部分非转发视频/旧消息可用）
    if isinstance(data, dict) and data.get("msg_id"):
        try:
            parents = json.loads(data.get("parent_msg_ids") or "[]")
        except Exception:
            parents = []
        mids = [str(data.get("msg_id"))] + [str(x) for x in parents if x]
        chat_type = int(data.get("chat_type") or 2)
        peer_cands: list[str] = []
        for x in [data.get("peer_uid")] + [str(p) for p in (peers or [])]:
            x = str(x or "").strip()
            if x and x not in peer_cands:
                peer_cands.append(x)
        eid = str(data.get("element_id") or "")
        for pu in peer_cands:
            for mid in mids:
                try:
                    d = ob.call("nc_get_rkey", peer_uid=pu, msg_id=mid,
                                element_id=eid, chat_type=chat_type, timeout=5000)
                    if isinstance(d, list):
                        for it in d:
                            u = it.get("url") if isinstance(it, dict) else it
                            if isinstance(u, str) and u.startswith("http") and u not in urls:
                                urls.append(u)
                except Exception as e:
                    log(f"[media] 视频URL(msg)解析失败 peer={pu} msg={mid[-6:]}: {str(e)[:100]}")
                time.sleep(0.15)
                if urls:
                    return urls
    return urls


def _looks_image(b: bytes) -> bool:
    return (b.startswith(b"\xff\xd8\xff") or b.startswith(b"\x89PNG\r\n\x1a\n")
            or b.startswith(b"GIF8") or b.startswith(b"BM")
            or (b[:4] == b"RIFF" and b[8:12] == b"WEBP"))


def download_media(nodes, target_dir: Path, log=print, ob: OneBot | None = None,
                   peers: list[str] | None = None) -> int:
    """把图片/视频落到 target_dir，写回 local_path（绝对路径）。返回成功数。

    NapCat 的视频段 url 常是本地路径（QQ 自己下载的 Ori 文件），不是 http，
    旧实现直接跳过 → 发布台没有 media_url、视频放不出来，QQ 清理缓存后更没救。
    现在：
    1) 本地文件存在 → 硬链/复制到媒体目录；
    2) 本地文件已被 QQ 清理 → 用视频段里的 file_uuid + 群号调
       nc_get_rkey 换 CDN 地址，再下载（拉取即拿到视频，无需手动）。
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener()
    peers = [str(p) for p in (peers or []) if p]
    ok = 0
    for node in nodes or []:
        for seg in node.get("message") or []:
            typ = seg.get("type")
            if typ not in ("image", "video", "record", "file"):
                continue
            d = seg.get("data") or {}
            # 本地路径优先（NapCat 视频/图片常见），其次才是 http(s)
            local = None
            for key in ("local_path", "url", "file"):
                local = _local_file(d.get(key))
                if local:
                    break
            if local is not None:
                try:
                    digest = hashlib.sha1(
                        f"{local}|{local.stat().st_size}".encode()).hexdigest()[:12]
                    ext = local.suffix.lower()
                    if not ext:
                        with local.open("rb") as f:
                            head = f.read(16)
                        ext = _video_ext(local, head) if typ in (
                            "video", "record", "file") else _ext_for(head)
                    dest = target_dir / f"{digest}_{re.sub(r'[^0-9A-Za-z._-]', '_', local.name)[:60]}"
                    if dest.suffix.lower() != ext:
                        dest = dest.with_suffix(ext)
                    if not dest.exists() or dest.stat().st_size != local.stat().st_size:
                        try:
                            os.link(local, dest)          # 同盘硬链，零拷贝
                        except OSError:
                            shutil.copy2(local, dest)     # 跨盘复制
                    d["local_path"] = str(dest.resolve())
                    d.pop("missing", None)
                    ok += 1
                except Exception as e:
                    log(f"[media] {typ} 本地复制失败 {local}: {e}")
                continue

            saved = False
            last_err = None
            for attempt in (1, 2):
                urls: list[str] = []
                u0 = d.get("url")
                if isinstance(u0, str) and u0.startswith(("http://", "https://")):
                    urls.append(u0)
                if not urls and typ in ("video", "record", "file") and ob and d.get("file_uuid"):
                    urls = resolve_video_urls(ob, str(d.get("file_uuid")), peers,
                                              log=log, data=d)
                    if urls:
                        d["url_resolved"] = True
                        log(f"[media] {typ} 本地文件已缺失，已通过 fileUuid 换回 "
                            f"{len(urls)} 个 CDN 地址（第 {attempt} 次）")
                if not urls:
                    last_err = "无法换回 CDN 地址"
                    if typ in ("video", "record", "file"):
                        # 偶发 packet 会话抖动：等一下再换一次（不触发 NapCat 熔断）
                        time.sleep(0.8 if attempt == 1 else 0)
                        continue
                    break
                for url in urls:
                    name = os.path.basename(urllib.parse.urlparse(url).path) or "media.bin"
                    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
                    dest = target_dir / f"{digest}_{re.sub(r'[^0-9A-Za-z._-]', '_', name)[:60]}"
                    try:
                        if not dest.exists() or dest.stat().st_size == 0:
                            req = urllib.request.Request(
                                url, headers={"User-Agent": UA, "Referer": "https://q.qq.com/"})
                            with opener.open(req, timeout=180) as r:
                                data = r.read()
                            if typ in ("video", "record", "file") and _looks_image(data):
                                raise ValueError("返回的是图片不是视频")
                            if typ == "image":
                                dest = dest.with_suffix(_ext_for(data))
                            elif typ in ("video", "record", "file") and not dest.suffix:
                                dest = dest.with_suffix(_video_ext(dest, data))
                            dest.write_bytes(data)
                        d["url"] = url
                        d["local_path"] = str(dest.resolve())
                        d.pop("missing", None)
                        ok += 1
                        saved = True
                        # 视频体积大、CDN 直连：每个文件之间留一点间隔，别像搬运脚本
                        time.sleep(random.uniform(0.3, 0.8))
                        break
                    except Exception as e:
                        last_err = e
                        continue
                if saved:
                    break
                if attempt == 1:
                    time.sleep(0.8)
            if not saved:
                d["missing"] = True
                log(f"[media] {typ} 下载失败 uuid={str(d.get('file_uuid') or '')[:14]} "
                    f"err={str(last_err)[:140]}")
    return ok


# ---------------- 拉取 ----------------

def _forward_refs(seg, card_msg) -> list[str]:
    ids = []
    if isinstance(seg, dict) and seg.get("type") == "forward":
        fid = (seg.get("data") or {}).get("id")
        if fid:
            ids.append(str(fid))
    if card_msg.get("message_id") is not None:
        ids.append(str(card_msg["message_id"]))
    return list(dict.fromkeys(ids))


def find_card(ob: OneBot, group_id: int, card_msg_id, pages: int = 8,
              card_time: int = 0, budget_s: float = 45.0, log=print) -> dict | None:
    """在群历史里按 message_id 找到某张合并记录卡片，返回它的转发 resid。

    重新拉取已入库的记录时用：短 message_id 在 NapCat 重启后会失效，
    但群消息本身还在，按 message_id 搜到后再拿 forward 段的 id 展开。
    活跃群（源群一天几百条）需要翻很多页：按卡片时间提前停止，并限制总耗时。
    """
    target = str(card_msg_id)
    seen: set[str] = set()
    anchor = None
    t_start = time.time()
    for page in range(max(1, pages)):
        if page > 0:
            time.sleep(random.uniform(0.6, 1.0))   # 翻页限速，避免连续拉历史
        if time.time() - t_start > budget_s:
            log(f"[refetch] 翻页超时（{budget_s:.0f}s，第 {page + 1} 页）")
            break
        try:
            data = ob.history(int(group_id), 100, message_seq=anchor or "0",
                              reverse=bool(anchor))
        except Exception as e:
            log(f"[refetch] 读群历史失败（第 {page + 1} 页）：{e}")
            time.sleep(1.5)
            try:
                data = ob.history(int(group_id), 100, message_seq=anchor or "0",
                                  reverse=bool(anchor))
            except Exception:
                break
        msgs = data.get("messages") or []
        if not msgs:
            break
        new = 0
        for m in msgs:
            mid = str(m.get("message_id"))
            if mid in seen:
                continue
            seen.add(mid)
            new += 1
            if mid != target:
                continue
            for seg in m.get("message") or []:
                if isinstance(seg, dict) and seg.get("type") == "forward":
                    return {"card_msg_id": mid,
                            "card_time": int(m.get("time") or 0),
                            "sender": (m.get("sender") or {}).get("nickname") or "",
                            "refs": _forward_refs(seg, m)}
        if new == 0:
            break
        oldest = min(msgs, key=lambda x: int(x.get("time") or 0))
        oldest_ts = int(oldest.get("time") or 0)
        if card_time and oldest_ts and oldest_ts < card_time - 86400:
            log(f"[refetch] 已翻到卡片时间之前（第 {page + 1} 页），停止")
            break
        anchor = oldest.get("message_id")
    log(f"[refetch] 群 {group_id} 里没找到卡片 {target}")
    return None


def fetch_cards(ob: OneBot, group_id: int, count: int = 30, pages: int = 1,
                max_cards: int = 40, offset: int = 0, skip_ids=None,
                log=print) -> list[dict]:
    """按页拉取群历史里的合并记录卡片，展开节点（不下载媒体）。

    offset: 跳过最新 N 张已处理卡片，用于继续往更早的批次翻。
    """
    cards, seen, anchor = [], set(), None
    skipped_cards = 0
    skip_ids = set(str(x) for x in (skip_ids or []))
    page_no = 0
    for _ in range(max(1, pages)):
        page_no += 1
        if page_no > 1:
            # 页间随机延时，避免像脚本一样连续翻历史
            time.sleep(random.uniform(0.6, 1.3))
        data = ob.history(group_id, count, message_seq=anchor or "0", reverse=bool(anchor))
        msgs = data.get("messages") or []
        if not msgs:
            break
        new = 0
        for m in msgs:
            mid = str(m.get("message_id"))
            if mid in seen:
                continue
            seen.add(mid)
            new += 1
            for seg in m.get("message") or []:
                if not isinstance(seg, dict) or seg.get("type") != "forward":
                    continue
                if mid in skip_ids:
                    # 已入库的卡片：不再调用 get_forward_msg 展开
                    skipped_cards += 1
                    continue
                nodes = None
                for ref in _forward_refs(seg, m):
                    try:
                        nodes = normalize_nodes(ob.forward(ref).get("messages"))
                        if nodes:
                            break
                    except Exception as e:
                        log(f"[fetch] ref {ref} 失败: {e}")
                if not nodes:
                    continue
                # 每展开一张卡歇一下：一页历史里可能十几张卡，连续 get_forward_msg 太快
                time.sleep(random.uniform(0.3, 0.7))
                nodes = merge_nodes(flatten_nodes(nodes))
                if skipped_cards < offset:
                    skipped_cards += 1
                    continue
                cards.append({
                    "card_msg_id": mid,
                    "card_time": int(m.get("time") or 0),
                    "sender": (m.get("sender") or {}).get("nickname") or "",
                    "source_group": str(group_id),
                    "nodes": nodes,
                })
                if max_cards and len(cards) >= max_cards:
                    log(f"[fetch] 达到卡片上限 {max_cards}，停止翻页")
                    return cards, skipped_cards
        if new == 0:
            break
        oldest = min(msgs, key=lambda x: int(x.get("time") or 0))
        anchor = oldest.get("message_id")
    return cards, skipped_cards


# ---------------- 构建 / 投递 ----------------

def strip_missing_media(nodes) -> tuple[list[dict], int]:
    """投递前剔除本地/远程都取不到的媒体，返回 (新 nodes, 剔除数量)。

    视频被 QQ 清理后 local_path 和 url 都不存在，直接发会让整个节点上传失败；
    剔除后其余图片/文字仍能正常投递。
    """
    out = []
    skipped = 0
    for n in nodes or []:
        msg = []
        for s in n.get("message") or []:
            if s.get("type") in ("image", "video", "record", "file"):
                d = s.get("data") or {}
                p = d.get("local_path") or d.get("url")
                ok = isinstance(p, str) and (
                    p.startswith(("http://", "https://", "base64://", "file://"))
                    or os.path.isfile(p))
                if not ok:
                    skipped += 1
                    continue
            msg.append(s)
        if msg:
            n2 = dict(n)
            n2["message"] = msg
            out.append(n2)
    return out, skipped


def seg_for_send(seg, base=""):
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
        if not p.startswith(("http://", "https://", "base64://", "file://")) and not os.path.isabs(p):
            p = os.path.abspath(os.path.join(base, p))
        return {"type": "image", "data": {"file": p}}
    if t in ("video", "record", "file"):
        # 本地副本优先：QQ 清理 Ori 缓存后原 url 路径会失效
        p = d.get("local_path") if d.get("local_path") and os.path.isfile(
            str(d.get("local_path"))) else (d.get("url") or d.get("file"))
        return {"type": t, "data": {"file": str(p)}} if p else None
    return None


_SEND_MEDIA_DIR = Path(tempfile.gettempdir()) / "qq_feed_send_media"


def _compress_image_jpeg(src: str, max_side: int, quality: int) -> str:
    try:
        sig = f"{src}|{os.path.getmtime(src)}|{max_side}|{quality}"
    except Exception:
        sig = f"{src}|{max_side}|{quality}"
    key = hashlib.md5(sig.encode("utf-8", "ignore")).hexdigest()[:16]
    out = _SEND_MEDIA_DIR / (key + ".jpg")
    if out.is_file():
        return str(out)
    from PIL import Image
    im = Image.open(src)
    if getattr(im, "is_animated", False):
        try:
            im.seek(0)
        except Exception:
            pass
    try:
        if im.format == "JPEG":
            im.draft("RGB", (max_side, max_side))
    except Exception:
        pass
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + f".{os.getpid()}.{time.time_ns()}.tmp")
    im.save(tmp, "JPEG", quality=quality, optimize=True)
    try:
        os.replace(tmp, out)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
    return str(out)


def prepare_stage_media(nodes, max_node_bytes: int = 1400 * 1024):
    """Shrink oversized image nodes for forwarding; keep original files intact."""
    import copy
    from concurrent.futures import ThreadPoolExecutor
    out = copy.deepcopy(nodes or [])
    for n in out:
        imgs = []
        for seg in n.get("message") or []:
            if seg.get("type") == "image":
                d = seg.get("data") or {}
                lp = d.get("local_path")
                if lp and os.path.isfile(str(lp)):
                    imgs.append((seg, str(lp), os.path.getsize(str(lp))))
        if not imgs:
            continue
        total = sum(sz for _, _, sz in imgs)
        if total <= max_node_bytes:
            continue
        n_img = len(imgs)
        if n_img <= 4:
            start_idx = 0
        elif n_img <= 9:
            start_idx = 1
        else:
            start_idx = 2
        chain = [(1600, 86), (1400, 82), (1200, 80), (1024, 76), (900, 68), (768, 62), (640, 55), (512, 50)]
        candidates = chain[start_idx:]
        chosen = None
        for max_side, quality in candidates:
            try:
                if n_img > 1:
                    with ThreadPoolExecutor(max_workers=min(4, n_img)) as ex:
                        files_paths = list(ex.map(
                            lambda it: _compress_image_jpeg(it[1], max_side, quality), imgs))
                else:
                    files_paths = [_compress_image_jpeg(imgs[0][1], max_side, quality)]
                files = [(imgs[i][0], files_paths[i]) for i in range(n_img)]
                tot = sum(os.path.getsize(cf) for _, cf in files)
                if tot <= max_node_bytes:
                    chosen = files
                    break
            except Exception as e:
                log.warning("压缩节点图片失败，跳过：%s", e)
                chosen = None
                break
        if chosen:
            for seg, cf in chosen:
                seg.setdefault("data", {})["local_path"] = cf
                seg["data"]["file"] = cf
    return out


def build_nodes(nodes, self_uin, traffic: dict, header_text: str = "", footer_text: str | None = None,
                attribution: tuple[str, str] | None = None):
    """header（可选）→ 内容 → footer（文案+链接）。

    attribution=(uin, nick)：把所有节点（含头尾）的发送者统一改成这个署名账号，
    该账号不参与投递，保证「投递人 ≠ 记录里的发送者」。
    """
    out = []
    nodes = strip_traffic(nodes or [])
    ts = int(time.time())
    auin, anick = attribution or (str(self_uin), "频道推荐")
    header = (header_text if header_text is not None else traffic.get("header_text") or "").strip()
    if header:
        out.append({"type": "node", "data": {
            "user_id": str(auin), "nickname": anick, "time": ts,
            "content": [{"type": "text", "data": {"text": header}}]}})
    merged_nodes = prepare_stage_media(merge_nodes(nodes or []))
    for n in merged_nodes:
        content = [seg_for_send(s) for s in n.get("message") or []]
        content = [c for c in content if c]
        if not content:
            continue
        out.append({"type": "node", "data": {
            "user_id": str(auin), "nickname": anick,
            "time": int(n.get("time") or ts), "content": content, "message": content}})
    footer = (footer_text if footer_text is not None else traffic.get("footer_text") or "").strip()
    links = [x for x in (traffic.get("links") or []) if x]
    text = footer + ("\n" + "\n".join(links) if links else "")
    if text.strip():
        out.append({"type": "node", "data": {
            "user_id": str(auin), "nickname": anick, "time": ts + 1,
            "content": [{"type": "text", "data": {"text": text}}]}})
    return out


def channel_card(traffic: dict) -> dict:
    card = json.loads(json.dumps(traffic.get("card") or DEFAULT_TRAFFIC["card"]))
    card.setdefault("config", {})["ctime"] = int(time.time())
    return {"type": "json", "data": {"data": json.dumps(card, ensure_ascii=False)}}


def send_record(ob: OneBot, record: dict, self_uin: int, target_type: str, target_id: str,
                traffic: dict, header_text: str = "", footer_text: str | None = None,
                stage_group: str = "", attribution: tuple[str, str] | None = None) -> dict:
    """packet-only 投递；返回 {ok,msg_id,error}。

    私聊（我）：packet 直接发 C2C 合并消息，手机能看、电脑端不渲染。
    所以改成「先发到中转群 → forward_friend_single_msg 原生转发到私聊」。
    """
    if not ob.packet_ok():
        # 现在走客户端原生 multiForwardMsg（见 napcat.mjs 补丁），不依赖 packet；
        # 仅记录告警，不再拒绝发送。
        log.warning("packet 后端不可用，将走原生转发路径")
    nodes = build_nodes(record.get("nodes") or [], self_uin, traffic, header_text, footer_text,
                        attribution=attribution)
    if not any(any(s.get("type") == "image" for s in n["data"].get("content") or []) for n in nodes):
        return {"ok": False, "error": "没有有效图片，拒绝发送"}

    if target_type == "group":
        try:
            r = ob.call("send_group_forward_msg", group_id=str(target_id), messages=nodes)
        except OneBotError as e:
            return {"ok": False, "error": str(e)}
        if not r:
            return {"ok": False, "error": "send failed"}
        msg_id = (r.get("message_id") if isinstance(r, dict) else "")
    else:
        # 私聊直发：图片按 C2C 上下文上传，手机端才能加载；
        # 电脑端渲染靠 napcat.mjs 的 MULTIFORWARD 原生元素补丁。
        try:
            r = ob.call("send_private_forward_msg", user_id=str(target_id), messages=nodes)
        except OneBotError as e:
            return {"ok": False, "error": str(e)}
        if not r:
            return {"ok": False, "error": "send failed"}
        msg_id = (r.get("message_id") if isinstance(r, dict) else "")
    if traffic.get("send_card"):
        try:
            if target_type == "group":
                ob.call("send_group_msg", group_id=str(target_id), message=[channel_card(traffic)])
            else:
                ob.call("send_private_msg", user_id=str(target_id), message=[channel_card(traffic)])
        except Exception:
            pass
    return {"ok": True, "msg_id": str(msg_id or "")}


# ---------------- 两段式投递：署名号先发节点 → 投递号原生转发 ----------------

def stage_nodes(ob: "OneBot", nodes, to_uin: str) -> dict:
    """把节点逐条作为普通消息私聊发给 to_uin（只进私聊，不进群）。

    QQ 的原生合并转发只能带上"真实存在的消息"，所以发送者身份必须由真正发消息的账号决定。
    返回 {t0, count}，供投递号那边按时间窗口取回消息 ID。
    """
    t0 = int(time.time()) - 2
    sent = 0
    for n in nodes or []:
        content = (n.get("data") or {}).get("content") or []
        if not content:
            continue
        ob.call("send_private_msg", user_id=str(to_uin), message=content)
        sent += 1
    return {"t0": t0, "count": sent}


def friend_history(ob: "OneBot", uin, count=60):
    data = ob.call("get_friend_msg_history", user_id=str(uin), count=count,
                   message_seq="0", reverseOrder=False) or {}
    return data.get("messages") or []


def find_staged_ids(ob: "OneBot", from_uin: str, t0: int, count: int) -> list[str]:
    """投递号视角重新取一遍消息 ID（同一消息在不同账号下 ob11 ID 不同）。"""
    msgs = friend_history(ob, from_uin, count=max(200, count * 8))
    picked = []
    for m in msgs:
        s = (m.get("sender") or {}).get("user_id")
        t = int(m.get("time") or 0)
        if str(s) == str(from_uin) and t >= int(t0):
            picked.append((t, str(m.get("message_id"))))
    picked.sort(key=lambda x: x[0])
    ids = [i for _, i in picked][:count]
    return ids if len(ids) == count else []


def send_channel_card(ob: "OneBot", target_type: str, target_id: str, traffic: dict) -> None:
    if not traffic.get("send_card"):
        return
    try:
        if target_type == "group":
            ob.call("send_group_msg", group_id=str(target_id), message=[channel_card(traffic)])
        else:
            ob.call("send_private_msg", user_id=str(target_id), message=[channel_card(traffic)])
    except Exception:
        pass


def send_by_ids(ob: "OneBot", target_type: str, target_id: str, ids: list[str],
                traffic: dict, send_card: bool = True) -> dict:
    nodes = [{"type": "node", "data": {"id": i}} for i in ids]
    try:
        if target_type == "group":
            r = ob.call("send_group_forward_msg", group_id=str(target_id), messages=nodes)
        else:
            r = ob.call("send_private_forward_msg", user_id=str(target_id), messages=nodes)
    except OneBotError as e:
        return {"ok": False, "error": str(e)}
    if not r:
        return {"ok": False, "error": "send failed"}
    msg_id = r.get("message_id") if isinstance(r, dict) else ""
    if send_card and traffic.get("send_card"):
        send_channel_card(ob, target_type, target_id, traffic)
    return {"ok": True, "msg_id": str(msg_id or "")}


def _real_seq(msg: dict) -> int:
    try:
        return int(msg.get("real_seq") or 0)
    except Exception:
        return 0


def group_recent_max_real_seq(ob: "OneBot", group_id: str, count: int = 30):
    try:
        data = ob.call("get_group_msg_history", group_id=str(group_id), count=count,
                       message_seq="0", reverseOrder=False) or {}
    except Exception:
        return None
    msgs = data.get("messages") or []
    vals = [_real_seq(m) for m in msgs]
    vals = [v for v in vals if v > 0]
    return max(vals) if vals else None


def group_member_last_sent(ob: "OneBot", group_id: str, uin: str):
    try:
        info = ob.call("get_group_member_info", group_id=str(group_id),
                       user_id=str(uin), no_cache=True) or {}
        v = int(info.get("last_sent_time") or 0)
        return v if v > 0 else None
    except Exception:
        return None


def verify_group_forward(ob: "OneBot", group_id: str, msg_id: str, send_uin: str,
                         before_max=None, before_last_sent=None, started_at=None,
                         tries: int = 5, interval: float = 1.2) -> dict:
    """Confirm the native forward card was committed server-side, not a local echo.

    QQ local echo cards reuse a real_seq that is <= pre-send max (and often
    duplicate another message), while an accepted card gets a fresh real_seq.
    Server-side group member last_sent_time is used as a fallback when the group
    history is not available in the AIO list.
    """
    msg_id = str(msg_id or "")
    last_reason = "no response"
    for attempt in range(max(1, tries)):
        target = None
        msgs = []
        history_ok = False
        try:
            data = ob.call("get_group_msg_history", group_id=str(group_id), count=100,
                           message_seq="0", reverseOrder=False) or {}
            msgs = data.get("messages") or []
            history_ok = True
            for m in msgs:
                if str(m.get("message_id")) == msg_id:
                    target = m
                    break
        except Exception as e:
            last_reason = f"history query failed: {e}"

        local_echo = False
        if target is not None:
            rs = _real_seq(target)
            others = [_real_seq(m) for m in msgs if str(m.get("message_id")) != msg_id]
            duplicate = rs > 0 and rs in others
            if rs > 0 and not duplicate and (before_max is None or rs > int(before_max)):
                return {"ok": True, "verified": "history_real_seq",
                        "real_seq": rs, "before_max": before_max}
            if duplicate or (rs > 0 and before_max is not None and rs <= int(before_max)):
                local_echo = True
                last_reason = f"local echo (real_seq={rs}, before_max={before_max})"
            elif not history_ok:
                last_reason = "history unavailable"
            else:
                last_reason = "sent card not committed yet"
        elif not history_ok:
            last_reason = last_reason if last_reason != "no response" else "history unavailable"
        else:
            last_reason = "sent card not found in group history"

        if not local_echo:
            lst = group_member_last_sent(ob, group_id, send_uin)
            if lst is not None and before_last_sent is not None and lst > int(before_last_sent):
                return {"ok": True, "verified": "member_last_sent_time",
                        "last_sent_time": lst, "before_max": before_max}
            if (lst is not None and before_last_sent is None and started_at is not None
                    and lst >= int(started_at) - 5):
                return {"ok": True, "verified": "member_last_sent_time",
                        "last_sent_time": lst, "before_max": before_max}

        if attempt + 1 < max(1, tries):
            time.sleep(interval)
    return {"ok": False, "error": last_reason, "before_max": before_max}