# -*- coding: utf-8 -*-
"""用已登录的发布账号创建 QQ 频道（pd.qq.com 创建频道弹窗自动化）。

流程：打开 pd.qq.com（登录态在账号 profile 里）→ 点左侧「创建」→ 选公开/私密 →
下一步 → 上传头像（自动裁剪提交）→ 填名称/简介 → 点「立即创建」→ 读取
CreateGuild 接口响应里的 guild_id / guild_number。
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
from pathlib import Path

from . import browser as browsemod
from .publisher import detect_challenge

log = logging.getLogger("qq_feed.guild_create")
HOME = "https://pd.qq.com/"
_CREATE_API = "guild_create.CreateGuildService/CreateGuild"


class GuildCreateError(RuntimeError):
    pass


def qq_text_weight(s: str) -> float:
    """QQ 表单的长度口径：ASCII 可见字符 0.5，其它（中文/emoji）1。"""
    total = 0.0
    for ch in str(s or ""):
        o = ord(ch)
        total += 0.5 if 32 <= o <= 126 else 1.0
    return total


def _visible(page, loc) -> bool:
    try:
        return bool(loc.count() and loc.first.is_visible())
    except Exception:
        return False


def _toast_text(page) -> str:
    """取页面上当前显示的错误/提示文本（toast / 表单报错）。"""
    for sel in (".g-toast", ".toast", ".g-message", ".g-notice", ".fill-guild-info .text-error",
                ".line-text-content.text-error"):
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 5)):
                t = (loc.nth(i).inner_text() or "").strip()
                if t:
                    return t[:200]
        except Exception:
            continue
    return ""


def _body_hint(page) -> str:
    """从页面可见文本里找一句报错提示（兜底）。"""
    try:
        txt = page.locator("body").inner_text(timeout=1000) or ""
    except Exception:
        return ""
    for line in txt.splitlines():
        line = line.strip()
        if any(k in line for k in ("失败", "限制", "异常", "错误", "不符合", "无法", "上限", "资格")):
            return line[:160]
    return ""


def _wait_create_entry(page, timeout_s: float = 100.0) -> None:
    deadline = time.time() + timeout_s
    last_challenge = ""
    while time.time() < deadline:
        try:
            ch = detect_challenge(page)
            if ch:
                last_challenge = ch
        except Exception:
            pass
        if _visible(page, page.locator(".create-text")):
            return
        if _visible(page, page.locator(".app-login__button")):
            raise GuildCreateError("账号未登录 pd.qq.com，请先在「账号」里扫码登录后再创建")
        try:
            page.wait_for_timeout(700)
        except Exception:
            time.sleep(0.7)
    raise GuildCreateError(
        "打开 pd.qq.com 超时" + (f"（检测到验证码/校验：{last_challenge}）" if last_challenge else ""))


def _extract_error(body: dict) -> str:
    """从 CreateGuild 响应里提取可读错误信息。"""
    bits: list[str] = []

    def add(v):
        if isinstance(v, str):
            v = v.strip()
            if v and v.lower() not in ("success", "ok", "0") and v not in bits:
                bits.append(v)

    def walk(o, depth=0):
        if depth > 5 or not isinstance(o, (dict, list)):
            return
        if isinstance(o, list):
            for x in o:
                walk(x, depth + 1)
            return
        for k in ("tipMsg", "message", "str_prompt"):
            add(o.get(k))
        if isinstance(o.get("error"), dict):
            add(o["error"].get("message"))
        tp = o.get("text_prompt")
        if isinstance(tp, dict):
            for line in (tp.get("line_texts") or []):
                if isinstance(line, dict):
                    add(line.get("content"))
        sec = o.get("sec_ret")
        if isinstance(sec, dict):
            walk(sec, depth + 1)
        data = o.get("data")
        if isinstance(data, dict):
            if isinstance(data.get("sec_ret"), dict):
                walk(data["sec_ret"], depth + 1)
    walk(body)
    return "；".join(bits[:3])[:220]


def _make_default_avatar(path: Path) -> None:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (512, 512), (240, 232, 221))
    d = ImageDraw.Draw(im)
    d.ellipse((68, 68, 444, 444), fill=(139, 157, 119))
    d.ellipse((206, 140, 306, 240), fill=(250, 246, 241))
    d.pieslice((148, 268, 364, 484), 180, 360, fill=(250, 246, 241))
    im.save(path, "PNG")


def _decode_qq_bytes(val: str) -> str:
    """接口返回的 bytes 字段（如 guild_number）是 base64 编码的字符串，解码成明文。"""
    v = str(val or "").strip()
    if not v:
        return v
    try:
        import base64
        raw = base64.b64decode(v + "=" * (-len(v) % 4))
        dec = raw.decode("utf-8")
        if dec and all(32 <= ord(ch) < 127 for ch in dec):
            return dec
    except Exception:
        pass
    return v


def _parse_create_response(body: dict) -> tuple[str, str]:
    if not isinstance(body, dict):
        raise GuildCreateError("创建频道响应格式异常")
    retcode = body.get("retcode", 0)
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    sec = data.get("sec_ret") if isinstance(data.get("sec_ret"), dict) else {}
    action = 0
    try:
        action = int(sec.get("int64_action") or 0)
    except Exception:
        action = 0
    gid = str(data.get("guild_id") or "").strip()
    num = _decode_qq_bytes(str(data.get("guild_number") or "").strip())
    if retcode not in (0, None) or action > 0 or not gid or gid == "0":
        msg = _extract_error(body)
        if retcode == -200901 and not msg:
            msg = "创建频道次数已达上限"
        raise GuildCreateError(msg or f"创建频道失败（retcode={retcode}）")
    return gid, num


def create_guild(app, acc: dict, name: str, desc: str, gtype: int = 1,
                 avatar_bytes: bytes | None = None, avatar_ext: str = ".png",
                 timeout_s: float = 180.0) -> dict:
    """用 acc 的登录态浏览器创建一个 QQ 频道，返回 {ok, guild_id, guild_number, ...}。"""
    uin = str(acc.get("uin") or "").strip()
    name = str(name or "").strip()
    desc = str(desc or "").strip()
    gtype = 2 if int(gtype or 1) == 2 else 1
    if not uin:
        return {"ok": False, "error": "缺少账号 uin"}
    if not name:
        return {"ok": False, "error": "缺少频道名称"}
    if qq_text_weight(name) > 15:
        return {"ok": False, "error": "频道名称最多 15 个字（英文按 0.5 计）"}
    if qq_text_weight(desc) < 10:
        return {"ok": False, "error": "频道简介至少 10 个字"}
    if qq_text_weight(desc) > 300:
        return {"ok": False, "error": "频道简介最多 300 个字"}

    lock = app.lock_for(uin)
    if not lock.acquire(timeout=5.0):
        return {"ok": False, "error": f"账号 {uin} 的浏览器正被发布/检测/扫码占用，稍后再试"}

    tmpdir = Path(tempfile.mkdtemp(prefix="qq_guild_create_"))
    pw = ctx = None
    try:
        avatar_path = tmpdir / ("avatar" + (avatar_ext or ".png"))
        if avatar_bytes:
            avatar_path.write_bytes(avatar_bytes)
        else:
            _make_default_avatar(avatar_path)

        hp = bool((app.cfg.get("browser") or {}).get("headless_publish", False))
        log.info("创建频道：账号 %s 打开 pd.qq.com（%s / %s）", uin, name,
                 "私密" if gtype == 2 else "公开")
        pw, ctx = browsemod.launch(
            app.cfg, headless=hp, offscreen=not hp,
            profile_dir=acc.get("profile_dir"), uin=uin, proxy=acc.get("proxy") or "")
        page = browsemod.first_page(ctx)
        page.goto(HOME, wait_until="domcontentloaded", timeout=60_000)
        _wait_create_entry(page, timeout_s=100.0)

        # 1) 打开发起弹窗
        page.locator(".create-text").first.click()
        try:
            page.locator("button.next-button, button:has-text('下一步')").first.wait_for(
                state="visible", timeout=15_000)
        except Exception:
            raise GuildCreateError("未打开「创建频道」弹窗：" + (_toast_text(page) or _body_hint(page) or "页面无响应"))
        page.locator(f"input.radio-input[value='{gtype}']").first.check(force=True)
        page.wait_for_timeout(200)
        page.locator("button.next-button, button:has-text('下一步')").first.click()
        try:
            page.locator(".name-input-field").first.wait_for(state="visible", timeout=20_000)
        except Exception:
            raise GuildCreateError(
                "无法进入频道信息填写步骤：" + (_toast_text(page) or _body_hint(page) or "账号可能不满足创建资格"))

        # 2) 头像（上传后弹出裁剪框，点「提交」生成上传 key）
        file_input = page.locator(".fill-guild-info input[type=file]").first
        file_input.set_input_files(str(avatar_path))
        try:
            page.locator(".img-crop-dialog-0916").first.wait_for(state="visible", timeout=12_000)
            crop_submit = page.locator(".img-crop-dialog-0916 button:has-text('提交')").last
            crop_submit.click(timeout=8_000)
            # 等裁剪弹窗真正关闭（裁剪 + 上传头像 key 约 0.5-2s），否则它会挡住后续输入框
            try:
                page.locator(".img-crop-dialog-0916").first.wait_for(state="hidden", timeout=15_000)
            except Exception:
                pass
        except Exception as e:
            raise GuildCreateError("头像上传/裁剪失败：" + (_toast_text(page) or str(e)[:120]))
        page.wait_for_timeout(400)

        # 3) 名称 / 简介
        name_loc = page.locator(".name-input-field").first
        name_loc.click()
        name_loc.fill(name)
        desc_loc = page.locator(".description-textarea").first
        desc_loc.click()
        desc_loc.fill(desc)
        # 等名称审核（百度/腾讯敏感词检查，约 500ms 防抖）和提交按钮启用
        deadline = time.time() + 25.0
        submit_btn = page.locator("button.submit-button").first
        while time.time() < deadline:
            try:
                if submit_btn.is_enabled():
                    break
            except Exception:
                pass
            page.wait_for_timeout(300)
        else:
            hint = _toast_text(page)
            if not hint:
                try:
                    lineno = page.locator(".fill-guild-info .line-text-container").all_inner_texts()
                    hint = " ".join(x.strip() for x in lineno if x.strip())[:200]
                except Exception:
                    hint = ""
            raise GuildCreateError("表单未通过校验：" + (hint or "名称/简介/头像不符合要求，或名称未通过审核"))

        # 4) 立即创建，抓 CreateGuild 响应
        log.info("创建频道：提交 %s（账号 %s）", name, uin)
        try:
            with page.expect_response(
                    lambda r: _CREATE_API in r.url and r.request.method == "POST",
                    timeout=60_000) as ri:
                submit_btn.click()
            resp = ri.value
            try:
                body = resp.json()
            except Exception:
                try:
                    body = json.loads(resp.text() or "{}")
                except Exception:
                    body = {}
        except Exception as e:
            raise GuildCreateError("点击创建后未收到响应：" + (_toast_text(page) or _body_hint(page) or str(e)[:140]))

        gid, num = _parse_create_response(body)
        try:
            page.wait_for_timeout(800)
        except Exception:
            pass
        log.info("创建频道成功：账号 %s %s → guild_id=%s guild_number=%s", uin, name, gid, num)
        return {"ok": True, "uin": uin, "name": name, "type": gtype,
                "guild_id": gid, "guild_number": num,
                "share_url": f"https://pd.qq.com/g/{num}" if num else ""}
    except GuildCreateError as e:
        log.warning("创建频道失败（账号 %s %s）：%s", uin, name, e)
        return {"ok": False, "error": str(e)}
    except Exception as e:
        log.exception("创建频道异常（账号 %s %s）", uin, name)
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    finally:
        if pw is not None:
            try:
                browsemod.close(pw, ctx)
            except Exception:
                pass
        try:
            lock.release()
        except RuntimeError:
            pass
        shutil.rmtree(tmpdir, ignore_errors=True)
