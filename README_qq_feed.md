# QQ频道（pd.qq.com）帖子采集 + 定时发布

从源频道 `https://pd.qq.com/s/61lje2d89n`（美少女鉴赏家，`guild_number=pd12123123`）
采集帖子，按排期用 QQ `2175075194` 发布到目标频道 `https://pd.qq.com/s/gjtfp3w9m4?b=5`
（Cosplay美少女鉴赏，`guild_number=pd78757535`）。

本目录原有 `collector.py` 是 **QQ 群合并聊天记录**采集器（NapCat/OneBot），与频道无关，互不影响。

---

## 1. 链路

```
采集（纯 HTTP，无需浏览器）
  POST https://pd.qq.com/qunng/guild/gotrpc/noauth/
       trpc.qchannel.commreader.ComReader/GetGuildFeeds
  ├─ 参数：guild_number + pageNum 翻页（10 条/页）
  ├─ 必需头：x-oidb / x-qq-client-appid / origin / referer
  └─ 必需 cookie：p_uin + uuid（游客 uid，服务端下发，随机值 retcode=10006）

  → 解析 contents.contents[]（文本/表情/#话题#）、images[]、videos[]、poster、channelInfo
  → 媒体立即落盘（图片/视频 URL 带时效签名）
  → SQLite(data/qq_feed.db)

发布（Playwright + Chrome 持久化 profile）
  打开目标频道分享页 → 聚焦 .editor-area → insert_text 正文
  → input[type=file] 上传图片 → （可选）选版块 → 点“发表”
  → 以 pd.qq.com/qunng 的 Publish/Feed 响应 retcode==0 判定成功
```

浏览器登录态存在 `data/profile_2175075194/`，扫码一次长期有效。

---

## 2. 来源：抖音作者（可选）

`config.yaml` 的 `douyin.users` 配作者主页，采集走独立链路：

- 屏外有头 Chrome 打开作者主页，拦截 `aweme/v1/web/aweme/post/` 响应拿到视频列表
  （该接口要 a_bogus 签名，自己拼参数过不了；headless 会被风控）
- 封面图必下，视频仅在 `target.attach_video: true` 时下载；图文帖按 9 图上限下载
- 频道一条帖子只能「图片」或「视频」二选一：发布器检测到 mp4 就按视频帖发（丢弃封面图），
  并且要等编辑器里的百分比消失（转码完成）才点发表
- `source_key = dy_<aweme_id>` 去重；`source_guild = douyin:<sec_uid>`；
  发到目标频道时正文 = 视频描述（**已去掉 #话题标签**），附带封面图
- 只抓抖音：`python -m qq_feed crawl --source 抖音`
- 抖音用独立 profile `data/profile_douyin`，和 QQ 登录态完全隔离；首次访问可能弹验证码，
  手动在弹出的窗口（在屏幕外）处理一次后 cookie 会保留

## 2.1 一次性准备

```bat
cd /d F:\Projects\qq_crawl_and_poster
python -m pip install -r requirements.txt
python -m playwright install chromium

:: 无头登录：不弹窗，二维码存成图片，用手机 QQ 扫图片
python -m qq_feed login
:: 输出: [login] 二维码已保存: logs\qq_login_qr.png
```

用手机 QQ（2175075194）打开 `logs\qq_login_qr.png` 扫码确认。整个过程无窗口。

### 多账号发布

`config.yaml` 的 `accounts` 列表每个号一项；网页右上角「账号」面板逐个扫码/检测，
帖子详情里可以指定「发布账号」（留空 = 自动）。

- 左栏「内容库」标题旁的账号下拉：**全部账号 / 每个号 / 未分配**。切到哪个号，计数、今日额度和列表（待审/排期/已发布/失败/已删除/已跳过）就只显示那个号的数据
- 审核通过时就把帖子分配到具体账号（按当天已排+已发的余量轮转），所以「排期」页一开始就能按号看清归属
- 历史 scheduled 没写账号的，服务启动时自动补分配（`planner.backfill_accounts`）
- 选号规则：今天已发少的优先 → 上次发帖早的优先；指定账号优先但仍受该号额度/间隔约束
- 每小时/每天的节奏按账号各自 `gap_minutes` / `max_per_day` 卡，全局 `publish.gap_minutes` 兜底
- 发布记录写进 `posts.account_uin`；删除帖子会用它当初发布时的账号
- 所有账号都不可用时，帖子改期 20 分钟后再由调度重试

> pd.qq.com 现在有 TEO/gcaptcha 挑战，headless 会一直停在挑战页。发布/检测/扫码统一用
> **有头 + 窗口移到屏外**（`--window-position=-32000,-32000`）模式，看不见窗口但能过挑战。

### 网页端扫码登录（另一种方式）

管理台右上角「账号」→ 对应账号点「扫码」→ 弹窗里直接显示二维码 → 手机 QQ 扫码 → 检测到 skey/p_skey 后自动关窗、
登录态写回 `data/profile_2175075194/`，不用再跑 CLI。

- 接口：`POST /api/login/start`、`POST /api/login/stop`、`GET /api/login/status`、`GET /api/login/qr`
- 实现：`qq_feed/login_session.py`（后台线程持有无头浏览器）+ `qq_feed/qr.py`（截二维码，CLI 共用）
- 二维码原图只有 87×87（`<img id="qrlogin_img" src=".../ssl/ptqrshow?...">`），前端最近邻放大显示
- 每 45s 重截；超过 100s 没换码会点一次二维码让 ptlogin 重新下发
- 扫码期间浏览器 profile 被占用：发布/删除任务顺延到下一轮调度，不会失败
登录成功判据：cookie 里出现 `skey` / `p_skey`。之后 profile 目录不要删。

---

## 3. 命令

```bat
:: 采集所有 source.guilds（默认每源 5 页，命中已采集即停）
python -m qq_feed crawl
python -m qq_feed crawl --pages 20 --full      :: 全量回采，不因命中已采集停
python -m qq_feed crawl --days 1               :: 只收最近 24 小时的帖子
python -m qq_feed crawl --since 2026-12-09     :: 只收某天 00:00 之后
python -m qq_feed crawl --source Cosplay001 --source meinvshuaige   :: 只爬指定频道

:: 给 pending 帖子排期（每日 09:00-23:30，间隔 15 分钟，每天最多 8 条）
python -m qq_feed plan
python -m qq_feed plan --rebuild               :: 撤销旧排期重排

:: 发布（到期队列）
python -m qq_feed publish --limit 3
python -m qq_feed publish --id 12 --dry-run    :: 只填不点发表，截图确认选择器

:: 常驻：采集 + 排期 + 到点发布（逐条自动选号）
python -m qq_feed run

:: 多账号
python -m qq_feed accounts                          :: 看每个号今日已发/额度/上次发帖
python -m qq_feed login --account 2175075194        :: 指定账号扫码登录
python -m qq_feed publish --account 2175075194      :: 强制用某个号发
python -m qq_feed whoami --account 2175075194

:: 查看
python -m qq_feed stats
python -m qq_feed list --status scheduled
python -m qq_feed show 12
python -m qq_feed reset 12                     :: 发布失败后重置为 pending
```

Windows 开机自启（可选）：

```bat
schtasks /Create /TN "qq_feed" /TR "F:\Projects\qq_crawl_and_poster\qq_feed_run.bat" /SC ONLOGON /RL HIGHEST
```

---

## 3.5 发布管理台（网页）

```bat
qq_feed_web.bat
:: 或
python -m qq_feed web          :: 默认 http://127.0.0.1:8787
```

页面只监听 `127.0.0.1`，无登录。功能：

| 区域 | 能做什么 |
|---|---|
| 顶部 | 今日已发/每日容量、发布队列、账号登录汇总（带头像叠放）；「账号」管理、「工具」菜单（检测登录态 / 同步 feed id）、立即采集、暂停发布 |
| 账号头像 | 顶栏账号汇总、左栏账号筛选、账号弹窗、详情「发布账号」与账号信息、帖子卡片缩略图、扫码弹窗都显示对应 QQ 头像。服务端 `/api/avatar?uin=` 拉取 qlogo 并缓存到 `data/avatars/`（7 天），离线时返回按号取色的剪影兜底 |
| 左栏 | 「内容库」账号筛选 + 待审/排期/已发布/失败/已删除/已跳过（带计数），搜索正文/作者/版块/来源；滚到底自动加载下一页（20 条/页）。「失败」页可直接重试或通过排期 |
| 卡片图标 | 每条帖子右侧常驻快捷操作（悬停有说明）：待审/失败 = 通过并排期、立即发布、跳过；排期 = 立即发布、取消排期、演练；已发布 = 复制 feed id、标记已删、从频道删除；已跳过 = 恢复到待审核。删除/跳过/发布前会二次确认，操作不会误触打开详情 |
| 来源池 | 按 **QQ频道 / 抖音** 分类，列出具体频道名或作者名；每条帖子卡片带来源标签与来源名，详情顶部也标出来源。下拉可筛「全部 QQ 频道 / 全部抖音 / 单个来源」，括号里是当前状态+账号+搜索条件下的条数 |
| 排序 | 最新抓取、最早抓取、排期从近到远/从远到近、发布最新/最早、源帖最新/最早；在待审、排期、已发布等所有页签都生效，卡片时间会标明 `源/排/发` |
| 布局 | 默认左栏 400px，拖动中间分隔条可调整（双击复位），宽度记在 localStorage |
| 状态保持 | 标签页、搜索词、账号筛选、来源筛选、排序方式、选中帖、已加载页数、滚动位置都存在 localStorage，刷新后原样恢复 |
| 刷新策略 | 每 5s 只拉状态；数据有变化时显示「列表有更新」提示，点一下才刷新，不再自动跳回第 1 页 |
| 多选 | `Ctrl+点击` 逐条勾选，`Shift+点击` 连选一段；左栏底部出现批量通过 / 批量跳过 / 全选本页 |
| 右栏 | 帖子详情：改正文、拖拽调图片顺序、删图、选版块与发布账号 |
| 大图 | 点图片全屏查看，`←/→` 切换，`Esc` 关闭 |
| 操作条 | 详情底部固定操作条：排期时间 + «通过并排期» / «立即发布»；「更多」里放演练发布、跳过、改时间/取消排期等次要动作；改了正文才出现「保存修改」 |
| 删除 | 已发布的帖子可在「更多」里「删除」（真删频道里的）或「标记已删」（仅本地）；顶部「工具 → 同步 feed id」补齐历史帖子的 feed id |

**硬规则**：只有状态为 `scheduled` 且到点的帖子才会发；新抓的帖子是 `pending`，
不点「通过」永远不会进发布队列。

状态机：

```
pending ─通过→ scheduled ─到点→ publishing ─成功→ published
   │                │                 └失败→ failed（可重试）
   └跳过→ rejected
```

「演练发布」走完整发布流程（打开目标频道、填正文、传图）但**不点发表**，
截图落在 `logs/dryrun_*.png`，用于确认编辑效果。

与 `python -m qq_feed run` 二选一：两者都会消费发布队列，同时开会导致重复发布。

## 4. 配置（config.yaml）

| 键 | 说明 |
|---|---|
| `source.guilds[]` | 多源列表：`name` / `guild_number` / `share_url` / 可选 `max_pages`、`enabled`。频道号不一定是 `pd...`，如 `Cosplay001`、`96d8ukx246`；用分享短链时靠 `scripts/resolve_guilds.py` 解析 |
| `source.guild_number` | 旧单源字段；`guilds` 为空时生效 |
| `accounts[]` | 多账号：`uin` / `name` / `profile_dir` / `enabled` / `max_per_day` / `gap_minutes`。每号独立 profile，登录态互不影响 |
| `publish.max_per_day` | 单号未单独配置时的默认每日上限；总容量 = 各启用账号上限之和 |
| `target.share_url` | 目标频道分享页（含 `?b=5`） |
| `target.section` | 目标版块名；留空 = 不选择版块 |
| `target.max_images_per_post` | 单帖最多上传图片数（默认 9） |
| `target.attach_video` | `true` 连视频一起传；`false` 只传视频封面图 |
| `publish.gap_minutes` | 同一个号两帖最小间隔 |
| `publish.daily_window` | 每日发布窗口（北京时间） |
| `publish.daily_target` | **每天总共发几条（权威值，默认 8）**；实际执行 = min(目标, 各账号上限之和) |
| `publish.max_per_day` | 没有账号配置时的兜底单号上限 |
| `publish.jitter_minutes` | 时间抖动幅度（默认 ±20 分钟） |
| `publish.stale_grace_minutes` | 到点超过该分钟数还没发出去，就压缩重排进当天剩余窗口（默认 5 分钟） |
| `publish.retry_max` / `retry_delay_minutes` | 发布失败重试次数 / 间隔；彻底失败后从后续队列自动补位 |
| `crawl.interval_minutes` | 采集周期 |
| `browser.profile_dir` | 登录态目录，删了要重新扫码 |
| `web.host` / `web.port` | 管理台监听地址，默认 `127.0.0.1:8787` |

---

## 5. 实测行为（2026-12-04 验证）

- 发布成功判据：`trpc.qchannel.commwriter.ComWriter/PublishFeed` 返回 `retcode=0`，
  响应里 `data.feed.id` 即目标帖子 ID，已回写 `posts.target_feed_id`。
- **草稿会持久化**：频道自动保存未发布的正文和图片，下一次打开会自动带出。
  发布前 `_clear_composer()` 会先清空正文并逐个点掉图片，避免内容叠加（实测踩过：2 张图变 4 张）。
- **广场列表有 10–60s 传播延迟**：PublishFeed 成功后再查 `GetGuildFeeds` 可能暂时查不到，
  因此以接口响应里的 feed id 为准，`verify_published()` 只作兜底（带 4 次重试）。
- **目标频道取列表要 `need_channel_list=True`**，否则 `vecFeed` 为空 —— 分享页 `?b=5` 的
  “全部” tab 在帖子刚发布时也可能显示空状态，属正常。
- 编辑器是 ProseMirror：`keyboard.type` 可正常触发同步；`locator.fill()` 无效。
- 分享页有 `review_before_publish` 标记，但实测发布即入库（`audit_status=3`）。

## 5.5 关机 / 长时间离线

服务不在就不会发帖，这是硬限制。为了避免"回来一口气补发一堆"，排期做了宽限：

- 错过 **≤ 45 分钟**：算稍晚，开机后正常补发
- 错过 **> 45 分钟**：不补发，自动改到队尾的空位（每天仍然最多 4 条）

开机自启（用户级，免管理员）：

```
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\qqfeed_web.vbs
```

它调用 `qq_feed_service.bat`，静默启动，不开浏览器。删掉这个 vbs 即可取消。
注意是**登录后**启动，开机停在登录界面不会跑。

关闭睡眠（按需执行）：

```bat
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

## 6. 失败处理

| 现象 | 原因 | 处理 |
|---|---|---|
| `retcode=10006 登录态非法` | 游客 cookie 失效 | 删 `data/session.json`，下次自动 bootstrap |
| `retcode=150 no privilege` | 缺 `x-oidb` / `x-qq-client-appid` 头 | 检查 `qq_feed/api.py` 请求头 |
| 采集 0 条且 `retcode=0` | 该频道未开“广场/推荐”feed | 换 `guild_number`；或改用页面 DOM 采集 |
| 发布报“未登录” | profile 登录态过期 | 重新 `python -m qq_feed login` |
| 找不到编辑器 | 登录后页面结构变化 | `publish --dry-run` 截图，改 `publisher.EDITABLE_SELECTORS` |
| 上传卡住 | 图片过大/网络慢 | 调大 `publish.timeout_seconds` |
| 发表后无确认 | 发布接口未命中关键字 | 看 `logs/*.png`；`_wait_result` 已带 DOM toast 兜底 |

日志：`logs/qq_feed.log`；截图：`logs/*.png`。

---

## 7. 回滚

```bat
:: 停掉常驻
taskkill /F /IM python.exe        :: 或 Ctrl+C 对应窗口

:: 清空采集数据（保留登录态）
del data\qq_feed.db
rmdir /S /Q data\media

:: 退出登录
rmdir /S /Q data\profile_2175075194
```

---

## 8. 合并聊天记录流水线（发布台集成）

除频道图文采集/发布外，发布台新增两个页面：

| 页面 | 地址 | 用途 |
|---|---|---|
| 合并聊天记录 | `http://127.0.0.1:8788/merged` | 拉取源群/中转群的合并记录，筛选、审核、加工、投递到 QQ 群/“我” |
| 引流配置 | `http://127.0.0.1:8788/traffic` | 全局模板 + 按投递目标覆盖：开头文案、末尾文案+链接、频道邀请卡 |

### 8.1 使用顺序

1. 页面顶部「启动」拉起便携 QQ（默认发送号 1420286242）。
2. 采集需要 3372543343：下拉选 3372543343 →「切换」。
3. 「拉取来源」选中转群 `1126407594` 或源群 `1127523449`，填数量/页数 →「拉取并筛选」。
4. 自动完成：展开嵌套、合并同消息多图、剔除旧引流、下载媒体、图片有效性/文字占比/CLIP+人脸筛选。
5. 待审列表逐条「详情」：看大图、删图、上移下移、改正文、改开头/末尾文案、选投递目标 →「保存修改」。
6. 「通过」后切到发送号 1420286242，再「投递」。投递走 packet 通道，目标会话只出现合并卡片 + 频道卡。
7. 「引流配置」保存后立即生效；目标覆盖优先于全局默认。

### 8.2 数据表

新增三张表（与 posts/runs/settings 同库 `data/qq_feed.db`）：

- `merged_records`：拉取到的记录、节点、状态、逐条引流覆盖、投递结果；
- `traffic_templates`：`scope=global` 全局模板，`scope=target` 目标覆盖；
- `delivery_targets`：投递目标（默认“我自己”，可加群）。

### 8.3 接口

```
GET  /api/merged/state
POST /api/merged/fetch          {source: relay|group, count, pages}
GET  /api/merged/records        ?status=&source=
GET  /api/merged/records/:id
PATCH /api/merged/records/:id   {header_text,footer_text,links,target_type,target_id,nodes}
POST /api/merged/records/:id/review  {action: approve|reject}
POST /api/merged/records/:id/send
POST /api/merged/batch/send     {ids: []}
POST /api/merged/rescreen       重新跑筛选
GET/POST /api/merged/traffic
GET/POST /api/merged/traffic/target
GET/POST/DELETE /api/merged/targets
POST /api/napcat/start|stop|switch
```

### 8.4 注意

- 投递强制 packet；packet 不可用时拒绝发送，避免散消息进入目标会话。
- 采集号与发送号不同，页面会校验当前登录号；不匹配时提示切换。
- 频道卡片不能放进合并记录内部，仍是“记录末尾文案 + 紧跟卡片”。
