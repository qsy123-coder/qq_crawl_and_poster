# -*- coding: utf-8 -*-
"""本机控制台紧急控制：通过 SSH 白名单调用服务器 tg_feed.cron control。

只允许固定动作，参数在本地校验并用 shlex.quote 转义；不拼接任意命令。
"""
from __future__ import annotations

import json
import logging
import re
import shlex
import subprocess
from datetime import datetime

from . import remote_sync

log = logging.getLogger("tg_feed.control")

_CH_RE = re.compile(r"^@?[A-Za-z0-9_]{3,64}$")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _hidden_kwargs() -> dict:
    return remote_sync._hidden_kwargs()


def _int_in(v, lo: int, hi: int, name: str) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是数字")
    if not (lo <= n <= hi):
        raise ValueError(f"{name} 范围 {lo}-{hi}")
    return n


def build_action_args(action: str, params: dict | None) -> tuple[list[str], int]:
    """返回 (服务器 control 参数列表, ssh 超时秒数)。非法参数抛 ValueError。"""
    p = params or {}
    act = str(action or "").strip()
    if act == "collect_now":
        return ["collect-now"], 180
    if act == "pause":
        return ["pause"], 45
    if act == "resume":
        return ["resume"], 45
    if act == "publish_next":
        return ["publish-next"], 120
    if act == "update_config":
        args = ["set-config"]
        if p.get("max_per_day") not in (None, ""):
            args += ["--max-per-day", str(_int_in(p.get("max_per_day"), 1, 200, "每日上限"))]
        if p.get("gap_minutes") not in (None, ""):
            args += ["--gap-minutes", str(_int_in(p.get("gap_minutes"), 1, 240, "间隔分钟"))]
        for key, flag in (("window_start", "--window-start"), ("window_end", "--window-end")):
            v = str(p.get(key) or "").strip()
            if v:
                if not _HHMM_RE.match(v):
                    raise ValueError("窗口时间格式应为 HH:MM")
                args += [flag, v]
        if len(args) == 1:
            raise ValueError("没有要修改的参数")
        return args, 45
    if act == "source_toggle":
        ch = str(p.get("channel") or "").strip()
        if not _CH_RE.match(ch):
            raise ValueError("频道格式不对（@用户名，3-64 位字母数字下划线）")
        en = 1 if p.get("enabled") in ("1", 1, True, "true", "True") else 0
        return ["source-toggle", "--channel", ch, "--enabled", str(en)], 45
    if act == "source_add":
        ch = str(p.get("channel") or "").strip()
        if not _CH_RE.match(ch):
            raise ValueError("频道格式不对（@用户名，3-64 位字母数字下划线）")
        name = str(p.get("name") or "").strip()[:60]
        args = ["source-add", "--channel", ch]
        if name:
            args += ["--name", name]
        return args, 90
    raise ValueError("不支持的控制动作")


def run_control(cfg: dict, action: str, params: dict | None = None,
                refresh: bool = True, timeout: int | None = None) -> dict:
    r = remote_sync.remote_cfg(cfg)
    if not r["enabled"]:
        return {"ok": False, "error": "未启用服务器托管（remote.enabled=false）"}
    try:
        cargs, tmo = build_action_args(action, params)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    host = r["ssh_host"]
    rdir = r["remote_dir"].rstrip("/")
    py = rdir + "/venv/bin/python"
    py_cmd = " ".join(shlex.quote(x) for x in ([py, "-m", "tg_feed.cron", "control"] + cargs))
    remote_cmd = (f"cd {shlex.quote(rdir)} && sudo -u tgfeed env HOME={shlex.quote(rdir)} "
                  f"{py_cmd}")
    started = datetime.now()
    try:
        cp = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, remote_cmd],
            capture_output=True, text=True, timeout=int(timeout or tmo),
            encoding="utf-8", errors="replace", **_hidden_kwargs())
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"控制命令超时（{timeout or tmo}s）"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    raw = (cp.stdout or "").strip()
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        err = (cp.stderr or raw or "").strip()[:300]
        return {"ok": False, "error": f"控制命令返回异常：{err}"}
    try:
        res = json.loads(raw[i:j + 1])
    except ValueError:
        return {"ok": False, "error": "控制命令返回非 JSON：" + raw[:200]}
    res["action"] = action
    res["elapsed_ms"] = int((datetime.now() - started).total_seconds() * 1000)
    if refresh:
        try:
            sync = remote_sync.fetch_once(cfg, include_media=False)
            res["refreshed"] = bool(sync.get("ok"))
            if sync.get("ok"):
                remote_sync._write_status(**sync)
        except Exception:
            res["refreshed"] = False
    return res
