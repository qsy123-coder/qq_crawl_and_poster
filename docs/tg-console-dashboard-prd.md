# TG 搬运控制台增强 PRD（今日看板 + 源统计 + 服务器健康 + 紧急控制）

> 日期：2026-12-28
> 实现状态：Phase 1 + Phase 2 已上线（2026-12-28）
> 分支：待定（实现时从 `main` 切 `feat/tg-console-dashboard`）
> 关联：`docs/tg-feed-server-schedule-plan.md`、`README_TG.md`、`tg_feed/`、`qq_feed/static/tg.*`
> 需求澄清：已通过产品 skill 两轮问答确认（见 §0）

---

## 0. 需求澄清结论

- **最缺的信息**：今日进度与排期、各源采集统计、已发布记录与数据、任务/服务器健康（四项全要）。
- **操作范围**：只读看板 + **紧急控制**（不要求完整审核/改文案/删除）。
- **数据范围**：**今日为主**（今日已发、排期时间线、各源今日/累计数量），不做完整历史搜索分页。
- **刷新方式**：沿用现有本机 `/tg` 每 15 秒 SSH 拉取服务器快照的只读镜像。
- **紧急控制按钮**：立即采集、暂停/开启排期、立即发下一条、改上限/间隔（每日上限、发布间隔、发布窗口）。
- **今日看板展示项**：排期时间线、发布计数、频道订阅数、今日已发列表。
- **各源统计粒度**：数量统计、采集状态、播放量质量、源管理按钮（启用/停用、新增源）。
- **控制通道**：**SSH 白名单**（本机控制台用现有 `ssh lan-old` 密钥执行固定命令，不新增服务器端口/HTTP 服务）。

---

## 1. 背景与问题

当前 `/tg`（`http://127.0.0.1:8788/tg`）是服务器 `lan-old:/opt/tg_feed` 的只读镜像：

- 已有：顶部提示「服务器托管中 · 只读镜像 更新时间」、4 个概览数字（待审/已发布/到期排期/点击注册）、配置摘要、待审列表（缩略图+播放量）、单条详情。
- 不足：
  1. **看不到“今天发得怎么样”**：今日已发数量/上限、今日已发列表（时间、来源、播放量、频道消息链接）、下一条倒计时；
  2. **看不到排期时间线**：没有 scheduled 队列/未来发布计划，只能看数据库；
  3. **看不到各源情况**：三个源各自入库/待审/已发/拒绝、今日新增、最后扫描时间、错误、平均播放量都没有；
  4. **看不到已发布数据与服务器健康**：已发布帖子列表、帖子链接、播放量质量；服务器 cron 是否正常、最近采集/发布/备份/健康检查日志、失败原因；
  5. **不能处理紧急情况**：想立刻采集/暂停/插队发一条/改每日上限，只能 SSH 手动操作；
  6. 频道订阅数、总播放数据没有展示。

服务器侧现状（已上线）：`/opt/tg_feed` + `/etc/cron.d/tg-feed`：tick 每 5 分钟（:02/:07/…）、每日 08:23 采集+回填 50、02:40 备份、09:12 健康检查；发布窗口 08:10–23:00、每日上限 40、间隔 20 分钟、pending 按 `views DESC, created_ts DESC` 排序；频道 `@sese_channel` + 讨论群 `@sese_talk` + Bot `@sese_channel_bot`；本机 `tg_feed/remote_sync.py` 每 15 秒同步 `snapshot.db` + media 到 `data/tg_remote.db`、`data/tg/media`。

---

## 2. 目标 / 非目标

### 目标

1. **今日看板**（P0）：一屏看到频道订阅数、今日已发 `x/40`、待审/排期/失败/跳过、下一条发布时间（倒计时）、今日已发列表（含封面、源、播放量、频道消息链接）。
2. **排期时间线**（P0）：scheduled 列表按时间排序；若暂无排期，展示待审队列按播放量优先的“即将发布”预览（最多 20 条）。
3. **各源采集统计**（P0）：每个源的数量统计（总/待审/排期/已发/拒绝/今日新增）、采集状态（启用、最后扫描、last_msg_id、上次错误）、播放量质量（平均/最高 views、最近入库标题）；源管理按钮（启用/停用、新增源）。
4. **已发布记录**（P0）：最近/今日已发布列表（时间、源、类型、播放量、频道消息链接），不超过 100 条，按发布时间倒序。
5. **任务/服务器健康**（P0）：server cron 运行状态、最近 tick/collect/backup/health 日志摘要、最近错误、下次采集/发布/备份时间（根据配置计算）、服务器时间。
6. **紧急控制**（P1，SSH 白名单）：立即采集、暂停/开启自动排期、立即发下一条、修改每日上限 / 发布间隔 / 发布窗口。
7. **只读镜像继续工作**：不新增服务器对外端口；本机刷新仍 15 秒一次；控制操作点击后立刻触发并在页面显示结果。

### 非目标

- 不在控制台做完整审核/编辑文案/删除/重排（后续迭代）；
- 不做服务器端 Web 界面/公开 API（二期可评估）；
- 不做多用户权限/登录（本机 8788 仅本机访问）；
- 不改 lan-ai 项目的任何服务、cron、数据库；
- 不做跨源去重强化、内容 AI 审核、评论管理；
- 不改变已上线的发布规则（除非通过“改上限/间隔/窗口”按钮显式修改）。

---

## 3. 用户故事

1. 作为运营者，我打开 `/tg` 就能看到今天已发几条、还剩几条额度、下一条什么时候发、接下来发什么，而不是只看到“已发布 40”。
2. 作为运营者，我想看到今天发过的帖子封面/标题/播放量和频道链接，直接点链接跳到 Telegram 验证。
3. 作为运营者，我想比较三个源（@R18_3D2DMMD、@bctrfx、@libraryNSFW1）哪个出爆款、哪个今天没更新、哪个报错。
4. 作为运营者，服务器采集/备份/健康检查有没有失败，我不用 SSH 就能看到最近结果。
5. 作为运营者，遇到源频道更新了我想**立即采集**，或者想**暂停/恢复自动排期**，或把间隔从 20 分钟改成 10 分钟，点按钮即可。
6. 作为运营者，我想临时插队发一条已排期/待审内容（“立即发下一条”），页面告诉我是哪一条、发成功没有。

---

## 4. 方案设计

### 4.1 总体结构

```
本机浏览器
  └─ http://127.0.0.1:8788/tg （qq_feed/static/tg.html + tg.js）
       ├─ GET /api/tg/state        （概览 + 今日计数 + 配置 + 远端状态）
       ├─ GET /api/tg/dashboard    （今日已发、排期时间线、源统计、服务器健康、已发布）
       ├─ GET /api/tg/posts...     （现有列表/详情/媒体）
       └─ POST /api/tg/control     （本机只读镜像时仍允许白名单控制）
              └─ tg_feed/control.py → ssh lan-old 执行固定命令（参数校验/白名单）

本机后台：
  tg_feed/remote_sync.py 每 15 秒：
    1) ssh lan-old: 服务器端 SQLite backup → /opt/tg_feed/data/snapshot.db
    2) ssh lan-old: `python -m tg_feed.cron status > /opt/tg_feed/data/status.json`
    3) scp snapshot.db + status.json + media tar -> 本机 data/tg_remote.db / data/tg_remote_status.json / data/tg/media

服务器 lan-old:/opt/tg_feed：
  - cron.py 新增 `status` 子命令（JSON：服务器时间、cron.log 尾、最近 runs、频道订阅数(缓存)、源状态、配置摘要）
  - cron.py 现有 tick/collect/backup/health 不变
  - settings 新增 `schedule_paused`（tick 检查）
  - config.yaml 可通过白名单控制修改发布参数
```

### 4.2 为什么这次做（取舍）

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 只读镜像 + SSH 白名单控制（本方案） | 复用现有 key 和快照链路；不新增端口/鉴权；改动集中在本机+两个 CLI；当天可交付 | 控制依赖本机 SSH；无法浏览器远程操作 | **本期采用** |
| B. 服务器只读/控制 HTTP API + 鉴权 | 任意设备可看/控，实时 | 需设计鉴权、端口/nginx、csrf/限流，风险面变大；当前只有本机用 | 二期再评估 |
| C. 只加本机静态查询页面（不 control） | 改动最小 | 不满足“紧急控制”与“源管理按钮” | 不采用 |
| D. 继续 SSH 手敲命令 | 零代码 | 体验差、看不到可视化看板 | 不采用 |

### 4.3 页面布局（/tg）

沿用 `docs/ui-design-system.md` 规范（公共顶栏、`.panel`、`.stat-grid`、`.tbl`、`.badge`、`.tabs` 等已有类；新增少量 `.tg-*` 类先写进 `style.css` 并登记文档；禁止内联样式）。

1. **顶部状态条**：`服务器托管中 · 只读镜像 更新时间` + 频道 `@sese_channel` 订阅数 + 服务器时间 + 健康徽标（cron 正常/最近错误）。
2. **今日概览卡片**（`.stat-grid`）：
   - 今日已发 `x/40`；待审；排期；失败；已跳过；
   - 下一条：时间 + 倒计时 + 标题 + 封面缩略图；
   - 订阅数（取不到显示 `—`）。
3. **紧急控制区**（右栏顶部，面板）：
   - 按钮：`立即采集`、`暂停排期/开启排期`（展示当前状态）、`立即发下一条`（confirm 显示将发哪条）、`保存参数`（每日上限 / 间隔分钟 / 发布窗口）；
   - 操作结果显示在按钮旁（成功/失败原因/执行耗时）。
4. **排期时间线**：scheduled 列表（时间、源、封面、标题、views、剩余分钟）；无排期时展示按优先级即将发布的 pending Top 20。
5. **今日已发列表**：今日发布的帖子：时间、源频道、媒体类型（图/视频）、封面、标题、views、频道消息链接（`https://t.me/sese_channel/<published_msg_id>`）。
6. **各源统计**：表格/卡片列：源、启用、总数、待审、排期、已发、拒绝、今日新增、平均/最高 views、最近扫描、last_msg_id、错误；行内按钮：启用/停用；面板顶部“新增源”输入（@channel + 名称）。
7. **服务器健康**：cron 状态、最近 cron.log 5 行、最近 collect/tick/backup/health 结果与耗时、下次计划时间（根据 cron 配置展示：tick 下一 5 分钟窗、每日 08:23 采集、02:40 备份、09:12 健康检查）。
8. 现有待审列表/详情保留在下方，按 views 排序，卡片显示 views；仍为只读。

### 4.4 数据与接口

#### 4.4.1 服务器 `tg_feed/cron.py` 新增

- `python -m tg_feed.cron status`：输出 JSON（不修改数据）：
  ```json
  {
    "ok": true, "server_time": "2026-12-28 14:05:00",
    "counts": {"pending":16,"scheduled":0,"published":40,"failed":0,"rejected":6,"approved":0,"all":62},
    "published_today": 40,
    "max_per_day": 40, "gap_minutes": 20, "window": ["08:10","23:00"],
    "schedule_paused": false,
    "subscribers": 123,            // Telethon GetFullChannelRequest 缓存 300s，失败 null
    "sources": [{"channel":"@...","name":"...","enabled":1,"total":n,"pending":n,"scheduled":n,"published":n,"rejected":n,"today_new":n,"avg_views":n,"max_views":n,"last_scanned_at":"...","last_msg_id":n,"last_error":"","last_title":"..."}],
    "recent_runs": [{"kind":"collect|publish","started_at":"...","finished_at":"...","ok":1,"detail":"..."}],
    "cron_log_tail": ["..."],
    "next": {"tick":"HH:MM","collect":"08:23","backup":"02:40","health":"09:12"},
    "last_control": {"action":"...","at":"...","result":"..."}
  }
  ```
- `python -m tg_feed.cron control <action> [args]`：白名单动作，校验参数后执行并写 `tg_settings.last_control`：
  - `collect-now`：立即执行一次增量采集（不 backfill；超时 600s；单实例锁由 cron.py 内部处理；若 lock_busy 返回提示）；
  - `pause` / `resume`：写 `tg_settings.schedule_paused=1/0`；`scheduler.tick` 在窗口检查后若 paused 返回 `skipped:"paused"`；
  - `publish-next`：按优先级（scheduled 最早到期优先，其次 pending/approved 按 views DESC, created_ts DESC）选 1 条立即发布；绕过发布窗口与每日上限（紧急操作，UI 需 confirm 显示目标）；失败回写错误；
  - `set-config --max-per-day N --gap-minutes N --window-start HH:MM --window-end HH:MM`：校验范围（max 1–200、gap 1–240、HH:MM），更新 `/opt/tg_feed/config.yaml` 的 `tg.publish.*`；
  - `source-toggle --channel @x --enabled 0|1`：更新 `tg_sources.enabled`；
  - `source-add --channel @x --name "..."`：规范化频道、加入频道（Telethon JoinChannelRequest，可选）并 `ensure_source`，写 `tg_settings` 记录；失败返回原因。
- `status` 生成 `status.json` 可写成 `/opt/tg_feed/data/status.json`（控制台镜像读取）。

#### 4.4.2 本机 `remote_sync.py`

- 每次同步增加拉取 `status.json` 到 `data/tg_remote_status.json`（与 snapshot.db 同周期）；同步失败保留上一次快照并写 `remote_error`。
- 不改变 15 秒周期；media tar 仍按现有逻辑。

#### 4.4.3 本机 API

- `GET /api/tg/dashboard`：读取 `tg_remote_status.json` + `tg_remote.db` 聚合出：
  - `today_published`: 今日 published 帖（id、published_at、published_msg_id、source_channel、caption 首行、thumb_url、views、kind）
  - `scheduled`: 全部 scheduled 按 scheduled_at 升序（含 thumb/views）
  - `next_queue`: 无 scheduled 时按 pending_rows 优先级 Top20
  - `sources`: 来自 status.json（若缺失则从 DB 聚合）
  - `health`: server_time/cron_log_tail/recent_runs/next/subscribers/schedule_paused
  - `controls`: max_per_day/gap_minutes/window/schedule_paused
- `POST /api/tg/control`（**远程镜像模式下允许的白名单写接口**，不再全 403）：
  - body `{action: "collect_now"|"pause"|"resume"|"publish_next"|"update_config"|"source_toggle"|"source_add", ...}`
  - 服务端映射到 `tg_feed/control.py`（白名单，不拼接 shell；参数校验）；SSH 超时 120s（collect_now）/30s（其他）；返回执行结果；完成后触发一次 `remote_sync.fetch_once` 立即刷新。
  - 其他写接口（approve/reject/patch/publish-by-id/bulk）保持 403 只读。
- 现有 `/api/tg/state`、`/api/tg/posts` 兼容增加字段：`views`（已加）、`dashboard_version: 1`。

#### 4.4.4 数据变更

- `tg_settings`：新增 `schedule_paused`、`last_control`、`subscribers_cache`（JSON：count、ts）。
- `tg_sources`：无需新增列；源统计通过 SQL 聚合 `tg_posts`。
- `/opt/tg_feed/data/status.json`（服务器生成，非 DB）。

---

## 5. 边界与异常

| 场景 | 行为 |
|---|---|
| 本机 SSH 不可用/超时 | 看板继续显示上次快照，顶部显示“同步失败 + 时间”；控制按钮报错“SSH 连接失败”；不显示假数据 |
| 服务器 cron 停了 | 健康区显示 cron 状态异常（status 里带 `cron_active`），最近日志为空提示 |
| 订阅数获取失败（Telethon FloodWait/权限） | 显示 `—`，缓存 5 分钟，不影响其他面板 |
| 排期为空（今日达上限或窗口外） | 时间线显示“暂无排期”，展示“待审优先级 Top20”，并提示原因（`daily_limit` / `outside_window` / `paused`） |
| 立即发下一条 fail | 返回错误原因、不重复发；把 last_error 写回并显示 |
| 暂停排期时 | tick 返回 `skipped: paused`；立即发了不受影响？定义：`publish-next` 仍可发，但自动 tick 不发；文案说明 |
| 改配置非法值 | 服务端校验并返回错误，不写文件（max_per_day 1–200、gap 1–240、window HH:MM 且 start<end 或跨零点） |
| 源新增失败（找不到频道/未登录/已存在） | 返回具体原因，不修改本地/服务器 DB |
| 并发控制点击 | 本机 control 模块串行锁 + 服务器 cron.lock；重复点击给出“正在执行” |
| 本地镜像旧/快照写入中 | `os.replace` 原子替换；SQLite busy 重试一次；列表展示 `remote_updated_at` |
| 只读模式下其他功能 | 除 `/api/tg/control` 外所有写作仍返回 403，防止误改本地快照 |

---

## 6. 验收标准（可勾选）

- [ ] `/tg` 顶部显示频道订阅数（或 `—`）、当前时间、镜像更新时间、健康状态；
- [ ] 今日概览显示 今日已发/上限、待审、排期、失败、已跳过，以及下一条时间/倒计时/标题/封面；
- [ ] 今日已发列表展示今日所有已发布帖（时间、源、封面、views、频道链接），数量与 DB 一致；
- [ ] 排期时间线展示 scheduled 按时间升序；无排期时展示按 views 优先级 Top20 pending；
- [ ] 各源统计展示三个源的数量/今日新增/播放质量/采集状态，与 `tg_remote.db`/`status.json` 一致；
- [ ] 服务器健康展示最近 cron.log 5 行、最近 runs、下次 tick/collect/backup/health 时间；
- [ ] 按钮「立即采集」可触发服务器 collect 并在 30 秒内看到 `last_scanned_at` 变化/新日志；
- [ ] 「暂停排期/开启排期」状态切换并持久化（服务器 `tg_settings.schedule_paused`，tick 尊重该状态）；
- [ ] 「立即发下一条」能按优先级发布 1 条并返回频道消息 id，完成后计入今日已发；
- [ ] 「保存参数」能修改 max_per_day / auto_gap_minutes / window 并写入服务器 config.yaml，刷新后仍生效；
- [ ] 「源管理」能启停指定源、新增源（成功/失败都有明确提示），DB 与 config 同步；
- [ ] UI 不写 `<style>`/`style=`/`el.style.*`，使用现有设计系统类；`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出；
- [ ] 单测全过（现有 37 + 新增 ≥8 项），并有 Playwright 冒烟：`/tg` 各区块可见、无 JS 报错、控制按钮（mock/真实测试）有结果反馈。

---

## 7. 测试计划

- **单测（Python）**：
  - `cron.status` JSON 结构/计数/源聚合/订阅缓存失败降级；
  - `cron.control` 参数校验、白名单拒绝未知 action、pause/resume 持久化、set-config 边界、source-toggle/source-add 逻辑；
  - scheduler `tick` 在 `schedule_paused=1` 时返回 paused；`publish_next` 优先级选择（scheduled 最早，其次 views DESC/created_ts DESC）；
  - remote_sync 同时拉取 snapshot.db + status.json 的失败隔离；
  - 本机 `/api/tg/dashboard` 聚合字段与空态/异常。
- **组件/前端**：
  - Playwright 打开 `/tg`：订阅数/今日计数/时间线/源表格/健康区/今日已发列表渲染；卡片封面加载；点击控制按钮触发 confirm 与结果提示（测试环境可用 stub 或真实 dry 参数）；无 console error。
- **集成/E2E（服务器测试环境或真实执行）**：
  - 立即采集：观察 `last_scanned_at`；
  - 暂停排期：手动调用 `cron tick` 返回 `skipped: paused`，恢复后正常；
  - 立即发下一条：发布到 `@sese_channel` 并在频道历史确认；
  - 改间隔/上限：`config.yaml` 更新且 tick 读取新值；
  - 源切换：启用/停用后 tick 不再/重新采集该源。
- **回归**：确保 QQ 发布台（8788 其它页面）和 lan-old 既有 cron/servers 不受影响（`card-sync`、`lan-monitor`、`soramy-failover` 仍 active）。

---

## 8. 风险与回滚

- **风险**：控制命令误操作（立即发/改配置）→ 全部按钮二次确认、参数服务端校验、动作写 `tg_settings.last_control` 审计；`publish-next` 显示将发的帖子并要求 confirm。
- **风险**：SSH 控制失败/网络抖动 → 超时与明确错误提示，不重试盲发；服务器 cron 锁保证不并发。
- **风险**：订阅数/状态接口触发 Telegram 限流 → 订阅数缓存 300s，`status` 失败时返回 null 不阻塞。
- **回滚**：
  - 移除 `/tg` 新增区块/API 恢复旧版（git revert 对应 commit）；
  - 服务器控制动作：`pause` 可 `resume`；改配置前脚本自动备份 `config.yaml.bak_<ts>`，可从备份恢复；
  - 只读镜像链路不变，保留当前 15 秒快照逻辑。

---

## 9. 分期

- **Phase 1（P0，先做看板只读增强）**：服务器 `cron status` + `remote_sync` 拉 status.json + `/api/tg/dashboard` + `/tg` 今日概览/排期时间线/今日已发/源统计/服务器健康/订阅数。
- **Phase 2（P1，紧急控制）**：`tg_feed/control.py` SSH 白名单 + `/api/tg/control` + 按钮：立即采集、暂停/开启排期、立即发下一条、改上限/间隔/窗口、源启停/新增；scheduler paused 支持；`publish-next` 审计与 confirm。
- **后续（非本期）**：完整审核/编辑/删帖/重试、服务器只读/控制 API、历史搜索分页。
