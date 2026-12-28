# -*- coding: utf-8 -*-
"""本地控制台只读镜像：定时从 lan-old 拉取 tg_feed 快照（DB + 媒体）。

配置在 data/tg_secrets.yaml（gitignore）或 config.yaml 的 tg.remote：
  tg:
    remote:
      enabled: true
      ssh_host: "lan-old"
      remote_dir: "/opt/tg_feed"
      read_db: "data/tg_remote.db"
      interval_seconds: 15
      sync_media: true
"""
from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config as tgcfg

log = logging.getLogger("tg_feed.remote_sync")

_STARTED = False
_STATUS_FILE = "tg_remote_sync.json"
_REMOTE_STATUS_FILE = "tg_remote_status.json"


def remote_cfg(cfg: dict | None) -> dict:
    tg = tgcfg.tg_cfg(cfg)
    r = tg.get("remote") or {}
    return {
        "enabled": bool(r.get("enabled")),
        "ssh_host": str(r.get("ssh_host") or "lan-old"),
        "remote_dir": str(r.get("remote_dir") or "/opt/tg_feed"),
        "read_db": str(r.get("read_db") or "data/tg_remote.db"),
        "interval_seconds": max(5, int(r.get("interval_seconds") or 15)),
        "sync_media": bool(r.get("sync_media", True)),
    }


def _status_path() -> Path:
    return tgcfg.ROOT / "data" / _STATUS_FILE


def read_status() -> dict:
    p = _status_path()
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_remote_status() -> dict:
    """服务器 cron status 生成的看板 JSON（data/tg_remote_status.json）。"""
    p = tgcfg.ROOT / "data" / _REMOTE_STATUS_FILE
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_status(**kw) -> None:
    try:
        p = _status_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _hidden_kwargs() -> dict:
    """Windows 下 pythonw 启动 ssh/scp 时不弹出黑色终端窗口。"""
    kw = {"stdin": subprocess.DEVNULL}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kw["startupinfo"] = si
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return kw


def _run(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace", **_hidden_kwargs())


def fetch_once(cfg: dict, timeout: int = 30, include_media: bool = True) -> dict:
    r = remote_cfg(cfg)
    if not r["enabled"]:
        return {"ok": False, "skipped": "disabled"}
    host = r["ssh_host"]
    rdir = r["remote_dir"]
    remote_db = rdir.rstrip("/") + "/data/tg_feed.db"
    remote_snap = rdir.rstrip("/") + "/data/snapshot.db"
    py = rdir.rstrip("/") + "/venv/bin/python"
    remote_code = (
        "import sqlite3,os;"
        f"s=sqlite3.connect({remote_db!r});"
        f"d=sqlite3.connect({remote_snap!r});"
        "s.backup(d);d.close();s.close();"
        f"os.chmod({remote_snap!r},0o644)"
    )
    cmd = ("cd %s && sudo -u tgfeed env HOME=%s %s -c %s"
           % (rdir, rdir, py, json.dumps(remote_code)))
    try:
        cp = _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd],
                  timeout=timeout)
        if cp.returncode != 0:
            err = (cp.stderr or cp.stdout or "").strip()[:300]
            return {"ok": False, "error": f"ssh snapshot failed: {err}"}
        local_db = tgcfg.resolve_path(r["read_db"], "data/tg_remote.db")
        local_db.parent.mkdir(parents=True, exist_ok=True)
        tmp = local_db.with_suffix(local_db.suffix + ".tmp")
        cp2 = _run(["scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                    f"{host}:{remote_snap}", str(tmp)], timeout=timeout)
        if cp2.returncode != 0 or not tmp.is_file():
            err = (cp2.stderr or cp2.stdout or "").strip()[:300]
            return {"ok": False, "error": f"scp snapshot failed: {err}"}
        tmp.replace(local_db)
        out = {"ok": True, "db": str(local_db),
               "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        # 拉取服务器 cron status 看板 JSON（失败不影响 DB 同步）
        try:
            scmd = (f"cd {rdir} && sudo -u tgfeed env HOME={rdir} {py} -m tg_feed.cron status")
            cp4 = _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, scmd],
                       timeout=max(timeout, 25))
            if cp4.returncode == 0:
                raw = cp4.stdout or ""
                i, j = raw.find("{"), raw.rfind("}")
                if i >= 0 and j > i:
                    js = json.loads(raw[i:j + 1])
                    sp = tgcfg.ROOT / "data" / _REMOTE_STATUS_FILE
                    tmp2 = sp.with_suffix(sp.suffix + ".tmp")
                    tmp2.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
                    tmp2.replace(sp)
                    out["status_ok"] = True
                    out["status_at"] = js.get("server_time")
                else:
                    out["status_ok"] = False
                    out["status_error"] = "empty status output"
            else:
                out["status_ok"] = False
                out["status_error"] = ((cp4.stderr or cp4.stdout or "").strip()[:200])
        except Exception as e:
            out["status_ok"] = False
            out["status_error"] = str(e)[:200]
        if r["sync_media"] and include_media:
            try:
                mcmd = f"sudo -u tgfeed tar -cf - -C {rdir.rstrip('/')}/data media"
                cp3 = subprocess.run(
                    ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, mcmd],
                    capture_output=True, timeout=max(timeout, 45), **_hidden_kwargs())
                if cp3.returncode == 0 and cp3.stdout and len(cp3.stdout) < 80 * 1024 * 1024:
                    base = tgcfg.ROOT / "data" / "tg"
                    base.mkdir(parents=True, exist_ok=True)
                    with tarfile.open(fileobj=io.BytesIO(cp3.stdout), mode="r:") as tf:
                        for m in tf.getmembers():
                            name = m.name.replace("\\", "/")
                            if name.startswith("/") or ".." in name.split("/"):
                                continue
                            tf.extract(m, path=str(base))
                    out["media_synced"] = True
                else:
                    out["media_synced"] = False
            except Exception as e:
                out["media_synced"] = False
                out["media_error"] = str(e)[:200]
        return out
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "ssh/scp timeout"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def start(app, interval: int | None = None) -> None:
    global _STARTED
    if _STARTED:
        return
    r = remote_cfg(app.cfg)
    if not r["enabled"]:
        return
    _STARTED = True
    sec = int(interval or r["interval_seconds"])

    def loop():
        # 首次立即同步
        last_media = 0.0
        while True:
            try:
                res = fetch_once(app.cfg)
                res["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                _write_status(**res)
                if not res.get("ok"):
                    log.warning("TG 远程状态同步失败：%s", res.get("error"))
            except Exception as e:
                log.exception("TG 远程状态同步异常")
                _write_status(ok=False, error=str(e),
                              at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            time.sleep(sec)

    threading.Thread(target=loop, daemon=True, name="tg-remote-sync").start()
