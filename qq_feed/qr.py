# -*- coding: utf-8 -*-
"""从登录页抓二维码。

腾讯频道登录用的是 xui.ptlogin2.qq.com 的 iframe，二维码在 iframe 内部，
且是动态 canvas / 带签名图，取不到稳定的原始 URL —— 只能截图。

注意：对跨域 iframe 里的元素直接 el.screenshot() 会卡在 “waiting for fonts
to load”，实测要 25s+；这里优先在 iframe 内用 canvas 把二维码图片导出成
PNG dataURL（~10ms），失败再退回 page.screenshot(clip=...)（~40ms），
都比元素截图快两个数量级。

`capture(page)` 返回 PNG 字节，直接给网页端 <img> 用；
`capture(page, out_path)` 额外落盘，沿用 CLI 的行为。
"""
from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Any

QR_SELECTORS = ("#qrlogin_img", "img.qrImg", "img[src*='ptqrshow']", "#qrImg",
                "img[src*='qrcode']", "#qrcode img", ".qrImg", "canvas", "img")

_JS_STATE = """(sel) => {
  const e = document.querySelector(sel);
  if (!e) return null;
  if (e.tagName === 'CANVAS') {
    return {kind: 'canvas', w: e.width || 0, h: e.height || 0};
  }
  if (e.tagName === 'IMG') {
    return {kind: 'img', w: e.naturalWidth || 0, h: e.naturalHeight || 0,
            complete: !!e.complete, src: e.src || ''};
  }
  return {kind: 'el', w: 0, h: 0};
}"""

_JS_CANVAS = """(sel) => {
  const e = document.querySelector(sel);
  if (!e) return '';
  try {
    if (e.tagName === 'CANVAS') return e.toDataURL('image/png');
    if (e.tagName === 'IMG') {
      if (!e.complete || !e.naturalWidth) return '';
      const c = document.createElement('canvas');
      c.width = e.naturalWidth;
      c.height = e.naturalHeight;
      c.getContext('2d').drawImage(e, 0, 0);
      return c.toDataURL('image/png');
    }
  } catch (x) {}
  return '';
}"""


def is_ptlogin(frame: Any) -> bool:
    """是否 ptlogin2 登录 iframe。"""
    try:
        u = getattr(frame, "url", "") or ""
    except Exception:
        return False
    return "ptlogin2" in u or "xui.qq.com" in u


def _write(data: bytes, out_path: Path | None) -> bytes:
    if out_path is not None:
        Path(out_path).write_bytes(data)
    return data


def _decode_data_url(url: str) -> bytes | None:
    if not url or "," not in url:
        return None
    try:
        return base64.b64decode(url.split(",", 1)[1])
    except Exception:
        return None


def _capture_qr(page: Any, out_path: Path | None, wait_ms: int) -> tuple[bytes | None, str]:
    """在 ptlogin iframe 里轮询二维码图片，加载出来就立即取图。"""
    deadline = time.time() + wait_ms / 1000.0
    while time.time() < deadline:
        for fr in page.frames:
            if not is_ptlogin(fr):
                continue
            for sel in QR_SELECTORS:
                try:
                    loc = fr.locator(sel)
                    if not loc.count():
                        continue
                    # 必须真实可见（≥60px 方图）：代理慢时 ptlogin 先渲染「密码登录」
                    # 视图，二维码 img 可能已在 DOM 但隐藏/未加载，此时不能当二维码截。
                    box = loc.first.bounding_box()
                    if not box or box["width"] < 60 or box["height"] < 60:
                        continue
                    st = fr.evaluate(_JS_STATE, sel) or {}
                    kind = st.get("kind")
                    w = int(st.get("w") or 0)
                    h = int(st.get("h") or 0)
                    if kind == "img":
                        if not st.get("complete") or w < 60 or h < 60:
                            continue
                        if abs(w - h) >= max(20, w * 0.25):
                            continue
                    elif kind == "canvas":
                        if w < 60 or h < 60:
                            continue
                    else:
                        continue
                    # 1) iframe 内 canvas 导出（ptqrshow 与 iframe 同源，不污染 canvas）
                    data = _decode_data_url(fr.evaluate(_JS_CANVAS, sel) or "")
                    if data and data[:8] == b"\x89PNG\r\n\x1a\n":
                        return _write(data, out_path), f"iframe:{sel}"
                    # 2) 主页面 clip 截图（禁用 el.screenshot：跨域 iframe 会等字体 25s+）
                    data = page.screenshot(clip=box)
                    return _write(data, out_path), f"iframe:{sel}"
                except Exception:
                    continue
        time.sleep(0.1)
    return None, ""


def capture(page: Any, out_path: Path | None = None,
            wait_ms: int = 45_000) -> tuple[bytes | None, str]:
    """截当前登录二维码。返回 (png 字节或 None, 来源标记)。"""
    try:
        page.wait_for_selector("iframe[src*='ptlogin2'], iframe[src*='xui']", timeout=8_000)
    except Exception:
        pass

    # 1) ptlogin2 iframe 内的二维码
    #    实测 QQ 的二维码是 <img id="qrlogin_img" class="qrImg" src="...ptqrshow...">。
    data, src = _capture_qr(page, out_path, wait_ms)
    if data:
        return data, src

    # ptlogin iframe 已出现但二维码还没加载完（慢代理下先渲染「密码登录」视图，
    # 资源加载好才切到扫码）：不要把密码登录页返回给前端，交给调用方稍后重试。
    try:
        if any(is_ptlogin(f) for f in page.frames):
            return None, "ptlogin-loading"
    except Exception:
        pass

    # 2) iframe 元素整体（用 page.screenshot clip，不要元素截图）
    try:
        frames = page.locator("iframe")
        best = None
        for i in range(frames.count()):
            el = frames.nth(i)
            try:
                box = el.bounding_box()
            except Exception:
                continue
            if box and box["width"] > 250 and box["height"] > 250:
                if best is None or box["width"] > best["width"]:
                    best = box
        if best:
            return _write(page.screenshot(clip=best), out_path), "iframe-element"
    except Exception:
        pass

    # 3) 主文档兜底
    for sel in ("img[src*='ptqrshow']", "[class*='qrcode'] img", "[class*='qr'] img", "canvas"):
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 40)):
                el = loc.nth(i)
                try:
                    box = el.bounding_box()
                    if box and box["width"] >= 100 and abs(box["width"] - box["height"]) < 40:
                        return _write(page.screenshot(clip=box), out_path), f"{sel}[{i}]"
                except Exception:
                    continue
        except Exception:
            continue

    return _write(page.screenshot(), out_path), "fullpage"


def qr_src(page: Any) -> str:
    """当前二维码 <img> 的 src（带随机 t 参数），用来判断 ptlogin 是否换了新码。"""
    for fr in page.frames:
        if not is_ptlogin(fr):
            continue
        try:
            v = fr.evaluate(
                "() => { const e = document.querySelector('#qrlogin_img');"
                " return e ? e.src : ''; }")
            if v:
                return str(v)
        except Exception:
            continue
    return ""


def refresh(page: Any) -> bool:
    """点一下二维码——过期后 ptlogin 会重新下发一张。"""
    for fr in page.frames:
        if not is_ptlogin(fr):
            continue
        for sel in ("#qrlogin_img", "img[src*='ptqrshow']", "#qr_tips_menban"):
            try:
                loc = fr.locator(sel)
                if loc.count():
                    loc.first.click(timeout=2000)
                    return True
            except Exception:
                continue
    return False
