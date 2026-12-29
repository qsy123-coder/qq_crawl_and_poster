# -*- coding: utf-8 -*-
"""合并记录 / 引流配置的 HTTP 路由（挂到现有 web.Handler）。"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import os
import urllib.parse
from pathlib import Path

from . import merged_core as core
from . import merged_store as ms
from . import merged_sched as sched
from . import napcat
from . import merged_vision
from . import config as cfgmod

_READY: set[str] = set()
log = logging.getLogger("qq_feed.merged.web")
_STAGE_MAX_AGE_SECONDS = 3600


def _traffic_sig(attr_uin, attr_nick, traffic: dict) -> str:
    return hashlib.sha1(json.dumps({
        "header_text": traffic.get("header_text") or "",
        "footer_text": traffic.get("footer_text") or "",
        "links": traffic.get("links") or [],
        "card": traffic.get("card") or {},
        "send_card": bool(traffic.get("send_card")),
        "attr": [str(attr_uin), str(attr_nick)],
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _stage_fresh(r: dict, attr_uin, attr_nick, traffic: dict, now=None):
    t0 = int(r.get("stage_t0") or 0)
    cnt = int(r.get("stage_count") or 0)
    if not (t0 and cnt):
        return False, "missing"
    age = int(now if now is not None else time.time()) - t0
    if age < -120 or age > _STAGE_MAX_AGE_SECONDS:
        return False, "expired"
    if str(r.get("stage_attr") or "") != str(attr_uin):
        return False, "attr"
    if str(r.get("stage_sig") or "") != _traffic_sig(attr_uin, attr_nick, traffic):
        return False, "sig"
    return True, ""


def _merged_account_rows(app) -> list[dict]:
    """合并记录可见账号：发布台账号 + 合并配置里的排期/署名账号（取并集）。

    在发布台「账号」里移除账号只删 data/accounts.yaml；merged.schedule.accounts
    与 merged.attribution_uin 仍在用这些号，取并集后合并页账号卡片不会跟着消失。
    """
    rows: list[dict] = []
    seen: set[str] = set()
    for a in cfgmod.accounts(app.cfg):
        u = str(a.get("uin") or "").strip()
        if u and u not in seen:
            seen.add(u)
            rows.append(dict(a))
    m = _cfg_merged(app)

    def _add(uin, name: str = ""):
        u = str(uin or "").strip()
        if not u or u in seen:
            return
        seen.add(u)
        rows.append({"uin": u, "name": name or u, "enabled": True})

    try:
        for u in sched.sched_uins(app):
            _add(u, u)
    except Exception:
        pass
    _add(m.get("attribution_uin"), str(m.get("attribution_nick") or ""))
    return rows


def _accounts_overview(app) -> dict:
    """账号 + 头像 + 群聊。当前在线号实时抓群列表并缓存，离线号用上次缓存。"""
    db = app.db()
    try:
        st = napcat.status(app.cfg)
        online_uin = str(st.get("uin") or "") if st.get("online") else ""
        if online_uin:
            try:
                ob = napcat.client(app.cfg, timeout=10)
                gl = ob.call("get_group_list") or []
                groups = [{"id": str(g.get("group_id")),
                           "name": g.get("group_name") or "",
                           "member_count": int(g.get("member_count") or 0)}
                          for g in gl if g.get("group_id")]
                db.set_setting(f"groups_{online_uin}", json.dumps(groups, ensure_ascii=False))
                db.set_setting(f"groups_ts_{online_uin}", ms.now_str())
                _GINFO_CACHE.update(t=0.0, map={})
            except Exception:
                pass
        sent = {r["account_uin"]: r["c"] for r in db.conn.execute(
            "SELECT account_uin, COUNT(*) c FROM merged_deliveries "
            "WHERE target_type='group' AND account_uin IS NOT NULL AND account_uin<>'' "
            "GROUP BY account_uin")}
        today = ms.now_str()[:10]
        today_sent = {r["account_uin"]: r["c"] for r in db.conn.execute(
            "SELECT account_uin, COUNT(*) c FROM merged_deliveries "
            "WHERE target_type='group' AND account_uin IS NOT NULL AND account_uin<>'' "
            "AND sent_at LIKE ? GROUP BY account_uin", (today + "%",))}

        attr_uin = str((app.cfg.get("merged") or {}).get("attribution_uin") or "")
        out = []
        for a in _merged_account_rows(app):
            uin = a["uin"]
            acc_counts = ms.counts(db.path, uin)
            try:
                groups = json.loads(db.get_setting(f"groups_{uin}", "") or "[]")
            except Exception:
                groups = []
            try:
                disabled = set(json.loads(db.get_setting(f"disabled_groups_{uin}", "") or "[]"))
            except Exception:
                disabled = set()
            groups = [{**g, "enabled": str(g.get("id")) not in disabled} for g in groups]
            # 按人数从高到低，人数未知的排后面
            groups.sort(key=lambda g: (-(g.get("member_count") or 0), g.get("name") or ""))
            out.append({
                "uin": uin,
                "name": a["name"],
                "enabled": a["enabled"],
                "online": bool(online_uin and online_uin == uin),
                "avatar": f"/api/avatar?uin={uin}",
                "groups": groups,
                "groups_ts": db.get_setting(f"groups_ts_{uin}", "") or "",
                "sent": sent.get(uin, 0),
                "sent_today": today_sent.get(uin, 0),
                "counts": acc_counts,
                "attribution": bool(attr_uin and uin == attr_uin),
            })
        return {"ok": True, "online_uin": online_uin, "accounts": out}
    finally:
        db.close()


def _cfg_merged(app) -> dict:
    return app.cfg.get("merged") or {}


def _paths(app):
    m = _cfg_merged(app)
    return {
        "source_uin": str(m.get("source_uin") or "3372543343"),
        "send_uin": str(m.get("send_uin") or "1420286242"),
        "source_group": str(m.get("source_group") or "1127523449"),
        "relay_group": str(m.get("relay_group") or "1126407594"),
        "filter_group": str(m.get("filter_group") or "741167997"),
        "attribution_uin": str(m.get("attribution_uin") or ""),
        "attribution_nick": str(m.get("attribution_nick") or ""),
    }


def _db(app) -> str:
    p = str(Path(app.cfg["storage"]["db"]).resolve())
    if p not in _READY:
        ms.ensure_schema(p)
        _READY.add(p)
    return p


def _media_root(app) -> Path:
    return Path(app.cfg["storage"]["media_dir"]).resolve()


def _media_url(app, p: str | None) -> str:
    if not p:
        return ""
    try:
        rel = Path(p).resolve().relative_to(_media_root(app))
        return "/media/" + urllib.parse.quote(rel.as_posix())
    except Exception:
        return ""


def _images(nodes) -> list[dict]:
    out = []
    for n in nodes or []:
        for s in n.get("message") or []:
            if s.get("type") != "image":
                continue
            d = s.get("data") or {}
            if d.get("local_path"):
                out.append({"path": d["local_path"], "url": d.get("url") or ""})
    return out


_GINFO_CACHE = {"t": 0.0, "map": {}}


def _group_info_map(app) -> dict:
    """群号→{id,name,member_count}：各账号缓存的群列表合并 + 配置角色群兜底。

    多账号群列表按人数/名称合并（人数取非零较大值，名称优先真实群名）；
    60 秒缓存。头像由前端用群号拼 https://p.qlogo.cn/gh/<gid>/<gid>/100。
    """
    now = __import__("time").time()
    if now - _GINFO_CACHE["t"] < 60 and _GINFO_CACHE["map"]:
        return _GINFO_CACHE["map"]
    m = _cfg_merged(app)
    info: dict[str, dict] = {}
    for key, label in (("source_group", "源群"), ("relay_group", "消息中转群"),
                       ("filter_group", "手动筛选群")):
        gid = str(m.get(key) or "")
        if gid:
            info[gid] = {"id": gid, "name": label, "member_count": 0, "label": label}
    try:
        import sqlite3
        conn = sqlite3.connect(_db(app), timeout=5)
        try:
            rows = conn.execute(
                "SELECT k,v FROM settings WHERE k LIKE 'groups_%' "
                "AND k NOT LIKE 'groups_ts_%'").fetchall()
            for _k, raw in rows:
                try:
                    arr = json.loads(raw or "[]")
                except Exception:
                    continue
                if not isinstance(arr, list):
                    continue
                for g in arr:
                    if not isinstance(g, dict):
                        continue
                    gid = str(g.get("id") or "")
                    if not gid:
                        continue
                    cur = info.setdefault(gid, {"id": gid, "name": gid, "member_count": 0})
                    nm = str(g.get("name") or "").strip()
                    if nm:
                        # 有真实群名就用真实群名，角色群标签只是无缓存时兜底
                        cur["name"] = nm
                    try:
                        mc = int(g.get("member_count") or 0)
                    except (TypeError, ValueError):
                        mc = 0
                    if mc > int(cur.get("member_count") or 0):
                        cur["member_count"] = mc
        finally:
            conn.close()
    except Exception:
        pass
    _GINFO_CACHE.update(t=now, map=info)
    return info


def _group_names(app) -> dict:
    """群号→群名：配置里的三个角色群 + 各账号缓存的群列表。"""
    return {gid: (g.get("name") or gid) for gid, g in _group_info_map(app).items()}


def _group_id_of_target(target: dict) -> str:
    if str(target.get("target_type") or "") != "group":
        return ""
    gid = str(target.get("target_id") or "")
    return gid if gid.isdigit() else ""


def _enrich_targets(app, targets: list[dict]) -> list[dict]:
    """给投递目标补上群名/群人数，以及该群收到过的合并记录统计。"""
    info = _group_info_map(app)
    try:
        stats = ms.delivery_stats_by_target(str(Path(app.cfg["storage"]["db"]).resolve()))
    except Exception:
        stats = {}
    out = []
    for t in targets or []:
        d = dict(t)
        gid = _group_id_of_target(d)
        if gid:
            gi = info.get(gid) or {}
            d["member_count"] = int(gi.get("member_count") or 0)
            if gi.get("name") and (not d.get("name") or str(d.get("name")) == gid):
                d["name"] = gi["name"]
            d["avatar"] = f"https://p.qlogo.cn/gh/{gid}/{gid}/100"
            st = stats.get(gid) or {}
            d["delivered_records"] = int(st.get("delivered_records") or 0)
            d["last_delivered_at"] = st.get("last_delivered_at") or ""
        else:
            d["delivered_records"] = 0
            d["last_delivered_at"] = ""
        out.append(d)
    return out


def _uin_nick(app, uin: str) -> str:
    uin = str(uin or "")
    m = _cfg_merged(app)
    if uin and uin == str(m.get("attribution_uin") or ""):
        return str(m.get("attribution_nick") or uin)
    for a in _merged_account_rows(app):
        if a["uin"] == uin:
            return a.get("name") or uin
    return uin


def _record_json(app, r: dict, full=False) -> dict:
    images = r.get("images") or []
    for im in images:
        im["media_url"] = _media_url(app, im.get("path"))
    data = {
        "id": r["id"], "source_kind": r.get("source_kind"), "source_group": r.get("source_group"),
        "card_msg_id": r.get("card_msg_id"), "title": r.get("title"), "sender": r.get("sender"),
        "card_time": r.get("card_time"), "status": r.get("status"),
        "reject_reason": r.get("reject_reason"), "images": images,
        "image_count": len(images), "target_type": r.get("target_type") or "self",
        "target_id": r.get("target_id") or "self", "header_text": r.get("header_text") or "",
        "footer_text": r.get("footer_text"), "links": r.get("links"),
        "card": r.get("card"), "fetched_at": r.get("fetched_at"),
        "sent_at": r.get("sent_at"), "error": r.get("error"),
        "sent_by": r.get("sent_by"), "account_uin": r.get("account_uin"),
        "delivery_count": int(r.get("delivery_count") or 0),
        "delivery_group_count": int(r.get("delivery_group_count") or 0),
        "last_delivery_at": r.get("last_delivery_at") or "",
        "stage_attr": r.get("stage_attr"),
        "video_count": sum(1 for n in (r.get("nodes") or [])
                           for seg in (n.get("message") or [])
                           if seg.get("type") == "video"),
        "attribution": {
            "uin": str(r.get("stage_attr") or (_cfg_merged(app).get("attribution_uin") or "")),
            "nick": (r.get("stage_attr_nick")
                     or _uin_nick(app, str(r.get("stage_attr")
                                           or (_cfg_merged(app).get("attribution_uin") or "")))),
        },
        "source_group_name": _group_names(app).get(str(r.get("source_group") or ""),
                                                   str(r.get("source_group") or "")),
        "source_group_member_count": int(
            (_group_info_map(app).get(str(r.get("source_group") or "")) or {}).get("member_count") or 0),
        "source_group_avatar": (
            f"https://p.qlogo.cn/gh/{r.get('source_group')}/{r.get('source_group')}/100"
            if str(r.get("source_group") or "").isdigit() else ""),
        "staged": bool(r.get("stage_count")),
    }
    if full:
        nodes = json.loads(json.dumps(r.get("nodes") or [], ensure_ascii=False))
        for n in nodes:
            for seg in n.get("message") or []:
                if seg.get("type") in ("image", "video"):
                    d = seg.get("data") or {}
                    d["media_url"] = _media_url(app, d.get("local_path"))
        data["nodes"] = nodes
        try:
            dbp = str(Path(app.cfg["storage"]["db"]).resolve())
            info = _group_info_map(app)
            gnames = _group_names(app)
            dels = []
            for d in ms.list_deliveries(dbp, int(r["id"])):
                gid = str(d.get("target_id") or "")
                if d.get("target_type") == "group":
                    gi = info.get(gid) or {}
                    d["target_name"] = gi.get("name") or gnames.get(gid) or gid
                    d["group_id"] = gid if gid.isdigit() else ""
                    d["group_member_count"] = int(gi.get("member_count") or 0)
                    d["avatar"] = (f"https://p.qlogo.cn/gh/{gid}/{gid}/100"
                                   if gid.isdigit() else "")
                else:
                    d["target_name"] = "自己（测试）"
                    d["group_id"] = ""
                    d["group_member_count"] = 0
                    d["avatar"] = ""
                dels.append(d)
            data["deliveries"] = dels
            summ = ms.delivery_summary(dbp, int(r["id"]))
            data["delivery_count"] = summ["delivery_count"]
            data["delivery_group_count"] = summ["delivery_group_count"]
            data["last_delivery_at"] = summ["last_delivery_at"]
        except Exception:
            log.warning("读取投递历史失败 #%s", r.get("id"), exc_info=True)
            data.setdefault("deliveries", [])
    return data


def _target(app, r: dict, body: dict | None = None) -> tuple[str, str]:
    body = body or {}
    ttype = body.get("target_type") or r.get("target_type") or "self"
    tid = body.get("target_id") or r.get("target_id")
    if not tid or tid == "self":
        ttype, tid = "self", _paths(app)["send_uin"]
    return ttype, str(tid)


def route_get(handler, app, path: str, qs: dict) -> bool:
    db = _db(app)
    if path == "/api/accounts/overview":
        handler._send(200, _accounts_overview(app))
        return True
    if path == "/api/merged/fetch/sources":
        uin = (qs.get("uin") or [""])[0] or _paths(app)["source_uin"]
        groups = _allowed_fetch_groups(app, uin)
        info = _group_info_map(app)
        sgid, rgid = _paths(app)["source_group"], _paths(app)["relay_group"]
        sgi, rgi = info.get(sgid) or {}, info.get(rgid) or {}
        handler._send(200, {
            "ok": True, "uin": uin,
            "source_group": sgid,
            "source_group_name": sgi.get("name") or "源群",
            "source_group_member_count": int(sgi.get("member_count") or 0),
            "relay_group": rgid,
            "relay_group_name": rgi.get("name") or "消息中转群",
            "relay_group_member_count": int(rgi.get("member_count") or 0),
            "groups": [{"id": str(g.get("id")), "name": g.get("name") or "",
                        "member_count": int(g.get("member_count") or 0)}
                       for g in groups],
        })
        return True
    if path == "/api/napcat/qr/status":
        uin = str((qs.get("uin") or [""])[0] or _paths(app)["send_uin"])
        st = napcat.qr_status(app.cfg, uin)
        if st.get("online") and str(st.get("uin")) == uin:
            # 扫码登录成功后让该账号的合并排期立刻重试一次（只在错误是登录/扫码类时触发，
            # 避免每次状态轮询都把 next_at 重置，导致失败时反复重试刷屏）。
            try:
                _dbq = app.db()
                try:
                    err = str(_dbq.get_setting(f"merged_sched_error_{uin}", "") or "")
                    login_err = any(k in err for k in (
                        "快速登录", "扫码", "未登录", "请先切换", "需要先用", "启动失败"))
                    if login_err:
                        k = f"merged_sched_next_{uin}"
                        cur = float(_dbq.get_setting(k, "0") or 0)
                        if cur > time.time() + 5:
                            _dbq.set_setting(k, str(int(time.time())))
                        _dbq.set_setting(f"merged_sched_error_{uin}", "")
                        _dbq.set_setting(f"merged_sched_fail_since_{uin}", "")
                        log.info("便携 QQ %s 扫码登录成功，立即重置合并排期重试时间", uin)
                finally:
                    _dbq.close()
            except Exception:
                pass
        handler._send(200, st)
        return True
    if path == "/api/merged/schedule":
        uin = (qs.get("uin") or [None])[0]
        handler._send(200, {"ok": True, "schedule": sched.snapshot(app, uin)})
        return True
    if path == "/api/merged/state":
        p = _paths(app)
        acc_q = (qs.get("account") or [None])[0]
        handler._send(200, {"ok": True, "napcat": napcat.status(app.cfg),
                            "counts": ms.counts(db, acc_q),
                            "schedule": sched.snapshot(app, (qs.get("uin") or [None])[0]),
                            "targets": _enrich_targets(app, ms.list_targets(db)),
                            "config": p})
        return True
    if path == "/api/merged/records":
        st = (qs.get("status") or [None])[0]
        src = (qs.get("source") or [None])[0]
        limit = min(int((qs.get("limit") or ["100"])[0]), 500)
        offset = int((qs.get("offset") or ["0"])[0])
        acc = (qs.get("account") or [None])[0]
        rows = ms.list_records(db, st, src, limit, offset, acc)
        dcounts = ms.delivery_counts_for_records(db, [int(r["id"]) for r in rows])
        for r in rows:
            c = dcounts.get(int(r["id"])) or {}
            r["delivery_count"] = int(c.get("delivery_count") or 0)
            r["delivery_group_count"] = int(c.get("delivery_group_count") or 0)
            r["last_delivery_at"] = c.get("last_delivery_at") or ""
        handler._send(200, {"ok": True, "records": [_record_json(app, r) for r in rows],
                            "counts": ms.counts(db, acc)})
        return True
    if path.startswith("/api/merged/records/"):
        tail = path[len("/api/merged/records/"):]
        if tail.isdigit():
            r = ms.get_record(db, int(tail))
            if not r:
                handler._err(404, "not found")
            else:
                handler._send(200, {"ok": True, "record": _record_json(app, r, full=True)})
            return True
    if path == "/api/merged/traffic":
        g = ms.get_traffic(db)
        handler._send(200, {"ok": True, "traffic": g, "default": core.DEFAULT_TRAFFIC,
                            "presets": ms.list_presets(db)})
        return True
    if path == "/api/merged/traffic/target":
        ttype = (qs.get("type") or ["group"])[0]
        tid = (qs.get("id") or [""])[0]
        if ttype == "self":
            tid = _paths(app)["send_uin"]
        ov = ms.get_override(db, ttype, tid) if tid else None
        handler._send(200, {"ok": True, "override": ov,
                            "effective": ms.effective_traffic(db, ttype, tid or "")})
        return True
    if path == "/api/merged/targets":
        handler._send(200, {"ok": True,
                            "targets": _enrich_targets(app, ms.list_targets(db))})
        return True
    return False


def route_patch(handler, app, path: str, body: dict) -> bool:
    db = _db(app)
    if path.startswith("/api/merged/records/"):
        tail = path[len("/api/merged/records/"):]
        if not tail.isdigit():
            return False
        r = ms.get_record(db, int(tail))
        if not r:
            handler._err(404, "not found")
            return True
        fields = {}
        for k in ("header_text", "footer_text", "target_type", "target_id"):
            if k in body:
                fields[k] = body[k]
        if "links" in body:
            fields["links_json"] = json.dumps(body["links"] or [], ensure_ascii=False)
        if "card" in body:
            fields["card_json"] = json.dumps(body["card"] or {}, ensure_ascii=False)
        if "nodes" in body:
            fields["nodes_json"] = json.dumps(body["nodes"] or [], ensure_ascii=False)
            fields["images_json"] = json.dumps(_images(body["nodes"]), ensure_ascii=False)
        if any(k in body for k in ("nodes", "header_text", "footer_text", "links")):
            # 内容/引流改过之后已准备的署名节点作废，下次投递重新准备
            fields["stage_t0"] = 0
            fields["stage_count"] = 0
            fields["stage_sig"] = ""
        ms.update_record(db, int(tail), **fields)
        handler._send(200, {"ok": True})
        return True
    return False


_FETCH_LOCK = threading.Lock()
_FETCH_LAST = {"t": 0.0}


def _do_refetch(app, rid: int) -> dict:
    """重拉入口：任何异常都转成 JSON 错误，不让 HTTP 500。"""
    try:
        return _do_refetch_inner(app, rid)
    except Exception as e:
        log.exception("重拉 #%s 失败", rid)
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _do_refetch_inner(app, rid: int) -> dict:
    """重新拉取一条已入库记录的卡片：按 message_id 找到群消息 → 展开 → 重下媒体。

    用于媒体被 QQ 清理/入库时漏下载的情况；卡片和内层消息都还在时能补齐。
    """
    db = _db(app)
    r = ms.get_record(db, rid)
    if not r:
        return {"ok": False, "error": "记录不存在"}
    gid = str(r.get("source_group") or "").strip()
    mid = str(r.get("card_msg_id") or "").strip()
    if not gid or not mid:
        return {"ok": False, "error": "缺少来源群/卡片 id，无法重拉"}
    p = _paths(app)
    ok, err = napcat.ensure_account(app.cfg, p["source_uin"])
    if not ok:
        return {"ok": False, "error": err}
    # 群历史接口本身很慢（一次 30-60s），给足超时；重拉是低频操作
    ob = napcat.client(app.cfg, timeout=180)
    card = core.find_card(ob, int(gid), mid, pages=300,
                          card_time=int(r.get("card_time") or 0), budget_s=180.0)
    if not card:
        return {"ok": False, "error": "群里已找不到这张卡片（可能已被删除/过期）"}
    nodes = None
    for ref in card.get("refs") or []:
        try:
            nodes = core.normalize_nodes(ob.forward(ref).get("messages"))
            if nodes:
                break
        except Exception as e:
            log.warning("重拉 #%s ref %s 失败: %s", rid, ref, e)
    if not nodes:
        return {"ok": False, "error": "卡片还在，但内层消息已过期，无法展开"}
    nodes = core.strip_traffic(core.merge_nodes(core.flatten_nodes(nodes)))
    target = _media_root(app) / "merged" / mid
    _peers = []
    for _x in (gid, p.get("relay_group"), p.get("source_group")):
        if _x and str(_x) not in _peers:
            _peers.append(str(_x))
    got = core.download_media(nodes, target, log=lambda m: log.info("%s", m),
                              ob=ob, peers=_peers)
    videos = core.count_videos(nodes)
    playable = sum(
        1 for n in nodes for s in (n.get("message") or [])
        if s.get("type") == "video"
        and (s.get("data") or {}).get("local_path")
        and Path((s.get("data") or {}).get("local_path")).is_file())
    ms.update_record(
        db, rid,
        nodes_json=json.dumps(nodes, ensure_ascii=False),
        images_json=json.dumps(_images(nodes), ensure_ascii=False),
        title=card.get("sender") or r.get("title") or "聊天记录",
        sender=card.get("sender") or r.get("sender") or "",
        card_time=card.get("card_time") or r.get("card_time"))
    log.info("重拉 #%s：%s 节点，媒体 %s，视频 %s/%s 可播放",
             rid, len(nodes), got, playable, videos)
    return {"ok": True, "nodes": len(nodes), "media": got,
            "videos": videos, "playable": playable}


def _do_fetch(app, body: dict) -> dict:
    if not _FETCH_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "上一次拉取还在进行中，请稍候"}
    try:
        return _do_fetch_locked(app, body)
    finally:
        _FETCH_LOCK.release()


def _allowed_fetch_groups(app, uin: str) -> list[dict]:
    db = app.db()
    try:
        try:
            groups = json.loads(db.get_setting(f"groups_{uin}", "") or "[]")
        except Exception:
            groups = []
        try:
            disabled = set(json.loads(db.get_setting(f"disabled_groups_{uin}", "") or "[]"))
        except Exception:
            disabled = set()
    finally:
        db.close()
    out = [g for g in groups if str(g.get("id") or "") and str(g.get("id")) not in disabled]
    out.sort(key=lambda g: (-(g.get("member_count") or 0), str(g.get("id"))))
    return out


def _ingest_cards(app, source_kind: str, gid: str, cards: list[dict],
                  skipped_existing: int, db: str, media_root, vision: bool,
                  ob=None) -> dict:
    added = rejected = errors = 0
    skipped = int(skipped_existing)
    _p = _paths(app)
    _peers = []
    for _x in (gid, _p.get("relay_group"), _p.get("source_group")):
        if _x and str(_x) not in _peers:
            _peers.append(str(_x))
    for c in cards:
        if ms.exists_record(db, gid, c["card_msg_id"]):
            skipped += 1
            continue
        try:
            nodes = core.strip_traffic(c["nodes"])
            d = media_root / c["card_msg_id"]
            core.download_media(nodes, d, log=lambda m: log.info("%s", m),
                                ob=ob, peers=_peers)
            reason = core.filter_reason(nodes, str(d))
        except Exception:
            log.exception("处理卡片 %s 失败", c.get("card_msg_id"))
            errors += 1
            continue
        has_video = core.count_videos(nodes) > 0
        if not reason and vision and not has_video:
            try:
                paths = [((seg.get("data") or {}).get("local_path"))
                         for n in nodes for seg in (n.get("message") or [])
                         if seg.get("type") == "image"]
                paths = [x for x in paths if x]
                if paths:
                    ok_visual, score = merged_vision.record_ok(paths)
                    if not ok_visual:
                        reason = f"非二次元/美女图片（keep={score:.2f}）"
            except Exception:
                log.exception("视觉筛选失败 %s", c.get("card_msg_id"))
                reason = "视觉筛选异常，跳过"
        rec = {
            "source_kind": source_kind, "source_group": gid,
            "card_msg_id": c["card_msg_id"], "source_ref": "",
            "title": c.get("sender") or "聊天记录", "sender": c.get("sender") or "",
            "card_time": c["card_time"], "nodes": nodes, "images": _images(nodes),
            "status": "rejected" if reason else "pending", "reject_reason": reason,
        }
        ms.upsert_record(db, rec)
        if reason:
            rejected += 1
        else:
            added += 1
    return {"total": len(cards) + skipped, "pending": added, "rejected": rejected,
            "skipped": skipped, "errors": errors}


def _do_fetch_locked(app, body: dict) -> dict:
    import time as _t
    import random as _r
    now = _t.time()
    if now - _FETCH_LAST["t"] < 5:
        return {"ok": False, "error": "拉取过于频繁，请 5 秒后再试"}
    _FETCH_LAST["t"] = now
    p = _paths(app)
    source = body.get("source") or "relay"
    # 拉取强度预设：count(每页消息) / pages(历史页数) / cap(单次最多新卡)
    PROFILES = {
        "quick":    (50, 2, 30),
        "standard": (100, 10, 80),
        "deep":     (100, 30, 240),
        "full":     (100, 80, 600),
    }
    prof = str(body.get("profile") or "").lower()
    if prof in PROFILES:
        count, pages, card_cap = PROFILES[prof]
    else:
        prof = "custom"
        count = min(int(body.get("count") or 30), 100)
        pages = min(int(body.get("pages") or 1), 300)
        card_cap = min(int(body.get("cap") or 40), 800)
    offset = max(0, int(body.get("offset") or 0))
    vision = (app.cfg.get("merged") or {}).get("vision_filter", True)
    ok, err = napcat.ensure_account(app.cfg, p["source_uin"])
    if not ok:
        return {"ok": False, "error": err}
    ob = napcat.client(app.cfg, timeout=30)
    db = _db(app)
    media_root = _media_root(app) / "merged"

    def fetch_safe(gid: str, pages_use: int, card_cap_use: int, skip_ids):
        try:
            return core.fetch_cards(ob, int(gid), count, pages_use,
                                    max_cards=card_cap_use, offset=0,
                                    skip_ids=skip_ids)
        except Exception as e:
            msg = str(e).lower()
            if any(k in msg for k in ("10061", "refused", "connection", "reset")):
                log.warning("拉取时 OneBot 断开，尝试重启采集号后重试：%s", e)
                sw = napcat.switch(app.cfg, p["source_uin"])
                if sw.get("ok"):
                    return core.fetch_cards(ob, int(gid), count, min(pages_use, 10),
                                            max_cards=card_cap_use, offset=0,
                                            skip_ids=skip_ids)
            raise

    def skip_ids_for(gid: str) -> list[str]:
        try:
            import sqlite3
            conn = sqlite3.connect(db, timeout=5)
            try:
                return [r[0] for r in conn.execute(
                    "SELECT card_msg_id FROM merged_records WHERE source_group=?",
                    (str(gid),))]
            finally:
                conn.close()
        except Exception:
            return []

    # ---------- 全部群（含禁用） ----------
    if source in ("every", "allgroups"):
        uin = str(body.get("uin") or p["source_uin"])
        dbx = app.db()
        try:
            try:
                all_groups = json.loads(dbx.get_setting(f"groups_{uin}", "") or "[]")
            except Exception:
                all_groups = []
        finally:
            dbx.close()
        groups = [g for g in all_groups if str(g.get("id") or "")][:20]
        if not groups:
            return {"ok": False, "error": f"账号 {uin} 的群列表还未缓存，请先切号刷新"}
        count = min(count, 50)
        gpages = max(1, min(pages, 2))
        total = pending = rejected = skipped = errors = 0
        per_group = []
        processed_cards = 0
        for g in groups:
            gid = str(g.get("id"))
            if processed_cards >= card_cap:
                break
            try:
                cards, skipped_existing = fetch_safe(
                    gid, gpages,
                    max(1, min(card_cap, card_cap - processed_cards)),
                    skip_ids_for(gid))
            except Exception as e:
                log.warning("拉取群 %s 失败: %s", gid, e)
                per_group.append({"id": gid, "name": g.get("name") or gid,
                                  "error": str(e)[:120]})
                errors += 1
                continue
            r = _ingest_cards(app, "group", gid, cards, skipped_existing,
                              db, media_root, vision, ob=ob)
            processed_cards += len(cards)
            total += r["total"]; pending += r["pending"]; rejected += r["rejected"]
            skipped += r["skipped"]; errors += r["errors"]
            per_group.append({"id": gid, "name": g.get("name") or gid, **r})
            _t.sleep(_r.uniform(0.8, 1.4))
        return {"ok": True, "mode": "every", "profile": prof, "groups": per_group,
                "total": total, "pending": pending, "rejected": rejected,
                "skipped": skipped, "errors": errors, "offset": 0,
                "next_offset": 0, "more": processed_cards >= card_cap}

    # ---------- 所有允许群 ----------
    if source in ("allowed", "all"):
        uin = str(body.get("uin") or p["source_uin"])
        groups = _allowed_fetch_groups(app, uin)[:8]
        if not groups:
            return {"ok": False, "error": f"账号 {uin} 没有允许的群（或群列表未缓存）"}
        # 多群模式限制单群页数，避免一次请求过重
        gpages = max(1, min(pages, 3))
        total = pending = rejected = skipped = errors = 0
        per_group = []
        processed_cards = 0
        for g in groups:
            gid = str(g.get("id"))
            if processed_cards >= card_cap:
                break
            try:
                cards, skipped_existing = fetch_safe(
                    gid, gpages,
                    max(1, min(card_cap, card_cap - processed_cards)),
                    skip_ids_for(gid))
            except Exception as e:
                log.warning("拉取群 %s 失败: %s", gid, e)
                per_group.append({"id": gid, "name": g.get("name") or gid,
                                  "error": str(e)[:120]})
                errors += 1
                continue
            r = _ingest_cards(app, "allowed", gid, cards, skipped_existing,
                              db, media_root, vision, ob=ob)
            processed_cards += len(cards)
            total += r["total"]; pending += r["pending"]; rejected += r["rejected"]
            skipped += r["skipped"]; errors += r["errors"]
            per_group.append({"id": gid, "name": g.get("name") or gid, **r})
            _t.sleep(_r.uniform(0.8, 1.4))
        return {"ok": True, "mode": "allowed", "profile": prof, "groups": per_group,
                "total": total, "pending": pending, "rejected": rejected,
                "skipped": skipped, "errors": errors, "offset": 0,
                "next_offset": 0, "more": processed_cards >= card_cap}

    # ---------- 单个群 ----------
    if source.startswith("gid:"):
        gid = source[4:].strip()
        source_kind = "group"
    else:
        gid = p["relay_group"] if source == "relay" else p["source_group"]
        source_kind = source
    try:
        cards, skipped_existing = fetch_safe(gid, pages, card_cap,
                                             skip_ids_for(gid))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    r = _ingest_cards(app, source_kind, gid, cards, skipped_existing, db, media_root,
                      vision, ob=ob)
    more = len(cards) >= card_cap
    return {"ok": True, "mode": "single", "profile": prof, **r,
            "offset": offset, "next_offset": offset + len(cards), "more": more}


def _stage_batch(app, ids, body: dict | None = None) -> dict:
    """一次性用署名号把多条记录的节点准备好（只切一次号），之后逐条投递就不用再切回署名号。"""
    db = _db(app)
    p = _paths(app)
    mcfg = app.cfg.get("merged") or {}
    attr = str(mcfg.get("attribution_uin") or "")
    send = str(p["send_uin"])
    attr_nick = p["attribution_nick"] or attr
    if not attr or attr == send:
        return {"ok": False, "error": "没有配置独立的署名号（merged.attribution_uin）"}
    import time as _t
    tm = {"start": _t.time()}
    st = napcat.status(app.cfg)
    if not (st.get("online") and str(st.get("uin")) == attr):
        sw = napcat.switch(app.cfg, attr)
        if not sw.get("ok"):
            return {"ok": False, "error": f"切换到署名号 {attr} 失败：{sw.get('error') or '超时'}"}
    tm["switch_attr"] = round(_t.time() - tm["start"], 2)
    ob = napcat.client(app.cfg, timeout=120)
    stage_to = send
    out = []
    for rid in ids:
        try:
            r = ms.get_record(db, int(rid))
        except Exception:
            r = None
        if not r:
            out.append({"id": rid, "ok": False, "error": "not found"})
            continue
        if r["status"] == "sent":
            out.append({"id": rid, "ok": False, "error": "已投递"})
            continue
        ttype, tid = _target(app, r, body)
        if ttype == "self":
            tid = send
        traffic = ms.effective_traffic(db, ttype, tid)
        if r.get("header_text") not in (None, ""):
            traffic = {**traffic, "header_text": r["header_text"]}
        if r.get("footer_text") not in (None, ""):
            traffic = {**traffic, "footer_text": r["footer_text"]}
        if r.get("links"):
            traffic = {**traffic, "links": r["links"]}
        if r.get("card"):
            traffic = {**traffic, "card": r["card"]}
        clean_nodes, skipped = core.strip_missing_media(r.get("nodes") or [])
        nodes = core.build_nodes(clean_nodes, int(attr), traffic,
                                 header_text=traffic.get("header_text") or "",
                                 footer_text=traffic.get("footer_text"),
                                 attribution=(attr, attr_nick))
        if not any(any(x.get("type") == "image" for x in n["data"].get("content") or [])
                   for n in nodes):
            out.append({"id": rid, "ok": False, "error": "没有有效图片"})
            continue
        try:
            info = core.stage_nodes(ob, nodes, stage_to)
        except Exception as e:
            out.append({"id": rid, "ok": False, "error": f"准备失败: {e}"})
            continue
        tsig = _traffic_sig(attr, attr_nick, traffic)
        ms.update_record(db, int(rid), stage_t0=info["t0"], stage_count=info["count"],
                         stage_attr=attr, stage_attr_nick=attr_nick, stage_sig=tsig)
        out.append({"id": rid, "ok": True, "staged": info["count"],
                    "skipped_media": skipped})
    tm["stage_all"] = round(_t.time() - tm["start"], 2)
    # 准备完顺手切回投递号：这样接下来逐条投递不用再等一次重启
    if any(x.get("ok") for x in out):
        for _ in (1, 2):
            st2 = napcat.status(app.cfg)
            if st2.get("online") and str(st2.get("uin")) == send:
                break
            sw2 = napcat.switch(app.cfg, send)
            if sw2.get("ok"):
                break
    tm["total"] = round(_t.time() - tm["start"], 2)
    return {"ok": True, "results": out, "timings": tm}


def _send_one(app, rid: int, body: dict | None = None) -> dict:
    if napcat.op_busy():
        return {"ok": False, "error": "便携 QQ 正被其它任务（如 MOD 群发）占用，请稍后再投递"}
    db = _db(app)
    r = ms.get_record(db, rid)
    if not r:
        return {"ok": False, "error": "not found"}
    body = body or {}
    if r["status"] == "sent" and not body.get("resend"):
        return {"ok": False, "error": "该条已投递（需要重发请带 resend）"}
    p = _paths(app)
    send_uin = str(body.get("send_uin") or p["send_uin"])
    source = "resend" if body.get("resend") else (
        "auto" if body.get("_from_sched") else "manual")
    attribution_uin = p["attribution_uin"]
    mcfg = app.cfg.get("merged") or {}
    staged_mode = bool(mcfg.get("staged_delivery", True))
    attr_uin = attribution_uin or send_uin
    attr_nick = p["attribution_nick"] or attr_uin
    ttype, tid = _target(app, r, body)
    if ttype == "self":
        tid = send_uin
    try:
        db.set_setting("merged_last_activity", str(int(__import__("time").time())))
    except Exception:
        pass
    traffic = ms.effective_traffic(db, ttype, tid)
    if r.get("header_text") not in (None, ""):
        traffic = {**traffic, "header_text": r["header_text"]}
    if r.get("footer_text") not in (None, ""):
        traffic = {**traffic, "footer_text": r["footer_text"]}
    if r.get("links"):
        traffic = {**traffic, "links": r["links"]}
    if r.get("card"):
        traffic = {**traffic, "card": r["card"]}
    traffic_sig = _traffic_sig(attr_uin, attr_nick, traffic)

    def _fail(msg):
        ms.update_record(db, rid, status="failed", error=msg, target_type=ttype, target_id=tid)
        return {"ok": False, "error": msg}

    # ---------- 两段式：署名号准备 → 投递号原生转发（电脑端可读） ----------
    if staged_mode and attr_uin != send_uin:
        import time as _t
        tm = {"start": _t.time()}
        def _mark(k):
            tm[k] = round(_t.time() - tm["start"], 2)
        st = napcat.status(app.cfg)
        _mark("status")
        t0, cnt = int(r.get("stage_t0") or 0), int(r.get("stage_count") or 0)
        stage_ok, _stage_why = _stage_fresh(r, attr_uin, attr_nick, traffic, now=_t.time())
        # 暂存节点必须由当前署名号发出且足够新；发送后会清空 stage，禁止复用旧节点
        need_stage = bool(body.get("resend")) or not stage_ok
        if need_stage:
            if not (st.get("online") and str(st.get("uin")) == attr_uin):
                sw = napcat.switch(app.cfg, str(attr_uin))
                if not sw.get("ok"):
                    return _fail(f"切换到署名号 {attr_uin} 失败：{sw.get('error') or '超时'}")
            clean_nodes, skipped = core.strip_missing_media(r.get("nodes") or [])
            if skipped:
                log.warning("记录 #%s 投递时剔除 %s 个缺失媒体", rid, skipped)
            nodes0 = core.build_nodes(clean_nodes, int(attr_uin), traffic,
                                      header_text=traffic.get("header_text") or "",
                                      footer_text=traffic.get("footer_text"),
                                      attribution=(str(attr_uin), attr_nick))
            if not any(any(s.get("type") == "image" for s in n["data"].get("content") or [])
                       for n in nodes0):
                return _fail("没有有效图片，拒绝发送")
            stage_to = send_uin
            ob0 = napcat.client(app.cfg, timeout=60)
            try:
                info = core.stage_nodes(ob0, nodes0, stage_to)
            except Exception as e:
                # 切号瞬间 NapCat 偶发 Remote end closed：确认署名号在线后重试一次
                log.warning("准备失败，重连重试一次（署名号 %s）：%s", attr_uin, e)
                try:
                    st2 = napcat.status(app.cfg)
                    if not (st2.get("online") and str(st2.get("uin")) == attr_uin):
                        sw2 = napcat.switch(app.cfg, str(attr_uin))
                        if not sw2.get("ok"):
                            return _fail(f"准备失败（署名号 {attr_uin}）：{e}")
                    ob0 = napcat.client(app.cfg, timeout=60)
                    info = core.stage_nodes(ob0, nodes0, stage_to)
                except Exception as e2:
                    return _fail(f"准备失败（署名号 {attr_uin}）：{e2}")
            t0, cnt = info["t0"], info["count"]
            ms.update_record(db, rid, stage_t0=t0, stage_count=cnt,
                             stage_attr=str(attr_uin), stage_attr_nick=str(attr_nick),
                             stage_sig=traffic_sig)
            _mark("stage")
            st = napcat.status(app.cfg)
        if not (st.get("online") and str(st.get("uin")) == send_uin):
            sw = napcat.switch(app.cfg, str(send_uin))
            if not sw.get("ok"):
                return _fail(f"切换到投递号 {send_uin} 失败：{sw.get('error') or '超时'}")
        _mark("switch_send")
        ob = napcat.client(app.cfg, timeout=60)
        ids = []
        # 刚切完号，AIO 历史可能还没同步到刚发的节点：轮询等一会儿
        import time as _tw
        for _try in range(10):
            ids = core.find_staged_ids(ob, str(attr_uin), t0, cnt)
            if ids:
                break
            _tw.sleep(3)
        _mark("find_ids")
        if not ids:
            return _fail(f"没找到 {attr_uin} 已准备的节点，请重新投递（会自动重新准备）")
        pre_max = pre_last = None
        if ttype == "group":
            pre_max = core.group_recent_max_real_seq(ob, tid)
            pre_last = core.group_member_last_sent(ob, tid, send_uin)
        res = core.send_by_ids(ob, ttype, tid, ids, traffic, send_card=False)
        _mark("forward")
        verify_err = ""
        if res.get("ok") and ttype == "group":
            ver = core.verify_group_forward(
                ob, tid, str(res.get("msg_id") or ""), send_uin,
                before_max=pre_max, before_last_sent=pre_last, started_at=tm["start"])
            _mark("verify")
            if not ver.get("ok"):
                verify_err = ("群消息未确认送达（可能是本地回显），请重新投递：" +
                              str(ver.get("error") or "未确认"))
        if res.get("ok") and not verify_err:
            core.send_channel_card(ob, ttype, tid, traffic)
        if not res.get("ok") or verify_err:
            # 只要尝试过转发就作废暂存节点，避免下次复用产生本地回显
            ms.update_record(db, rid, stage_t0=0, stage_count=0, stage_sig="")
        res["timings"] = tm
        try:
            import json as _j, os as _os
            with open(_os.path.join(r"F:\Projects\qq_crawl_and_poster\logs", "merged_timing.log"), "a", encoding="utf-8") as _f:
                _f.write(_j.dumps({"rid": rid, "nodes": len(ids), "target": f"{ttype}:{tid}", **tm}, ensure_ascii=False) + chr(10))
        except Exception:
            pass
        if verify_err:
            return _fail(verify_err)
        if res.get("ok"):
            _ts = ms.now_str()
            _mid = res.get("msg_id") or ""
            ms.update_record(db, rid, status="approved", sent_at=_ts,
                             sent_msg_id=_mid, error=None,
                             target_type=ttype, target_id=tid, sent_by=send_uin,
                             stage_t0=0, stage_count=0, stage_sig="")
            ms.add_delivery(db, rid, ttype, tid, account_uin=send_uin,
                            msg_id=_mid, sent_at=_ts, source=source)
        else:
            return _fail(res.get("error") or "send failed")
        return res

    # ---------- 单号路径（署名号=投递号，或未开启两段式） ----------
    if attribution_uin and send_uin == attribution_uin:
        return {"ok": False,
                "error": f"{send_uin} 是署名专用账号，不能用于投递，请换一个账号"}
    senders = {str(n.get("user_id")) for n in (r.get("nodes") or []) if n.get("user_id")}
    if send_uin in senders:
        return _fail(f"记录中包含 {send_uin} 自己发送的消息，请换一个账号投递")
    if ttype == "group":
        _db2 = app.db()
        try:
            try:
                _disabled = set(json.loads(
                    _db2.get_setting(f"disabled_groups_{send_uin}", "") or "[]"))
            except Exception:
                _disabled = set()
        finally:
            _db2.close()
        if str(tid) in _disabled:
            return {"ok": False, "error": f"该群已对 {send_uin} 禁用投递"}
    st = napcat.status(app.cfg)
    if not (st.get("online") and str(st.get("uin")) == send_uin):
        return {"ok": False,
                "error": f"当前登录 {st.get('uin') or '无'}，请先切换到 {send_uin} 再投递"}
    ob = napcat.client(app.cfg, timeout=60)
    stage_group = str(mcfg.get("stage_group") or mcfg.get("relay_group") or "")
    attribution = (str(attribution_uin), attr_nick) if attribution_uin else None
    res = core.send_record(ob, r, int(send_uin), ttype, tid, traffic,
                           header_text=traffic.get("header_text") or "",
                           footer_text=traffic.get("footer_text"),
                           stage_group=stage_group, attribution=attribution)
    if res.get("ok"):
        _ts = ms.now_str()
        _mid = res.get("msg_id") or ""
        ms.update_record(db, rid, status="approved", sent_at=_ts,
                         sent_msg_id=_mid, error=None,
                         target_type=ttype, target_id=tid, sent_by=send_uin)
        ms.add_delivery(db, rid, ttype, tid, account_uin=send_uin,
                        msg_id=_mid, sent_at=_ts, source=source)
    else:
        return _fail(res.get("error") or "send failed")
    return res


def _rescreen(app) -> dict:
    db = _db(app)
    rows = ms.list_records(db, None, None, 500)
    rejected = restored = 0
    for r in rows:
        reason = core.filter_reason(r.get("nodes") or [], str(_media_root(app) / "merged" / r["card_msg_id"]))
        has_video = core.count_videos(r.get("nodes") or []) > 0
        if not reason and not has_video and (app.cfg.get("merged") or {}).get("vision_filter", True):
            paths = [((seg.get("data") or {}).get("local_path"))
                     for n in (r.get("nodes") or []) for seg in (n.get("message") or [])
                     if seg.get("type") == "image"]
            paths = [x for x in paths if x]
            if paths:
                ok_visual, score = merged_vision.record_ok(paths)
                if not ok_visual:
                    reason = f"非二次元/美女图片（keep={score:.2f}）"
        if reason:
            if r["status"] == "pending":
                ms.update_record(db, r["id"], status="rejected", reject_reason=reason)
                rejected += 1
        elif r["status"] == "rejected" and r.get("reject_reason"):
            ms.update_record(db, r["id"], status="pending", reject_reason=None)
            restored += 1
    return {"ok": True, "rejected": rejected, "restored": restored}


def route_post(handler, app, path: str, body: dict) -> bool:
    db = _db(app)
    if path == "/api/merged/rescreen":
        handler._send(200, _rescreen(app))
        return True
    if path == "/api/merged/fetch":
        handler._send(200, _do_fetch(app, body))
        return True
    if path.startswith("/api/merged/records/"):
        tail = path[len("/api/merged/records/"):]
        parts = tail.split("/")
        if len(parts) == 2 and parts[0].isdigit():
            rid, action = int(parts[0]), parts[1]
            if action == "review":
                act = body.get("action")
                if act == "approve":
                    ms.update_record(db, rid, status="approved", reviewed_at=ms.now_str(),
                                     reject_reason=None)
                    try:
                        sched.assign_record(app, rid)   # 分给队列最短的排期账号
                    except Exception:
                        pass
                    handler._send(200, {"ok": True})
                elif act == "reject":
                    ms.update_record(db, rid, status="rejected", reviewed_at=ms.now_str())
                    handler._send(200, {"ok": True})
                else:
                    handler._err(400, "bad action")
                return True
            if action == "send":
                handler._send(200, _send_one(app, rid, body))
                return True
            if action == "refetch":
                handler._send(200, _do_refetch(app, rid))
                return True
    if path == "/api/merged/schedule":
        uin = body.get("uin") or None
        handler._send(200, sched.set_enabled(app, bool(body.get("enabled")), uin))
        return True
    if path == "/api/merged/schedule/self":
        uin = body.get("uin") or None
        handler._send(200, sched.set_self_test(app, bool(body.get("on")), uin,
                                               body.get("to_uin") or None))
        return True
    if path == "/api/merged/schedule/config":
        handler._send(200, sched.set_config(app, body, body.get("uin") or None))
        return True
    if path == "/api/merged/schedule/cursor":
        handler._send(200, sched.move_cursor(app, int(body.get("delta") or 0),
                                             bool(body.get("reset")),
                                             body.get("uin") or None))
        return True
    if path == "/api/merged/schedule/run":
        uin = body.get("uin") or None
        handler._send(200, {"ok": True, "result": sched.run_now(app, uin),
                            "schedule": sched.snapshot(app, uin)})
        return True
    if path == "/api/merged/stage_batch":
        ids = body.get("ids") or []
        handler._send(200, _stage_batch(app, ids, body))
        return True
    if path == "/api/merged/batch/send":
        ids = body.get("ids") or []
        out = []
        for rid in ids:
            try:
                out.append({"id": rid, **_send_one(app, int(rid), body)})
            except Exception as e:
                out.append({"id": rid, "ok": False, "error": str(e)})
        handler._send(200, {"ok": True, "results": out})
        return True
    if path == "/api/merged/traffic":
        ms.save_traffic(db, "global",
                        header_text=body.get("header_text", ""),
                        footer_text=body.get("footer_text", ""),
                        links=body.get("links") or [],
                        card=body.get("card") or {},
                        send_card=body.get("send_card", True))
        handler._send(200, {"ok": True})
        return True
    if path == "/api/merged/traffic/presets":
        try:
            pid = ms.save_preset(
                db, body.get("name", ""),
                {
                    "header_text": body.get("header_text", ""),
                    "footer_text": body.get("footer_text", ""),
                    "links": body.get("links") or [],
                    "card": body.get("card") or {},
                    "send_card": body.get("send_card", True),
                },
                preset_id=int(body["id"]) if body.get("id") not in (None, "") else None)
        except (ValueError, TypeError) as e:
            handler._err(400, str(e))
            return True
        presets = ms.list_presets(db)
        saved = next((p for p in presets if int(p["id"]) == pid), None)
        handler._send(200, {"ok": True, "id": pid, "preset": saved,
                            "presets": presets})
        return True
    if path.startswith("/api/merged/traffic/presets/"):
        tail = path[len("/api/merged/traffic/presets/"):].strip("/")
        parts = tail.split("/")
        if len(parts) == 2 and parts[0].isdigit() and parts[1] == "delete":
            deleted = ms.delete_preset(db, int(parts[0]))
            if not deleted:
                handler._err(404, "预设不存在")
                return True
            handler._send(200, {"ok": True, "presets": ms.list_presets(db)})
            return True
    if path == "/api/merged/traffic/target":
        ttype = body.get("target_type", "group")
        tid = str(body.get("target_id", ""))
        if ttype == "self":
            tid = _paths(app)["send_uin"]
        ms.save_traffic(db, "target", ttype,
                        tid,
                        header_text=body.get("header_text", ""),
                        footer_text=body.get("footer_text", ""),
                        links=body.get("links") or [],
                        card=body.get("card") or {},
                        send_card=body.get("send_card", True))
        handler._send(200, {"ok": True})
        return True
    if path == "/api/merged/targets":
        tid = ms.add_target(db, body.get("name") or "目标", body.get("target_type") or "group",
                            str(body.get("target_id") or ""))
        handler._send(200, {"ok": True, "id": tid})
        return True
    if path.startswith("/api/merged/targets/"):
        tail = path[len("/api/merged/targets/"):]
        if tail.isdigit():
            ms.delete_target(db, int(tail))
            handler._send(200, {"ok": True})
            return True
    if path == "/api/accounts/groups/permission":
        uin = str(body.get("uin") or "").strip()
        gid = str(body.get("group_id") or "").strip()
        bulk = bool(body.get("all"))
        if not uin:
            handler._send(400, {"ok": False, "error": "缺少 uin"})
            return True
        if not gid and not bulk:
            handler._send(400, {"ok": False, "error": "缺少 group_id（或传 all=true 批量）"})
            return True
        enabled = bool(body.get("enabled"))
        _db3 = app.db()
        try:
            if bulk:
                try:
                    groups = json.loads(_db3.get_setting(f"groups_{uin}", "") or "[]")
                except Exception:
                    groups = []
                ids = [str(g.get("id")) for g in groups if g.get("id")]
                dis = set() if enabled else set(ids)
            else:
                try:
                    dis = set(json.loads(_db3.get_setting(f"disabled_groups_{uin}", "") or "[]"))
                except Exception:
                    dis = set()
                if enabled:
                    dis.discard(gid)
                else:
                    dis.add(gid)
            _db3.set_setting(f"disabled_groups_{uin}",
                             json.dumps(sorted(dis), ensure_ascii=False))
        finally:
            _db3.close()
        handler._send(200, {"ok": True, "disabled": sorted(dis), "uin": uin,
                            "group_id": gid or None, "all": bulk, "enabled": enabled})
        return True

    if path == "/api/napcat/qr/start":
        uin = str(body.get("uin") or _paths(app)["send_uin"])
        handler._send(200, napcat.qr_launch(app.cfg, uin))
        return True
    if path == "/api/napcat/qr/refresh":
        uin = str(body.get("uin") or _paths(app)["send_uin"])
        r = napcat.qr_refresh(app.cfg)
        st = napcat.qr_status(app.cfg, uin)
        handler._send(200, {**st, "refresh": r})
        return True
    if path == "/api/napcat/start":
        # 已在线的同一个号直接返回，避免无谓地杀掉重启
        handler._send(200, napcat.switch(app.cfg, str(body.get("uin") or _paths(app)["send_uin"])))
        return True
    if path == "/api/napcat/stop":
        handler._send(200, {"ok": True, **napcat.stop(app.cfg)})
        return True
    if path == "/api/napcat/switch":
        handler._send(200, napcat.switch(app.cfg, str(body.get("uin") or "")))
        return True
    return False
