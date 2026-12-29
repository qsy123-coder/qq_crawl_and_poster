# -*- coding: utf-8 -*-
"""发布目标（主频道 + 创建频道接入的附加目标）与帖子目标快照/结果。

- 主频道：始终来自 config.yaml 的 target；
- 附加目标：表 publish_targets（创建 QQ 频道成功后自动登记，可在弹窗里启停）；
- 帖子目标快照与结果：表 post_target_results（排期时写入 pending，发布时逐目标更新）。
"""
from __future__ import annotations

from datetime import datetime

FMT = "%Y-%m-%d %H:%M:%S"


def now_str() -> str:
    return datetime.now().strftime(FMT)


MAIN_NAME = "Cosplay美少女鉴赏频道"


def main_target(cfg: dict, db=None) -> dict:
    t = dict((cfg or {}).get("target") or {})
    gn = str(t.get("guild_number") or "").strip()
    name = MAIN_NAME
    enabled = True
    if db is not None and gn:
        try:
            r = db.conn.execute(
                "SELECT name, enabled FROM publish_targets WHERE guild_number=?",
                (gn,)).fetchone()
            if r:
                if r["name"]:
                    name = str(r["name"])
                enabled = bool(int(r["enabled"] or 0))
        except Exception:
            pass
    return {
        "guild_number": gn,
        "guild_id": str(t.get("guild_id") or "").strip(),
        "name": name,
        "share_url": str(t.get("share_url") or "").strip(),
        "section": str(t.get("section") or ""),
        "max_images_per_post": int(t.get("max_images_per_post") or 9),
        "attach_video": bool(t.get("attach_video", True)),
        "is_main": True,
        "enabled": enabled,
    }


def all_extra_targets(db, cfg: dict | None = None) -> list[dict]:
    main_gn = str(((cfg or {}).get("target") or {}).get("guild_number") or "").strip()
    try:
        rows = db.conn.execute(
            "SELECT * FROM publish_targets ORDER BY id ASC").fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        d = dict(r)
        if main_gn and str(d.get("guild_number") or "") == main_gn:
            continue
        d["enabled"] = bool(int(d.get("enabled") or 0))
        d["is_main"] = False
        out.append(d)
    return out


def extra_targets(db, enabled_only: bool = True, cfg: dict | None = None) -> list[dict]:
    rows = all_extra_targets(db, cfg=cfg)
    if enabled_only:
        rows = [r for r in rows if r.get("enabled")]
    return rows


def all_targets(cfg: dict, db) -> list[dict]:
    """全部发布频道（主频道 + 已创建频道），一视同仁、不分主次。"""
    out: list[dict] = []
    m = main_target(cfg, db)
    if m["guild_number"]:
        out.append(m)
    out += all_extra_targets(db, cfg=cfg)
    return out


def enabled_targets(cfg: dict, db) -> list[dict]:
    return [t for t in all_targets(cfg, db) if t.get("enabled", True)]


def active_target_count(cfg: dict, db) -> int:
    try:
        return max(1, len(enabled_targets(cfg, db)))
    except Exception:
        return 1


def row_target_enabled(db, row: dict) -> bool:
    """该目标当前是否启用（publish_targets 有记录看记录；没记录时主频道默认启用）。"""
    gn = str(row.get("guild_number") or "").strip()
    try:
        r = db.conn.execute(
            "SELECT enabled FROM publish_targets WHERE guild_number=?", (gn,)).fetchone()
        if r is not None:
            return bool(int(r["enabled"] or 0))
    except Exception:
        pass
    return bool(int(row.get("is_main") or 0))


def upsert_created_target(db, guild_number: str, guild_id: str = "", name: str = "",
                          share_url: str = "", owner_uin: str = "",
                          enabled: bool = True) -> dict:
    """创建频道成功后登记为附加发布目标（幂等：同频道号更新字段并启用）。"""
    gn = str(guild_number or "").strip()
    if not gn:
        raise ValueError("缺少频道号")
    now = now_str()
    url = str(share_url or "").strip() or f"https://pd.qq.com/g/{gn}"
    row = db.conn.execute(
        "SELECT id FROM publish_targets WHERE guild_number=?", (gn,)).fetchone()
    if row:
        db.conn.execute(
            "UPDATE publish_targets SET guild_id=COALESCE(NULLIF(?,''),guild_id), "
            "name=COALESCE(NULLIF(?,''),name), share_url=?, "
            "owner_uin=COALESCE(NULLIF(?,''),owner_uin), enabled=?, updated_at=? "
            "WHERE guild_number=?",
            (str(guild_id or ""), str(name or ""), url, str(owner_uin or ""),
             1 if enabled else 0, now, gn))
    else:
        db.conn.execute(
            "INSERT INTO publish_targets(guild_number,guild_id,name,share_url,"
            "owner_uin,section,enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (gn, str(guild_id or ""), str(name or gn), url, str(owner_uin or ""),
             "", 1 if enabled else 0, now, now))
    db.conn.commit()
    r = db.conn.execute(
        "SELECT * FROM publish_targets WHERE guild_number=?", (gn,)).fetchone()
    d = dict(r) if r else {}
    if d:
        d["enabled"] = bool(int(d.get("enabled") or 0))
    return d


def set_created_target_enabled(db, guild_number: str, enabled: bool,
                               cfg: dict | None = None) -> dict | None:
    gn = str(guild_number or "").strip()
    now = now_str()
    if cfg is not None and gn:
        m = (cfg or {}).get("target") or {}
        if gn == str(m.get("guild_number") or "").strip():
            db.conn.execute(
                "INSERT OR IGNORE INTO publish_targets(guild_number,guild_id,name,"
                "share_url,owner_uin,section,enabled,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,1,?,?)",
                (gn, str(m.get("guild_id") or ""), MAIN_NAME,
                 str(m.get("share_url") or f"https://pd.qq.com/g/{gn}"), "", "", now, now))
    db.conn.execute(
        "UPDATE publish_targets SET enabled=?, updated_at=? WHERE guild_number=?",
        (1 if enabled else 0, now, gn))
    if not enabled:
        # 停用后：已排期但尚未发出的该频道目标行标 skipped，后续不再要求它完成
        db.conn.execute(
            "UPDATE post_target_results SET status='skipped', updated_at=? "
            "WHERE guild_number=? AND status='pending'", (now, gn))
        if cfg is not None and not enabled_targets(cfg, db):
            db.conn.execute(
                "UPDATE publish_targets SET enabled=1, updated_at=? WHERE guild_number=?",
                (now, gn))
            db.conn.commit()
            raise ValueError("至少保留一个启用中的发布频道")
    else:
        # 重新启用后：已排期未发的帖子把之前跳过的该频道恢复为待发
        db.conn.execute(
            "UPDATE post_target_results SET status='pending', updated_at=? "
            "WHERE guild_number=? AND status='skipped' AND post_id IN "
            "(SELECT id FROM posts WHERE status='scheduled')", (now, gn))
    db.conn.commit()
    r = db.conn.execute(
        "SELECT * FROM publish_targets WHERE guild_number=?", (gn,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["enabled"] = bool(int(d.get("enabled") or 0))
    return d


def get_post_target_rows(db, post_id: int) -> list[dict]:
    try:
        rows = db.conn.execute(
            "SELECT * FROM post_target_results WHERE post_id=? "
            "ORDER BY is_main DESC, rowid ASC", (int(post_id),)).fetchall()
    except Exception:
        return []
    return [dict(r) for r in rows]


def has_post_targets(db, post_id: int) -> bool:
    try:
        return db.conn.execute(
            "SELECT 1 FROM post_target_results WHERE post_id=? LIMIT 1",
            (int(post_id),)).fetchone() is not None
    except Exception:
        return False


def snapshot_post_targets(db, post_id: int, targets: list[dict]) -> list[dict]:
    """按当前启用目标给帖子写排期快照（保留已发布的旧行，清掉未完成的）。"""
    pid = int(post_id)
    now = now_str()
    db.conn.execute(
        "DELETE FROM post_target_results WHERE post_id=? AND status<>'published'", (pid,))
    for t in targets or []:
        gn = str(t.get("guild_number") or "").strip()
        if not gn:
            continue
        db.conn.execute(
            "INSERT OR IGNORE INTO post_target_results(post_id,guild_number,guild_id,"
            "name,is_main,status,updated_at) VALUES(?,?,?,?,?,'pending',?)",
            (pid, gn, str(t.get("guild_id") or ""), str(t.get("name") or gn),
             1 if t.get("is_main") else 0, now))
    db.conn.commit()
    return get_post_target_rows(db, pid)


def clear_post_targets(db, post_id: int) -> None:
    db.conn.execute("DELETE FROM post_target_results WHERE post_id=?", (int(post_id),))
    db.conn.commit()


def ensure_targets_for_publish(cfg: dict, db, post_id: int) -> list[dict]:
    """发布时取目标列表：补齐当前所有启用频道（每个频道都要发，不分主次）。

    历史排期帖没有快照、或排期后才新建/启用频道的，发布时补上缺失的启用频道。
    """
    rows = get_post_target_rows(db, post_id)
    tgs = enabled_targets(cfg, db)
    if not rows:
        if not tgs:
            return []
        return snapshot_post_targets(db, post_id, tgs)
    have = {str(r.get("guild_number") or "") for r in rows}
    add = [t for t in tgs if str(t.get("guild_number") or "") not in have]
    if add:
        now = now_str()
        for t in add:
            gn = str(t.get("guild_number") or "").strip()
            if not gn:
                continue
            db.conn.execute(
                "INSERT OR IGNORE INTO post_target_results(post_id,guild_number,guild_id,"
                "name,is_main,status,updated_at) VALUES(?,?,?,?,?,'pending',?)",
                (int(post_id), gn, str(t.get("guild_id") or ""),
                 str(t.get("name") or gn), 1 if t.get("is_main") else 0, now))
        db.conn.commit()
        rows = get_post_target_rows(db, post_id)
    return rows


def resolve_target_cfg(cfg: dict, db, row: dict) -> dict:
    """把 post_target_results 行还原成发布器需要的目标配置。"""
    gn = str(row.get("guild_number") or "").strip()
    base = dict((cfg or {}).get("target") or {})
    if int(row.get("is_main") or 0):
        t = main_target(cfg)
        t["name"] = str(row.get("name") or t.get("name") or "主频道")
        return t
    r = db.conn.execute(
        "SELECT * FROM publish_targets WHERE guild_number=?", (gn,)).fetchone()
    d = dict(r) if r else {}
    return {
        "guild_number": gn,
        "guild_id": str(row.get("guild_id") or d.get("guild_id") or ""),
        "name": str(row.get("name") or d.get("name") or gn),
        "share_url": str(d.get("share_url") or f"https://pd.qq.com/g/{gn}"),
        "section": str(d.get("section") or ""),
        "max_images_per_post": int(base.get("max_images_per_post") or 9),
        "attach_video": bool(base.get("attach_video", True)),
        "is_main": False,
        "enabled": bool(int(d.get("enabled") or 0)) if d else False,
    }


_TARGET_FIELDS = {
    "status", "account_uin", "target_feed_id", "target_poster_id",
    "feed_create_time", "feed_poster_id", "feed_guild_id", "feed_channel_id",
    "attempts", "last_error", "published_at", "updated_at",
}


def update_post_target(db, post_id: int, guild_number: str, **fields) -> None:
    sets = {k: v for k, v in fields.items() if k in _TARGET_FIELDS}
    if not sets:
        return
    sets.setdefault("updated_at", now_str())
    cols = ", ".join(f"{k}=?" for k in sets)
    db.conn.execute(
        f"UPDATE post_target_results SET {cols} WHERE post_id=? AND guild_number=?",
        (*sets.values(), int(post_id), str(guild_number)))
    db.conn.commit()


def target_rows_state(db, post_id: int) -> list[dict]:
    """给帖子详情/排错用的目标状态列表。"""
    out = []
    for r in get_post_target_rows(db, post_id):
        out.append({
            "guild_number": r.get("guild_number"),
            "guild_id": r.get("guild_id"),
            "name": r.get("name") or r.get("guild_number"),
            "is_main": bool(int(r.get("is_main") or 0)),
            "status": r.get("status"),
            "account_uin": r.get("account_uin") or "",
            "target_feed_id": r.get("target_feed_id") or "",
            "attempts": int(r.get("attempts") or 0),
            "last_error": r.get("last_error") or "",
            "published_at": r.get("published_at") or "",
        })
    return out
