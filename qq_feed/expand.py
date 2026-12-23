# -*- coding: utf-8 -*-
"""QQ 频道扩展：自动发现频道 → 自动加入 → 复用内容库帖子低频发布。

配置见 config.yaml 的 expand: 段；数据表见 expand_store.py。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

from . import accounts as accmod
from . import browser as browsemod
from . import config as cfgmod
from . import expand_store as es
from . import opday
from . import violation as violmod
from .publisher import PublishError, LoginRequired, RiskBlocked, detect_challenge, publish_post

log = logging.getLogger("qq_feed.expand")

_SEARCH_API = ("https://pd.qq.com/qunng/guild/gotrpc/auth/trpc.group_pro."
               "guild_search_aggregation.GuildSearchAggregation/Search")
_SEARCH_OIDB = '{"uint32_command":"0x9610","uint32_service_type":1}'

DEFAULTS = {
    "enabled": False,
    "discover": {
        "keywords": ["二次元", "ACG", "动漫", "动漫壁纸", "动漫头像", "番剧",
                     "漫画", "漫展", "cosplay", "galgame", "美少女游戏", "男性向",
                     "视觉小说", "同人", "插画", "画师", "手办", "模玩", "谷子",
                     "痛包", "vtuber", "虚拟主播", "宅舞", "原神", "崩坏星穹铁道",
                     "绝区零", "鸣潮", "明日方舟", "蔚蓝档案", "碧蓝航线", "初音未来",
                     "东方Project"],
        "min_members": 200,
        "max_members": 100000,
        "min_weekly_posts": 10,
        "max_candidates_per_run": 50,
        "pages_per_keyword": 2,
        "interval_hours": 6,
        "min_score": 40,
    },
    "max_join_per_account_day": 3,
    "max_accounts_per_channel": 1,
    "max_posts_per_account_day": 50,
    "min_post_gap_minutes": 60,
    "channel_republish_days": 7,
    "join_delay_seconds": [20, 45],
    "target_section": "",
    "trailer_image": "data/media/expand/link_white_center.png",
    "traffic_text": "（AI角色女友/漫画）↓",
    "post_retry_max": 3,
    "post_retry_minutes": 20,
    "schedule": {
        "enabled": True,
        "window": ["12:30", "00:00"],
        "gap_minutes": 90,
        "jitter_minutes": 20,
        "max_per_account_day": 3,
        "max_total_per_day": 12,
        "inventory_days": 3,
        "lookahead_days": 14,
        "main_guard_minutes": 60,
        "risk_pause_hours": 6,
        "stale_grace_minutes": 15,
        "min_lead_minutes": 3,
        "respect_account_cap": False,
        "retry_delays_minutes": [15, 30, 60],
    },
}

# 面向二次元用户的强相关词（出现在频道名/简介/标签里才算命中，搜索词本身不直接加分）
ACG_STRONG_KEYWORDS = [
    "二次元", "acg", "动漫", "番剧", "新番", "漫画", "漫展", "cosplay", "cos",
    "galgame", "gal", "美少女游戏", "男性向", "视觉小说", "纸片人", "同人", "插画",
    "原画", "画师", "cg", "手办", "模玩", "谷子", "痛包", "vtuber", "虚拟主播",
    "宅舞", "美少女", "萌娘", "老婆", "动漫壁纸", "二次元壁纸", "动漫头像",
    "二次元头像", "二次元游戏", "原神", "崩坏", "星穹铁道", "绝区零", "鸣潮",
    "明日方舟", "蔚蓝档案", "碧蓝航线", "少女前线", "初音", "东方project",
    "fate", "型月", "里番", "绅士",
]
# 泛流量词：只在已经有强二次元命中时作为小幅加分，单独命中不会入选
ACG_WEAK_KEYWORDS = ["美女", "美图", "壁纸", "头像", "游戏", "手游", "资源", "分享", "福利", "二次元"]
# 明显非二次元 / 广告 / 二手 / 交友命名的负向词
NEG_KEYWORDS = [
    "附近人", "单身", "相亲", "二手", "闲置", "交易", "出物", "收物", "招聘",
    "兼职", "宝妈", "母婴", "考研", "学习", "校园", "贷款", "股票", "彩票",
    "微商", "广告", "街拍", "瑜伽裤", "约炮", "色情", "赌博", "网赚", "刷单",
    "女装", "护肤",
    # 影视/短剧/资源站/交易代练/约稿接单/引流等非二次元美图分享频道
    "短剧", "影视", "电影", "电视剧", "免费看", "全网", "资源站", "下载站", "网址导航",
    "约稿", "接稿", "约画", "代练", "代肝", "代充", "代抽", "代打", "买号", "卖号",
    "收号", "出号", "接单", "商务合作", "推广", "引流", "福利姬", "外围", "伴游",
    "公益服", "私服", "外挂", "男生头像", "男头",
    # 目标群体为男性：过滤百合/乙女/女性向/耽美等频道
    "百合", "乙女", "女性向", "女频", "腐女", "耽美", "男男", "双男主", "逆后宫",
]
# 兼容旧名字
MALE_KEYWORDS = ACG_STRONG_KEYWORDS

POST_RESTRICT_PATTERNS = [
    r"(加入|进群|入群|成为成员|关注|进频道|加入频道).{0,14}(满|达|超过)?\s*\d+\s*(天|日|小时|周|个月).{0,14}(才能|才可|才可以|才允许|后方可|后可|以后可|之后可|才能发|才可发|才能说)",
    r"(新成员|新进成员|刚加入|新加入|新关注).{0,14}(\d+\s*(天|日|小时|周|个月)).{0,14}(内|之内)?.{0,12}(不能|无法|禁止|不允许|暂不能|暂无法).{0,10}(发帖|发言|发布|说话|评论)",
    r"(\d+\s*(天|日|小时|周|个月))\s*(内|之内|以内|后|之后|以后).{0,12}(不能|无法|禁止|不允许|暂不能|暂无法).{0,10}(发帖|发言|发布|说话|评论)",
    r"(禁止|不允许|不能|无法|暂不|不支持)(任何|一切)?(直接|随意|自由|公开|私自)?(在本频道|在此|在此频道|在群内|在频道内|在这里)?(发帖|发言|发布(?!广告|引流|色情|黄|违规|垃圾|刷屏|外链|链接)|说话|评论)",
    r"(仅管理员|管理员才能|只有管理员|管理员可).{0,8}(发帖|发言|发布)",
    r"(全员禁言|发帖需审核|发言需审核|发布需审核|审核通过后|先审核后发布|进群审核|加入需审核)",
    r"(?:已被|被|全员|当前|暂时)?禁言中|(?:已被|被)禁言|暂时无法(发帖|发布|发言)|无权在此(频道)?发帖|"
    r"(申请加入|加入申请|申请后才能|申请通过后|加入需审核|加入需要审核|需管理员审核|"
    r"仅邀请|仅限邀请|邀请才能|需要邀请|邀请码|付费加入|付费进群|需要答题|答题加入)",
    r"(仅|只)(限)?(管理员|管理组|版主|超管|频道主|频道管理员|认证成员|特定成员|白名单|内部成员)"
    r".{0,8}(发帖|发言|发布|投稿)",
    r"(频道等级|活跃等级|等级不足|等级达到|等级满|达到.{0,4}级|≥\s*\d+\s*级|>=\s*\d+\s*级|"
    r"lv\.?\s*\d+).{0,12}(才能|才可|才可以|发帖|发言|发布|评论)",
    r"(需|需要|要求).{0,6}(等级|活跃|粉丝牌|勋章|贡献).{0,10}(才能|才可|发帖|发言|发布)",
    r"(发帖|投稿|发布).{0,8}(需|需要|请先|必须先|先).{0,8}(审核|申请|审批|认证|实名|绑定|加入)",
    r"(实名认证|绑定手机号|手机号验证|身份认证).{0,10}(后|才能|才可|方可).{0,8}(发帖|发言|发布|评论)",
    r"(全员禁言中?|关闭发帖|关闭投稿|暂停发帖|停止发帖|禁止投稿|暂不开放发帖|不开放发帖|"
    r"发帖功能(关闭|暂停|维护)|暂时不能发帖)",
]
# 未加入频道的编辑器默认就显示「暂无发帖权限」，只能在加入并刷新页面后据此判断无权限；
# 这个正则单独拆出，供加入后检查和显式简介过滤使用。
POST_NO_PERMISSION_PATTERNS = [
    r"(暂无|没有|无|缺乏|不具备)(发帖|发布|发言)权限|无权在此(频道)?发帖",
]
JOIN_METHOD_BLOCK_RE = re.compile(
    r"(申请加入|加入申请|申请才能|申请后才能|审核后加入|加入需审核|需要审核|仅限邀请|仅邀请|邀请码|"
    r"付费加入|付费进群|答题加入|实名加入|需要管理员|回答问题|"
    r"手机QQ打开|申请加频道|发送验证消息|由管理员审核)"
)

_TICK_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()
_SCHED_LOCK = threading.Lock()
_STARTED: set[str] = set()
_TASK_PAUSE = threading.Event()     # set = 发现/加入任务暂停中
_STATUS_LOCK = threading.Lock()


def is_task_paused() -> bool:
    return _TASK_PAUSE.is_set()


def _read_task_status(dbp: str) -> dict:
    try:
        raw = _get_setting(dbp, "expand_status", "{}") or "{}"
        st = json.loads(raw)
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _write_task_status(dbp: str, st: dict) -> None:
    with _STATUS_LOCK:
        _set_setting(dbp, "expand_status", json.dumps(st, ensure_ascii=False))


def _update_task_status(dbp: str, **fields) -> dict:
    with _STATUS_LOCK:
        try:
            raw = _get_setting(dbp, "expand_status", "{}") or "{}"
            st = json.loads(raw)
            if not isinstance(st, dict):
                st = {}
        except Exception:
            st = {}
        st.update(fields)
        _set_setting(dbp, "expand_status", json.dumps(st, ensure_ascii=False))
        return st


def set_task_paused(paused: bool, dbp: str | None = None) -> bool:
    """暂停/继续当前发现+加入任务；等待点在关键词/页/频道步骤之间。"""
    if paused:
        _TASK_PAUSE.set()
    else:
        _TASK_PAUSE.clear()
    if dbp:
        try:
            st = _read_task_status(dbp)
            if st.get("running"):
                _update_task_status(dbp, paused=bool(paused))
        except Exception:
            pass
    return paused


def _wait_if_task_paused(dbp: str, **fields) -> bool:
    """任务暂停时在这里阻塞等待；继续后返回 True。不会释放 _RUN_LOCK。"""
    if not _TASK_PAUSE.is_set():
        return False
    _update_task_status(dbp, running=True, paused=True, **fields)
    while _TASK_PAUSE.is_set():
        time.sleep(0.4)
    _update_task_status(dbp, paused=False)
    return True


def _merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v is not None:
            out[k] = v
    return out


def cfg_expand(cfg: dict) -> dict:
    return _merge(DEFAULTS, (cfg or {}).get("expand") or {})


def _dbp(app) -> str:
    return str(Path(app.cfg["storage"]["db"]).resolve())


def _get_setting(db_path: str, key: str, default: str = "") -> str:
    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        r = conn.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        return (str(r[0]) if r and r[0] is not None else default)
    except Exception:
        return default
    finally:
        conn.close()


def _set_setting(db_path: str, key: str, value: str) -> None:
    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        conn.execute("INSERT INTO settings(k,v) VALUES(?,?) "
                     "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))
        conn.commit()
    finally:
        conn.close()


def is_enabled(cfg: dict, db_path: str) -> bool:
    v = _get_setting(db_path, "expand_enabled", "")
    if v in ("0", "1"):
        return v == "1"
    return bool(cfg_expand(cfg).get("enabled", False))


def is_paused(db_path: str) -> bool:
    return _get_setting(db_path, "expand_paused", "0") == "1"


def _account_paused(db_path: str, uin: str) -> bool:
    try:
        until = float(_get_setting(db_path, f"expand_account_paused_{uin}", "0") or 0)
    except ValueError:
        until = 0
    return until > time.time()


def _pause_account(db_path: str, uin: str, hours: float = 1.0, reason: str = "") -> None:
    until = int(time.time() + hours * 3600)
    _set_setting(db_path, f"expand_account_paused_{uin}", str(until))
    _set_setting(db_path, f"expand_account_paused_reason_{uin}", reason[:300])
    log.warning("账号 %s 扩展任务暂停 %s 小时：%s", uin, hours, reason[:160])


def _account_pause_until(db_path: str, uin: str) -> float:
    try:
        return float(_get_setting(db_path, f"expand_account_paused_{uin}", "0") or 0)
    except ValueError:
        return 0.0


def _log_expand_risk(db_path: str, uin: str, kind: str, detail: str,
                     pause_hours: float = 0) -> None:
    try:
        raw = _get_setting(db_path, "expand_risk_log", "[]")
        arr = json.loads(raw) if raw else []
        if not isinstance(arr, list):
            arr = []
        arr.append({"ts": es.now_str(), "uin": str(uin or ""), "kind": str(kind),
                    "detail": str(detail or "")[:300],
                    "pause_hours": float(pause_hours or 0)})
        _set_setting(db_path, "expand_risk_log",
                     json.dumps(arr[-30:], ensure_ascii=False))
    except Exception:
        pass


def _is_risk_text(v) -> bool:
    if isinstance(v, RiskBlocked):
        return True
    s = str(v or "")
    return any(w in s for w in (
        "RiskBlocked", "验证码", "安全验证", "滑块", "人机验证", "操作频繁",
        "操作过于频繁", "请求过于频繁", "环境异常", "访问受限", "风控",
        "captcha", "tcaptcha", "gcaptcha", "ticket"))


def _is_permission_text(v) -> bool:
    """发布被频道拒绝：页面提示无发帖权限/禁言（永久失败，需拉黑频道，不计风控）。"""
    s = str(v or "")
    return any(w in s for w in (
        "no-permission", "暂无发帖权限", "没有发帖权限", "无发帖权限", "暂无发布权限",
        "没有发布权限", "发帖权限不足", "无权发帖", "无权在此频道发帖", "禁言中",
        "暂时无法发帖", "发帖限制"))


def _parse_local(s) -> datetime | None:
    try:
        return datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _parse_hhmm(s, default: str) -> tuple[int, int]:
    try:
        h, m = str(s).strip().split(":")
        return int(h), int(m)
    except Exception:
        h, m = default.split(":")
        return int(h), int(m)


def sched_cfg(cfg: dict, dbp: str) -> dict:
    sc = dict(DEFAULTS.get("schedule") or {})
    try:
        sc.update((cfg_expand(cfg).get("schedule") or {}))
    except Exception:
        pass
    raw = _get_setting(dbp, "expand_schedule", "")
    if raw:
        try:
            ov = json.loads(raw)
            if isinstance(ov, dict):
                sc.update(ov)
        except Exception:
            pass
    return sc


def save_sched_cfg(dbp: str, patch: dict) -> dict:
    raw = _get_setting(dbp, "expand_schedule", "")
    cur: dict = {}
    if raw:
        try:
            v = json.loads(raw)
            if isinstance(v, dict):
                cur = v
        except Exception:
            cur = {}
    cur.update(patch or {})
    _set_setting(dbp, "expand_schedule", json.dumps(cur, ensure_ascii=False))
    return cur


ACCOUNT_LIMIT_MIN = 1
ACCOUNT_LIMIT_MAX = 50


def default_account_limit(cfg: dict, sc: dict | None = None) -> int:
    sc = sc or {}
    exp_cfg = cfg_expand(cfg)
    hard = max(ACCOUNT_LIMIT_MIN,
               min(ACCOUNT_LIMIT_MAX, int(exp_cfg.get("max_posts_per_account_day", ACCOUNT_LIMIT_MAX) or ACCOUNT_LIMIT_MAX)))
    try:
        v = int(sc.get("max_per_account_day", 3) or 3)
    except (TypeError, ValueError):
        v = 3
    return max(ACCOUNT_LIMIT_MIN, min(v, hard))


def effective_limit_for(cfg: dict, dbp: str, uin: str, sc: dict | None = None) -> int:
    """单账号每日扩展发帖上限：优先账号级设置 expand_acc_limit_<uin>，否则用全局默认。"""
    sc = sc if sc is not None else sched_cfg(cfg, dbp)
    default = default_account_limit(cfg, sc)
    hard = max(ACCOUNT_LIMIT_MIN,
               min(ACCOUNT_LIMIT_MAX, int(cfg_expand(cfg).get("max_posts_per_account_day", ACCOUNT_LIMIT_MAX) or ACCOUNT_LIMIT_MAX)))
    raw = _get_setting(dbp, f"expand_acc_limit_{uin}", "")
    if raw in (None, ""):
        return default
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return default
    return max(ACCOUNT_LIMIT_MIN, min(v, hard))


def account_limits(cfg: dict, dbp: str, sc: dict | None = None,
                   uins: list[str] | None = None) -> dict[str, int]:
    sc = sc if sc is not None else sched_cfg(cfg, dbp)
    if uins is None:
        uins = [str(a.get("uin")) for a in cfgmod.accounts(cfg) if a.get("enabled")]
    return {str(u): effective_limit_for(cfg, dbp, str(u), sc) for u in uins}


def set_account_limits(cfg: dict, dbp: str, limits: dict) -> dict[str, int]:
    """保存账号级每日上限；同时把每日总量上限同步为各账号上限之和（不超过100）。"""
    valid_uins = {str(a.get("uin")) for a in cfgmod.accounts(cfg) if a.get("enabled")}
    hard = max(ACCOUNT_LIMIT_MIN,
               min(ACCOUNT_LIMIT_MAX, int(cfg_expand(cfg).get("max_posts_per_account_day", ACCOUNT_LIMIT_MAX) or ACCOUNT_LIMIT_MAX)))
    changed: dict[str, int] = {}
    for uin, val in (limits or {}).items():
        uin = str(uin or "").strip()
        if uin not in valid_uins:
            continue
        try:
            v = int(float(val))
        except (TypeError, ValueError):
            continue
        v = max(ACCOUNT_LIMIT_MIN, min(v, hard))
        _set_setting(dbp, f"expand_acc_limit_{uin}", str(v))
        changed[uin] = v
    if changed:
        all_lim = account_limits(cfg, dbp, None, sorted(valid_uins))
        total = sum(all_lim.values())
        # 账号级上限是权威值：每日总上限同步为各启用账号上限之和
        save_sched_cfg(dbp, {"max_total_per_day": max(1, min(100, total))})
    return changed


# ---------------- 解析 / 评分（纯函数，便于单测） ----------------

def parse_member_count(text: str) -> int:
    s = str(text or "").replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|亿)?\s*成员", s)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2) or ""
    if unit == "万":
        val *= 10000
    elif unit == "亿":
        val *= 100000000
    return int(round(val))


def parse_active(text: str) -> tuple[int, int]:
    """解析 '单天636人活跃｜516条发言' / '近期841人活跃' -> (活跃人数, 发言数)。"""
    s = str(text or "").replace("|", "｜")
    ma = re.search(r"(?:单天|今日|当日|近期|近7天|近一周)?\s*(\d+)\s*人活跃", s)
    mm = re.search(r"[｜,，]?\s*(\d+)\s*(?:条|次)?\s*发言", s)
    if not ma and not mm:
        return 0, 0
    return (int(ma.group(1)) if ma else 0, int(mm.group(1)) if mm else 0)


def _b64_json(s: str):
    try:
        pad = s + "=" * (-len(s) % 4)
        txt = base64.b64decode(pad).decode("utf-8", errors="ignore")
        return json.loads(txt)
    except Exception:
        return None


def _find_guild_jump(obj) -> dict:
    if isinstance(obj, dict):
        if "guild_number" in obj and ("guild_id" in obj or "join_guild_sig" in obj):
            return obj
        for v in obj.values():
            r = _find_guild_jump(v)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_guild_jump(v)
            if r:
                return r
    return {}


def parse_search_items(items: list[dict], keyword: str = "") -> list[dict]:
    """把搜索接口的 result_items 解析成频道候选列表。"""
    out: list[dict] = []
    seen: set[str] = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        lc = it.get("layout_content")
        if not lc:
            continue
        outer = _b64_json(lc)
        if not isinstance(outer, dict) or "data" not in outer:
            continue
        inner = _b64_json(outer.get("data") or "")
        if not isinstance(inner, dict):
            continue
        gj = _find_guild_jump(inner)
        if not gj:
            continue
        gn = str(gj.get("guild_number") or "").strip()
        gid = str(gj.get("guild_id") or "").strip()
        if not gn or not gid or gn in seen:
            continue
        seen.add(gn)
        title = ((inner.get("title") or {}).get("text")
                 or it.get("name") or "").strip()
        desc = ((inner.get("sub_title") or {}).get("text") or "").strip()
        icon = ((inner.get("icon") or {}).get("icon_link") or "")
        labels = []
        for x in inner.get("top_label") or []:
            t = (((x or {}).get("text") or {}).get("text") or "").strip()
            if t:
                labels.append(t)
        members = 0
        active = messages = 0
        recent_joins = 0
        for t in labels:
            mc = parse_member_count(t)
            if mc:
                members = max(members, mc)
            a, m = parse_active(t)
            if a or m:
                active, messages = max(active, a), max(messages, m)
            mj = re.search(r"近期\s*(\d+)\s*人加入", t)
            if mj:
                recent_joins = max(recent_joins, int(mj.group(1)))
        btn = ((inner.get("button") or {}).get("title") or "")
        join_status = gj.get("join_status")
        out.append({
            "guild_number": gn,
            "guild_id": gid,
            "name": title,
            "description": desc,
            "icon": icon,
            "share_url": f"https://pd.qq.com/g/{gn}",
            "member_count": members,
            "daily_active": active,
            "daily_messages": messages,
            "recent_joins": recent_joins,
            "recent_posts_7d": messages * 7,
            "last_post_at": "",
            "join_status": join_status,
            "join_sig": str(gj.get("join_guild_sig") or ""),
            "button_title": btn,
            "source_keyword": keyword,
            "raw_labels": labels,
        })
    return out


def detect_post_restriction(text: str, include_no_permission: bool = True) -> str:
    """从频道名/简介/标签/页面文字中识别发帖限制（如「加入7天后才能发帖」）。"""
    raw = str(text or "")
    if not raw:
        return ""
    compact = re.sub(r"\s+", "", raw)
    for pat in POST_RESTRICT_PATTERNS:
        m = re.search(pat, compact, flags=re.I)
        if m:
            return m.group(0)[:100]
    if include_no_permission:
        for pat in POST_NO_PERMISSION_PATTERNS:
            m = re.search(pat, compact, flags=re.I)
            if m:
                return m.group(0)[:100]
    return ""


def _page_text_for_restriction(page) -> str:
    parts: list[str] = []
    try:
        parts.append(page.inner_text("body"))
    except Exception:
        pass
    try:
        attrs = page.evaluate("""() => [...document.querySelectorAll(
            '[placeholder],[title],[aria-label]')].map(e =>
            [e.getAttribute('placeholder'), e.getAttribute('title'),
             e.getAttribute('aria-label')].filter(Boolean).join(' ')).join('\n')""")
        if attrs:
            parts.append(str(attrs))
    except Exception:
        pass
    return "\n".join(parts)


def detect_page_post_restriction(page, probe: bool = False,
                                 include_no_permission: bool = True) -> str:
    """检查频道页是否提示发帖限制；probe=True 时点开编辑器再查一次提示。"""
    reason = detect_post_restriction(_page_text_for_restriction(page),
                                     include_no_permission=include_no_permission)
    if reason or not probe:
        return reason
    try:
        loc = page.locator(".publish-editor-container .editor-header, .publish-editor-container")
        if loc.count():
            loc.first.click(timeout=2000)
            page.wait_for_timeout(1200)
    except Exception:
        pass
    return detect_post_restriction(_page_text_for_restriction(page),
                                   include_no_permission=include_no_permission)


def _joined_editor_text(page) -> str:
    try:
        vals = page.evaluate("""() => [...document.querySelectorAll(
          '.publish-editor-container .user-name, .publish-editor-container [contenteditable], '
          + '.publish-editor-container')].map(e => (e.innerText || '').trim()).filter(Boolean)""")
        return "\n".join(str(x) for x in (vals or [])[:12])
    except Exception:
        return ""


def _joined_notice_text(page) -> str:
    """收集编辑器/公告/横幅/toast 等提示节点的可见文字（不含信息流正文）。"""
    try:
        vals = page.evaluate("""() => {
          const sel = ".publish-editor-container, .toast, [class*='toast'], "
            + "[class*='notice'], [class*='banner'], [class*='announce']";
          const out = [];
          for (const e of document.querySelectorAll(sel)) {
            const t = (e.innerText || '').trim();
            if (!t || t.length > 800) continue;
            if (!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)) continue;
            out.push(t);
          }
          return out.slice(0, 20);
        }""")
        return "\n".join(str(x) for x in (vals or []) if x)
    except Exception:
        return ""


def _check_joined_post_permission(page, url: str) -> str:
    """加入成功后刷新页面，检查编辑器真实占位是否仍提示无发帖权限/禁言等。

    未加入时频道页编辑器也会显示「暂无发帖权限」，所以必须在加入并刷新后才能判定；
    返回空串表示允许发帖。
    """
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4500)
    except Exception:
        try:
            page.reload(wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(4500)
        except Exception:
            pass
    editor_txt = _joined_editor_text(page)
    if editor_txt:
        compact = re.sub(r"\s+", "", editor_txt)
        for pat in POST_NO_PERMISSION_PATTERNS:
            m = re.search(pat, compact, flags=re.I)
            if m:
                return m.group(0)[:100]
        rr = detect_post_restriction(editor_txt)
        if rr:
            return rr
        if "期待你的分享" in editor_txt or "说点什么" in editor_txt or "分享" in editor_txt:
            # 编辑器已解锁；只扫编辑器/公告/横幅/toast 等提示节点，不扫整页正文，
            # 避免把频道帖子内容里的「4小时前……2评论」误判成发帖限制。
            notice = _joined_notice_text(page)
            rr2 = detect_post_restriction(notice) if notice else ""
            return rr2 or ""
    notice = _joined_notice_text(page)
    if notice:
        return detect_post_restriction(notice)
    return ""


def score_channel(ch: dict) -> tuple[int, str]:
    # 只按频道自身文本打分；搜索词本身不直接算命中，避免任何搜索结果都自动高分
    text = " ".join([
        str(ch.get("name") or ""), str(ch.get("description") or ""),
        " ".join(ch.get("raw_labels") or []),
    ]).lower()
    strong = [k for k in ACG_STRONG_KEYWORDS if k.lower() in text]
    weak = [k for k in ACG_WEAK_KEYWORDS if k.lower() in text and k.lower() not in strong]
    negs = [k for k in NEG_KEYWORDS if k.lower() in text]
    msgs = int(ch.get("daily_messages") or 0)
    joins = int(ch.get("recent_joins") or 0)
    members = int(ch.get("member_count") or 0)
    # 没有强二次元词直接给低分（filter_candidates 也会硬过滤），泛美女/壁纸不再入选
    base = 58 if strong else 8
    score = base + min(36, 12 * len(strong)) + min(8, 3 * len(weak))
    if msgs >= 100:
        score += 15
    elif msgs >= 20:
        score += 10
    elif msgs >= 5:
        score += 5
    if joins >= 100:
        score += 8
    elif joins >= 20:
        score += 5
    if 200 <= members <= 1500:
        score += 10
    if negs:
        score -= 30 * len(negs)
    score = max(0, min(100, score))
    reasons = [f"二次元命中:{','.join(strong[:6])}" if strong else "无二次元强相关词"]
    if weak:
        reasons.append(f"泛词:{','.join(weak[:4])}")
    reasons.append(f"成员{members} 日发言{msgs}")
    if joins:
        reasons.append(f"近期加入{joins}")
    if negs:
        reasons.append(f"负向词:{','.join(negs)}")
    return score, "；".join(reasons)


def candidate_filter_reason(ch: dict) -> str:
    """复检一个已入库候选/频道是否符合当前过滤规则；返回空串表示通过。"""
    gn = str(ch.get("guild_number") or "")
    if not gn:
        return "缺少频道号"
    btn = str(ch.get("button_title") or "")
    if btn and JOIN_METHOD_BLOCK_RE.search(btn):
        return f"加入方式需申请/邀请:{btn[:40]}"
    labels = ch.get("raw_labels") or []
    if isinstance(labels, str):
        try:
            labels = json.loads(labels)
        except Exception:
            labels = [labels]
    meta_text = " ".join([str(ch.get("name") or ""), str(ch.get("description") or ""),
                          " ".join(str(x) for x in labels if x)])
    rr = detect_post_restriction(meta_text)
    if rr:
        return f"发帖限制:{rr}"
    own_text = meta_text.lower()
    if not any(k.lower() in own_text for k in ACG_STRONG_KEYWORDS):
        return "无二次元强相关词"
    neg = [k for k in NEG_KEYWORDS if k.lower() in own_text]
    if neg:
        return "命中负向词:" + ",".join(neg[:4])
    return ""


def filter_candidates(cands: list[dict], exp_cfg: dict, main_guild: str = "") -> list[dict]:
    d = exp_cfg.get("discover") or {}
    min_m = int(d.get("min_members", 200))
    max_m = int(d.get("max_members", 3000))
    min_week = int(d.get("min_weekly_posts", 10))
    min_score = int(d.get("min_score", 40))
    out = []
    for c in cands:
        gn = str(c.get("guild_number") or "")
        if not gn or gn == main_guild:
            continue
        members = int(c.get("member_count") or 0)
        if members < min_m or members > max_m:
            continue
        # 1) 加入方式过滤：要求申请/审核/邀请/付费/答题的频道不自动加入
        btn = str(c.get("button_title") or "")
        if JOIN_METHOD_BLOCK_RE.search(btn):
            log.info("[expand] 过滤需申请/邀请加入频道 %s（%s）：%s",
                     gn, c.get("name"), btn)
            continue
        # 2) 发帖限制硬过滤：简介/名称/标签带「加入N天后才能发帖」/等级门槛/仅管理员等直接跳过
        meta_text = " ".join([
            str(c.get("name") or ""), str(c.get("description") or ""),
            " ".join(str(x) for x in (c.get("raw_labels") or []) if x),
        ])
        rr = detect_post_restriction(meta_text)
        if rr:
            log.info("[expand] 过滤发帖受限频道 %s（%s）：%s",
                     c.get("guild_number"), c.get("name"), rr)
            continue
        # 2) 面向二次元用户：频道自身文本必须命中至少一个强二次元词
        own_text = f"{c.get('name','')} {c.get('description','')} {' '.join(c.get('raw_labels') or [])}".lower()
        if not any(k.lower() in own_text for k in ACG_STRONG_KEYWORDS):
            continue
        # 明显负向（附近人/二手/招聘等）且没有多个二次元强命中时跳过
        neg_hits = [k for k in NEG_KEYWORDS if k.lower() in own_text]
        if neg_hits:
            continue
        week = int(c.get("recent_posts_7d") or 0)
        # 搜索卡片可能只给「单天/近期 N 人活跃」「近期 N 人加入」而不给发言数；
        # 日发言够周阈值、近期加入 >=10、或活跃人数 >=10 都算活跃（纯死群被过滤）。
        if (week < min_week and int(c.get("recent_joins") or 0) < 10
                and int(c.get("daily_active") or 0) < 10):
            continue
        sc, reason = score_channel(c)
        if sc < min_score:
            continue
        c = dict(c)
        c["score"] = sc
        c["score_reason"] = reason
        out.append(c)
    out.sort(key=lambda x: (-int(x.get("score") or 0), int(x.get("member_count") or 0)))
    return out


# ---------------- 发现 ----------------

def _pick_discover_account(app) -> dict | None:
    dbp = _dbp(app)
    best = None
    for a in cfgmod.accounts(app.cfg):
        if not a.get("enabled"):
            continue
        uin = a["uin"]
        if _account_paused(dbp, uin):
            continue
        if _get_setting(dbp, f"login_{uin}", "") == "0":
            continue
        proxy = (a.get("proxy") or "").strip()
        if proxy and not browsemod.tcp_check_proxy(proxy, timeout=2.0)[0]:
            continue
        # 优先用已有登录票据的账号
        exp = browsemod.auth_expiry(uin)
        key = (0 if exp > time.time() else 1, uin)
        if best is None or key < best[0]:
            best = (key, a)
    return best[1] if best else None


def _search_keyword(page, keyword: str, pages: int, on_page=None) -> list[dict]:
    seen_urls: list[str] = []

    def on_resp(r):
        try:
            if "GuildSearchAggregation/Search" in r.url:
                seen_urls.append(r.url)
        except Exception:
            pass

    page.on("response", on_resp)
    try:
        url = "https://pd.qq.com/g/search?keyword=" + urllib.parse.quote(keyword)
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        for _ in range(20):
            page.wait_for_timeout(500)
            if seen_urls:
                break
        bkn = ""
        if seen_urls:
            m = re.search(r"bkn=(\d+)", seen_urls[0])
            bkn = m.group(1) if m else ""
        if not bkn:
            try:
                perf = page.evaluate(
                    "() => performance.getEntriesByType('resource')"
                    ".map(e => e.name).filter(u => u.includes('GuildSearchAggregation/Search'))")
                if perf:
                    m = re.search(r"bkn=(\d+)", perf[-1])
                    bkn = m.group(1) if m else ""
            except Exception:
                perf = []
        if not bkn:
            raise RuntimeError(f"搜索 {keyword} 未拿到 bkn（可能被 TEO/登录态拦截）")
        api = f"{_SEARCH_API}?bkn={bkn}"
        out: list[dict] = []
        session = ""
        total_pages = max(1, int(pages))
        for p in range(total_pages):
            if on_page:
                try:
                    on_page(p, total_pages)
                except Exception:
                    pass
            if p == 0:
                body = {
                    "key_word": keyword,
                    "tab": {"tab_name": "频道", "tab_mask": "3"},
                    "device_info": {"platform": 5, "night_mode_status": False},
                    "channel_condition_filter": {"rank_type": 1},
                    "result_serialize": 1, "extension": "",
                }
            else:
                if not session:
                    break
                body = {
                    "key_word": keyword,
                    "tab": {"tab_name": "频道", "tab_mask": "3"},
                    "session_info": session,
                    "device_info": {"platform": 5, "night_mode_status": False},
                    "channel_condition_filter": {"rank_type": 1},
                    "result_serialize": 1, "extension": "",
                }
            raw = page.evaluate(
                """async (a) => {
                  const ctl = new AbortController();
                  const tm = setTimeout(() => ctl.abort(), 30000);
                  try {
                    const r = await fetch(a.url, {method:'POST', signal: ctl.signal,
                      headers:{'Content-Type':'application/json','Accept':'application/json',
                               'x-oidb': a.oidb, 'x-qq-client-appid':'537246381'},
                      credentials:'include', body: JSON.stringify(a.body)});
                    return await r.text();
                  } catch (e) {
                    return JSON.stringify({retcode:-1, message:'fetch timeout/error: '+String(e)});
                  } finally { clearTimeout(tm); }
                }""", {"url": api, "oidb": _SEARCH_OIDB, "body": body})
            try:
                d = json.loads(raw)
            except Exception:
                log.warning("[expand] 搜索 %s 第 %s 页非 JSON：%s", keyword, p + 1, str(raw)[:120])
                break
            if d.get("retcode") != 0:
                log.warning("[expand] 搜索 %s 第 %s 页 retcode=%s %s",
                            keyword, p + 1, d.get("retcode"), d.get("message"))
                break
            data = d.get("data") or {}
            tcr = data.get("tab_content_result") or {}
            items = tcr.get("result_items") or []
            parsed = parse_search_items(items, keyword)
            out.extend(parsed)
            session = str(data.get("session_info") or "")
            if data.get("is_end") or not items:
                break
        return out
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass


def recover_stale_task(dbp: str) -> bool:
    """服务重启后内存任务已不存在时，清掉 DB 里遗留的 running 状态，避免按钮一直卡住。"""
    if _RUN_LOCK.locked():
        return False
    st = _read_task_status(dbp)
    if not st.get("running"):
        return False
    phase = str(st.get("phase") or "")
    if not (phase.startswith("discover") or phase.startswith("join") or phase.startswith("task")):
        return False
    _TASK_PAUSE.clear()
    st.update({
        "running": False, "paused": False, "phase": "task_interrupted",
        "stage": "done", "error": "上次发现/加入任务因服务重启中断，请重新点击「发现并加入」",
        "finished_at": es.now_str(),
        "detail": "上次任务因服务重启中断，请重新点击「发现并加入」",
    })
    _write_task_status(dbp, st)
    log.warning("[expand] 清理服务重启遗留的 running 任务状态")
    return True


def run_discover(app, keywords: list[str] | None = None,
                 _locked: bool = False, _keep_running: bool = False) -> dict:
    """发现候选频道并落库（只读，不加入）。支持暂停与进度上报。"""
    acquired = False
    if not _locked:
        if not _RUN_LOCK.acquire(blocking=False):
            return {"ok": False, "error": "已有发现/加入任务在运行"}
        acquired = True
        _TASK_PAUSE.clear()
    dbp = _dbp(app)
    t0 = time.time()
    try:
        es.ensure_schema(dbp)
        exp_cfg = cfg_expand(app.cfg)
        dcfg = exp_cfg.get("discover") or {}
        kws = keywords or dcfg.get("keywords") or DEFAULTS["discover"]["keywords"]
        pages_per_kw = max(1, int(dcfg.get("pages_per_keyword", 2)))
        accs = _eligible_accounts(app)
        # 优先已有登录票据的账号
        accs.sort(key=lambda a: (-(browsemod.auth_expiry(a["uin"]) or 0), a["uin"]))
        if not accs:
            err = "没有可用于发现的账号（掉线/代理不可用）"
            _write_task_status(dbp, {
                "running": False, "paused": False, "phase": "discover_error",
                "error": err, "finished_at": es.now_str()})
            return {"ok": False, "error": err}
        raw_cands: dict[str, dict] = {}
        errors: list[str] = []
        used_acc = None
        for acc in accs:
            _wait_if_task_paused(dbp, phase="discover", stage="open")
            _update_task_status(dbp, **{
                "running": True, "paused": is_task_paused(), "phase": "discover",
                "stage": "open", "uin": acc["uin"], "keywords": kws,
                "keyword_total": len(kws), "keyword_index": 0,
                "current_keyword": "", "page": 0, "pages": pages_per_kw,
                "scanned": 0, "matched": 0, "saved": 0,
                "joined": 0, "failed": 0, "skipped": 0,
                "progress": 1, "started_at": es.now_str(), "error": "",
                "detail": f"打开账号 {acc['uin']} 首页…",
            })
            lock = app.lock_for(acc["uin"])
            if not lock.acquire(timeout=2.0):
                errors.append(f"{acc['uin']}: 浏览器被占用")
                continue
            pw = ctx = None
            opened = False
            try:
                hp = bool((app.cfg.get("browser") or {}).get("headless_publish", False))
                pw, ctx = browsemod.launch(
                    app.cfg, headless=hp, offscreen=not hp,
                    profile_dir=acc["profile_dir"], uin=acc["uin"],
                    proxy=acc.get("proxy", ""))
                page = browsemod.first_page(ctx)
                page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=45_000)
                page.wait_for_timeout(3000)
                opened = True
                used_acc = acc
                for ki, kw in enumerate(kws):
                    def _on_page(pno, total, _ki=ki, _kw=kw):
                        _wait_if_task_paused(dbp, phase="discover", stage="search",
                                             keyword_index=_ki + 1,
                                             current_keyword=_kw)
                        frac = (_ki + (pno / max(1, total))) / max(1, len(kws))
                        _update_task_status(dbp, **{
                            "running": True, "phase": "discover", "stage": "search",
                            "keyword_index": _ki + 1, "keyword_total": len(kws),
                            "current_keyword": _kw, "page": pno + 1,
                            "pages": total, "scanned": len(raw_cands),
                            "progress": min(55, 2 + int(53 * frac)),
                            "detail": f"搜索 {_kw}（{_ki + 1}/{len(kws)}）第 {pno + 1}/{total} 页",
                        })
                    _wait_if_task_paused(dbp, phase="discover", stage="search",
                                         keyword_index=ki + 1, current_keyword=kw)
                    try:
                        got = _search_keyword(page, kw, pages_per_kw, on_page=_on_page)
                    except Exception as e:
                        errors.append(f"{kw}: {e}")
                        log.warning("[expand] 搜索关键词 %s 失败: %s", kw, e)
                        continue
                    for c in got:
                        old = raw_cands.get(c["guild_number"])
                        if not old or int(c.get("daily_messages") or 0) > int(old.get("daily_messages") or 0):
                            raw_cands[c["guild_number"]] = c
                    _update_task_status(dbp, **{
                        "keyword_index": ki + 1, "scanned": len(raw_cands),
                        "progress": min(55, 2 + int(53 * ((ki + 1) / max(1, len(kws))))),
                        "detail": f"已完成关键词 {kw}，累计扫描 {len(raw_cands)} 个频道",
                    })
                if raw_cands:
                    break
            except Exception as e:
                errors.append(f"{acc['uin']} 打开首页失败: {e}")
                log.warning("[expand] 账号 %s 发现通道打开首页失败: %s", acc["uin"], e)
            finally:
                if pw is not None:
                    browsemod.close(pw, ctx)
                try:
                    lock.release()
                except RuntimeError:
                    pass
            if opened and raw_cands:
                break
        _wait_if_task_paused(dbp, phase="discover", stage="filter")
        _update_task_status(dbp, **{
            "phase": "discover", "stage": "filter", "progress": 56,
            "detail": f"筛选候选（扫描 {len(raw_cands)} 个频道）…"})
        if used_acc is None and not raw_cands:
            acc = None
        else:
            acc = used_acc or accs[0]
        main_guild = str((app.cfg.get("target") or {}).get("guild_number") or "")
        cands = filter_candidates(list(raw_cands.values()), exp_cfg, main_guild=main_guild)
        # 用户删除过的频道不再自动加回来（手动添加会解除删除标记）
        deleted = es.deleted_channel_numbers(dbp)
        if deleted:
            n0 = len(cands)
            cands = [c for c in cands if c["guild_number"] not in deleted]
            if len(cands) < n0:
                log.info("[expand] 跳过已删除频道 %s 个", n0 - len(cands))
        limit = int(dcfg.get("max_candidates_per_run", 50))
        cands = cands[:limit]
        saved = 0
        for ci, c in enumerate(cands):
            _wait_if_task_paused(dbp, phase="discover", stage="save")
            old = es.get_channel(dbp, c["guild_number"])
            if old and old.get("status") in ("joined", "blocked"):
                es.upsert_channel(dbp, c)
                continue
            es.upsert_channel(dbp, {**c, "status": "candidate"})
            saved += 1
            _update_task_status(dbp, **{
                "matched": len(cands), "saved": saved, "progress": 57,
                "detail": f"写入候选频道 {saved}/{len(cands)}"})
        result = {
            "ok": True, "uin": acc["uin"], "keywords": kws,
            "scanned": len(raw_cands), "matched": len(cands), "saved": saved,
            "errors": errors[:10], "elapsed_s": round(time.time() - t0, 1),
        }
        _set_setting(dbp, "expand_last_discover_at", es.now_str())
        _update_task_status(dbp, **{
            "running": bool(_keep_running), "paused": is_task_paused(),
            "phase": "discover_done", "stage": "join_pending" if _keep_running else "done",
            "matched": len(cands), "saved": saved, "scanned": len(raw_cands),
            "progress": 58 if _keep_running else 100,
            "last_discover": result,
            "last": result if not _keep_running else _read_task_status(dbp).get("last"),
            "detail": f"发现完成：扫描 {len(raw_cands)}，达标 {len(cands)}，入库 {saved}",
            "finished_at": "" if _keep_running else es.now_str(), "error": "",
        })
        log.info("[expand] 发现完成：扫描 %s，达标 %s，入库 %s（账号 %s，%.1fs）",
                 len(raw_cands), len(cands), saved, acc["uin"], result["elapsed_s"])
        return result
    except Exception as e:
        _write_task_status(dbp, {
            "running": False, "paused": False, "phase": "discover_error",
            "error": str(e)[:300], "finished_at": es.now_str(),
            "progress": 0, "detail": "发现失败"})
        log.exception("[expand] 发现失败")
        return {"ok": False, "error": str(e)}
    finally:
        if acquired:
            _RUN_LOCK.release()

# ---------------- 自动加入 ----------------

def _eligible_accounts(app) -> list[dict]:
    dbp = _dbp(app)
    out = []
    for a in cfgmod.accounts(app.cfg):
        if not a.get("enabled"):
            continue
        uin = a["uin"]
        if _account_paused(dbp, uin):
            continue
        if _get_setting(dbp, f"login_{uin}", "") == "0":
            continue
        proxy = (a.get("proxy") or "").strip()
        if proxy and not browsemod.tcp_check_proxy(proxy, timeout=2.0)[0]:
            continue
        out.append(a)
    return out


def _join_page_state(page) -> dict:
    """读取频道页的加入状态：我的频道列表 / 可见的加入按钮 / 当前频道名。

    注意：侧栏始终有「未加入的频道」分组标题（里面会列其它未加入频道），
    不能用它是否出现在 body 里判断当前频道有没有加入。
    """
    try:
        return page.evaluate("""() => {
          const vis = e => {
            if (!e) return false;
            const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 &&
                   (e.offsetParent !== null || getComputedStyle(e).position === 'fixed');
          };
          const my = [...document.querySelectorAll('.my-guild-list .my-guild-item')]
            .map(e => (e.getAttribute('title') || '').trim()).filter(Boolean);
          const joins = [...document.querySelectorAll(
              '.join-guild-button,.top_title_join_btn')].filter(vis);
          return {
            title: (document.title || '').split('｜')[0].trim(),
            my: my,
            join_visible: joins.length > 0,
            join_text: joins.length ? (joins[0].innerText || '').trim() : '',
          };
        }""")
    except Exception:
        return {"title": "", "my": [], "join_visible": False, "join_text": ""}


def _is_joined_state(state: dict, name: str) -> bool:
    names = {x.strip() for x in (name, state.get("title")) if x and x.strip()}
    return any(t in names for t in (state.get("my") or []))


def _click_join_button(page) -> bool:
    """点页面上可见的「加入频道」按钮；直接 DOM click，避免预览/浮层拦截。"""
    try:
        return bool(page.evaluate("""() => {
          const vis = e => {
            const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 &&
                   (e.offsetParent !== null || getComputedStyle(e).position === 'fixed');
          };
          const b = [...document.querySelectorAll(
              '.join-guild-button,.top_title_join_btn')].find(vis);
          if (b) { b.click(); return true; }
          const t = [...document.querySelectorAll('div,span,button,a')].find(e =>
              vis(e) && e.children.length <= 1 &&
              (e.innerText || '').trim() === '加入频道');
          if (t) { t.click(); return true; }
          return false;
        }"""))
    except Exception:
        return False


def _click_confirm_dialog(page) -> None:
    """有的频道点加入后会弹确认框；只点弹窗里的确认/加入按钮。"""
    try:
        page.evaluate("""() => {
          const vis = e => {
            const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && e.offsetParent !== null;
          };
          const dlgs = [...document.querySelectorAll(
              '[class*=dialog],[class*=modal],[role=dialog]')].filter(vis);
          for (const d of dlgs) {
            const b = [...d.querySelectorAll('button,[class*=btn],[role=button]')].find(x =>
              vis(x) && /^(确认|确定|加入|确认加入|申请加入)$/.test((x.innerText || '').trim()));
            if (b) { b.click(); return; }
          }
        }""")
    except Exception:
        pass


def _visible_dialog_text(page) -> str:
    """返回当前可见弹窗（加入确认/回答问题提示等）的文字；无弹窗返回空串。"""
    try:
        vals = page.evaluate("""() => {
          const sel = ".g-dialog, .dialog, .modal, [role='dialog'], [class*='dialog']";
          const out = [];
          for (const e of document.querySelectorAll(sel)) {
            const t = (e.innerText || '').trim();
            if (!t || t.length > 500) continue;
            if (!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)) continue;
            out.push(t);
          }
          return out.slice(0, 8);
        }""")
        return "\n".join(str(x) for x in (vals or []) if x)
    except Exception:
        return ""


JOIN_ANSWER_BLOCK_RE = re.compile(r"正确回答问题|回答问题后|手机QQ打开链接|请使用最新版手机QQ")


def join_channel(app, account: dict, ch: dict) -> tuple[bool, str]:
    """用指定账号浏览器打开频道页并点「加入频道」。返回 (ok, detail)。"""
    dbp = _dbp(app)
    uin = account["uin"]
    gn = ch["guild_number"]
    lock = app.lock_for(uin)
    if not lock.acquire(timeout=1.5):
        return False, "浏览器被占用"
    pw = ctx = None
    try:
        hp = bool((app.cfg.get("browser") or {}).get("headless_publish", False))
        pw, ctx = browsemod.launch(
            app.cfg, headless=hp, offscreen=not hp,
            profile_dir=account["profile_dir"], uin=uin,
            proxy=account.get("proxy", ""))
        page = browsemod.first_page(ctx)
        url = ch.get("share_url") or f"https://pd.qq.com/g/{gn}"
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        # 等 SPA 渲染 + 水合（DOM 先出来，Vue 事件绑定要再等一会儿；
        # 太早点按钮没有任何请求，约 4.5s 仍常常没水合完）。
        state: dict = {}
        deadline = time.time() + 25
        while time.time() < deadline:
            page.wait_for_timeout(800)
            chk = detect_challenge(page)
            if chk:
                return False, f"风控校验:{chk}"
            state = _join_page_state(page)
            if state.get("my") or state.get("join_visible"):
                page.wait_for_timeout(2000)
                state = _join_page_state(page)
                break
        if state.get("join_visible") and JOIN_METHOD_BLOCK_RE.search(str(state.get("join_text") or "")):
            return False, f"发帖限制:加入方式需申请（{state.get('join_text')}）"
        name = str(ch.get("name") or state.get("title") or "").strip()
        # 加入前只按频道简介/名称判断显式限制；未加入时页面编辑器默认显示「暂无发帖权限」，
        # 不能据此把频道判定为无权限（加入并刷新后才能确认）。
        rr = detect_post_restriction(str(ch.get("description") or ""))
        if rr:
            return False, f"发帖限制:{rr}"
        if _is_joined_state(state, name):
            rr = _check_joined_post_permission(page, url)
            if rr:
                return False, f"发帖限制:{rr}"
            return True, "已是成员"
        last_detail = "找不到加入按钮"
        for attempt in range(1, 4):
            if page.locator("body").count() == 0:
                return False, "页面已关闭"
            state = _join_page_state(page)
            if _is_joined_state(state, name):
                rr = _check_joined_post_permission(page, url)
                if rr:
                    return False, f"发帖限制:{rr}"
                return True, "加入成功" if attempt > 1 else "已是成员"
            if not state.get("join_visible"):
                # 页面可能还没渲染完或按钮文案不同
                page.wait_for_timeout(1500)
                state = _join_page_state(page)
                if _is_joined_state(state, name):
                    return True, "已是成员"
            clicked = _click_join_button(page)
            if not clicked:
                last_detail = "找不到加入按钮"
                page.wait_for_timeout(2000)
                continue
            last_detail = "点击加入后未检测到加入成功"
            # 等我的频道列表更新 / 加入按钮消失
            for i in range(12):
                page.wait_for_timeout(800)
                chk = detect_challenge(page)
                if chk:
                    return False, f"风控校验:{chk}"
                dlg = _visible_dialog_text(page)
                if dlg and JOIN_ANSWER_BLOCK_RE.search(dlg):
                    # 需回答入群问题/手机 QQ 打开链接，桌面端无法自动加入
                    return False, "发帖限制:加入需回答问题（需手机QQ）"
                try:
                    body_now = page.inner_text("body")
                except Exception:
                    body_now = ""
                if re.search(r"申请加频道|发送验证消息.{0,10}(审核|管理员)|由管理员审核",
                             body_now or ""):
                    # 点加入后弹出「发送验证消息由管理员审核」，需人工审批，无法自动加入
                    return False, "发帖限制:加入需申请审核（需管理员审核）"
                if i == 1:
                    _click_confirm_dialog(page)
                state = _join_page_state(page)
                if _is_joined_state(state, name):
                    rr = _check_joined_post_permission(page, url)
                    if rr:
                        return False, f"发帖限制:{rr}"
                    return True, "加入成功"
                if not state.get("join_visible") and i >= 2:
                    # 按钮消失但列表可能还没刷新，再确认一次列表
                    page.wait_for_timeout(1000)
                    state = _join_page_state(page)
                    if _is_joined_state(state, name):
                        rr = _check_joined_post_permission(page, url)
                        if rr:
                            return False, f"发帖限制:{rr}"
                        return True, "加入成功"
                    if state.get("my"):
                        # 侧栏 “我的频道” 已加载但没有当前频道 -> 没加入成功
                        break
            # 没成功：再点一次（可能是水合未完成/瞬时失败）
            log.info("[expand] 账号 %s 加入 %s 第 %s 次点击未生效，重试",
                     uin, gn, attempt)
            page.wait_for_timeout(1500)
        return False, last_detail
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        if pw is not None:
            browsemod.close(pw, ctx)
        try:
            lock.release()
        except RuntimeError:
            pass


def run_auto_join(app, max_joins: int | None = None, _locked: bool = False) -> dict:
    """把 candidate 频道按账号每日上限自动加入。支持暂停与进度上报。"""
    acquired = False
    if not _locked:
        if not _RUN_LOCK.acquire(blocking=False):
            return {"ok": False, "error": "已有发现/加入任务在运行"}
        acquired = True
        _TASK_PAUSE.clear()
    dbp = _dbp(app)
    t0 = time.time()
    try:
        es.ensure_schema(dbp)
        exp_cfg = cfg_expand(app.cfg)
        max_per_day = int(exp_cfg.get("max_join_per_account_day", 3))
        max_acc_ch = int(exp_cfg.get("max_accounts_per_channel", 1))
        delay_cfg = exp_cfg.get("join_delay_seconds") or [20, 45]
        lo, hi = (float(delay_cfg[0]), float(delay_cfg[1])) if isinstance(delay_cfg, (list, tuple)) else (20, 45)
        accs = _eligible_accounts(app)
        if not accs:
            err = "没有可用账号"
            _write_task_status(dbp, {
                "running": False, "paused": False, "phase": "join_error",
                "error": err, "finished_at": es.now_str(), "progress": 100})
            return {"ok": False, "error": err}
        cands = [c for c in es.list_channels(dbp, status="candidate", include_disabled=False)]
        cands.sort(key=lambda c: (-int(c.get("score") or 0), int(c.get("member_count") or 0)))
        joined = 0
        failed = 0
        skipped = 0
        limit = len(cands) if max_joins is None else max(0, int(max_joins))
        total_c = len(cands)
        _update_task_status(dbp, **{
            "running": True, "paused": is_task_paused(), "phase": "join",
            "stage": "join", "started_at": es.now_str(), "error": "",
            "total": total_c, "index": 0, "current_channel": "",
            "current_guild": "", "joined": 0, "failed": 0, "skipped": 0,
            "progress": 60, "detail": f"准备自动加入 {total_c} 个候选频道…",
        })
        for idx, ch in enumerate(cands):
            _wait_if_task_paused(dbp, **{
                "phase": "join", "stage": "join", "index": idx,
                "current_channel": ch.get("name") or ch.get("guild_number") or ""})
            if joined + failed >= limit:
                break
            gn = ch["guild_number"]
            pct = 60 + int(39 * (idx / max(1, total_c)))
            _update_task_status(dbp, **{
                "phase": "join", "stage": "join", "index": idx + 1,
                "total": total_c, "current_channel": ch.get("name") or gn,
                "current_guild": gn, "joined": joined, "failed": failed,
                "skipped": skipped, "progress": pct,
                "detail": f"处理频道 {idx + 1}/{total_c}：{ch.get('name') or gn}",
            })
            rej = candidate_filter_reason(ch)
            if rej:
                # 库里的旧候选不符合当前规则：删除并拉黑，后续不再尝试
                try:
                    es.delete_channel(dbp, gn)
                except Exception:
                    log.exception("[expand] 删除不合格旧候选失败 %s", gn)
                log.info("[expand] 旧候选 %s（%s）不符合当前过滤规则（%s），已删除并拉黑",
                         gn, ch.get("name"), rej)
                skipped += 1
                _update_task_status(dbp, skipped=skipped)
                continue
            if es.channel_account_count(dbp, gn) >= max_acc_ch:
                skipped += 1
                _update_task_status(dbp, skipped=skipped)
                continue
            # 选今日加入未满、累计加入最少的账号；24h 内失败过的账号不重复申请同一频道
            day = es.now_str()[:10]
            recent_fail: set[str] = set()
            now_dt = datetime.now()
            for m in es.list_memberships(dbp, guild_number=gn):
                if str(m.get("state") or "") in ("failed", "blocked") and m.get("last_attempt_at"):
                    try:
                        if (now_dt - datetime.strptime(
                                str(m["last_attempt_at"]), "%Y-%m-%d %H:%M:%S")).total_seconds() < 86400:
                            recent_fail.add(str(m["account_uin"]))
                    except ValueError:
                        pass
            pool = []
            for a in accs:
                uin = a["uin"]
                if es.join_count_today(dbp, uin, day) >= max_per_day:
                    continue
                if uin in recent_fail:
                    continue
                if es.list_memberships(dbp, account_uin=uin, guild_number=gn, state="joined"):
                    continue
                pool.append((es.joined_account_count(dbp, uin), uin, a))
            if not pool:
                skipped += 1
                _update_task_status(dbp, skipped=skipped)
                continue
            pool.sort(key=lambda x: (x[0], x[1]))
            _, uin, acc = pool[0]
            _update_task_status(dbp, **{
                "stage": "join", "current_account": uin,
                "detail": f"账号 {uin} 加入频道 {ch.get('name') or gn}（{idx + 1}/{total_c}）"})
            # 若该账号今天已经加入别的频道，稍作间隔
            if es.join_count_today(dbp, uin, day) > 0:
                time.sleep(random.uniform(lo, hi))
            _wait_if_task_paused(dbp, phase="join", stage="join",
                                 current_channel=ch.get("name") or gn)
            ok, detail = join_channel(app, acc, ch)
            if ok:
                es.upsert_membership(dbp, uin, gn, "joined")
                es.update_channel(dbp, gn, status="joined", last_error="", fail_count=0)
                joined += 1
                log.info("[expand] 账号 %s 加入频道 %s（%s）：%s", uin, gn,
                         ch.get("name"), detail)
            else:
                failed += 1
                restricted = str(detail).startswith("发帖限制")
                blocked = (restricted or "风控校验" in detail or "验证码" in detail
                           or "频繁" in detail)
                es.upsert_membership(dbp, uin, gn, "blocked" if blocked else "failed", detail)
                no_perm = restricted and bool(re.search(
                    r"(暂无|没有|无|缺乏|不具备)(发帖|发布|发言)权限|无权在此(频道)?发帖|"
                    r"加入需回答问题|需手机QQ|加入需申请审核|需管理员审核|申请加频道",
                    str(detail)))
                if no_perm:
                    # 加入并刷新后仍无发帖权限，或加入必须回答问题/手机QQ（无法自动加入）：
                    # 直接删除频道 + 加入黑名单，避免再次发现/加入
                    try:
                        es.delete_channel(dbp, gn)
                    except Exception:
                        log.exception("[expand] 删除无发帖权限/不可加入频道失败 %s", gn)
                    log.warning("[expand] 频道 %s（%s）无发帖权限或无法自动加入，已删除并拉黑：%s",
                                gn, ch.get("name"), detail)
                elif restricted:
                    # 其他发帖受限（如临时禁言/加入时长限制）拉黑禁用，后续自动加入/排期都不会再选它
                    es.update_channel(dbp, gn, status="blocked", disabled=1,
                                      fail_count=int(ch.get("fail_count") or 0) + 1,
                                      last_error=detail[:300])
                else:
                    es.update_channel(dbp, gn, fail_count=int(ch.get("fail_count") or 0) + 1,
                                      last_error=detail[:300])
                if blocked and not restricted:
                    _pause_account(dbp, uin, 1.0, detail)
                log.warning("[expand] 账号 %s 加入频道 %s 失败：%s", uin, gn, detail)
                time.sleep(random.uniform(min(2.0, lo), min(5.0, hi)))
            _update_task_status(dbp, **{
                "joined": joined, "failed": failed, "skipped": skipped,
                "progress": min(99, 60 + int(39 * ((idx + 1) / max(1, total_c)))),
                "detail": f"已处理 {idx + 1}/{total_c}：成功 {joined}，失败 {failed}，跳过 {skipped}",
            })
        result = {"ok": True, "candidates": total_c, "joined": joined,
                  "failed": failed, "skipped": skipped,
                  "elapsed_s": round(time.time() - t0, 1)}
        _update_task_status(dbp, **{
            "running": False, "paused": False, "phase": "join_done", "stage": "done",
            "last": result, "progress": 100, "finished_at": es.now_str(),
            "error": "", "detail": f"自动加入完成：成功 {joined}，失败 {failed}，跳过 {skipped}",
        })
        log.info("[expand] 自动加入完成：成功 %s 失败 %s 跳过 %s", joined, failed, skipped)
        return result
    except Exception as e:
        _write_task_status(dbp, {
            "running": False, "paused": False, "phase": "join_error",
            "error": str(e)[:300], "finished_at": es.now_str(),
            "progress": 100, "detail": "自动加入失败"})
        log.exception("[expand] 自动加入失败")
        return {"ok": False, "error": str(e)}
    finally:
        if acquired:
            _RUN_LOCK.release()

def run_discover_and_join(app, keywords: list[str] | None = None) -> dict:
    """一次完整任务：发现 → 过滤 → 自动加入全程持有 _RUN_LOCK，页面切换不打断。"""
    if not _RUN_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "已有发现/加入任务在运行"}
    _TASK_PAUSE.clear()
    dbp = _dbp(app)
    try:
        _update_task_status(dbp, **{
            "running": True, "paused": False, "phase": "discover",
            "stage": "starting", "progress": 0, "detail": "任务启动…",
            "started_at": es.now_str(), "error": "",
            "keyword_index": 0, "scanned": 0, "matched": 0, "saved": 0,
            "joined": 0, "failed": 0, "skipped": 0,
        })
        r1 = run_discover(app, keywords=keywords, _locked=True, _keep_running=True)
        if not r1.get("ok"):
            return r1
        r2 = run_auto_join(app, _locked=True)
        return {"ok": True, "discover": r1, "join": r2}
    except Exception as e:
        _write_task_status(dbp, {
            "running": False, "paused": False, "phase": "task_error",
            "error": str(e)[:300], "finished_at": es.now_str(),
            "progress": 100, "detail": "任务失败"})
        log.exception("[expand] 发现并加入任务异常")
        return {"ok": False, "error": str(e)}
    finally:
        _TASK_PAUSE.clear()
        try:
            _RUN_LOCK.release()
        except RuntimeError:
            pass


# ---------------- 内容复用 + 发布 ----------------

def _valid_image_files(post: dict) -> list[str]:
    try:
        media = post.get("local_media") or "[]"
        if isinstance(media, str):
            media = json.loads(media)
    except Exception:
        media = []
    out = []
    exts = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
    for p in media or []:
        if not p:
            continue
        path = Path(p)
        if path.suffix.lower() not in exts:
            continue
        try:
            if path.is_file() and path.stat().st_size >= 4096:
                out.append(str(p))
        except OSError:
            continue
    return out


def _has_video_media(post: dict) -> bool:
    try:
        media = post.get("local_media") or "[]"
        if isinstance(media, str):
            media = json.loads(media)
    except Exception:
        media = []
    vids = (".mp4", ".avi", ".mkv", ".mov", ".wmv")
    return any(str(p).lower().endswith(vids) for p in (media or []) if p)


POOL_SEED_KEY = "post_pool_seeded_v1"



def attach_job_media(job: dict) -> dict:
    """给扩展任务补上帖子本地图片路径（排期卡片预览/详情用）。

    扩展排期与已发布记录都把引流图显示在图片列表最后（与真正发布时追加一致）。
    """
    if not isinstance(job, dict):
        return job
    raw = job.get("post_media") or "[]"
    try:
        imgs = _valid_image_files({"local_media": raw})
    except Exception:
        imgs = []
    if str(job.get("status") or "") in ("scheduled", "publishing", "published"):
        trailer = trailer_image_path()
        if trailer:
            try:
                tp = Path(trailer)
                imgs = [x for x in imgs if Path(str(x)).resolve() != tp]
            except OSError:
                pass
            max_n = 9
            if len(imgs) >= max_n:
                imgs = imgs[:max_n - 1]
            imgs.append(trailer)
    job["media_paths"] = imgs
    job["thumb_path"] = imgs[0] if imgs else ""
    job["image_count"] = len(imgs)
    return job

def ensure_pool_seeded(db_path: str) -> int:
    """「已通过」列表不再把历史全部帖子自动灌入，只保留发布台/扩展里显式通过的帖子。

    老库已经写过 post_pool_seeded_v1=1 的不会重复灌；新库也只是打标记，
    之后由 Store.approve / Store.mark_published 或手动「标记已通过」逐步加入。
    """
    es.ensure_schema(db_path)
    if _get_setting(db_path, POOL_SEED_KEY, "") == "1":
        return 0
    _set_setting(db_path, POOL_SEED_KEY, "1")
    log.info("[expand] 已通过列表从空开始，等待发布台通过/手动标记帖子")
    return 0


def pool_list(db_path: str, q: str = "", limit: int = 500) -> list[dict]:
    """帖子池列表（带扩展发布统计、可用性判断），供 /expand 和发布台共用。"""
    ensure_pool_seeded(db_path)
    out = []
    for r in es.pool_rows(db_path, q=q, limit=limit):
        imgs = _valid_image_files(r)
        vid = _has_video_media(r)
        text = str(r.get("text") or r.get("title") or "").strip()
        violation = bool(int(r.get("violation") or 0))
        eligible = bool(imgs) and not vid and not violation
        if violation:
            why = "该帖子已被平台标记违规"
        elif vid:
            why = "带视频，扩展只发纯图文"
        elif not imgs:
            why = "没有有效本地图片"
        else:
            why = ""
        out.append({
            "id": int(r["id"]),
            "status": r.get("status") or "",
            "title": r.get("title") or "",
            "text": text[:240],
            "excerpt": " ".join(text.split())[:80] or "(无正文)",
            "author": r.get("author") or "",
            "source_guild": r.get("source_guild") or "",
            "image_count": len(imgs),
            "thumb_path": imgs[0] if imgs else "",
            "has_video": vid,
            "violation": violation,
            "violation_reason": r.get("violation_reason") or "",
            "violation_at": r.get("violation_at") or "",
            "violation_source": r.get("violation_source") or "",
            "eligible": eligible,
            "ineligible_reason": why,
            "added_at": r.get("added_at") or "",
            "added_by": r.get("added_by") or "",
            "expand_jobs": int(r.get("expand_jobs") or 0),
            "expand_published": int(r.get("expand_published") or 0),
            "expand_channels": int(r.get("expand_channels") or 0),
            "last_expand_at": r.get("last_expand_at") or "",
            "scheduled_at": r.get("scheduled_at") or "",
            "published_at": r.get("published_at") or "",
            "created_at": r.get("created_at") or "",
        })
    return out


def pool_candidates(db_path: str, q: str = "", limit: int = 100) -> list[dict]:
    """内容库里还没进帖子池、可加入池子的图文帖。"""
    ensure_pool_seeded(db_path)
    out = []
    for r in es.pool_candidate_rows(db_path, q=q, limit=limit):
        d = dict(r)
        if _has_video_media(d):
            continue
        imgs = _valid_image_files(d)
        if not imgs:
            continue
        text = str(d.get("text") or d.get("title") or "").strip()
        out.append({
            "id": int(d["id"]),
            "status": d.get("status") or "",
            "title": d.get("title") or "",
            "excerpt": " ".join(text.split())[:80] or "(无正文)",
            "author": d.get("author") or "",
            "source_guild": d.get("source_guild") or "",
            "image_count": len(imgs),
            "thumb_path": imgs[0],
            "created_at": d.get("created_at") or "",
            "scheduled_at": d.get("scheduled_at") or "",
            "published_at": d.get("published_at") or "",
            "violation": bool(int(d.get("violation") or 0)),
            "violation_reason": d.get("violation_reason") or "",
            "violation_at": d.get("violation_at") or "",
            "violation_source": d.get("violation_source") or "",
        })
    return out


def pick_content_post(db_path: str, channel: str, limit: int = 60) -> dict | None:
    """从共享帖子池挑选可用图文帖：按已用于扩展次数升序 + 随机。

    - 只从 post_pool（发布台与频道扩展共用）里选；
    - 只选纯图文帖（至少 1 张有效本地图片，带视频的跳过）；
    - 同一帖子不在同一频道重复发。
    """
    ensure_pool_seeded(db_path)
    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        # 共享素材池：post_pool 里的 approved / 主频道 scheduled / published 帖子都可复用；
        # 同一帖子只要已被扩展排期/发布占用，就不再分给其它扩展频道（每条素材扩展只用一次）。
        rows = conn.execute(
            "SELECT p.* FROM posts p JOIN post_pool pp ON pp.post_id=p.id "
            "WHERE p.status IN ('approved','scheduled','published') "
            "AND COALESCE(p.violation,0)=0 "
            "AND p.local_media IS NOT NULL AND p.local_media<>'' AND p.local_media<>'[]' "
            "AND NOT EXISTS (SELECT 1 FROM expand_jobs ej WHERE ej.post_id=p.id "
            "AND ej.status IN ('scheduled','publishing','published')) "
            "AND NOT EXISTS (SELECT 1 FROM expand_jobs ej WHERE ej.guild_number=? "
            "AND ej.post_id=p.id) "
            "ORDER BY (SELECT COUNT(*) FROM expand_jobs ej2 WHERE ej2.post_id=p.id) ASC, "
            "p.created_ts ASC, p.id ASC LIMIT ?", (str(channel), int(limit))).fetchall()
    finally:
        conn.close()
    for r in rows:
        d = dict(r)
        if _has_video_media(d):
            continue
        if _valid_image_files(d):
            return d
    return None


def _target_cfg(cfg: dict, ch: dict) -> dict:
    t = dict(cfg.get("target") or {})
    t["guild_number"] = ch["guild_number"]
    t["guild_id"] = ch.get("guild_id") or t.get("guild_id") or ""
    t["share_url"] = ch.get("share_url") or f"https://pd.qq.com/g/{ch['guild_number']}"
    # 新频道常要求「发表至版块（必选）」；配置了 target_section 就按它选，
    # 留空由 publisher._choose_section 自动挑一个分享/美图类版块。
    t["section"] = str(cfg_expand(cfg).get("target_section") or "")
    return {**cfg, "target": t}


def _sched_day_window(d: datetime, ws: str, we: str) -> tuple[datetime, datetime]:
    sh, sm = _parse_hhmm(ws, "12:30")
    eh, em = _parse_hhmm(we, "00:00")
    start = d.replace(hour=sh, minute=sm, second=0, microsecond=0)
    if eh == 0 and em == 0:
        # 结束 00:00 表示当天午夜结束：最后一秒 23:59:59，不跨到次日日期
        end = (d.replace(hour=0, minute=0, second=0, microsecond=0)
               + timedelta(days=1) - timedelta(seconds=1))
        return start, end
    end = d.replace(hour=eh, minute=em, second=0, microsecond=0)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _sched_job_invalid(dbp: str, job: dict, acc_map: dict, acc_channels: dict,
                       store) -> str:
    uin = str(job.get("account_uin") or "")
    gn = str(job.get("guild_number") or "")
    if uin not in acc_map:
        return "账号已停用或不存在"
    if not any(str(c.get("guild_number")) == gn for c in acc_channels.get(uin, [])):
        return "账号未加入该频道或频道已禁用"
    if not es.list_memberships(dbp, account_uin=uin, guild_number=gn, state="joined"):
        return "账号未加入该频道"
    try:
        post = store.get(int(job.get("post_id") or 0))
    except Exception:
        post = None
    if not post:
        return "帖子不存在"
    if str(post.get("status") or "") in ("deleted", "rejected", "deleting"):
        return "帖子已删除/跳过"
    if _has_video_media(post) or not _valid_image_files(post):
        return "帖子无有效图文"
    return ""


def _rebalance_scheduled_channels(dbp: str, acc_channels: dict) -> int:
    """把每个账号的 scheduled 扩展任务在其已加入频道之间平铺（非钉住任务可改频道）。

    只在频道冷却为 0 / 目标频道可用时移动；移动保留原 scheduled_at/account_uin，
    不影响每日额度/时间间隔，只改变 guild_number。每个账号内部按轮转最小计数分配，
    幂等（重复调用不会再移动）。
    """
    import sqlite3
    conn = sqlite3.connect(str(dbp), timeout=15)
    conn.row_factory = sqlite3.Row
    moved = 0
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id,post_id,account_uin,guild_number,pinned,scheduled_at "
            "FROM expand_jobs WHERE status='scheduled' "
            "ORDER BY scheduled_at ASC, id ASC").fetchall()]
        by_acc: dict[str, list[dict]] = {}
        for r in rows:
            by_acc.setdefault(str(r.get("account_uin") or ""), []).append(r)
        for uin, jobs in by_acc.items():
            chans = [str((c or {}).get("guild_number") or "")
                     for c in (acc_channels.get(uin) or [])]
            chans = [g for g in dict.fromkeys(chans) if g]
            if len(chans) < 2:
                continue
            counts = {g: 0 for g in chans}
            for j in jobs:
                if int(j.get("pinned") or 0):
                    g = str(j.get("guild_number") or "")
                    if g in counts:
                        counts[g] += 1
            # 保持当前频道若它已经是最小计数，避免无意义来回移动
            for j in jobs:
                if int(j.get("pinned") or 0):
                    continue
                cur = str(j.get("guild_number") or "")
                min_c = min(counts.get(g, 0) for g in chans)
                if counts.get(cur, 10 ** 9) == min_c:
                    target = cur
                else:
                    cands = [g for g in chans if counts.get(g, 0) == min_c]
                    cands.sort(key=lambda g: (es.channel_last_delivery(dbp, g), g))
                    target = cands[0] if cands else cur
                if not target or target == cur:
                    if cur in counts:
                        counts[cur] += 1
                    continue
                # 目标频道同帖冲突检查（极少见，跳过）
                conflict = conn.execute(
                    "SELECT 1 FROM expand_jobs WHERE post_id=? AND guild_number=? AND id<>?",
                    (int(j["post_id"]), target, int(j["id"]))).fetchone()
                if conflict:
                    if cur in counts:
                        counts[cur] += 1
                    continue
                try:
                    conn.execute(
                        "UPDATE expand_jobs SET guild_number=?, updated_at=? WHERE id=?",
                        (target, es.now_str(), int(j["id"])))
                    moved += 1
                    counts[target] = counts.get(target, 0) + 1
                except Exception:
                    if cur in counts:
                        counts[cur] += 1
        if moved:
            conn.commit()
            log.info("[expand] 扩展排期频道平铺：移动 %s 条排期到较少频道", moved)
        return moved
    finally:
        conn.close()


def plan_schedule(app, now: datetime | None = None, days: int | None = None) -> dict:
    """给频道扩展生成/重排未来排期（参考发布台的频率与风控约束）。

    约束：
    - 只在配置窗口内发（默认 12:30–00:00，到当天午夜结束）；
    - 同一账号所有帖子（主频道 + 扩展）间隔：max(扩展间隔, 账号 gap, 主频道避让)；
    - 主频道发帖前后 main_guard_minutes 内不排扩展帖；
    - 与主频道每天并行：扩展每号每天 max_per_account_day 条（默认 3），
       每号每日额度独立于主频道 max_per_day（respect_account_cap=false）；
    - 所有账号每日扩展总量 = 启用账号数 × 每号每日额度（4×2=8 条/天）；
    - 库存天数 inventory_days（默认 3）→ 库存目标 = 3 天 × 8 条 = 24 条；
    - 时间避开主频道前后 main_guard_minutes，同账号扩展间隔 gap；
    - 账号暂停/掉线/代理不可用/认证过期不排；已排期任务逾期或冲突自动重排。
    """
    if not _SCHED_LOCK.acquire(blocking=False):
        return {"ok": False, "skipped": "busy"}
    dbp = _dbp(app)
    try:
        if not is_enabled(app.cfg, dbp) or is_paused(dbp):
            return {"ok": False, "skipped": "disabled"}
        es.ensure_schema(dbp)
        ensure_pool_seeded(dbp)
        exp_cfg = cfg_expand(app.cfg)
        sc = sched_cfg(app.cfg, dbp)
        if not sc.get("enabled", True):
            return {"ok": False, "skipped": "schedule_disabled"}
        now = now or datetime.now()
        inv_days = max(1, min(30, int(sc.get("inventory_days", 3) or 3)))
        # 排期窗口 = 库存天数 + 2 天缓冲（今天临近结束时仍能把 3 天库存排满）
        lookahead = max(inv_days + 2, int(days or 0))
        w = sc.get("window") or ["12:30", "00:00"]
        win_s, win_e = (str(w[0]), str(w[1])) if len(w) >= 2 else ("12:30", "00:00")
        lead = timedelta(minutes=max(0, int(sc.get("min_lead_minutes", 3))))
        grace = timedelta(minutes=max(0, int(sc.get("stale_grace_minutes", 15))))
        gap_base = max(int(sc.get("gap_minutes", 120)),
                       int(exp_cfg.get("min_post_gap_minutes", 60)))
        jitter = max(0, int(sc.get("jitter_minutes", 20)))
        main_guard = max(0, int(sc.get("main_guard_minutes", 60)))
        guard_sec = main_guard * 60 + (60 if main_guard else 0)
        # 每号每天 2 条（含同频道），频道冷却不再阻断每日额度；仅保留账号间隔/主频道避让。
        cooldown_sec = 0
        max_total_day = max(1, int(sc.get("max_total_per_day", 12)))
        _all_accs_early = [str(a.get("uin")) for a in cfgmod.accounts(app.cfg) if a.get("enabled")]
        _lim_all = account_limits(app.cfg, dbp, sc, _all_accs_early)
        default_per_acc = default_account_limit(app.cfg, sc)
        max_per_acc = default_per_acc
        limits = dict(_lim_all)
        respect_cap = bool(sc.get("respect_account_cap", False))
        import random
        import sqlite3
        from .store import Store
        store = Store(dbp)
        try:
            accounts = [a for a in cfgmod.accounts(app.cfg) if a.get("enabled")]
            acc_map = {a["uin"]: a for a in accounts}
            win_main = opday.win_strings(app.cfg)

            def gap_sec_for(u: str) -> int:
                a0 = acc_map.get(u) or {}
                return max(gap_base, int(a0.get("gap_minutes") or 60)) * 60

            def base_eligible(a: dict) -> bool:
                uin = a["uin"]
                if _account_paused(dbp, uin):
                    return False
                if _get_setting(dbp, f"login_{uin}", "") == "0":
                    return False
                exp_ts = browsemod.auth_expiry(uin)
                if exp_ts and exp_ts < time.time():
                    return False
                proxy = (a.get("proxy") or "").strip()
                if proxy and not browsemod.tcp_check_proxy(proxy, timeout=1.5)[0]:
                    return False
                return True

            eligible = {a["uin"]: base_eligible(a) for a in accounts}
            acc_channels = {a["uin"]: es.joined_channels_for_account(dbp, a["uin"])
                            for a in accounts}
            active_uins = [a["uin"] for a in accounts
                           if eligible.get(a["uin"]) and acc_channels.get(a["uin"])]
            active_accs = len(active_uins)
            daily_total = (max(1, min(max_total_day,
                                       sum(limits.get(u, default_per_acc) for u in active_uins)))
                           if active_accs else 0)
            inventory_target = inv_days * daily_total
            inv_acc_cap = {u: inv_days * int(limits.get(u, default_per_acc))
                           for u in acc_map}
            if not active_uins or daily_total <= 0:
                # 代理未起/账号全部暂不可用（常见于开机时 Clash 还没监听）：
                # 绝不能把已有排期当成「超出库存」全部释放，直接跳过本次排期。
                log.warning("[expand] 排期跳过：当前没有可用账号（代理/登录态未就绪）")
                return {"ok": False, "skipped": "no_eligible_accounts"}

            # 主频道排期/已发时间 + 每日已占用条数
            main_times: dict[str, list[datetime]] = {u: [] for u in acc_map}
            rows = store.conn.execute(
                "SELECT account_uin, scheduled_at, published_at FROM posts "
                "WHERE status IN ('scheduled','publishing','published') "
                "AND account_uin IS NOT NULL AND account_uin<>''").fetchall()
            for r in rows:
                u = str(r["account_uin"] or "")
                if u not in main_times:
                    continue
                for fld in ("scheduled_at", "published_at"):
                    dt = _parse_local(r[fld])
                    if dt:
                        main_times[u].append(dt)
            main_counts: dict[tuple[str, str], int] = {}

            def get_main_count(u: str, ds: str) -> int:
                key = (u, ds)
                if key not in main_counts:
                    try:
                        main_counts[key] = int(store.count_day(ds, u, window=win_main))
                    except Exception:
                        main_counts[key] = 0
                return main_counts[key]

            exp_times: dict[str, list[datetime]] = {u: [] for u in acc_map}
            cool_times: dict[tuple[str, str], list[datetime]] = {}
            daily_exp_acc: dict[tuple[str, str], int] = {}
            daily_exp_all: dict[str, int] = {}

            def op_ds(t: datetime) -> str:
                return opday.op_day_str(t, *win_main)

            def add_busy(job: dict, t: datetime | None) -> None:
                if t is None:
                    return
                u = str(job.get("account_uin") or "")
                gn = str(job.get("guild_number") or "")
                if u in exp_times:
                    exp_times[u].append(t)
                if u and gn:
                    cool_times.setdefault((u, gn), []).append(t)
                ds = op_ds(t)
                daily_exp_acc[(u, ds)] = daily_exp_acc.get((u, ds), 0) + 1
                daily_exp_all[ds] = daily_exp_all.get(ds, 0) + 1

            def day_caps_ok(u: str, t: datetime) -> bool:
                ds = op_ds(t)
                if daily_exp_acc.get((u, ds), 0) >= int(limits.get(u, default_per_acc)):
                    return False
                if daily_exp_all.get(ds, 0) >= max_total_day:
                    return False
                if respect_cap:
                    a = acc_map.get(u) or {}
                    cap = int(a.get("max_per_day") or 0)
                    if cap and get_main_count(u, ds) + daily_exp_acc.get((u, ds), 0) >= cap:
                        return False
                return True

            def next_free_for_account(u: str, t: datetime, end: datetime) -> datetime | None:
                a = acc_map.get(u) or {}
                gap_sec = max(gap_base, int(a.get("gap_minutes") or 60)) * 60
                for _ in range(250):
                    if t > end:
                        return None
                    pu = _account_pause_until(dbp, u)
                    if pu and t.timestamp() <= pu:
                        t = datetime.fromtimestamp(pu) + timedelta(seconds=2)
                        continue
                    conflicts: list[datetime] = []
                    for et in exp_times.get(u, []):
                        if abs((t - et).total_seconds()) < gap_sec:
                            conflicts.append(et + timedelta(seconds=gap_sec))
                    mc = main_conflict(u, t)
                    if mc is not None:
                        conflicts.append(mc)
                    if conflicts:
                        t = max(conflicts).replace(microsecond=0)
                        continue
                    return t.replace(microsecond=0)
                return None

            def main_conflict(u: str, t: datetime) -> datetime | None:
                """扩展与主频道同一账号的时间冲突检查。

                主频道已发/已排时间往前/往后都至少避开 guard；对已经过去的主频道发布时间
                还要满足账号最小间隔 gap（与 _account_ready_for_post 的 gap 判断一致），
                否则排出来的任务到期会因 gap/main_guard 被跳过而显示逾期。
                """
                gap_s = gap_sec_for(u)
                need = max(guard_sec, gap_s)
                for mt in main_times.get(u, []):
                    if abs((t - mt).total_seconds()) < need:
                        return mt + timedelta(seconds=need)
                return None

            def earliest_after_cooldown(u: str, gn: str, t: datetime) -> datetime:
                if cooldown_sec <= 0:
                    return t
                ts = cool_times.get((u, gn)) or []
                if not ts:
                    return t
                latest = max(ts)
                needed = latest + timedelta(seconds=cooldown_sec)
                return max(t, needed)

            all_jobs = es.list_jobs(dbp, limit=3000)
            for j in all_jobs:
                if j.get("status") in ("published", "publishing"):
                    t = (_parse_local(j.get("published_at"))
                         or _parse_local(j.get("scheduled_at")))
                    add_busy(j, t)

            scheduled = [j for j in all_jobs if j.get("status") == "scheduled"]
            scheduled.sort(key=lambda x: (str(x.get("scheduled_at") or ""),
                                          int(x.get("id") or 0)))
            horizon_end_date = now.date() + timedelta(days=lookahead - 1)
            reflow: list[dict] = []
            failed = 0
            kept = 0
            dropped = 0
            inv_count: dict[str, int] = {u: 0 for u in acc_map}
            inv_total = 0

            for j in scheduled:
                why = _sched_job_invalid(dbp, j, acc_map, acc_channels, store)
                if why.startswith("账号未加入该频道"):
                    # 原频道被禁用/拉黑/移除：同账号改派到其它可用频道，避免排期变失败
                    _u0 = str(j.get("account_uin") or "")
                    _g0 = str(j.get("guild_number") or "")
                    _alts = [str(c["guild_number"]) for c in (acc_channels.get(_u0) or [])
                             if str(c["guild_number"]) != _g0]
                    if _alts:
                        import sqlite3 as _sq
                        _c2 = _sq.connect(dbp, timeout=10)
                        _c2.row_factory = _sq.Row
                        try:
                            _cnt = {str(r["guild_number"]): int(r["n"] or 0) for r in _c2.execute(
                                "SELECT guild_number, COUNT(*) n FROM expand_jobs "
                                "WHERE status='scheduled' AND account_uin=? GROUP BY guild_number",
                                (_u0,))}
                            _used = {str(r["guild_number"]) for r in _c2.execute(
                                "SELECT guild_number FROM expand_jobs WHERE post_id=? AND guild_number IN (%s)"
                                % ",".join("?" * len(_alts)),
                                [int(j.get("post_id") or 0)] + _alts)}
                        finally:
                            _c2.close()
                        _cands = [g for g in _alts if g not in _used]
                        _cands.sort(key=lambda g: (_cnt.get(g, 0), g))
                        for _g in _cands:
                            try:
                                es.update_job(dbp, j["id"], guild_number=_g, last_error="")
                            except Exception:
                                continue
                            log.info("[expand] 排期 job=%s 原频道 %s 不可用，改派到 %s",
                                     j["id"], _g0, _g)
                            j["guild_number"] = _g
                            why = _sched_job_invalid(dbp, j, acc_map, acc_channels, store)
                            break
                        else:
                            why = "账号未加入该频道或频道已禁用"
                if why:
                    es.update_job(dbp, j["id"], status="failed", last_error=why)
                    failed += 1
                    continue
                uin = str(j.get("account_uin") or "")
                gn = str(j.get("guild_number") or "")
                t = _parse_local(j.get("scheduled_at"))
                if not eligible.get(uin, False):
                    # 账号暂时不可用（代理未监听/登录检测中）：保留它的排期，不重排也不释放；
                    # 等账号恢复后后续 plan_schedule 再统一检查。
                    if t is not None:
                        add_busy(j, t)
                        inv_count[uin] = inv_count.get(uin, 0) + 1
                        inv_total += 1
                    kept += 1
                    continue
                in_horizon = bool(t is not None and t.date() <= horizon_end_date)
                # 手动编辑过时间/内容的排期（pinned=1）：只要时间还没过就严格保留。
                if int(j.get("pinned") or 0) and t is not None and t >= now - grace:
                    add_busy(j, t)
                    inv_count[uin] = inv_count.get(uin, 0) + 1
                    inv_total += 1
                    kept += 1
                    continue
                ok = bool(in_horizon and t is not None and t >= now - grace
                          and eligible.get(uin, False)
                          and inv_total < inventory_target
                          and inv_count.get(uin, 0) < inv_acc_cap.get(uin, inv_days * default_per_acc)
                          and day_caps_ok(uin, t))
                if ok:
                    a = acc_map.get(uin) or {}
                    gap_sec = max(gap_base, int(a.get("gap_minutes") or 60)) * 60
                    if any(abs((t - et).total_seconds()) < gap_sec
                           for et in exp_times.get(uin, [])):
                        ok = False
                    elif main_conflict(uin, t) is not None:
                        ok = False
                    elif cooldown_sec and any(
                            abs((t - ct).total_seconds()) < cooldown_sec
                            for ct in cool_times.get((uin, gn), [])):
                        ok = False
                if ok:
                    add_busy(j, t)
                    inv_count[uin] = inv_count.get(uin, 0) + 1
                    inv_total += 1
                    kept += 1
                else:
                    reflow.append(j)

            rescheduled = 0
            for j in reflow:
                uin = str(j.get("account_uin") or "")
                gn = str(j.get("guild_number") or "")
                # 超出总库存目标或该号库存上限：释放回共享已通过池
                if (inv_total >= inventory_target
                        or inv_count.get(uin, 0) >= inv_acc_cap.get(uin, inv_days * default_per_acc)):
                    if es.delete_job(dbp, j["id"]):
                        dropped += 1
                    continue
                found: datetime | None = None
                d = now.date()
                while d <= horizon_end_date and not found:
                    ws_d, we_d = _sched_day_window(datetime.combine(d, datetime.min.time()),
                                                   win_s, win_e)
                    start = max(ws_d, now + lead, earliest_after_cooldown(uin, gn, ws_d))
                    if start <= we_d:
                        t = next_free_for_account(uin, start, we_d)
                        if t is not None and day_caps_ok(uin, t):
                            found = t
                    d += timedelta(days=1)
                if found is None:
                    # 库存窗口内排不下就释放回共享已通过池，不再卡成 failed 占用
                    if es.delete_job(dbp, j["id"]):
                        dropped += 1
                    continue
                es.update_job(dbp, j["id"], scheduled_at=found.strftime("%Y-%m-%d %H:%M:%S"),
                              last_error="")
                add_busy(j, found)
                inv_count[uin] = inv_count.get(uin, 0) + 1
                inv_total += 1
                rescheduled += 1
                log.info("[expand] 重排 job=%s post=%s -> %s(%s，账号 %s) @ %s",
                         j["id"], j.get("post_id"), j.get("guild_name") or gn, gn,
                         uin, found.strftime("%m-%d %H:%M"))

            created = 0
            base_date = now.date()
            today_s = base_date.isoformat()
            # 每账号/频道当前排期数（用于新排期平铺到所有已加入频道）
            chan_job_counts: dict[tuple[str, str], int] = {}
            try:
                _cc = sqlite3.connect(dbp, timeout=15)
                try:
                    for _r in _cc.execute(
                            "SELECT account_uin,guild_number,COUNT(*) n FROM expand_jobs "
                            "WHERE status='scheduled' GROUP BY account_uin,guild_number"):
                        chan_job_counts[(str(_r[0] or ""), str(_r[1] or ""))] = int(_r[2] or 0)
                finally:
                    _cc.close()
            except Exception:
                chan_job_counts = {}
            for off in range(lookahead):
                d = base_date + timedelta(days=off)
                is_today = (off == 0)
                ws_d, we_d = _sched_day_window(datetime.combine(d, datetime.min.time()),
                                               win_s, win_e)
                if we_d <= now:
                    continue
                uins = [a["uin"] for a in accounts
                        if eligible.get(a["uin"]) and acc_channels.get(a["uin"])]
                if not uins:
                    continue
                shift = d.toordinal() % len(uins)
                order = uins[shift:] + uins[:shift]
                for idx, uin in enumerate(order):
                    # 今天优先：即使整体库存/单号库存已满，也先补满今天剩余的合法时段
                    # （每日额度/间隔/主频道避让仍严格生效），随后回收最晚的未来排期。
                    if not is_today and inv_total >= inventory_target:
                        break
                    if not is_today and inv_count.get(uin, 0) >= inv_acc_cap.get(uin, inv_days * default_per_acc):
                        continue
                    chans = list(acc_channels.get(uin) or [])
                    if not chans:
                        continue
                    account_offset = timedelta(minutes=min(15, idx * 5))
                    # 今天从 now+lead 起排；未来日期必须从窗口起点（12:30）起排，
                    # 否则会把每天的 12:30–15:00 时段全部丢掉，导致只能排 48/60。
                    base_start = max(ws_d, now + lead) if is_today else ws_d
                    day_start = base_start + account_offset
                    if day_start > we_d:
                        continue
                    # 每天该账号最多安排 limits[uin] 条（默认 3 条/号/天，可在账号额度表单独改）
                    acc_limit = int(limits.get(uin, default_per_acc))
                    for _ in range(acc_limit):
                        if not is_today and inv_total >= inventory_target:
                            break
                        if not is_today and inv_count.get(uin, 0) >= inv_acc_cap.get(uin, inv_days * default_per_acc):
                            break
                        placed = False
                        # 每次选「该账号排期最少、最近最久没发」的频道：新加入频道会优先拿到帖子
                        chans_sorted = sorted(
                            chans,
                            key=lambda c: (
                                chan_job_counts.get((uin, str(c["guild_number"])), 0),
                                es.channel_last_delivery(dbp, str(c["guild_number"])),
                                str(c["guild_number"]),
                            ))
                        for ch in chans_sorted:
                            gn = str(ch["guild_number"])
                            earliest = earliest_after_cooldown(uin, gn, day_start)
                            if earliest > we_d:
                                continue
                            t = next_free_for_account(uin, earliest, we_d)
                            if t is None or not day_caps_ok(uin, t):
                                continue
                            post = pick_content_post(dbp, gn)
                            if not post:
                                continue
                            jid = es.create_job(dbp, int(post["id"]), gn, uin,
                                                scheduled_at=t.strftime("%Y-%m-%d %H:%M:%S"))
                            if not jid:
                                continue
                            job = es.get_job(dbp, jid) or {}
                            add_busy(job or {"account_uin": uin, "guild_number": gn}, t)
                            chan_job_counts[(uin, gn)] = chan_job_counts.get((uin, gn), 0) + 1
                            inv_count[uin] = inv_count.get(uin, 0) + 1
                            inv_total += 1
                            created += 1
                            placed = True
                            log.info("[expand] 排期 job=%s post=%s -> 频道 %s（%s，账号 %s）@ %s",
                                     jid, post["id"], ch.get("name") or gn, gn, uin,
                                     t.strftime("%m-%d %H:%M"))
                            day_start = t + timedelta(
                                seconds=gap_sec_for(uin) + random.uniform(0, jitter * 60))
                            break
                        if not placed:
                            break

            # 今天补位后若超出库存目标/单号库存上限：回收最晚的未钉住未来排期
            # （只回收今天之后的，今天刚补齐的时段保留；回收后帖子自动回到共享已通过池）。
            trimmed = 0

            def _trim_future(acc: str | None = None) -> bool:
                nonlocal inv_total, trimmed
                import sqlite3 as _sq
                conn = _sq.connect(dbp, timeout=15)
                conn.row_factory = _sq.Row
                try:
                    sql = ("SELECT id, account_uin FROM expand_jobs "
                           "WHERE status='scheduled' AND COALESCE(pinned,0)=0 "
                           "AND substr(scheduled_at,1,10)>? ")
                    args: list = [today_s]
                    if acc:
                        sql += "AND account_uin=? "
                        args.append(acc)
                    else:
                        elig_uins = [u for u in eligible if eligible.get(u)]
                        if not elig_uins:
                            return False
                        sql += "AND account_uin IN (%s) " % ",".join("?" * len(elig_uins))
                        args.extend(elig_uins)
                    sql += "ORDER BY scheduled_at DESC, id DESC LIMIT 1"
                    row = conn.execute(sql, args).fetchone()
                finally:
                    conn.close()
                if not row:
                    return False
                if not es.delete_job(dbp, int(row["id"])):
                    return False
                u = str(row["account_uin"] or "")
                inv_count[u] = max(0, inv_count.get(u, 0) - 1)
                inv_total = max(0, inv_total - 1)
                trimmed += 1
                log.info("[expand] 今日补位回收未来排期 job=%s（账号 %s）", row["id"], u)
                return True

            for u in list(inv_count):
                guard_n = 0
                while inv_count.get(u, 0) > inv_acc_cap.get(u, inv_days * default_per_acc) and guard_n < 100:
                    guard_n += 1
                    if not _trim_future(u):
                        break
            guard_n = 0
            while inv_total > inventory_target and guard_n < 200:
                guard_n += 1
                if not _trim_future(None):
                    break

            # 把排期平铺到每个账号已加入的频道（避免某个频道 0 条、另一频道堆满）
            try:
                rebalanced = _rebalance_scheduled_channels(
                    dbp, acc_channels)
            except Exception:
                rebalanced = 0
                log.warning("[expand] 排期频道平铺失败", exc_info=True)
            inventory_count = inv_total
            # 频道覆盖统计：已加入频道里有多少个拿到了排期（目标全部覆盖）
            all_joined = set()
            for _u, _chans in acc_channels.items():
                if not eligible.get(_u):
                    continue
                for _c in (_chans or []):
                    all_joined.add(str((_c or {}).get("guild_number") or ""))
            all_joined.discard("")
            covered = set()
            try:
                _cv = sqlite3.connect(dbp, timeout=15)
                try:
                    for _r in _cv.execute(
                            "SELECT DISTINCT guild_number FROM expand_jobs "
                            "WHERE status='scheduled'"):
                        covered.add(str(_r[0] or ""))
                finally:
                    _cv.close()
            except Exception:
                pass
            covered &= all_joined
            missing_channels = sorted(all_joined - covered)
            result = {
                "ok": True, "created": created, "rescheduled": rescheduled,
                "failed": failed, "kept": kept, "dropped": dropped,
                "trimmed": trimmed, "rebalanced": rebalanced,
                "lookahead_days": lookahead,
                "inventory_days": inv_days,
                "max_per_account_day": default_per_acc,
                "account_limits": {u: int(limits.get(u, default_per_acc)) for u in acc_map},
                "inventory_per_account": default_per_acc * inv_days,
                "inventory_per_account_map": {u: int(inv_acc_cap.get(u, default_per_acc * inv_days))
                                               for u in acc_map},
                "daily_total": daily_total,
                "inventory_count": inventory_count,
                "inventory_target": inventory_target,
                "channels_total": len(all_joined),
                "channels_covered": len(covered),
                "channels_missing": missing_channels[:30],
                "at": es.now_str(),
            }
            _set_setting(dbp, "expand_sched_last", json.dumps(result, ensure_ascii=False))
            log.info("[expand] 排期完成：新增 %s，重排 %s，保留 %s，释放 %s，今日补位回收 %s，失败 %s（库存 %s/%s，%s 天 × %s 条/天，每号每日 %s）",
                     created, rescheduled, kept, dropped, trimmed, failed,
                     inventory_count, inventory_target, inv_days, daily_total, max_per_acc)
            return result
        finally:
            store.close()
    except Exception as e:
        log.exception("[expand] 排期失败")
        _set_setting(dbp, "expand_sched_last", json.dumps(
            {"ok": False, "error": str(e)[:300], "at": es.now_str()},
            ensure_ascii=False))
        return {"ok": False, "error": str(e)}
    finally:
        _SCHED_LOCK.release()


def dbp_conn_rows_sched(dbp: str) -> list[dict]:
    """当前所有未发排期（用于库存/每号计数）。"""
    import sqlite3
    conn = sqlite3.connect(str(dbp), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT account_uin FROM expand_jobs WHERE status='scheduled'").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def schedule_state(app, account: str | None = None) -> dict:
    dbp = _dbp(app)
    try:
        es.ensure_schema(dbp)
    except Exception:
        pass
    account = str(account or "").strip()
    sc = sched_cfg(app.cfg, dbp)
    try:
        scheduled = es.list_scheduled(dbp, limit=500)
    except Exception:
        scheduled = []
    if account:
        scheduled = [j for j in scheduled
                     if str(j.get("account_uin") or "") == account]
    for j in scheduled:
        attach_job_media(j)
    now_s = es.now_str()
    last = {}
    try:
        raw = _get_setting(dbp, "expand_sched_last", "")
        if raw:
            last = json.loads(raw)
            if not isinstance(last, dict):
                last = {}
    except Exception:
        last = {}
    risk = []
    try:
        raw = _get_setting(dbp, "expand_risk_log", "[]")
        arr = json.loads(raw) if raw else []
        if isinstance(arr, list):
            risk = arr[-10:]
    except Exception:
        risk = []
    if account:
        risk = [r for r in risk if str((r or {}).get("uin") or "") == account]
    due_next = next((j.get("scheduled_at") for j in scheduled
                     if str(j.get("scheduled_at") or "") >= now_s), "")
    overdue = [j for j in scheduled if str(j.get("scheduled_at") or "") < now_s]
    from .store import Store
    store = Store(dbp)
    try:
        win = opday.win_strings(app.cfg)
        day = accmod.today(app.cfg)
        default_per_acc_s = default_account_limit(app.cfg, sc)
        limits_s = account_limits(app.cfg, dbp, sc)
        inv_days_s = max(1, min(30, int(sc.get("inventory_days", 3) or 3)))
        inv_by_acc: dict[str, int] = {}
        try:
            for r in dbp_conn_rows_sched(dbp):
                u = str(r.get("account_uin") or "")
                inv_by_acc[u] = inv_by_acc.get(u, 0) + 1
        except Exception:
            inv_by_acc = {}
        main_quota = {}
        try:
            main_quota = accmod.day_quotas(app.cfg, store, day)
        except Exception:
            main_quota = {}
        acc_stats = []
        for a in cfgmod.accounts(app.cfg):
            if not a.get("enabled"):
                continue
            uin = a["uin"]
            if account and str(uin) != account:
                continue
            main_pub = int(store.count_today(day, uin, window=win))
            main_day = store.count_day(day, uin, window=win)
            main_sched_today = max(0, int(main_day) - main_pub)
            exp_pub = es.count_expand_today(dbp, uin, day)
            exp_day = es.count_expand_day(dbp, uin, day, *win)
            exp_sched_today = max(0, int(exp_day) - int(exp_pub))
            acc_stats.append({
                "uin": uin, "name": a.get("name") or uin,
                "max_per_day": int(a.get("max_per_day") or 0),
                "main_quota": int(main_quota.get(uin) or 0),
                "main_published_today": main_pub,
                "main_scheduled_today": main_sched_today,
                "main_day": main_day, "expand_published_today": exp_pub,
                "expand_scheduled_today": exp_sched_today,
                "expand_planned_day": exp_day,
                "expand_quota": int(limits_s.get(str(uin), default_per_acc_s)),
                "expand_inventory": int(inv_by_acc.get(str(uin), 0)),
                "expand_inventory_target": inv_days_s * int(limits_s.get(str(uin), default_per_acc_s)),
                "paused": _account_paused(dbp, uin),
                "pause_until": _account_pause_until(dbp, uin),
            })
    finally:
        store.close()
    inv_days = max(1, min(30, int(sc.get("inventory_days", 3) or 3)))
    default_per_acc = default_account_limit(app.cfg, sc)
    limits = account_limits(app.cfg, dbp, sc)
    max_per_acc = default_per_acc
    max_total_day = max(1, int(sc.get("max_total_per_day", 12) or 12))
    per_acc_now: dict[str, int] = {}
    try:
        for j in es.list_scheduled(dbp, limit=1000):
            u = str(j.get("account_uin") or "")
            per_acc_now[u] = per_acc_now.get(u, 0) + 1
    except Exception:
        pass
    try:
        joined_uins = {str(m.get("account_uin") or "") for m in
                       es.list_memberships(dbp, state="joined")}
    except Exception:
        joined_uins = set()
    enabled_uins = [str(a.get("uin")) for a in cfgmod.accounts(app.cfg)
                    if a.get("enabled") and str(a.get("uin")) in joined_uins]
    daily_total = (min(max_total_day,
                       sum(int(limits.get(u, default_per_acc)) for u in enabled_uins))
                   if enabled_uins else 0)
    inv_target = inv_days * daily_total
    traffic_text = get_traffic_text(app.cfg, dbp)
    try:
        import sqlite3 as _sq
        _c = _sq.connect(dbp, timeout=10)
        try:
            traffic_applied = int(_c.execute(
                "SELECT COUNT(*) FROM expand_jobs WHERE status='scheduled' "
                "AND COALESCE(extra_text,'')<>'' AND extra_text<>?",
                ("__none__",)).fetchone()[0])
        finally:
            _c.close()
    except Exception:
        traffic_applied = 0
    ch_total = ch_covered = 0
    ch_missing: list[str] = []
    try:
        joined_ch = set()
        for a in cfgmod.accounts(app.cfg):
            if not a.get("enabled"):
                continue
            for c in es.joined_channels_for_account(dbp, str(a.get("uin"))):
                gn = str(c.get("guild_number") or "")
                if gn:
                    joined_ch.add(gn)
        import sqlite3 as _sq2
        _c3 = _sq2.connect(dbp, timeout=10)
        try:
            sched_ch = {str(r[0] or "") for r in _c3.execute(
                "SELECT DISTINCT guild_number FROM expand_jobs WHERE status='scheduled'")}
        finally:
            _c3.close()
        cov = joined_ch & sched_ch
        ch_total, ch_covered = len(joined_ch), len(cov)
        ch_missing = sorted(joined_ch - cov)[:30]
    except Exception:
        pass
    return {
        "config": sc,
        "channels": {"total": ch_total, "covered": ch_covered, "missing": ch_missing},
        "traffic_text": traffic_text,
        "traffic_default": str((cfg_expand(app.cfg) or {}).get("traffic_text") or "").strip()[:300],
        "traffic_applied": traffic_applied,
        "inventory": {
            "days": inv_days,
            "per_account_day": max_per_acc,
            "default_per_account_day": default_per_acc,
            "per_account_limits": {u: int(limits.get(u, default_per_acc)) for u in enabled_uins},
            "daily_total": daily_total,
            "active_accounts": len(enabled_uins),
            "scheduled_count": len(scheduled),
            "per_account_counts": per_acc_now,
            "per_account_target": inv_days * max_per_acc,
            "per_account_targets": {u: inv_days * int(limits.get(u, default_per_acc))
                                    for u in enabled_uins},
            "target": inv_target,
        },
        "scheduled_count": len(scheduled),
        "today_scheduled": len([j for j in scheduled
                                if str(j.get("scheduled_at") or "")[:10] == now_s[:10]]),
        "next_at": due_next,
        "overdue": len(overdue),
        "scheduled": scheduled[:200],
        "last": last,
        "risk_log": risk,
        "accounts": acc_stats,
        "last_discover_at": _get_setting(dbp, "expand_last_discover_at", ""),
    }


EXP_OVERDUE_GRACE_SECONDS = 180
_OVERVIEW_PROXY_CACHE: dict[str, tuple[float, bool]] = {}


def _overview_proxy_ok(uin: str, proxy: str) -> bool:
    """账号代理探活（30 秒缓存，避免 5 秒轮询频繁卡 TCP）。"""
    proxy = str(proxy or "").strip()
    if not proxy:
        return True
    key = f"{uin}|{proxy}"
    now = time.time()
    hit = _OVERVIEW_PROXY_CACHE.get(key)
    if hit and now - hit[0] < 30:
        return hit[1]
    try:
        ok = bool(browsemod.tcp_check_proxy(proxy, timeout=0.6)[0])
    except Exception:
        ok = False
    _OVERVIEW_PROXY_CACHE[key] = (now, ok)
    return ok


def publish_overview(app) -> dict:
    """频道扩展发布概况 + 未发布预警（供 /expand 顶栏、预警条、概况卡使用）。"""
    dbp = _dbp(app)
    es.ensure_schema(dbp)
    exp_cfg = cfg_expand(app.cfg)
    sc = sched_cfg(app.cfg, dbp)
    now_dt = datetime.now()
    now_s = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    today_s = now_dt.strftime("%Y-%m-%d")
    grace = EXP_OVERDUE_GRACE_SECONDS
    cutoff = (now_dt - timedelta(seconds=grace)).strftime("%Y-%m-%d %H:%M:%S")
    pub_stuck = (now_dt - timedelta(seconds=600)).strftime("%Y-%m-%d %H:%M:%S")
    default_per_acc = default_account_limit(app.cfg, sc)
    max_per_acc = default_per_acc
    limits_ov = account_limits(app.cfg, dbp, sc)
    max_total_day = max(1, int(sc.get("max_total_per_day", 12) or 12))
    inv_days = max(1, min(30, int(sc.get("inventory_days", 3) or 3)))
    accounts = [a for a in cfgmod.accounts(app.cfg) if a.get("enabled")]
    try:
        joined_uins = {str(m.get("account_uin") or "")
                       for m in es.list_memberships(dbp, state="joined")}
    except Exception:
        joined_uins = set()
    active_uins = [str(a["uin"]) for a in accounts if str(a["uin"]) in joined_uins]
    daily_total = (min(max_total_day,
                       sum(int(limits_ov.get(u, default_per_acc)) for u in active_uins))
                   if active_uins else 0)
    inv_target = inv_days * daily_total
    try:
        warn_h = float((app.cfg.get("login") or {}).get("expire_warn_hours", 12) or 12)
    except Exception:
        warn_h = 12.0
    acc_status = []
    for a in accounts:
        uin = str(a["uin"])
        try:
            exp_ts = browsemod.auth_expiry(uin)
        except Exception:
            exp_ts = 0
        pause_until = _account_pause_until(dbp, uin)
        try:
            n_chan = len(es.joined_channels_for_account(dbp, uin))
        except Exception:
            n_chan = 0
        acc_status.append({
            "uin": uin,
            "name": a.get("name") or uin,
            "expand_quota": int(limits_ov.get(uin, default_per_acc)),
            "login_ok": _get_setting(dbp, f"login_{uin}", "") != "0",
            "paused": _account_paused(dbp, uin),
            "pause_until": pause_until,
            "paused_reason": _get_setting(dbp, f"expand_account_paused_reason_{uin}", ""),
            "paused_until_text": (datetime.fromtimestamp(pause_until).strftime("%Y-%m-%d %H:%M")
                                  if pause_until and pause_until > time.time() else ""),
            "auth_hours_left": max(0, round((exp_ts - time.time()) / 3600, 1)) if exp_ts else 0,
            "auth_expired": bool(exp_ts and exp_ts < time.time()),
            "proxy": (a.get("proxy") or "").strip(),
            "proxy_ok": _overview_proxy_ok(uin, a.get("proxy") or ""),
            "has_channel": uin in joined_uins,
            "joined_channels": n_chan,
        })
    import sqlite3
    conn = sqlite3.connect(dbp, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT j.id,j.post_id,j.guild_number,j.account_uin,j.status,"
            "j.scheduled_at,j.published_at,j.updated_at,j.attempts,j.last_error,j.pinned,"
            "c.name AS guild_name, c.disabled AS channel_disabled, c.status AS channel_status, "
            "p.title AS post_title, p.text AS post_text, p.status AS post_status "
            "FROM expand_jobs j LEFT JOIN expand_channels c ON c.guild_number=j.guild_number "
            "LEFT JOIN posts p ON p.id=j.post_id "
            "WHERE j.status IN ('scheduled','publishing','failed') "
            "ORDER BY j.scheduled_at ASC, j.id ASC").fetchall()]
        pub_today = int(conn.execute(
            "SELECT COUNT(*) FROM expand_jobs WHERE status='published' "
            "AND substr(published_at,1,10)=?", (today_s,)).fetchone()[0] or 0)
        last_pub = conn.execute(
            "SELECT j.id,j.post_id,j.guild_number,j.account_uin,j.published_at,"
            "c.name AS guild_name, p.title AS post_title "
            "FROM expand_jobs j LEFT JOIN expand_channels c ON c.guild_number=j.guild_number "
            "LEFT JOIN posts p ON p.id=j.post_id "
            "WHERE j.status='published' ORDER BY j.published_at DESC, j.id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    scheduled = [r for r in rows if r["status"] == "scheduled"]
    next_row = next((r for r in scheduled
                     if str(r.get("scheduled_at") or "") >= now_s), None)
    today_sched = len([r for r in scheduled
                       if str(r.get("scheduled_at") or "").startswith(today_s)])
    time_warn: list[dict] = []
    failed_rows: list[dict] = []
    for r in rows:
        st = str(r.get("status") or "")
        sa = str(r.get("scheduled_at") or "")
        ua = str(r.get("updated_at") or "")
        attempts = int(r.get("attempts") or 0)
        le = str(r.get("last_error") or "").strip()
        kind = ""
        if st == "scheduled":
            if sa and sa <= cutoff:
                kind = "overdue"
            elif attempts > 0 and le:
                kind = "retrying"
        elif st == "publishing":
            if (ua or sa) and (ua or sa) <= pub_stuck:
                kind = "publishing"
        elif st == "failed":
            # 频道已删除/禁用/拉黑或帖子已删除的失败任务不再作为未发布预警
            if (not r.get("guild_name") or int(r.get("channel_disabled") or 0)
                    or str(r.get("channel_status") or "") == "blocked"
                    or str(r.get("post_status") or "") in ("deleted", "rejected", "deleting")):
                continue
            kind = "failed"
        if not kind:
            continue
        item = {
            "id": int(r["id"]), "post_id": int(r["post_id"]),
            "guild_number": r.get("guild_number") or "",
            "guild_name": r.get("guild_name") or "",
            "account_uin": r.get("account_uin") or "",
            "status": st, "kind": kind,
            "scheduled_at": sa, "published_at": r.get("published_at") or "",
            "updated_at": ua, "attempts": attempts,
            "last_error": le[:500],
            "post_title": r.get("post_title") or "",
            "post_text": (r.get("post_text") or "")[:80],
            "overdue_seconds": 0,
        }
        if kind == "overdue" and sa:
            try:
                item["overdue_seconds"] = int(
                    (now_dt - datetime.strptime(sa, "%Y-%m-%d %H:%M:%S")).total_seconds())
            except ValueError:
                pass
        if kind == "failed":
            failed_rows.append(item)
        else:
            time_warn.append(item)
    time_warn.sort(key=lambda x: ({"overdue": 0, "publishing": 1, "retrying": 2}.get(x["kind"], 9),
                                  x["scheduled_at"], x["id"]))
    failed_rows.sort(key=lambda x: (x["updated_at"] or "", x["id"]), reverse=True)
    overdue_jobs = time_warn + failed_rows
    retry_n = len([w for w in time_warn if w["kind"] == "retrying"])
    fail_n = len(failed_rows)
    last_sched = {}
    try:
        raw_last = _get_setting(dbp, "expand_sched_last", "")
        if raw_last:
            last_sched = json.loads(raw_last)
            if not isinstance(last_sched, dict):
                last_sched = {}
    except Exception:
        last_sched = {}
    try:
        st_stats = es.stats(dbp)
    except Exception:
        st_stats = {}
    try:
        today_joined = sum(int(es.join_count_today(dbp, str(a["uin"]), today_s))
                           for a in accounts)
    except Exception:
        today_joined = 0
    last_pub_d = dict(last_pub) if last_pub else None
    next_d = ({"id": int(next_row["id"]), "post_id": int(next_row["post_id"]),
               "guild_number": next_row.get("guild_number") or "",
               "guild_name": next_row.get("guild_name") or "",
               "account_uin": next_row.get("account_uin") or "",
               "scheduled_at": next_row.get("scheduled_at") or "",
               "post_title": next_row.get("post_title") or ""}
              if next_row else None)
    return {
        "today": today_s,
        "today_published": pub_today,
        "today_scheduled": today_sched,
        "today_quota": daily_total,
        "today_remaining": max(0, daily_total - pub_today),
        "scheduled_count": len(scheduled),
        "inventory_days": inv_days,
        "inventory_target": inv_target,
        "daily_total": daily_total,
        "per_account_day": max_per_acc,
        "default_per_account_day": default_per_acc,
        "account_limits": {u: int(limits_ov.get(u, default_per_acc)) for u in active_uins},
        "active_accounts": len(active_uins),
        "pool_available": int(st_stats.get("pool") or 0),
        "next_at": (next_d or {}).get("scheduled_at") or "",
        "next_job": next_d,
        "last_published_at": (last_pub_d or {}).get("published_at") or "",
        "last_published": last_pub_d,
        "overdue_count": len(overdue_jobs),
        "overdue_time_count": len(time_warn),
        "retrying_count": retry_n,
        "failed_count": fail_n,
        "overdue_grace_seconds": grace,
        "overdue_jobs": overdue_jobs[:50],
        "schedule_enabled": bool(sc.get("enabled", True)),
        "extension_enabled": is_enabled(app.cfg, dbp),
        "extension_paused": is_paused(dbp),
        "last_schedule": last_sched,
        "accounts": acc_status,
        "auth_warn_hours": warn_h,
        "joined_channels": int(st_stats.get("joined_channels") or 0),
        "candidate_channels": int(st_stats.get("candidate") or 0),
        "today_joined": today_joined,
        "last_discover_at": _get_setting(dbp, "expand_last_discover_at", ""),
    }


def _account_ready_for_post(app, a: dict, exp_cfg: dict) -> tuple[bool, str]:
    dbp = _dbp(app)
    uin = a["uin"]
    if not a.get("enabled"):
        return False, "disabled"
    if _account_paused(dbp, uin):
        return False, "paused"
    if _get_setting(dbp, f"login_{uin}", "") == "0":
        return False, "login_out"
    proxy = (a.get("proxy") or "").strip()
    if proxy and not browsemod.tcp_check_proxy(proxy, timeout=2.0)[0]:
        return False, "proxy_down"
    exp = browsemod.auth_expiry(uin)
    if exp and exp < time.time():
        return False, "auth_expired"
    sc = sched_cfg(app.cfg, dbp)
    from .store import Store
    store = Store(dbp)
    try:
        win = opday.win_strings(app.cfg)
        day = accmod.today(app.cfg)
        max_exp = effective_limit_for(app.cfg, dbp, uin, sc)
        exp_pub = es.count_expand_today(dbp, uin, day)
        if exp_pub >= max_exp:
            return False, "expand_daily_cap"
        # 主频道 + 扩展共用账号每日总上限（配置 max_per_day，保守风控）
        if bool(sc.get("respect_account_cap", True)):
            cap_total = int(a.get("max_per_day") or 0)
            if cap_total:
                main_day = int(store.count_day(day, uin, window=win))
                exp_day = es.count_expand_day(dbp, uin, day, *win)
                if main_day + exp_day > cap_total:
                    return False, f"total_cap {main_day}+{exp_day}>{cap_total}"
        gap_min = max(int(sc.get("gap_minutes", 120)),
                      int(exp_cfg.get("min_post_gap_minutes", 60)),
                      int(a.get("gap_minutes") or 60))
        lasts = [store.last_published_at(uin) or "",
                 es.last_expand_published_at(dbp, uin) or ""]
        last_s = max([x for x in lasts if x] or [""])
        last = _parse_local(last_s) if last_s else None
        if last and (datetime.now() - last).total_seconds() < gap_min * 60:
            return False, "gap"
        # 主频道发帖前后 N 分钟内不安排扩展帖
        guard = max(0, int(sc.get("main_guard_minutes", 60)))
        if guard:
            now = datetime.now()
            lo = (now - timedelta(minutes=guard)).strftime("%Y-%m-%d %H:%M:%S")
            hi = (now + timedelta(minutes=guard)).strftime("%Y-%m-%d %H:%M:%S")
            row = store.conn.execute(
                "SELECT 1 FROM posts WHERE account_uin=? AND status IN "
                "('scheduled','publishing','published') AND ("
                "(scheduled_at IS NOT NULL AND scheduled_at<>'' AND scheduled_at>=? AND scheduled_at<=?) OR "
                "(published_at IS NOT NULL AND published_at<>'' AND published_at>=? AND published_at<=?)) "
                "LIMIT 1", (uin, lo, hi, lo, hi)).fetchone()
            if row:
                return False, "main_guard"
    finally:
        store.close()
    return True, ""


def get_traffic_text(cfg: dict | None = None, dbp: str | None = None) -> str:
    """频道扩展预设引流文案：DB setting 优先，其次 config expand.traffic_text。"""
    if dbp:
        try:
            v = _get_setting(dbp, "expand_traffic_text", "__unset__")
            if v != "__unset__":
                return str(v).strip()[:300]
        except Exception:
            pass
    return str(cfg_expand(cfg or {}).get("traffic_text") or "").strip()[:300]


TRAFFIC_NONE = "__none__"


def effective_traffic_text(job: dict | None, global_text: str = "") -> str:
    """单卡生效的引流文案：本卡自定义 > global；本卡显式去除（TRAFFIC_NONE）则不追加。"""
    raw = str((job or {}).get("extra_text") or "").strip()
    if raw == TRAFFIC_NONE:
        return ""
    if raw:
        return raw[:300]
    return str(global_text or "").strip()[:300]


def append_traffic_text(text: str, extra: str) -> str:
    """把引流文案放到已有正文最后，去重，并保证总长 <= 1000。"""
    base = str(text or "").rstrip()
    extra = str(extra or "").strip()
    if not extra:
        return base
    if base.endswith(extra):
        return base
    if len(base) + 1 + len(extra) > 1000:
        allow = max(0, 1000 - len(extra) - 1)
        base = base[:allow].rstrip()
    return (base + "\n" if base else "") + extra


def trailer_image_path(cfg: dict | None = None) -> str:
    """频道扩展帖子末尾默认附加的引流图（config expand.trailer_image）。"""
    from .config import ROOT
    raw = str(cfg_expand(cfg or {}).get("trailer_image") or "").strip()
    if not raw:
        return ""
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p
    try:
        if (p.is_file() and p.stat().st_size >= 1024
                and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")):
            return str(p.resolve())
    except OSError:
        pass
    return ""


def apply_trailer_image(app, post: dict) -> dict:
    """返回复制后的 post：把引流图放到 local_media 最后（去重、不超最大图片数）。"""
    out = dict(post)
    raw = out.get("local_media") or []
    if isinstance(raw, str):
        try:
            media = json.loads(raw)
        except Exception:
            media = []
    elif isinstance(raw, list):
        media = list(raw)
    else:
        media = []
    trailer = trailer_image_path(app.cfg)
    if not trailer:
        return out
    tp = Path(trailer)
    kept = []
    for x in media:
        try:
            if Path(str(x)).resolve() == tp:
                continue
        except OSError:
            pass
        if str(x) == trailer:
            continue
        kept.append(str(x))
    limit = int((app.cfg.get("target") or {}).get("max_images_per_post") or 9)
    limit = max(1, limit)
    if len(kept) >= limit:
        kept = kept[:limit - 1]
    kept.append(trailer)
    out["local_media"] = kept
    return out


def _publish_job(app, job: dict) -> dict:
    dbp = _dbp(app)
    ch = es.get_channel(dbp, job["guild_number"])
    if not ch:
        es.update_job(dbp, job["id"], status="failed", last_error="频道不存在")
        return {"ok": False, "error": "频道不存在"}
    post = None
    from .store import Store
    store = Store(dbp)
    try:
        post = store.get(int(job["post_id"]))
    finally:
        store.close()
    if not post:
        es.update_job(dbp, job["id"], status="failed", last_error="帖子不存在")
        return {"ok": False, "error": "帖子不存在"}
    post = apply_trailer_image(app, post)
    # 预设引流文案：本卡自定义 > 全局预设；本卡显式去除（TRAFFIC_NONE）则不追加
    try:
        extra_text = effective_traffic_text(job, get_traffic_text(app.cfg, dbp))
        if extra_text:
            post["text"] = append_traffic_text(post.get("text") or "", extra_text)
    except Exception:
        log.exception("[expand] 追加预设引流文案失败 job=%s", job.get("id"))
    uin = str(job.get("account_uin") or "")
    acc = next((a for a in cfgmod.accounts(app.cfg) if a["uin"] == uin), None)
    if not acc:
        es.update_job(dbp, job["id"], status="failed", last_error="账号不存在")
        return {"ok": False, "error": "账号不存在"}
    lock = app.lock_for(uin)
    if not lock.acquire(timeout=1.0):
        return {"ok": False, "error": "浏览器被占用"}
    pw = ctx = None
    attempts = int(job.get("attempts") or 0) + 1
    try:
        es.update_job(dbp, job["id"], status="publishing", attempts=attempts,
                      last_error="")
        hp = bool((app.cfg.get("browser") or {}).get("headless_publish", False))
        pw, ctx = browsemod.launch(
            app.cfg, headless=hp, offscreen=not hp,
            profile_dir=acc["profile_dir"], uin=uin,
            proxy=acc.get("proxy", ""))
        meta: dict = {}
        cfg2 = _target_cfg(app.cfg, ch)
        ok, detail = publish_post(ctx, cfg2, post, dry_run=False, meta=meta)
        if ok:
            fid = detail.split("id=")[-1].strip() if "id=" in detail else ""
            now = es.now_str()
            poster = meta.get("feed_poster_id") or meta.get("poster_id") or ""
            es.update_job(dbp, job["id"], status="published", published_at=now,
                          target_feed_id=fid, last_error="",
                          feed_poster_id=poster,
                          feed_create_time=str(meta.get("feed_create_time") or ""),
                          feed_guild_id=str(meta.get("feed_guild_id") or ""),
                          feed_channel_id=str(meta.get("feed_channel_id") or ""),
                          violation=0, violation_reason="", violation_at="",
                          violation_source="", violation_checked_at="")
            if poster:
                _set_setting(dbp, "target_poster_id", poster)
            browsemod.save_auth(ctx, uin)
            log.info("[expand] 发布成功 #%s record=%s -> %s(%s) %s",
                     job["id"], post["id"], ch.get("name") or job["guild_number"],
                     job["guild_number"], fid)
            return {"ok": True, "job_id": job["id"], "feed_id": fid}
        detail_s = str(detail)
        if violmod.is_violation_text(detail_s):
            now = es.now_str()
            es.update_job(dbp, job["id"], status="failed", last_error=detail_s[:500],
                          violation=1, violation_reason=detail_s[:500],
                          violation_at=now, violation_source="publish")
            try:
                violmod.set_post_violation(dbp, int(post["id"]), detail_s,
                                           source="expand")
            except Exception:
                log.exception("[expand] 标记帖子违规失败 post=%s", post.get("id"))
            log.warning("[expand] 发布内容违规 job=%s post=%s -> %s：%s",
                        job["id"], post["id"], job["guild_number"], detail_s[:200])
            return {"ok": False, "error": detail_s, "violation": True}
        if _is_risk_text(detail_s):
            return _handle_publish_risk(app, dbp, job, uin, detail_s)
        if _is_permission_text(detail_s):
            # 频道无发帖权限/禁言：永久失败，拉黑并禁用频道，后续排期自动改派到同账号其它频道
            es.update_job(dbp, job["id"], status="failed", last_error=detail_s[:500])
            try:
                es.update_channel(dbp, job["guild_number"], status="blocked", disabled=1,
                                  last_error=detail_s[:300])
                if ch:
                    es.update_channel(dbp, ch.get("guild_number") or job["guild_number"],
                                      status="blocked", disabled=1, last_error=detail_s[:300])
                for m in es.list_memberships(dbp, guild_number=job["guild_number"],
                                             state="joined"):
                    es.upsert_membership(dbp, str(m.get("account_uin") or ""),
                                         job["guild_number"], "blocked", detail_s[:300])
            except Exception:
                log.exception("[expand] 拉黑无发帖权限频道失败 job=%s", job["id"])
            log.warning("[expand] 频道 %s 无发帖权限，已禁用并拉黑 job=%s：%s",
                        job["guild_number"], job["id"], detail_s[:200])
            return {"ok": False, "error": detail_s, "permission_denied": True}
        retry_max = int(cfg_expand(app.cfg).get("post_retry_max", 3))
        delay = _retry_delay_minutes(app, dbp, attempts)
        if attempts >= retry_max:
            es.update_job(dbp, job["id"], status="failed", last_error=detail_s[:500])
        else:
            nxt = (datetime.now() + timedelta(minutes=delay)).strftime("%Y-%m-%d %H:%M:%S")
            es.update_job(dbp, job["id"], status="scheduled", scheduled_at=nxt,
                          last_error=detail_s[:500])
        log.warning("[expand] 发布失败 job=%s post=%s -> %s：%s",
                    job["id"], post["id"], job["guild_number"], detail_s[:200])
        return {"ok": False, "error": detail_s}
    except Exception as e:
        err_s = f"{type(e).__name__}: {e}"
        if violmod.is_violation_text(err_s):
            now = es.now_str()
            es.update_job(dbp, job["id"], status="failed", last_error=err_s[:500],
                          violation=1, violation_reason=err_s[:500],
                          violation_at=now, violation_source="publish")
            try:
                violmod.set_post_violation(dbp, int(job.get("post_id") or 0), err_s,
                                           source="expand")
            except Exception:
                pass
            log.warning("[expand] 发布内容违规 job=%s：%s", job["id"], err_s[:200])
            return {"ok": False, "error": err_s, "violation": True}
        if _is_risk_text(e):
            return _handle_publish_risk(app, dbp, job, uin, err_s)
        if _is_permission_text(err_s):
            es.update_job(dbp, job["id"], status="failed", last_error=err_s[:500])
            try:
                es.update_channel(dbp, job["guild_number"], status="blocked", disabled=1,
                                  last_error=err_s[:300])
            except Exception:
                pass
            log.warning("[expand] 频道 %s 无发帖权限，已禁用并拉黑 job=%s：%s",
                        job["guild_number"], job["id"], err_s[:200])
            return {"ok": False, "error": err_s, "permission_denied": True}
        retry_max = int(cfg_expand(app.cfg).get("post_retry_max", 3))
        if attempts >= retry_max:
            es.update_job(dbp, job["id"], status="failed",
                          last_error=err_s[:500])
        else:
            delay = _retry_delay_minutes(app, dbp, attempts)
            nxt = (datetime.now() + timedelta(minutes=delay)).strftime(
                "%Y-%m-%d %H:%M:%S")
            es.update_job(dbp, job["id"], status="scheduled", scheduled_at=nxt,
                          last_error=err_s[:500])
        log.exception("[expand] 发布异常 job=%s", job["id"])
        return {"ok": False, "error": str(e)}
    finally:
        if pw is not None:
            browsemod.close(pw, ctx)
        try:
            lock.release()
        except RuntimeError:
            pass


def _retry_delay_minutes(app, dbp: str, attempts: int) -> int:
    sc = sched_cfg(app.cfg, dbp)
    delays = sc.get("retry_delays_minutes") or [15, 30, 60]
    try:
        arr = [max(1, int(x)) for x in delays]
        return arr[min(max(1, attempts) - 1, len(arr) - 1)]
    except Exception:
        return max(1, int(20 * max(1, attempts)))


def _handle_publish_risk(app, dbp: str, job: dict, uin: str, detail: str) -> dict:
    """发布遇到验证码/安全校验/风控：暂停该账号扩展任务，任务延后到暂停结束。"""
    sc = sched_cfg(app.cfg, dbp)
    hours = max(1.0, float(sc.get("risk_pause_hours", 6) or 6))
    _pause_account(dbp, uin, hours, f"扩展发布风控：{detail[:200]}")
    _log_expand_risk(dbp, uin, "risk_blocked", detail, hours)
    nxt = (datetime.now() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    es.update_job(dbp, job["id"], status="scheduled", scheduled_at=nxt,
                  last_error=f"风控暂停 {hours:g} 小时：{detail[:300]}")
    log.warning("[expand] 发布触发风控 job=%s 账号 %s 暂停 %s 小时：%s",
                job["id"], uin, hours, detail[:200])
    return {"ok": False, "error": detail, "risk_paused": True, "pause_hours": hours}


def start_publish_now(app, job_id: int) -> dict:
    """把一条 scheduled 排期任务原子占用后立刻后台发布（用户点「立即发布」）。"""
    import sqlite3
    dbp = _dbp(app)
    es.ensure_schema(dbp)
    job = es.get_job(dbp, int(job_id))
    if not job:
        return {"ok": False, "error": "排期任务不存在"}
    if str(job.get("status") or "") != "scheduled":
        return {"ok": False, "error": f"当前状态 {job.get('status')}，只有排期中的任务可以立即发布"}
    uin = str(job.get("account_uin") or "")
    acc = next((a for a in cfgmod.accounts(app.cfg) if str(a["uin"]) == uin), None)
    if not acc or not acc.get("enabled"):
        return {"ok": False, "error": f"账号不可用：{uin}"}
    gn = str(job.get("guild_number") or "")
    ch = es.get_channel(dbp, gn)
    if not ch or int(ch.get("disabled") or 0) or str(ch.get("status") or "") == "blocked":
        return {"ok": False, "error": "频道已禁用或不存在"}
    if not es.list_memberships(dbp, account_uin=uin, guild_number=gn, state="joined"):
        return {"ok": False, "error": "账号未加入该频道"}
    from .store import Store
    store = Store(dbp)
    try:
        post = store.get(int(job.get("post_id") or 0))
    finally:
        store.close()
    if not post:
        return {"ok": False, "error": "帖子不存在"}
    if str(post.get("status") or "") in ("deleted", "rejected", "deleting"):
        return {"ok": False, "error": "帖子已删除/跳过"}
    conn = sqlite3.connect(dbp, timeout=15)
    try:
        cur = conn.execute(
            "UPDATE expand_jobs SET status='publishing', last_error='' "
            "WHERE id=? AND status='scheduled'", (int(job_id),))
        conn.commit()
        claimed = cur.rowcount
    finally:
        conn.close()
    if not claimed:
        return {"ok": False, "error": "任务已被发布或正在发布中"}

    def _run():
        try:
            fresh = es.get_job(dbp, int(job_id))
            if not fresh:
                return
            r = _publish_job(app, fresh)
            log.info("[expand] 立即发布完成 job=%s result=%s", job_id, r)
        except Exception:
            log.exception("[expand] 立即发布异常 job=%s", job_id)

    log.info("[expand] 立即发布 job=%s post=%s -> %s(%s，账号 %s)",
             job_id, job.get("post_id"), ch.get("name") or gn, gn, uin)
    threading.Thread(target=_run, name=f"expand-pubnow-{job_id}", daemon=True).start()
    return {"ok": True, "job_id": int(job_id), "status": "publishing"}


def reschedule_published_job(app, job_id: int, scheduled_at: str | None = None) -> dict:
    """把单条已发布的扩展任务重新放回待发排期（原频道/账号/本卡文案不变）。"""
    dbp = _dbp(app)
    es.ensure_schema(dbp)
    job = es.get_job(dbp, int(job_id))
    if not job:
        return {"ok": False, "error": "排期任务不存在"}
    if str(job.get("status") or "") != "published":
        return {"ok": False, "error": f"当前状态 {job.get('status')}，只有已发布的帖子可以重新排期"}
    uin = str(job.get("account_uin") or "")
    acc = next((a for a in cfgmod.accounts(app.cfg) if str(a["uin"]) == uin), None)
    if not acc or not acc.get("enabled"):
        return {"ok": False, "error": f"账号不可用：{uin}"}
    gn = str(job.get("guild_number") or "")
    ch = es.get_channel(dbp, gn)
    if not ch or int(ch.get("disabled") or 0) or str(ch.get("status") or "") == "blocked":
        return {"ok": False, "error": "频道已禁用或不存在"}
    if not es.list_memberships(dbp, account_uin=uin, guild_number=gn, state="joined"):
        return {"ok": False, "error": "账号未加入该频道"}
    from .store import Store
    store = Store(dbp)
    try:
        post = store.get(int(job.get("post_id") or 0))
    finally:
        store.close()
    if not post:
        return {"ok": False, "error": "帖子不存在"}
    if str(post.get("status") or "") in ("deleted", "rejected", "deleting"):
        return {"ok": False, "error": "帖子已删除/跳过"}
    if _has_video_media(post) or not _valid_image_files(post):
        return {"ok": False, "error": "帖子无有效图文"}
    now = datetime.now()
    if scheduled_at:
        raw_at = str(scheduled_at).strip().replace("T", " ")
        if len(raw_at) == 16:
            raw_at += ":00"
        try:
            dt = datetime.strptime(raw_at[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return {"ok": False, "error": "排期时间格式不对"}
        if dt < now - timedelta(minutes=1):
            return {"ok": False, "error": "重新排期时间不能早于当前时间"}
    else:
        dt = (now + timedelta(minutes=10)).replace(second=0, microsecond=0)
    at_s = dt.strftime("%Y-%m-%d %H:%M:%S")
    # 保留 extra_text（本卡预设文案）；重置发布痕迹；pinned=1 让自动排期保留指定时间
    es.update_job(dbp, int(job_id), status="scheduled", scheduled_at=at_s,
                  published_at=None, target_feed_id="", attempts=0, last_error="",
                  pinned=1)
    log.info("[expand] 已发布任务重新排期 job=%s post=%s -> %s(%s，账号 %s) @ %s",
             job_id, job.get("post_id"), ch.get("name") or gn, gn, uin, at_s)
    return {"ok": True, "job": es.get_job(dbp, int(job_id)),
            "schedule": schedule_state(app)}


def tick_publish(app, manual: bool = False) -> dict:
    """调度一次：执行到期的排期任务；manual=True 时允许当场新建一条。

    自动流程严格按排期时间发（plan_schedule 负责排期）；只有点到点的任务才发。
    """
    if not _TICK_LOCK.acquire(blocking=False):
        return {"ok": False, "skipped": "busy"}
    dbp = _dbp(app)
    try:
        exp_cfg = cfg_expand(app.cfg)
        if not is_enabled(app.cfg, dbp) or is_paused(dbp):
            return {"ok": False, "skipped": "disabled"}
        es.ensure_schema(dbp)
        if not manual and not bool(sched_cfg(app.cfg, dbp).get("enabled", True)):
            return {"ok": False, "skipped": "schedule_paused"}
        accounts = cfgmod.accounts(app.cfg)
        acc_map = {a["uin"]: a for a in accounts if a.get("enabled")}
        now = es.now_str()
        scheduled = es.list_scheduled(dbp, limit=300)
        due = [j for j in scheduled if str(j.get("scheduled_at") or "") <= now]
        for job in due:
            fresh = es.get_job(dbp, int(job["id"]))
            if not fresh or str(fresh.get("status") or "") != "scheduled":
                continue
            uin = str(job.get("account_uin") or "")
            acc = acc_map.get(uin)
            if not acc:
                es.update_job(dbp, job["id"], status="failed", last_error="账号不存在/已停用")
                continue
            gn = str(job.get("guild_number") or "")
            ch = es.get_channel(dbp, gn)
            if not ch or int(ch.get("disabled") or 0) or str(ch.get("status") or "") == "blocked":
                es.update_job(dbp, job["id"], status="failed", last_error="频道已禁用/删除")
                continue
            if not es.list_memberships(dbp, account_uin=uin, guild_number=gn,
                                       state="joined"):
                es.update_job(dbp, job["id"], status="failed", last_error="账号未加入该频道")
                continue
            ready, why = _account_ready_for_post(app, acc, exp_cfg)
            if not ready:
                if why in ("gap", "main_guard"):
                    # 到期但当前账号仍在间隔/主频道避让窗口：顺手推到 5 分钟后，
                    # 避免页面长期显示「逾期」；下一轮 tick/plan 会继续校验。
                    nxt = (datetime.now() + timedelta(minutes=5)).strftime(
                        "%Y-%m-%d %H:%M:%S")
                    es.update_job(dbp, job["id"], scheduled_at=nxt)
                continue
            return _publish_job(app, job)
        if manual:
            # 手动「立即发布一条」：忽略排期时间，但仍受频率/冷却/额度/风控限制
            for acc in _eligible_accounts(app):
                ready, why = _account_ready_for_post(app, acc, exp_cfg)
                if not ready:
                    continue
                uin = acc["uin"]
                chans = es.joined_channels_for_account(dbp, uin)
                chans.sort(key=lambda c: es.channel_last_delivery(dbp, c["guild_number"]))
                for ch in chans:
                    gn = str(ch["guild_number"])
                    if not es.account_channel_cooldown_ok(
                            dbp, uin, gn,
                            days=int(exp_cfg.get("channel_republish_days", 7))):
                        continue
                    # 同账号同频道的已排期任务也占用冷却
                    if any(str(j.get("account_uin")) == uin
                           and str(j.get("guild_number")) == gn for j in scheduled):
                        continue
                    post = pick_content_post(dbp, gn)
                    if not post:
                        continue
                    jid = es.create_job(dbp, int(post["id"]), gn, uin,
                                        scheduled_at=es.now_str())
                    if not jid:
                        continue
                    job = es.get_job(dbp, jid)
                    log.info("[expand] 手动创建任务 job=%s post=%s -> 频道 %s（%s，账号 %s）",
                             jid, post["id"], ch.get("name") or gn, gn, uin)
                    return _publish_job(app, job)
            return {"ok": False, "skipped": "no_task"}
        return {"ok": False, "skipped": "no_due"}
    finally:
        _TICK_LOCK.release()


# ---------------- 调度线程 ----------------

def start(app) -> None:
    dbp = _dbp(app)
    if dbp in _STARTED:
        return
    _STARTED.add(dbp)
    try:
        es.ensure_schema(dbp)
        ensure_pool_seeded(dbp)
        n = es.recover_stale_jobs(dbp)
        if n:
            log.warning("[expand] 回收僵死扩展发布任务 %s 条", n)
        try:
            plan_schedule(app)
        except Exception:
            log.exception("[expand] 启动排期失败")
    except Exception:
        log.exception("[expand] 初始化失败")

    def loop():
        time.sleep(20)
        while True:
            try:
                if is_enabled(app.cfg, dbp) and not is_paused(dbp):
                    # 定时发现（默认 6 小时）
                    exp_cfg = cfg_expand(app.cfg)
                    interval_h = float((exp_cfg.get("discover") or {}).get("interval_hours", 6))
                    last = _get_setting(dbp, "expand_last_discover_at", "")
                    due = True
                    if last:
                        try:
                            due = (datetime.now() - datetime.strptime(
                                last, "%Y-%m-%d %H:%M:%S")).total_seconds() >= interval_h * 3600
                        except ValueError:
                            due = True
                    running = False
                    try:
                        st = json.loads(_get_setting(dbp, "expand_status", "{}") or "{}")
                        running = bool(st.get("running"))
                    except Exception:
                        pass
                    if due and not running and not _RUN_LOCK.locked():
                        t = threading.Thread(target=run_discover_and_join,
                                             args=(app,), daemon=True)
                        t.start()
                    # 先发到期任务，再按频率/风控约束补排期（每 45 秒一轮）
                    try:
                        tick_publish(app)
                    except Exception:
                        log.exception("[expand] 发布 tick 异常")
                    try:
                        plan_schedule(app)
                    except Exception:
                        log.exception("[expand] 排期异常")
            except Exception:
                log.exception("[expand] 调度线程异常")
            time.sleep(45)

    threading.Thread(target=loop, name="expand-sched", daemon=True).start()
    log.info("[expand] 扩展线程已启动")
