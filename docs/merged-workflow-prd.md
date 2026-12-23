# 合并聊天记录流水线（发布台集成）PRD

> 版本 v0.1 · 2026-12-12 · 状态：待确认
> 关联代码：`qq_feed/`（现有发布台）、`collector.py`、`send_cards_with_channel.py`、`relay_fetch.py`、`classify_relay.py`
> 关联记忆：`CLAUDE.md`（工作流与踩坑）

## 背景与问题

合并聊天记录的采集/加工目前是命令行脚本：

```
relay_fetch.py → classify_relay.py → 人工改 relay_keep_ids.txt → process_relay_send.py
```

实际使用中暴露四个问题：

1. **入口分散**：源群采集、中转群投递、筛选、加工、投递各是独立脚本，换账号/换目标要改命令行参数。
2. **审核不可视**：候选记录只能看 `relay_sheet.jpg` 缩略图，不能逐条看大图、删图、改正文。
3. **引流写死**：频道文案、链接、频道卡片散落在脚本常量里，改一次要动代码。
4. **状态不可见**：哪些记录已发、发到哪、失败原因是什么，只能翻日志。

现有 `qq_feed` 发布台已经具备本地 Web、SQLite、账号/登录状态、后台任务与人工审核的骨架，
本期把合并记录流水线接进去，不再另起一套。

## 目标 / 非目标

### 目标

- 发布台新增「合并记录」页：从**源群**或**中转群**拉取未加工记录，自动展开/合并/筛选，进入待审列表。
- 待审列表支持：缩略图预览、逐条通过/跳过、删图/排序、改正文、逐条改引流、选择投递目标。
- 新增「引流配置」页：全局默认模板 + 按投递目标覆盖；支持开头文案（可选）、末尾文案+链接、频道邀请卡片。
- 投递走现有 NapCat/OneBot 通道，遵守 `CLAUDE.md` 的发送规则：
  - 记录末尾文案 + 紧跟频道卡；
  - packet 通道，目标会话不产生散消息；
  - 失败降级只允许进中转群。
- 发布台一键启停便携 QQ，显示当前登录号，支持 3372543343（采集）/ 1420286242（发送）切换。
- 投递目标可扩展；当前仅用「我」做测试。

### 非目标（本期明确不做）

- **不接 QQ 频道发布**：合并记录只发 QQ 群/“我”，不拆图文进 `publisher.py` 的频道队列。
- 不改抖音来源、现有频道采集、排期/发布逻辑。
- 不做多用户权限、远程访问、移动端适配。
- 不做 AI 自动改写文案；筛选仍是规则 + CLIP/人脸 + 人工复核。
- 不解决 QQ 服务器已过期的合并记录（无法恢复）。

## 用户故事

1. 作为运营者，我在发布台点「拉取中转群」，看到用户刚投递的 N 条未加工记录。
2. 我逐条看首图/全部图片，跳掉聊天、梗图、工具界面；留下的点「通过」。
3. 通过前我可以删掉多余图片、调整顺序、改正文，并临时改这一条的引流。
4. 我在「引流配置」页维护默认文案/链接/频道卡；给「手动筛选群」单独覆盖一套。
5. 我一次选中多条点「投递」，它们按 packet 通道发到目标，失败的有原因可重试。
6. 我可以在页面上一键启动/停止便携 QQ，并看到当前登录的是采集号还是发送号。

## 方案设计

### 形态与复用

沿用现有 `qq_feed`：单进程 `http.server` + `sqlite3` + 原生 JS，不引入新框架。

新增模块：

```
qq_feed/
  merged_core.py     # 展开/合并/筛选/构建节点/引流渲染（从脚本抽出的纯函数）
  merged_store.py    # 新表读写（或并入 store.py）
  merged_web.py      # /api/merged/*、/api/traffic/*、/api/targets/*、/api/napcat/*
  napcat.py          # 便携 QQ 启停、账号切换、OneBot 健康检查
  static/merged.js   # 合并记录页
  static/traffic.html/js # 引流配置页（独立页面 /traffic）
```

现有脚本保留为调试入口，内部改为调用 `merged_core`，避免两套逻辑漂移。

### 页面

1. **合并记录页**（现有 SPA 新增 tab `合并记录`）
   - 顶部：数据源选择（中转群 1126407594 / 源群 1127523449）、拉取按钮、当前账号与 NapCat 状态。
   - 列表：卡片（首图、图片数、来源、时间、状态）；支持状态筛选（待审/已通过/已投递/失败/已跳过）。
   - 详情抽屉：全部图片缩略图、删图/排序、正文编辑、开头文案、末尾文案+链接、频道卡预览、逐条覆盖开关、投递目标下拉。
   - 操作：通过、跳过、批量通过、投递、重试。
2. **引流配置页**（独立 `/traffic`）
   - 全局默认：开头文案（可选）、末尾文案、链接列表、频道卡片字段（标题/频道名/图标/跳转 URL/按钮文案）。
   - 目标覆盖：按投递目标新增覆盖项；未覆盖字段回落到全局默认。
   - 实时预览：合并记录末尾效果 + 频道卡预览。
   - 保存后立即生效，无需重启。

### 数据流

```
拉取（源群/中转群）
  → collect：get_group_msg_history + get_forward_msg + 下载媒体
  → normalize：展开嵌套、合并同消息多图、剔除旧引流
  → filter：纯文字/有效图片/预览图/CLIP+人脸/文字占比
  → merged_records(status=pending)
  → 人工审核（改图/改文/改引流）
  → approved
  → 投递：build_nodes(header? + content + footer) + 频道卡
  → packet 通道发送到 target
  → sent / failed（记录目标消息 ID、错误、时间）
```

### 引流模型

```json
{
  "header_text": "",                       // 可选，记录最前面的自定义文案
  "footer_text": "点击链接加入腾讯频道【Cosplay美少女鉴赏频道】：",
  "links": ["https://pd.qq.com/s/glupvevtc7"],
  "card": {
    "title": "Cosplay美少女鉴赏频道",
    "tag": "QQ频道",
    "hostUin": "1420286242",
    "expire": "0",
    "jumpUrl": "https://pd.qq.com/s/glupvevtc7",
    "hostUrl": "https://pd.qq.com/s/glupvevtc7",
    "iconImage": "https://q.qlogo.cn/headimg_dl?dst_uin=1420286242&spec=100",
    "buttonDesc": "点击加入"
  },
  "send_card": true                        // 记录后是否紧跟频道卡
}
```

- 渲染顺序：header 节点（可选）→ 记录内容 → footer 节点 → 频道卡消息（可选）。
- 覆盖规则：目标级覆盖 > 全局默认；逐条临时修改只作用于该条，不回写模板。
- 旧引流清理：拉取时剔除 `json/xml/tuwen` 卡片与含 URL/“点击链接/腾讯频道/加群/关注”的文本。

### 账号与启停

- `napcat.py` 管理便携 QQ：
  - start(uin)：`taskkill` → 等 8s → `QQ.exe -q <uin>` → 轮询 `:3000` 与 `get_login_info`。
  - stop()：`taskkill /F /IM QQ.exe /T`。
  - 状态：当前 uin、是否注入成功（`nc-boot.log`）、packet 是否可用。
- 页面顶部显示当前号；切换账号会重启便携 QQ，需二次确认。
- 采集默认 3372543343；投递默认 1420286242。切换后按钮可用性随之变化。

## 数据与接口变更

### 新表

```sql
CREATE TABLE merged_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_kind TEXT,            -- relay | group
  source_group TEXT,
  card_msg_id TEXT UNIQUE,
  source_ref TEXT,
  title TEXT, sender TEXT, card_time INTEGER,
  nodes_json TEXT,             -- 展开/合并后的节点
  images_json TEXT,            -- 媒体清单
  status TEXT DEFAULT 'pending', -- pending/approved/rejected/sent/failed
  header_text TEXT, footer_text TEXT, links_json TEXT, card_json TEXT,
  target_type TEXT, target_id TEXT,
  fetched_at TEXT, reviewed_at TEXT, sent_at TEXT,
  sent_msg_id TEXT, error TEXT
);
CREATE INDEX idx_merged_status ON merged_records(status);

CREATE TABLE traffic_templates(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT,                  -- global | target
  target_type TEXT,            -- self | group
  target_id TEXT,
  header_text TEXT, footer_text TEXT, links_json TEXT, card_json TEXT,
  send_card INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 1,
  updated_at TEXT
);
CREATE UNIQUE INDEX idx_traffic_scope ON traffic_templates(scope,target_type,target_id);

CREATE TABLE delivery_targets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, target_type TEXT, target_id TEXT,
  enabled INTEGER DEFAULT 1, sort INTEGER DEFAULT 0
);
```

### 新接口

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/merged/state` | 当前账号、NapCat/packet 状态、计数 |
| POST | `/api/merged/fetch` | `{source,group_id,count}` 拉取并筛选入库 |
| GET | `/api/merged/records` | 列表（状态/来源/分页） |
| GET | `/api/merged/records/:id` | 详情（节点、图片、引流） |
| PATCH | `/api/merged/records/:id` | 改正文/图片/引流/目标 |
| POST | `/api/merged/records/:id/review` | `{action:approve|reject}` |
| POST | `/api/merged/records/:id/send` | 投递单条 |
| POST | `/api/merged/batch/send` | 批量投递 |
| GET/PUT | `/api/traffic` | 全局模板 |
| GET/PUT | `/api/traffic/target` | 目标覆盖 |
| GET/POST/DELETE | `/api/targets` | 投递目标管理 |
| POST | `/api/napcat/start|stop|switch` | 便携 QQ 控制 |
| GET | `/media/merged/<id>/<file>` | 媒体访问（复用现有 /media/） |

### 复用现有

- `web.py` 的 `_send/_err/state`、静态文件服务、SQLite 连接。
- `store.py` 的迁移方式（`_MIGRATE_COLUMNS` 模式）。
- 现有账号/登录状态展示。
- `send_cards_with_channel.py` 的节点构建、频道卡、去重和清理逻辑（抽到 `merged_core.py`）。

## 边界与异常

| 场景 | 处理 |
|---|---|
| 便携 QQ 未启动 | 拉取/投递按钮禁用，顶部提示「一键启动」 |
| packet 不可用 | 投递拒绝，提示检查 `MoeHoo/napi2native`；不降级到目标会话 |
| 账号不在源群 | 拉取源群失败并提示切到 3372543343；中转群不受影响 |
| 媒体 404/无效 | 该图标记失效；有效图不足则整条标记「无有效图」 |
| 合并记录过期 | 拉取时标记 error，不进入待审 |
| 投递部分失败 | 单条记录失败原因，可重试；已成功的不重复发 |
| 引流模板为空 | 使用内置默认（当前频道链接），保存时校验 URL |
| 切换账号时有任务在跑 | 拒绝切换，提示先停止/等待 |
| 页面并发审核 | 以记录状态机为准，已投递不可重复投递 |

## 验收标准

- [ ] 发布台可一键启动便携 QQ，显示当前 uin 与 packet 状态。
- [ ] 可从 1126407594 拉取用户投递的合并记录，展开嵌套、合并多图、下载媒体。
- [ ] 可从 1127523449 拉取（需 3372543343），并完成同样的展开/筛选。
- [ ] 自动筛选能剔除纯文字、无有效图、聊天/梗图/UI，候选进入待审。
- [ ] 待审详情可看图、删图、排序、改正文、改开头/末尾文案、选目标。
- [ ] 「引流配置」页支持全局默认 + 目标覆盖，保存后下一条投递立即生效。
- [ ] 通过后投递到「我」，会话中只有合并记录卡 + 频道卡；`records == cards`、`other == 0`。
- [ ] 失败记录有错误原因，可重试；不会重复投递。
- [ ] 页面重启/进程重启后，记录状态与模板配置不丢。
- [ ] 现有频道采集/排期/发布功能不受影响。

## 测试计划

- **单元**：`merged_core` 的展开/合并/旧引流剔除/节点构建/模板覆盖优先级；`traffic` 渲染。
- **接口**：mock OneBot 服务覆盖 fetch/send 成功、过期、packet 不可用、媒体 404。
- **组件**：审核列表状态流转、图片删改排序、模板表单校验。
- **E2E（真实账号）**：
  1. 启动 1420286242 → 拉中转群 10 条 → 筛选出 N 条；
  2. 审核 1 条 → 投递到「我」；
  3. 核对 `records=1, cards=1, other=0`；
  4. 修改目标覆盖文案 → 再投 1 条 → 核对生效；
  5. 切换 3372543343 拉源群，验证账号切换与登录状态。

## 分期

本期按「完整闭环」一次交付；实现顺序：

1. `merged_core.py` 抽取 + 单测（不改现有行为）。
2. `napcat.py` 启停/切换 + `/api/napcat/*`。
3. 新表 + `/api/merged/*` 拉取/筛选/列表。
4. 审核页（列表/详情/图片编辑/通过跳过）。
5. 引流配置页 + 模板覆盖。
6. 投递（packet + 频道卡 + 失败重试）。
7. E2E 实机验收。

## 风险与回滚

- **风险**：新增表只增不改；不改 `posts/runs/settings` 结构。
- **风险**：`napcat.py` 会 `taskkill QQ.exe`，与用户手动登录冲突；页面切换账号必须二次确认。
- **回滚**：删除新增模块/路由/静态页与三张新表即可；现有发布台功能不经这些路径。
- **不可逆操作**：投递会真实发 QQ 消息；审核页必须明确目标与条数，默认目标为「我」。
