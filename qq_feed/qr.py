# -*- coding: utf-8 -*-
"""从登录页抓二维码。

腾讯频道登录用的是 xui.ptlogin2.qq.com 的 iframe，二维码在 iframe 内部，
且是动态 canvas / 带签名图，取不到稳定的原始 URL —— 只能截图。

`capture(page)` 返回 PNG 字节，直接给网页端 <img> 用；
`capture(page, out_path)` 额外落盘，沿用 CLI 的行为。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def _shot(el: Any, out_path: Path | None) -> bytes | None:
    if out_path is not None:
        el.screenshot(path=str(out_path))
        return None
    return el.screenshot()


def capture(page: Any, out_path: Path | None = None) -> tuple[bytes | None, str]:
    """截当前登录二维码。返回 (png 字节或 None, 来源标记)。"""
    try:
        page.wait_for_selector("iframe[src*='ptlogin2'], iframe[src*='xui']", timeout=15_000)
    except Exception:
        pass
    page.wait_for_timeout(2500)

    # 1) ptlogin2 iframe 内的二维码
    #    实测 QQ 的二维码是 <img id="qrlogin_img" class="qrImg" src="...ptqrshow...">，只有 87x87。
    for fr in page.frames:
        if "ptlogin2" not in fr.url and "xui.qq.com" not in fr.url:
            continue
        for sel in ("#qrlogin_img", "img.qrImg", "img[src*='ptqrshow']", "#qrImg",
                    "img[src*='qrcode']", "#qrcode img", ".qrImg", "canvas", "img"):
            try:
                loc = fr.locator(sel)
                if not loc.count():
                    continue
                el = loc.first
                box = el.bounding_box()
                if box and box["width"] >= 60 and box["height"] >= 60 \
                        and abs(box["width"] - box["height"]) < 20:
                    return _shot(el, out_path), f"iframe:{sel}"
            except Exception:
                continue
        try:
            return _shot(fr.locator("body"), out_path), "iframe:body"
        except Exception:
            pass

    # 2) iframe 元素整体
    frames = page.locator("iframe")
    best = None
    for i in range(frames.count()):
        el = frames.nth(i)
        try:
            box = el.bounding_box()
            if box and box["width"] > 250 and box["height"] > 250:
                if best is None or box["width"] > best[1]["width"]:
                    best = (el, box)
        except Exception:
            continue
    if best:
        return _shot(best[0], out_path), "iframe-element"

    # 3) 主文档兜底
    for sel in ("img[src*='ptqrshow']", "[class*='qrcode'] img", "[class*='qr'] img", "canvas"):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 40)):
            el = loc.nth(i)
            try:
                box = el.bounding_box()
                if box and box["width"] >= 100 and abs(box["width"] - box["height"]) < 40:
                    return _shot(el, out_path), f"{sel}[{i}]"
            except Exception:
                continue

    return _shot(page, out_path), "fullpage"


def qr_src(page: Any) -> str:
    """当前二维码 <img> 的 src（带随机 t 参数），用来判断 ptlogin 是否换了新码。"""
    for fr in page.frames:
        if "ptlogin2" not in fr.url and "xui.qq.com" not in fr.url:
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
        if "ptlogin2" not in fr.url and "xui.qq.com" not in fr.url:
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
