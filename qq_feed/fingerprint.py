# -*- coding: utf-8 -*-
"""每账号稳定浏览器指纹。

- 首次按 uin 生成并落盘 data/fingerprints/<uin>.json，之后每次启动复用；
- 四个维度（viewport/UA/硬件/WebGL/canvas seed）在账号间尽量错开；
- build_init_script() 生成注入脚本：硬件参数、WebGL、Canvas 确定性噪声、
  WebRTC 屏蔽、webdriver 隐藏（与外层 _STEALTH 兼容）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from datetime import datetime
from pathlib import Path

from .config import ROOT

log = logging.getLogger("qq_feed.fingerprint")
FP_DIR = ROOT / "data" / "fingerprints"

VIEWPORTS = [
    {"width": 1920, "height": 1080, "dpr": 1.0, "screen": {"width": 1920, "height": 1080}},
    {"width": 1536, "height": 864, "dpr": 1.25, "screen": {"width": 1920, "height": 1080}},
    {"width": 1440, "height": 900, "dpr": 1.0, "screen": {"width": 1440, "height": 900}},
    {"width": 1366, "height": 768, "dpr": 1.0, "screen": {"width": 1366, "height": 768}},
    {"width": 1600, "height": 900, "dpr": 1.25, "screen": {"width": 1920, "height": 1080}},
    {"width": 1280, "height": 720, "dpr": 1.5, "screen": {"width": 1920, "height": 1080}},
]
CORES = [4, 8, 12, 16]
MEMORY = [4, 8, 16]
GL = [
    ("Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)",
     "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)",
     "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)",
     "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
]
_CHROME_VER = None


def _chrome_version() -> str:
    """读取本机 Chrome 完整版本（失败回退 158.0.0.0）。"""
    global _CHROME_VER
    if _CHROME_VER:
        return _CHROME_VER
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    ver = ""
    for p in cands:
        if not Path(p).is_file():
            continue
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-Item '{p}').VersionInfo.ProductVersion"],
                capture_output=True, text=True, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ver = (out.stdout or "").strip().splitlines()[-1].strip()
            if ver:
                break
        except Exception:
            pass
    if not ver:
        ver = "158.0.0.0"
    _CHROME_VER = ver
    return ver


def _seed(uin: str) -> int:
    return int(hashlib.sha1(str(uin).encode()).hexdigest()[:12], 16)


def _path(uin: str) -> Path:
    return FP_DIR / f"{uin}.json"


def _read_existing(except_uin: str) -> list[dict]:
    out = []
    if not FP_DIR.is_dir():
        return out
    for f in FP_DIR.glob("*.json"):
        if f.stem == str(except_uin):
            continue
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                out.append(d)
        except Exception:
            continue
    return out


def get_fingerprint(cfg: dict, uin: str, refresh: bool = False) -> dict | None:
    uin = str(uin or "").strip()
    if not uin:
        return None
    p = _path(uin)
    if p.is_file() and not refresh:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("user_agent") and d.get("viewport"):
                return d
        except Exception:
            pass

    base_ver = _chrome_version()
    parts = base_ver.split(".")
    major = int(parts[0]) if parts and parts[0].isdigit() else 158
    existing = _read_existing(uin)
    used_vp = {d.get("viewport", {}).get("width") for d in existing}
    used_cores = {d.get("hardware_concurrency") for d in existing}
    used_gl = {d.get("gl_renderer") for d in existing}
    used_ua = {d.get("user_agent") for d in existing}
    seed = _seed(uin)
    chosen = None
    for attempt in range(128):
        h = (seed + attempt * 7919) & 0xFFFFFFFFFFFF
        vp = VIEWPORTS[h % len(VIEWPORTS)]
        cores = CORES[(h // 7) % len(CORES)]
        mem = MEMORY[(h // 11) % len(MEMORY)]
        gl = GL[(h // 13) % len(GL)]
        # TEO 校验要求 UA 与实际 Chrome 版本一致，不能往低版本伪造；
        # 账号差异靠 viewport/硬件/WebGL/canvas seed，UA 统一用本机真实完整版本
        mj = major
        patch = 40 + ((h // 19) % 20)
        ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{base_ver} Safari/537.36")
        if (vp["width"] not in used_vp and cores not in used_cores
                and gl[1] not in used_gl):
            chosen = (vp, cores, mem, gl, ua, mj, patch)
            break
    if chosen is None:
        vp = VIEWPORTS[seed % len(VIEWPORTS)]
        gl = GL[(seed // 13) % len(GL)]
        chosen = (vp, CORES[seed % len(CORES)], MEMORY[seed % len(MEMORY)], gl,
                  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  f"(KHTML, like Gecko) Chrome/{base_ver} Safari/537.36",
                  major, 50)
    vp, cores, mem, gl, ua, mj, patch = chosen
    fp = {
        "uin": uin,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "user_agent": ua,
        "viewport": {"width": vp["width"], "height": vp["height"]},
        "device_scale_factor": vp["dpr"],
        "screen": vp["screen"],
        "hardware_concurrency": cores,
        "device_memory": mem,
        "platform": "Win32",
        "gl_vendor": gl[0],
        "gl_renderer": gl[1],
        "locale": "zh-CN",
        "timezone": "Asia/Shanghai",
        "canvas_seed": f"{(seed ^ (mj << 8) ^ patch):08x}",
        "audio_seed": f"{((seed >> 5) ^ patch):08x}",
    }
    try:
        FP_DIR.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(fp, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
        log.info("生成账号 %s 指纹：%s×%s cores=%s gl=%s", uin,
                 fp["viewport"]["width"], fp["viewport"]["height"], cores,
                 gl[1][:40])
    except Exception:
        log.warning("保存指纹失败 %s", uin, exc_info=True)
    return fp


def build_init_script(fp: dict) -> str:
    """把指纹注入页面（在页面脚本执行前）。所有改动都 try/catch，失败不影响页面。"""
    data = json.dumps({
        "cores": int(fp.get("hardware_concurrency") or 8),
        "mem": int(fp.get("device_memory") or 8),
        "platform": fp.get("platform") or "Win32",
        "glVendor": fp.get("gl_vendor") or "",
        "glRenderer": fp.get("gl_renderer") or "",
        "canvasSeed": fp.get("canvas_seed") or "00000000",
        "audioSeed": fp.get("audio_seed") or "00000000",
        "locale": fp.get("locale") or "zh-CN",
        "timezone": fp.get("timezone") or "Asia/Shanghai",
    }, ensure_ascii=False)
    return r"""
(() => {
  const FP = %s;
  const def = (obj, prop, val) => {
    try { Object.defineProperty(obj, prop, { get: () => val, configurable: true }); } catch (e) {}
  };
  def(navigator, 'webdriver', undefined);
  def(navigator, 'hardwareConcurrency', FP.cores);
  def(navigator, 'deviceMemory', FP.mem);
  def(navigator, 'platform', FP.platform);
  def(navigator, 'languages', ['zh-CN', 'zh']);
  try { Object.defineProperty(navigator, 'plugins', { get: () => [1,2,3,4,5], configurable: true }); } catch (e) {}
  try {
    if (navigator.userAgentData) {
      Object.defineProperty(navigator, 'userAgentData', {
        get: () => ({ brands: [{ brand: 'Not/A)Brand', version: '8' }], mobile: false, platform: 'Windows' }),
        configurable: true
      });
    }
  } catch (e) {}
  // ---- WebGL vendor/renderer ----
  const patchGL = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {
      try {
        if (p === 37445 && FP.glVendor) return FP.glVendor;      // UNMASKED_VENDOR_WEBGL
        if (p === 37446 && FP.glRenderer) return FP.glRenderer;  // UNMASKED_RENDERER_WEBGL
      } catch (e) {}
      return orig.apply(this, arguments);
    };
  };
  try { patchGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype); } catch (e) {}
  try { patchGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype); } catch (e) {}
  // ---- Canvas 确定性微扰（同号每次一致，不同号不同）----
  const seedInt = parseInt(FP.canvasSeed, 16) >>> 0 || 1;
  const hbit = (i) => {
    let x = (seedInt + Math.imul(i, 2654435761)) >>> 0;
    x ^= x >>> 15; x = Math.imul(x, 2246822519) >>> 0;
    return x & 1;
  };
  try {
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function () {
      try {
        const ctx = this.getContext && this.getContext('2d');
        if (ctx && this.width > 0 && this.height > 0) {
          const x = hbit(1) ? 0 : Math.min(this.width - 1, 1 + (seedInt %% Math.min(this.width, 7)));
          const y = hbit(2) ? 0 : Math.min(this.height - 1, 1 + ((seedInt >>> 3) %% Math.min(this.height, 7)));
          const old = ctx.getImageData(x, y, 1, 1);
          const d = new Uint8ClampedArray(old.data);
          const n = new Uint8ClampedArray([d[0] ^ hbit(3), d[1] ^ hbit(4), d[2], d[3]]);
          ctx.putImageData(new ImageData(n, 1, 1), x, y);
          const res = origToDataURL.apply(this, arguments);
          ctx.putImageData(old, x, y);
          return res;
        }
      } catch (e) {}
      return origToDataURL.apply(this, arguments);
    };
  } catch (e) {}
  try {
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function () {
      const res = origGetImageData.apply(this, arguments);
      try {
        if (res && res.data && res.data.length >= 4) {
          res.data[0] = (res.data[0] ^ hbit(5)) & 255;
          res.data[1] = (res.data[1] ^ hbit(6)) & 255;
        }
      } catch (e) {}
      return res;
    };
  } catch (e) {}
  // ---- WebRTC 屏蔽（配合 --force-webrtc-ip-handling-policy，防本机 IP 泄露）----
  try { Object.defineProperty(window, 'RTCPeerConnection', { value: undefined, configurable: true }); } catch (e) {}
  try { Object.defineProperty(window, 'webkitRTCPeerConnection', { value: undefined, configurable: true }); } catch (e) {}
  try { Object.defineProperty(window, 'RTCDataChannel', { value: undefined, configurable: true }); } catch (e) {}
})();
""" % data
