# MOD 更新群发（合并消息 + 群主 @全体）PRD

> 日期：2026-12-29
> 相关：`docs/merged-workflow-prd.md`、`docs/ui-design-system.md`、`wave-mod/docs/daily-mods-update-prd.md`

## 背景与问题

wave-mod 主站「每日更新」页（`/updates`）每个日期分组有「导出」按钮，纯浏览器把所有 MOD 的分享卡片（封面 + 标题 + 链接 + 二维码）渲染成 PNG 并打成 `每日更新-YYYY.M.D.zip`。目前要把这些卡发到群里只能人工解压、逐张转发、再手动 `@全体成员`，多群时重复劳动且容易漏群/重发。

需要一个控制台页面：上传当日 zip → 预览图片 → 勾选目标群 → 点「开始发布」，由 **2175075194（管理员）** 作为节点发送者把全部二维码预览图以 **一条合并消息（每图一个节点）** 发到每个选中的群，随后由 **3372543343（群主）** 在每个群紧跟发一条 `@全体成员` 文本。

## 目标 / 非目标

**目标**
- 控制台新增独立页面 `/modupdate`（顶栏「MOD 更新」），复用现有 UI 设计系统与公共顶栏。
- 支持上传 `每日更新-*.zip`（也接受直接多选图片），按日期批次入库，按 zip 内文件名自然顺序排列。
- 自动拉取 3372543343 的群列表，页面勾选多个目标群；每个群发送前校验 217 与 337 均在群内。
- 一次点击「开始发布」批量执行：217 署名 staging → 337 原生转发合并记录 → 337 紧跟 `@全体成员`；按「日期 + 群」防重，可勾选强制重发。
- 看板展示每群投递结果（成功/失败/原因/消息 ID）、批次图片预览与历史记录。
- 首轮用 3372543343 名下名为 `test1`、`test2` 的两个测试群验证（217 与 337 都在群内）。

**非目标**
- 不做定时/自动发布（只由用户在控制台点击开始）。
- 不做图片二次编辑、不做排版模板定制（image 即 zip 内原图）。
- 不改动现有 `/merged` 合并记录流水线与频道扩展/主频道发布。
- 不发送 zip 以外的文字节点；不在合并记录内追加引流卡（仅 337 的 `@全体` 文本）。

## 用户故事

1. **上传当日素材**：运营者在 wave-mod `/updates` 导出 `每日更新-YYYY.M.D.zip`，打开 `/modupdate` 点击上传区选择 zip；页面自动识别日期（文件名，识别失败回退今天）并展示 N 张缩略图，可按序号确认顺序。
2. **管理目标群**：打开页面自动拉取 337 的群列表（按人数/名称展示，可搜索）；勾选要发的群（支持全选/反选），测试阶段选 `test1`、`test2`。勾选持久化到 SQLite。
3. **一键发布**：确认弹窗展示「日期 / 图片张数 / 目标群数 / 每个群 X→Y 流程」，点击开始后进度条逐群推进；失败群给出原因且不影响其他群。
4. **防重与重发**：同日同群已成功的不再重复发送；若该群曾失败可单独重试；勾选「强制重发」则忽略历史。
5. **投递历史**：按日期查看每个群的两条消息结果（合并记录 msg_id + @全体 msg_id），可打开群会话核对。

## 方案设计

### 发送链路（复用两段式投递 + 账号切换）

NapCat 便携端同一时刻只在线一个账号（`napcat.ensure_account` / `napcat.switch`），合并记录已有成熟「署名号私聊 staging → 投递号原生转发」两段式，避免本地回显假成功。本功能沿用同一机制，并利用单次切换批量服务所有群：

1. **前置检查**
   - `packet_ok()` 不通过直接拒绝（沿用项目强制规则，防止散消息泄漏）。
   - 批次图片存在且每张 ≥1KB、magic 为 PNG/JPG。
   - 目标群非空。
2. **Phase A — 217 署名 staging（切到 2175075194 一次）**
   - 对每个待发群构造节点列表：每张图一个节点 `{user_id: 217, nickname: 217昵称, time, content:[{type:image, data:{file: 绝对路径}}]}`（节点带 `message` 字段兼容 NapCat）。
   - 逐群 `stage_nodes(ob217, nodes, to_uin="3372543343")`：每张图作为 217 私聊 337 的普通消息发出，记录 `{t0, count, group}`。每个群独立 `t0` 窗口，避免串群取错 ID。
   - 待写入 staging 的图像若单节点 >1400KB，调用 `merged_core.prepare_stage_media` 生成压缩副本（不修改上传原图），避免合并转发本地回显。
3. **Phase B — 337 原生转发 + @全体（切到 3372543343 一次）**
   - 对每个群：
     - `find_staged_ids(ob337, from_uin="2175075194", t0, count)` 取 337 视角的消息 ID（数量不符则该群失败并记录，不发送半截卡片）。
     - `send_by_ids(ob337, "group", gid, ids, traffic={send_card: False})` → `send_group_forward_msg`，messages 仅 `{"type":"node","data":{"id":id}}`。
     - `verify_group_forward(ob337, gid, msg_id, send_uin="3372543343", before_max, before_last_sent)` 校验服务器已落库（本地回显直接判失败）。
     - 校验通过后立即 `send_group_msg(group_id=gid, message=[{"type":"at","data":{"qq":"all"}},{"type":"text","data":{"text":" 今日 MOD 更新"}}])`（文案可配置 `at_all_text`，默认 ` 今日 MOD 更新`；`at` 段自动带 @全体成员）。
     - 群间节流 `interval_seconds`（默认 3s，可配置），顺序执行。
   - 注意：合并记录由 337 发出、节点署名 217（与现有 309 署名 / 337 投递一致），群内卡片节点显示 217，随后 337 `@全体成员`。
4. **成员校验**
   - 发送前在 337 侧 `get_group_list` 校验 337 在群；对 217 的所在群集合用本地缓存 `groups_2175075194`（刷群列表时在切到 217 时顺带拉取）或发送时 `get_group_info`/阶段失败归类；不在群则跳过并标 `skip_not_member`。
5. **防重**
   - `mod_deliveries` 唯一键 `(date_key, group_id)` 且 `status='sent'`；再次点击开始默认跳过已成功群；`force=true` 允许重发。
6. **后台任务与状态**
   - `POST /api/modupdate/start` 启动单例线程（全局互斥锁），立即返回运行中；页面每 2s 轮询 `GET /api/modupdate/state` 获取 `phase / current_group / done / results`。
   - 进程重启若线程中断，将 `running` 状态批次在下次读取时修正为 `interrupted`，可按失败重试。

### 为什么不用「217 直接发群合并消息」
- 直接 `send_group_forward_msg` 整包节点在 QQ 电脑端可能“暂不支持该消息类型”或本地回显假成功（历史坑 17/19）；两段式原生转发已实测 resid 可解析。
- 如果让 337 直接整包节点发送，节点发送者会塌缩成 337，而不是 217；两段式能保留 217 的节点署名。

### 页面与 UI

- 路由 `/modupdate`（别名 `/modupdate.html`），静态 `modupdate.html` + `modupdate.js`；`web.py` 增加路由与静态白名单。
- 顶栏顺序追加在末尾：发布台 `/` → 频道扩展 `/expand` → 合并记录 `/merged` → 引流配置 `/traffic` → TG搬运 `/tg` → **MOD更新 `/modupdate`**（所有页面顶栏同步补该链接）。
- 布局复用固定工作台 `.layout`（`.sidebar` + `.resizer` + `.detail`）：
  - 左栏 `.sidebar`：上传区（拖拽/选择 zip 或图片）、日期选择、批次列表（最近 7 天）、当前批次图片缩略图网格（序号 + 文件名 + 尺寸）。
  - 右栏 `.detail`：顶部操作卡（目标群数、图片数、防重开关、强制重发开关、「开始发布」主按钮 + 进度条 + 当前状态），中部目标群卡（搜索框、全选/清空、每群行：头像/群号/群名/人数/是否 217+337 均在/该日期状态徽章/勾选框），底部投递历史表。
- 所有新样式先加入 `static/style.css` 并在 `docs/ui-design-system.md` 登记；页面 HTML/JS 不得写 `<style>`、`style="..."`、`el.style.*`。

### 数据与接口

新增 `qq_feed/modupdate_store.py`（复用 `data/qq_feed.db`，启动时建表）：

```sql
CREATE TABLE IF NOT EXISTS mod_batches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date_key TEXT NOT NULL UNIQUE,       -- YYYY-MM-DD
  source_name TEXT,                    -- 上传文件名
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS mod_images(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id INTEGER NOT NULL,
  seq INTEGER NOT NULL,                -- 1..N 发送顺序
  filename TEXT,                       -- zip 内原始文件名
  path TEXT,                           -- 相对 data/media/modupdate/<date_key>/
  size INTEGER, width INTEGER, height INTEGER,
  UNIQUE(batch_id, seq)
);
CREATE TABLE IF NOT EXISTS mod_deliveries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date_key TEXT NOT NULL,
  group_id TEXT NOT NULL,
  group_name TEXT,
  status TEXT NOT NULL,                -- pending/staging/forwarding/sent/failed/skipped
  card_msg_id TEXT, at_msg_id TEXT,
  verify TEXT, error TEXT,
  started_at TEXT, sent_at TEXT,
  UNIQUE(date_key, group_id)
);
CREATE TABLE IF NOT EXISTS mod_group_sel(
  group_id TEXT PRIMARY KEY,
  name TEXT, member_count INTEGER DEFAULT 0,
  selected INTEGER DEFAULT 1, updated_at TEXT
);
```

API（挂在 `qq_feed/modupdate_web.py`，由 `web.py` 委托）：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/modupdate/state` | 当前批次、图片列表、群列表（含 `in_217`/`in_337`/该日期投递状态）、运行状态与进度、最近历史 |
| POST | `/api/modupdate/upload` | JSON `{filename, data_b64}`（zip）或 `{filename, images:[{name,data_b64}]}`；解压校验后落盘并建/更新批次（同日期覆盖：清旧 `mod_images` 重建，已发记录保留） |
| POST | `/api/modupdate/upload/delete` | `{date_key}` 删除批次图片（不影响投递历史） |
| POST | `/api/modupdate/groups/refresh` | 依次切 337 → `get_group_list` 写 `groups_3372543343`；切 217 → `get_group_list` 写 `groups_2175075194`；更新 `mod_group_sel` |
| POST | `/api/modupdate/groups/select` | `{group_ids:[...]}` 保存勾选 |
| POST | `/api/modupdate/start` | `{date_key, group_ids, force}` 启动发布任务；检查 packet / 在线 / 成员 / 图片后执行 |
| POST | `/api/modupdate/retry` | `{date_key, group_ids}` 仅重试失败/未发群（等价于 start 对非 sent 群） |
| GET | `/api/modupdate/media/<date_key>/<file>` | 缩略图读取（路径白名单防穿越） |

### 配置（config.yaml）

```yaml
mod_update:
  sender_uin: "2175075194"       # 合并记录节点署名/发布管理员
  owner_uin: "3372543343"        # 群主，负责转发卡片与 @全体
  groups_source_uin: "3372543343"
  at_all_text: " 今日 MOD 更新"
  interval_seconds: 3
  max_node_kb: 1400
  media_dir: "data/media/modupdate"
  test_groups: ["test1", "test2"]  # 仅作页面首次默认勾选提示（按群名匹配）
```

常量/默认值在 `modupdate_core.py` 内，不依赖配置文件也存在。

### 复用 / 新建

- 复用：`napcat.client/status/ensure_account/switch`、`merged_core.OneBot.packet_ok/verify_group_forward/group_recent_max_real_seq/group_member_last_sent/stage_nodes/find_staged_ids/send_by_ids/prepare_stage_media`、`web.py` 的 `_json/_send/_static` 与公共顶栏/CSS。
- 新建：`modupdate_store.py`、`modupdate_core.py`、`modupdate_web.py`、`static/modupdate.html`、`static/modupdate.js`、`tests/test_modupdate.py`、本 PRD。
- 现有 `merged_web._group_info_map` 读 `groups_<uin>` 的 SQLite 缓存可直接用于页面群列表。

## 边界与异常

- **NapCat 离线 / 切号失败**：开始前 `ensure_account(217)` 失败则任务不启动，页面提示错误；Phase B 切 337 失败则已 staging 的群标 failed（可重试），不重复 staging（按 `t0` 已有记录复用或重跑 staging）。
- **217 或 337 不在群**：该群标 `skip_not_member`，不影响其他群。
- **packet 未就绪**：拒绝开始并提示。
- **图片缺失/损坏**：上传时逐张校验（magic + 大小），跳过坏图并在响应中回报；全部失败不建批次。
- **zip 文件名日期解析失败**：回退使用页面选择的日期或今天。
- **压缩失败 / 大图**：>1400KB 节点生成压缩副本，原图仍保留用于下次；若压缩仍超限标 failed 并说明。
- **合并转发本地回显**：`verify_group_forward` 判失败，不发送 @全体，标 failed 并写入 error。
- **@全体发送失败**：卡片已成功仍记录 `card_msg_id`，`status='sent_at_failed'`，页面可单独重发 @全体（不重发卡片）。
- **同一批次并发点击开始**：全局运行锁拒绝第二次（返回 `running`）。
- **QQ 风控/禁言**：`send_group_msg` 返回错误写入 error，该群标 failed，继续下一群。
- **重复上传同日期 zip**：覆盖图片序列，保留投递记录；已发群需强制重发才会再发。
- **zip 路径穿越**：只取 basename，忽略目录与隐藏文件（`__MACOSX`、`.` 开头）。
- **自然排序**：按文件名中的数字段自然排序（如 `2.png` 在 `10.png` 前），确保与导出顺序一致。

## 验收标准

- [ ] 顶栏出现「MOD更新」，六个页面顶栏一致；`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出。
- [ ] `/modupdate` 上传 `每日更新-YYYY.M.D.zip` 后展示全部图片缩略图、日期与顺序正确。
- [ ] 点「刷新群列表」后显示 337 的群，标注 217/337 是否在群；可勾选并持久化。
- [ ] 选中 `test1`、`test2` 点击「开始发布」：两个群各出现一条合并消息（节点数=图片数、每节点一张图、节点发送者为 217 昵称），随后由 337 发出带 `@全体成员` 的文本。
- [ ] 投递历史显示每群 `card_msg_id` / `at_msg_id` / verify 方式 / 时间。
- [ ] 同日再次点击开始，已成功群自动跳过；勾选「强制重发」后重新发送。
- [ ] 某群发送失败时其他群继续执行，失败原因可见并可单独重试。
- [ ] `python -m unittest discover -s tests` 通过（新增 `test_modupdate.py`）。

## 测试计划

- **单测**（`tests/test_modupdate.py`，用 `tests/mock_onebot.py` 风格 Fake OneBot）：
  - zip 解析：日期解析、自然排序、过滤 `__MACOSX`、路径穿越、坏图跳过、覆盖批次。
  - 防重：同日同群 sent 跳过；force 重发；失败/未发可重试。
  - 发送编排：Fake OneBot 记录 switch 顺序（先 217 后 337）、staging 调用次数、`send_group_forward_msg` 节点 id 数 = 图片数、`at` 消息 qq=all、verify 失败不发 @、@ 失败不改卡片成功状态。
  - 群成员校验：缺 217/337 标 skip_not_member。
  - API：state / upload / select / start 在运行锁下的行为。
- **集成 / 手工 E2E**：
  1. 启动 `python -m qq_feed web`，确认 NapCat 可切号、217 与 337 可快速登录。
  2. 上传当日 zip，刷新群列表，勾选 `test1`、`test2`。
  3. 点开始发布，等待两个群进度变 sent。
  4. 用 `get_group_msg_history` 拉 `test1`/`test2` 最近消息，确认合并卡片（预览含图片、展开节点数正确）+ 337 的 `@全体成员` 文本，且 `other == 0`（无散图泄漏到群）。
  5. 再点开始验证防重；勾强制重发再验一遍。
- **回滚**：代码回退本次提交；删除 `data/media/modupdate/` 与 `modupdate_*` 三张表即可；NapCat 切到所需账号 `napcat.switch`。

## 分期

- **Phase 1（本次实现）**：上传 zip/图片、批次预览、拉群/勾选、开始发布（217 staging + 337 转发 + @全体）、防重、历史与状态轮询、测试群验证。
- **Phase 2（后续可选）**：每批自定义 @全体文案、发送间隔/定时、失败群一键重试 UI（Phase 1 已提供 API）、zip 自动发现目录。
