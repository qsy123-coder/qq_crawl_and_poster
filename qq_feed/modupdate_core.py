# -*- coding: utf-8 -*-
"""MOD 更新群发核心：zip 导入、群列表刷新、两账号批量发送。

流程（与需求一致）：
1. 切到管理员 2175075194，对每个目标群直接发一条合并消息（每张二维码图一个节点，
   节点发送者 = 217），并用 verify_group_forward 确认服务端落库；
2. 切到群主 3372543343，对卡片已成功的每个群立刻发 @全体成员 文本。
"""
from __future__ import annotations

import base64
import copy
import io
import json
import logging
import re
import shutil
import threading
import time
import zipfile
from datetime import date
from pathlib import Path

from . import merged_core as core
from . import modupdate_store as store
from . import napcat

log = logging.getLogger("qq_feed.modupdate")

MAX_UPLOAD_BYTES = 120 * 1024 * 1024
MIN_IMAGE_BYTES = 1024
IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
AT_TEXT_DEFAULT = " 今日 MOD 更新"

_RUN = {
    "running": False, "date_key": "", "phase": "", "current": "", "done": 0,
    "total": 0, "error": "", "started_at": 0, "finished_at": 0, "results": [],
}
_RUN_LOCK = threading.Lock()
_RUN_MUTEX = threading.Lock()


def mcfg(cfg: dict) -> dict:
    m = dict((cfg or {}).get("mod_update") or {})
    m.setdefault("sender_uin", "2175075194")
    m.setdefault("owner_uin", "3372543343")
    m.setdefault("groups_source_uin", m.get("owner_uin") or "3372543343")
    m.setdefault("at_all_text", AT_TEXT_DEFAULT)
    m.setdefault("interval_seconds", 3)
    m.setdefault("max_node_kb", 1400)
    m.setdefault("media_dir", "data/media/modupdate")
    m.setdefault("test_groups", ["test1", "test2"])
    m.setdefault("require_packet", True)
    return m


def media_root(cfg: dict, m: dict | None = None) -> Path:
    m = m or mcfg(cfg)
    p = Path(m["media_dir"])
    if not p.is_absolute():
        p = Path(__file__).resolve().parent.parent / p
    return p.resolve()


def today_key() -> str:
    return date.today().strftime("%Y-%m-%d")


# ---------------- 文件名 / 图片校验 ----------------

def parse_date_key(filename: str) -> str:
    """从 `每日更新-YYYY.M.D.zip` 等文件名解析日期键；失败返回空串。"""
    s = str(filename or "")
    m = re.search(r"(20\d{2})[.\-_年]\s*(\d{1,2})[.\-_月]\s*(\d{1,2})", s)
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}-{mo:02d}-{d:02d}"


def natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(name or ""))]


def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            name = name.encode("cp437").decode("gbk")
        except Exception:
            pass
    return name.replace("\\", "/")


def _safe_name(name: str) -> str:
    base = str(name or "").replace("\\", "/").split("/")[-1].strip()
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)
    return base or "image"


def inspect_image(data: bytes) -> dict:
    """校验 magic + 大小，返回 {ok,width,height,ext,error}。"""
    if not data:
        return {"ok": False, "error": "空图片"}
    if len(data) < MIN_IMAGE_BYTES:
        return {"ok": False, "error": f"图片过小（{len(data)} B）"}
    ext = ""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif data[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    elif data[:2] == b"BM":
        ext = ".bmp"
    if not ext:
        return {"ok": False, "error": "不是有效图片（magic 不匹配）"}
    w = h = 0
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
    except Exception:
        return {"ok": False, "error": "图片无法解码"}
    return {"ok": True, "width": int(w), "height": int(h), "ext": ext}


def _write_batch(cfg: dict, date_key: str, source_name: str, files: list[tuple[str, bytes]]) -> dict:
    """files: [(filename,bytes)]，按自然顺序落盘并写库。"""
    m = mcfg(cfg)
    root = media_root(cfg, m) / date_key
    incoming = sorted(files, key=lambda x: natural_key(x[0]))
    items, errors = [], []
    kept: list[tuple[str, bytes, dict]] = []
    for name, data in incoming:
        info = inspect_image(data)
        if not info.get("ok"):
            errors.append({"filename": name, "error": info.get("error") or "无效图片"})
            continue
        kept.append((name, data, info))
    if not kept:
        return {"ok": False, "error": "没有有效图片", "skipped": errors}

    # 先落临时目录，全部成功再替换旧目录
    tmp = root.with_name(root.name + f".tmp_{time.time_ns()}")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        for seq, (name, data, info) in enumerate(kept, 1):
            base = _safe_name(name)
            stem = Path(base).stem or "image"
            out_name = f"{seq:03d}_{stem}{info['ext']}"
            (tmp / out_name).write_bytes(data)
            items.append({
                "seq": seq, "filename": name, "path": f"{date_key}/{out_name}",
                "size": len(data), "width": info["width"], "height": info["height"],
            })
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        tmp.replace(root)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    conn = store.connect(cfg=cfg)
    try:
        bid = store.upsert_batch(conn, date_key, source_name)
        store.replace_images(conn, bid, items)
    finally:
        conn.close()
    return {"ok": True, "date_key": date_key, "count": len(items),
            "skipped": errors, "images": items}


def save_zip_upload(cfg: dict, filename: str, data_b64: str, date_key: str = "") -> dict:
    try:
        raw = base64.b64decode(data_b64 or "", validate=False)
    except Exception:
        return {"ok": False, "error": "base64 解析失败"}
    if not raw:
        return {"ok": False, "error": "上传内容为空"}
    if len(raw) > MAX_UPLOAD_BYTES:
        return {"ok": False, "error": "zip 过大（上限 120MB）"}
    dk = date_key or parse_date_key(filename) or today_key()
    if not re.match(r"^20\d{2}-\d{2}-\d{2}$", dk):
        return {"ok": False, "error": f"日期格式不对：{dk}"}
    files: list[tuple[str, bytes]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = _decode_zip_name(info)
                base = name.split("/")[-1]
                if not base or base.startswith(".") or "__MACOSX" in name:
                    continue
                if ("/" in name) and name.startswith("/"):
                    continue  # 绝对路径，忽略
                if Path(base).suffix.lower() not in IMG_EXTS:
                    continue
                if info.file_size > 30 * 1024 * 1024:
                    continue
                try:
                    files.append((base, zf.read(info)))
                except Exception:
                    continue
    except zipfile.BadZipFile:
        return {"ok": False, "error": "不是有效的 zip 文件"}
    if not files:
        return {"ok": False, "error": "zip 里没有图片"}
    return _write_batch(cfg, dk, filename or f"{dk}.zip", files)


def save_images_upload(cfg: dict, images: list[dict], filename: str = "", date_key: str = "") -> dict:
    """images: [{name, data_b64}]"""
    dk = date_key or parse_date_key(filename) or today_key()
    if not re.match(r"^20\d{2}-\d{2}-\d{2}$", dk):
        return {"ok": False, "error": f"日期格式不对：{dk}"}
    files: list[tuple[str, bytes]] = []
    for it in images or []:
        name = _safe_name(str(it.get("name") or "image.png"))
        if Path(name).suffix.lower() not in IMG_EXTS:
            continue
        try:
            raw = base64.b64decode(it.get("data_b64") or "")
        except Exception:
            continue
        files.append((name, raw))
    if not files:
        return {"ok": False, "error": "没有可导入的图片"}
    return _write_batch(cfg, dk, filename or f"{dk}", files)


def delete_batch(cfg: dict, date_key: str) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        ok = store.delete_batch(conn, date_key)
    finally:
        conn.close()
    root = media_root(cfg) / date_key
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    return {"ok": True, "deleted": ok}


def image_abs(cfg: dict, rel_path: str) -> str:
    return str((media_root(cfg) / str(rel_path or "")).resolve())


# ---------------- 群列表 ----------------

def _switch_account(cfg, uin: str, switch_fn=None) -> dict:
    """切换便携 QQ；若别的账号正停在扫码页，先停掉再切。"""
    fn = switch_fn or napcat.switch
    sw = fn(cfg, str(uin))
    if sw.get("ok"):
        return sw
    err = str(sw.get("error") or "")
    if "扫码" in err or "等待" in err:
        log.info("切换 %s 时便携 QQ 停在别的账号扫码页，先停止再重试：%s", uin, err)
        try:
            napcat.stop(cfg)
        except Exception:
            pass
        time.sleep(2)
        sw = fn(cfg, str(uin))
    return sw


def _call_group_list(ob) -> list[dict]:
    arr = ob.call("get_group_list", no_cache=True) or []
    return [g for g in arr if isinstance(g, dict)]


def refresh_groups(app, switch_fn=None, client_fn=None) -> dict:
    """依次切 337（群主）与 217（管理员）拉完整群列表并缓存，合并成候选列表。"""
    switch_fn = switch_fn or napcat.switch
    client_fn = client_fn or napcat.client
    cfg = app.cfg
    m = mcfg(cfg)
    owner, sender = str(m["owner_uin"]), str(m["sender_uin"])
    if not napcat.begin_op("modupdate", wait=90, ttl=300):
        return {"ok": False, "error": "便携 QQ 正被其它任务占用，请稍后重试"}
    try:
        return _refresh_groups_locked(app, cfg, m, owner, sender, switch_fn, client_fn)
    finally:
        napcat.end_op("modupdate")


def _refresh_groups_locked(app, cfg, m, owner, sender, switch_fn, client_fn) -> dict:
    sw = _switch_account(cfg, owner, switch_fn)
    if not sw.get("ok"):
        return {"ok": False, "error": f"切换到群主 {owner} 失败：{sw.get('error') or '超时'}"}
    time.sleep(3)  # 刚登录完 AIO 群列表可能还是旧缓存，等同步
    try:
        gl_owner = _call_group_list(client_fn(cfg, timeout=30))
    except Exception as e:
        return {"ok": False, "error": f"拉取 {owner} 群列表失败：{e}"}
    sw2 = _switch_account(cfg, sender, switch_fn)
    if not sw2.get("ok"):
        return {"ok": False, "error": f"切换到管理员 {sender} 失败：{sw2.get('error') or '超时'}"}
    time.sleep(3)
    try:
        gl_sender = _call_group_list(client_fn(cfg, timeout=30))
    except Exception as e:
        return {"ok": False, "error": f"拉取 {sender} 群列表失败：{e}"}

    conn = store.connect(cfg=cfg)
    try:
        store.cache_groups(conn, owner, gl_owner)
        store.cache_groups(conn, sender, gl_sender)
        sender_ids = {str(g.get("group_id") or g.get("id") or "") for g in gl_sender}
        merged: dict[str, dict] = {}
        for g in gl_owner:
            gid = str(g.get("group_id") or g.get("id") or "")
            if not gid:
                continue
            merged[gid] = {
                "id": gid, "name": str(g.get("group_name") or g.get("name") or gid),
                "member_count": int(g.get("member_count") or 0),
                "in_owner": True, "in_sender": gid in sender_ids,
            }
        store.save_groups(conn, list(merged.values()))
        store.prune_groups(conn, list(merged.keys()))
        store.seed_test_selection(conn, m.get("test_groups") or [])
        groups = store.list_groups(conn, only_in_owner=True)
    finally:
        conn.close()
    return {"ok": True, "count": len(groups), "groups": groups}


def select_groups(cfg: dict, group_ids: list[str]) -> dict:
    conn = store.connect(cfg=cfg)
    try:
        store.set_selection(conn, group_ids)
        groups = store.list_groups(conn, only_in_owner=True)
    finally:
        conn.close()
    return {"ok": True, "groups": groups}


# ---------------- 发送 ----------------

def build_nodes(cfg: dict, images: list[dict], sender_uin: str, sender_nick: str,
                max_node_bytes: int | None = None) -> list[dict]:
    """每张二维码图一个节点；超限图片自动压缩副本（不改原文件）。"""
    m = mcfg(cfg)
    if max_node_bytes is None:
        max_node_bytes = int(m.get("max_node_kb") or 1400) * 1024
    ts = int(time.time())
    nodes = []
    for i, im in enumerate(images):
        p = image_abs(cfg, im["path"])
        seg = {"type": "image", "data": {"file": p, "local_path": p}}
        nodes.append({"type": "node", "data": {
            "user_id": str(sender_uin), "nickname": sender_nick or str(sender_uin),
            "time": ts + i, "message": [seg], "content": [seg],
        }})
    nodes = core.prepare_stage_media(nodes, max_node_bytes=max_node_bytes)
    for n in nodes:
        d = n["data"]
        content = [{"type": s["type"], "data": dict(s.get("data") or {})}
                   for s in (d.get("message") or [])]
        d["content"] = content
        d["message"] = copy.deepcopy(content)
    return nodes


def _member_ok(ob, gid: str, uin: str, tries: int = 3) -> bool:
    """判断 uin 是否在群；接口偶发超时不判跳过（交给发送接口自己报错）。"""
    for i in range(max(1, tries)):
        try:
            info = ob.call("get_group_member_info", group_id=str(gid), user_id=str(uin),
                           no_cache=True) or {}
            if not isinstance(info, dict):
                return False
            uid = str(info.get("user_id") or "")
            return uid == str(uin) or bool(info.get("nickname"))
        except Exception as e:
            if i + 1 < max(1, tries):
                time.sleep(1.5)
                continue
            s = str(e).lower()
            transient = any(k in s for k in (
                "timed out", "timeout", "winerror", "connection", "reset", "econn", "network"))
            if transient:
                log.warning("成员校验接口超时（群 %s / 账号 %s），继续尝试发送", gid, uin)
                return True
            return False
    return True


def _at_all_msg(text: str) -> list[dict]:
    return [{"type": "at", "data": {"qq": "all"}},
            {"type": "text", "data": {"text": text}}]


def _verify_at(ob, gid: str, msg_id: str, tries: int = 3) -> bool:
    if not msg_id:
        return False
    for i in range(max(1, tries)):
        try:
            data = ob.call("get_group_msg_history", group_id=str(gid), count=30,
                           message_seq="0", reverseOrder=False) or {}
            for msg in (data.get("messages") or []):
                if str(msg.get("message_id")) != str(msg_id):
                    continue
                for seg in (msg.get("message") or []):
                    if seg.get("type") == "at" and str((seg.get("data") or {}).get("qq")) == "all":
                        return True
            if i + 1 < max(1, tries):
                time.sleep(1)
        except Exception:
            return True  # 历史接口不可用时不判定失败，msg_id 已返回
    return False


def state_snapshot() -> dict:
    with _RUN_MUTEX:
        snap = dict(_RUN)
        snap["results"] = list(_RUN.get("results") or [])
        return snap


def _set_run(**kw) -> None:
    with _RUN_MUTEX:
        for k, v in kw.items():
            _RUN[k] = v


def _push_result(item: dict) -> None:
    with _RUN_MUTEX:
        _RUN["results"].append(item)
        _RUN["done"] = len(_RUN["results"])


def _mark(conn, date_key: str, gid: str, gname: str = "", **fields) -> dict:
    store.upsert_delivery(conn, date_key, gid, group_name=gname, **fields)
    return store.get_delivery(conn, date_key, gid) or {}


def _targets_for(conn, date_key: str, group_ids: list[str], force: bool, retry_at: bool):
    out = []
    groups = {str(g["group_id"]): g for g in store.list_groups(conn, only_in_owner=True)}
    for gid in group_ids:
        gid = str(gid).strip()
        if not gid:
            continue
        g = groups.get(gid) or {}
        d = store.get_delivery(conn, date_key, gid)
        if retry_at:
            if d and d.get("status") in ("card_sent", "sent_at_failed") \
                    and d.get("card_msg_id") and not d.get("at_msg_id"):
                out.append((gid, g.get("name") or gid, "at_only"))
            continue
        if d and d.get("status") == "sent" and not force:
            continue
        if d and d.get("status") in ("card_sent", "sent_at_failed") \
                and d.get("card_msg_id") and not d.get("at_msg_id") and not force:
            out.append((gid, g.get("name") or gid, "at_only"))
            continue
        if force or not d:
            store.reset_delivery(conn, date_key, gid)
        out.append((gid, g.get("name") or gid, "full"))
    return out


def start_broadcast(app, date_key: str, group_ids: list[str], force: bool = False,
                    retry_at: bool = False, background: bool = True,
                    switch_fn=None, client_fn=None) -> dict:
    """启动群发任务；同时刻只允许一个任务。"""
    cfg = app.cfg
    m = mcfg(cfg)
    date_key = str(date_key or "").strip()
    gids = [str(g).strip() for g in (group_ids or []) if str(g).strip()]
    if not date_key:
        return {"ok": False, "error": "缺少日期"}
    if not gids:
        return {"ok": False, "error": "请先勾选目标群"}
    conn = store.connect(cfg=cfg)
    try:
        batch = store.get_batch(conn, date_key)
        images = store.list_images(conn, batch["id"]) if batch else []
    finally:
        conn.close()
    if not batch or not images:
        return {"ok": False, "error": f"{date_key} 还没有导入图片"}
    missing = [im["filename"] for im in images if not Path(image_abs(cfg, im["path"])).is_file()]
    if missing:
        return {"ok": False, "error": f"图片文件缺失：{', '.join(missing[:3])}"}

    with _RUN_MUTEX:
        if _RUN.get("running"):
            return {"ok": False, "error": "已有群发任务在运行", "running": True}
        _RUN.update({
            "running": True, "date_key": date_key, "phase": "starting", "current": "",
            "done": 0, "total": len(gids), "error": "", "started_at": int(time.time()),
            "finished_at": 0, "results": [],
        })
    args = (app, date_key, gids, bool(force), bool(retry_at), switch_fn, client_fn)
    if background:
        threading.Thread(target=_worker, args=args, daemon=True,
                         name="modupdate-send").start()
        return {"ok": True, "started": True, "date_key": date_key, "groups": len(gids)}
    # 测试/同步模式：直接在当前线程执行
    _worker(*args)
    return {"ok": True, **state_snapshot()}


def _worker(app, date_key: str, gids: list[str], force: bool, retry_at: bool,
            switch_fn=None, client_fn=None) -> None:
    switch_fn = switch_fn or napcat.switch
    client_fn = client_fn or napcat.client
    cfg = app.cfg
    m = mcfg(cfg)
    sender, owner = str(m["sender_uin"]), str(m["owner_uin"])
    interval = max(0.0, float(m.get("interval_seconds") or 0))
    at_text = str(m.get("at_all_text") or AT_TEXT_DEFAULT)
    conn = None
    if not napcat.begin_op("modupdate", wait=120, ttl=300):
        _set_run(running=False, finished_at=int(time.time()), phase="done",
                 error="便携 QQ 正被其它任务占用，等待超时")
        return
    try:
        conn = store.connect(cfg=cfg)
        batch = store.get_batch(conn, date_key)
        images = store.list_images(conn, batch["id"]) if batch else []
        if not images:
            _set_run(error="该日期没有图片")
            return
        targets = _targets_for(conn, date_key, gids, force, retry_at)
        _set_run(total=len(targets))
        if not targets:
            _set_run(error="没有需要发送的群（均已发送，可勾选强制重发）")
            return
        full = [(g, n) for g, n, mode in targets if mode == "full"]
        at_only = [(g, n) for g, n, mode in targets if mode == "at_only"]

        # ---------- Phase A：217 管理员发布合并消息 ----------
        at_list: list[tuple[str, str]] = []
        if full:
            _set_run(phase="switch_sender", current=sender)
            napcat.set_exclusive("modupdate", ttl=240)
            sw = _switch_account(cfg, sender, switch_fn)
            if not sw.get("ok"):
                err = f"切换到管理员 {sender} 失败：{sw.get('error') or '超时'}"
                for gid, gname in full:
                    _mark(conn, date_key, gid, gname, status="failed", error=err,
                          started_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False, "error": err})
                _set_run(error=err)
                return
            ob = client_fn(cfg, timeout=60)
            if m.get("require_packet") and not ob.packet_ok():
                err = "packet 后端未就绪（nc_get_packet_status 失败），拒绝发送"
                for gid, gname in full:
                    _mark(conn, date_key, gid, gname, status="failed", error=err,
                          started_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False, "error": err})
                _set_run(error=err)
                return
            try:
                nick = str((ob.login_info() or {}).get("nickname") or "")
            except Exception:
                nick = ""
            nodes = build_nodes(cfg, images, sender, nick or sender)
            _set_run(phase="send_cards")
            for gid, gname in full:
                napcat.set_exclusive("modupdate", ttl=240)
                _set_run(current=gid)
                started = time.time()
                _mark(conn, date_key, gid, gname, status="sending", error=None,
                      started_at=store.now_str())
                if not _member_ok(ob, gid, sender):
                    err = f"管理员 {sender} 不在群 {gid}"
                    _mark(conn, date_key, gid, gname, status="skipped", error=err)
                    _push_result({"group_id": gid, "name": gname, "ok": False, "error": err})
                    continue
                try:
                    pre_max = core.group_recent_max_real_seq(ob, gid)
                    pre_last = core.group_member_last_sent(ob, gid, sender)
                    r = ob.call("send_group_forward_msg", group_id=gid, messages=nodes)
                    msg_id = str((r or {}).get("message_id") or "") if isinstance(r, dict) else ""
                    if not r or not msg_id:
                        raise RuntimeError("send_group_forward_msg 未返回 message_id")
                except Exception as e:
                    err = f"合并消息发送失败：{e}"
                    _mark(conn, date_key, gid, gname, status="failed", error=err)
                    _push_result({"group_id": gid, "name": gname, "ok": False, "error": err})
                    continue
                ver = core.verify_group_forward(
                    ob, gid, msg_id, sender, before_max=pre_max,
                    before_last_sent=pre_last, started_at=started)
                if not ver.get("ok"):
                    err = "群消息未确认送达（可能本地回显）：" + str(ver.get("error") or "未确认")
                    _mark(conn, date_key, gid, gname, status="failed", card_msg_id=msg_id,
                          error=err)
                    _push_result({"group_id": gid, "name": gname, "ok": False, "error": err})
                    continue
                _mark(conn, date_key, gid, gname, status="card_sent", card_msg_id=msg_id,
                      verify=str(ver.get("verified") or ""), error=None, at_msg_id=None)
                at_list.append((gid, gname))
                if interval:
                    time.sleep(interval)
        at_list.extend(at_only)

        # ---------- Phase B：337 群主 @全体成员 ----------
        if at_list:
            _set_run(phase="switch_owner", current=owner)
            napcat.set_exclusive("modupdate", ttl=240)
            sw2 = _switch_account(cfg, owner, switch_fn)
            if not sw2.get("ok"):
                err = f"切换到群主 {owner} 失败：{sw2.get('error') or '超时'}"
                for gid, gname in at_list:
                    _mark(conn, date_key, gid, gname, status="sent_at_failed",
                          error=err, sent_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False,
                                  "error": err, "card_ok": True})
                _set_run(error=err)
                return
            ob2 = client_fn(cfg, timeout=60)
            time.sleep(2)  # 切号后等 AIO 群资料同步
            _set_run(phase="send_at")
            for gid, gname in at_list:
                napcat.set_exclusive("modupdate", ttl=240)
                _set_run(current=gid)
                if not _member_ok(ob2, gid, owner):
                    err = f"群主 {owner} 不在群 {gid}"
                    _mark(conn, date_key, gid, gname, status="sent_at_failed", error=err,
                          sent_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False,
                                  "error": err, "card_ok": True})
                    continue
                try:
                    r2 = ob2.call("send_group_msg", group_id=gid,
                                  message=_at_all_msg(at_text))
                    at_id = str((r2 or {}).get("message_id") or "") if isinstance(r2, dict) else ""
                    if not r2 or not at_id:
                        raise RuntimeError("send_group_msg 未返回 message_id")
                except Exception as e:
                    err = f"@全体发送失败：{e}"
                    _mark(conn, date_key, gid, gname, status="sent_at_failed", error=err,
                          sent_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False,
                                  "error": err, "card_ok": True})
                    continue
                if not _verify_at(ob2, gid, at_id):
                    err = "@全体消息未在群历史中确认"
                    _mark(conn, date_key, gid, gname, status="sent_at_failed", at_msg_id=at_id,
                          error=err, sent_at=store.now_str())
                    _push_result({"group_id": gid, "name": gname, "ok": False,
                                  "error": err, "card_ok": True})
                    continue
                _mark(conn, date_key, gid, gname, status="sent", at_msg_id=at_id,
                      error=None, sent_at=store.now_str())
                _push_result({"group_id": gid, "name": gname, "ok": True})
                if interval:
                    time.sleep(interval)
    except Exception as e:
        log.exception("MOD 群发任务异常")
        _set_run(error=f"任务异常：{e}")
    finally:
        napcat.end_op("modupdate")
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        _set_run(running=False, finished_at=int(time.time()),
                 phase="done")
