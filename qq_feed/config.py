# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"
ACCOUNTS_FILE = ROOT / "data" / "accounts.yaml"   # 网页「添加账号」写这里，不动 config.yaml
PROXIES_FILE = ROOT / "data" / "proxies.json"     # 网页「代理设置」写这里，优先于 yaml 里的 proxy

_DEFAULTS: dict[str, Any] = {
    "source": {
        "guild_number": "pd12123123",
        "guild_id": "50533601781536434",
        "share_url": "https://pd.qq.com/s/61lje2d89n",
        "max_pages_per_crawl": 5,
        "count_per_page": 10,
        "guilds": [],          # 多源列表；留空则用上面的单源字段
    },
    "target": {
        "guild_number": "pd78757535",
        "guild_id": "655241334099809978",
        "share_url": "https://pd.qq.com/s/gjtfp3w9m4?b=5",
        "section": "",
        "auto_publish": True,
        "max_images_per_post": 9,
        "attach_video": False,
    },
    "account": {"uin": "2175075194"},
    "accounts": [],
    "browser": {
        "channel": "chrome",
        "headless": False,
        "profile_dir": "data/profile_2175075194",
        "slow_mo_ms": 60,
        "viewport": {"width": 1440, "height": 900},
        "fingerprint": True,
        "headless_publish": True,
    },
    "crawl": {"interval_minutes": 30, "request_delay": [0.8, 1.8]},
    "publish": {
        "poll_seconds": 60,
        "gap_minutes": 90,
        "jitter_minutes": 20,
        "stale_grace_minutes": 5,
        "daily_window": ["12:30", "01:00"],
        "daily_target": 16,
        "max_per_day": 4,
        "retry_max": 4,
        "retry_delay_minutes": 15,
        "retry_delays_minutes": [2, 5, 15],
        "publish_click_retries": 3,
        "upload_timeout_seconds": 240,
        "timeout_seconds": 90,
        "ramp": {
            "enabled": True,
            "stages": [8, 10, 12, 14, 16],
            "days_per_stage": 2,
            "pause_hours": 24,
        },
    },
    "douyin": {
        "enabled": True,
        "profile_dir": "data/profile_douyin",
        "max_videos_per_user": 20,
        "users": [],
    },
    "storage": {"db": "data/qq_feed.db", "media_dir": "data/media", "log_dir": "logs"},
    "expand": {
        "enabled": False,
        "discover": {
            "keywords": ["二次元", "动漫", "cosplay", "galgame", "美女", "壁纸",
                         "游戏", "手游", "宅男", "模玩", "福利"],
            "min_members": 200,
            "max_members": 3000,
            "min_weekly_posts": 10,
            "max_candidates_per_run": 50,
            "pages_per_keyword": 2,
            "interval_hours": 6,
            "min_score": 40,
        },
        "max_join_per_account_day": 3,
        "max_accounts_per_channel": 1,
        "max_posts_per_account_day": 2,
        "min_post_gap_minutes": 60,
        "channel_republish_days": 7,
        "join_delay_seconds": [20, 45],
        "post_retry_max": 3,
        "post_retry_minutes": 20,
    },
    "web": {"host": "127.0.0.1", "port": 8787},
    "login": {"check_hours": 2, "expire_warn_hours": 12},
    "proxy_pool": {
        "clash_exe": "F:/Clash Verge/clash-verge.exe",
        "controller": "http://127.0.0.1:9097",
        "secret": "set-your-secret",
        "config_path": "",
        "watch": True,
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def sources(cfg: dict, include_disabled: bool = False) -> list[dict]:
    """归一化 source.guilds → [{name, guild_number, share_url, max_pages}]。

    data/sources.json 存在时以其为准（发布台「来源」弹窗管理），否则回退 yaml。
    """
    try:
        from . import sources as srcmod
        if srcmod.SOURCES_FILE.is_file():
            return srcmod.qq_sources(cfg, include_disabled=include_disabled)
    except Exception:
        pass
    src = cfg.get("source") or {}
    default_pages = int(src.get("max_pages_per_crawl", 5))
    out: list[dict] = []
    for item in (src.get("guilds") or []):
        if not isinstance(item, dict):
            continue
        gn = str(item.get("guild_number") or "").strip()
        if not gn:
            continue
        out.append({
            "name": str(item.get("name") or gn),
            "guild_number": gn,
            "share_url": str(item.get("share_url") or f"https://pd.qq.com/g/{gn}"),
            "max_pages": int(item.get("max_pages") or default_pages),
            "enabled": bool(item.get("enabled", True)),
        })
    if not out:
        gn = str(src.get("guild_number") or "").strip()
        if gn:
            out.append({
                "name": str(src.get("name") or "默认源"),
                "guild_number": gn,
                "share_url": str(src.get("share_url") or f"https://pd.qq.com/g/{gn}"),
                "max_pages": default_pages,
                "enabled": True,
            })
    if include_disabled:
        return out
    return [s for s in out if s["enabled"]]


_SEC_UID_RE = re.compile(r"/user/([A-Za-z0-9_\-]+)")


def douyin_sources(cfg: dict, include_disabled: bool = False) -> list[dict]:
    """抖音作者源归一化：{name, sec_uid, value, url}。

    value 与 posts.source_guild 对齐（douyin:<sec_uid>），前端据此分类和筛选。
    data/sources.json 存在时以其为准。
    """
    try:
        from . import sources as srcmod
        if srcmod.SOURCES_FILE.is_file():
            return srcmod.douyin_users(cfg, include_disabled=include_disabled)
    except Exception:
        pass
    out: list[dict] = []
    for item in ((cfg.get("douyin") or {}).get("users") or []):
        if not isinstance(item, dict):
            continue
        if not include_disabled and not bool(item.get("enabled", True)):
            continue
        url = str(item.get("url") or "")
        m = _SEC_UID_RE.search(url)
        sec = m.group(1) if m else ""
        if not sec:
            continue
        out.append({
            "name": str(item.get("name") or sec),
            "sec_uid": sec,
            "value": f"douyin:{sec}",
            "url": url,
            "enabled": bool(item.get("enabled", True)),
        })
    return out


def extra_accounts() -> list[dict]:
    """data/accounts.yaml 里由网页添加的账号（纯数据，不带注释）。"""
    p = ACCOUNTS_FILE
    if not p.is_file():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("accounts") or []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def save_extra_accounts(items: list[dict]) -> None:
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNTS_FILE.write_text(
        yaml.safe_dump(items, allow_unicode=True, sort_keys=False), encoding="utf-8")


def add_extra_account(uin: str, name: str = "", max_per_day: int = 4,
                      gap_minutes: int = 90) -> dict:
    items = extra_accounts()
    if any(str(x.get("uin")) == uin for x in items):
        raise ValueError(f"账号 {uin} 已在 accounts.yaml")
    item = {
        "uin": uin,
        "name": name or uin,
        "profile_dir": f"data/profile_{uin}",
        "enabled": True,
        "max_per_day": int(max_per_day),
        "gap_minutes": int(gap_minutes),
    }
    items.append(item)
    save_extra_accounts(items)
    return item


def remove_extra_account(uin: str) -> bool:
    items = extra_accounts()
    keep = [x for x in items if str(x.get("uin")) != uin]
    if len(keep) == len(items):
        return False
    save_extra_accounts(keep)
    return True


def _update_config_yaml_account_limits(uin: str, max_per_day: int,
                                       gap_minutes: int) -> bool:
    """只改 config.yaml 对应账号块里的 max_per_day/gap_minutes，保留注释与结构。"""
    p = DEFAULT_CONFIG
    if not p.is_file():
        return False
    try:
        text = p.read_text(encoding="utf-8")
    except Exception:
        return False
    pat = re.compile(
        r'(?ms)^  - uin:\s*["\']?' + re.escape(str(uin)) +
        r'["\']?[ \t]*\n.*?(?=^  - uin:|\n\S|\Z)')
    m = pat.search(text)
    if not m:
        return False
    block = m.group(0)
    nb = block
    for key, val in (("max_per_day", int(max_per_day)), ("gap_minutes", int(gap_minutes))):
        if re.search(rf"(?m)^    {key}:", nb):
            nb = re.sub(rf"(?m)^(    {key}:[ \t]*)\d+",
                        lambda mm, v=val: mm.group(1) + str(v), nb, count=1)
        else:
            nb = nb.rstrip("\n") + f"\n    {key}: {val}\n"
    if nb == block:
        return False
    try:
        p.write_text(text[:m.start()] + nb + text[m.end():], encoding="utf-8")
        return True
    except Exception:
        return False


def set_account_limits(cfg: dict, uin: str, max_per_day: int,
                       gap_minutes: int) -> bool:
    """更新账号每日上限/间隔：data/accounts.yaml 的追加账号 + config.yaml 账号。"""
    uin = str(uin or "").strip()
    cap = max(1, min(100, int(max_per_day)))
    gap = max(5, min(1440, int(gap_minutes)))
    hit = False
    items = extra_accounts()
    changed = False
    for x in items:
        if str(x.get("uin")) == uin:
            x["max_per_day"] = cap
            x["gap_minutes"] = gap
            hit = changed = True
    if changed:
        save_extra_accounts(items)
    for a in (cfg.get("accounts") or []):
        if isinstance(a, dict) and str(a.get("uin")) == uin:
            a["max_per_day"] = cap
            a["gap_minutes"] = gap
            hit = True
    if _update_config_yaml_account_limits(uin, cap, gap):
        hit = True
    return hit


def proxy_overrides() -> dict:
    """网页里保存的账号代理覆盖：{uin: {proxy, proxy_expected_ip}}。"""
    p = PROXIES_FILE
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def set_proxy_override(uin: str, proxy: str, expected_ip: str = "") -> None:
    d = proxy_overrides()
    u = str(uin or "").strip()
    if not u:
        raise ValueError("缺少 uin")
    proxy = str(proxy or "").strip()
    expected_ip = str(expected_ip or "").strip()
    if not proxy and not expected_ip:
        d.pop(u, None)
    else:
        d[u] = {"proxy": proxy, "proxy_expected_ip": expected_ip}
    PROXIES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROXIES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PROXIES_FILE)


def accounts(cfg: dict) -> list[dict]:
    """归一化账号列表：config.yaml 的 accounts + data/accounts.yaml 追加的。

    没配任何账号时退回旧的 account.uin + browser.profile_dir。
    每号一个独立 profile 目录，登录态互不干扰。
    """
    pub = cfg.get("publish") or {}
    extras = extra_accounts()
    extra_uins = {str(x.get("uin") or "").strip() for x in extras}
    raw = list(cfg.get("accounts") or []) + extras
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        uin = str(item.get("uin") or "").strip()
        if not uin or uin in seen:
            continue
        seen.add(uin)
        prof = Path(str(item.get("profile_dir") or f"data/profile_{uin}"))
        src = "extra" if uin in extra_uins else "config"
        out.append({
            "uin": uin,
            "name": str(item.get("name") or uin),
            "profile_dir": str(prof if prof.is_absolute() else ROOT / prof),
            "enabled": bool(item.get("enabled", True)),
            "max_per_day": int(item.get("max_per_day") or pub.get("max_per_day", 4)),
            "gap_minutes": int(item.get("gap_minutes") or pub.get("gap_minutes", 90)),
            "proxy": str(item.get("proxy") or "").strip(),
            "proxy_expected_ip": str(item.get("proxy_expected_ip") or "").strip(),
            "source": src,
        })
    if not out:
        uin = str((cfg.get("account") or {}).get("uin") or "").strip()
        if uin:
            prof = Path(str((cfg.get("browser") or {}).get("profile_dir") or f"data/profile_{uin}"))
            out.append({
                "uin": uin,
                "name": uin,
                "profile_dir": str(prof if prof.is_absolute() else ROOT / prof),
                "enabled": True,
                "max_per_day": int(pub.get("max_per_day", 4)),
                "gap_minutes": int(pub.get("gap_minutes", 90)),
                "proxy": str((cfg.get("browser") or {}).get("proxy") or "").strip(),
                "proxy_expected_ip": "",
                "source": "config",
            })
    # 网页保存的代理覆盖（data/proxies.json）优先于 config/accounts.yaml
    ov = proxy_overrides()
    for a in out:
        o = ov.get(a["uin"])
        if isinstance(o, dict):
            if "proxy" in o:
                a["proxy"] = str(o.get("proxy") or "").strip()
            if "proxy_expected_ip" in o:
                a["proxy_expected_ip"] = str(o.get("proxy_expected_ip") or "").strip()
    return out


def load(path: str | os.PathLike | None = None) -> dict:
    p = Path(path) if path else DEFAULT_CONFIG
    cfg = _merge(_DEFAULTS, {})
    if p.is_file():
        cfg = _merge(cfg, yaml.safe_load(p.read_text(encoding="utf-8")) or {})
    # 相对路径统一挂到项目根
    for key in ("profile_dir",):
        v = Path(cfg["browser"][key])
        cfg["browser"][key] = str(v if v.is_absolute() else ROOT / v)
    for key in ("db", "media_dir", "log_dir"):
        v = Path(cfg["storage"][key])
        cfg["storage"][key] = str(v if v.is_absolute() else ROOT / v)
    return cfg
