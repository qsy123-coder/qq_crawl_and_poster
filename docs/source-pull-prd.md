# QQ 频道发布台 · 拉取来源管理 PRD

> 版本 v0.1 · 2026-12-15 · 状态：待确认
> 关联代码：`qq_feed/web.py`、`qq_feed/config.py`、`qq_feed/cli.py`、`qq_feed/douyin.py`、`qq_feed/static/index.html`、`qq_feed/static/app.js`、`scripts/resolve_guilds.py`
> 关联记忆：`CLAUDE.md`

## 背景与问题

QQ 频道发布台（`http://127.0.0.1:8788`）的内容来源写死在 `config.yaml`：

- `source.guilds`：5 个 QQ 频道（美少女鉴赏家、Cosplay漫展二次元社区、Cosplay漫展二次元JK三坑、Cosplay二次元漫展穿搭社区、cosplay美女jk）；
- `douyin.users`：抖音作者（鹿鹿）。

当前只能改 yaml + 重启/重载后点顶栏「立即采集」拉全部来源：

1. 不能在看板上查看有哪些来源、是否启用、最近一次拉取成功与否；
2. 想临时加一个频道/抖音作者、停掉某个来源，必须手改 `config.yaml`（容易破坏注释/缩进，且要重启服务）；
3. 不能只拉某一个来源，也不能控制拉取页数；
4. 拉取结果与失败原因只在日志里，面板看不到。

目标：在发布台顶栏加「来源」弹窗，把现有 QQ 频道 + 抖音作者来源可视化管理，并支持按来源拉取、添加即拉、状态与日志回显；拉取到的帖子仍进入现有「待审核」流程。

## 已确认的产品决策（2026-12-15 访谈）

- **来源类型**：只有本项目现有的两类——QQ 频道（分享链接/频道号）和抖音作者主页；不新增其他平台采集器。
- **入口**：主页面顶栏新增「来源」按钮 → 弹窗。
- **存储**：`data/sources.json` 覆盖 config.yaml（类似 `data/proxies.json`）；首次启动自动把 config.yaml 里现有 5 个 QQ 频道 + 1 个抖音作者导入；**不改写 config.yaml**。
- **拉取时机**：添加来源保存成功后立即拉取一次（默认 5 页，可改 1~20 页）；之后可单行「拉取」或「拉取全部」；原有顶栏「立即采集」保留为拉取全部启用来源。
- **流程**：沿用现有流程——`source_key` 去重 → 下载图片/视频 → 写 `content_hash` → 入「待审核」→ 人工通过后自动排期/发布。
- **账号/通道**：沿用现有采集账号与通道——QQ 频道走现有 `FeedClient`（`2175075194` 的 pd.qq.com 登录态 cookie/session 自动刷新）；抖音走现有独立 profile 浏览器拦截 `aweme/post`。
- **弹窗功能**：启停开关、编辑、删除、每个来源拉取状态/日志、行内「拉取」、「拉取全部」。

## 目标 / 非目标

### 目标

- 顶栏新增「来源」弹窗，管理两类来源：列表、启停、编辑、删除、新增。
- `data/sources.json` 持久化；首启自动迁移现有 config 来源（5 频道 + 1 抖音作者），`config.yaml` 原样保留、可作兜底。
- 新增来源支持：
  - QQ 频道：粘贴分享链接（`https://pd.qq.com/s/xxx`）或频道号（`pd12123123` / `Cosplay001` / `96d8ukx246` 等）；短链自动解析出频道号与标题；
  - 抖音作者：粘贴作者主页链接（`https://www.douyin.com/user/<sec_uid>`），自动解析 `sec_uid`。
- 拉取：
  - 添加即拉（默认 5 页，可填 1~20 页）；
  - 行内「拉取」只拉该来源，可改页数；
  - 「拉取全部」拉所有启用来源，沿用一个页数设置；
  - 同一时间只跑一个采集任务（复用 `crawl_running` 锁），冲突返回明确提示。
- 状态/日志：每个来源记录最近拉取时间、页数、新增数、跳过数、耗时、错误信息；弹窗内展示最近拉取日志摘要（每个来源最近 5~10 行或最后一次结果）。
- 所有入口（原有「立即采集」、新的弹窗拉取、CLI `crawl`）都读 `data/sources.json`，行为一致。

### 非目标（本期明确不做）

- 不新增 B 站/小红书/微博/QQ 群聊天记录等来源类型。
- 不改变采集解析、筛选、去重、媒体下载逻辑（`cli.crawl_once`、`douyin.crawl`、`api.FeedClient`）。
- 不做自动审核/自动通过/直接排期（拉取结果仍进待审核）。
- 不做来源级定时采集（仍用现有 `crawl.interval_minutes` 只对 `run` 常驻生效；Web 端手动触发）。
- 不做多账号分组/每来源独立采集账号；沿用现有采集账号。
- 不删除来源对应的历史帖子（删除来源只停用/移除来源配置，已抓帖子保留在内容库）。

## 用户故事

1. 作为站长，我点顶栏「来源」，能看到现在所有 QQ 频道和抖音作者来源、启用状态和最近一次拉取结果。
2. 我粘贴一个新的 QQ 频道分享链接，填个名字、页数 5，点「添加并拉取」，它会自动解析频道号并立刻拉取最新内容，新帖出现在「待审核」。
3. 某个来源暂时不想拉，我关掉它的启停开关；之后「立即采集」/「拉取全部」会跳过它。
4. 我只想补拉某个抖音作者，点该行「拉取」并选 10 页，其他来源不受影响。
5. 某个来源拉取失败（链接解析失败/接口报错/浏览器登录失效），弹窗里显示失败原因，其他来源的拉取不中断。
6. 我删除一个不再跟踪的来源，已抓到的帖子仍在内容库/来源筛选历史里，不影响已有排期和已发布帖子。

## 方案设计

### 1. 数据存储：`data/sources.json`

结构：

```json
{
  "version": 1,
  "updated_at": "2026-12-15 16:00:00",
  "sources": [
    {
      "id": "qq_pd12123123",
      "kind": "qq",
      "name": "美少女鉴赏家",
      "value": "pd12123123",
      "url": "https://pd.qq.com/s/61lje2d89n",
      "enabled": true,
      "max_pages": 5,
      "created_at": "2026-12-15 16:00:00"
    },
    {
      "id": "dy_MS4wLjABAAAA...",
      "kind": "douyin",
      "name": "鹿鹿",
      "value": "douyin:MS4wLjABAAAA...",
      "url": "https://www.douyin.com/user/MS4w...",
      "enabled": true,
      "max_pages": 5,
      "created_at": "..."
    }
  ]
}
```

- `id`：QQ 用 `qq_<guild_number>`；抖音用 `dy_<sec_uid>`（同一来源天然去重）。
- `value`：QQ = `guild_number`（与 `posts.source_guild`、来源筛选一致）；抖音 = `douyin:<sec_uid>`（与现有 `douyin_sources()` 输出一致）。
- **首次加载迁移**：文件不存在时，从 `cfg["source"]["guilds"]`（含旧单源字段兜底）与 `cfg["douyin"]["users"]` 生成初始列表并写盘；之后以 `sources.json` 为准。
- **回退**：若 `sources.json` 不存在且写盘失败，沿用旧 `config.yaml` 读取逻辑，保证向后兼容。
- **取舍：不改写 config.yaml**。YAML 带注释/顺序，程序回写容易破坏；独立 JSON 与 `data/proxies.json` 方案一致，也方便回滚（删掉 sources.json 即回到 config 配置）。

### 2. 配置读取改造（`qq_feed/sources.py` + `config.py`）

- 新建 `qq_feed/sources.py`：
  - `ensure(cfg)`：不存在则从 config 导入并落盘；
  - `list_all(cfg)` / `list_enabled(cfg)`；
  - `add(cfg, kind, input, name, max_pages)` / `update(cfg, id, ...)` / `delete(cfg, id)` / `set_enabled(cfg, id, bool)`；
  - `normalize_qq(input)` / `normalize_douyin(input)`（见下）。
- `config.sources(cfg)`：若 `sources.json` 存在，返回其中 `kind=qq` 且 `enabled=true` 的项（字段与旧结构兼容：`name/guild_number/share_url/max_pages/enabled`）；否则回退旧 yaml 逻辑。
- `config.douyin_sources(cfg, include_disabled=False)`：同理，从 sources.json 的 `kind=douyin` 项生成旧结构（`name/sec_uid/value/url/enabled`）。
- `cli.crawl_once`、`douyin.crawl`、`web.source_pool` 不需改调用方式，自动读到新来源。
- 来源筛选下拉（侧边「全部来源」）在保存/删除来源后随 `loadState()` 刷新，新来源出现在下拉里。

### 3. 来源规范化/解析

**QQ 频道**
- 输入为裸频道号（`^[A-Za-z0-9_-]{3,40}$` 且不是 URL）→ 直接 `value=guild_number`；
- 输入 `https://pd.qq.com/g/<guild_number>` → 直接提取 `guild_number`；
- 输入 `https://pd.qq.com/s/<短链>` 或其他分享链接 → 用 Playwright 打开页面解析 `guild_number` 与页面标题（复用 `scripts/resolve_guilds.py` 的匹配规则，使用现有 `browser.launch` 的采集账号/离线 profile 或 headless Chrome；解析超时 20s）；
  - 解析失败返回错误：提示手动填频道号（弹窗里分两个输入或提示）；
- `share_url`：用户粘贴的原始链接；若只填频道号，默认 `https://pd.qq.com/g/<guild_number>` 作为 referer。
- `name`：用户可填；留空用解析出的标题（截断 30 字）或 `guild_number`。

**抖音作者**
- 输入须包含 `/user/<sec_uid>` 或直接给 `sec_uid`；解析复用 `douyin.sec_uid_of`；
- `value = douyin:<sec_uid>`，`url = https://www.douyin.com/user/<sec_uid>`（保留用户原始 URL 的查询参数可选）；
- `name`：用户可填；留空用 `sec_uid` 前 12 位（或后续从首次抓取补全作者名，本期先不强制）。

- 重复判断：同 `kind + value` 已存在 → 409 提示「来源已存在」，不重复添加。

### 4. 拉取任务与状态

- 新增 App 方法 `pull_sources(source_ids=None, pages=None)`：
  - 若 `self.crawl_running` 为真 → 返回 `{"ok": False, "error": "已有采集任务在进行中"}`（API 返回 409）；
  - `source_ids=None` 表示全部启用来源；`pages` 缺省用各来源 `max_pages`（默认 5），限制 1~20；
  - 后台线程按来源逐个执行：
    - QQ：`crawl_once(cfg, db, pages, stop_on_known=False, only=[guild_number])`；
    - 抖音：`crawl_once(..., only=[sec_uid])` 或直接调用 `douyin.crawl`；
    - 每个来源独立 try/except，单个失败不影响其他来源；
  - 每次结束更新 settings `source_status`（JSON）对应 `source_id`：
    ```json
    {"last_at": "2026-12-15 16:20:00", "ok": true, "pages": 5, "new": 12, "seen": 30,
     "old": 0, "duration_s": 8.5, "error": "", "log_tail": ["..."]}
    ```
  - 采集日志摘要来自最后一次统计与异常信息，保留最近 ~10 行。
  - 完成后 `self.last_log = "来源拉取完成：新增 N 条，跳过 M 条"`，刷新状态。
- 原有 `/api/crawl`（顶栏「立即采集」）改为调用同一 `pull_sources(None, None)`，保持行为兼容。
- 添加来源：`POST /api/sources` 成功后，如果 `pull` 不为 false，立即后台拉取该来源（默认 `max_pages` 5 页或表单填的页数），响应返回 `source` 与 `pull_started: true`。

### 5. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/sources` | 全部来源（含停用）+ 每个来源状态 `status` + `crawl_running` |
| POST | `/api/sources` | 新增来源 `{kind, value|url, name?, max_pages?, pages?, pull?: true}`；解析→落盘→默认立即拉取 |
| PATCH | `/api/sources/<id>` | 编辑 `name/url/value/enabled/max_pages`；修改 QQ 链接/频道号时重新规范化；同 value 冲突报错 |
| DELETE | `/api/sources/<id>` | 删除来源（不删历史帖子） |
| POST | `/api/sources/<id>/pull` | 拉取单个来源 `{pages?}`；正在采集时 409 |
| POST | `/api/sources/pull_all` | 拉取全部启用来源 `{pages?}`；正在采集时 409 |

- 所有写操作后返回更新后的来源列表或该来源对象；状态查询不触发采集。
- `source_status` 读写加锁（或沿用 sqlite settings 单条更新），避免并发覆盖。

### 6. 前端（顶栏「来源」弹窗）

- 顶栏按钮：`账号` 旁新增 `来源` → 打开 `#sources-modal`（沿用现有 modal 样式）。
- 弹窗结构：
  - 顶部添加区：类型下拉（QQ频道 / 抖音作者）、链接或频道号输入、名称（可选）、页数（默认 5，1~20）、`添加并拉取` 按钮；
  - 工具栏：`拉取全部`（使用全局页数输入）、采集状态提示（进行中/上次完成时间）；
  - 列表每行：
    - 类型徽标（QQ频道/抖音）+ 名称 + `value`/链接；
    - 启停开关（启用/停用，立即 PATCH）；
    - 最近状态：`上次 16:20 · 5页 · 新增12 · 跳过30` 或 `失败：原因`；
    - 操作：`拉取`（带页数确认或使用全局页数）、`编辑`（名称/链接/页数）、`删除`（confirm，提示不影响已抓帖子）；
    - 可展开「日志」查看最近 5~10 行摘要（失败原因优先显示）。
  - 弹窗打开时每 2 秒轮询 `/api/sources`；拉取进行中按钮置灰并显示进度提示。
- 错误提示：链接解析失败、来源已存在、空白输入、页数越界、已有采集任务进行中等，均用现有 `toast`。
- 无来源空态：提示「还没有来源，粘贴频道分享链接或抖音主页添加」。

### 7. 与现有功能的关系

- `source_pool()` / 侧边来源筛选：从 `config.sources/douyin_sources` 读取（现在来自 `sources.json`），已删除来源但库里有历史帖时仍按历史 `source_guild` 显示来源值（现有逻辑保留）。
- 「待审核 → 通过 → 排期 → 发布」流程、去重（`source_key`）、媒体下载不变。
- 抖音采集仍要求 `douyin.profile` 已登录；登录失效时该来源状态显示失败原因，QQ 频道失败不影响抖音。

## 数据与接口变更

- 新文件：`data/sources.json`（首次运行自动生成）；`qq_feed/sources.py`。
- settings：`source_status`（JSON，按 source id 记录最近拉取状态与日志）。
- `config.yaml` 的 `source` / `douyin` 配置保留，仅作为首次 seed 与 `sources.json` 缺失时的兜底；不自动回写。
- 接口：见上表（新增 `/api/sources*`）；`/api/crawl` 行为改为统一走 `pull_sources`。
- 无数据库 schema 变更；不修改历史帖子/来源字段。

## 边界与异常

- **空态**：`data/sources.json` 缺失且 config 里也没有来源 → 来源列表为空，弹窗显示空态。
- **添加解析失败**：
  - QQ 短链解析超时/反爬挑战/匹配不到频道号 → 不保存，提示「解析失败，请直接填写频道号」；
  - 抖音链接不含 `/user/<sec_uid>` → 不保存，提示格式。
- **重复来源**：同 kind+value 返回已存在，不重复添加。
- **已有采集任务**：返回 409，不打断进行中的任务。
- **单个来源失败**：记录该来源 `error` 与日志；继续下一个来源；全部结束后汇总。
- **停用来源**：仍可在弹窗里看到；「拉取全部」与「立即采集」跳过；行内「拉取」允许强制拉取（或提示先启用——本期允许手动拉取以便验证）。
- **删除来源**：从 `sources.json` 移除；已抓帖子、已排期/已发布记录保留；侧边历史来源仍可见。
- **登录失效**：QQ 频道 cookie 失效 → 该来源报错并提示重新登录/扫码；抖音 profile 失效 → 该来源失败，已在 `login` 面板暴露。
- **拉取页数**：限制 1~20；默认取来源 `max_pages`（默认 5）；「全量历史」不在本期。
- **config.yaml 只读**：任何操作都不修改 config.yaml。

## 验收标准（可逐条勾选）

- [ ] 首次打开/调用接口后自动生成 `data/sources.json`，包含现有 5 个 QQ 频道 + 1 个抖音作者，字段与 config 一致；`config.yaml` 内容未变。
- [ ] 顶栏出现「来源」按钮，点击打开弹窗，能看到全部来源、类型徽标、启停状态、最近拉取结果。
- [ ] 添加一个合法的 QQ 频道（分享链接或频道号）→ 能解析出频道号并保存，立即开始拉取（默认 5 页），新帖进入「待审核」；来源出现在侧边来源筛选里。
- [ ] 添加一个抖音作者主页 → 保存 `douyin:<sec_uid>` 并立即拉取；链接格式错误时给出明确错误且不保存。
- [ ] 重复添加同一来源被拒绝；名称重复但 value 不同不视为重复。
- [ ] 关闭某来源启停开关后，「拉取全部」/「立即采集」不再拉它，弹窗仍显示它（停用态）。
- [ ] 行内「拉取」只拉该来源，可填 1~20 页，其他来源不受影响；拉取进行中再次点击返回 409 提示。
- [ ] 「拉取全部」按顺序拉全部启用来源；单个来源失败（如链接/接口报错）不中断其他来源，失败原因写入该来源状态。
- [ ] 每个来源显示最近拉取时间、页数、新增/跳过数、错误（有则显示）和最近日志摘要。
- [ ] 编辑名称/链接/页数保存后生效；删除来源后该来源不再出现在启用列表，历史帖子仍在内容库可见。
- [ ] 原有「立即采集」按钮仍可用，等价于拉取全部启用来源。
- [ ] 单元测试覆盖：seed/CRUD/启停/重复/规范化、`config.sources/douyin_sources` 读取 sources.json、`pull_sources` 单源失败隔离与状态记录、404/409/参数校验。

## 测试计划

### 单测（unittest，临时目录 + 临时 SQLite）
- `sources.py`：首次 seed（来自 config 5 频道 + 1 抖音）、再次 load 不重复 seed、add/update/delete/set_enabled、重复 value 报错、`max_pages` 边界 1~20、QQ 频道号/`/g/` URL 直解析、抖音 URL → sec_uid、非法输入报错。
- `config.sources/douyin_sources`：sources.json 存在时返回其内容（含 disabled 过滤）；删除 sources.json 后回退 config.yaml。
- `pull_sources`：mock `crawl_once`/`douyin.crawl`——验证按来源逐个执行、页数传递、单源异常不中断、`source_status` 写入 new/seen/error/last_at、并发锁返回 409；未启用来源被 pull_all 跳过。
- API 路由：GET/POST/PATCH/DELETE `/api/sources`、`/pull`、`/pull_all` 的状态码与 JSON（用临时 DB/配置）。

### 组件/E2E（Playwright，本地服务）
- 打开首页 → 点「来源」→ 弹窗渲染现有 6 个来源；截图验收视觉。
- 添加一个已存在频道报错；添加来源后按钮禁用/状态刷新；关闭启停 → 状态变化；删除确认 → 列表更新。
- 真实拉取冒烟（可选、限 1 页）：拉一个 QQ 来源 1 页，确认 `/api/posts?status=pending` 新增、来源筛选新增该来源；抖音来源 1 页检查（若 profile 登录有效）。

### 回归
- 现有「立即采集」、`cli crawl`、来源筛选、待审核/排期/发布流程不受影响；`cn` 单元测试全部通过。

## 分期

1. **P1**：`sources.py` + `data/sources.json` seed/CRUD + config 读取改造 + `/api/sources*` + `pull_sources`（单源/全部、添加即拉、状态日志）+ 顶栏「来源」弹窗 + 单测。
2. **P2**（后续）：每来源独立定时采集、作者名自动补全（抖音/QQ 频道头像/名称）、每来源自定义采集账号/代理、失败重试队列。

## 风险与回滚

- 风险：短链解析依赖 Playwright 打开 pd.qq.com，可能遇反爬挑战或较慢；解析失败时提供手动填频道号兜底，不阻塞已有来源。
- 拉取仍受现有接口/账号风控约束：保留逐页随机延时、页数上限 20、单任务串行；不改变现有采集限速。
- 回滚：
  - 功能回滚：关闭/回退前端「来源」按钮与 `/api/sources*` 路由即可；`config.sources()` 在 `sources.json` 删除后自动回退到 `config.yaml`；
  - 数据回滚：删除 `data/sources.json`、清空 settings `source_status`；已抓帖子/排期/发布记录不受影响（不回删历史）。
- 不可逆操作：删除来源会移除来源配置（不删帖子）；无其他破坏性操作。
