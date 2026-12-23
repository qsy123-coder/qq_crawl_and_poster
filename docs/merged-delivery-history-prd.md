# 合并记录投递历史 + 防重复排期 PRD

> 版本 v0.1 · 2026-12-18 · 状态：待确认
> 关联代码：`qq_feed/merged_store.py`、`qq_feed/merged_web.py`、`qq_feed/merged_sched.py`、`qq_feed/static/merged.js`、`qq_feed/static/traffic.js`、`qq_feed/static/traffic.html`
> 关联记忆：`CLAUDE.md`（11.9）

## 背景与问题

当前合并记录投递只有 `merged_records` 单行上的最近一次投递信息（`target_type/target_id/sent_at/sent_msg_id/sent_by/account_uin`），且发送成功后记录直接变成 `status='sent'` 移出排期队列：

1. **同一记录发到多个群时没有历史**：再投递会覆盖上一次的 `target_id/sent_at`，无法知道这条记录发过哪些群、每个群发过几次、什么时候发的。
2. **同群会被重复投递**：排期只按 `merged_sched_cursor_<uin>` 群轮换 + 队列最早的 `approved` 记录；同一条记录可能轮回到刚发过的群，也看不到「这个群已经发过这条记录」。
3. **记录只用一次**：记录发送后变成 `sent` 离开队列，新记录发完后队列就空转；实际上用户希望同一批内容可以轮换到更多群，但优先发从没发过的记录、并尽量避开该记录已经发过的群。

## 已确认的产品决策（2026-12-18 访谈）

1. **记录复用**：一条合并记录成功发到一个群后，**仍留在可投递池（`approved`）**，继续参与排期，优先发到它没发过的群；从没发过任何群的记录优先级最高。
2. **发完所有群的兜底**：如果某条记录已经发过当前全部可用群，自动排期**不跳过、不停摆**，改为选择「该记录最久没发过的群」轮换。
3. **历史回填**：现有 `merged_records` 中 `status='sent'` 的记录，把 `target_id/sent_at/sent_by/sent_msg_id/account_uin` 回填到新的投递历史表，并把这些记录放回可投递池（因为它们已有历史，优先级低于从未发过的记录）。回填只执行一次、可重入。
4. **展示与手动重复**：
   - 记录详情显示「已发过的群 + 次数 + 最近时间」；
   - 群列表/排期/投递目标显示该群已经收过多少条记录（哪个群发过哪些记录）；
   - 手动投递到该记录已经发过的群时**弹确认框**，说明已发过几次，确认后仍允许发送并追加一条历史；
   - 自动排期尽量避开已发过的群（见下方算法）。

## 目标 / 非目标

### 目标

- 新增 append-only 投递历史表 `merged_deliveries`：每次成功投递（自动排期 / 手动投递 / 再投递）都写一行，包含记录、目标（群/自己）、账号、消息 ID、时间、来源。
- 记录不再因发送而离开队列：成功后保持 `status='approved'`，`merged_records` 上保留最近一次投递字段用于兼容显示。
- 排期选记录顺序：**该记录已投递群数升序（0 优先）→ 从未投递优先 → 最近投递时间升序 → id 升序**。
- 排期选群顺序：对选中记录，从当前游标开始按循环顺序找**该记录没发过的群**；若全部群都发过，选**该记录最久没发过的群**（按该记录在该群的最近投递时间升序，平手按游标顺序）。
- 回填现有 `sent` 历史并保证幂等。
- 界面与 API 展示投递历史；手动重复投递同群有确认提示。
- 旧数据兼容：列表 tabs、统计、摘要、`/api/merged/state`、`/api/merged/records` 字段不破坏。

### 非目标（本期不做）

- 不改合并记录采集、筛选、媒体下载、引流预设逻辑。
- 不改频道发帖（`/` 首页）的任何逻辑。
- 不做「每条记录最多发 N 个群」的硬上限（无上限，靠优先级和兜底轮换）。
- 不做自动删除/撤回群里的旧消息。
- 不做跨账号去重维度：同一群即视为同一个目标，不区分是 337 还是 142 发的。
- 不记录失败的投递尝试（仍只写 `merged_records.error` / 排期错误；历史表只记成功的投递）。

## 用户故事

1. 作为站长，我打开合并记录 #N 的详情，能看到「已发过的群」：每个群发过几次、最近一次时间、由哪个账号投递。
2. 我打开排期面板/投递目标列表，能看到某个群已经收过多少条合并记录。
3. 我有一条从没发过的记录和一条发过 3 个群的记录，自动排期优先选前者；同一条记录优先发到我还没发过的群。
4. 一条记录已经把全部 11 个群都发过一遍，自动排期继续选它最久没发过的群轮换，不会空转。
5. 我手动选择目标群投递，如果这条记录已经在该群发过，会弹确认框提示「已发过 N 次，最近时间」，我确认后仍可再发，并在历史里多记一条。
6. 系统升级后，之前 `status='sent'` 的记录不会被当成「没发过」优先重发，也不会在同群被当作首次发送。

## 方案设计

### 1. 数据模型

#### 新表 `merged_deliveries`（在 `merged_store.SCHEMA` + `ensure_schema` 建表）

```sql
CREATE TABLE IF NOT EXISTS merged_deliveries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  record_id INTEGER NOT NULL,
  target_type TEXT NOT NULL DEFAULT 'group',  -- group | self
  target_id TEXT NOT NULL,                    -- 群号；self 存 self_to/uin
  account_uin TEXT,                           -- 实际投递账号
  sent_by TEXT,                               -- 兼容字段，同 account_uin
  msg_id TEXT,                                -- 发送成功返回的消息 ID
  sent_at TEXT NOT NULL,                      -- YYYY-MM-DD HH:MM:SS
  source TEXT DEFAULT 'auto'                  -- auto | manual | resend | backfill
);
CREATE INDEX IF NOT EXISTS idx_mdel_record ON merged_deliveries(record_id, target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_mdel_target ON merged_deliveries(target_type, target_id, record_id);
CREATE INDEX IF NOT EXISTS idx_mdel_time ON merged_deliveries(record_id, sent_at);
```

- **append-only**：每成功发送一次插入一行；同一 `(record_id, target_type, target_id)` 允许多行（手动确认重复 / 全群发完后的轮换）。
- 只有 `target_type='group'` 的投递计入「该记录发过的群数」和群去重判断；`self`（测试发给自己）也记录，但不参与群优先级计算。
- 去重键 `(record_id, target_type='group', target_id)`；不同账号发同一个群仍算同一个群。

#### 回填（`ensure_schema` 内幂等执行）

1. 若 `settings` 无 `merged_deliveries_backfill_v1`：
   - 遍历 `merged_records` 中 `status='sent'` 或（`target_id` 非空且 `sent_at` 非空）的行；
   - `target_type` 缺省 `group`，`target_id` 为空跳过；`sent_at` 缺省 `fetched_at`/当前时间；
   - 插入 `merged_deliveries(..., source='backfill')`；`account_uin = COALESCE(sent_by, account_uin)`；
   - 把这些行的 `status` 从 `sent` 改为 `approved`（重新进入可投递池，但已有历史，自然排在「从没发过」之后）；
   - 写 `settings.merged_deliveries_backfill_v1=1`。
2. 幂等保证：标记位 + 插入前检查是否已存在相同 `(record_id,target_type,target_id,sent_at,msg_id)` 的行。

### 2. 投递写入改造（`merged_web._send_one`）

- 发送成功的两个分支（普通/两段式 packet 原生转发）在 `ms.update_record(... status="sent" ...)` 处改为：
  - `status` 保持/恢复 `'approved'`（不再标 `sent`）；
  - 仍更新 `sent_at`、`sent_msg_id`、`target_type`、`target_id`、`sent_by`、`account_uin` 作为「最近一次投递」兼容字段；
  - 插入一条 `merged_deliveries`：
    - `source`：body 带 `resend` → `'resend'`；调度器自动调用标记 `_from_sched`/`source='auto'`；其余手动 → `'manual'`；
    - `target_type/target_id` 使用实际投递目标（`self` 时 `target_id` 为实际对方账号）；
    - `account_uin` = `send_uin`；`msg_id` = 返回的 `msg_id`；`sent_at` = 当前时间。
- 发送失败：不写历史，维持现有 `status='failed'`/重试逻辑（调度器失败后会把 failed 改回 approved 重试）。
- 纯视频/无有效图片自动 rejected 逻辑不变。

### 3. 排期选记录与选群（`merged_sched._tick_one`）

#### 选记录 SQL（按账号队列）

```sql
SELECT r.id
FROM merged_records r
WHERE r.status='approved'
  AND (r.account_uin=? OR r.account_uin IS NULL OR r.account_uin='')
ORDER BY
  (SELECT COUNT(DISTINCT d.target_id)
     FROM merged_deliveries d
    WHERE d.record_id=r.id AND d.target_type='group') ASC,   -- 没发过的群少 → 优先，0 最高
  COALESCE((SELECT MAX(d2.sent_at) FROM merged_deliveries d2
             WHERE d2.record_id=r.id AND d2.target_type='group'), '') ASC, -- 从未发过(空串)最优先；其余最久没发优先
  r.id ASC
LIMIT 1
```

- 保持账号归属过滤与现有 `account_uin` 自动分配一致；多账号独立排队。
- 纯视频/无有效图片记录仍会被跳过并 rejected，继续取下一条（现有 30 次循环保留）。

#### 选群（对选中的记录）

- 可用群 = 现有 `allowed_groups(app, uin)`（未禁用、按人数降序）。
- 现有游标 `cursor = merged_sched_cursor_<uin>`。
- 生成按游标起点旋转的群顺序：`[groups[(cursor+i) % n] for i in range(n)]`。
- 1) 先找第一个 `(record_id, 'group', gid)` 没有投递记录的群 → 选它。
- 2) 若全部都有：对每个群取 `MAX(sent_at)`（该记录在该群最近一次投递时间），选 `MAX(sent_at)` 最小的群（即该记录最久没发过的群）；平手按旋转顺序靠前者。
- 成功后 `merged_sched_cursor_<uin> = (cursor + 1) % n`（沿用现有每次 +1 的行为；若选中群不在游标后第 1 个也不跳游标，保证整体轮换）。
- 测试发给自己（`self` 模式）：仍投给自己，写 `target_type='self'` 历史，不参与群选择。

### 4. 手动投递与重复确认

- `GET /api/merged/records/<id>` 返回新增字段：
  - `delivery_count`：该记录成功投递总次数（含 self）；
  - `delivery_group_count`：去重群数；
  - `deliveries`：按 `sent_at DESC, id DESC` 的投递历史数组：
    `{id, target_type, target_id, target_name, group_id, group_member_count, account_uin, sent_at, msg_id, source}`。
- 前端 `/merged` 详情面板：
  - 在投递目标上方新增「已发过的群」区块：每行显示群头像/名称/群号/人数 + `×N 次` + 最近时间 + 账号；没有历史显示「还没发过任何群」。
  - 点击「投递/再投递」时：若当前选择的目标群在 `deliveries` 中出现过（`target_type`+`target_id` 匹配），`confirm` 提示：
    `这条记录已经在「群名」发过 N 次（最近 2026-12-18 18:46），仍要再发吗？`
    确认后带原参数发送；取消则不发。
- 手动投递成功后历史表追加 `source='manual'/'resend'` 一行；记录仍为 `approved`。

### 5. 列表、统计与群历史展示

- 列表查询 `GET /api/merged/records`：
  - `status='approved'`：返回 `status='approved'` 的记录（可复用池，含已发过的）；
  - `status='sent'`：改为**虚拟筛选**——返回「在 `merged_deliveries` 有至少一条 group 投递」的记录（按最近投递时间倒序），用于「已投递」tab 查看发过哪些群；这些记录在「已通过」里仍存在，用于继续排期；
  - 记录 JSON 增加 `delivery_count`、`delivery_group_count`、`last_delivery_at`、`last_target_id`、`last_target_name`。
- 各 tab 计数 `ms.counts`：`approved` 仍是池子数量，`sent` 改为有投递历史的记录数；`pending/rejected/failed` 不变。
- 群维度展示：
  - `/api/merged/state` 的 `groups`（排期轮换群列表）与 `/api/merged/targets` 的每个目标增加 `delivered_records`（该群收到过的去重记录数）和 `last_delivered_at`；
  - `/merged` 排期群列表每行显示 `已收 N 条`；`/traffic` 投递目标列表显示 `已收 N 条记录 · 最近时间`；
  - 记录详情里展示该记录发过的群（见第 4 节）。
- 记录卡片：`已发 N 群` 小标签（`delivery_group_count>0` 时显示）。
- 排期面板「最近已发」和 `next_record` 逻辑沿用现有 snapshot；`merged_records.sent_at` 仍更新为最近一次投递时间，保证 `sent_by`/`sent_by` 今日计数兼容：
  - **今日条数** `_today_count(db, uin)` 改为统计 `merged_deliveries` 当日 `target_type='group'` 且 `account_uin=uin` 的行数（避免记录状态不再变 sent 后今日计数失真）；`/api/accounts/overview` 的 `sent_today` 同步按历史表统计，`sent` 总数按历史表去重记录数或投递次数（取投递次数）。

### 6. API 变更汇总

| 接口 | 变更 |
|---|---|
| `GET /api/merged/records/<id>` | 增加 `deliveries`、`delivery_count`、`delivery_group_count` |
| `GET /api/merged/records?status=sent` | 改为按投递历史虚拟筛选；`approved` 返回可投递池 |
| `GET /api/merged/state` | `groups[].delivered_records`、`groups[].last_delivered_at` |
| `GET /api/merged/targets` | 每个目标增加 `delivered_records`、`last_delivered_at` |
| `POST /api/merged/records/<id>/send` | 成功后保持 `status='approved'` 并写 `merged_deliveries`；响应不变（`ok/msg_id`） |
| `GET /api/merged/schedule` | 不变（`recent` 继续取最近投递；数据源可继续读 `merged_records` 最近字段） |

## 边界与异常

1. **空历史**：新记录没有任何 `merged_deliveries` → 排期优先级最高；详情显示「还没发过任何群」。
2. **目标群被禁用/删除**：历史保留用于展示和去重；自动排期只在 `allowed_groups` 中选，不会选到禁用群。
3. **某记录所有群都发过**：按该记录在每个群的最久未发时间轮换（不会跳过、不会空转）。
4. **手动重复**：确认框仅提示，不阻止；`source` 记为 `manual` 或 `resend`，历史新增一行。
5. **失败重试**：失败不写历史；恢复 `approved` 后按现有重试节奏继续；成功后才写一行。
6. **回填异常**：缺 `target_id`/`sent_at` 的历史行跳过并记录日志；回填中断后重跑靠标记位 + 去重检查保持幂等。
7. **self 测试**：写历史（`target_type='self'`），计入 `delivery_count`，但不计入 `delivery_group_count`/群去重/今日群投递配额（今日配额只算 group 投递，保持测试不占群发额度）。
8. **多账号同群**：群去重键不含账号；`(record, group)` 只按群判断。
9. **性能**：投递历史量级小（每天 ≤12 条 × 账号），查询走 `record_id/target_id` 索引；列表查询用聚合子查询/LEFT JOIN，不加额外缓存。

## 回滚

- 只新增表 `merged_deliveries` 和回填标记 `settings.merged_deliveries_backfill_v1`，不改旧表结构。
- 回滚代码后：`merged_records` 中已发送记录在新代码里可能停留在 `approved` 而非 `sent`；回滚脚本可把有历史且最近投递时间非空的记录改回 `sent`（PRD 实现时提供说明，不自动删除历史表）。
- 备份：修改前 `cp qq_feed/merged_store.py …bak_delivery` 等。

## 验收标准

- [ ] `merged_deliveries` 表创建成功；回填后原有 `status='sent'` 记录都至少有一条 `source='backfill'` 的历史，且状态变为 `approved`；重复启动不重复回填。
- [ ] 自动排期选记录：从未投递的记录优先于已投递记录；都已投递时，投递群数少的优先。
- [ ] 自动排期选群：同一记录优先选它没发过的群（在游标轮换顺序内）；所有群都发过时选它最久没发过的群。
- [ ] 一次成功投递产生一条历史；连续两次成功投递（不同群/同群）产生两条历史，记录状态保持 `approved`。
- [ ] 手动投递已发过的群会弹确认框（含次数+最近时间），确认后成功并追加历史，取消则不发送。
- [ ] 记录详情显示已发过的群列表（群名/群号/人数/次数/最近时间/账号）。
- [ ] `/merged` 排期群列表与 `/traffic` 目标列表显示群已收记录数和最近时间。
- [ ] `status=sent` 列表返回有投递历史的记录；`status=approved` 仍含可继续投递记录；今日计数按历史表正确。
- [ ] 纯视频记录自动 rejected、失败重试、self 测试目标、禁用群等边界行为不回归。
- [ ] 全套单测通过，新增单测覆盖：回填幂等、选记录排序、选群优先未发/全发后最久未发、投递历史写入与统计。

## 测试计划

- **单测（unittest，临时 SQLite）**：
  - `tests/test_merged_deliveries.py`
    - schema/回填：构造若干 `sent` 记录 → `ensure_schema` → 历史行字段/数量正确、状态回 approved；再次调用不重复。
    - 记录优先级 SQL/helper：记录 A 无历史、B 发过 1 群、C 发过 3 群 → 顺序 A→B→C；B/C 同群数按最近投递时间升序。
    - 选群：记录在 3 个群的游标旋转顺序下已发过前两个 → 选第三个；全部发过 → 选最久未发群；时间相同按轮换顺序。
    - 投递写入：`record_delivery` helper 追加行、计数/群统计正确；self 不计入群数。
    - 今日计数/群统计查询正确。
- **接口/联动测试**：用本地临时 app/DB 或线上测试记录验证 `/api/merged/records/<id>` 返回 `deliveries`、`/api/merged/state` 群带 `delivered_records`、手动投递后历史增长。
- **前端**：`node --check merged.js traffic.js`；页面手动检查详情「已发过的群」、确认弹框、群列表「已收 N 条」。
- **线上验证**：选一条已有历史的记录与一个未发过的群，触发排期 dry-run/force tick（或测试模式），确认选群/选记录符合优先级；不要向无关群乱发，必要时用 `merged_sched_self` 或临时禁用群验证。

## 分期

- 一期（本次）：数据表 + 回填 + 成功后写历史 + 排期选记录/选群优先级 + 手动重复确认 + 详情/列表/群统计展示。
- 二期（后续可选）：按群查看已发记录明细页（点击群弹出收到过的记录列表）、投递历史导出、按记录设置最大发送群数。
