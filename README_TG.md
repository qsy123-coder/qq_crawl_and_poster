# tg_feed：Telegram 二次元内容搬运 / 审核 / 发布 MVP

> 配置在 `config.yaml` 的 `tg:` 段；审核台地址 `http://127.0.0.1:8788/tg`（与发布台同服务，已加入顶栏「TG搬运」）。

## 已实现

- 采集：`tg_feed/collector_tg.py`（Telethon / MTProto，多源频道、相册合并、图片下载压缩、跨源内容哈希去重、禁用关键词过滤；`tg.collect.include_videos=true` 时只下载 `max_video_mb`（默认 15MB）以内的小视频，大视频跳过）
- 入库：`tg_feed/store.py`（SQLite `data/tg_feed.db`：`tg_sources / tg_posts / tg_channels / tg_clicks / tg_runs / tg_settings`）
- 审核台：`/tg`（待审 / 已通过 / 排期 / 已发布 / 失败 / 已跳过 / 全部；改文案、标签、排期、通过、跳过、立即发布）
- 发布：`tg_feed/publisher_tg.py`（Bot API `sendPhoto/sendVideo/sendMediaGroup`，单条最多 10 图分组，失败自动重试，文案自动追加签名、广告、`?start=` 网站链接；文件 >45MB 自动用 Telethon 用户账号上传，`publish.user_fallback`）
- 定时发布/采集：`tg_feed/scheduler.py` 挂在发布台进程里，每 30s 发布到期排期（每日上限 `tg.publish.max_per_day` 默认 40），并按 `tg.collect.interval_minutes`（默认 30 分钟）自动增量采集图片
- 归因：`tg_feed/tracker.py` + `tg_feed/bot.py`（`/start <token>` 记点击，`/stats` 看点击/注册/付费）；站点侧回调 `POST /api/tg/track {tok, kind: click|register|pay, user_id?}`（配置 `tg.track.api_key` 后需带 `X-TG-Key` 头）
- 测试：`tests/test_tg_feed.py`（22 项，全部通过）

## 上线前配置（config.yaml → tg）

1. `api.api_id` / `api.api_hash`：https://my.telegram.org 申请；`api.proxy` 填 `socks5://127.0.0.1:17891` 之类。
2. `channel.id`：目标频道 `-100...` 或 `@username`；`channel.bot_token`：BotFather 申请的 bot token（必须把 bot 设为频道管理员）。
3. `channel.website_url`：AI 酒馆地址，发布时自动加 `?start=ch_main_main_<帖子id>`。
4. `channel.signature` / `channel.ad_text`：每条末尾固定签名和广告文案。
5. `sources`：`[{channel: "@source_channel", name: "源频道", enabled: true}]`，或在 `/tg` 页面直接添加。

## 命令

```bat
:: 首次登录（手机号 + 验证码，不走扫码；登录后保存 data/tg/main.session）
python -m tg_feed.collector_tg login

:: 采集
python -m tg_feed.collector_tg collect --limit 50
python -m tg_feed.collector_tg collect --source @xxx --limit 20

:: 发布
python -m tg_feed.publisher_tg --due --dry-run
python -m tg_feed.publisher_tg --due
python -m tg_feed.publisher_tg --id 12

:: 讨论群 / 私聊 Bot（/start 归因、/stats）
python -m tg_feed.bot

:: 单测
python -m unittest tests.test_tg_feed -v
```

## 备注

- 站点侧转化回传：`POST http://<host>:8788/api/tg/track`，body `{"tok":"ch_main_main_12","kind":"register","user_id":"u123"}`；如配置了 `tg.track.api_key` 加请求头 `X-TG-Key: <key>`。
- 定时发布线程随发布台启动；未配置 `channel.id/username` 或 `bot_token` 时自动跳过。
- 目前发布走 Bot API，不需要 userbot 发帖；采集用的接码注册号只需保持 session 有效。
- 同一时间只允许一个采集任务；`/tg` 页面 4s 轮询运行状态。

## 批量搬运（2026-12-28）

- 历史回填：`python -m tg_feed.collector_tg collect --backfill 50 --photos-only` 或 `/tg` 页面「回填图片50」（忽略 last_msg_id 往前扫最近 N 条，自动跳过已入库）。
- 自动批量：`tg.publish.auto_approve=true` + `auto_gap_minutes=5`，调度线程每 30s 把 `pending` 帖按 5 分钟间隔自动排期并发布，受 `max_per_day`（默认 40）限制。
- 页面按钮：`全部通过`（POST `/api/tg/bulk {action:"approve"}`）、`批量排期`（POST `/api/tg/bulk {action:"schedule"}`）。
- 采集后台化：定时采集在独立线程，不阻塞定时发布；单测 30 项。

## 服务器端转发模式（2026-12-28）

- `tg.collect.video_mode: forward`：含视频的源帖不下载，采集时只记录 `msg_ids`；发布时用 Telethon 采集账号 `forward_messages(..., drop_author=True)` 直接转发到目标频道并改写 caption（追加签名/广告/`?start=` 链接）。
- 实测 149MB 视频瞬间转发到 `@sese_channel`，`fwd_from=None`（不显示 Forwarded from 源频道），caption 已替换为我们的文案。
- 回填 50 条新增 28 条视频帖；`auto_approve/auto_gap_minutes` 会自动排期每 5 分钟转发一条，受 `max_per_day` 限制。
- `publish.forward_drop_author: true` 控制是否隐藏来源；设为 false 会显示 Forwarded from 源频道。

## 服务器托管 + 本地只读镜像（2026-12-28）

- 定时任务运行在 `ssh lan-old` 的 `/opt/tg_feed`（`/etc/cron.d/tg-feed`：每 5 分钟 tick、每天 08:23 采集、02:40 备份、09:12 health）。
- 本机 `data/tg_secrets.yaml` 加 `tg.remote.enabled: true`（`ssh_host: lan-old`、`read_db: data/tg_remote.db`、`interval_seconds: 15`），发布台进程内 `tg_feed/remote_sync.py` 每 15 秒拉服务器 DB 快照 + media 到本机；本机 `/tg` 页面显示实时进度但为只读（POST 返回 403）。

## 转发视频缩略图（2026-12-28）

- `collect.video_mode=forward` 时采集会顺手下载视频封面缩略图（`client.download_media(..., thumb=-1)`），存到 `media/<频道>/<msg>/thumbs/`；已入库的转发帖可用 `python -m tg_feed.collector_tg thumbs --limit 100` 补全。
- 服务端 `/opt/tg_feed/config.yaml` 的 `tg.media_dir` 必须为 `data/media`（与迁移目录、`remote_sync` tar 路径一致）。
- 本机 `/tg` 只读镜像卡片显示封面；转发视频本体仍在 Telegram 服务器，点击封面跳源消息/频道查看。

## 控制台今日看板（Phase 1，2026-12-28）

- 服务器 `python -m tg_feed.cron status`（只读、不加锁）输出 JSON：计数、published_today、配置、schedule_paused、subscribers（缓存 600s）、各源统计、recent_runs、cron_log_tail、下次计划。
- 本机 `remote_sync` 每 15 秒拉 `status` 到 `data/tg_remote_status.json`；`GET /api/tg/dashboard` 聚合今日已发/排期时间线/待审优先队列/源统计/健康；`/tg` 顶部显示今日看板。
- 紧急控制（立即采集/暂停排期/发下一条/改参数/源管理）为 Phase 2，见 `docs/tg-console-dashboard-prd.md`。

## 控制台紧急控制（Phase 2，2026-12-28）

- 服务器 `python -m tg_feed.cron control <action>`：`pause|resume`、`collect-now`、`publish-next`、`set-config --max-per-day N --gap-minutes N --window-start HH:MM --window-end HH:MM`、`source-toggle --channel @x --enabled 0|1`、`source-add --channel @x --name ...`。
- 本机 `POST /api/tg/control` `{action, params}` → `tg_feed/control.py` 通过 SSH 白名单调用（参数校验 + shlex.quote）；只读镜像下该接口允许，其余写接口仍 403。
- `/tg` 概览右侧「紧急控制」：立即采集 / 暂停·开启排期 / 立即发下一条 / 每日上限·间隔·窗口保存；来源详情：启用/停用、新增源。
- `tg_settings.schedule_paused` 为暂停状态；`publish-next` 优先最早 scheduled，其次 pending/approved 按 views DESC、created_ts DESC；绕过发布窗口/每日上限（UI 二次确认）。


## 讨论群自动评论（2026-12-29）
- 发布成功后 `tg_feed/discussion.py` 用 Telethon 账号在关联讨论群（`channel.discussion_group`）给频道帖评论，评论带 `https://soramy.com/?start=ch_main_main_<id>` 归因链接；记录在 `tg_discussion_log`，幂等不重复。
- 配置 `tg.discussion`：`enabled`、`auto_comment`、`comment_template`（占位符 `{link} {website} {channel} {group} {title}`）、`group_title`、`group_about`、`pinned_nav_text`、`delay_seconds`。
- 回填评论：`python -m tg_feed.discussion sync --limit 60`；更新群资料/置顶导航：`python -m tg_feed.discussion setup`。
