# -*- coding: utf-8 -*-
"""tg_feed 配置：读取 config.yaml 的 `tg:` 段，缺省值由 DEFAULTS 补齐。"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"
SECRETS_FILE = ROOT / "data" / "tg_secrets.yaml"

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "db": "data/tg_feed.db",
    "media_dir": "data/tg/media",
    "api": {
        "api_id": 0,
        "api_hash": "",
        "session": "data/tg/main",
        "proxy": "",
    },
    # 源频道：channel 支持 @name / https://t.me/name / name
    "sources": [],
    "channel": {
        "id": "",              # 目标频道 numeric id（-100...）或 @username
        "username": "",
        "bot_token": "",
        "discussion_group": "",
        "website_url": "",     # AI 酒馆网站地址，用于 start 参数归因
        "signature": "",       # 每条帖子末尾固定签名，可留空
        "ad_text": "",         # 固定广告文案，可留空
        "nsfw": True,
    },
    "collect": {
        "default_limit": 100,
        "max_side": 1600,
        "jpeg_quality": 86,
        "max_media_mb": 20,
        "include_videos": False,   # 只搬图片；true 时按 max_video_mb 下载小视频
        "video_mode": "",          # ""=按 include_videos；download=下载小视频；forward=服务器端转发；skip=跳过
        "max_video_mb": 15,        # include_videos=true 时允许下载的最大视频大小
        "interval_minutes": 30,    # 定时采集间隔（0=关闭）
    },
    "publish": {
        "retry_max": 3,
        "retry_delay_minutes": 10,
        "max_per_run": 5,
        "max_per_day": 40,     # 每日自动发布上限（0=不限）
        "interval_seconds": 3,
        "user_fallback": True,     # >45MB 视频/文件用 Telethon 账号直接上传（Bot API 上限 50MB）
        "sfw_cover": "",       # 可选：NSFW 帖统一用安全封面
    },
    "track": {
        "prefix": "ch_main",
        "api_key": "",         # 站点回调 /api/tg/track 时放在 X-TG-Key 头；留空不校验
    },
    "bot": {
        "poll_timeout": 25,
        "welcome_text": "欢迎来到本频道讨论群。点击下方按钮进入网站。",
        "admin_ids": [],
    },
    # 关联讨论群自动评论 / 群资料（group 留空时用 channel.discussion_group）
    "discussion": {
        "enabled": True,
        "auto_comment": True,
        "comment_template": "更多福利/合集 👉 {link}\n频道 @{channel}｜交流群 {group}",
        "group_title": "",
        "group_about": "",
        "pinned_nav_text": "",
        "delay_seconds": 0,
    },
    # 本地控制台只读镜像（服务器托管时启用；放 data/tg_secrets.yaml 覆盖）
    "remote": {
        "enabled": False,
        "ssh_host": "lan-old",
        "remote_dir": "/opt/tg_feed",
        "read_db": "data/tg_remote.db",
        "interval_seconds": 15,
        "sync_media": True,
    },
}


def _merge(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _load_secrets() -> dict:
    """本地密钥覆盖文件（data/tg_secrets.yaml，已在 .gitignore）：只放 bot_token/api_hash/api_key 等。"""
    p = SECRETS_FILE
    if not p.is_file():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    return raw.get("tg") if isinstance(raw.get("tg"), dict) else raw


def tg_cfg(cfg: dict | None) -> dict:
    """从 qq_feed 的完整 cfg 或直接传入的 tg dict 中取规范化配置，并叠加本地 secrets 覆盖。"""
    if not isinstance(cfg, dict):
        base = copy.deepcopy(DEFAULTS)
    else:
        raw = cfg.get("tg") if isinstance(cfg.get("tg"), dict) else {}
        if not raw and any(k in cfg for k in ("api", "channel", "sources", "media_dir")):
            raw = cfg
        base = _merge(DEFAULTS, raw)
    sec = _load_secrets()
    if sec:
        base = _merge(base, sec)
    return base


def load(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_CONFIG
    raw = {}
    if p.is_file():
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return tg_cfg(raw)


def resolve_path(p: str | Path, default_rel: str = "") -> Path:
    """相对路径按项目根目录解析。"""
    s = str(p or default_rel)
    q = Path(s)
    return q if q.is_absolute() else (ROOT / q)
