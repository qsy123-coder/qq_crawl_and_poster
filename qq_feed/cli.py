# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import timedelta
from pathlib import Path

from . import browser as browsemod
from . import config as cfgmod
from .api import FeedClient
from .media import save_media
from .normalize import content_hash, parse_feed
from .planner import Planner, now_cst, parse as parse_dt
from .publisher import LoginRequired, PublishError, publish_post, verify_published
from .store import Store, now_str

log = logging.getLogger("qq_feed")


def setup_logging(log_dir: str, verbose: bool = False) -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)-5s %(name)s | %(message)s"
    handlers = [logging.StreamHandler(sys.stdout),
                logging.FileHandler(Path(log_dir) / "qq_feed.log", encoding="utf-8")]
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format=fmt, handlers=handlers, force=True)
    for noisy in ("urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------- crawl
def crawl_once(cfg: dict, store: Store, pages: int, stop_on_known: bool = True,
               *, since_ts: int = 0, only: list[str] | None = None,
               include_disabled: bool = False,
               cancel_event=None) -> tuple[int, int, list[dict]]:
    """采集来源池里的所有频道。

    pages=0 用各源自己的 max_pages。since_ts>0 时只收该时间之后的帖子，
    整页都早于 since_ts 就停止翻页。返回 (新增, 跳过, 每源统计)。
    include_disabled=True 时允许 only 指定已停用的来源（单来源手动拉取）。
    """
    from . import session

    srcs = cfgmod.sources(cfg, include_disabled=include_disabled)
    if only:
        want = {s.lower() for s in only}
        srcs = [s for s in srcs
                if s["guild_number"].lower() in want or s["name"].lower() in want]

    media_root = Path(cfg["storage"]["media_dir"])
    delay = tuple(cfg["crawl"].get("request_delay", [0.8, 1.8]))
    cookie = session.get_cookie(cfg)
    refresher = session.make_refresher(cfg)
    new = seen = 0
    stats: list[dict] = []
    run_id = store.start_run("crawl")
    feed_browser = None
    if srcs:
        try:
            from .api import FeedBrowser
            feed_browser = FeedBrowser(cfg)
            feed_browser.open()
        except Exception:
            log.warning("浏览器 Feed 通道启动失败，回退 HTTP", exc_info=True)
            feed_browser = None
    try:
        for src in srcs:
            if cancel_event is not None and cancel_event.is_set():
                log.info("采集已手动停止（跳过剩余来源）")
                break
            st_new = st_seen = st_old = 0
            n_pages = int(pages or src.get("max_pages") or 5)
            client = FeedClient(
                src["guild_number"],
                count=int(cfg["source"].get("count_per_page", 10)),
                delay=delay,
                referer=src["share_url"],
                cookie=cookie,
                cookie_refresh=refresher,
                browser=feed_browser,
            )
            stop = False
            for page in range(1, n_pages + 1):
                if stop:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    log.info("[%s] 采集已手动停止", src["name"])
                    break
                data = client.fetch_page(page)
                feeds = (data.get("data") or {}).get("vecFeed") or []
                if not feeds:
                    break
                page_old = 0
                for feed in feeds:
                    if cancel_event is not None and cancel_event.is_set():
                        log.info("[%s] 采集已手动停止", src["name"])
                        break
                    post = parse_feed(feed, src["guild_number"])
                    if not post["source_key"]:
                        continue
                    if since_ts and post["created_ts"] and post["created_ts"] < since_ts:
                        page_old += 1
                        st_old += 1
                        continue
                    if store.exists(post["source_key"]):
                        st_seen += 1
                        if stop_on_known:
                            stop = True
                        continue
                    post["local_media"] = save_media(
                        post, media_root, referer=src["share_url"],
                        include_videos=bool(cfg["target"].get("attach_video")))
                    post["content_hash"] = content_hash(post)
                    store.upsert_post(post)
                    st_new += 1
                    log.info("[%s] 新增 %s | %s", src["name"], post["author"],
                             (post["text"] or "").replace("\n", " ")[:60])
                if since_ts and page_old >= len(feeds):
                    break  # 整页都早于窗口，后面的更老
            stats.append({"name": src["name"], "guild": src["guild_number"],
                          "new": st_new, "seen": st_seen, "old": st_old})
            new += st_new
            seen += st_seen

        # 抖音作者（另一套采集链路：浏览器拦 aweme/post 响应）
        try:
            from .douyin import crawl as crawl_douyin
            for s2 in crawl_douyin(cfg, store, since_ts=since_ts, only=only,
                                   media_root=media_root,
                                   include_disabled=include_disabled,
                                   cancel_event=cancel_event):
                stats.append(s2)
                new += s2["new"]
                seen += s2["seen"]
        except Exception:
            log.exception("抖音采集失败")
    finally:
        if feed_browser is not None:
            try:
                feed_browser.close()
            except Exception:
                pass
        store.end_run(run_id, True,
                      " ".join(f"{s['name']}:+{s['new']}" for s in stats)[:500])
    return new, seen, stats


def cmd_crawl(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    since_ts = 0
    if args.since:
        since_ts = int(parse_dt(f"{args.since} 00:00:00").timestamp())
    elif args.days:
        since_ts = int(time.time() - args.days * 86400)
    new, seen, stats = crawl_once(cfg, store, args.pages or 0,
                                  stop_on_known=not args.full,
                                  since_ts=since_ts, only=args.source or None)
    print(f"[crawl] 新增 {new} 条，跳过已知 {seen} 条")
    for s in stats:
        print(f"  {s['name']:<24} {s['guild']:<14} 新增 {s['new']:<3} "
              f"跳过 {s['seen']:<3} 早于窗口 {s['old']}")


# ---------------------------------------------------------------- plan
def cmd_plan(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    if args.rebuild:
        k = store.unschedule_all(clear_account=True)   # 重排 = 连账号归属一起重算
        print(f"[plan] 已撤销 {k} 条旧排期")
    n = Planner(store, cfg).plan(limit=args.limit)
    print(f"[plan] 已排期 {n} 条")
    for p in store.scheduled(limit=n or 10):
        print(f"  {p['scheduled_at']}  #{p['id']} {p['author']} | {(p['text'] or '')[:40]}")


# ---------------------------------------------------------------- publish
def _account_arg(cfg: dict, uin: str | None = None) -> dict:
    """按 --account 取账号配置；不指定则取第一个启用的。"""
    accs = cfgmod.accounts(cfg)
    if uin:
        for a in accs:
            if a["uin"] == str(uin):
                return a
        raise SystemExit(f"未知账号 {uin}，已配置：{[a['uin'] for a in accs]}")
    for a in accs:
        if a["enabled"]:
            return a
    raise SystemExit("没有启用的账号（config.yaml accounts）")


def _publish_batch(cfg: dict, store: Store, posts: list[dict], dry_run: bool,
                   uin: str | None = None) -> None:
    """逐条选号、逐条起浏览器（不同账号 profile 不同，不能共用 context）。"""
    from . import accounts as accmod

    for post in posts:
        acc = accmod.pick(cfg, store, uin or post.get("account_uin") or None)
        if not acc:
            print(f"[publish] #{post['id']} 没有可用账号（额度/间隔），跳过")
            continue
        log.info("发布 #%s（账号 %s） %s", post["id"], acc["uin"],
                 (post["text"] or "")[:40].replace("\n", " "))
        pw = ctx = None
        run_id = store.start_run("publish")
        try:
            pw, ctx = browsemod.launch(cfg, headless=True, offscreen=False, profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=acc.get("proxy", ""))
            page = browsemod.first_page(ctx)
            page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(3000)
            if not browsemod.login_state(ctx, page):
                ok, detail = False, f"账号 {acc['uin']} 未登录：先 python -m qq_feed login --account {acc['uin']}"
            else:
                browsemod.save_auth(ctx, acc["uin"])
                try:
                    ok, detail = publish_post(ctx, cfg, post, dry_run=dry_run)
                except (PublishError, LoginRequired) as e:
                    ok, detail = False, str(e)
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        finally:
            if pw is not None:
                browsemod.close(pw, ctx)
        store.end_run(run_id, ok, detail)
        if ok:
            fid = detail.split("id=")[-1].strip() if "id=" in detail else ""
            if not fid:
                vok, vid = verify_published(cfg, post.get("text") or "")
                fid = vid if vok else ""
            store.mark_published(post["id"], fid, "", acc["uin"])
            print(f"[publish] #{post['id']} OK（{acc['uin']}） ({detail}) feed={fid or '-'}")
        elif dry_run:
            print(f"[publish] #{post['id']} DRY-RUN（{acc['uin']}） ({detail})")
        else:
            store.mark_failed(post["id"], detail)
            print(f"[publish] #{post['id']} FAIL（{acc['uin']}）: {detail}")
        time.sleep(3)


def cmd_publish(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    if args.id:
        post = store.get(args.id)
        posts = [post] if post else []
    else:
        posts = store.due(now_str(), limit=args.limit)
        if not posts:
            print("[publish] 没有到期的帖子（先 crawl + plan）")
            return
    _publish_batch(cfg, store, posts, dry_run=args.dry_run,
                   uin=getattr(args, "account", None))


# ---------------------------------------------------------------- login
def capture_qr(page, out_path: Path) -> str:
    """无头模式下把登录二维码截成图片，供手机扫描（逻辑在 qr.py，网页端共用）。"""
    from .qr import capture as _capture

    _, what = _capture(page, out_path)
    return what


def cmd_login(args, cfg: dict) -> None:
    acc = _account_arg(cfg, getattr(args, "account", None))
    log_dir = Path(cfg["storage"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    qr_path = log_dir / f"qq_login_qr_{acc['uin']}.png"
    pw, ctx = browsemod.launch(cfg, headless=True, profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=acc.get("proxy", ""))
    try:
        page = browsemod.first_page(ctx)
        page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(3000)
        if browsemod.login_state(ctx, page):
            print("[login] 已是登录态，无需扫码")
            return
        # 打开登录弹窗（可能是新标签页）
        opened: list = []
        ctx.on("page", lambda p: opened.append(p))
        for sel in ("button:has-text('登录')", ".app-login__button", "text=登录"):
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                try:
                    loc.first.click()
                    break
                except Exception:
                    pass
        page.wait_for_timeout(2500)
        if opened:
            page = opened[-1]
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
        what = capture_qr(page, qr_path)
        print(f"[login] 二维码已保存: {qr_path}  ({what})")
        print(f"[login] 用手机 QQ（账号 {acc['uin']}）扫描该图片；"
              f"图片每 45s 自动刷新，最长等待 {args.timeout}s …")
        # 轮询登录态，同时定期重截二维码（ptlogin 二维码约 2 分钟过期）
        deadline = time.time() + args.timeout
        last_qr = time.time()
        ok = False
        while time.time() < deadline:
            if browsemod.login_state(ctx, page):
                ok = True
                break
            for p in ctx.pages:
                if browsemod.login_state(ctx, p):
                    ok = True
                    break
            if ok:
                break
            if time.time() - last_qr >= 45:
                try:
                    capture_qr(page, qr_path)
                    last_qr = time.time()
                except Exception:
                    pass
            time.sleep(2)
        print("[login] 登录成功，登录态已保存到 profile + data/auth" if ok
              else "[login] 等待超时，未检测到登录")
        if ok:
            browsemod.save_auth(ctx, acc["uin"])
    finally:
        browsemod.close(pw, ctx)


# ---------------------------------------------------------------- run
def cmd_run(args, cfg: dict) -> None:
    """常驻：采集 + 排期 + 到点发布（每条按账号选号，各自 profile）。"""
    from . import accounts as accmod

    store = Store(cfg["storage"]["db"])
    interval = int(cfg["crawl"]["interval_minutes"]) * 60
    poll = int(cfg["publish"]["poll_seconds"])
    # 开机先把逾期/漏发的排期压进今天剩余窗口，补满每日目标
    Planner(store, cfg).reflow()
    max_day = accmod.target_per_day(cfg)

    print(f"[run] 已启动：{len(cfgmod.accounts(cfg))} 个账号，每日目标 {max_day} 条；"
          f"每 {interval//60} 分钟采集，每 {poll}s 检查发布队列")

    last_crawl = 0.0
    while True:
        if time.time() - last_crawl >= interval:
            try:
                new, seen, stats = crawl_once(cfg, store, 0)
                print(f"[run] crawl 新增 {new}，跳过 {seen}（{len(stats)} 个频道）")
                Planner(store, cfg).plan()
            except Exception as e:
                log.exception("采集失败: %s", e)
            last_crawl = time.time()

        max_day = accmod.target_per_day(cfg)
        today = now_cst().strftime("%Y-%m-%d")
        if store.count_today(today) >= max_day:
            time.sleep(poll)
            continue

        if not accmod.rank(cfg, store):
            time.sleep(poll)
            continue

        for post in store.due(now_str(), limit=1):
            acc = accmod.pick(cfg, store, args.account or post.get("account_uin") or None)
            if not acc:
                print("[run] 没有可用账号（额度用完或间隔未到），本轮跳过")
                break
            pw = ctx = None
            try:
                pw, ctx = browsemod.launch(cfg, headless=True, offscreen=False, profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=acc.get("proxy", ""))
                page = browsemod.first_page(ctx)
                page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(2500)
                if not browsemod.login_state(ctx, page):
                    print(f"[run] 账号 {acc['uin']} 未登录，跳过")
                    continue
                browsemod.save_auth(ctx, acc["uin"])
                try:
                    ok, detail = publish_post(ctx, cfg, post, dry_run=False)
                except (PublishError, LoginRequired) as e:
                    ok, detail = False, str(e)
            except Exception as e:
                ok, detail = False, f"{type(e).__name__}: {e}"
            finally:
                if pw is not None:
                    browsemod.close(pw, ctx)
            if ok:
                fid = detail.split("id=")[-1].strip() if "id=" in detail else ""
                store.mark_published(post["id"], fid, "", acc["uin"])
                print(f"[run] 发布 #{post['id']} OK（{acc['uin']}）")
            else:
                # 失败先按 retry_max 重试，彻底失败才判失败并从队列补位
                pub = cfg["publish"]
                retry_max = max(1, int(pub.get("retry_max", 3)))
                delay = max(1, int(pub.get("retry_delay_minutes", 15)))
                attempts = int(post.get("attempts") or 0) + 1
                if attempts < retry_max:
                    when = (now_cst() + timedelta(minutes=delay)).strftime(
                        "%Y-%m-%d %H:%M:%S")
                    store.set_scheduled(post["id"], when)
                    store.set_attempts(post["id"], attempts)
                    store.set_error(post["id"], f"发布失败，{delay} 分钟后重试：{detail}")
                    print(f"[run] 发布 #{post['id']} 失败（{acc['uin']}），"
                          f"{delay} 分钟后重试（{attempts}/{retry_max}）: {detail}")
                else:
                    store.mark_failed(post["id"], detail, retry=False)
                    store.set_attempts(post["id"], attempts)
                    Planner(store, cfg).reflow()
                    print(f"[run] 发布 #{post['id']} 失败（{acc['uin']}）: {detail}")
        time.sleep(poll)


# ---------------------------------------------------------------- misc
def cmd_sync(args, cfg: dict) -> None:
    from .sync import sync_target_meta
    store = Store(cfg["storage"]["db"])
    updated, scanned = sync_target_meta(cfg, store, pages=args.pages)
    print(f"[sync] 扫描远端 {scanned} 条，补全 {len(updated)} 条")
    for pid, fid in updated:
        print(f"  #{pid} -> {fid}")


def cmd_redownload_douyin(args, cfg: dict) -> None:
    from .douyin import redownload
    store = Store(cfg["storage"]["db"])
    statuses = (("scheduled", "pending") if not args.all
                else ("scheduled", "pending", "published", "rejected"))
    res = redownload(cfg, store, name=args.name or None, statuses=statuses)
    ok = sum(1 for r in res if r["replaced"])
    print(f"[redownload] 处理 {len(res)} 条，替换 {ok} 条")
    for r in res:
        flag = "✓" if r["replaced"] else "-"
        print(f"  {flag} #{r['id']:<4} {r['gear']:<28} {r['old_mb']:>6.2f}MB -> {r['new_mb']:>6.2f}MB")


def cmd_redownload_qq(args, cfg: dict) -> None:
    """把 QQ 频道帖子图片替换为原图（/o=），校验 orig_size / imageMD5。"""
    import json
    from . import media as mediamod

    store = Store(cfg["storage"]["db"])
    media_root = Path(cfg["storage"]["media_dir"])
    if args.ids:
        ids = [int(x) for x in args.ids.split(",") if x.strip().isdigit()]
        qs = ",".join("?" * len(ids))
        rows = store.conn.execute(
            f"SELECT * FROM posts WHERE id IN ({qs}) ORDER BY scheduled_at, id",
            ids).fetchall()
    else:
        statuses = (("scheduled", "pending") if not args.all
                    else ("scheduled", "pending", "published", "rejected"))
        qs = ",".join("?" * len(statuses))
        rows = store.conn.execute(
            f"SELECT * FROM posts WHERE status IN ({qs}) ORDER BY scheduled_at, id",
            statuses).fetchall()
    src_urls = {}
    for s in cfgmod.sources(cfg, include_disabled=True):
        src_urls[s["guild_number"]] = s.get("share_url") or s.get("url") or "https://pd.qq.com/"
    done = changed_posts = replaced = already = failed = 0
    old_b = new_b = 0
    for r in rows:
        p = dict(r)
        if (p.get("source_guild") or "").startswith("douyin") \
                or (p.get("source_key") or "").startswith("selftest"):
            continue
        try:
            raw = json.loads(p.get("raw_json") or "{}")
        except json.JSONDecodeError:
            raw = {}
        if not raw.get("images"):
            continue
        res = mediamod.redownload_qq_originals(
            p, media_root,
            referer=src_urls.get(p.get("source_guild"), "https://pd.qq.com/"),
            dry_run=args.dry_run)
        done += 1
        replaced += len(res["replaced"])
        already += res["already"]
        failed += len(res["failed"])
        old_b += res["bytes_old"]
        new_b += res["bytes_new"]
        if res["failed"]:
            print(f"  ! #{p['id']} 失败 {res['failed'][:2]}")
        if res["changed"] and not args.dry_run:
            store.conn.execute(
                "UPDATE posts SET images_json=?, local_media=?, content_hash=? WHERE id=?",
                (json.dumps(res["images"], ensure_ascii=False),
                 json.dumps(res["local_media"], ensure_ascii=False),
                 res["content_hash"], p["id"]))
            store.conn.commit()
            changed_posts += 1
    print(f"[redownload-qq] 帖子 {done}，更新 {changed_posts}，替换原图 {replaced}，"
          f"原本已是原图 {already}，失败 {failed}，"
          f"{old_b / 1e6:.1f}MB -> {new_b / 1e6:.1f}MB")


def cmd_web(args, cfg: dict) -> None:
    from .web import main as web_main
    web_main(host=args.host, port=args.port)


def cmd_list(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    rows = store.list(status=args.status, limit=args.limit)
    for r in rows:
        print(f"#{r['id']:<4} {r['status']:<10} {r['scheduled_at'] or '-':<20} "
              f"{(r['author'] or '')[:8]:<8} {(r['t'] or '').replace(chr(10),' ')[:50]}")


def cmd_show(args, cfg: dict) -> None:
    import json
    store = Store(cfg["storage"]["db"])
    p = store.get(args.id)
    if not p:
        print("未找到")
        return
    for k in ("id", "source_key", "source_url", "author", "section", "status",
              "scheduled_at", "published_at", "attempts", "last_error", "created_at"):
        print(f"{k:14}: {p[k]}")
    print("text          :", (p["text"] or "")[:1000])
    print("images        :", json.loads(p["images_json"] or "[]")[:3])
    print("local_media   :", json.loads(p["local_media"] or "[]"))


def cmd_reset(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    store.reset(args.id)
    print(f"#{args.id} 已重置为 pending")


def cmd_stats(args, cfg: dict) -> None:
    store = Store(cfg["storage"]["db"])
    print("[stats]", store.stats())


def cmd_accounts(args, cfg: dict) -> None:
    """列出配置里的账号、今日已发、额度。"""
    from . import accounts as accmod

    store = Store(cfg["storage"]["db"])
    try:
        rows = accmod.stats(cfg, store)
        print(f"每日总容量: {accmod.capacity(cfg)}")
        for a in rows:
            prof = Path(a["profile_dir"])
            print(f"  {a['uin']:<12} {a['name']:<18} 今日 {a['today']}/{a['max_per_day']}  "
                  f"间隔 {a['gap_minutes']}m  {'启用' if a['enabled'] else '停用'}  "
                  f"profile={'有' if prof.is_dir() else '无'}  "
                  f"上次 {a['last_published_at'] or '-'}")
    finally:
        store.close()


def cmd_whoami(args, cfg: dict) -> None:
    """无头打开首页，确认登录态并打印当前账号昵称。"""
    acc = _account_arg(cfg, getattr(args, "account", None))
    pw, ctx = browsemod.launch(cfg, headless=True, offscreen=False, profile_dir=acc["profile_dir"], uin=acc["uin"], proxy=acc.get("proxy", ""))
    try:
        page = browsemod.first_page(ctx)
        page.goto(browsemod.HOME, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4000)
        if not browsemod.login_state(ctx, page):
            print("[whoami] 未登录（先 python -m qq_feed login）")
            return
        info = page.evaluate("""() => {
            const el = document.querySelector('.app-header .avatar, .user-info .avatar, .avatar img');
            const name = document.querySelector('.user-name, .nickname, [class*=userName]');
            return {name: name ? name.innerText.trim() : '',
                    avatar: el ? (el.src || el.getAttribute('src') || '') : ''};
        }""")
        print(f"[whoami] 已登录 {acc['uin']}  nick={info.get('name') or '-'}")
    finally:
        browsemod.close(pw, ctx)


def cmd_doctor(args, cfg: dict) -> None:
    """不启动浏览器，检查配置 / 会话 / 接口 / 数据。"""
    from . import session
    from .api import ApiError, FeedClient

    ok = True
    print(f"config        : {args.config or cfgmod.DEFAULT_CONFIG}")
    print(f"source guild  : {cfg['source']['guild_number']} ({cfg['source']['guild_id']})")
    print(f"target guild  : {cfg['target']['guild_number']} ({cfg['target']['guild_id']})")
    for a in cfgmod.accounts(cfg):
        prof = Path(a["profile_dir"])
        print(f"account       : {a['uin']} ({a['name']}) enabled={a['enabled']} "
              f"cap={a['max_per_day']}/day gap={a['gap_minutes']}m "
              f"profile={'ok' if prof.is_dir() else 'missing'}")

    cookie = session.get_cookie(cfg)
    print(f"session cookie: ...{cookie[-12:]}")
    client = FeedClient(cfg["source"]["guild_number"], count=1, delay=(0, 0),
                        referer=cfg["source"]["share_url"], cookie=cookie,
                        cookie_refresh=session.make_refresher(cfg))
    try:
        d = client.fetch_page(1)
        n = len((d.get("data") or {}).get("vecFeed") or [])
        print(f"feed api      : OK retcode=0 feeds={n}")
    except ApiError as e:
        ok = False
        print(f"feed api      : FAIL {e}")

    store = Store(cfg["storage"]["db"])
    print(f"db            : {cfg['storage']['db']}  {store.stats()}")
    print("RESULT        :", "OK" if ok else "HAS-ERRORS")


# ---------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="qq_feed", description="QQ频道帖子采集 + 定时发布")
    ap.add_argument("-c", "--config", default=None)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login", help="扫码登录并保存登录态")
    p.add_argument("--account", default=None, help="指定账号 uin，默认第一个启用的")
    p.add_argument("--timeout", type=int, default=600)
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("accounts", help="列出多账号及今日额度")
    p.set_defaults(func=cmd_accounts)

    p = sub.add_parser("crawl", help="采集源频道（支持多源）")
    p.add_argument("--pages", type=int, default=0, help="每源翻页数，0=用配置")
    p.add_argument("--full", action="store_true", help="不因命中已采集而提前停止")
    p.add_argument("--days", type=int, default=0, help="只收最近 N 天（按发布时间）")
    p.add_argument("--since", default="", help="只收该日期之后的帖子，如 2026-12-09")
    p.add_argument("--source", action="append", default=[], help="只爬指定频道号或名称，可多次")
    p.set_defaults(func=cmd_crawl)

    p = sub.add_parser("plan", help="给 pending 帖子排期")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--rebuild", action="store_true", help="先撤销全部 scheduled 再重排")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("publish", help="发布到期帖子（逐条自动选号）")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--id", type=int, default=0)
    p.add_argument("--account", default=None, help="强制用某个账号 uin")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("run", help="常驻：采集 + 排期 + 定时发布")
    p.add_argument("--account", default=None, help="强制用某个账号 uin")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("list", help="列出帖子")
    p.add_argument("--status", default=None)
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="查看单条")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("reset", help="重置为 pending")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("stats", help="统计")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("doctor", help="自检：配置/会话/接口/数据")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("whoami", help="确认浏览器登录态")
    p.add_argument("--account", default=None)
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("redownload-douyin", help="按最高清晰度重下抖音视频并替换本地文件")
    p.add_argument("--name", default="", help="作者名，如 鹿鹿；留空=全部")
    p.add_argument("--all", action="store_true", help="连已发布/已跳过的也一起重下")
    p.set_defaults(func=cmd_redownload_douyin)

    p = sub.add_parser("redownload-qq",
                       help="把 QQ 频道帖子的图片替换为原图 /o= 并校验 orig_size/MD5")
    p.add_argument("--ids", default="", help="只处理这些帖子 id（逗号分隔）")
    p.add_argument("--all", action="store_true",
                   help="连已发布/已拒绝的也一起换（默认只换 scheduled/pending）")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_redownload_qq)

    p = sub.add_parser("sync", help="补齐已发布帖子的目标 feed id")
    p.add_argument("--pages", type=int, default=3)
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("web", help="启动本地发布管理台")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=cmd_web)
    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    cfg = cfgmod.load(args.config)
    setup_logging(cfg["storage"]["log_dir"], args.verbose)
    args.func(args, cfg)


if __name__ == "__main__":
    main()
