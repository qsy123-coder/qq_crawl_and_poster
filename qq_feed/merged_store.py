# -*- coding: utf-8 -*-
"""合并记录 / 引流模板 / 投递目标的 SQLite 存取。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS merged_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_kind TEXT,
  source_group TEXT,
  card_msg_id TEXT,
  source_ref TEXT,
  title TEXT,
  sender TEXT,
  card_time INTEGER DEFAULT 0,
  nodes_json TEXT,
  images_json TEXT,
  status TEXT DEFAULT 'pending',
  reject_reason TEXT,
  header_text TEXT,
  footer_text TEXT,
  links_json TEXT,
  card_json TEXT,
  target_type TEXT DEFAULT 'self',
  target_id TEXT,
  fetched_at TEXT,
  reviewed_at TEXT,
  sent_at TEXT,
  sent_msg_id TEXT,
  sent_by TEXT,
  error TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_merged_card ON merged_records(source_group, card_msg_id);
CREATE INDEX IF NOT EXISTS idx_merged_status ON merged_records(status);

CREATE TABLE IF NOT EXISTS traffic_templates(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT,
  target_type TEXT,
  target_id TEXT,
  header_text TEXT,
  footer_text TEXT,
  links_json TEXT,
  card_json TEXT,
  send_card INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 1,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_traffic_scope ON traffic_templates(scope, target_type, target_id);

CREATE TABLE IF NOT EXISTS traffic_presets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  header_text TEXT,
  footer_text TEXT,
  links_json TEXT,
  card_json TEXT,
  send_card INTEGER DEFAULT 1,
  created_at TEXT,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_traffic_preset_name ON traffic_presets(name);

CREATE TABLE IF NOT EXISTS merged_deliveries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  record_id INTEGER NOT NULL,
  target_type TEXT NOT NULL DEFAULT 'group',
  target_id TEXT NOT NULL,
  account_uin TEXT,
  sent_by TEXT,
  msg_id TEXT,
  sent_at TEXT NOT NULL,
  source TEXT DEFAULT 'auto'
);
CREATE INDEX IF NOT EXISTS idx_mdel_record ON merged_deliveries(record_id, target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_mdel_target ON merged_deliveries(target_type, target_id, record_id);
CREATE INDEX IF NOT EXISTS idx_mdel_time ON merged_deliveries(record_id, sent_at);

CREATE TABLE IF NOT EXISTS delivery_targets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT,
  target_type TEXT,
  target_id TEXT,
  enabled INTEGER DEFAULT 1,
  sort INTEGER DEFAULT 0
);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(db_path: str | Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(merged_records)")}
        if "sent_by" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN sent_by TEXT")
        if "stage_t0" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN stage_t0 INTEGER DEFAULT 0")
        if "stage_count" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN stage_count INTEGER DEFAULT 0")
        if "account_uin" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN account_uin TEXT")
        if "stage_attr" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN stage_attr TEXT")
        if "stage_attr_nick" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN stage_attr_nick TEXT")
        if "stage_sig" not in cols:
            conn.execute("ALTER TABLE merged_records ADD COLUMN stage_sig TEXT")
        conn.commit()
        _backfill_deliveries(conn)
    finally:
        conn.close()


def _backfill_deliveries(conn) -> int:
    """把旧 merged_records.status='sent' 的最近投递回填到投递历史表（幂等）。

    回填后这些记录改回 approved 重新进入可投递池；由于已有历史，排期优先级
    自动排在「从没发过任何群」的记录之后。
    """
    conn.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")
    try:
        done = conn.execute(
            "SELECT v FROM settings WHERE k='merged_deliveries_backfill_v1'").fetchone()
    except sqlite3.OperationalError:
        done = None
    if done and str(done[0]) == "1":
        return 0
    rows = conn.execute(
        "SELECT * FROM merged_records WHERE status='sent' OR "
        "(target_id IS NOT NULL AND target_id<>'' AND sent_at IS NOT NULL AND sent_at<>'')"
    ).fetchall()
    n = 0
    for r in rows:
        d = dict(r)
        ttype = str(d.get("target_type") or "group")
        tid = str(d.get("target_id") or "").strip()
        if not tid or (tid == "self" and ttype != "self"):
            continue
        if ttype == "self" and tid == "self":
            tid = str(d.get("account_uin") or d.get("sent_by") or "self")
        sent_at = d.get("sent_at") or d.get("fetched_at") or now_str()
        acct = str(d.get("sent_by") or d.get("account_uin") or "")
        msg = str(d.get("sent_msg_id") or "")
        dup = conn.execute(
            "SELECT 1 FROM merged_deliveries WHERE record_id=? AND target_type=? "
            "AND target_id=? AND sent_at=? AND msg_id=?",
            (d["id"], ttype, tid, sent_at, msg)).fetchone()
        if dup:
            continue
        conn.execute(
            "INSERT INTO merged_deliveries(record_id,target_type,target_id,"
            "account_uin,sent_by,msg_id,sent_at,source) VALUES(?,?,?,?,?,?,?,?)",
            (d["id"], ttype, tid, acct, acct, msg, sent_at, "backfill"))
        n += 1
    conn.execute("UPDATE merged_records SET status='approved' WHERE status='sent'")
    conn.execute(
        "INSERT INTO settings(k,v) VALUES('merged_deliveries_backfill_v1','1') "
        "ON CONFLICT(k) DO UPDATE SET v='1'")
    conn.commit()
    return n


# ---------------- deliveries ----------------

def add_delivery(db_path, record_id: int, target_type: str, target_id: str,
                 account_uin: str = "", msg_id: str = "", sent_at: str | None = None,
                 source: str = "auto") -> int:
    """记录一次成功投递（append-only）。"""
    conn = connect(db_path)
    try:
        sent_at = sent_at or now_str()
        acct = str(account_uin or "")
        cur = conn.execute(
            "INSERT INTO merged_deliveries(record_id,target_type,target_id,"
            "account_uin,sent_by,msg_id,sent_at,source) VALUES(?,?,?,?,?,?,?,?)",
            (int(record_id), str(target_type or "group"), str(target_id or ""),
             acct, acct, str(msg_id or ""), sent_at, str(source or "auto")))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def list_deliveries(db_path, record_id: int) -> list[dict]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM merged_deliveries WHERE record_id=? "
            "ORDER BY sent_at DESC, id DESC", (int(record_id),)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delivery_summary(db_path, record_id: int) -> dict:
    """单条记录的投递统计：总次数、去重群数、最近投递时间。"""
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) total, "
            "COUNT(DISTINCT CASE WHEN target_type='group' THEN target_id END) gcnt, "
            "MAX(sent_at) last_at "
            "FROM merged_deliveries WHERE record_id=?", (int(record_id),)).fetchone()
        return {"delivery_count": int(r["total"] or 0),
                "delivery_group_count": int(r["gcnt"] or 0),
                "last_delivery_at": r["last_at"] or ""}
    finally:
        conn.close()


def delivery_stats_by_target(db_path) -> dict[str, dict]:
    """按群统计：该群收到过的去重记录数 + 最近投递时间。key=target_id。"""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT target_id, COUNT(DISTINCT record_id) delivered_records, "
            "MAX(sent_at) last_delivered_at FROM merged_deliveries "
            "WHERE target_type='group' GROUP BY target_id").fetchall()
        return {str(r["target_id"]): {
            "delivered_records": int(r["delivered_records"] or 0),
            "last_delivered_at": r["last_delivered_at"] or "",
        } for r in rows}
    finally:
        conn.close()


def delivery_counts_for_records(db_path, record_ids: list[int]) -> dict[int, dict]:
    """批量查记录的投递计数（用于列表卡片）。"""
    ids = [int(x) for x in record_ids if x]
    if not ids:
        return {}
    conn = connect(db_path)
    try:
        qs = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT record_id, COUNT(*) total, "
            f"COUNT(DISTINCT CASE WHEN target_type='group' THEN target_id END) gcnt, "
            f"MAX(sent_at) last_at FROM merged_deliveries "
            f"WHERE record_id IN ({qs}) GROUP BY record_id", ids).fetchall()
        return {int(r["record_id"]): {
            "delivery_count": int(r["total"] or 0),
            "delivery_group_count": int(r["gcnt"] or 0),
            "last_delivery_at": r["last_at"] or "",
        } for r in rows}
    finally:
        conn.close()


def today_delivery_count(db_path, uin: str, day: str | None = None) -> int:
    """某账号当天（自然日）成功投递到群里的次数。"""
    day = day or now_str()[:10]
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT COUNT(*) c FROM merged_deliveries WHERE target_type='group' "
            "AND account_uin=? AND sent_at LIKE ?", (str(uin), day + "%")).fetchone()
        return int(r["c"] or 0)
    finally:
        conn.close()


# ---------------- records ----------------

def exists_record(db_path, source_group, card_msg_id) -> bool:
    conn = connect(db_path)
    try:
        return conn.execute(
            "SELECT 1 FROM merged_records WHERE source_group=? AND card_msg_id=?",
            (str(source_group), str(card_msg_id))).fetchone() is not None
    finally:
        conn.close()


def upsert_record(db_path, rec: dict) -> int:
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "SELECT id FROM merged_records WHERE source_group=? AND card_msg_id=?",
            (rec["source_group"], rec["card_msg_id"]))
        row = cur.fetchone()
        fields = dict(
            source_kind=rec.get("source_kind", "group"),
            source_group=rec["source_group"],
            card_msg_id=rec["card_msg_id"],
            source_ref=rec.get("source_ref", ""),
            title=rec.get("title", ""),
            sender=rec.get("sender", ""),
            card_time=int(rec.get("card_time") or 0),
            nodes_json=json.dumps(rec.get("nodes") or [], ensure_ascii=False),
            images_json=json.dumps(rec.get("images") or [], ensure_ascii=False),
            status=rec.get("status", "pending"),
            reject_reason=rec.get("reject_reason"),
            fetched_at=now_str(),
        )
        if row:
            fields.pop("status", None)
            fields.pop("reject_reason", None)
            sets = ",".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE merged_records SET {sets} WHERE id=?",
                         list(fields.values()) + [row["id"]])
            rid = row["id"]
        else:
            keys = ",".join(fields)
            qs = ",".join("?" for _ in fields)
            cur = conn.execute(f"INSERT INTO merged_records({keys}) VALUES({qs})",
                               list(fields.values()))
            rid = cur.lastrowid
        conn.commit()
        return int(rid)
    finally:
        conn.close()


def _row(r) -> dict:
    d = dict(r)
    for k in ("nodes_json", "images_json", "links_json", "card_json"):
        v = d.get(k)
        try:
            d[k.replace("_json", "")] = json.loads(v) if v else None
        except Exception:
            d[k.replace("_json", "")] = None
    return d


# 记录归属：已发的看 sent_by，未发的看 account_uin
_OWNER_SQL = "COALESCE(NULLIF(sent_by,''), NULLIF(account_uin,''))"


def list_records(db_path, status: str | None = None, source_group: str | None = None,
                 limit: int = 100, offset: int = 0, account: str | None = None) -> list[dict]:
    conn = connect(db_path)
    try:
        if status == "sent":
            # 「已投递」是按投递历史虚拟筛选：发过至少一个群的记录
            where, args = [
                "EXISTS (SELECT 1 FROM merged_deliveries d "
                "WHERE d.record_id=r.id AND d.target_type='group')"
            ], []
            if source_group:
                where.append("r.source_group=?")
                args.append(source_group)
            if account:
                where.append("(COALESCE(NULLIF(r.sent_by,''), NULLIF(r.account_uin,''))=? "
                             "OR (r.status IN ('pending','rejected','failed') AND "
                             "COALESCE(NULLIF(r.sent_by,''), NULLIF(r.account_uin,'')) IS NULL))")
                args.append(account)
            sql = ("SELECT r.* FROM merged_records r WHERE " + " AND ".join(where) +
                   " ORDER BY (SELECT MAX(d2.sent_at) FROM merged_deliveries d2 "
                   "WHERE d2.record_id=r.id AND d2.target_type='group') DESC, r.id DESC "
                   "LIMIT ? OFFSET ?")
            args += [limit, offset]
            return [_row(r) for r in conn.execute(sql, args)]
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        if source_group:
            where.append("source_group=?")
            args.append(source_group)
        if account:
            where.append("(" + _OWNER_SQL + "=? OR (status IN "
                         "('pending','rejected','failed') AND "
                         + _OWNER_SQL + " IS NULL))")
            args.append(account)
        sql = "SELECT * FROM merged_records"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def get_record(db_path, rid: int) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM merged_records WHERE id=?", (rid,)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def update_record(db_path, rid: int, **fields) -> None:
    if not fields:
        return
    conn = connect(db_path)
    try:
        sets = ",".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE merged_records SET {sets} WHERE id=?", list(fields.values()) + [rid])
        conn.commit()
    finally:
        conn.close()


def counts(db_path, account: str | None = None) -> dict:
    conn = connect(db_path)
    try:
        out = {}
        if account:
            sql = ("SELECT status, COUNT(*) n FROM merged_records WHERE ("
                   + _OWNER_SQL + "=? OR (status IN ('pending','rejected','failed') AND "
                   + _OWNER_SQL + " IS NULL)) GROUP BY status")
            cur = conn.execute(sql, (account,))
        else:
            cur = conn.execute("SELECT status, COUNT(*) n FROM merged_records GROUP BY status")
        for r in cur:
            out[r["status"]] = r["n"]
        # 「已投递」= 有群投递历史的去重记录数（虚拟状态）
        base = ("SELECT COUNT(*) c FROM merged_records r WHERE EXISTS "
                "(SELECT 1 FROM merged_deliveries d WHERE d.record_id=r.id "
                "AND d.target_type='group')")
        if account:
            r = conn.execute(
                base + " AND (COALESCE(NULLIF(r.sent_by,''), NULLIF(r.account_uin,''))=? "
                "OR (r.status IN ('pending','rejected','failed') AND "
                "COALESCE(NULLIF(r.sent_by,''), NULLIF(r.account_uin,'')) IS NULL))",
                (account,)).fetchone()
        else:
            r = conn.execute(base).fetchone()
        out["sent"] = int(r["c"] or 0)
        return out
    finally:
        conn.close()


# ---------------- traffic ----------------

def get_traffic(db_path) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT * FROM traffic_templates WHERE scope='global' AND enabled=1 LIMIT 1").fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def get_override(db_path, target_type: str, target_id: str) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute(
            "SELECT * FROM traffic_templates WHERE scope='target' AND target_type=? AND target_id=? AND enabled=1 LIMIT 1",
            (target_type, str(target_id))).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def effective_traffic(db_path, target_type: str, target_id: str) -> dict:
    base = get_traffic(db_path) or {}
    over = get_override(db_path, target_type, target_id) or {}
    if not base and not over:
        from .merged_core import DEFAULT_TRAFFIC
        return json.loads(json.dumps(DEFAULT_TRAFFIC))
    out = {}
    for k in ("header_text", "footer_text", "links", "card", "send_card"):
        v = over.get(k)
        if v is None or v == "" or v == [] or v == {}:
            v = base.get(k)
        out[k] = v
    if not out.get("card"):
        from .merged_core import DEFAULT_TRAFFIC
        out["card"] = json.loads(json.dumps(DEFAULT_TRAFFIC["card"]))
    if out.get("send_card") is None:
        out["send_card"] = True
    return out


def save_traffic(db_path, scope: str, target_type: str = "", target_id: str = "", **fields) -> None:
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT id FROM traffic_templates WHERE scope=? AND target_type=? AND target_id=?",
            (scope, target_type or "", target_id or "")).fetchone()
        vals = dict(header_text=fields.get("header_text", ""),
                    footer_text=fields.get("footer_text", ""),
                    links_json=json.dumps(fields.get("links") or [], ensure_ascii=False),
                    card_json=json.dumps(fields.get("card") or {}, ensure_ascii=False),
                    send_card=1 if fields.get("send_card", True) else 0,
                    enabled=1, updated_at=now_str())
        if row:
            sets = ",".join(f"{k}=?" for k in vals)
            conn.execute(f"UPDATE traffic_templates SET {sets} WHERE id=?",
                         list(vals.values()) + [row["id"]])
        else:
            vals.update(scope=scope, target_type=target_type or "", target_id=target_id or "")
            keys = ",".join(vals)
            qs = ",".join("?" for _ in vals)
            conn.execute(f"INSERT INTO traffic_templates({keys}) VALUES({qs})", list(vals.values()))
        conn.commit()
    finally:
        conn.close()


# ---------------- traffic presets ----------------

def list_presets(db_path) -> list[dict]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM traffic_presets ORDER BY id ASC").fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def get_preset(db_path, preset_id: int) -> dict | None:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM traffic_presets WHERE id=?",
                         (int(preset_id),)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def save_preset(db_path, name: str, fields: dict,
                preset_id: int | None = None) -> int:
    """新建或更新引流预设；同名覆盖（未指定 id 时按名称 upsert）。"""
    name = str(name or "").strip()
    if not name:
        raise ValueError("预设名称不能为空")
    if len(name) > 60:
        raise ValueError("预设名称最长 60 个字符")
    conn = connect(db_path)
    try:
        if preset_id:
            row = conn.execute("SELECT id FROM traffic_presets WHERE id=?",
                               (int(preset_id),)).fetchone()
            if not row:
                raise ValueError("预设不存在")
            dup = conn.execute(
                "SELECT id FROM traffic_presets WHERE name=? AND id<>?",
                (name, int(preset_id))).fetchone()
            if dup:
                raise ValueError(f"预设名称「{name}」已存在")
        else:
            row = conn.execute("SELECT id FROM traffic_presets WHERE name=?",
                               (name,)).fetchone()
        vals = dict(
            name=name,
            header_text=fields.get("header_text", "") or "",
            footer_text=fields.get("footer_text", "") or "",
            links_json=json.dumps(fields.get("links") or [], ensure_ascii=False),
            card_json=json.dumps(fields.get("card") or {}, ensure_ascii=False),
            send_card=1 if fields.get("send_card", True) else 0,
            updated_at=now_str(),
        )
        if row:
            pid = int(row["id"])
            sets = ",".join(f"{k}=?" for k in vals)
            conn.execute(f"UPDATE traffic_presets SET {sets} WHERE id=?",
                         list(vals.values()) + [pid])
        else:
            vals["created_at"] = now_str()
            keys = ",".join(vals)
            qs = ",".join("?" for _ in vals)
            cur = conn.execute(f"INSERT INTO traffic_presets({keys}) VALUES({qs})",
                               list(vals.values()))
            pid = int(cur.lastrowid)
        conn.commit()
        return pid
    finally:
        conn.close()


def delete_preset(db_path, preset_id: int) -> bool:
    conn = connect(db_path)
    try:
        cur = conn.execute("DELETE FROM traffic_presets WHERE id=?",
                           (int(preset_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------------- targets ----------------

def list_targets(db_path) -> list[dict]:
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT * FROM delivery_targets WHERE enabled=1 ORDER BY sort, id").fetchall()
        out = [dict(r) for r in rows]
        if not out:
            out = [{"id": 0, "name": "我自己", "target_type": "self", "target_id": "self"}]
        return out
    finally:
        conn.close()


def add_target(db_path, name: str, target_type: str, target_id: str) -> int:
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO delivery_targets(name,target_type,target_id,enabled,sort) VALUES(?,?,?,1,0)",
            (name, target_type, str(target_id)))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def delete_target(db_path, tid: int) -> None:
    conn = connect(db_path)
    try:
        conn.execute("DELETE FROM delivery_targets WHERE id=?", (tid,))
        conn.commit()
    finally:
        conn.close()
