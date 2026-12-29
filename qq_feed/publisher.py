# -*- coding: utf-8 -*-
"""在目标频道页用已登录账号（2175075194）发帖。

流程：打开目标频道分享页 -> 聚焦编辑器 -> 写入正文 -> 上传图片/视频 -> 选版块 -> 点“发表”。
所有 DOM 选择器都带多级回退；失败时截图到 logs/。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from playwright.sync_api import BrowserContext, Page

from . import violation as violmod

log = logging.getLogger("qq_feed.publisher")

EDITABLE_SELECTORS = [
    ".editor-area [contenteditable='true']",
    ".editor-root-container [contenteditable='true']",
    "[contenteditable='true']",
    ".ProseMirror",
    ".ql-editor",
    ".editor-area textarea",
    "textarea",
]


class LoginRequired(RuntimeError):
    pass


class PublishError(RuntimeError):
    pass


class RiskBlocked(RuntimeError):
    """页面出现验证码/校验页/平台限制提示。"""
    pass


_CHALLENGE_TEXT = re.compile(
    r"验证码|安全验证|滑块|人机验证|操作频繁|操作过于频繁|环境异常|访问受限|请求过于频繁")
_CHALLENGE_SELECTORS = (
    "iframe[src*='captcha']", ".gcaptcha", "#gcaptcha", ".tcaptcha",
    ".captcha", ".verify-slider", ".slider-verify",
)


def detect_challenge(page: Page) -> str:
    """检测页面是否出现验证码/安全校验/限流提示，返回命中文本（空=没发现）。"""
    try:
        txt = page.locator("body").inner_text(timeout=1500) or ""
    except Exception:
        txt = ""
    m = _CHALLENGE_TEXT.search(txt)
    if m:
        return m.group(0)
    try:
        if "captcha" in (page.url or "").lower():
            return "captcha-url"
    except Exception:
        pass
    for sel in _CHALLENGE_SELECTORS:
        try:
            if page.locator(sel).count():
                return sel
        except Exception:
            continue
    return ""


def _shot(page: Page, log_dir: str, name: str) -> str:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    path = str(Path(log_dir) / f"{name}_{int(time.time())}.png")
    try:
        page.screenshot(path=path, full_page=False)
    except Exception:
        pass
    return path


def _wait_ready(page: Page, timeout_ms: int = 90_000) -> None:
    """等反爬 JS 挑战跑完、SPA 把编辑器（或登录按钮）渲染出来。

    现在 pd.qq.com 会先返回 TEO/gcaptcha 挑战页，JS 解完后自动 reload；
    固定 sleep 会正好撞在空白页上，所以轮询等待关键元素。
    挑战页是全白脚本页，解算耗时不稳定（10~60s），给足 90 秒。
    """
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.locator(".editor-area, [contenteditable='true'], "
                            ".app-login__button").count():
                return
        except Exception:
            pass
        try:
            page.wait_for_timeout(700)
        except Exception:
            time.sleep(0.7)


def _find_editable(page: Page):
    for sel in EDITABLE_SELECTORS:
        loc = page.locator(sel)
        if loc.count() and loc.first.is_visible():
            return loc.first, sel
    return None, None


def _focus_editor(page: Page) -> tuple:
    """点开编辑器并返回可编辑元素。"""
    for attacker in (".editor-area", ".editor-header.pointer", ".editor-root-container"):
        loc = page.locator(attacker)
        if loc.count() and loc.first.is_visible():
            try:
                loc.first.click(timeout=3000)
                page.wait_for_timeout(600)
            except Exception:
                pass
            el, sel = _find_editable(page)
            if el:
                return el, sel
    # 最后一个手段：直接等 contenteditable 出现
    try:
        page.wait_for_selector("[contenteditable='true'], textarea", timeout=8000)
    except Exception:
        pass
    return _find_editable(page)


def _live_text(page: Page, sel: str) -> str:
    """按选择器重新取元素读文本，避免 ProseMirror 重渲染后句柄失效。"""
    try:
        return page.evaluate(
            """s => { const e = document.querySelector(s);
                       return e ? (e.isContentEditable ? e.innerText : (e.value || '')) : ''; }""",
            sel)
    except Exception:
        return ""


def _type_text(page: Page, el, sel: str, text: str) -> int:
    try:
        el.click(timeout=5000)
    except Exception:
        # 偶发被浮层挡住：退回 focus，只要光标进去了就能输入
        try:
            el.focus()
        except Exception:
            pass
    page.wait_for_timeout(250)
    tag = page.evaluate("e => e.tagName.toLowerCase()", el.element_handle())
    if tag in ("textarea", "input"):
        el.fill(text)
        page.wait_for_timeout(300)
        return len(text)

    # ProseMirror：keyboard.type 会走真实按键事件，Vue/PM 能同步
    if _live_text(page, sel).strip():
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(200)
    try:
        page.keyboard.type(text, delay=8)
    except Exception:
        page.keyboard.insert_text(text)
    page.wait_for_timeout(500)

    if len(_live_text(page, sel).strip()) < max(1, int(len(text.strip()) * 0.5)):
        # 整体重来一次，用 insert_text
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(200)
        page.keyboard.insert_text(text)
        page.wait_for_timeout(500)
    return len(_live_text(page, sel).strip())


# 图片预览是 .image-draggable-preview，视频预览是同一个 .image-item（带 play_button），
# 统一按 preview-list 的条目计数，图片/视频都算。
# 图片：preview-list > .draggable-container > .image-draggable-preview
# 视频：preview-list > .image-item（带 .play_button）
# 两种结构不同，混在一个选择器里数：
PREVIEW_ITEM = (".image-video-container .image-draggable-preview, "
                ".image-video-container .preview-list > .image-item")


def _preview_count(page: Page) -> int:
    try:
        return page.locator(PREVIEW_ITEM).count()
    except Exception:
        return 0


def _clear_composer(page: Page, sel: str, settle_s: float = 5.0) -> tuple[int, int]:
    """清掉频道自动保存的草稿：正文 + 已上传的图片/视频。返回 (清掉的图数, 剩余图数)。

    频道草稿是异步回填的：编辑器 DOM 出现后过几百毫秒到一两秒，旧草稿才会
    填进正文/预览列表（2026-12-17 事故：清理跑得比草稿早，旧图混进新帖，
    预览 4 个 ≠ 期望 3 个）。所以这里持续清理并等「正文空 + 预览 0」连续
    两次成立再返回。
    """
    removed = 0
    deadline = time.time() + settle_s
    quiet = 0
    stuck = 0
    while time.time() < deadline:
        if sel and _live_text(page, sel).strip():
            try:
                page.locator(sel).first.click(timeout=1500)
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
                page.wait_for_timeout(200)
            except Exception:
                pass
        before = _preview_count(page)
        if before > 0:
            # 清草稿媒体：必须“点一次确认数量真的减少”，否则某些幽灵/上传中的
            # 预览会让旧实现循环 300 次、每条卡 30 分钟。
            icons = page.locator(".image-video-container .delete-icon")
            try:
                if icons.count():
                    try:
                        icons.first.click(force=True, timeout=1500)
                    except Exception:
                        icons.first.evaluate("e => e.click()")
                    page.wait_for_timeout(220)
                    after = _preview_count(page)
                    if after < before:
                        removed += (before - after)
                        stuck = 0
                    else:
                        try:
                            icons.first.evaluate("e => e.click()")
                            page.wait_for_timeout(220)
                            after2 = _preview_count(page)
                            if after2 < before:
                                removed += (before - after2)
                                stuck = 0
                            else:
                                stuck += 1
                        except Exception:
                            stuck += 1
            except Exception:
                stuck += 1
            if stuck >= 3:
                log.warning("草稿媒体清理停滞：预览仍剩 %s 个（点击无效），跳过继续",
                            _preview_count(page))
                break
        txt_now = _live_text(page, sel).strip() if sel else ""
        left_now = _preview_count(page)
        if not txt_now and left_now == 0:
            quiet += 1
            if quiet >= 2:
                break
        else:
            quiet = 0
        page.wait_for_timeout(350)
    left = _preview_count(page)
    if left > 0:
        log.warning("草稿媒体清理后仍剩 %s 个预览（已移除 %s）", left, removed)
    return removed, left


def _upload_progress_text(page: Page) -> str:
    """上传进度（.upload-left 里的 '15.62%' 这类文本；完成/空闲时为空）。"""
    try:
        return page.evaluate(
            "() => [...document.querySelectorAll('.upload-left')]"
            ".map(e => (e.innerText || '').trim()).filter(Boolean).join(' ')")
    except Exception:
        return ""


def _needs_section(page: Page) -> bool:
    """当前频道是否要求先「选择版块」（必选）才能发表。"""
    try:
        return bool(page.evaluate("""() => {
          const vis = e => {
            const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 &&
                   (e.offsetParent !== null || getComputedStyle(e).position === 'fixed');
          };
          return [...document.querySelectorAll('button')].some(e =>
            vis(e) && (e.innerText || '').trim() === '选择版块');
        }"""))
    except Exception:
        return False


def _upload_busy(page: Page) -> bool:
    """上传还没完成：.upload-left 显示百分比，或发表按钮 disabled。

    2026-12-17 实测：set_input_files 后预览立刻出现（0.4s），但进度 0%→99.99%
    要走 9~30s（3 张 2MB 图更久）。期间按钮 disabled 且被 DIV.publish-button
    盖住，点上去必然失败 → no-confirmation → 超时未发。
    注意：新加入的频道若「发表至版块（必选）」，未选版块时发表按钮同样 disabled，
    这时不能当成上传未完成（否则永远等不到超时）。
    """
    prog = _upload_progress_text(page)
    if "%" in prog:
        return True
    try:
        btn = page.locator("button:has-text('发表'), button:has-text('发布')").last
        if btn.count() and not btn.is_enabled() and not _needs_section(page):
            return True
    except Exception:
        pass
    return False


def _wait_upload_done(page: Page, want: int, timeout_ms: int) -> int:
    """等预览数量到位且上传进度结束（连续 3 次空闲才返回）。"""
    deadline = time.time() + max(1, timeout_ms) / 1000
    quiet = 0
    while time.time() < deadline:
        page.wait_for_timeout(350)
        n = _preview_count(page)
        if n >= want and not _upload_busy(page):
            quiet += 1
            if quiet >= 3:
                return n
        else:
            quiet = 0
    return _preview_count(page)


def _videos_ready(page: Page, want: int) -> bool:
    """视频条目还在显示百分比 = 上传/转码没完成；显示时长/play_button 才算好。"""
    try:
        texts = page.evaluate(
            "() => [...document.querySelectorAll("
            "'.image-video-container .preview-list > .image-item')]"
            ".map(e => (e.innerText || '').trim())")
    except Exception:
        return False
    if len(texts) < want:
        return False
    return all("%" not in t for t in texts)


def _upload(page: Page, files: list[str], timeout_ms: int) -> int:
    """图片和视频必须分两次选：一次 set_input_files 里混放图片+视频会被整组丢弃。"""
    if not files:
        return 0
    is_vid = lambda f: bool(re.search(r"\.(mp4|avi|mkv|mov|wmv)$", f, re.I))
    pics = [f for f in files if not is_vid(f)]
    vids = [f for f in files if is_vid(f)]
    if vids:
        # 频道一条帖子只能是「图片」或「视频」二选一：同时选会被整组丢弃，
        # 所以有视频时只发视频（封面图丢弃，平台会自己截帧）。
        if pics:
            log.info("这条带视频，按视频帖发布（忽略 %s 张图片）", len(pics))
        pics = []
    deadline = time.time() + timeout_ms / 1000

    def wait_until(want: int) -> bool:
        while time.time() < deadline:
            page.wait_for_timeout(600)
            if _preview_count(page) >= want:
                page.wait_for_timeout(1000)
                return True
        return False

    before = _preview_count(page)
    if pics:
        inp = page.locator("input[type=file]").first
        if not inp.count():
            raise PublishError("页面上找不到上传用的 input[type=file]")
        inp.set_input_files(pics)
        if not wait_until(before + len(pics)):
            log.warning("图片预览超时：期望 %s，当前 %s", before + len(pics),
                        _preview_count(page))
        # 预览出现 ≠ 上传完成：必须等百分比消失、发表按钮恢复可用
        remain_ms = int(max(0.0, deadline - time.time()) * 1000)
        got = _wait_upload_done(page, before + len(pics), remain_ms)
        if _upload_busy(page):
            log.warning("图片上传未完成：期望 %s，编辑器内 %s，进度=%r",
                        before + len(pics), got, _upload_progress_text(page))

    for v in vids:
        cur = _preview_count(page)
        inp = page.locator("input[type=file]").first
        if not inp.count():
            raise PublishError("页面上找不到上传用的 input[type=file]")
        inp.set_input_files([v])
        if not wait_until(cur + 1):
            log.warning("视频条目未出现：%s（当前预览 %s）", Path(v).name,
                        _preview_count(page))
            continue
        # 条目出现 ≠ 上传完成：还要等百分比消失（转码完显示时长）
        while time.time() < deadline:
            if _videos_ready(page, cur + 1) and not _upload_busy(page):
                log.info("视频就绪：%s", Path(v).name)
                break
            page.wait_for_timeout(1000)
        else:
            log.warning("视频上传/转码超时：%s", Path(v).name)

    return _preview_count(page)


def _choose_section(page: Page, section: str) -> None:
    """选择发表版块。

    - 配置了 section：按名称匹配（只选非 disabled 项）；
    - 没配置时：只要版块按钮是「选择版块/不选择版块」就打开菜单，标题含「必选」
      时必须选一个真实版块（有些频道按钮默认文字是「不选择版块」，但点发表会
      被客户端拦截并弹出「发表至版块（必选）」菜单，导致 no-request）；
      非必选频道则关闭菜单保持原样。
    优先选分享/美图/日常/资源类版块，其次第一个非公告且非 disabled 版块。
    """
    try:
        btn = page.locator("button.chose-channel-btn").first
        if not btn.count():
            btn = page.locator("button:has-text('选择版块'), button:has-text('不选择版块')").first
        if not btn.count():
            return
        txt = (btn.inner_text() or "").strip()
        if section and (txt == section or txt.startswith(section)):
            return
        if not section and txt not in ("选择版块", "不选择版块"):
            return
        try:
            btn.click(timeout=2000)
        except Exception:
            # 图片预览浮层可能盖住版块按钮，直接触发元素 click。
            btn.evaluate("e => e.click()")
        page.wait_for_timeout(700)
        plate = page.locator(".plate-container").first
        if not plate.count():
            return
        title = ""
        try:
            title = (plate.locator(".title").first.inner_text() or "").strip()
        except Exception:
            pass
        required = "必选" in title
        # 未配置 section 且不是必选：关闭菜单，保持「不选择版块」默认。
        if not section and not required:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(200)
            if plate.count() and plate.is_visible():
                try:
                    btn.evaluate("e => e.click()")
                except Exception:
                    pass
            return
        choices = plate.locator(".choice:not(.disabled)")
        names = [choices.nth(i).inner_text().strip() for i in range(choices.count())]
        names = [n for n in names if n and (not required or n != "不选择版块")]
        target = ""
        if section:
            for n in names:
                if n == section or section in n or n in section:
                    target = n
                    break
            if not target:
                log.warning("未找到版块「%s」，从可用版块 %s 自动选择", section, names[:8])
        if not target:
            pref = ["分享", "美图", "图片", "壁纸", "日常", "资源", "闲聊", "杂谈", "综合", "其他"]
            for p in pref:
                for n in names:
                    if p in n and not any(x in n for x in ("公告", "求助", "投诉")):
                        target = n
                        break
                if target:
                    break
            if not target:
                cands = [n for n in names if "公告" not in n] or names
                target = cands[0] if cands else ""
        if not target:
            log.warning("未找到可选择的版块（必选=%s，可选=%s），保持默认",
                        required, names[:12])
            return
        opt = plate.locator(".choice:not(.disabled)").filter(has_text=target).first
        try:
            opt.click(timeout=2000)
        except Exception:
            opt.evaluate("e => e.click()")
        page.wait_for_timeout(500)
        after = (btn.inner_text() or "").strip() if btn.count() else ""
        log.info("已选择版块：%s（按钮=%s，必选=%s）", target, after, required)
        if after == "不选择版块" or after == "选择版块":
            log.warning("选择版块后按钮仍显示「%s」，可能未生效", after)
    except Exception as e:
        log.warning("选择版块失败：%s", e)


_PUBLISH_API = re.compile(r"(Publish|CreateFeed|AddFeed|SendFeed|PubFeed|PostFeed)")
# 点击发表后页面 toast 提示无发帖权限（客户端校验拦截，不会发出 PublishFeed 请求）
_NO_PERMISSION_RE = re.compile(
    r"(暂无发帖权限|没有发帖权限|无发帖权限|暂无发布权限|没有发布权限|"
    r"发帖权限不足|无权发帖|无权在此频道发帖|不能在此频道发帖|暂时无法发帖)")


def _click_publish(page: Page, btn) -> bool:
    """等按钮可用/遮罩消失后点击；常规点击被拦截时退回 DOM click。"""
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            if btn.is_visible() and btn.is_enabled() and not _upload_busy(page):
                break
        except Exception:
            pass
        page.wait_for_timeout(300)
    try:
        btn.scroll_into_view_if_needed(timeout=3000)
        btn.click(timeout=5000)
        return True
    except Exception as e:
        # 图片上传后预览层常盖住发表按钮，Playwright 可点击性检查会超时；
        # 按钮确认可用时直接触发元素 click。
        log.warning("发表按钮常规点击失败，改用 DOM 点击：%s",
                    str(e).splitlines()[0][:160])
        try:
            btn.evaluate("el => el.click()")
            return True
        except Exception as e2:
            raise PublishError(f"点击发表按钮失败：{e2}")


def _page_violation_toast(page: Page) -> str:
    """检查页面 toast/提示层里是否有违规文案（避免扫整页正文误命中帖子内容）。"""
    sels = (".weui-desktop-toast", ".weui-desktop-dialog", ".el-message", ".ant-message",
            "[class*='toast']", "[class*='Toast']", "[role='alert']")
    try:
        loc = page.locator(", ".join(sels))
        n = min(loc.count(), 16)
        for i in range(n):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                txt = (el.inner_text(timeout=300) or "").strip()
            except Exception:
                continue
            if txt and violmod.is_violation_text(txt):
                return txt[:200]
    except Exception:
        pass
    return ""


def _wait_result(page: Page, captured: list, timeout_s: int, sel: str = "",
                 sent: list | None = None, no_req_s: int = 12,
                 meta: dict | None = None) -> tuple[bool, str]:
    """等待发布结果。

    返回 (False, "no-request") 表示点击后一直没看到 PublishFeed 请求发出
    （按钮 disabled/被遮罩挡住点空了），调用方可以安全地重新点击；
    (False, "no-confirmation") 表示请求已发出但超时没等到回执。
    """
    start = time.time()
    deadline = start + timeout_s
    while time.time() < deadline:
        page.wait_for_timeout(400)
        publish_pairs = [(u, b) for u, b in list(captured) if _PUBLISH_API.search(u)]
        saw_req = bool(publish_pairs) or bool(sent)
        for url, body in publish_pairs:
            try:
                obj = json.loads(body)
            except Exception:
                continue
            if meta is not None and isinstance(obj, dict):
                try:
                    d0 = obj.get("data") or {}
                    f0 = d0.get("feed") or {}
                    if f0.get("id"):
                        meta["feed_id"] = str(f0.get("id") or "")
                    if f0.get("createTime"):
                        meta["feed_create_time"] = str(f0.get("createTime") or "")
                    if f0.get("feed_violation_text"):
                        meta["feed_violation_text"] = str(f0.get("feed_violation_text") or "")
                    if f0.get("feed_violation_type") not in (None, "", 0, "0"):
                        meta["feed_violation_type"] = f0.get("feed_violation_type")
                    if d0.get("feed_violation_reason"):
                        meta["feed_violation_reason"] = str(d0.get("feed_violation_reason") or "")
                    if isinstance(f0.get("poster"), dict) and f0["poster"].get("id"):
                        meta["feed_poster_id"] = str(f0["poster"]["id"])
                except Exception:
                    pass
            v_reason = violmod.response_violation_reason(obj) if isinstance(obj, dict) else ""
            if v_reason:
                return False, f"violation: {v_reason}"
            if obj.get("retcode") == 0:
                d = obj.get("data") or {}
                fid = ((d.get("feed") or {}).get("id") or d.get("feed_id")
                       or d.get("feedId") or "")
                return True, f"api:{url.split('?')[-1][:40]} id={fid}"
            return False, f"retcode={obj.get('retcode')} {obj.get('message')}"
        # DOM 兜底：成功 toast / 编辑器被清空
        for txt in ("发布成功", "发表成功", "发送成功"):
            if page.get_by_text(txt).count():
                return True, f"toast:{txt}"
        v_toast = _page_violation_toast(page)
        if v_toast:
            return False, f"violation: 页面提示「{v_toast}」"
        if sel:
            try:
                if not _live_text(page, sel).strip():
                    return True, "editor-cleared"
            except Exception:
                pass
        if not saw_req:
            # 无发帖权限/禁言等：点发表不会发请求，页面会弹 toast（如「暂无发帖权限」）
            try:
                _m = _NO_PERMISSION_RE.search(page.inner_text("body", timeout=800))
            except Exception:
                _m = None
            if _m:
                return False, f"no-permission: 页面提示「{_m.group(0)}」，发表请求未发出"
        if not saw_req and time.time() - start >= no_req_s:
            return False, "no-request"
    return False, ("no-confirmation" if (captured or sent) else "no-request")


def verify_published(cfg: dict, text: str, tries: int = 4, delay: float = 12.0,
                     target: dict | None = None) -> tuple[bool, str]:
    """接口侧核对：目标频道最新几条里是否有刚发的内容。

    帖子广场列表有 10–60s 传播延迟，所以带重试。
    """
    from . import session
    from .api import FeedClient
    from .normalize import parse_feed

    tcfg = target or cfg["target"]
    head = (text or "").strip().split("\n")[0][:20]
    last = "verify-empty"
    for attempt in range(tries):
        try:
            client = FeedClient(
                tcfg["guild_number"], count=5, delay=(0, 0),
                referer=tcfg["share_url"],
                cookie=session.get_cookie(cfg),
                cookie_refresh=session.make_refresher(cfg))
            data = client.fetch_page(1, need_channel_list=True)
        except Exception as e:
            last = f"verify-error {e}"
            time.sleep(delay)
            continue
        feeds = (data.get("data") or {}).get("vecFeed") or []
        for f in feeds[:5]:
            p = parse_feed(f, tcfg["guild_number"])
            if head and head in (p.get("text") or ""):
                return True, p.get("source_key") or ""
        last = "verify-not-found"
        if attempt < tries - 1:
            time.sleep(delay)
    return False, last


def publish_post(ctx: BrowserContext, cfg: dict, post: dict, dry_run: bool = False,
                 meta: dict | None = None, target: dict | None = None) -> tuple[bool, str]:
    # store 里 media 字段是 JSON 字符串，这里统一还原成 list
    post = dict(post)
    for key in ("local_media", "images_json", "videos_json"):
        if isinstance(post.get(key), str):
            try:
                post[key] = json.loads(post[key])
            except Exception:
                post[key] = []
    tcfg = target or cfg["target"]
    pcfg = cfg["publish"]
    log_dir = cfg["storage"]["log_dir"]
    media_root = Path(cfg["storage"]["media_dir"])

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(tcfg["share_url"], wait_until="domcontentloaded", timeout=60_000)
    _wait_ready(page)
    page.wait_for_timeout(1200)

    ch = detect_challenge(page)
    if ch:
        shot = _shot(page, log_dir, "risk_challenge")
        raise RiskBlocked(f"页面出现风控校验（{ch}，截图 {shot}）")

    if page.locator("button:has-text('登录')").count() and \
            page.locator(".app-login__button").count():
        raise LoginRequired("未登录：先在网页「账号」面板扫码，或 "
                            "`python -m qq_feed login --account <uin>`")
    # 频道页的登录弹窗（二维码/快速登录）：登录态失效时不会出现 .app-login__button，
    # 直接表现为「找不到编辑器」，这里提前识别成 LoginRequired，方便定位和自动重扫。
    try:
        modal = page.locator("text=腾讯频道登录").first
        if modal.count() and modal.is_visible():
            raise LoginRequired("未登录：页面弹出腾讯频道登录扫码框（登录态失效），请重新扫码")
    except LoginRequired:
        raise
    except Exception:
        pass

    captured: list[tuple[str, str]] = []
    sent_publish: list[str] = []

    def on_req(r):
        try:
            if r.method == "POST" and "pd.qq.com/qunng" in r.url \
                    and _PUBLISH_API.search(r.url):
                sent_publish.append(r.url)
        except Exception:
            pass

    def on_resp(r):
        if "pd.qq.com/qunng" in r.url and r.request.method == "POST":
            try:
                body = r.text()
            except Exception:
                return
            captured.append((r.url, body))
            if _PUBLISH_API.search(r.url):
                # 记录发布请求里的 poster.id / guild_id / channel_id（删除和违规巡检要用）
                try:
                    req = json.loads(r.request.post_data or "{}")
                    f_req = req.get("feed") or {}
                    pid = (f_req.get("poster") or {}).get("id")
                    if pid and meta is not None:
                        meta["poster_id"] = str(pid)
                        meta.setdefault("feed_poster_id", str(pid))
                    sign = ((f_req.get("channelInfo") or {}).get("sign") or {})
                    if meta is not None:
                        if sign.get("guild_id"):
                            meta["feed_guild_id"] = str(sign.get("guild_id"))
                        if sign.get("channel_id"):
                            meta["feed_channel_id"] = str(sign.get("channel_id"))
                except Exception:
                    pass
                try:
                    resp_obj = json.loads(body)
                    d0 = resp_obj.get("data") or {}
                    f0 = d0.get("feed") or {}
                    if meta is not None:
                        if f0.get("id"):
                            meta["feed_id"] = str(f0.get("id") or "")
                        if f0.get("createTime"):
                            meta["feed_create_time"] = str(f0.get("createTime") or "")
                        if f0.get("feed_violation_text"):
                            meta["feed_violation_text"] = str(f0.get("feed_violation_text") or "")
                        if f0.get("feed_violation_type") not in (None, "", 0, "0"):
                            meta["feed_violation_type"] = f0.get("feed_violation_type")
                        if d0.get("feed_violation_reason"):
                            meta["feed_violation_reason"] = str(d0.get("feed_violation_reason") or "")
                        if isinstance(f0.get("poster"), dict) and f0["poster"].get("id"):
                            meta["feed_poster_id"] = str(f0["poster"]["id"])
                except Exception:
                    pass
                try:
                    Path(log_dir).mkdir(parents=True, exist_ok=True)
                    (Path(log_dir) / f"publish_api_{int(time.time())}.json").write_text(
                        json.dumps({"url": r.url, "req": r.request.post_data,
                                    "resp": body}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
                except Exception:
                    pass

    page.on("request", on_req)
    page.on("response", on_resp)

    el, sel = _focus_editor(page)
    if not el:
        shot = _shot(page, log_dir, "no_editor")
        raise PublishError(f"找不到编辑器（截图 {shot}）")
    log.info("编辑器选择器: %s", sel)

    def _reload_editor() -> tuple:
        """刷新页面重新进入编辑器（旧草稿删除按钮失效时，换一份 DOM 再清）。"""
        try:
            page.reload(wait_until="domcontentloaded", timeout=60_000)
            _wait_ready(page)
            page.wait_for_timeout(1200)
            el2, sel2 = _focus_editor(page)
            if el2:
                return el2, sel2
        except Exception as e:
            log.warning("刷新页面重新进入编辑器失败：%s", str(e).splitlines()[0][:160])
        return el, sel

    # 频道会自动保存草稿，必须先把上一次的内容清干净
    removed, left = _clear_composer(page, sel)
    if removed or left:
        log.info("清草稿：移除 %s 张图，剩余 %s 张", removed, left)
    # 旧草稿预览可能在删除 3 张后按钮失效：刷新页面重试，最多 2 轮
    for _try in range(2):
        if left <= 0:
            break
        log.warning("草稿仍有 %s 个预览残留，刷新页面重试清理", left)
        el, sel = _reload_editor()
        r2, left = _clear_composer(page, sel)
        if r2 or left:
            log.info("刷新后清草稿：移除 %s 张图，剩余 %s 张", r2, left)

    text = post.get("text") or ""
    if not text.strip():
        text = post.get("title") or ""
    typed = _type_text(page, el, sel, text)
    log.info("正文写入 %s 字符（原文 %s）", typed, len(text.strip()))

    files = []
    from .config import ROOT
    for rel in post.get("local_media") or []:
        p = Path(rel)
        if not p.is_absolute():
            p = ROOT / rel
        if p.is_file():
            files.append(str(p))
    is_video = lambda f: bool(re.search(r"\.(mp4|avi|mkv|mov|wmv)$", f, re.I))
    if not tcfg.get("attach_video"):
        files = [f for f in files if not is_video(f)]
    limit = int(tcfg.get("max_images_per_post", 9))
    vids = [f for f in files if is_video(f)]
    pics = [f for f in files if not is_video(f)]
    if vids:
        # 频道一条帖子只能是「图片」或「视频」二选一：混放会被整组丢弃；
        # 视频帖只上传视频（封面图忽略），期望数量不能把封面算进去。
        log.info("这条带视频，按视频帖发布（忽略 %s 张图片）", len(pics))
        files = vids
    else:
        files = pics[:limit]

    if files:
        up_ms = int(pcfg.get("upload_timeout_seconds", 240)) * 1000
        got = _upload(page, files, up_ms)
        if got != len(files):
            # 草稿异步回填/残留旧图，或者预览中途消失：清空后整组重传一次
            log.warning("编辑器预览数 %s != 期望 %s（旧草稿/上传异常），清空后重传",
                        got, len(files))
            _clear_composer(page, sel, settle_s=2.5)
            if text.strip():
                _type_text(page, el, sel, text)
            got = _upload(page, files, up_ms)
        if got != len(files):
            # 旧草稿预览删不干净（删除按钮失效），或者预览中途消失：
            # 刷新页面重新进入编辑器，再清一次草稿、重打正文并重传
            log.warning("重传后预览数 %s 仍 != 期望 %s，刷新页面再清草稿重传",
                        got, len(files))
            el, sel = _reload_editor()
            _clear_composer(page, sel, settle_s=3.0)
            if text.strip():
                _type_text(page, el, sel, text)
            got = _upload(page, files, up_ms)
        log.info("附件上传：期望 %s 个，编辑器内 %s 个", len(files), got)
        if got != len(files):
            # 预览多于期望时客户端会静默校验失败（点发表不发请求，no-request）；
            # 先尽量清掉残留，避免旧图留存在草稿里污染下一次发布。
            try:
                _clear_composer(page, sel, settle_s=2.5)
            except Exception:
                pass
            if got < len(files):
                raise PublishError(
                    f"附件上传未完成：期望 {len(files)} 个，编辑器内 {got} 个，"
                    f"进度={_upload_progress_text(page) or '未知'}")
            raise PublishError(
                f"草稿残留导致附件数量异常：期望 {len(files)} 个，编辑器内 {got} 个")

    _choose_section(page, tcfg.get("section") or "")

    if files and (_upload_busy(page) or _preview_count(page) != len(files)):
        # 选完版块后按钮仍不可用/还在上传/旧图回填：再等一会儿
        _wait_upload_done(page, len(files), 30000)
        if _upload_busy(page) or _preview_count(page) != len(files):
            raise PublishError(
                f"附件上传未完成：期望 {len(files)} 个，编辑器内 {_preview_count(page)} 个，"
                f"进度={_upload_progress_text(page) or '未知'}")

    if dry_run:
        shot = _shot(page, log_dir, "dryrun")
        try:
            _clear_composer(page, sel)   # 演练完把草稿收掉，别留给下一条
        except Exception:
            pass
        return False, f"dry-run 截图 {shot}"

    max_clicks = max(1, int(pcfg.get("publish_click_retries", 3)))
    ok, detail = False, "no-confirmation"
    for ci in range(max_clicks):
        btn = page.locator("button:has-text('发表'), button:has-text('发布')").last
        if not btn.count():
            shot = _shot(page, log_dir, "no_publish_btn")
            raise PublishError(f"找不到发表按钮（截图 {shot}）")
        _click_publish(page, btn)
        log.info("已点击发表，等待结果…（第 %s/%s 次）", ci + 1, max_clicks)

        ok, detail = _wait_result(page, captured, int(pcfg["timeout_seconds"]), sel,
                                  sent=sent_publish, meta=meta)
        if ok:
            break
        if detail.startswith("no-permission"):
            # 频道拒绝发帖（如「暂无发帖权限」）：重试点击没有意义，直接失败
            log.warning("发表被拒绝（无发帖权限）：%s", detail)
            break
        if detail == "no-request":
            # 点击没触发任何 PublishFeed 请求（上传中按钮 disabled / 被遮罩
            # 挡住点空）：等上传彻底结束后安全地重点一次，不会造成重复发帖。
            log.warning("发表点击未触发请求（第 %s/%s 次），等待按钮可用后重试",
                        ci + 1, max_clicks)
            _wait_upload_done(page, _preview_count(page), 20000)
            page.wait_for_timeout(800)
            continue
        break
    if not ok:
        shot = _shot(page, log_dir, "publish_fail")
        detail += f" 截图 {shot}"
        try:
            _clear_composer(page, sel, settle_s=2.5)
        except Exception:
            pass
    return ok, detail
