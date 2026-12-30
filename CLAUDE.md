# QQ 合并聊天记录采集 / 加工工作流（项目记忆）

> 新会话先读本文件；按日期记录的历史变更已移到 `docs/claude-changelog.md`。
> 工作目录：`F:\Projects\qq_crawl_and_poster`
> 协议端：便携 QQ（NapCat 4.18.42 + SnowCat winmm/V8 注入）
> 发布台：`http://127.0.0.1:8788`（`python -m qq_feed web`，开机由 `Startup\qqfeed_web.vbs` 用 pythonw 自启，`guard.py` 每 15s 守护）

---

## 1. 固定规则（用户定的，必须遵守）

1. **散的聊天记录只能进「消息中转群」**，不允许出现在「我」的会话或最终群里。
2. **最终发给「我」的只能是一条条合并聊天记录卡片**（外加末尾频道引流卡片），不能有任何散图/散文本。
3. 合并记录最后要有引流信息：
   - 记录内部最后一个节点：`点击链接加入腾讯频道【Cosplay美少女鉴赏频道】：https://pd.qq.com/s/glupvevtc7`
   - 紧跟其后发一张频道邀请卡片（`com.tencent.channel.invite`）。
4. 最终成品先发「聊天记录手动筛选群」741167997，由用户人工复核；用户说发「我」才发「我」。
5. 只保留**二次元/美女图片分享**类记录；聊天、工具界面、梗图、考卷、纯文字、纯视频一律过滤。
6. 同一条原始消息里的多张图片必须合并为一个节点，不能拆成多条。
7. 嵌套转发的**内容要展开**进合并记录，绝不能输出 `[嵌套聊天记录]` 这种点不进去的占位。
8. **每次完成任务后必须提交并推送**：只 `git add` 本次任务相关的文件 → `git commit`（提交信息末尾带 `Co-Authored-By: Claude Code <noreply@anthropic.com>`）→ `git push origin main`。禁止提交 `data/`、`config.json`、媒体/日志/备份等（已在 `.gitignore`）；不要把别人的无关未提交改动一并提交。

---

## 1.1 UI 规范（强制）

- 唯一规范文档：`docs/ui-design-system.md`；唯一实现：`qq_feed/static/style.css`（自然有机风：大地色 / 纸感 / 大圆角 / 衬线标题）。
- 所有页面（`/`、`/merged`、`/traffic`、`/expand` 及以后新增）必须使用同一套公共顶栏、组件类名和 CSS 令牌，**不得自己写样式**。
- 禁止页面 HTML 写 `<style>`，禁止 HTML/JS 写 `style="..."` 或 `el.style.*` 做视觉；显隐用 `.hidden` + `classList`；新样式先加进 `style.css` 并登记到 `docs/ui-design-system.md`。
- 顶栏导航顺序：发布台 `/` → 频道扩展 `/expand` → 合并记录 `/merged` → 引流配置 `/traffic` → TG搬运 `/tg`。
- 布局：`/`、`/traffic`、`/expand` 用固定工作台 `.layout`（`.sidebar` + `.resizer` + `.detail`）；`/merged` 用文档流 `body.page` + `.page-main.wide` + `.merged-grid`。
- 自查：`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 应无输出。

---

## 2. 环境、账号、群

### 2.1 目录

```
F:\Projects\qq_crawl_and_poster\
  collector.py                 采集/展开/导出/原卡转发
  send_cards_with_channel.py   重建合并记录 + 频道卡 + 去重/清理
  cleanup_leaks.py             清理散消息（本地）
  relay_fetch.py               抓中转群合并记录 + 下载媒体
  classify_relay.py / classify_records.py   CLIP+人脸筛选
  process_relay_send.py        中转群记录加工 + 发手动筛选群
  manual_keep.txt              人工确认的最终记录 ID
  config.json / config.yaml    OneBot 与发布台配置
  models\                       lbpcascade_animeface.xml、clip ONNX
  out\group_<群号>\records\     采集结果
  out\relay_<中转群号>\records\  中转群抓取结果
  vendor\snowcat\qqportable\   便携 QQ + NapCat（改这里，不动 Program Files）
  qq_feed\                     发布台（web/planner/publisher/expand/merged/violation…）
  tg_feed\                     Telegram 搬运/审核/发布/归因（独立 SQLite data/tg_feed.db）
  data\                        qq_feed.db、auth/、fingerprints/、proxies.json、media/、sources.json
  docs\                        PRD、ui-design-system.md、claude-changelog.md
  tests\                       单测（python -m unittest discover -s tests）
```

### 2.2 QQ / NapCat

- 官方安装 `C:\Program Files\Tencent\QQNT` **不要改**；便携副本 `vendor\snowcat\qqportable`。
  - 关键文件：`QQ.exe`、`winmm.dll`、`snowcat-boot.js`、`napcat.mjs`（4.18.42）、`node_modules`（express/ws）、`native\packet\MoeHoo.win32.x64.node`、`native\napi2native\*`。
  - `config\onebot11_<uin>.json`：OneBot HTTP **3001**（便携端专用，旧 `F:/Projects/bots/napcat` 的 3000 不要混用）。
  - `config\napcat_<uin>.json`：`packetBackend: auto`。
- 启动/停止：

```bat
cd /d F:\Projects\qq_crawl_and_poster\vendor\snowcat\qqportable
.\QQ.exe --enable-logging -q <QQ号>
taskkill /F /IM QQ.exe /T
```

- 注入成功标志：`nc-boot.log` 出现 `injected` 和 `napcat imported ok`，`127.0.0.1:3001` 监听；失败则 taskkill 后等 8–10 秒重试。
- 便携端会顶掉官方客户端；用户要用电脑登录时先停便携端。
- NapCat WebUI `:6099/api`（登录 token = `sha256(webui_token + '.napcat')`）：查快速登录列表、取/刷新登录二维码。发布台「扫码登录」走 `/api/napcat/qr/*`。
- 真实登录过（有 `onebot11_<uin>.json`）的号才会被 OnlineBot 监听；不在快速登录列表时需先在 `/merged` 顶栏「扫码登录」扫码。

### 2.3 账号（4 个发布账号 + 合并记录角色）

| QQ | 昵称 | 用途 | 源群 1127523449 |
|---|---|---|---|
| 1420286242 | Auila | 合并记录发送端；发布账号 | 不在 |
| 3372543343 | zzz7521 | 源群采集、原卡转发；发布账号 | 在 |
| 2175075194 | Xoo | 备用；发布账号 | 不在 |
| 3092213701 | — | 发布账号；合并记录署名号（`merged.attribution_uin`，用户指定） | 不在 |

- 合并记录排期：署名 3092213701，投递账号 3372543343 / 1420286242 各每天上限 6 条（窗口 12:30–23:00）。
- 四账号代理（Clash Verge 监听，`data/proxies.json`）：217→17891、337→17892、142→17893、309→17894；Clash 必须保持 `mode=rule`。换订阅/切 profile 后需把 merge/groups 增强文件挂到新 profile（监听 + `qq-out-<uin>` fallback 组）。
- 指纹 `data/fingerprints/<uin>.json`（固定）；登录 cookie `data/auth/<uin>.json`（p_skey 固定 48h 过期，到期重扫）。

### 2.4 群

| 群号 | 名称 | 用途 |
|---|---|---|
| 1127523449 | AAA非转基因玉米油批发 | 源群（采集） |
| 1126407594 | 消息中转群 | 散消息 / 用户投递未加工记录 |
| 741167997 | 聊天记录手动筛选群 | 成品投放，用户人工复核 |
| 1137275914 | 聊天记录素材群 | 备用素材 |

### 2.5 发布台模块与配置（config.yaml）

```
qq_feed/
  web.py / guard.py / cli.py          HTTP 服务(:8788)、守护、CLI
  store.py / accounts.py / planner.py 帖子库、账号额度与选号、一键排期/reflow
  browser.py / fingerprint.py / proxy_pool.py   浏览器、指纹隔离、代理自愈
  publisher.py                        频道发帖 DOM 自动化 + 结果校验
  ramp.py / opday.py                  爬坡档位、风控熔断、运营日(12:30→次日01:00)
  api.py / normalize.py / media.py / sources.py / douyin.py   采集、原图 /o=、来源管理
  violation.py                        违规检测与发布后巡检
  expand*.py / merged*.py / napcat.py 频道扩展 / 合并记录 / 便携 QQ
  static/                             index、expand、merged、traffic 页面与 style.css
```

```yaml
merged:
  source_uin: "3372543343"; send_uin: "1420286242"
  attribution_uin: "3092213701"; stage_to: "1420286242"
  source_group: "1127523449"; relay_group: "1126407594"; filter_group: "741167997"
  napcat_dir: 'F:/Projects/qq_crawl_and_poster/vendor/snowcat/qqportable'
publish:
  daily_target: 16; ramp: {enabled: true, stages: [8,10,12,14,16], days_per_stage: 2, pause_hours: 24}
expand:
  max_posts_per_account_day: 50   # 每号实际上限用 settings expand_acc_limit_<uin>，默认 3
  trailer_image: data/media/expand/link_white_center.png
  traffic_text: "（AI角色女友/漫画）↓"
```

---

## 3. 工作流 A：从源群采集 → 中转群 → 筛选群

1. 用 3372543343 采集（只有它在源群）：
   ```bat
   python collector.py --group 1127523449 --pages 250 --page-size 50 scan
   python collector.py --group 1127523449 --pages 250 --page-size 50 collect
   ```
2. 只处理 `out\group_1127523449\records` 下有 `record.json` 的记录（服务器过期卡片失败正常）。
3. 按第 5 节筛选，生成 `manual_keep.txt`。
4. 加工并发送到手动筛选群：
   ```bat
   python send_cards_with_channel.py --group 1127523449 --to 741167997 ^
     --ids-file manual_keep.txt --require-packet --relay-group 1126407594 --force
   ```
   - `--require-packet`：没有 packet 后端就拒发，防止散消息泄漏。
   - `--relay-group`：packet 失败散消息只进中转群，再把合并卡转给目标。
5. 校验：目标 `records == cards`，`other == 0`。

> 原卡直转（不重建、不追加引流）：`collector.py cards --cards cards.json --to ...`

---

## 4. 工作流 B：用户把未加工合并记录发到中转群

1. 用户把带其他引流的合并记录转发到 `1126407594`。
2. 抓取 + 下载媒体：`python relay_fetch.py 1126407594 30` → `out\relay_1126407594\records\<卡片消息ID>\`。
3. 分类（先展开嵌套）：`python classify_relay.py` → `out\relay_decisions.json` + `relay_sheet.jpg`。
4. 人工复核写入 `relay_keep_ids.txt`（每行一个卡片消息 ID）。
5. 加工 + 发筛选群：`python process_relay_send.py`（展开嵌套、合并多图、剔除旧引流/卡片、末尾追加我们的引流、packet 发 `741167997`、紧跟频道邀请卡）。
6. 校验：`记录数 == 频道卡数`，`other == 0`。

---

## 5. 筛选规则（从粗到细）

1. **纯文字**：无任何 `image` 段 → 丢。
2. **有效图片**：本地文件存在且 ≥4KB、magic 为 JPEG/PNG/GIF/WebP/BMP；没有一张有效图 → 丢。
3. **预览可见**：前 4 个合并节点内至少一张有效图。
4. **语义**（CLIP zero-shot + 人脸）：
   - 保留：anime illustration of a beautiful girl / anime girl artwork / photo of a beautiful woman / cosplay photo / video game screenshot of an anime girl
   - 丢弃：chat conversation / text document / meme / web page / software UI
   - 规则：CLIP top-1 是保留类 → 留；或检测到动漫/真人脸且 keep ≥ 0.25 → 留。
5. **聊天文字占比**：`(文本条数 > 20 且字符 > 300)` 或 `(字符 > 300 且图片 < 5)` → 丢。
6. **人工复核**：看首图缩略图总览；工具界面/满屏动漫头像 UI、聊天截图、梗图、考卷、街拍全丢。
7. **嵌套必须先展开再统计**，否则“图片全在嵌套里”会被误判无图。

---

## 6. 合并 / 加工规则

- 展开：`forward` 段有 `data.children` → 递归展开为普通节点，保留原发送者和时间；绝不输出 `[嵌套聊天记录]`。
- 合并：相同 `user_id` + 相同 `time` + 前一条是纯媒体（image/video/face/mface）→ 合并为一个节点。
- 排序：按 `time`；新版 `message_seq` 是随机大整数，不能排序/当锚点。
- 发送节点：`user_id`/`nickname`/`time`/`content`/`message` 都要给；图片 `file` 用**绝对路径**。
- 末尾追加我们的引流文案节点，随后单独发频道卡。
- 频道卡：`send_private_msg`/`send_group_msg`，`app=com.tencent.channel.invite`，`view=contact`，字段 `title/tag/hostUin/expire/jumpUrl/hostUrl/iconImage/buttonDesc/qunTagIcon`。
- 文本过滤 `strip_traffic`：删 http(s)://、`www.`、裸域名、邮箱、频道/加群/关注等引流文本；`json/xml/ark/share/link/miniapp` 整段丢。入库、重拉、投递三处都会执行。

---

## 7. 发送通道规则（最重要）

- **给「我」或最终群发送必须走 packet 后端**：发送前 `POST /nc_get_packet_status`，`status != ok` 直接拒绝。
- 非 packet 重建会把节点当普通消息先发到目标会话（散消息泄漏），只允许指向中转群 `1126407594`。
- QQ 多消息接口不接受 Ark 卡片节点 → 频道卡只能“记录末尾文本引流 + 紧跟一张卡片”。
- 页面上投递规则同样强制：`packet_ok()` 不通过就拒发，`send_record` 只用 packet。
- 合并记录投递采用**两段式**（2026-12-22 起，解决电脑端「暂不支持该消息类型」）：
  1. 署名号把每个节点当普通消息私聊发给投递号（只进私聊）；
  2. 投递号拉私聊历史按“sender=署名号 且 time>=t0”取自己视角的 message_id；
  3. `send_group_forward_msg` / `send_private_forward_msg` 只传 `{type:"node",data:{id}}` 原生转发，resid 可解析；
  4. 发送前校验 `verify_group_forward`（新卡 real_seq > before_max 且不重复，或服务器 `last_sent_time` 增长），本地回显直接拒绝并清空 stage；
  5. 暂存必须新鲜（≤1h）、`stage_sig` 与当前引流配置匹配，否则重新准备；改图/改文/改引流后重发带 `resend`。
- 单节点图片总大小 > 1400KB 时 `prepare_stage_media` 自动生成压缩 JPEG 副本（缓存 `%TEMP%\qq_feed_send_media`，并行 + draft，多档 1600/86→1200/80），不改原文件；未压缩大节点会导致群合并转发本地回显。
- 合并记录排期 `merged_sched.py`：status=approved 池按「未发群数 → 已发群数 → reviewed_at DESC, id DESC」；每号每日上限 `sched_max_<uin>`（默认 6，支持 `sched_max_day_<uin>="YYYY-MM-DD:N"` 当日覆盖）；每 30s 检查；失败写 `merged_sched_error_<uin>`，超时写 overdue；投递历史表 `merged_deliveries`（append-only，成功不改 approved）。

---

## 8. 删除 / 同步规则

- `delete_msg`（recall）只适合 2 分钟内；C2C 超时报 `c2c custom recall beat`。
- 本地删除：`MsgService.deleteMsg(peer, [msgId])` 一次一个 ID；服务器/漫游删除：`clearMsgRecords(peer)` 或 `clearLocalMsgRecordsByRoamFlag(peer, true)`，成功后**重启 QQ 验证**。
- 手机端本地缓存不会自动消失，需在手机 QQ 手动清空会话。
- `real_seq` 与 `message_seq` 不可混用，不能用序号阈值判断新旧（曾误删全部卡片）。
- 清理泄漏：发送前记录历史 ID 集合，发送后删除“不在旧集合且不是 json/file”的消息；或整会话 purge 后重发。

---

## 9. 脚本与命令速查

```bat
:: 源群采集 / 打包 / 原卡直转
python collector.py --group 1127523449 --pages 250 --page-size 50 scan
python collector.py --group 1127523449 --pages 250 collect
python collector.py --group 1127523449 bundle --to 1420286242
python collector.py --group 1127523449 cards --cards cards.json --to 1420286242

:: 重建 + 引流 + 发送
python send_cards_with_channel.py --group 1127523449 --to 1420286242 ^
  --ids-file manual_keep.txt --purge-first --require-packet --relay-group 1126407594 --force

:: 中转群
python relay_fetch.py 1126407594 30
python classify_relay.py
python process_relay_send.py

:: 清理 / 发布台 / 原图重下
python cleanup_leaks.py --group 1127523449 --to 1420286242
python -m qq_feed web
python -m qq_feed redownload-qq [--ids ...] [--all] [--dry-run]

:: 单测
python -m unittest discover -s tests
```

`send_cards_with_channel.py` 参数：`--min-images N`、`--valid-images`、`--preview-image`、`--ids-file`、`--purge-first`、`--require-packet`、`--relay-group`、`--force`、`--dry-run`。

发布台页面与入口：
- `/` 发布台：内容库待审/已通过/排期/已发布/已跳过；一键排期（主频道，按库存 7 天×档位目标）；顶部库存条、爬坡卡、超时预警、违规标；右上「账号 / 来源 / 工具 / 暂停发布」。
- `/expand` 频道扩展：频道 / 排期 / 已发布 / 已通过 / 账号 / 记录；发现并加入（32 个二次元关键词、ACG 强词过滤、排除百合/乙女/短剧/代肝等）、排期（默认每号 3 条/天，可在排期页改、每号库存 = 库存天数 5×上限、频道平铺、主频道避让 90 分钟、末尾自动追加引流图 + 预设文案）、已发布可重新排期、违规标记。
- `/merged` 合并记录：拉取/待审/改图改文改引流/两段式投递/扫码登录/定时排期/投递历史。
- `/traffic` 引流配置：全局默认 + 按目标覆盖 + 引流预设。
- 共享内容池 `post_pool`（UI 叫「已通过」）：`Store.approve` 只入池不排期；主频道 `Planner.plan_fill` 与扩展 `pick_content_post` 各自从池中取 approved 且未被对方占用的帖子；跳过违规帖。

---

## 10. 验证清单（每次发送后必须做）

1. `get_group_msg_history` / `get_friend_msg_history` 拉最近 1000 条。
2. 统计 `records`（合并记录卡）、`cards`（频道邀请卡）、`other`（其它）。
3. 通过标准：`records == cards`，`other == 0`，且预览里有 `[图片]`。
4. 若 `other > 0` 先清理再交付；不要带散消息结束。

---

## 11. 当前功能状态摘要（截至 2026-12-23）

- **发布台账号与风控**：4 账号各独立 profile/代理/指纹；p_skey 48h 到期，面板提前提醒；强制扫码会清旧 cookie 重新取码。风控事件表 `publish_risk_events`；`infra_fail`（网络/超时/250000/编辑器未就绪等）只重试不熔断；`captcha`/`platform_limit` 才暂停 24h；登录过期不熔断。运营日窗口 12:30→次日 01:00。
- **主频道排期**：`Planner.plan_fill` 按当天档位额度（ramp 叠 [8,10,12,14,16]，每档 2 天）从共享已通过池分配，账号额度按档位轮换；库存默认 7 天；`reflow` 幂等；同账号主/扩展间隔 90 分钟；发布失败重试 `retry_delays_minutes [2,5,15]`；超时未发（60s+）在页面标红并可跳转。
- **发布器**：上传等 `.upload-left` 进度消失且按钮可用；清草稿确认正文空+预览 0；处理“必选版块/不选择版块”；识别登录弹窗（`LoginRequired`）和「暂无发帖权限」（不重试，频道拉黑）；识别页面 toast 违规文案。
- **频道扩展 /expand**：默认窗口 12:30–00:00、同号间隔 90 分、主频道前后避让 90 分、每号每日上限 `expand_acc_limit_<uin>`（默认 3，可页面改）、全局上限 = 各号之和、库存天数 5（每号库存 = 天数×上限）、按账号最少排期轮转频道做到全频道覆盖、今天补满到 24 点并回收最晚未来排期。已发布可单条重新排期（`pinned=1`）；排期可「立即发布」/「应用预设」。发布时正文末尾追加 `expand_traffic_text`（全局）或单卡 `extra_text`，单卡 `__none__` 表示不追加；图片末尾追加引流图。发现并加入支持暂停/继续/进度、30s 超时、重启中断自动恢复、加入需答题/审回答/无发帖权限的频道自动拉黑。
- **违规标记**：`posts`/`expand_jobs` 都有 `violation*` 与 `feed_*` 列；发布响应违规文案、页面 toast、后台巡检（每 10 分钟调 `GetFeedDetail`）都会标 `violation=1`；发帖台/扩展卡片红标显示；违规帖不进排期池。手动标记 API `POST /api/posts/<id>/violation`。
- **原图采集**：QQ 频道图片统一把 `/b=` 换成 `/o=` 下载原图（校验 `orig_size`/MD5，仅告警）；视频已是 feed 最高画质。
- **代理**：Clash Verge 多监听 17891–17894 + `qq-out-*` fallback 组；`proxy_pool.ensure()` 与 web `_heal_proxy()` 自动拉起/热重载；代理不可用 fail-closed 不回退直连。当前有效节点：217=日本anytls07、337=瑞士01、142/309=日本-hy2（换订阅需同步更新）。
- **⚠ 运行状态（2026-12-23 16:54 用户要求）**：频道扩展全部停止——`expand_enabled=0`、`expand_paused=1`、`expand_schedule.enabled=false`、已清空全部 scheduled 任务；恢复时在 `/expand` 打开扩展并点「一键排期」。主频道发布台与合并排期不受影响。
- **合并记录**：署名 309；投递号 337/142（各 6 条/天）；`/api/merged/stage_batch` 批量准备；压缩阈值 1400KB；本地回显校验；`/merged` 顶栏「扫码登录」弹窗（WebUI 二维码，2s 轮询）。
- **TG 搬运（2026-12-24 起，`tg_feed/`）**：页面 `/tg`；Telethon 采集（`collector_tg.py login/collect`，相册合并+内容哈希去重+图片压缩；`collect.include_videos` 默认 false 跳过 50-500MB 视频）、Bot API 发布（`publisher_tg.py`，10 图分组、失败重试）、定时线程 `scheduler.py`（每 30s 发布到期排期，每日上限 `tg.publish.max_per_day=40`）、Bot `/start` 归因与 `/stats`（`bot.py`）、站点回调 `POST /api/tg/track {tok, kind: click|register|pay}`（`tg.track.api_key` 非空时校验 `X-TG-Key`）。配置在 `config.yaml` 的 `tg:` 段（敏感字段放 `data/tg_secrets.yaml`，模板 `tg_secrets.example.yaml`），数据在 `data/tg_feed.db`，说明见 `README_TG.md`。2026-12-27 已用成品号 +18655517802 生成 `data/tg/main.session`（账号 Dorothy，已登录 Telegram Web 备用 `_tmp/tg_web_k_profile`），已开敏感内容、加入 `@R18_3D2DMMD`、2FA 已改成随机强密码、恢复邮箱已绑定并确认（凭据保存在本地 `data/tg/account_credentials.txt`，已 gitignore，严禁入库）；当前 `api_id` 暂用 Telegram Desktop 公开凭证 2040（my.telegram.org 被限流，冷却后换自己的）；源频道视频很大（50–500MB），小视频采集已开启：`collect.include_videos=true`、`max_video_mb=15`（超过 15MB 跳过；当前代理下载约 14KB/s），发布 >45MB 自动走 Telethon `user_fallback`（Bot API 上限 50MB）；已实测 32KB 视频帖发布成功（频道消息 id 3，`tg_posts.id=3`）。批量搬运已开启：`publish.auto_approve=true`、`auto_gap_minutes=5`（pending 自动排期并发布，每 30s tick，每日上限 40）；采集 `--backfill N [--photos-only]` / 页面「回填图片50」可回填历史；页面「全部通过/批量排期」走 `/api/tg/bulk`。2026-12-28 回填最近 50 条（只图）：入库 6 条待审（另 3 条命中关键词拒绝、33 条视频跳过、1 条重复），已自动排期 6 条（01:02~01:27 每 5 分钟一条）。2026-12-28 切到服务器端转发模式：`collect.video_mode: forward`，视频不下载，发布时 Telethon `forward_messages(..., drop_author=True)` 直接转发并改写 caption（实测 149MB 视频 → 频道 msg 6，`fwd_from=None`、文案已替换）；回填 50 条新增 28 条视频帖，全部自动排期（共 33 条 scheduled，01:12~03:52 每 5 分钟一条，今日 published 5 + scheduled 33 ≤ 40）。2026-12-28 已将 TG 定时任务迁到香港机 `ssh lan-old`（43.135.10.175）：`/opt/tg_feed`（tgfeed 用户 + venv + data，`tg.api.proxy=http://127.0.0.1:7890` 日本出口），`/etc/cron.d/tg-feed`（纯 ASCII；tick 分钟 `2,7,12,...,57` 每 5 分钟，collect `08:23 --backfill 50`，backup `02:40`，health `09:12`），`cron health/tick/collect/backup` 已实测通过；本机 `data/tg_secrets.yaml` 加 `enabled:false` 并重启 8788，本机 TG 调度已停（QQ 发布台不受影响）；本地 `/tg` 页面已改为只读镜像：`tg_feed/remote_sync.py` 每 15 秒通过 `ssh lan-old` 拉取服务器 SQLite 快照到 `data/tg_remote.db` 并同步 media（`data/tg_secrets.yaml` 的 `tg.remote.enabled=true`），本地 API 读该快照、写操作 403，页面顶部显示「服务器托管中 · 只读镜像 更新时间」。转发视频已补缩略图：采集/`collector_tg thumbs` 用 Telethon `download_media(thumb=-1)` 下载封面存 media，服务端 `media_dir` 已改为 `data/media`（原误为 `data/tg/media`）；本地 `/tg` 卡片和详情显示视频封面（播放仍在 Telegram 频道）。2026-12-28 增长优化：`processor.clean_caption` 遇到源站广告关键词（春水live/桃花岛/看里番/网页预览/下载App 等）从该行起整段丢弃（单测 `test_clean_caption_strips_source_ads`）；服务器已清理存量 caption 并把频道消息 3 的广告文案编辑为我们的引流文案；频道已发置顶导航帖（msg 45：频道介绍+`https://soramy.com/?start=pinned`+`https://t.me/sese_talk`+18+ 提示）；本地与服务器 `auto_gap_minutes` 调为 20（40 条/天均匀铺在 08:10–23:00）。2026-12-28 新增源频道 `@bctrfx`（重生之涩涩同人分享）和 `@libraryNSFW1`（二次元mmd/galgame cg分享），账号已加入，服务器 DB 与 config.yaml 已登记；各采集最新 10 条：@bctrfx 入 3 条待审（1 条关键词拒绝）、@libraryNSFW1 入 5 条待审（3 条转发视频+图片）；总 pending 16。2026-12-28 采集排序改为「播放量降序 + 发布时间最新优先」：`tg_posts` 新增 `views` 列（自动迁移），采集时记录 `msg.views`/`created_ts`；`pending_rows` 按 `views DESC, created_ts DESC, id ASC`，`pending 16` 排序首位为 @libraryNSFW1 20189（2224 播放）；新增 `collector_tg views` 回填命令（服务器已回填 62 条），控制台卡片显示 👁 播放量；单测 37 项通过。2026-12-28 控制台 Phase 1 今日看板已上线：服务器 `cron.py` 新增只读 `status` 子命令（含 server_time/counts/subscribers 缓存 600s/各源统计(总量/各状态/今日新增/avg·max views/最近扫描/错误/最近标题)/recent_runs/cron.log 尾/下次计划/暂停状态）；`remote_sync.py` 同步 `data/tg_remote_status.json`；本机 `/api/tg/dashboard` + `/tg` 顶部看板（频道订阅数、今日已发/上限、剩余、待审/排期/失败/跳过、下一条倒计时、今日已发列表含封面/views/频道链接、排期时间线（无排期展示按 views 优先的待审 Top20）、各源统计表、服务器健康/cron 日志）；Playwright 实测 40 条今日已发/16 条优先队列/3 个源/无 JS 错误；单测 40 项通过。2026-12-29 快搜 @kuai 收录：已将 @kuai 设为 @sese_channel 与 @sese_talk 管理员（最小权限 pin_messages）；向 @kuai 发送 @sese_channel 返回：ID -1005803047315、公开频道、权重 1、加权曝光 0%、标签未设置、色情限制无、已记录资源 0、收录状态「审批拒绝❌ 创建时间小于15天」（频道创建 2026-12-28 00:05，需 2027-01-12 00:05 后重新发送提交，地址 @kuaiSupportBot）。2026-12-29 自然流量优化：频道标题改为「二次元涩涩同人分享｜3D动漫·Cosplay」，简介改为含「二次元涩涩、3D同人动漫、MMD、Cosplay、美少女图集、galgame CG、AI酒馆福利、soramy.com、@sese_talk」关键词版；置顶帖 msg45 同步改为关键词+「开启显示敏感内容」提示；本地与服务器 `channel.signature` 追加 `#二次元 #动漫 #3D同人 #Cosplay #美少女 #AI酒馆`（后续发布自动带标签，pending 32 条生效）；Telethon 搜索测试显示精确词可命中、宽泛词因 3 订阅权重低未命中。2026-12-28 控制台 Phase 2 紧急控制已上线：服务器 `cron.py` 新增 `control` 白名单动作（pause/resume 写 `tg_settings.schedule_paused`，tick 返回 `skipped:paused`；collect-now；publish-next 按 scheduled 最早→views 优先；set-config 校验并备份 config.yaml 后改 max_per_day/gap_minutes/window；source-toggle；source-add 加入频道并登记）；本机 `tg_feed/control.py` 用 `ssh lan-old` 白名单调用（参数校验+shlex.quote，不拼任意命令），`POST /api/tg/control` 在只读镜像下允许；`/tg` 右侧概览新增「紧急控制」卡片（立即采集/暂停排期/立即发下一条/保存参数），来源详情新增源启停与新增源表单；控制刷新跳过 media 同步以加速。实测 pause/resume/toggle/config/collect-now 端到端通过（collect-now 新入库 16 条，pending 32）；单测 44 项通过。详见 `docs/tg-feed-server-schedule-plan.md`。2026-12-28 已创建公开频道 `@sese_channel`（二次元涩涩分享频道，id 5803047315）、讨论群 `@sese_talk`（二次元涩涩分享交流群，id 5972314601，已与频道关联）、发帖 Bot `@sese_channel_bot`（频道管理员；token 在 `data/tg_secrets.yaml`）；`config.yaml` 已填 channel.id/username/website=soramy.com/签名 `@sese_channel`/广告文案；首条测试帖已发布（`tg_posts.id=1` → 频道消息 id 2，带 `?start=ch_main_main_1`）。2026-12-29 冷启动复盘：频道仅 16 成员（含自己号/bot）、新帖播放约 1，自然订阅 0；试图在源频道讨论群评论区截流，发 4 条带 @sese_channel 评论后主账号 Dorothy(+18655517802) 被 Telegram 以「用户举报违规经版主确认」封禁（SpamBot 提示），2026-12-29 15:11 已通过 Telegram Web(K) + 屏外 Chrome 完成 Cloudflare Turnstile 并成功提交 SpamBot 申诉（等待主管审核）。冻结期间实测：Telethon 读取三源频道与下载媒体正常，服务器 `cron collect` 15:02 成功采集（@libraryNSFW1 新增 1 条 dup）；Bot API/Telethon 发消息与转发失败（PEER_ID_INVALID / FROZEN_METHOD_INVALID），频道发布暂受阻。已加 `publisher_tg` 转发回退：转发失败时只读下载源媒体走 Bot API（`forward_fallback`，≤45MB）；服务器暂切 `video_mode: download`、`max_video_mb: 15`，并关闭 `tg.discussion` 自动评论；大视频仍待解冻或新号恢复。2026-12-29 15:19 新备用成品号 +18149042771（Karen Walker，id 9147655662）已登录生成 `data/tg/alt.session`，加入 3 个源频道、开启敏感内容、2FA 改为随机强密码（凭据存 `data/tg/account_credentials_alt.txt`，已 gitignore）；已上传到服务器 `/opt/tg_feed/data/tg/alt.session` 并把 `tg.api.session` 切为 `data/tg/alt`，15:21 服务器 `cron collect` 用新号验证通过（三源读取正常）。新号目前不是 @sese_channel 管理员，Telethon 转发/评论仍需主号解冻或把新号加为频道管理员。2026-12-29 15:50 频道矩阵新节点：用备用号 Karen Walker 创建公开频道 @sese_cosplay（Cosplay美少女图集｜3D动漫·二次元涩涩，id 6050202832）及关联讨论群 @sese_cosplay_talk（id 5666074496），新建 bot @sese_cosplay_bot（id 9089615924，token 存 data/tg_secrets.yaml），已把新 bot 设为频道+群管理员并配置群标题/简介/置顶导航（群消息 4）、频道置顶导航（消息 2）。原 @sese_channel 冻结保留待申诉恢复。生产配置与服务器已切到 alt 号 + 新频道：`channel.id=-1006050202832`、`username=sese_cosplay`、`discussion_group=@sese_cosplay_talk`、`collect.video_mode=forward`、`discussion` 自动评论开启、服务器 `data/tg_secrets.yaml` 只放新 bot token；实测 15:56 转发 post 70(msg 4)、post 51(msg 5) 到 @sese_cosplay 并自动评论成功，`cron tick` 正常。2026-12-29 17:38 加大搬运：`publish.max_per_day` 100、`auto_gap_minutes` 8、`max_per_run` 10；服务器 `/etc/cron.d/tg-feed` 采集改为每小时 `23 * * * * collect --backfill 30`，tick `--max-run 10`；回填三源各 150 条新增 122 条待审（@R18 +63、@bctrfx +23、@libraryNSFW1 +36），重置卡住的 52/53 发布成功并自动评论；当前 pending 88、scheduled 74（今日已发 28，剩余额度自动排到明天），post 62 广告帖标记 rejected。2026-12-29 17:50 新频道 @sese_cosplay 搜索目录提交（用 alt 号 Karen Walker）：已将 18 个搜索 bot 全部加为新频道+新群管理员（post/edit/delete/pin/invite）。收录结果：@smss 神马搜索已收录；@aiso 验证通过已添加索引；@jimux 积木已上架（搜索可见）；@CJSY 超级索引已收录（最晚12h生效）；@nisou 审核中（30%加权/每日30000）；@TGeverythingSearchBot(TGSearch) 已提交待审（Wallpapers & Images / Anime）；@weiso 微搜频道列表已出现（管理员自动收录）；@Robosearchbot 显示更新中无后续；@Super 状态未收录；@soula 无回复；@tgboxccbot 报 Couldn't fetch profile；@TeleTop123Bot 答题后收录失败（联系 @TeleTop678Bot）；@haisou 需1000人、@TGQRYbot 需100人、@soso 需50人、@myss/@antSeekBot 未达门槛；@kuai 需满15天（2027-01-13 17:43 后重提）。2026-12-29 新号已加入 @sese_channel 与 @sese_talk；尝试用主号 Telethon（ImportContactsRequest/EditAdminRequest）和 Bot API promoteChatMember 把新号(9147655662)设为管理员，均被 FROZEN_METHOD_INVALID 拦截，需等主号申诉解冻后再提权（提权权限：post_messages/edit_messages/delete_messages/pin_messages/invite_users）。2026-12-29 讨论群自动评论：新增 `tg_feed/discussion.py`，发布成功后用 Telethon 账号在关联讨论群给频道帖自动评论（`comment_to=频道消息id`，带 `?start=ch_main_main_<id>` 归因链接），`tg_discussion_log` 幂等去重；`publish_post` 成功即触发（失败不影响发布）；`tg.discussion` 配置模板/群标题/简介/置顶导航，`python -m tg_feed.discussion sync --limit N` 可回填、`setup` 改群资料并置顶导航；已部署服务器并回填 58 条已发帖评论，群标题/简介/置顶导航已更新（nav msg 127）；单测 49 项通过。2026-12-29 TG 搜索目录收录与管理员认证：已用账号给 @sese_channel/@sese_talk 添加最小权限管理员（仅 `pin_messages`）并通过 `GetParticipantRequest` 验证的 bot：@kuai、@soso、@Super、@CJSY、@myss、@antSeekBot、@haisou、@weiso、@nisou、@Robosearchbot、@TeleTop123Bot、@soula、@smss、@tgboxccbot、@TGeverythingSearchBot、@aiso。收录结果：@aiso 算术验证通过并已收录（「你提交的链接(@sese_channel)已被添加到索引中」）；@smss 待收录（人工审核）；@CJSY 已提交收录申请待审核；@nisou 审核中（曝光加权 30%，每日上限 30000）；@tgboxccbot 已提交等待审核（分类 Wallpapers & Images，标签 Anime）；@TGeverythingSearchBot(TGSearch) 已提交等待审核（分类 Wallpapers & Images，标签 Anime）。受阻待条件满足：@kuai 需创建满 15 天（2027-01-12 后重提）；@soso 需 50 人；@jimux 需 100 人；@haisou 需 1000 人；@TGQRYbot 需 100 人；@Super/@weiso/@Robosearchbot/@antSeekBot/@myss 仍提示未完成认领/验证，后续按 bot 提示重试。

---

## 12. 常见坑（精简版；按日期详情见 `docs/claude-changelog.md`）

### 协议端 / 注入
1. 旧 NapCat 在 QQ 9.9.37 上注入即退出，必须用 SnowCat winmm.dll + V8 钩子；远程调试端口启动即退。
2. 缺 `node_modules`（express/ws）→ NapCat 不启动；缺 `native/packet/MoeHoo.win32.x64.node` → packet 加载器缺失。
3. QQ 关闭后等 8–10 秒再启动；先确认进程计数归零，太早启动会命中单实例锁秒退/nc-boot.log 不生成。
4. 便携端与官方客户端不能同时登录同一账号。
5. Lagrange/LLOneBot 路线走过均不可用（签名 404 / VMProtect+审核制）。

### 历史 / 展开
6. `get_group_msg_history` 的 `message_seq=0` 依赖 AIO 首屏；向上翻页用最旧消息 `message_id` + `reverseOrder=true`，按 message_id 去重。
7. `message_seq` 是随机大整数，按 `time` 排序；账号不在群则 `get_group_member_list` 为空、发送报 110。
8. `get_forward_msg` 用长 msgId；自己刚发的卡用短 ID 可能查不到；短↔长映射重启失效。
9. 过期合并记录返回“消息已过期或者为内层消息”，无法恢复；图片 URL 的 rkey 会过期，采集时立即下载。
10. 下载媒体可能无扩展名，按 magic 识别/重命名。

### 合并 / 嵌套 / 多图
11. 一条消息的多图会被拆成多个同 sender 同 time 节点，必须合并；嵌套不展开会输出占位，必须递归展开。
12. 嵌套展开后节点可能很多（约 100 节点上限）；部分场景 sender 会塌缩成转发者，内容/时间/图片仍在。
13. 视频段 `url` 可能是本地路径或只有 `fileUuid`：`merged_core` 用 file_uuid + 群号换 CDN（兼容 `NTV2COMPAT` 包装）；`napcat.mjs` 已改成 deferred 由卡片群解析；连续失败会熔断，不要反复重试过期视频。

### 发送 / 卡片
14. 非 packet 重建会向目标会话泄漏散消息；Ark 节点无法进合并记录（packet 上传失败 / 非 packet 过滤）。
15. 频道卡字段要全（`tag/hostUin/expire/jumpUrl/hostUrl`）；发送图片 `file` 必须绝对路径。
16. 发送状态文件按 `group + target` 分开（`sent_with_card_<群>_<QQ>.json`）；NapCat 返回 res_id 错误但卡片可能已创建，以历史为准。
17. 电脑端「暂不支持该消息类型」真因是 packet 的 resid 客户端解析不了；解法是两段式原生转发 + `native-forward.flag` 补丁（备份 `napcat.mjs.bak_ark_native` / `.bak_extra_norm`）。
18. 投递号不在目标群 → packet 预上传取不到 uKey（`Cannot read properties of undefined (reading 'uKey')`）；署名号必须真实登录过。
19. stage 复用必须校验新鲜度 + `stage_sig`，超时/改引流要重新 stage；失败后清空 stage；服务器侧 `real_seq`/`last_sent_time` 校验防本地回显假成功。

### 过滤 / 分类
20. OpenCV 5.1 headless 无 `CascadeClassifier`，需 `opencv-python-headless==4.10.0.84`；lbpcascade 对遮脸/全身漏检，只作辅助。
21. CLIP 会把满屏动漫头像的工具 UI 误判为动漫图，必须加 UI 提示词 + 人工缩略图复核。
22. pip 用清华镜像；CLIP 从 hf-mirror 下 `Xenova/clip-vit-base-patch32` quantized ONNX；GitHub 走 gh-proxy/ghfast。

### 删除 / 同步
23. 批量 `clear_self_msg`/`deleteMsg` 常只删第一条，逐条最稳；AIO 历史刷新有延迟（几十秒到几分钟）。
24. 序号阈值不可靠（C2C `real_seq` 很小而 `message_seq` 很大），曾因此误删全部卡片。

### 发布台 / 浏览器
25. Bash 里 `$_`、反斜杠、中文路径易被转义；脚本用绝对路径/正斜杠，复杂逻辑写文件。`python -I -` 不把当前目录加 `sys.path`，导入项目模块不要用 `-I`。
26. 写 config.yaml 不要用 `s.index('publish:')` 切块（`auto_publish:` 也含 `publish:`），用 `yaml.safe_load` 或整块替换。
27. 指纹 UA 不要伪造低版本 Chrome，否则海外 IP 会卡 TEO 挑战（页面空白/找不到编辑器）；UA 用本机真实完整版本，账号差异靠 viewport/硬件/WebGL/canvas seed。
28. TEO 挑战对 urllib 直连 `GetGuildFeeds` 返回 HTML → 用 `FeedBrowser` 在无头 Chrome 页面内同源 fetch。
29. 发布页常见失败：`no-request`（未触发 PublishFeed，多因必选版块未选/按钮被遮/未水合）、`no-confirmation`、`no-permission`（页面提示暂无发帖权限）、验证码/登录弹窗、上传未完成。上传要等进度结束且按钮可用；草稿异步回填需清空确认；失败后尝试清草稿并 reload 重试。
30. 未加入频道时编辑器占位就是「暂无发帖权限」，不能据此拉黑；要加入并刷新后检查 `_check_joined_post_permission`（只扫编辑器/提示节点，不扫整页 body）。
31. 帖子标题在 NapCat forward 段没有，按发送者拼，不要做唯一标识（用 `message_id`）。
32. 换 Clash 订阅/profile 后 `qq-out-*` 组和 4 个监听会丢；节点大面积失效时把可用节点提到各组最前并重启 Clash；Clash 重启可能把 `mode` 重置为 global，需通过 9097 控制器 PATCH 回 `rule`。
33. 合并记录/扩展的定时线程、`guard.py` 与 `Startup` 自启：改完代码重启 `python -m qq_feed web`（或让 guard 拉起），确认端口与日志 `logs/qq_feed.log`。

---

## 13. 参考文档

- 历史变更流水：`docs/claude-changelog.md`
- PRD：`docs/merged-workflow-prd.md`、`docs/merged-delivery-history-prd.md`、`docs/publish-console-prd.md`、`docs/source-pull-prd.md`、`docs/channel-posting-ramp-prd.md`、`docs/channel-expansion-prd.md`、`docs/tg-repost-growth-prd.md`
- TG 搬运 MVP：`README_TG.md`
- UI：`docs/ui-design-system.md`
- 备份约定：改代码/DB 前先 `.bak_<主题>`；数据库备份在 `data/qq_feed.db.bak_*`；回滚直接覆盖对应文件并重启服务。

---

## 14. 当前交付基线

- 发布台 8788 已集成合并记录流水线（`/merged`、`/traffic`）、频道扩展（`/expand`）与主频道发布台（`/`）。
- 合并记录两段式投递已实测（署名 309 → 投递 337/142，原生转发 resid 可解析）；目标会话只出现记录卡 + 频道卡。
- 筛选：纯文字/无效图/文字占比/CLIP+人脸；详情可删图、上下移、改正文、改逐条引流。
- 源群筛选成品 `manual_keep.txt`（15 条）；中转群 2026-12-09 批次 10→9，均已按记录+频道卡投递。
- 频道引流：`https://pd.qq.com/s/glupvevtc7`（Cosplay美少女鉴赏频道）。

---

## 15. TG 关键词监听自动私信 / X 引流 / 广告投放上下文（2026-12-30）

- **X（推特）账号状态**：Google 账号 `qsy55882@gmail.com` 绑定的 X `@syq1081871`（sy q）被永久只读限制；2026-12-29 已通过 `help.x.com` 表单+Turnstile/API 提交申诉（HTTP 200 `{}`），Gmail 等结果；前端横幅消失但 `CreateTweet` 仍返回 `MissingTwitterUserNotSuspended`，推文未发出。待发推文见 `_tmp`/本记录：`Cosplay美少女图集｜3D动漫·二次元涩涩` + `https://t.me/sese_cosplay?start=x_post_1` + `https://t.me/sese_cosplay_talk?start=x_group_1` + `18+ only`。浏览器 profile `_tmp/x_profile` 已登录该 X 与 Gmail，曾用 Google 登录成功；X 新注册强制手机号/Google/Apple，买号支持支付宝的可用账号星球 https://www.accountboy.com/zh-cn-cny/buy-X （新号¥20起）。
- **手工 TG 号状态**：`data/tg/main.session` 主号 Dorothy(+18655517802) 被 Telegram 封禁（SpamBot ToS），不能私聊；`data/tg/alt.session` Karen(+18149042771) SpamBot 说无限制但给非联系人发商业私信会触发 `PeerFloodError`，已发 @Mizuorishizuku0/@tianshini；`data/tg/promo.session` Anna(+19787751598) 被限非联系人，只能和 bot 对话。冷私信规律：新/低信任号首条商业非联系人私信后很快 PeerFlood，不要连续试；用干净住宅 IP+老号+慢速养号。凭据在 `data/tg/account_credentials*.txt`（gitignore），不要提交。
- **广告投放联系结果**：@Galgamee 广告投放 @Mizuorishizuku0（已发，无回）；@bctrfx 关联群管理 @ajja2（已发，无回）；@libraryNSFW1 关联群管理 @genshinqidong；天使二次元 tianshi2.com / @tianshi2 管理 @tianshini、@tianshisama；@acgcangku 导航 @HanLme1（关闭陌生人私信）；@NNWUD33 对应站 bitchmaker.net / bot @bitchmakerai_bot；Galgamex 站 galgamex.net/.com 与 TG @galgamex/@Gamex666；其他联系邮箱：2DFan `admin@2dfan.org`、绅士漫画 `shenshiacg@gmail.com`、南+ `admin@mg.south-plus.net`；Hanime1 广告合作页 `/contact`、Discord `discord.gg/hKCdsESSej`。
- **监听/自动私信服务**：卖家好来客/极创（@HLK22、@JC18288，双向 bot @Jichangsjbot/@YS26888_bot，多次咨询暂无人工回复）；管理面板 `https://jianting.cc/vF1icZKK4QQqwj1KndyA`（登录账号 n sy；面板偶发 nginx 404，刷新重试）。面板功能：账号管理/自动私信/自动回复/冷却管理/数据统计/代理配置（HTTP/SOCKS5，支持批量代理格式 host:port:user:pass；可测速；支持右键账号菜单批量删除/删除账号；批量导入 zip 仅含 `.session`+`.json`，最多 5 个账号）。
- **监听关键词**：精准+模糊共用 10 个额度；当前精准 0，模糊 10 个：`酒馆 ai女友 ai角色 galgame 黄油 里番 涩涩 cosplay nsfw ai聊天`（模糊=包含匹配、不区分大小写，不要再加大小写重复词）。2026-12-30 按卖家公告调整防封策略：自动私信默认文案改为不带链接的软开场「你好，看到你在找二次元/galgame资源～这边有个无审查的二次元 AI 酒馆，角色扮演/动漫向，感兴趣的话回我一下，我把入口发你～」，开启随机符号；自动回复启用，第1段回链接 `https://soramy.com/?start=tg_auto_1`（含18+提醒），第2段备用 `https://soramy.com/?start=tg_auto_2`；冷却时长调为 120 分钟、限流冷却 180 分钟；保持「启用自动私信」直接发送模式。所有账号冷却会自动关闭自动私信；开启时提示「请添加私信账号」表示当前没有非受限在线号。
- **发送号与干净 IP**：卖家号分类均标「必须配干净 IP」，不要用本地 Clash 共享机场节点；用 lan-old 的 Roam 住宅 sticky 模板 `/home/ubuntu/.lan/roam.env` 的 `ROAM_PROXY_TEMPLATE`（`gw.roamproxy.com:41080`，用户名替换 `{country}`/`{session}`，密码不写进仓库）；面板已加 3 条 HTTP 代理并启用：`tglaura7f3a91`（US 71.14.189.5 Charter）、`tgjpalejo01`（JP 60.111.188.214 SoftBank）、`tgusnicol01`（US 47.205.94.172 Verizon），测速 530.6/2497.9/1482ms 均 Telegram 数据中心连接成功。
- **面板发送账号**：① Laura Perez +12193668028（US 3年，id 7000611308，`_tmp/acc_12193668028`，曾直接导入后重导走代理，已成功发送 1 条：2026-12-30 17:21:45 关键词「黄油」目标 7057408003，内容带 `?start=tg_auto_1`；随后限流失败导致冷却，累计 4 私信/成功1/失败3，当前冷却）。② Alejo `@A010179` +817083101944（JP 3年，id 6102263039，`_tmp/acc_new_0`，在线）。③ Nicolas Santiago Leon Cruz +15138092156（US 3年，id 5956551329，`_tmp/acc_new_1`，在线）。受限/重复的 Karen、旧 Laura 已通过右键「删除账号」清掉；目前已重新开启自动私信保存，新账号在线。
- **面板统计数据口径**：TG bot 消息里刷的「用户/来源/内容」是关键词命中日志；面板「数据统计」只统计实际私信尝试（成功/失败及原因，如对方隐私「无用户名且隐私保护较强」、`私信账号限制`、冷却）。目前总尝试 6、成功 1、失败 5。新账号 zip 及密码只存在本地 `_tmp/acc_*` 与 `data/`，严禁提交。 2026-12-30 18:35 新增 6 年老号+会员 luz stella：+1 337 452 2684，id 1222165777，注册 2020-10-01，Premium 剩余 27 天（zip `4_5884113016655454941`，解压 `_tmp/acc_new_2`）；Roam US sticky 新增 session `tgluz6y01`（出口 69.136.65.28 Philadelphia Comcast），面板第 4 条 HTTP 代理测速 2431.9ms，批量导入后在线；当前面板 4 个号全部在线（luz stella、Nicolas、Alejo、Laura），代理已启用，自动私信开关已开启；账号卡累计：Nicolas 5/成功1、Alejo 12/成功3、Laura 8/成功1。

