# 创建频道接入发布台（采集来源 + 多目标同时发）PRD

> 版本 v0.1 · 2026-12-29 · 状态：待确认
> 关联代码：`qq_feed/guild_create.py`、`qq_feed/web.py`、`qq_feed/publisher.py`、`qq_feed/planner.py`、`qq_feed/accounts.py`、`qq_feed/store.py`、`qq_feed/sources.py`、`qq_feed/static/app.js`
> 关联变更：`docs/claude-changelog.md` 11.10.57（创建 QQ 频道）

## 背景与问题

发布台已经可以通过 `POST /api/guild/create`（`qq_feed/guild_create.py`）用已登录账号创建 QQ 频道，但创建成功后：

- 频道只返回了 `guild_id / guild_number / share_url`，没有进入发布台任何模块；
- 「采集来源」里看不到它，不能自动/手动采集；
- 主频道一键排期、发布队列仍只面向 `config.yaml` 的单一 `target`（《Cosplay美少女鉴赏频道》），新频道无法复用发布能力；
- 需要人工改配置、手工加来源，才能让新频道参与日常运营。

需求：**创建成功后自动接入当前发布台，复用现有采集/排期/发布能力**；新频道和主频道同时发布；新频道不接频道扩展。

## 已确认的产品决策（2026-12-29 访谈）

1. **接入模块**：自动加入「采集来源（来源池）」+ 作为**附加发布目标**接入主频道发布队列；**不接入频道扩展**（不写 `expand_channels / expand_memberships`，不进扩展排期）。
2. **发布方式**：**一键排期自动铺到所有频道**——一条排期帖发布时，同时发到主频道 + 所有启用中的新建频道；不需要为每条频道单独建排期。
3. **发布账号**：所有启用发布账号轮流发（沿用现有 `planner` 选号/额度/间隔规则；一帖由一个账号负责发到它的全部目标频道）。
4. **多频道规则**：创建 N 个频道就全部作为附加目标，每条排期帖同时发主频道 + 这 N 个启用频道。
5. **存量排期**：只对创建/启用之后的新排期生效；已经排好期未发布的帖子不补发到新频道。
6. **额度口径**：**每频道计一次额度**——每发到 1 个频道算 1 次发布，账号每日额度与 90 分钟间隔按频道发布次数计，总发帖量不增加、单频道发帖变少。
7. **来源状态**：加入来源池 `enabled=true`，**不自动拉取**（采集仍由用户在页面「采集」或来源面板手动触发）。
8. **目标管理**：创建频道弹窗里列出已创建频道，提供启用/停用开关与打开链接。

## 目标 / 非目标

### 目标

- 创建频道成功后，同一个请求内完成：写入发布台附加目标（默认启用）+ 写入采集来源（默认启用，不自动拉取）；返回结果包含已接入提示。
- 一键排期（`/api/posts/plan`）产生的每条排期帖，记录排期时启用中的全部目标（主频道 + 已创建频道）；发布任务按目标依次发布，逐个记录成功/失败。
- 账号额度与间隔按「每频道发布一次」计：账号每日发帖额度与 90 分钟间隔覆盖所有频道；一键排期按当前启用目标数折算每日可排帖数，避免排超。
- 新建频道出现在创建频道弹窗的「已创建频道」列表，可停用/启用；停用后后续发布跳过该目标。
- 保留主频道现有发布/重试/违规/超时逻辑不回退；旧排期帖（无目标快照）仍按原逻辑只发主频道。
- 存量已发布/已排期数据不被改写。

### 非目标（本期不做）

- 不接入频道扩展（`/expand` 的发现/加入/排期/发布全部不涉及新频道）。
- 不做每个频道的独立排期表、不做每条帖子手动勾选目标频道。
- 不自动采集/拉取新频道帖子（只登记来源，`pull=false`）。
- 不自动修改 `config.yaml` 的主频道 `target`（主频道仍为配置里的《Cosplay美少女鉴赏频道》）。
- 不做多目标的频道侧删除/同步/违规巡检（帖子删除仍只删主频道 feed；新频道 feed 记录先落库，后续迭代再接）。
- 不修改创建频道弹窗的创建流程本身（沿用 `guild_create.py`）。

## 用户故事

1. 我在发布台「创建频道」弹窗用 217 账号创建了一个新频道「XX 频道」，创建成功后弹窗提示：频道号 `pdXXXX`、已加入采集来源、已加入发布目标（同时发）。
2. 我之后点「一键排期」，系统把已通过池里的帖子按账号额度铺进排期；到点发布时，一条帖子会依次发到主频道和我新建的频道。
3. 我在「采集来源」里能看到新频道，手动点采集就能拉它的帖子；它没有被自动拉取。
4. 我在创建频道弹窗下方看到已创建频道列表，可以临时把某个新频道停用；停用后下一次排期/发布只发主频道和其余启用频道，重新启用后恢复。
5. 某条帖子发主频道成功、发新频道失败时，详情能看到每个频道的结果；重试只补发失败的那个频道，不会重复发主频道。
6. 我不希望新频道出现在「频道扩展」里，扩展页面和扩展排期不受影响。

## 方案设计

### 1. 数据模型

**表 1：`publish_targets`（附加发布目标，新建于 `qq_feed/store.py`，自动迁移）**

| 字段 | 说明 |
|---|---|
| `id` | 自增主键 |
| `guild_number` | 频道号（明文 `pdXXXX`），UNIQUE |
| `guild_id` | 频道 ID |
| `name` | 频道名称 |
| `share_url` | `https://pd.qq.com/g/<guild_number>` |
| `owner_uin` | 创建该频道的账号 |
| `section` | 目标版块，默认空（沿用 `target.section` 语义） |
| `enabled` | 1=启用；0=停用（后续发布跳过） |
| `created_at` / `updated_at` | 时间 |

主频道不存本表，仍来自 `config.yaml` 的 `target`；统一 helper `enabled_targets(cfg, db)` 返回：
`[主频道 target(dict)] + [publish_targets where enabled=1]`，每项统一字段 `key/guild_number/guild_id/name/share_url/section/max_images_per_post/attach_video/is_main`。

**表 2：`post_target_results`（每条帖 × 每个频道的发布结果，新建）**

| 字段 | 说明 |
|---|---|
| `post_id` | 帖子 ID |
| `guild_number` | 目标频道号（主频道也用它的 `guild_number`） |
| `guild_id` / `name` | 目标快照 |
| `is_main` | 是否主频道 |
| `status` | `pending`（排期时登记）/ `publishing` / `published` / `failed` / `skipped`（目标停用或排期后移除） |
| `account_uin` | 实际发布账号 |
| `target_feed_id` / `target_poster_id` | 该频道的发布回执（主频道同时回写 `posts` 兼容旧字段） |
| `feed_create_time` / `feed_poster_id` / `feed_guild_id` / `feed_channel_id` | 该频道回执，供后续违规/删除复用 |
| `attempts` / `last_error` / `published_at` / `updated_at` | 重试与错误 |
| UNIQUE(`post_id`, `guild_number`) | | |

- **排期时写目标快照**：`planner.schedule_one / plan_fill` 落排期时按当前启用目标写入 `post_target_results(status='pending')`。因此创建频道/启用只影响之后新排的帖子，已排期帖子不受影响（满足「只对之后新排期生效」）。
- 旧数据兼容：历史 `scheduled/publishing/published` 帖没有 `post_target_results` 行，发布/重试时按「仅主频道」懒创建一行主频道记录，保持原行为。
- 目标停用：发布任务遇到 `enabled=0` 的附加目标时把对应 pending 行标记 `skipped` 并跳过；重新启用只影响之后新排期。

### 2. 创建频道成功后的自动接入（`guild_create.py` + `web.py`）

`POST /api/guild/create` 成功拿到 `guild_id / guild_number / name / share_url` 后，在同一请求内执行（失败不阻断创建，结果里用 warning 说明）：

1. **发布目标**：`upsert_target(db, {guild_number, guild_id, name, share_url, owner_uin=uin, section="", enabled=1})`，幂等（同频道号更新名称/启用）。
2. **采集来源**：调用 `sources.add_source(cfg, kind="qq", raw=guild_number, name=name, max_pages=5, resolve=False)`；若来源已存在则只补名称/启用。**不调用 `pull_sources`**（`pull=false`）。返回 source id。
3. **不接扩展**：不写 `expand_channels / expand_memberships`。
4. 返回结构新增：`target: {...}, source: {...}, warnings: []`。

弹窗成功提示：`创建成功：<名称>（频道号 pdXXXX）· 已加入采集来源 · 已加入发布目标（后续一键排期同时发）` 并附「打开频道」链接。

### 3. 发布执行：一帖多目标（`web.py::_do_publish` + `publisher.py`）

- `publisher.publish_post(ctx, cfg, post, dry_run=False, meta=None, target=None)`：新增可选 `target` 参数；内部 `tcfg = target or cfg["target"]`，其余逻辑（编辑器、上传、版块、回执、截图、校验）全部复用。
- `publish_post` 内 `verify_published` 等对 target 的引用改为 `tcfg`；主频道调用不传 `target`，行为不变。
- `_do_publish(pid)` 流程：
  1. 取/懒创建该帖的目标列表（`post_target_results`）。按 `guild_number` 顺序：主频道优先，其次创建时间。
  2. 选账号逻辑不变（`_ordered_cands` / 额度 / 间隔），**一个发布任务由一个账号负责该帖的全部目标**。
  3. 打开该账号浏览器上下文后，依次对每个未完成且启用的目标调用 `publish_post(..., target=tcfg)`：
     - 成功：写该目标行 `published` + feed 回执；主频道同时调用现有 `db.mark_published` 兼容旧字段/已发布列表。
     - 失败：写该目标行 `failed` + `last_error`；**继续发其余目标**（单频道失败不阻塞其他频道）。若判定违规文案：沿用现有行为整帖标违规并停止重试（未发目标记 `skipped`）。
     - 每两个目标之间短暂停顿（默认 5–15 秒随机，防接口频控），同帖目标不额外要求 90 分钟。
  4. 聚合结果：
     - 所有应发目标 `published` → 帖子 `status='published'`（`published_at` 取最后一个目标成功时间；`account_uin` 保持）。
     - 有目标失败且还可重试 → 帖子保持 `scheduled` + 设置下一个重试时间（沿用 `retry_delays_minutes [2,5,15]`），下次只重试 `failed` 目标，已成功目标跳过（不重复发）。
     - 超过重试次数 → 帖子 `status='failed'`，错误汇总各目标失败原因；已成功目标的结果保留。
  5. 演练（dryrun）只在主频道执行，避免重复耗时；不写目标结果。
- `verify_published`（点击后无回执时的频道侧核对）按当前目标 `share_url/guild_number` 调用；删除/同步/违规巡检本期仍只看主频道 `posts.target_feed_id`，新目标回执先落库待后续接入。

### 4. 账号额度与一键排期（`accounts.py` / `planner.py`）

按已确认的「**每频道计一次额度**」：

- 令 `N = 当前启用的发布目标总数`（主频道 1 + 启用中的新频道数，至少 1）。
- 账号每完成一个目标发布消耗 1 次额度；每日额度判定按「今日已成功的频道发布次数 + 已排期帖子数 × N」计算（新增 `Store.count_target_today` / 调整 `count_day` 口径；`accounts.rank/stats/next_available` 同步改用折算后单位）。
- 单号可用帖数 = `floor(配置 max_per_day / N)`；`split_quotas / day_quotas` 按折算后的单号上限与档位目标分配，保证账号总发布次数不超过 `max_per_day`。
- 90 分钟间隔：同账号两次**排期帖**发布之间至少 90 分钟（以上一条帖最后一个目标发布完成时间为准）；同帖多频道连续发布只保留 5–15 秒短间隔。
- 一键排期 `plan_fill` 仍从共享已通过池取帖、按库存重铺；每条新排期帖写入当前 `N` 个 `post_target_results` 快照。已有排期帖（快照已存在）不因新建频道而改变。
- 预算/库存展示：`inventory_summary` 的日目标/排期数量仍以帖子数展示，并补充提示「每帖发 N 个频道，账号额度已按频道次数折算」。

### 5. 接口与界面

| 接口 | 说明 |
|---|---|
| `POST /api/guild/create` | 成功后自动写 target + source；返回 `target / source / warnings` |
| `GET /api/guild/targets` | 已创建频道列表（名称/频道号/guild_id/enabled/owner_uin/share_url/created_at + status），供弹窗展示 |
| `POST /api/guild/targets/<guild_number>/enabled` | `{enabled: true/false}` 启用/停用附加目标；只影响后续排期与待发布任务（停用后待发行标记 skipped） |
| `GET /api/posts/<id>` / `GET /api/state`（可选字段） | 帖子详情返回 `targets: [{guild_number,name,is_main,status,error,published_at}]`；列表卡片可显示「目标 x/y」 |

界面（复用 `#guild-modal` 与现有 `.field/.form-row/.hint` 样式）：

- 创建成功提示 + 「已加入来源/发布目标」说明；
- 弹窗底部新增「已创建频道」列表：名称、频道号、`主频道` 不动，新频道带 启用/停用 按钮 + 打开链接；加载 `/api/guild/targets`；切换后刷新列表并 toast；
- 帖子详情显示每个目标的发布状态（主频道 / 新频道名 + ✓/失败原因），失败目标可点「重新发布」沿用现有单帖发布按钮重试未完成目标；
- 采集来源面板无需新 UI（新频道就是普通 QQ 来源）。

## 数据与接口变更

- **数据库**：新增表 `publish_targets`、`post_target_results`（`Store.ensure_schema` 自动 `CREATE TABLE IF NOT EXISTS`，不动旧表结构）。
- **config.yaml**：不改结构；`target` 继续作为主频道。无新增必填配置项。
- **sources.json**：创建成功向 `data/sources.json` 追加/更新一条 `kind=qq, value=<guild_number>, enabled=true` 来源。
- **expand 数据**：无变更（不写 `expand_channels / expand_memberships / expand_jobs`）。
- **（可选）`posts` 表**：不新增列；目标快照与结果全部在 `post_target_results`，通过 `post_id` 关联。

## 边界与异常

- 创建成功但来源/目标写库失败：频道已创建不可回滚，返回 `ok=true` + `warnings`，UI 明确提示哪一项没接入；可再次通过弹窗手动重新登记（接口幂等）。
- 同一频道号重复创建/已存在来源或目标：`INSERT OR IGNORE` + 更新名称/启用状态，不重复。
- 账号未登录/浏览器被占用/发布中：沿用现有报错与锁机制；不产生半截目标行（写入在发布开始前懒创建，失败可重试）。
- 部分目标成功、部分失败：重试只发失败目标；若用户把失败频道停用，则该待发行 `skipped`，其余已成功时帖子转为 `published`。
- 超时未发提醒：继续基于 `posts.scheduled_at` 判断；多目标未全部完成同样会进超时提醒，点击「一键放回已通过」可把帖子退回池（目标结果行一并清理/标记）。
- 现有扩展/合并/TG 流程完全不触碰新表与 `target` 流程。
- 新频道创建后未验证能否发帖（例：新频道有新手限制/版块必选）：发布时按现有 `no-permission`/版块失败逻辑记录到该目标行，不影响主频道或其它频道。

## 验收标准

- [ ] 创建频道成功后，`publish_targets` 出现该频道（enabled=1），`data/sources.json` 出现对应 QQ 来源且 enabled=true，未触发采集拉取。
- [ ] `/expand` 页面和 `expand_channels / expand_memberships` 无新增记录。
- [ ] 创建弹窗下方显示已创建频道，能停用/重新启用，调用开关接口后 `publish_targets.enabled` 变化。
- [ ] 新建频道后点「一键排期」：新排期帖的 `post_target_results` 快照包含主频道 + 新频道；此前已排期未发布帖的目标快照不变（只发主频道）。
- [ ] 发布一条排期帖：主频道和新频道都成功，帖子状态 `published`，`post_target_results` 两条均为 `published` 且各自有 feed 回执；目标间有 5–15s 间隔。
- [ ] 模拟第二个目标失败：第一个目标成功不重发，重试只发第二个目标；成功后帖子 `published`。
- [ ] 账号额度折算：2 个启用目标时，单号 `max_per_day=4` 当天最多排 2 条帖（共 4 次频道发布）；`accounts.rank` 不会排超。
- [ ] 停用的新频道不参与后续新排期与发布；已存在历史排期（无快照）仍按只发主频道逻辑工作。
- [ ] 旧功能回归：主频道单目标（无新建频道）时，排期/发布/重试/演练/已发布列表/超时提醒行为与改动前一致。 

## 测试计划

- **单测**：
  - `publish_targets` CRUD、`enabled_targets` 合并主频道+启用新频道、重复频道号幂等；
  - `post_target_results` 目标快照写入/停用 skip、部分成功重试只补失败目标、全部成功才 `published`；
  - 额度折算（`N=1,2,3` 时 `day_quotas`/`rank`/`next_available` 的帖数与频道次数）；
  - `publish_post` 的 `target` 覆盖（用 mock Page 校验访问 `share_url/section`）；
  - 创建成功接入：mock `guild_create` 响应后断言 target+source 写入、不拉取、不写 expand。
- **接口/E2E（Playwright）**：
  - 用真实创建测试频道（验证后删除）：创建成功返回 target/source，弹窗显示已创建频道和启停开关；
  - 模拟/真实发布到测试频道（可用专用测试目标）：检查主频道与新频道各有 feed 回执、重试不重复；
  - 回归：原主频道排期/发布/删除/违规巡检 smoke。
- **手动验收**：按验收清单逐条勾选；观察日志与 `post_target_results` 表。

## 分期

- **Phase 1（本期）**：`publish_targets` / `post_target_results` 表、创建成功自动接入来源+目标、弹窗已创建频道开关、多目标发布与失败重试、按频道计额度的一键排期、帖子详情目标状态。
- **Phase 2（后续）**：多目标的错误删除/同步/违规巡检（按 `post_target_results` 的 feed 回执逐频道处理）、按帖子选择目标频道、目标排序/分组、已创建频道的来源自动拉取选项。
