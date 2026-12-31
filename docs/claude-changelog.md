# CLAUDE.md 详细变更记录归档（2026-12-13 → 2026-12-23）

> 从 `CLAUDE.md` 第 11 节拆出的按日期流水记录，原文保留，仅作历史排查参考。
> 当前操作规则、架构摘要与踩坑索引见 `CLAUDE.md`。

---

## 11.9 合并记录定时排期（2026-12-13）

- `qq_feed/merged_sched.py`：常驻线程，启动 20s 后每 30s 检查一次。
- **仅当日上限覆盖（2026-12-18）**：`merged_sched.cfg_of` 支持 settings
  `sched_max_day_<uin> = "YYYY-MM-DD:N"`，只有当天生效、次日自动失效回落到 `sched_max_<uin>`。
  12-18 当天 337/142 设成 `2026-12-18:8`（6→8，仅今天），并重置下轮时间；21:08/21:09 两号各
  自动投递第 7 条（record=2、record=5，`merged_deliveries.source='auto'` 正常写入），
  `today=7/8`，下轮 22:34/22:47 可再各发 1 条到 8/8；
  **21:27 用户要求取消今天的排期、明天照常**：已把两号 `merged_sched_next_*` 改到
  `2026-12-19 12:30:05`，并删除 `sched_max_day_*` 覆盖（回到每号 6 条/天）；12-19 12:30 起恢复。
  12-19 起自动回到 6。
- **每号每日上限（2026-12-17）**：由 4 调到 6（`config.yaml` `merged.schedule.max_per_day: 6`、
  `merged_sched.DEFAULTS.max_per_day=6`，并在 settings 写入 `sched_max_3372543343=6` /
  `sched_max_1420286242=6`；142 原本已因旧上限把 `merged_sched_next_1420286242` 推到次日，
  已重置为当前时间）。实测 18:45/18:46 两号各自动投递一条（#185、#193），`today/max` 正常按 6 计。
- **引流配置页滚动 + 复用已有暂存节点不生效（2026-12-19 修）**：
  - `/traffic` 不能滚动：`style.css` 的 `html,body{height:100%} body{height:100vh;overflow:hidden}`
    被继承导致内容超出不可滚；`traffic.html` 覆盖 `html/body { height:auto; overflow-y:auto; display:block }`
    后实测 1280x720 下 scrollHeight=1808，可滚到 1088。
  - 保存新引流预设并「应用到全局默认」后，下一条合并消息仍是旧引流：旧暂存节点
    （`stage_t0/stage_count/stage_attr`）在复用记录再投递时被 `send_by_ids` 直接转发，
    里面还是当初（12-13）生成的旧 footer/链接。修复：`merged_records` 新增 `stage_sig`，
    `_send_one` 用当前 `traffic`（header/footer/links/card/send_card/署名）算 sha1 前 16 位，
    与 `stage_sig` 不一致就重新 stage；PATCH 改内容/引流仍清空 stage。实测 17:58 自动投递
    record=245 → 227839904（msg 1128717493）展开后最后节点为
    `【定制你的专属AI聊天女友🥵🥵🥵】\nsoramy。c删o中sam文`，新引流已生效。
    备份 `traffic.html.bak_scroll`、`merged_store.py.bak_stagesig`、`merged_web.py.bak_stagesig`。
- **引流预设（2026-12-18）**：表 `traffic_presets`（name 唯一，存 header_text/footer_text/
  links_json/card_json/send_card）；`merged_store.list_presets/get_preset/save_preset/delete_preset`；
  API：`GET /api/merged/traffic` 返回 `presets`，`POST /api/merged/traffic/presets`
  （body 带 id 更新，不带 id 同名覆盖/新建），`POST /api/merged/traffic/presets/<id>/delete`。
  `/traffic` 页新增「引流预设」卡片：保存当前全局配置为预设、载入到全局表单、一键应用到全局默认、
  删除；「按目标覆盖」卡片可用预设一键写成当前目标覆盖。`/merged` 详情面板也加载预设下拉，
  「套用预设」把 header/footer/links 填进当前记录。预设只存模板，不改全局配置。
- **投递历史 + 防重复排期（2026-12-18，PRD `docs/merged-delivery-history-prd.md`）**：
  - 新表 `merged_deliveries`（record_id/target_type/target_id/account_uin/msg_id/sent_at/source），
    append-only，每次成功投递（auto/manual/resend）写一行；成功后 `merged_records` 保持
    `status='approved'` 留在可投递池，`sent_at/sent_msg_id/target_id/sent_by` 存最近一次兼容字段。
  - `ensure_schema` 幂等回填旧 `status='sent'` 行（source='backfill'，写入
    `settings.merged_deliveries_backfill_v1=1`）并把它们改回 `approved`；已实测回填 49 条群投递 +
    5 条 self。`counts.sent` 与 `GET /api/merged/records?status=sent` 改为按投递历史虚拟筛选。
  - 排期选记录（`merged_sched.pick_record_id`）：已投递群数升序 → 群投递最近时间升序（从未发过最前）→ id。
  - 选群（`pick_group_for_record`）：按游标轮换顺序优先没发过的群；全发过则选该记录最久没发过的群。
  - 手动投递已发过的群：详情里 `deliveries` 聚合展示（群名/群号/人数/次数/最近时间/账号），
    前端 confirm 提示次数与最近时间仍可发；成功追加 manual 行。
  - 展示：`/api/merged/records/<id>` 增加 `deliveries/delivery_count/delivery_group_count/last_delivery_at`；
    列表卡片「已发 N 群」；`/api/merged/state` groups 与 `/api/merged/targets` 增加
    `delivered_records/last_delivered_at`（`/merged` 排期群列表、`/traffic` 目标列表显示「已收 N 条」）。
  - 今日条数 `_today_count` 改按 `merged_deliveries`（target_type='group'）统计。
  - **便携 QQ 142 掉快速登录（2026-12-19）**：`GetQuickLoginList` 里 1420286242 消失，
    排期切号启动 `QQ.exe -q 1420286242` 停在扫码页、3001 不上线，142 全天 0 成功；且每次排期
    重试 `napcat.start` 会 taskkill QQ 使旧二维码失效。处理：临时把两号 `merged_sched_next_*`
    推到 +1h、手动启动一个 QQ 142 实例，用 SnowCat WebUI（`:6099/api`，
    `sha256(webui_token+'.napcat')` 登录）调 `/QQLogin/GetQQLoginQrcode` 取码并用 segno 生成
    `downloads/qq_142_login_qr.png` 扫码；17:45:55 142 成功投递 record=13 →
    1107533532（msg 2096723413，`source=auto`）；重启 QQ `-q 1420286242` 验证 1s 快速登录成功，
    切号恢复正常。以后遇到「投递号切不过去 + 启动即退出/等待超时」先查 WebUI `GetQuickLoginList`。
  - 单测 `tests/test_merged_deliveries.py`；DB 备份 `data/qq_feed.db.bak_delivery`；
    代码备份 `qq_feed/merged_{store,web,sched}.py.bak_delivery`、`static/merged.js.bak_delivery`、
    `static/traffic.js.bak_delivery`。
- 内容：`status='approved'` 的合并记录，按 id 从旧到新逐条；
- 目标：投递号名下**未被禁用**的群（`disabled_groups_<uin>` 排除），按人数从高到低排序，
  用 `merged_sched_cursor_<uin>` 做轮换，每轮一个群；
- 节奏：`merged.schedule` 的 gap_minutes ± jitter_minutes，限定 window，每天 max_per_day 条；
  窗口外自动顺延到下一个窗口起点（不再额外加 gap）；
- **窗口已改为 12:30–23:00（2026-12-14，配合每天 12 点后开机）**：settings 里
  `sched_win_start_<uin>` / `sched_win_end_<uin>`（337/142 各一份）+ config.yaml
  `merged.schedule.window` 都改了；页面保存参数写同一组 settings。
- **拉取强度加深（2026-12-14）**：quick 50×2/30 卡、standard 100×10/80 卡、
  deep 100×30/240 卡、full 100×80/600 卡；自定义上限 pages≤300、cap≤800；
  重拉查找卡片 pages=300、总耗时上限 180s。翻页/展开/视频解析的限速仍保留。
- **自动过滤网站链接（2026-12-15）**：`merged_core.strip_traffic()` 新增
  `_URL_RE` + `clean_text_links()`：文本段里的 `http(s)://`、`www.`、裸域名
  （`link3.cc/xxx`、`qm.qq.com/q/...`、`9.acfan.com` 等带常见 TLD 的）、邮箱
  一律删掉，普通文字保留；删完无文字的段丢弃。`json/xml/ark/share/link/miniapp`
  段整段丢；含 `TRAFFIC_TEXT_BAD`（频道/加群/关注等）的文本段整段丢。
  - 入库（`_ingest_cards`）、重拉（`_do_refetch_inner`）、投递（`build_nodes`
    开头再跑一次 `strip_traffic`）三处都会过滤；已对非 sent 存量记录跑过一次清理。
- **详情页删除单条消息（2026-12-15）**：`merged.js` 每个 `.m-node` 头部加
  「删除这条消息」按钮，`confirm` 后 `current.nodes.splice(ni,1)` 并重渲染，
  点「保存修改」/通过/投递时随 `nodes` 一起 PATCH 落库（`images_json` 同步重算）。
- 只用 `merged.schedule.uin`（当前 3372543343）；投递仍走两段式（309 署名 → 337 转发），
  `stage_to` 固定等于投递号，所以要保证 309 ↔ 投递号是好友；
- 开关：设置项 `merged_sched_enabled`，页面顶栏「开启/暂停排期」按钮；
- 干跑：设置 `merged_sched_dry=1` 只记录不发送（`merged_sched_last_msg` 里看结果）；
- 状态：`GET /api/merged/state` 的 `schedule` 字段（下次时间、目标群、今日条数、游标）；
- 手动投递会写 `merged_last_activity`，排期在 2 分钟内不会抢跑。
- 页面 `/merged` 2026-12-13 改版：沿用发布台同一套「自然有机风」（大地色 --bark/--cream/--sage、
  纸纹、28px 大圆角、pill 按钮、衬线标题），左内容 + 右排期两栏，顶栏导航 + NapCat 控制；
  `.m-btn/.m-tab/.m-input` 等旧类名保留同风格兼容样式，JS 生成的按钮无需改。
- 排期面板显示「下一条要发的内容」（缩略图+发送者+条数+队列数）和「最近已发」
  （缩略图+发送者+记录号+图数+目标群+时间），即发了哪条内容一目了然。
- 页面 `/merged` 顶部「定时排期」卡片：
  - 状态行：开关、投递号、下轮时间、当前目标群、今日条数、可用群数；
  - 参数行：间隔/抖动/窗口/每日上限可改，`保存参数` 写 settings（`sched_gap`/`sched_jitter`/
    `sched_win_start`/`sched_win_end`/`sched_max`），不用重启；
  - 群列表：按轮换顺序显示，`本轮` 标记当前群，点任意群直接把游标移过去；
  - 按钮：`暂停/开启排期`、`立即投一条`（force tick，跳过时间窗口，仍受每日上限约束）、
    `跳过本群`、`游标归零`；
  - 每 20 秒自动刷新状态（`GET /api/merged/schedule`）。
- **视频段显示（2026-12-14 修）**：NapCat 的视频段 `url` 是本地路径
  （`...\nt_data\Video\...\xxx.mp4`），不是 http；旧 `download_media()` 只处理
  http，导致视频没进 `data/media`、`local_path` 为空、发布台拿不到 `media_url`。
  现在抓到视频会硬链/复制到 `data/media/<card_msg_id>/` 再写 `local_path`；
  `_record_json` 照常生成 `/media/...`，页面 `<video>` 可播（`/media` 支持 Range）。
  已被 QQ 清理的旧视频显示「视频不可用（源文件已被 QQ 清理）」；列表缩略图显示
  「▶ 视频 ×N」。`seg_for_send` 也改为优先用本地副本，避免发送时原路径失效。
- **拉取必得视频（2026-12-14 验收项）**：NapCat 视频段在本地缓存缺失时只有
  `fileUuid`，OneBot 的 `peerUid` 对转发节点是发送者 uid，直接调
  `getVideoUrlPacket` 报 `invalid uint 32: NaN`。解决办法：
  1. `napcat.mjs`（备份 `napcat.mjs.bak_video_diag`）两处补丁：
     - `videoElement` 返回的 data 里追加 `file_uuid / url_err / peer_uid /
       chat_type / msg_id / parent_msg_ids / element_id`；
     - `nc_get_rkey` 扩展：传 `peer_uid + file_uuid` 调
       `FileApi.getVideoUrlPacket`；传 `msg_id + element_id + chat_type` 调
       `FileApi.getVideoUrl`。改完必须重启便携 QQ（`napcat.start`）才生效。
  2. `merged_core.resolve_video_urls()`：用 `file_uuid` + 卡片所在群号换 CDN
     地址；兼容老视频的 `NTV2COMPAT.xxx` 包装（`_compat_uuids()` 拆出内层
     protobuf field3 的真实 fileUuid）。
  3. `download_media(nodes, dir, ob=..., peers=[...])`：本地文件在 → 复制；
     不在 → 换 CDN 地址下载（多候选依次试，校验不是图片）。`_ingest_cards`
     和 `_do_refetch_inner` 都已传入 `ob` 与群号列表（来源群、中转群、配置源群）。
  4. 实测：130 个视频恢复 123 个；#7/#125/#127/#128/#137/#143/#144/#151/#152
     全量恢复（含 NTV2COMPAT 的 #27/#159）。剩余 7 个是服务端过期：
     `#70/#71/#75`（12-03 源群，CDN 404 / packet 异常）、`#118`（11-27，premature EOF）。
  - 注意：`video-url-get` 资源连续失败约 20 次会被 NapCat 熔断 15 分钟，熔断期间
    换 URL 报 `Cannot read properties of undefined (reading 'info')`；重启便携 QQ
    可清掉。不要反复重试已过期很久的视频。
- **重拉媒体**：详情面板新增「重拉媒体」按钮，对应
  `POST /api/merged/records/<id>/refetch`。`core.find_card()` 按 `card_msg_id`
  在来源群历史里找回卡片（短 id 失效也能按 message_id 匹配），拿 forward resid
  重新展开、`download_media()` 重下媒体、更新 `nodes_json/images_json`。
  实测记录 127/128 能重拉到 14/13 节点、13 个视频段，但源文件已被 QQ 删除，
  `playable=0`；想恢复字节需要先在 QQ 客户端打开该卡片触发重新下载，再点重拉。


### 11.9.1 合并记录今日一条没发 + 超时未发警告 + 优先已通过（2026-12-22 晚）

- **现象**：`/merged` 今日 `today=0`，`merged_sched` 每 ~12 分钟重复 `337 排期投递 record=11 -> 菲比教` / `142 排期投递 record=25 -> 鸣潮交流群`，全部失败；状态 `last_error=切换到署名号 3092213701 失败：等待超时：get_login_info ... WinError 10061`。
- **根因**：两段式投递的署名号 `3092213701` 便携 QQ 掉登录，停在扫码页（`vendor/snowcat/qqportable/cache/qrcode.png`，`nc-boot.log` 20:41:13 注入成功但 3001 未监听）。`napcat.start()` 每次排期重试都先 `taskkill QQ.exe` 再 `QQ.exe -q 3092213701`，导致二维码反复刷新；`merged_sched` 只记录 `last_error`，页面没有超时未发警告。
- **修复**：
  - `qq_feed/napcat.py`：`start()` 若发现 QQ 已以 `-q <目标uin>` 运行但未上线（等待扫码），不再 `taskkill` 重建，而是轮询等待扫码（最多 wait 秒）；避免刷新二维码。
  - `qq_feed/merged_sched.py`：
    - 优先级 `_RECORD_ORDER_SQL` 改为「未发过任何群 → 已发群数少 → `reviewed_at DESC, id DESC`」，对齐 `/merged` 已通过列表，新通过的合并消息优先投递（当前下一条 337=#431、142=#420）。
    - 新增 `merged_sched_fail_since_<uin>`：失败时首次写入、成功/重新开启时清空；`snapshot()` 返回 `overdue/overdue_kind/overdue_since/overdue_seconds/overdue_grace_seconds`（窗口内且今日未满额：有 `last_error` 或 `next_at` 过期 180s 即 `overdue=true`）。
  - `qq_feed/static/merged.html` + `merged.js`：页面顶部新增 `#mergedOverdueAlert`（复用 `.overdue-alert` 样式）显示「⏰ 合并记录排期超时未发：已超时 X 分钟（今日 0/6 条）｜下一条 #431 …｜目标群｜下一轮｜原因」；NapCat 未上线时顶栏提示「QQ 已启动但未登录（可能需要扫码）」。
- **验证**：代码已重启加载（PID 变更）；`/api/merged/schedule?uin=3372543343` 返回 `overdue=true, overdue_kind=error, next_record.id=431`，142=`#420`；Playwright 页面实测 `#mergedOverdueAlert` 可见、文本正确、无 JS 报错（截图 `logs/merged_overdue_ui.png`）；`tests.test_merged_deliveries` 新增 2 项（最新通过优先、overdue 快照/失败时间写入与成功清理）全过。
- **20:50/20:52 实际没发成功（本地回显）**：`merged_web._send_one` 的 `need_stage` 之前只看 `stage_t0/stage_count/stage_attr/stage_sig`；431/420 的 `stage_sig=b4daebf378db313b` 与当时一致，于是跳过重新准备，复用了 12-21 的旧暂存节点（`logs/merged_timing.log` 当天两条都没有 `stage` 字段）。NapCat `send_group_forward_msg` 返回的是本地回显 msg（1193998707 / 2127977781），但 `real_seq` 与旧消息重复、`get_group_member_info.last_sent_time` 未更新，142 的卡片在 337 视角的 `1107533532` 历史里完全不存在。已删除两条假 `merged_deliveries`（91/92），把 431/420 恢复为 approved 并清空 stage 字段。
- **修复（2026-12-22 晚）**：
  - `qq_feed/merged_web.py`：新增 `_STAGE_MAX_AGE_SECONDS=3600`、`_stage_fresh()`；`need_stage` 要求暂存未过期（-120s~1h）且 `stage_attr`、`stage_sig` 全部匹配，`resend` 强制重新准备；`_stage_batch` 同步写 `stage_attr/stage_attr_nick/stage_sig`。发送前先在投递号视角读取群历史最大 `real_seq` 与成员 `last_sent_time`。
  - `qq_feed/merged_core.py`：新增 `send_channel_card()`、`group_recent_max_real_seq()`、`group_member_last_sent()`、`verify_group_forward()`；`send_by_ids(..., send_card=False)` 先只发合并转发卡，校验通过才发频道卡；校验规则为「新卡 `real_seq` > 发送前最大 `real_seq` 且不与其他消息重复」或「服务器侧 `last_sent_time` 增长」；本地回显（如 20:50/20:52 两条）会被拒绝并清空 stage，不再写成功。转发尝试后无论是否成功都清空 `stage_t0/stage_count/stage_sig`，禁止复用旧暂存节点。
  - `qq_feed/napcat.py`：新增 `_webui_quick_uins()`（WebUI `/api/auth/login` + `/QQLogin/GetQuickLoginList`），`start()` 切换账号前若目标不在快速登录列表则立即失败（避免两轮 50s 超时并刷掉二维码）；`allow_qr=True` 供人工扫码保留进程。
  - `qq_feed/merged_core.py`（压缩修复）：新增 `prepare_stage_media()` / `_compress_image_jpeg()`，`build_nodes()` 对合并后「单节点图片总大小 > 1.8MB」的节点生成压缩 JPEG 副本（不改原文件）。实测 431 节点0 3.18MB、420 节点0 3.41MB 时 NapCat `multiForwardMsgWithComment` 只返回本地回显（`real_seq` 不前进、`last_sent_time` 不更新）；压缩后同一批节点可真实送达。单节点/小节点或旧的小消息（如 record 6 的 308173116）不受影响。
  - 单测 `tests/test_merged_stage.py` 9 项：stage 过期/签名/属性、real_seq 校验、本地回显拒绝、`last_sent_time` 兜底、延迟频道卡、超大图片节点压缩；`tests.test_merged_stage` + `tests.test_merged_deliveries` 15 项通过。
- **309 恢复与重发结果（2026-12-22 21:46–21:47）**：用户扫码登录 309（有效 QR 后 quick list 恢复 309）；`_tmp/resend_309_watch.py` 检测上线后自动暂存。首次未压缩仍被 `verify_group_forward` 判本地回显（431 real_seq=124857、420 real_seq=902 均等于 before_max）；加入图片压缩后经 API 重发成功：
  - 420 → 142 → 鸣潮交流群(1107533532)：发送号视角 msg 724422616、337 视角 msg 534311977，群时间 21:46:25，real_seq 911，4 节点（20+1 图，署名 309），`last_sent_time(142)=21:46:25`；delivery #93（source=resend）。
  - 431 → 337 → 菲比教(1093519366)：发送号 msg 1199868997，群时间 21:47:23，real_seq 124868，`get_forward_msg(resid)` 可展开 5 节点（3+6+7+6 图 + 文案，署名 309），`last_sent_time(337)=21:47:23`；delivery #94（source=resend）。
  - `merged_sched_last_337/142` 已更新为 21:47:35 / 21:46:37；今日 1 条/账号；`downloads/qq_309_login_qr.png` 为最后一次有效二维码。
- 排查期间在消息中转群 `1126407594` 用 337 发过 7 张测试合并卡（21:29–21:36，超过 2 分钟 `delete_msg` 撤回被 QQ 拒绝），后续人工清理；其他群无测试消息。临时开启的 `fileLog` 已恢复 false（`napcat_*.json`），`napcat_protocol_*.json` 误加字段已移除。
- **压缩加速 + 自动排期续发（2026-12-22 21:49–21:58）**：
  - `prepare_stage_media()` 改为先查缓存命中再打开图片、JPEG 用 `Image.draft` 降采样解码、4 线程并行、按图片数选择起始档（≤4 张 1600/86，5–9 张 1400/82，≥10 张 1200/80，逐档下降）；缓存目录 `%TEMP%\qq_feed_send_media`。已预热 406/419/420，单节点压缩从 133s 级别降到 <1s；406 节点1 3.18MB→0.26MB，419 节点0 56.04MB→1.46MB，420 节点0 3.41MB→1.26MB。
  - `napcat.start()` 重试 3 次（延时 2/8/12s），启动后 6s 内检查 `nc-boot.log` 是否含 `napcat imported ok`，注入未生效立刻重试不再死等 50s；已存在 `-q <目标uin>` 进程处于二维码等待时，仅当日志含 `napcat imported ok` 才继续等待，否则走 kill+重启，避免无注入僵尸进程永久卡住。
  - 实测 `POST /api/merged/schedule/run` 自动排期续发：记录 406 → 337 → 姚努力的奇妙小屋(197758743) 21:56:31（msg 1167115002，source=auto，delivery #95）；记录 419 → 142 → 鸣潮交流群(1139539507) 21:57:46（msg 1291192423，source=auto，delivery #96）。
  - 最终状态：337/142 各 `today=2`、`overdue=false`、`last_error=""`，下次 `12-23 12:30`；当天自动/手动共 4 条（431、420、406、419），当前在线 1420286242。
- 备份：`qq_feed/merged_web.py.bak_stagefix`、`qq_feed/merged_core.py.bak_stagefix`、`qq_feed/merged_core.py.bak_compress`、`qq_feed/merged_core.py.bak_compress2`、`qq_feed/napcat.py.bak_quickcheck`、`qq_feed/napcat.py.bak_retryfix`、`qq_feed/napcat.py.bak_branchfix`、`data/qq_feed.db.bak_stagefix_20261222`、`qq_feed/napcat.py.bak_qrkeep`；`qq_feed/merged_sched.py.bak_mergedwarn`、`qq_feed/static/merged.{html,js}.bak_warn`、`tests/test_merged_deliveries.py.bak_warn`。
---

## 11.10 频道发帖每日 8 条（2026-12-13 重写）

- 目标：**每天总共 8 条**（`publish.daily_target: 8`），实际执行 = min(8, 各启用账号
  `max_per_day` 之和)。当前 4 个账号各 2 条：2175075194 / 3372543343 / 1420286242 /
  3092213701，合计正好 8。加/减账号时要么改 `max_per_day` 让合计 ≥8，要么改
  `daily_target`。
- 旧实现为什么漏发、到不了 8：
  1. `plan_spread` 每天**随机空掉 0~2 个槽**（`random < 0.12`），主动少发；
  2. 排期只在审批时铺一次，按整天窗口均匀分槽；中午 12 点后开机，上午的槽
     直接 `t <= now -> continue` 丢掉；
  3. `stale_grace_minutes: 45` + `catch_up_overdue` 把错过 45 分钟的排期整条
     推到未来几天，当天永远补不满；
  4. 发布失败（发表按钮 30s 超时）直接 `mark_failed(retry=False)`，永久丢弃；
  5. 每日总容量 = 各账号上限之和 = 2+2+2+1 = 7 < 8。
- 现在的行为（`qq_feed/planner.py`）：
  - `Planner.reflow()`：按「`daily_target` - 当天已发」算当天还差几条，把队列里
    最早的帖子压进 `max(窗口开始, 现在+2分钟)` 到 23:00 的剩余时间；当天装不下
    的顺延到明天，当天不够就从后面几天拉过来补满；
  - 开机（web 启动）无条件 `reflow()`；调度线程每 15 秒发现「逾期超过 5 分钟」
    的排期就压缩重排；当天没有待发排期但还没到目标时，从后面几天拉一条补位；
  - 账号按当天用量轮转，同号两条之间满足自己的 `gap_minutes`；
  - 发布失败按 `retry_max`/`retry_delay_minutes` 重试；彻底失败后 `reflow()` 从
    后续队列补位，当天条数不减；
  - 重复调用 `reflow()` 是幂等的：时间变化 <60 秒不写库，不会把排期越推越远。
- 验证：`GET /api/state` 看 `daily_target` / `today_published` / `today_planned`
  / `next_due`；DB 里 `SELECT substr(scheduled_at,1,10), COUNT(*) FROM posts
  WHERE status='scheduled' GROUP BY 1` 应每天 8 条（当天含已发）。

### 11.10.1 登录态持久化 + 掉线提醒（2026-12-14）

- **cookie 落盘**：`qq_feed/browser.py` 新增 `save_auth()/restore_auth()`，
  登录态除 Chromium profile 外再存一份 `data/auth/<uin>.json`（qq.com 域 cookie，
  session cookie 补 180 天有效期）。每次 `launch()` 先注入，解决 Chromium 关闭时
  丢弃 session cookie 导致的“关机就掉登录”。
  - 保存时机：扫码成功、登录检测成功、发布成功、删除前检测成功；
  - 注入时机：每次 launch（含扫码登录用的空 profile）。
  - 验证：用空 profile + `uin=<已有 auth 的号>` 启动，`session_state` 直接是 `in`。
  - **实测有效期：扫码后固定 48 小时**（`p_skey`/`p_uin`/`pt4_token` 一起到期，
    访问页面不会续期；例如 12-14 15:15 扫码 → 12-16 15:15 到期）。到点必须重扫，
    浏览器侧无法延长（没有 `skey`/clientkey 可换新 p_skey）。
  - 面板会在剩余不足 `login.expire_warn_hours`（默认 12 小时）时显示橙色
    「登录票据将在 N 小时后过期」+「去扫码」；`/api/state` 的
    `accounts[].auth_hours_left`、`login_expiring` 可查。
  - 按每天开机 10 小时算，一次扫码约能撑 4~5 次开机；建议每 2 天扫一次，
    或每天开机顺手扫一次（每次扫码重置 48 小时，等于永不过期）。
- **掉线判定分三态**：`browser.session_state()` → `in/out/unknown`。
  - `out`：页面出现 `.app-login__button`，才写 `login_<uin>=0`；
  - `unknown`：开机网络没起来/卡校验页，不写 0、不计失败，稍后重试；
  - 开机后登录检测延后 60 秒；全部 unknown 时 3 分钟重试。
- **全部账号掉线时调度器暂停**：排期冻结不后移；登录恢复后清掉登录类 attempts
  并 `reflow()` 补满当天条数。避免“1 点的帖子被一路推到晚上”。
- **面板提醒**（`static/app.js` / `style.css`）：
  - 任一启用账号 `login_ok=false` → 顶部红色 banner 列出掉线账号 + 「去扫码」按钮
    （直接打开该号二维码）；
  - 顶栏「账号状态」变红并显示 `N/M 已登录 · K 个掉线`，带呼吸动画；
  - 新掉线时 toast + 浏览器桌面通知（点过一次「账号」按钮会申请通知权限）；
  - 账号弹窗里掉线行红底高亮，行内「扫码」直接重登。
- `login.check_hours` 已从 6 调到 2，掉线最迟 2 小时内暴露。
- **扫码强制续期（2026-12-18 修）**：票据到期前点「扫码」旧逻辑发现本地还有
  `skey/p_skey` 就直接返回「已是登录态，无需扫码」，无法续期。现在 `LoginSession(force=True)`
  会先 `ctx.clear_cookies()` 清掉旧 cookie、清 localStorage/sessionStorage 并刷新登录页，
  再点登录、截二维码等待新扫码；成功后 `save_auth()` 用新 cookie 覆盖 `data/auth/<uin>.json`
  （新 `p_skey` 重新计 48h）。`POST /api/login/start` 默认 `force=true`；
  扫码中途取消不会动 `data/auth/<uin>.json`，下次启动仍自动注入旧票据。
  实测 309 点强制扫码 40s 内出现二维码（`iframe:#qrlogin_img`，4146 bytes），取消后
  `check_login` 仍为已登录。前端无二维码时显示“正在获取二维码…”，有码后提示扫码。

## 11.10.2 发帖扩容 / 爬坡 / 风控熔断 / 代理+指纹隔离（2026-12-15）

> PRD：`docs/channel-posting-ramp-prd.md`；单测：`tests/test_publish_ramp.py`
> 运行：`python -m unittest tests.test_publish_ramp -v`

- **运营日口径**（`qq_feed/opday.py`）：window `12:30 → 次日 01:00`，00:00–01:00 属于前一天；
  `Store.count_today/count_day`、`Planner._published/_total/_usage`、`accounts.rank/pick_for_day/stats`、
  `web.state` 的今日统计全部改成时间区间 `[D 12:30, D+1 01:00)`；不再用 `LIKE '日期%'`。
- **目标与档位**：4 个账号 `max_per_day: 4`；`publish.daily_target: 16`；
  `publish.ramp: {enabled:true, stages:[8,10,12,14,16], days_per_stage:2, pause_hours:24}`。
  有效日目标 = 当前档位 target（`ramp.effective_target` 被 `Planner` 读取）。
- **爬坡状态机**（`qq_feed/ramp.py`，settings `publish_ramp` JSON）：
  - 每档满 2 个「有发布产出的运营日」且期间无风控事件自动 +1 档（调度线程每 15s 调 `tick_advance`，晋级后 `reflow()`）；
  - 关机/无发布的运营日不计；库存 <1.5 天只提示，晋级看天数；
  - 面板按钮 / API：`GET /api/publish/ramp`、`POST /api/publish/ramp/{advance,rollback,resume,reset}`。
- **风控事件与熔断**（表 `publish_risk_events`，settings `publish_pause_until`）：
  - 信号：`publish_fail`（同一运营日 ≥2 次）、`login_out` / `captcha` / `platform_limit`（单次）；
    网络类（ERR_INTERNET_DISCONNECTED、页面未就绪、浏览器启动失败）不计；
  - `publish_post` 新增 `RiskBlocked` + `detect_challenge()`（验证码/滑块/安全验证/操作频繁/captcha 选择器）；
  - 触发：回退一档 + `publish_pause_until = now + 24h` + `hold=true`；调度线程暂停期间冻结排期不重排；
    暂停到期恢复回退后的档位，但不会自动继续爬坡，需人工点「继续爬坡」（清 hold、重置 2 天观察期）；
  - 同类同账号 10 分钟内去重；暂停中不再累计事件；
  - 面板顶部 `#ramp-card` 显示档位/观察进度/库存/最近风控；红色 banner 显示熔断暂停与恢复时间。
- **代理隔离**（`browser.parse_proxy/tcp_check_proxy/probe_egress`）：
  - `data/accounts.yaml` / `config.yaml` 每个账号有 `proxy`（`http://127.0.0.1:7891` 或
    `socks5://user:pass@host:port`）与可选 `proxy_expected_ip`；当前均留空 = 直连；
  - 有代理时 Playwright 走该代理、不加 `--no-proxy-server`、加 WebRTC 禁止非代理 UDP；
  - 发布/检测/扫码/删除前先 TCP 探活，不可用则该号跳过（fail-closed，绝不回退直连），
    状态写 settings `publish_proxy_status`；
  - `POST /api/publish/proxy_check {"uin":...}` 用该号代理+指纹起浏览器访问 ipify 核对出口 IP。
  - **面板直接改代理（2026-12-15）**：账号弹窗每行有代理输入框 + 「保存」「测试」按钮，
    顶部「批量填代理」可一次粘贴 4 行（`QQ号 代理地址 [期望IP]`，纯代理行按账号顺序），
    另有「清空全部代理（恢复直连）」；写入 `data/proxies.json` 覆盖 yaml，
    `config.accounts()` 每次读取时合并，保存即生效不用重启。
    API：`POST /api/accounts/proxy`、`POST /api/accounts/proxy_batch`、`POST /api/accounts/proxy_clear`。
  - **本机已配好的 4 个出口（2026-12-15，Clash Verge 多监听）**：
    在「飞狗」profile 的专属 merge `profiles/m8zlePLCamsp.yaml`（备份 `.bak`；同时保留原有
    `ofm-lb-in` 7898 监听；全局 `Merge.yaml` 已恢复原样，切订阅不受影响）里加了 4 个 mixed 监听，
    每个绑定「飞狗」profile 的一个节点，Clash Verge 重启会自动重建（已验证）：
    | 监听 | 账号 | 节点 | 出口 IP |
    |---|---|---|---|
    | 127.0.0.1:17891 | 2175075194 | 🇭🇰 香港Anytls 05 | 209.9.201.38 |
    | 127.0.0.1:17892 | 3372543343 | 🇰🇷 韩国 家宽 01 | 115.21.54.209 |
    | 127.0.0.1:17893 | 1420286242 | 🇨🇳 台湾Hinet-03 | 1.162.44.158 |
    | 127.0.0.1:17894 | 3092213701 | 🇯🇵 日本-hy2 02 | 18.179.9.60 |
    已通过 `data/proxies.json` 绑定到四个账号并跑了 `proxy_check` 全部 ok；四个出口访问
    pd.qq.com 均 200，登录态 in、无验证码。开机自启用 `qq_clash_startup.vbs`
    （Startup\clash_verge_qqproxy.vbs，Verge 自身 auto_launch=false）。
    注意：listeners 引用的是「飞狗」profile 的节点名，换订阅/换 profile 要同步改 Merge.yaml；
    节点失效时改 Merge.yaml 换节点（或编辑 clash-verge.yaml 后 `PUT /configs?force=true` 热重载）。
  - **节点故障自动切换 + 重连（2026-12-15）**：
    - `profiles/gAtsDMkdXURm.yaml`（groups 增强，备份 `.bak2`）追加 4 个 `fallback` 组
      `qq-out-<uin>`，每组 4 个节点（主节点 + 3 个备用，health-check `https://pd.qq.com/`，60s）；
      `m8zlePLCamsp.yaml` 的 4 个 listener 改为指向对应 fallback 组。主节点挂了 mihomo 自动切备用，
      主节点恢复后自动切回（实测把主节点换成死节点后 17891 立即切到备用 IP，恢复配置后回到主 IP）。
    - 机器人侧 `qq_feed/proxy_pool.py`：`ensure()` 在监听端口不通时自动启动 Clash Verge
      （`proxy_pool.clash_exe`）或经 9097 控制器热重载 `clash-verge.yaml`；`web._heal_proxy()`
      在发布/检测/删除/手动测试前调用；调度线程每 60s `_proxy_watchdog` 巡检自愈。
      （实测杀光 Clash Verge + mihomo 后调 proxy_check 8.2s 自动拉起并恢复全部端口。）
    - 发布时全部账号都代理不可用：不扣 attempts，3 分钟后自动重试（与掉登录同类的可恢复分支）；
      `proxy_expected_ip` 仅在 `proxy_check` 里比对，出口不同返回 `ok=true, fallback=true`
      （面板提示备用节点），不阻断发布。
- **指纹隔离**（`qq_feed/fingerprint.py`，`data/fingerprints/<uin>.json` 生成一次后固定）：
  - 每号独立 viewport/DPR、UA（Chrome 小版本错开）、hardwareConcurrency、deviceMemory、
    WebGL vendor/renderer、canvas/audio 确定性种子、locale/timezone；
  - 注入脚本：硬件参数、WebGL、Canvas 噪点、屏蔽 RTCPeerConnection、webdriver=undefined；
  - `browser.headless_publish: false` → 发布/检测/扫码用 `headless=False + offscreen=True`（屏外有头）；
  - 已验证四号指纹互不相同，真实浏览器读取 navigator/WebGL/RTCPeerConnection 与文件一致。
- 注意：写 config.yaml 时别用 `s.index('publish:')` 切块——`auto_publish:` 里也含 `publish:`，
  会误删中间段；改 yaml 用 `yaml.safe_load` 或精确整块替换。
- **TEO 挑战与指纹 UA（2026-12-15 修）**：指纹里把 UA 往低版本 Chrome 伪造（如本机 159 写成
  156/157）时，走海外代理 IP 会卡在 `TEOJsChallengeSdk` 挑战页（页面空白、无编辑器），
  直连则可能放过；表现就是发布失败「找不到编辑器（no_editor 截图全白）」。
  改正：`fingerprint.py` 的 UA 统一用本机真实完整版本 `Chrome/{_chrome_version()}`，
  账号差异只靠 viewport/硬件/WebGL/canvas seed；四个已有指纹文件已同步更新。
  - 这类页面加载/超时失败现在归类 `infra_fail`（`ramp.INFRA_WORDS`），只重试，**不触发风控熔断/24h 暂停**；
    真正的 `publish_fail` 仍是同运营日 ≥2 次才熔断。旧库里 2 条误判事件已改标 `infra_fail`。
- **发布台守护（2026-12-15）**：`qq_feed/guard.py` + Startup\qqfeed_guard.vbs，每 15s 检查 8788，
  端口不通就重跑 `qq_feed_service.bat`；启动先睡 60s（给开机自启的 web 留时间）。`web.main()`
  加 `data/.web_<port>.lock` 文件锁兜底单实例（Windows SO_REUSEADDR 可能重复绑定）。
  此前 13:37–16:27 发布台进程不在，频道帖与合并记录排期都停摆，16:27 恢复后 #77/#119 补发、
  #61 补排；守护上线后服务意外退出会在 ~15s 内自动拉起。

### 11.10.2.5 发布失败误判熔断修复 + 排期超时提醒（2026-12-16）
- **今天（12-16）0 条发布的根因**：12-15 23:05 两次瞬时失败被归为 `publish_fail`
  （`retcode=250000 [backend] 服务器错误` 与 `no-confirmation`），同运营日累计 ≥2 触发
  `ramp.record_risk` 回退一档 + `publish_pause_until = +24h`（到 12-16 23:05），调度线程
  整天冻结。`ramp.INFRA_WORDS` 已补 `retcode=250000|服务器错误|请求失败|稍后重试|no-confirmation|`
  `TargetClosed|browser has been closed|no_publish_btn`，这些只记 `infra_fail` 并重试，
  不再回退/暂停 24h；业务类 `retcode=10086` 仍算 `publish_fail`。已人工 resume 清掉
  假熔断、恢复档位 12 并用真发帖验证（#103 手动、#73 自动都成功）。
- **排期超时提醒**：`web.overdue_posts()` 返回所有「到排期时间超过 60s 仍未发布 / 目前在
  重试队列（attempts>0 且 last_error 非空）/ status=failed」的帖子，
  `/api/state` 增加 `overdue_posts`/`overdue_count`/`overdue_grace_seconds`，
  `post_json` 增加 `overdue`。前端顶部 `#overdue-alert` 常驻红框逐条列出
  `#id 排期时间 账号 错误`，点击 `jumpToPost(id)` 跳到对应详情；列表卡片 `.card.overdue`
  + 「超时未发」标签、详情页红色「⚠ 超时未发布」徽章、标题栏 `⚠ N 条超时未发 ·`、
  新超时 toast/桌面通知。单测 `tests/test_overdue.py`；全套 30 项通过。

### 11.10.2.8 合并记录排期卡死修复（2026-12-16 22:30）
- 现象：合并排期从 12-16 14:30 起只重复日志
  `合并排期 3372543343 排期投递 record=151 / 1420286242 排期投递 record=143` 每 10 分钟一次，
  今日合并记录停在 3 条。
- 根因：approved 队列最前面是纯视频记录（#143/#144/#151/#179/#227/#246/#268，0 张图片，
  只有视频）；`merged_web._send_one` 的校验 `没有有效图片，拒绝发送` 把它们判失败，
  `_tick_one` 又把 status 改回 approved 且 `next_at=now+600`，于是同一条永远卡住队首，
  后面的图片记录永远轮不到。
- `merged_sched._tick_one`：遇到 `没有有效图片` 这类永久不可投递记录，直接
  `status='rejected'` + `reject_reason='纯视频/无有效图片，无法投递（自动跳过）'`，并在同一 tick 内
  继续找下一条可发的（最多 30 条），不再写 10 分钟重试；其余瞬时失败仍保留重试。
- 已清理存量 7 条视频-only approved；实测 force tick 自动跳过 #151/#143/#144 后成功投递
  #152(337→🌿群) 与 #170(142→鸣潮交流群)；12-16 合并记录共发出 5 条；队列后续
  337 下一条 #171（2 图）、142 下一条 #174（5 图），次日 12:30 继续。

### 11.10.2.7 发布迟到/漏发修复：清草稿卡 30 分钟 + 浏览器启动超时（2026-12-16 晚）
- 日志现象：18:11 #82 定位编辑器后直到 18:42 才打出
  `清草稿：移除 300 张图，剩余 5 张`，帖子 18:42 才发出（迟到 31 分钟）；
  20:18 #90 因账号 142 `launch_persistent_context: Timeout 180000ms exceeded`
  卡 3 分钟，再清 300 张草稿 2.5 分钟，20:24 才发出。
- 根因：`publisher._clear_composer()` 对 `.image-video-container .delete-icon`
  固定循环 300 次、用默认 30s 超时的 `click(force=True)`，且不检查预览数是否真的减少；
  遇到删不掉的幽灵/上传中预览就一直点满 300 次。
  改为每次点击前记录 `_preview_count`，`timeout=1500` 点击后确认数量下降才算移除，
  连续 3 次不降就记录警告并停止（最多 60 次），不再卡半小时。
- `browser.launch()`：`launch_persistent_context` 增加 `timeout=45000ms`
  （`browser.launch_timeout_ms` 可调），`_retryable` 增加 Timeout/TargetClosed；
  首次启动失败会 `_kill_profile_chrome()` 用 PowerShell 结束命令行包含该 profile 路径的
  孤儿 chrome.exe（不碰用户正常浏览器）后重试。实测 #62/#72 发布均在 ~15s 内成功。
- 注：合并排期里 143/151 是纯视频记录（0 图片），`_send_one` 会拒发
  `没有有效图片，拒绝发送` 并每 10 分钟重试一次，日志里重复出现不是频道帖漏发。

### 11.10.2.6 登录态过期不再触发风控熔断（2026-12-16 下午）
- 15:22 账号 142 的 p_skey 48h 到期（注入 cookie 从 33→17 条），发布选号回退到它时判定
  `login_out`，旧逻辑按即时风控事件回退一档 + 24h 暂停（到 12-17 15:22）；用户 16:56 已重新
  扫码登录（47h 有效期）但仍被旧暂停冻结。
- `ramp.record_risk`：`login_out` 改为与 `infra_fail` 同类的可恢复事件（记录但不回退、不暂停）；
  即时熔断只保留 `captcha` / `platform_limit`；全部账号掉线本来就由调度线程 `_all_logged_out`
  暂停推进、重新登录自动补发。已人工 resume 清掉旧暂停、恢复档位 12 并验证 #101 自动发布成功。

### 11.10.2.1 后台无窗口运行（2026-12-15）
- `browser.headless_publish: true`（config.yaml + config.py 默认）：发布/登录检测/扫码登录全部用
  headless Chrome，不再弹任何 QQ 频道浏览器窗口；实测 headless 经 4 个代理访问 pd.qq.com 编辑页
  正常（`editor count > 0`、无 TEO 挑战、登录态 in）。若关闭该开关退回屏外有头兜底，
  `browser._hide_offscreen_chrome()` 会用 Win32 `SW_HIDE` 隐藏屏幕外的 Chrome 窗口（去掉任务栏/Alt-Tab）。
- 发布台/守护改为 **pythonw.exe 直接后台运行**：`Startup\qqfeed_web.vbs`、`Startup\qqfeed_guard.vbs`
  用 pythonw 启动 `-m qq_feed.web` / `-m qq_feed.guard`；`guard._start_service()` 用
  `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` 直接拉起 pythonw `-m qq_feed.web`，
  不再经 cmd/bat，桌面不会出现终端窗口；日志仍写 `logs/qq_feed.log`。

### 11.10.2.4 发布台按钮防抖动（2026-12-15 晚）
- `app.js` 列表渲染改 keyed DOM 复用：`renderList()` 按 `data-id` 保留已有卡片节点，
  仅替换内容签名 `cardSig()` 变化的卡片，选中/active 只切 class；不再整列表 innerHTML 重绘/重载图片。
- `loadList(reset, keepScroll)` + `refreshKeep()` 保留 `.list` 和 `#detail .detail-scroll` 的滚动位置，
  刷新期间不再把 scrollTop 归零；`renderDetail()` 也保存/恢复详情滚动位置。
- 卡片快捷按钮 approve/reset/mark/delete 改成就地移除卡片（`removeCardFromList` / `afterCardLeft`），
  不再走整表刷新；批量通过同样就地移除；详情里的取消排期/通过/改时间/标记删除经 `afterAction()` 走
  keyed 渲染 + 滚动保持。实测取消排期（卡片与详情）列表/详情 scrollTop 采样恒定，其他卡片 DOM 节点不重建。

### 11.10.2.3 合并记录视频拉取修复（2026-12-15 晚）
- 根因：合并转发节点的 video 段 `peer_uid` 常是发送者/原会话（甚至 `u_...` 非数字），
  NapCat `videoElement` 用它调带熔断的 `video-url-get`（`getVideoUrlPacket(+peerUid, fileUuid)`），
  连续 3 次失败触发 30s 熔断，导致同一批后续卡片的视频全部 `url_err: video-url-get disabled`，
  `download_media` 当时没有重试，整批视频标记 missing。
- `napcat.mjs` 补丁（备份 `napcat.mjs.bak_video_defer`，改完需重启便携 QQ）：`videoElement`
  不再走带熔断的 packet 回退，直接返回本地路径/`url_err="deferred: resolve by card group"`，
  由 `merged_core.download_media` 用「卡片所在群号 + file_uuid」直接调 `nc_get_rkey` 换 CDN。
- `merged_core.resolve_video_urls(ob, file_uuid, peers, log, data)`：packet 多群号重试 +
  消息维度（msg_id/parent_msg_ids + element_id）回退；`download_media` 每个视频换 URL/下载失败
  重试 1 次；`_ingest_cards` / `_do_refetch_inner` 把 media 日志写进 `logs/qq_feed.log`。
- `merged_core.filter_reason`：有视频段但全部无本地可读文件且无有效图片时，
  以「视频源文件已过期，无法下载」自动 rejected（不再把纯视频空壳放进待审）。
- 已修复存量：#268/#269 各 12 个视频全部补齐（CDN 可下，实测播放 readyState=4）；
  #313（12-02 卡片，2 个视频服务端已过期）自动转 rejected。

### 11.10.2.2 群名统一带头像和人数（2026-12-15）
- `merged_web._group_info_map()` 合并所有账号缓存的 `groups_<uin>`（名称取真实群名、人数取最大值，
  角色群标签仅在无缓存时兜底，60s 缓存，overview 刷新群列表时清缓存）；群头像统一用
  `https://p.qlogo.cn/gh/<群号>/<群号>/100`。
- `/api/merged/records` 增加 `source_group_member_count` / `source_group_avatar`；
  `/api/merged/fetch/sources` 增加中转群/源群的名称与人数；`/api/merged/state` 与
  `/api/merged/targets` 的群目标补 `member_count`/`avatar`；`merged_sched._brief` 增加
  `group_id` / `group_member_count`。
- `/merged` 页面：记录卡片来源群、详情页来源群行、投递目标下拉及下方信息 chip、
  拉取来源下拉及选中 chip、排期当前目标、轮换群列表、最近已发、账号群列表，全部显示群头像+人数。
- `/traffic` 页面：投递目标下拉（含人数）、选中目标 chip（头像+群号+人数）、投递目标列表（头像+人数）。

### 11.10.3 拉取来源管理（2026-12-15）

> PRD：`docs/source-pull-prd.md`；单测：`tests/test_sources.py`

- `qq_feed/sources.py` + `data/sources.json`：管理 QQ 频道 / 抖音作者两类来源；
  首次启动自动把 config.yaml 现有的 5 个频道 + 鹿鹿抖音号导入（`ensure()`），之后以
  sources.json 为准，**不改 config.yaml**（删除 sources.json 回退旧配置）。
- `config.sources(cfg, include_disabled)` / `config.douyin_sources(cfg, include_disabled)`
  在 sources.json 存在时改读该文件；`cli.crawl_once(..., include_disabled=False)` 传给
  两个采集器；`douyin.crawl` 也改为读 `config.douyin_sources`。
- 顶栏新增「来源」按钮 → `#sources-modal`：添加区（类型 QQ频道/抖音作者 + 链接或
  频道号 + 名称 + 页数 1~20 + 添加并拉取）、拉取全部、每行启停开关/状态/日志/
  拉取/编辑/删除。手动加来源：QQ 直接填频道号（`pd12123123`/`Cosplay001` 等）或
  `pd.qq.com/g/<号>`；`pd.qq.com/s/` 短链走 Playwright 解析频道号，失败会提示改填频道号；
  抖音填 `/user/<sec_uid>` 链接或直接填 sec_uid。
- API：`GET /api/sources`、`POST /api/sources`（默认 pull=true 添加即拉）、
  `PATCH /api/sources/<id>`、`DELETE /api/sources/<id>`（只删来源不删历史帖）、
  `POST /api/sources/<id>/pull {pages}`、`POST /api/sources/pull_all {pages}`；
  同一时间只跑一个采集任务（`_crawl_lock`，冲突返回 409）。拉取状态写 settings
  `source_status`（last_at/ok/pages/new/seen/error/log_tail），弹窗每 2.5s 轮询刷新。
- **Feed API 的 TEO 挑战**：`pd.qq.com/qunng/.../GetGuildFeeds` 现在对直连 urllib 返回
  TEO 挑战 HTML（不是 JSON，报 `Expecting value: line 1 column 1`）。
  `api.FeedBrowser` 用 headless Chrome 先打开首页过挑战，再在页面上下文里 `fetch` 同源接口
  拿 JSON；`cli.crawl_once` 自动创建并传给 `FeedClient(browser=...)`（失败回退 HTTP）。
  实测拉取 `cosplay美女jk` 1 页：10 条新帖入待审核，耗时 15s。
- 拉取到的帖子仍走现有：`source_key` 去重 → 下载媒体 → `content_hash` → 待审核。
- **停止采集（2026-12-15）**：`App._crawl_cancel = threading.Event()`；`POST /api/crawl/stop`
  置位后 `cli.crawl_once` 在下一来源/下一页/下一帖前退出，`douyin.crawl` 同样检查；
  `sources.run_pull` 把当前来源状态记为 `已手动停止` 并跳过剩余来源。前端：采集中
  来源弹窗「拉取全部启用来源」变「停止采集」，点即请求停止
  （当前页/当前媒体处理完后数秒内停）。
- **来源/采集/停止按钮位置（2026-12-15）**：`来源`、`采集`、`停止` 三个小按钮从顶栏移到侧栏
  `<h2>内容库</h2>` 右侧的 `.content-actions`（账号筛选下拉换到下一行）；`#btn-crawl-stop`
  为独立停止按钮，空闲时禁用，`crawl_running` 时高亮可点并调 `POST /api/crawl/stop`；
  采集进行中 `#btn-crawl` 禁用并显示「采集中…」。顶栏只保留合并记录/引流配置/账号/工具/暂停发布。
- **一键排期（2026-12-15，按发帖档位）**：内容库标题右侧 `一键排期` 按钮（`#btn-plan-add` 同位置，`#btn-plan-all`），
  对应 `POST /api/posts/plan` → `Planner.plan_fill()`：
  - **每天目标 = 当前发帖档位额度**：`Planner._plan_day_targets(now)` 统一返回当前档位
    `self.day_target`（不再预铺未来档位；档位晋级/回退后 `reflow()` 或再次点一键排期会按新额度重铺）。
  - **只给新待审帖排完整天，已通过/已排期绝不退回待审**：新待审帖不足填满一天时保持待审
    （`pending_left`）；存量非钉住排期超出完整天的部分不 reset，统一放到尾天（尾天允许不足一个
    完整额度），避免用户已通过的帖子被退回待审核。`_window()` 把常规槽限制在自然日
    12:30–24:00 内，不让 00:xx 槽跑到下一自然日（今天已过 0 点仍属前一运营日时才用 00:00–01:00）。
  - **账号额度也随档位变化**：`accounts.split_quotas(cfg, target, day)` 把当天目标平铺到启用账号
    （4 号上限 4：8→2/2/2/2，10→3/3/2/2，12→3/3/3/3，14→4/4/3/3，16→4/4/4/4；余数账号按运营日轮换）。
    `accounts.stats` 的 `max_per_day` 改成当日档位额度（新增 `configured_max_per_day` 配置上限），
    `accounts.rank/pick_for_day`、`web._all_at_cap`、`Planner._place/_pick_account` 全部按档位额度约束；
    `/api/state` 的 `capacity_per_day` 改为当日档位总额度（顶部显示 `今日 6/10`），账号弹窗显示
    「今日 x/y（档位额度，上限 4）」。
  - 排期池 = 待审 + 现有非钉住排期（可按档位跨天重铺，**即使待审为空也能把现有排期按档位填满**）；
    每天时间在窗口内均匀铺开（今日从 now+2min 起），手动钉住的排期不动且不撞槽（≥15 分钟间距）；
    跨账号重复 `content_hash` 自动跳过并标 rejected；重复点击幂等。单测：`tests/test_plan_fill.py`。

### 11.10.2.9 排期超时未发根因修复 + 超时重试机制（2026-12-17）

- **现象**：几乎每天都有排期帖子标红「超时未发」（#56 13:48 首试、14:05 重试均 `no-confirmation`），
  15 分钟后才重试，当天条数补不满。
- **根因（实测 DOM 采样确认，不是猜）**：
  1. 点「发表」时图片根本还没上传完。`set_input_files` 后 0.4s 预览计数就满了，但
     `.upload-left` 显示进度 `0%→99.99%`：单张 2MB 经代理 ~9s，3 张 ~61s，4 张 ~55s。
     上传期间发表按钮 `disabled=true` 且被 `DIV.publish-button` 盖住；旧 `_upload` 只等预览数
     +1s 就点，常规点击 5s 超时→退回 `el.click()` 打在 disabled 按钮上→没有任何 `PublishFeed`
     请求→`_wait_result` 干等 90s 返回 `no-confirmation`→+15 分钟重试。
  2. 频道草稿异步回填：编辑器 DOM 出现后旧草稿（正文+图片）才填进来，旧 `_clear_composer` 跑太早
     看不到，旧图和新图混在一起（日志 `期望 3 个，编辑器内 4/8/9 个`）。
  3. 失败后固定等 15 分钟才重试；且调度线程先 `reflow()` 再取 `due`，逾期帖会被重排到更晚槽位。
- **修复**：
  - `publisher._upload`：预览数到齐后再 `_wait_upload_done()`——等 `.upload-left` 无 `%`、
    按钮 enabled 连续 3 次；`upload_timeout_seconds=240` 单独控制上传超时。
  - `publisher._clear_composer`：持续清理并等「正文空 + 预览 0」连续两次成立（5s 内），
    处理草稿异步回填；上传后若预览数 > 期望（草稿残留）清空后整组重传。
  - `publisher._click_publish` + `_wait_result`：区分 `no-request`（点击没触发任何发布请求）
    和 `no-confirmation`（请求已发没回执）；`no-request` 当场等按钮可用后重点，最多
    `publish_click_retries=3` 次，不会重复发帖。
  - `web._do_publish`：`no-request/no-confirmation` 失败前先 `verify_published` 核对一次，
    已发就直接标 published，不重复投递。
  - **超时重试机制**：`publish.retry_delays_minutes: [2, 5, 15]`（`retry_max: 4`），
    `_retry_delay_minutes()` 按第 N 次失败取间隔（2→5→15 分钟）；无可用账号等待降到 3 分钟。
  - 调度线程：先 `db.due()` 直接派发到期/逾期帖，派发不到才 `reflow()`，逾期帖不再被推后。
  - `OVERDUE_GRACE_SECONDS` 60→180：大图上传本身要 ~1 分钟，避免发布进行中被误标超时。
- **真实验证（2026-12-17）**：重启 8788 加载新代码后，逾期 #56 自动补发（清 3 张旧草稿→上传
  3 图 61s→点一次即成功 14:08:31，feed `B_5e7c236b220a0f001441152213398291500X60`）；
  新建排期自测帖 #311（4 张 2MB 图，14:12:55，账号 1420286242）由调度线程 14:13:06 自动取走，
  上传 55s 后 14:14:26 发布成功（`attempts=0`，`B_c27d236b1b5f06001441152214154618220X60`）；
  频道页截图 `logs/verify_feed_20261217.png` 可见两条帖子；`/api/state` `overdue_count=0`。
  单测：`tests/test_overdue_retry.py`（35 项全过）。
- **视频帖上传校验误伤（2026-12-18 修）**：抖音视频帖的 local_media 是「封面 jpg + mp4」，
  `publisher._upload` 按频道规则只传 mp4（忽略封面），但 12-17 新增的校验用
  `len(files)`（含封面=2）对比编辑器预览数（1），导致 #132（要抱抱~，账号 309）
  19:49/19:52/19:58 连续 3 次报「附件上传未完成：期望 2 个，编辑器内 1 个，进度=00:13」，
  拖到 20:13 重试（超时）。修复：有视频时 `files = vids`（只算视频），期望数量=1；
  20:07 手动重试 #132 一次成功（feed `B_0222256b2de503001441152216104564050X60`，
  `today_published=8`、`overdue_count=0`）。备份 `qq_feed/publisher.py.bak_video_expect`。

### 11.11 QQ 频道原图采集 + 已有排期替换（2026-12-17）

- **结论**：
  - **图片不是原画质（已修）**：`GetGuildFeeds` 的 `images[].picUrl` 在 `is_orig=false` 时给的是
    `/b=` 压缩大图（实测 204/217 张比原图小 10%~65%，`imageMD5`/`orig_size` 对不上）。
    同一 token 把 `!/b=`（`/c=` `/m=` `/r=`）换成 `!/o=` 即返回原图：
    204 张字节数 == `orig_size`、MD5 == `imageMD5`；另外 13 张老帖的元数据本身过期/不准
    （例：#174 `/o=` 实际 2160x2830 947KB，`/b=` 1600x2096 263KB，元数据写 186638），
    `/o=` 仍是最大最高清版本；3 张 `orig_size=0` 无 MD5。
  - **视频已是 feed 能给的最高画质（未改）**：每条视频只有一个 `playUrl`（`.f104002.mp4` /
    `.f104003.mp4`），`vecVideoUrl` 7 个 levelType 全部指向同一 URL/同一 `videoRate`；
    ffprobe 实测码率/分辨率与 `videoRate`/`width`/`height` 完全一致（例：720x1280 779537bps）。
    feed 里没有更高清变体，改后缀（`.mp4`/`.f100002`/`.f104001` 等）均 404，查询参数去掉也 404。
- **代码改动**：
  - `normalize.origin_image_url()`：CDN 图片 URL 的 `/b=` `/c=` `/m=` `/r=` 统一改 `/o=`；
    `_images()` 输出原图 URL，并带 `orig_size`/`md5`/`is_orig`；`_videos()` 封面也转 `/o=`。
  - `media.save_media()`：只下原图 `/o=`；`_download_verified()` 校验是图片/视频（HTML 错误页拒绝），
    `orig_size`/`imageMD5` 不一致只告警不拒绝（元数据可能过期，/o= 仍是最佳）；
    原子写临时文件再替换。
  - `media.redownload_qq_originals()` + CLI `python -m qq_feed redownload-qq [--ids ...] [--all] [--dry-run]`：
    对 QQ 帖子逐图取 `/o=`、校验并替换本地文件，同步更新 `images_json`/`local_media`/`content_hash`。
  - 备份：`qq_feed/normalize.py.bak_origin`、`qq_feed/media.py.bak_origin`。
- **已执行替换**：排期里 QQ 源 124 条（101 条图片帖共 236 张图、23 个视频）全部换为 `/o=` 原图，
  0 缺失、0 残留 `/b=` 地址；文件总量 109.2MB → 156.6MB；204 张精确匹配 MD5，16 张 `is_orig=true`
  原本已是原图，16 张按 `/o=` 落盘（13 张元数据过期 + 3 张无元数据）。
  下一条 #81 图片已从 231638 换成 242967 字节（MD5 `3d78375667…` 与 `imageMD5` 一致）。
- **以后采集**：`cli.crawl_once` → `parse_feed` 输出 `/o=` → `save_media` 校验落盘；实测新 feed
  3858432 字节 PNG、305863 字节 JPG 均与 `orig_size`/`imageMD5` 完全一致。
- 单测：`tests/test_origin_media.py`；全套 40 项通过。

### 11.10.4 频道扩展（2026-12-20）

> PRD：`docs/channel-expansion-prd.md`；单测：`tests/test_expand.py`
> 代码：`qq_feed/expand.py` / `expand_store.py` / `expand_web.py` / `static/expand.{html,js}`；配置 `config.yaml` 的 `expand:` 段。

- **功能**：按关键词在 pd.qq.com 搜索频道（`GuildSearchAggregation/Search`，bkn 同源 fetch）→ 按成员 200~3000、活跃/近期加入、评分过滤入库 → 自动分配账号加入（每号每日 ≤3、同频道 1 个账号）→ 独立队列从内容库挑图文帖复用到已加入频道（`expand_jobs`，`(guild_number, post_id)` 唯一；同号同频道 7 天冷却；与主频道共用账号每日额度/间隔，主排期不受影响）。
- **面板/API**：`/expand`；`/api/expand/{state,channels,deliveries}`、`POST /api/expand/{control,discover,join,run,channels,channels/<gn>/toggle,account/resume}`；顶栏各页面均加「频道扩展」入口；开关 settings `expand_enabled`，暂停 `expand_paused`，状态 `expand_status`。
- **自动加入失败修复（2026-12-20）**：
  - 旧判断用「页面 body 是否含『未加入的频道』」——这个分组标题侧栏永远存在（列别的未入频道），导致已成功加入也判失败；且 `.join-guild-button` 点击时 SPA 可能尚未水合，点击无效。
  - 改为 `_join_page_state()` 读 `.my-guild-list .my-guild-item` 的 `title` 与可见加入按钮判断，`_click_join_button()` 直接 DOM click，最多重点 3 次，兼容确认弹窗；24h 内失败过的账号不重复申请同一频道（换号尝试）。实测 6 个候选全部加入（142→pd83112089、217→pd96028801、309→pd60758920/pd07447217/pd90197509、337→pd45559738）。
  - 已实际加入但 DB 记 failed 的（309 前 3 条）已手工校正为 joined。
- **新频道「发表至版块（必选）」修复**：
  - 新加入频道编辑器默认「选择版块」且必选，不选时发表按钮一直 disabled；旧 `_upload_busy` 把 disabled 当上传未完成，等满 240s 报 `附件上传未完成`；旧 `_choose_section` 只在配置 section 非空才点。
  - `publisher._needs_section()` 识别「选择版块」；`_upload_busy` 在必选未选时不把按钮 disabled 当上传中；`_choose_section` 无配置时自动从 `.plate-container .choice` 选分享/美图/图片/壁纸/日常/闲聊类版块（否则第一个非公告版块），选中后按钮变版块名并可用；`expand.target_section` 可指定优先版块。上传预览数不等于期望（含 0）时清空草稿并整组重传一次。
- **内容池**：`pick_content_post` 只选纯图文帖（至少 1 张有效本地图片），带视频的跳过（之前 #122 封面+视频被按视频帖发出；验收要图片帖）。`publish_post` 保留视频帖逻辑用于主频道抖音视频。
- **实测**：6 个频道全部 joined；pd83112089 发出视频帖 #122（历史）；pd60758920 发出图文帖 #22（`B_708a276b7fd806001441152216104564050X60`，截图确认页面可见）；job#3（post 62）受同号 90 分钟间隔约束等待自动发出。
- 备份：`expand.py.bak_join`、`publisher.py.bak_section`；诊断脚本在 `_tmp/diag_*.py`。
- **共享帖子池（2026-12-20）**：新表 `post_pool(post_id PK, added_at, added_by)`，发布台与频道扩展共用。
  - 首次启动 `expand.ensure_pool_seeded()` 把存量 approved/published/scheduled 且纯图文有效的帖子灌入（一次性 settings `post_pool_seeded_v1=1`，实测 173 条）；之后 `Store.approve()` / `mark_published()` 自动把帖子入池，`reject()` / `mark_deleted()` 自动移出池。
  - 频道扩展 `pick_content_post()` 只从 `post_pool JOIN posts` 挑（排除 deleted/rejected/deleting、纯视频/无有效图），移出池子即不再被复用。
  - 共享 API：`GET /api/expand/pool`（=/api/pool，支持 q，带扩展已发/频道数、可用性、thumb_url）、`GET /api/expand/pool/candidates`、`POST /api/expand/pool/add`（`post_ids`/`post_id`）、`POST /api/expand/pool/remove`。
  - 发布台：内容库 tabs 加「帖子池」筛选（`/api/posts?status=pool`，`Store._post_filters` 特判；`counts.pool`）；卡片显示「帖子池」标签、快捷按钮可移出；详情「更多」菜单有加入/移出帖子池（`togglePool`）。卡片列表 SELECT 带 `in_pool` 计算列，`Store.get()` 也带。
  - `/expand` 页新增「帖子池」卡片：统计加帖子池数、搜索、从内容库下拉选择加入、列表含缩略图/主频道状态/图片数/扩展已发次数/入池时间/移出按钮。
  - 备份：`store.py.bak_pool`、`expand.py.bak_pool`、`expand_web.py.bak_pool`、`static/app.js.bak_pool`、`static/index.html.bak_pool`、`static/expand.*.bak_pool`。
- **频道删除（2026-12-20）**：`/expand` 每个频道行新增「删除」按钮（`data-del`），`POST /api/expand/channels/<gn>/delete` 调 `expand_store.delete_channel()`：硬删除 `expand_channels` + `expand_memberships` + `expand_jobs`，并写入 `expand_deleted_channels` 删除黑名单，后续自动发现直接跳过（`run_discover` 过滤），手动添加会解除黑名单。删除后不可恢复；QQ 账号实际退出频道未做。
- **点「立即发现并自动加入」后切页面不中断**：`expand.js` 的启动类 POST（discover/join/run/toggle/delete）改为 `fetch(..., {keepalive:true})`，并把 `refresh()` 不再 await，页面跳转不会取消请求；服务端本来就是 `_start_bg` 后台线程执行，状态持久化在 settings `expand_status`，回页面会自动显示进度。

### 11.10.5 频道扩展排期 + 风控 + 导航/按钮（2026-12-20 晚）

- **导航顺序**：`index/merged/traffic/expand` 四个页面 topnav 统一为「发布台 → 频道扩展 → 合并记录 → 引流配置」（频道扩展紧挨发布台右边）。
- **频道扩展排期**（`qq_feed/expand.py` + `config.yaml` 的 `expand.schedule`）：
  - 参考发布台：新增 `plan_schedule()` / `schedule_state()`；`expand_jobs.status='scheduled'` 的 `scheduled_at` 提前铺好，loop 每 45s 先 `tick_publish()` 发到期任务，再 `plan_schedule()` 补排期；启动时也先排一次。
  - 频率/风控约束：窗口 `window`（默认 12:30–23:00）；同账号扩展间隔 `max(gap_minutes=120, min_post_gap_minutes, 账号 gap)` + 随机抖动 `jitter_minutes`；同账号每日扩展上限 `max_per_account_day`（默认 1，还受 config `max_posts_per_account_day` 限制）；所有号每日扩展总量 `max_total_per_day=4`；`respect_account_cap=true` 时主频道该运营日**已排+已发** + 扩展排期/已发 ≤ 账号配置 `max_per_day`（主频道排期占满的账号当天不排扩展）；主频道发帖前后 `main_guard_minutes=60`（+1 分钟余量）不排；同账号同频道 `channel_republish_days=7` 天冷却（已排/已发都算）；账号暂停/掉线/代理不可用/认证过期不排；前瞻 `lookahead_days=14`。
  - 已排期任务逾期 > `stale_grace_minutes`（15 分钟）、与主频道冲突、冷却/额度冲突自动重排；无可用时段标记 failed。重复排期幂等（keep 不动时间）。`plan_schedule` 只从共享帖子池 `pick_content_post` 挑帖；同频道同帖唯一。
  - 风控发布：`_publish_job` 遇到 `RiskBlocked`/验证码/安全验证/操作频繁等认为 `_is_risk_text` → `_pause_account(risk_pause_hours=6)` + `_log_expand_risk` 写入 settings `expand_risk_log`，任务延后到暂停结束；其他失败按 `retry_delays_minutes=[15,30,60]` 重试，最多 `post_retry_max=3` 次；`tick_publish` 发布前校验频道/成员/账号状态，`_account_ready_for_post` 改用 `count_expand_day`（含已排）计算总上限并按 `main_guard` 拦截。
  - 开关：`expand_schedule` JSON setting（enable/窗口/间隔/抖动/额度/前瞻/避让/风控暂停等）；`enabled=false` 时 loop 不自动排期、`tick_publish` 自动模式跳过（手动「立即发布一条」仍可用）；API `POST /api/expand/schedule/{save,plan,clear}`，`/api/expand/state` 带 `schedule`（config/scheduled_count/next_at/overdue/scheduled/last/risk_log/accounts）。
  - `/expand` 新增「排期」tab（`cols-5`）：状态、参数表单、保存/立即排期/暂停自动排期/清空未发排期、账号今日额度表（主频道已排已发+扩展）、排期队列表、最近扩展风控。编辑输入框聚焦时 5s 自动刷新不重绘详情。
  - 实测（12-20 17:02）：现有 3 个频道分别发布过 1 条后进入 7 天冷却，旧逾期 job3（309→pd60758920）自动重排到 12-27 15:57；新增 job5（217→pd96028801）12-27 17:10、job6（142→pd83112089）12-29 12:50；再次调用 `created=0 kept=3` 幂等。主频道排期未被改动。
- **频道扩展禁用/删除按钮**：左栏每个频道卡片右侧也直接带「禁用/恢复」「删除」按钮（原来只有右侧详情底部有），`bindChannelButtons` 同时绑定列表和详情；删除确认后调 `/api/expand/channels/<gn>/delete` 硬删频道+加入记录+任务并写删除黑名单。
- **发布台移除帖子池**：点击卡片/详情里的「移出帖子池」不再弹浏览器 `confirm`，改为调 `/api/pool/remove` + `/api/posts/<id>/reset`，帖子状态回到 `pending`，自动切到「待审」tab 并刷新列表（`switchToPending()`），提示「已移出帖子池，放回待审核」。
- 单测：`tests/test_expand.py` 新增排期窗口/每日上限/7 天冷却幂等测试与 `_is_risk_text`；全套 57 项通过。
- 备份：`expand.py.bak_sched`、`expand_store.py.bak_sched`、`expand_web.py.bak_sched`、`static/expand.js.bak_sched`、`static/expand.html.bak_sched`、`static/style.css.bak_sched`。

### 11.10.6 发布台一键排期 vs 频道扩展排期 协同（2026-12-20 晚）

- **分配规则**：主频道排期优先。发布台 `Planner.plan_fill` 按当前爬坡 target（14 条/日）用 `accounts.split_quotas` 分给 4 账号（4/4/3/3 轮换）；频道扩展 `expand.plan_schedule` 只使用「账号配置 `max_per_day`(4) − 主频道该运营日 `store.count_day`(已排+已发)」的剩余名额，且另有扩展上限（每号每日 1、全局每日 4、窗口 12:30–23:00、同号间隔 `max(120,账号90,60)`+抖动、主频道前后 60 分钟+1 分避让、同账号同频道 7 天冷却、帖子池去重）。主频道排满 4 条的账号当天不排扩展；主频道只排 3 条的账号最多补 1 条扩展。ramp 升到 16 时每天 4/4/4/4，扩展当天名额为 0（符合主频道优先）。
- **已修冲突**：
  1. 主频道实际发布选号 `accounts.rank` 原来只看 `posts.last_published_at`，看不到扩展频道发布记录，可能同账号扩展发完 <90 分钟又发主帖；现 `accounts.rank` 取 `posts` 与 `expand_jobs(published)` 的较晚时间做主/扩展统一间隔检查；`Planner._last_seen_map()` 也把扩展最近发布纳入铺槽 last_seen。
  2. 发布台一键排期 `plan_fill` / 爬坡回退晋级只重排主 posts，不通知扩展，会留下与主新排期冲突的扩展 job；现 `POST /api/posts/plan` 在 `plan_fill()` 后立刻同步调用 `expand.plan_schedule(self.app)`，ramp `/api/publish/ramp/{advance,rollback,resume,reset}` reflow 后也调用；主频道优先、扩展自动让位重排；前端一键排期 toast 显示扩展新增/重排数。
  3. 发布/排期并发：账号 `app.lock_for(uin)` 串行浏览器；扩展 `_account_ready_for_post` 用 `es.count_expand_day`（scheduled/publishing/published）加主频道 `count_day` 校验总上限与 `main_guard`；主调度 15s 轮询 / 扩展 loop 45s 先 tick 再 plan，冲突会自动重排（保留 3 个现有排期、无 guard 冲突，已脚本验证）。
- API 返回：`/api/posts/plan` 增加 `expand_schedule` 字段（plan_schedule 结果）。备份：`accounts.py.bak_sched_sync`、`planner.py.bak_sched_sync`、`web.py.bak_sched_sync`。

### 11.10.7 频道扩展按账号查看发布信息（2026-12-20 晚）

- 参考发布台账号视角：`/expand` 的「账号」tab 左栏账号卡片可点击（`data-uin`），右侧展示该账号完整发布信息。
- 新 API `GET /api/expand/account_detail?uin=<uin>`（别名 `/api/expand/account`）：返回 account（登录/票据/上限/间隔/代理/暂停原因/今日加入）+ summary（今日运营日、主频道档位额度、主频道今日已发/已排合计、扩展今日已发/已排、今日合计/账号上限、最近主频道/扩展发布、下次主频道/扩展排期）+ main_posts（该账号主频道排期与最近发布 120 条）+ expand_jobs/expand_scheduled + 已加入扩展频道（最近发布、7 天冷却到）+ risk_log + schedule 账号统计。
- `/expand` 账号卡片显示 `主 x/max_per_day · 扩 x/有效扩展上限`（有效上限 = min(schedule.max_per_account_day, config.max_posts_per_account_day)）；`/api/expand/state` 的 accounts 补充 main_day / expand_published_today / expand_planned_day / max_per_day / pause_until / max_posts_per_day（有效值）。
- 右栏账号详情：登录/暂停状态、8 个额度统计卡、运营日/最近主频道与扩展发布/下次排期/间隔/上限/代理、暂停原因+恢复按钮、已加入扩展频道表（最近扩展发布/冷却到/已发）、扩展排期队列、扩展发布记录、主频道排期/发布记录（posts 表）、该账号扩展风控记录。
- 实测：4 个账号均可点开详情，无 JS 报错；`/api/expand/account_detail?uin=3092213701` 返回主频道 46 条、扩展 2 条、排期 1 条、已加入频道 1 个。备份：`expand_web.py.bak_account`、`static/expand.js.bak_account`。

### 11.10.8 频道扩展页面精简重构（2026-12-20 晚）

- 左侧栏：主操作收敛为「发现并加入 / 发一条 / 暂停」一行；状态行移到左侧 `#statusLine`；关键词、只跑自动加入、手动加频道收进「更多操作」折叠区，减少默认占位与误触。
- 右侧移除每个 tab 重复的 `post-head`（频道扩展标题 + 徽标）和 9 宫格「运行概览」统计卡（信息已由左侧 tab 计数 + 当前详情承担）。
- 帖子池 tab：右侧删掉与左列表重复的帖子池总表；左列表卡片可点击选中（`data-pid`），右侧只保留「加入帖子」一行 + 选中帖子的缩略图/摘要/扩展已发/移出按钮。
- 排期 tab：右侧不再重复列排期队列（左栏「排期」列表即队列，卡片可点）；只保留状态行 + 立即排期/暂停/清空 + 折叠的「排期参数」（默认收起，摘要一行显示窗口/间隔/额度/前瞻/避让/风控），下方保留简化的账号今日额度表。
- 记录 tab：左侧任务卡片可点击（`data-jid`），右侧改为单条任务详情（频道/账号/排期/发布/内容/feed/错误），不再重复整张记录表。
- 账号 tab：右栏 8 张统计卡压缩为 compact-kv 两行 + 已加入频道/扩展排期/最近扩展发布/最近主频道（默认各 6 条，超出折叠 details）；频道详情把加入账号压成一行、发布记录默认 8 条可展开。
- 实测 Chrome 全 tab 无 JS 错误；备份：`expand.html.bak_simple`、`expand.js.bak_simple`、`style.css.bak_simple`。

### 11.10.9 频道扩展账号切换 + 页面级联动 + 布局排版重做（2026-12-20 晚）

- **账号切换（仿发布台）**：左栏顶部新增 `.menu-wrap.acct-filter-wrap` 下拉（按钮 `#expAcctBtn` / 头像 `#expAcctAvatar` / 标签 `#expAcctLabel` / 菜单 `#expAcctMenu`），列出「全部账号」+ 各账号（头像、昵称、QQ号、主频道今日/扩展今日与上限）；持久化 `localStorage qqfeed.expand.account`。`switchAcct()` 切换后整页数据按账号重新拉取（页面级切换）：清空当前选中/详情滚动、重新请求 state/channels/deliveries/pool。
- **后端按账号过滤**：`GET /api/expand/state|channels|deliveries|pool` 支持 `?account=<uin>`：
  - state：`schedule_state(app, account)` 只返回该账号排期、额度统计、风控；
  - channels：只返回该账号已加入的频道（joined_by 含该 uin）；
  - deliveries：只返回该账号扩展任务；pool：只返回该账号有扩展任务的帖子（共享池本身不变，候选加帖仍全局）。
- **布局排版全部重做**：expand.html 新样式 `.exp-*`（更松的留白、圆角 22px、紧凑卡片、22px 衬线标题、无重复总览卡）；左栏 = 标题+三按钮 + 账号切换下拉 + 5 tabs + 搜索 + 列表 + 底部折叠「更多操作」；右栏 = 顶部一行上下文条（当前账号头像/名称/QQ号 · tab 标题 + 运行状态）+ 当前 tab 内容；`栏目上下文随账号切换整页变化`。
- **账号 tab**：选中「全部账号」时右栏显示「账号总览」卡片网格（每个账号：头像/昵称/登录/暂停/主频道今日/扩展已发排期/合计/上限），点击卡片直接 `switchAcct` 整页切换；选中具体账号时右栏显示该账号详细发布信息（额度 compact-kv、已加入频道、扩展排期、最近扩展发布、主频道记录、风控）。
- 实测 Chrome：切换 3092213701 后 tabs 从 频道5/排期3/帖子池172/账号4/记录6 变为 频道1/排期1/帖子池2/账号4/记录2，频道列表只剩该账号加入的 galgame分享交流，排期/记录均只显示该账号，切回全部账号恢复；无 JS 报错。备份：`expand.py.bak_acctswitch`、`expand_web.py.bak_acctswitch`、`static/expand.html.bak_layout2`、`static/expand.js.bak_layout2`。

### 11.10.10 排期卡片预览与点击详情（2026-12-20 晚）

- 排期 tab：点击「排期」tab 后 `selectedJob=null`，不会自动选中任何排期卡片；右侧显示排期设置/参数/账号额度，提示点击左侧卡片查看详情。
- 排期卡片预览图：`expand_store.list_scheduled/list_jobs` 查询补 `p.local_media AS post_media`（及 `post_author`）；`expand.attach_job_media()` 用 `_valid_image_files` 补 `media_paths/thumb_path/image_count`；`expand_web._attach_job_thumbs()` 转 `/media/...` 的 `thumb_url/media_urls`，用于 `state.schedule.scheduled`、`deliveries`、`account_detail.expand_jobs`。左侧 `jobCard` 有 `thumb_url` 时显示缩略图（排期/记录卡片共用），无图才显示 #id。
- 点击排期卡片：`selectedJob=+id`，右栏渲染 `scheduleJobDetail()`：排期 #id/帖子 #id、状态/尝试次数、频道/账号/排期时间/创建时间/图片数/作者、图片九宫格（`media_urls` 点击新窗口查看）、正文摘要、feed/错误、「← 返回排期设置」按钮（清空 selectedJob 回到设置）；若任务已不在 scheduled 列表自动回退到设置视图。
- 实测 Chrome：点排期 tab 卡片数 3、active 0、缩略图 3 张全部加载成功；点第一张出现 `排期 #3 · 帖子 #62` 详情 + 1 张预览图；返回后 active 0；无 JS 报错。备份：`expand_store.py.bak_schedview`、`expand.py.bak_schedview`、`expand_web.py.bak_schedview`、`static/expand.js.bak_schedview`、`static/expand.html.bak_schedview`。

### 11.10.11 频道头像 + 排期卡片详情可编辑（2026-12-20 晚）

- **频道头像**：频道卡片/频道详情/账号详情的已加入频道/排期详情统一用 `expand_channels.icon`（真实群头像 `groupprohead.gtimg.cn`），无 icon 才回退 `p.qlogo.cn/gh/<gn>/<gn>/100`；`account_detail.channels` 返回 `icon`。实测 3 个频道头像 URL 200 且 `<img>` 加载成功（之前用 qlogo 显示的是默认图标）。
- **排期详情可编辑**：`scheduleJobDetail()` 改为表单：排期时间 `datetime-local #sjAt`、发布账号 `#sjAcct`（仅列已加入该频道的账号）、正文 `textarea #sjText`（≤1000 字）、图片网格（←/→ 调顺序、× 删除、至少保留 1 张）、`保存修改 #sjSave` / `重置 #sjReset` / `返回排期设置`；本地 `schedEdit` 保留未保存编辑，5s 自动刷新不覆盖。
- **后端** `POST /api/expand/schedule/job/<id>/update`：只允许 `status='scheduled'`；校验排期时间（不早于当前）、账号（启用且已加入该频道）、图片 URL 必须落在 `media_dir`（`_url_to_media_path` 防越界）且 ≥1 张；写回 `expand_jobs.scheduled_at/account_uin`（并置 `pinned=1`）和 `posts.text/local_media`（正文/图片修改作用于共享帖子池里的该帖子）；`expand_jobs` 新增 `pinned` 列（`ensure_schema` 自动迁移），`plan_schedule` 对 `pinned=1` 且未过期的排期严格保留时间，不再自动重排覆盖。
- 实测 Chrome：频道卡片/详情/排期详情头像均加载；排期详情 3 个可编辑字段 + 图片操作；删最后一张提示「至少保留 1 张图片」；保存后提示「排期修改已保存（时间已固定）」并显示「手动固定」徽标；无 JS 报错；单测 57 项通过。备份：`expand_store.py.bak_schededit`、`expand.py.bak_schededit`、`expand_web.py.bak_schededit`、`static/expand.js.bak_schededit`、`static/expand.html.bak_schededit`。

### 11.10.12 「帖子池」改名「已通过」（2026-12-20 晚）

- 发布台（index.html/app.js）与频道扩展（expand.html/expand.js）两边的 UI 文案统一把「帖子池」改为「已通过」：tab 标签、卡片徽标（已通过）、详情菜单（标记为已通过 / 取消通过）、toast、空状态、提示文案等；底层仍用 `post_pool` 表与 `/api/pool/*` 接口不变。
- 发布台「已通过」tab 仍是 `/api/posts?status=pool`（显示 181 条），取消通过仍自动放回待审核；频道扩展「已通过」tab 仍按账号过滤（全部账号 181 条，选中账号只显示该账号有扩展任务的已通过帖子），按钮改为「标记已通过 / 取消通过」。
- 实测 Chrome 两个页面 tabs 均显示「已通过」，无 JS 报错。备份：`index.html.bak_approved`、`app.js.bak_approved`、`expand.html.bak_approved`、`expand.js.bak_approved`。

### 11.10.13 「已通过」收缩 + 已跳过可再次通过排期（2026-12-20 晚）

- **已通过不再显示所有帖子**：`expand.ensure_pool_seeded()` 不再把历史 scheduled/published/approved 全部灌入 `post_pool`（只写一次性标记 `post_pool_seeded_v1=1`）；清理了 `added_by='auto_seed'` 的 171 条和测试 manual 行，当前 `post_pool` 仅剩显式通过/排期动作产生的 9 条（其中 5 条图文可用、4 条视频不可用于扩展）。`Store.reset()`（回到待审核）同时 `DELETE FROM post_pool`；`Store.approve()` / `mark_published()` 仍会显式入池，`reject()/mark_deleted()` 移出。
- **已跳过(tab rejected) 可设置跳过/通过并排期**：发布台卡片快捷按钮恢复 `通过并排期`(approve) + `跳过这条`(reject) + `恢复到待审核`(reset)；详情 `actionBar` 对 rejected 主按钮改为 `通过并排期`（带排期时间输入框，留空自动），菜单含 `跳过这条`/`恢复到待审核`/`标记为已通过`，且允许编辑正文/图片（canEdit 加入 rejected）；`reject()` 对已拒绝帖子只提示“已跳过”不重复删除卡片；后端 `/api/posts/<id>/approve` 可直接把 rejected 排进队列并进入已通过。实测临时 rejected 帖 approve 返回 `scheduled_at` 并进入 post_pool（测试数据已清理）。
- 发布台 counts 当前：待审10 / 已通过9 / 排期127 / 已发布96 / 失败0 / 已删除5 / 已跳过122。单测更新为手动入池后 57 项全过。备份：`store.py.bak_reviewfix`、`static/app.js.bak_approved` 等。

### 11.10.14 「已通过」一键排期过滤 + 排期协同说明 + 排期下拉不收起（2026-12-20 晚）

- **为什么之前点一键排期后「已通过」没过滤**：
  1. `Store._post_filters(status='pool')` / `counts()` / `expand_web._pool()` / `expand_stats.pool` 以前只按 `post_pool` 全量计数，把已 `scheduled/published` 的 32 条也显示在已通过；现在统一过滤 `scheduled/publishing/published/deleting/deleted/rejected`，并且过滤「已被扩展排期消费」的帖子（`expand_jobs.status IN ('scheduled','publishing','published')`）。当前可见已通过 0 条（32 条历史已排/已发全部隐藏）。
  2. 扩展「已通过」候选下拉（`pool_candidate_rows`）以前把 scheduled/published 也列出来；现只列可审核状态 `pending/approved/failed/rejected`。
  3. 发布台 `Planner.plan_fill()` 以前只按「完整天」排，剩余不足一天额度的 `approved` 帖留在池里不排。现在：普通 pending 仍只排完整天（不足留待审 `pending_left`）；**`status='approved'` 的已通过帖必排**，即使不足完整一天也补进尾天/后续天剩余额度（`approved_left`），排完变 `scheduled`，从已通过过滤；扩展一键排期生成的 `expand_jobs` 也会让对应帖子从已通过过滤。
- **两个一键排期的关系**：
  - 共用同一个 `post_pool`（已通过）内容池，但排期队列分开：发布台排主频道 `posts`，频道扩展排 `expand_jobs`。
  - 发布台「一键排期」`POST /api/posts/plan` = 先 `Planner.plan_fill()` 排主频道（含已通过 `approved`），再同步调用 `expand.plan_schedule()` 重排扩展（主频道优先、扩展避让主排期/额度/风控）。
  - 频道扩展「一键排期」`POST /api/expand/schedule/plan` = 只重排扩展频道，不动主频道排期（主频道排期优先约束仍生效）。
- **频道扩展排期下拉框展开又收回**：5s 自动刷新重新渲染 `#expDetail` 时 `renderDetail()` 先记录所有 `details.more-ops` 的 `open` 状态，`innerHTML` 替换后按索引恢复 `d.open`；实测点击展开后等待 6.2s 仍保持展开。
- 验证：单测 60 项通过（`test_expand.py` 新增扩展消费隐藏已通过；`test_plan_fill.py` 新增 `TestApprovedPoolScheduling` 2 项：approved 不足一天也排期且 pending 留待审、单条 approved 直接排期）；Chrome 实测 `/expand` 排期下拉 6.2s 后仍 open=true、已通过 tab 0、发布台已通过 0 条且无 JS 报错；实时 API 临时帖验证 add→approved（pool=1）→remove→pending（pool=0）后已清理。
- 备份：`planner.py.bak_approvedflow`、`store.py.bak_poolvis`、`expand_store.py.bak_poolvis`、`expand_store.py.bak_cand`、`expand_web.py.bak_poolvis`、`static/expand.js.bak_approvedflow`、`static/app.js.bak_approvedflow`。

### 11.10.15 库存分配 + 独立一键排期 + 共享已通过重新分配（2026-12-20 晚）

- **库存配置**：
  - 发布台：settings `publish_inventory={"days":7,"per_account_limit":0}`（每号上限 0=不限）；`GET /api/state` 增加 `inventory`（days/per_account_limit/target_per_day/target/scheduled/days_actual/pool_available）；`POST /api/publish/inventory {days, per_account_limit}` 保存，页面顶部新增库存条（库存天数/每号库存上限/保存库存）。
  - 频道扩展：`expand.schedule` 增加 `inventory_days=3`、`inventory_per_account=2`；`POST /api/expand/schedule/save` 接收两字段；`/api/expand/state` 的 `schedule.inventory` 返回 days/per_account_limit/scheduled_count/per_account_counts/target；`/expand` 排期面板新增可见的「扩展库存」行（库存天数 / 每号库存上限 / 保存库存）。
  - 库存语义按「预约库存条数」计算：发布台 `target = 库存天数 × 当前档位日目标`（默认 7×14=98 条未发排期）；扩展 `target = min(库存天数×每日总量, 有可发频道账号数×每号上限)`（默认 3 天、4 账号、每号 2 → 6 条）。
- **共享已通过分配**：
  - 发布台 `Planner.plan_fill()` 只从共享池 `status='approved' AND in post_pool` 且未被扩展占用（`expand_jobs` 无 scheduled/publishing/published）的帖子分配，不再直接排 `pending`；现有非钉住排期参与重铺，超出库存/每号上限/放不下的排期退回 `approved`（`returned`，仍在 post_pool）；钉住排期保留；重复 content_hash 跳过并 rejected。
  - 扩展 `pick_content_post()` 只挑可见的 `approved` 且未被任何扩展排期/已发占用的帖子（独占分配），主频道排期/扩展排期/已发都会从已通过列表过滤。
  - 扩展 `plan_schedule()` 按每号库存上限、总库存目标、每日上限、7 天同频道冷却、主频道避让等排期；释放多余/排不下的 scheduled job 回共享池（`es.delete_job` → `dropped`）；为了让单频道账号也能填满「每号库存 2 条」，有效排期窗口取 `max(lookahead_days, channel_republish_days × inventory_per_account + 7)` = 21 天。
- **两个一键排期完全独立**：`POST /api/posts/plan` 只调用 `plan_fill()`（不再同步 `expand.plan_schedule`）；ramp 操作也不再联动扩展；`POST /api/expand/schedule/plan` 只调用 `plan_schedule()`。两边只共享 `post_pool` 内容池与账号额度约束。
- **已执行数据迁移（DB 备份 `data/qq_feed.db.bak_inventory_20261220`）**：删除扩展 3 条 scheduled job；147 条主频道 scheduled 全部写入 post_pool 并改为 approved；写入库存设置后分别重排：
  - 发布台：98 条 scheduled（今天 3 + 12-21~12-26 各 14 + 12-27 11），库存 98/98（7.0 天）；7 条重复内容自动 rejected。
  - 扩展：6 条 scheduled（3 账号各 2：12-27 与 2027-01-03 各 3），库存 6/6（每号 2）。
  - 共享已通过可见剩余 36 条（42 条 approved - 6 条扩展占用）。
- **UI 规范同步**：`expand.html` 内联 `<style>` 移入 `style.css` 10.0 节，`expand.js` 所有内联 `style=` 改类名；`docs/ui-design-system.md` 登记 `inventory-card/ramp-field/inv-num/exp-inventory-row` 等类；`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出。
- 验证：单测 64 项通过（新增库存天数/退回已通过/每号上限/主频道跳过扩展占用/扩展每号库存和缩减释放等）；Chrome 实测首页库存条「排期 98/98 条（约 7 天）· 共享已通过可分配 36 条」、扩展排期页「排期 6/6 条 · 每号上限 2 条」、6 张排期卡片、下拉 5.6s 保持展开、无 JS 报错。
- 备份：`planner.py.bak_inventory`、`expand.py.bak_inventory`、`expand_store.py.bak_inventory`、`expand_web.py.bak_inventory`、`web.py.bak_inventory`、`static/{index.html,app.js,expand.html,expand.js,style.css}.bak_inventory`、`tests/test_{plan_fill,expand}.py.bak_inventory`。

### 11.10.16 扩展每天并行主频道 + 每号每日 2 条 + 3 天 24 条库存（2026-12-20 晚修正）

- **修正 11.10.15 的库存口径**：扩展库存不再用“每号总库存上限 2 条”，改为：
  - `expand.schedule.max_per_account_day = 2`（每号每天扩展额度 2 条，和主频道并行）；
  - `max_total_per_day = 8`（4 个启用账号 × 2 条/天）；
  - `inventory_days = 3` → 库存目标 = `3 天 × 8 条/天 = 24 条`；
  - `respect_account_cap = false`（扩展不再受主频道 `max_per_day` 剩余额度限制，只保留时间避让/账号间隔）；
  - `channel_republish_days = 0`（允许同账号同频道每天 2 条；仍保留同账号间隔 `gap_minutes=120` 与主频道前后 `main_guard_minutes=60` 避让）；
  - 每号总库存上限 = `inventory_days × max_per_account_day = 6` 条（3 天×2 条），4 号共 24 条。
- **排期算法（expand.plan_schedule）**：窗口 = 库存天数 + 2 天缓冲（5 天）；每天每号最多 `max_per_account_day` 条、每天总量最多 `max_total_per_day` 条；主频道 scheduled/publishing/published 时间写入 `main_times`，用 `next_free_for_account` 避开前后 60 分钟和同号 120 分钟间隔；库存不足时按当天剩余时段补满到 24 条；超出库存/每号 6 条/冲突的 scheduled job 释放回共享已通过池（`dropped`）。点「一键排期」即按库存天数补满；后台 loop 每 45s 也会自动补满。
- **账号今日额度修复**：`schedule_state.accounts` 新增 `main_quota`（主频道当日档位额度）、`expand_quota`（每号每日 2）、`expand_inventory`（该号当前 scheduled 库存）、`expand_inventory_target`（3×2=6）；`/api/expand/state` accounts 补 `main_quota/expand_quota/expand_inventory/expand_inventory_target`，账号总览卡片同步显示；`schedule.inventory` 改为 `{days:3, per_account_day:2, daily_total:8, active_accounts:4, scheduled_count:24, per_account_counts, per_account_target:6, target:24}`。
- **4 个号可用**：原 `3372543343` 未加入任何扩展频道，已通过自动加入流程补入 `pd62694535`（`pd73003887` 也加入 142）；现在 4 个账号各 1~2 个频道，`active_accounts=4`。
- **一键排期按钮补充库存**：发布台按钮 `POST /api/posts/plan`（主频道 7 天=98 条）与扩展按钮 `POST /api/expand/schedule/plan`（3 天=24 条）独立；实测点击扩展一键排期返回 `{kept:24, created:0, inventory_count:24, inventory_target:24, max_per_account_day:2, daily_total:8}`；当前分布为 12-20 4 条（今日剩余时间放不下 8 条）、12-21 8 条、12-22 8 条、12-23 4 条，共 24 条，每号 6 条；脚本校验同号间隔 ≥120 分钟、主频道避让 0 冲突。
- **页面**：扩展排期页显示「排期 24/24 条 · 每号每日 2 条 · 每天 8 条」；账号额度表列改为「账号 / 主频道今日/额度 / 扩展今日/额度 / 扩展库存/目标 / 状态」；今日已排、每号库存 6 条（3 天）；参数保留每号每日扩展额度/所有号每日扩展总量/库存天数。
- 验证：单测 64 项通过（扩展库存测试改为 4 号×2 条×3 天=24，缩减到 2 天释放 8 条）；Chrome 实测排期页 24/24、账号额度 `3/3 · 2/2 · 6/6` 等、24 张排期卡片、参数下拉刷新后保持展开、无 JS 报错。
- 备份：`expand.py.bak_parallel`、`expand_web.py.bak_parallel`、`static/expand.js.bak_parallel`、`data/qq_feed.db.bak_parallel_20261220`。

### 11.10.17 今日额度显示修正 + 扩展逾期修复（2026-12-20 晚）

- **今日额度显示对不上**：扩展排期页账号表原来「主频道今日」显示 `main_day = 已发+已排`（11 已发 + 3 已排 = 14/14，看起来额度满了）。现在拆开显示：
  - `schedule_state.accounts` 新增 `main_published_today / main_scheduled_today / expand_scheduled_today`；
  - `/expand` 表格列改为「主频道今日已发 / 额度（下方 今日已排）」「扩展今日已发 / 额度（下方 今日已排）」「扩展库存 / 目标」；
  - 实测 20:51：主频道 217=已发2/3、142=3/4、309=3/4、337=3/3（合计 11/14，今日已排3）；扩展今日按已发/额度与今日已排分列。
- **扩展有一条逾期**：job8 142→pd83112089 排在 20:45，但主频道 142 最近发布 19:44 不足账号间隔 120 分钟，`_account_ready_for_post` 判 `gap` 跳过，plan_schedule 的 15 分钟宽限期内又保留，导致页面显示逾期。
  - 修复：`plan_schedule` 新增 `main_conflict()`：扩展时间与主频道已发/已排时间同账号需满足 `max(guard=60分, gap=120分)`（主频道已发在前按 gap，未来主频道按 guard），`next_free_for_account` 和保留校验统一使用；排出的时间与 `_account_ready_for_post` 判断一致。
  - `tick_publish` 到期但暂不 ready 且原因是 `gap/main_guard` 时，把 scheduled_at 顺延到 5 分钟后，避免页面长期显示逾期（下一轮 tick/plan 继续校验）。
  - 重启后点扩展「一键排期」：结果 `kept 24/24, overdue=0`；重新排期后分布 12-20 2 条、12-21 8 条、12-22 8 条、12-23 6 条，共 24，每号 6 条；脚本校验同号扩展间隔 ≥120 分、与主频道时间冲突 0。
- 验证：单测 64 项通过；Chrome 实测表格显示 `已发 2/3 今日已排1` 等、逾期徽标 0、排期 24/24、无 JS 报错；发布台 `/api/state` 今日已发布 11 / 容量 14 / 今日已排 3。
- 备份：`expand.py.bak_overduefix`、`expand_web.py.bak_overduefix`、`static/expand.js.bak_overduefix`。

### 11.10.18 删除频道后无频道账号自动补加入 + 重新分配（2026-12-20 晚）

- 现象：删掉 `pd62694535`（3372543343 的唯一扩展频道）后，`delete_channel` 同时删掉该账号 membership + 该频道 7 条任务（6 scheduled +1 published）；337 变成无频道账号，plan_schedule 的 `active_accounts` 从 4 变 3，`daily_total=6`、`inventory_target=18`，其余 3 号各 6 条后不再从已通过补帖，337 库存为 0，看起来“账号帖子变没了/一键排期分不了”。
- 修复：
  - 删除频道路由在 `es.delete_channel()` 后检测启用账号里失去全部已加入频道的 orphan，调用 `expand_web._rejoin_orphan_accounts()`：选剩余 joined 频道中账号数最少的，用 `expand.join_channel()` 让 orphan 账号补加入并写 membership；成功后立即 `plan_schedule()` 重新补库存；响应带 `orphans/rejoined`，前端 toast 提示“已给无频道账号补加入频道并重排库存”。
  - 手工给 3372543343 补加入 `pd73003887`（性感美女壁纸）并写 membership；重新点扩展「一键排期」：`created=6, kept=18, inventory_count=24, inventory_target=24, active_accounts=4, overdue=0`，4 个账号各 6 条（337 恢复 6/6）。
- 验证：单测 65 项通过（新增 `_rejoin_orphan_accounts` 测试）；Chrome 实测扩展排期页 24/24，4 个账号均 `6/6`，24 张排期卡片，无 JS 报错；当前已通过可见剩余 15 条。
- 备份：`expand_web.py.bak_orphan`、`static/expand.js.bak_orphan`。

### 11.10.19 切换新订阅后 Clash 四账号出口修复（2026-12-20 晚）

- 新订阅：`https://dy5-8.fgqoq.online/lagg/7ba82687ac222f9e32e74c570118e6f8`，Clash Verge 中当前 profile 为 `RQHXhESaM3mr`（名「飞狗500g(不限时）」），43 个节点。
- 影响：旧 4 个账号出口监听（17891-4）和 `qq-out-*` fallback 组只写在前一个「飞狗」profile `Ra7PhtQoCFNY` 的增强文件 `m8zlePLCamsp.yaml` / `gAtsDMkdXURm.yaml` 里；新订阅 profile 的增强文件是空的 `mmovUXODZywS.yaml` / `ggrGi69rVV4t.yaml`，切换后 `clash-verge.yaml` 只剩 `7897/7898/9097`，17891-4 不监听；项目日志全部账号 `ERR_CONNECTION_CLOSED`，`proxy_pool` 每 60s 热重载也无效。
- 修复：
  - 把 4 个 qq listener 写入新 profile 的 `profiles/mmovUXODZywS.yaml`（含 `ofm-lb-in` 7898）；
  - 把 `qq-out-*` fallback 组写入 `profiles/ggrGi69rVV4t.yaml`，并按新节点名替换：309 组原 `🇯🇵 日本-hy2 02 / 日本-Hy2` 不存在，改为主 `🇯🇵 日本-hy2`、备 `🇯🇵 日本Anytls 07 / 日本Anytls 03 / 新加坡Anytls 04`；
  - 重启 Clash Verge 后 17891-4 全部监听；实测四出口对 `pd.qq.com` 均 200；`proxy_check` 全部 `ok=true`；
  - 当前出口 IP：217=209.9.201.38（香港Anytls05）、337=115.21.54.209（韩国家宽01）、142=1.162.7.130（台湾Hinet-03，旧期望IP更新）、309=212.192.221.49（日本-hy2，旧期望IP更新）；`data/proxies.json` 已同步。
- 注意：以后换订阅/切 profile 时，新 profile 必须重新挂同一套 merge/groups（或复制到它自己的 option.merge/option.groups 对应文件），`data/proxies.json` 的四个监听地址不用改；节点名变化时更新 groups 里的 proxies 列表。
- 备份：`profiles/mmovUXODZywS.yaml.bak_before_newsub`、`profiles/ggrGi69rVV4t.yaml.bak_before_newsub`、`data/proxies.json.bak_newsub`。

### 11.10.20 Codex 会话只走美国/允许辖区节点 + 固定节点不自动切换（2026-12-21 凌晨）

- Clash 运行模式由 `global` 切为 `rule`（写入 `config.yaml` / `clash-verge.yaml` 并重启验证持久化）；否则 global 模式忽略规则，Codex 流量会跟随 GLOBAL 节点漂移。
- 新订阅 profile `RQHXhESaM3mr` 的增强文件：
  - `profiles/ggrGi69rVV4t.yaml` 追加 `codex-allowed`（`type: select`，手动固定，不自动切换），节点顺序：6 个 🇺🇸 美国Anytls（`美国Anytls 05` 为默认）→ 英国/德国/法国/新加坡/日本/台湾/韩国允许辖区；不含香港/中国/土耳其/瑞士。
  - `profiles/rS97lOxrDS3D.yaml` prepend 规则：`openai.com / chatgpt.com / oaistatic.com / oaiusercontent.com / openai.org / auth0.com` 以及 `DOMAIN-KEYWORD,openai` → `codex-allowed`（先于原有 `🐶` 规则）。
  - 当前 `codex-allowed` 固定选中 `🇺🇸 美国Anytls 05`；`🐶` 也固定到 `美国Anytls 05`（避免默认路由漂移）；`qq-out-*` fallback 组保持原有容灾切换。
- 验证：`curl -x 127.0.0.1:7897 https://chatgpt.com/` 200、`https://api.openai.com/v1/models` 401（正常未鉴权）；sidecar 日志显示 `chatgpt.com:443 match DomainSuffix(chatgpt.com) using codex-allowed[🇺🇸 美国Anytls 05]`、`api.openai.com using codex-allowed[...]`、普通流量 `using 🐶[🇺🇸 美国Anytls 05]`；`/proxies/codex-allowed` now=`🇺🇸 美国Anytls 05`；重启 Clash 后 `mode=rule` 保持。
- 注意：Clash Verge 的「全局模式」会把流量直接交给 GLOBAL 并绕过规则；需要保持规则模式。以后换订阅 profile 需同样挂载 merge/groups/rules 增强文件。
- 备份：`profiles/{mmovUXODZywS,ggrGi69rVV4t,rS97lOxrDS3D}.yaml.bak_before_codexrule`、`config.yaml.bak_before_codexrule`、`clash-verge.yaml.bak_before_codexrule2`。

### 11.10.21 今日超时未发修复 + 新订阅节点大面积失效应急（2026-12-21 下午）

- 现象：15:53 `/api/state` `overdue_count=1`：#285（309→「小乔大王来了」）attempts=4，last_error「发布未执行，15 分钟后重试：主号/337/三号 打开首页失败」，scheduled_at 被推到 16:06；今日已发 3 / 容量 14。
- 根因：新订阅节点大面积 503/504（43 个节点仅 `🇨🇭 瑞士 01`、`🇯🇵 日本-hy2`、`🇯🇵 日本anytls 07` 可用），`qq-out-*` fallback 组的原主/备用节点全挂，17891-3 出口 `pd.qq.com` 000，账号浏览器 `ERR_CONNECTION_CLOSED`；重试多次仍失败。
- 修复：
  - `profiles/ggrGi69rVV4t.yaml` 4 个 `qq-out-*` 组把当前可用 3 个节点放到列表最前：217→日本anytls07、337→瑞士01、142→日本-hy2、309→日本-hy2（原节点保留在后面备用）；重启 Clash 后 17891-4 `pd.qq.com` 全部 200；`data/proxies.json` 期望 IP 更新为 217/142/309=54.238.220.164、337=107.189.4.76。
  - 手动 `POST /api/posts/285/publish` 立即发布；15:58:52 发布成功（feed `B_3ddc286bf22c03001441152216104564050X60`），attempts=4 但 last_error 清空，状态 published。
  - Clash 规则模式被重启重置为 global，已通过控制器 PATCH `/configs` 恢复 `mode=rule`；`codex-allowed` 原固定节点 🇺🇸 美国Anytls 05 也已失效，切换到可用允许节点 `🇯🇵 日本anytls 07`，chatgpt.com 200。
- 结果：`/api/state` 今日已发 4、今日已排 10、容量 14、`overdue_count=0`、`queue=0`、`last_error=""`；4 个账号 `proxy_check` 全部 ok，登录态 true；剩余 10 条按 16:06 起继续自动发布。
- 备份：`profiles/ggrGi69rVV4t.yaml.bak_before_workingnodes`、`data/proxies.json` 已更新。

### 11.10.22 频道扩展排期「立即发布」（2026-12-21 下午）

- 前端 `/expand` 排期 tab：左侧每张 `scheduled` 排期卡片右侧加「立即发布」快捷按钮（`data-pub-jid`，阻止冒泡不触发选卡）；点击排期卡片后的右侧详情操作行也加 `#sjPublishNow`「立即发布」按钮；点击后 confirm，调用 `POST /api/expand/schedule/job/<id>/publish_now`，成功后 toast「已开始立即发布 #id」并刷新。
- 后端 `expand.start_publish_now(app, job_id)`：校验任务存在且 `status='scheduled'`、账号启用、频道未禁用、账号已加入频道、帖子未删除/跳过；用 SQL 原子占用 `UPDATE expand_jobs SET status='publishing' WHERE id=? AND status='scheduled'`，防止与后台 `tick_publish` 重复发布；占用成功后后台线程调用 `_publish_job(app, fresh)`，成功写 published/feed，失败走原有重试（`_retry_delay_minutes`）或 failed；`tick_publish` 到期循环开头增加 fresh status 复查，已被立即发布占用的任务跳过。
- 新增路由 `POST /api/expand/schedule/job/<id>/publish_now`（`expand_web.py`），冲突/状态不对返回 409。
- 验证：单测 65 项通过；临时 DB 测试 `start_publish_now` 首次返回 `{ok:true,status:'publishing'}`、二次调用返回 409/错误、mock 发布后状态 published；Chrome 实测 24 张排期卡片均显示「立即发布」按钮、详情按钮存在、无 JS 报错、UI 自查无内联样式。
- 备份：`expand.py.bak_pubnow`、`expand_web.py.bak_pubnow`、`static/expand.js.bak_pubnow`。

### 11.10.23 频道扩展「已发布」tab（2026-12-21 下午）

- `/expand` 顶部页签改为 `cols-6`：频道 / 排期 / **已发布** / 已通过 / 账号 / 记录；新增 `#c-pub` 计数（`jobs.filter(status==='published').length`）。
- 左侧列表只显示 `status='published'` 的扩展任务，按 `published_at` 倒序；卡片复用 jobCard 缩略图；点击卡片右侧 `jobDetail()` 显示已发布 #任务/帖子、频道/账号/排期时间/发布时间/作者、图片网格（`media_urls`）、正文摘要、feed；切换 tab 时清空选中并自动选最新一条已发布；搜索/账号筛选沿用 deliveries 数据。
- `style.css` 新增 `.segmented.cols-6` 紧凑 6 列样式；`docs/ui-design-system.md` 已登记。
- 验证：Chrome 实测 tabs 显示 `已发布 7`，左侧 7 张卡片，右侧显示 `已发布 #67 · 帖子 #313` 及发布时间/feed/图片，无 JS 报错，UI 自查无内联样式。
- 备份：`static/expand.html.bak_pubtab`、`static/expand.js.bak_pubtab`、`static/style.css.bak_pubtab`。

### 11.10.24 频道扩展发帖默认末尾追加引流图（2026-12-21 下午）

- `config.yaml` 新增 `expand.trailer_image: data/media/expand/link_white_center.png`（由 `downloads/link_white_center.png` 复制进 media_dir，保证 `/media/...` 可预览）；DEFAULTS 同默认。
- `expand.trailer_image_path(cfg)` 解析配置路径（相对项目根）；`apply_trailer_image(app, post)` 在 `_publish_job` 加载帖子后把引流图放到 `local_media` 最后：去重（已有同路径先移除）、按 `target.max_images_per_post`（默认9）截断原图保证尾图不被挤掉；定时发布、立即发布、手动「发一条」都经过 `_publish_job`，所以都自动带尾图。
- `attach_job_media(job)` 对 `scheduled/publishing` 任务把同一张尾图追加到展示 `media_paths` 最后（已发布历史不追加，避免误显示）；一键自动排期新建/重排/保留的排期在 `/expand` 详情图片网格里都会显示尾图在最后；实测第一张排期卡片从 5 图变 6 图，最后 `/media/expand/link_white_center.png` 加载成功 1080x1080。
- 排期详情提示文案更新；单测 65 项通过，UI 自查无内联样式。
- 备份：`expand.py.bak_trailer`、`config.yaml.bak_trailer`。

### 11.10.25 发现并加入：面向二次元搜索 + 发帖受限频道过滤（2026-12-21 下午）

- **搜索词方案**：`config.yaml`/`DEFAULTS` 的 `expand.discover.keywords` 由泛流量词 `二次元/动漫/cosplay/galgame/美女/壁纸/游戏/手游/宅男/模玩/福利` 改为 32 个二次元分层词：核心 ACG（二次元/ACG/动漫/动漫壁纸/动漫头像/番剧/漫画/漫展/cosplay/galgame/美少女游戏/乙女游戏/视觉小说/同人/插画/画师/手办/模玩/谷子/痛包/vtuber/虚拟主播/宅舞）+ IP 游戏（原神/崩坏星穹铁道/绝区零/鸣潮/明日方舟/蔚蓝档案/碧蓝航线/初音未来/东方Project）。移除泛 `美女/福利/游戏/手游/宅男`，减少「附近人单身美女交流/美女二手闲置」类频道。
- **评分过滤**：`ACG_STRONG_KEYWORDS` 强相关词只按频道自身 `name+description+raw_labels` 命中，`source_keyword` 不再直接算命中；`filter_candidates` 硬门槛：至少 1 个强 ACG 词、且无 `NEG_KEYWORDS`（附近人/单身/二手/闲置/招聘/校园/贷款等）；弱词（美女/壁纸/游戏/资源等）仅作小幅加分；`score_channel` 基准分 58 + 强词 12/个上限 36 + 弱词 + 活跃/成员加分，负向 -30/个。
- **发帖限制过滤**：`detect_post_restriction()` 正则识别「加入满N天/N小时内不能/才可发帖/发言/发布」「仅管理员可发」「全员禁言/发帖需审核」等；`filter_candidates` 在搜索元数据阶段直接跳过并日志；`join_channel` 加入前扫描频道页 body/placeholder/title/aria-label 与频道描述，加入后再点开编辑器 probe 一次，命中返回 `发帖限制:...`；`run_auto_join` 收到该原因后把频道置 `status='blocked', disabled=1`（membership blocked），后续不再自动加入/排期，也不暂停账号。
- 验证：新增 `test_acg_filter_and_post_restriction` 单测（4 个候选仅保留 ACG 频道；5 类限制文本命中，普通「禁止发黄赌毒」不误伤），全套 66 项通过；web 已重启，`/api/expand/state` 返回新 32 关键词。
- 备份：`expand.py.bak_acgrestrict`、`config.yaml.bak_acgrestrict`。

### 11.10.26 「发现并加入」不可打断 + 暂停/继续 + 进度（2026-12-21 下午）

- **不可打断**：`run_discover_and_join` 全程持有 `_RUN_LOCK`（`run_discover(...,_locked=True,_keep_running=True)` + `run_auto_join(...,_locked=True)`），发现与加入之间的间隙也不会被其它 discover/join 抢跑；服务端后台线程 + 前端 keepalive 保留，切页面/关闭页面任务继续；前端运行期间禁用「发现并加入」「只跑自动加入」。
- **暂停/继续**：`_TASK_PAUSE` Event + `set_task_paused()`；`POST /api/expand/task/pause {paused}`（无任务暂停时 409）；暂停检查点：打开账号前、每个关键词、每页搜索前、筛选/写入候选、每个候选频道、加入前；暂停时任务线程死等不释放 `_RUN_LOCK`、状态写 `paused:true, running:true`，继续后从当前步骤继续。
- **进度上报**：`expand_status` 新增 `paused/progress/stage/keyword_index/keyword_total/current_keyword/page/pages/total/index/current_channel/current_account/joined/failed/skipped/scanned/matched/saved/detail`。进度：搜索 2–55%、筛选/写候选 56–58%、加入 60–99%、完成 100%。`/expand` 左栏 `#taskProgress` 原生 `<progress>` 条 + 文案（阶段 / 搜索词 x/32 / 页 / 频道 x/y / 扫描/达标/入库/加入/失败/跳过 / 百分比 / 暂停提示）；运行/暂停时出现 `#btnPauseTask`（暂停/继续），原扩展总开关改名为「暂停扩展/开启扩展」避免混淆。
- 验证：单测 66 项通过；Chrome 实测初始 `#btnDiscover` 正常、`#btnPauseTask` / `#taskProgress` 隐藏、`#btnToggle` 文案「暂停扩展」、无 JS 报错；无任务时 `POST /api/expand/task/pause` 返回 409 文案。
- 备份：`expand.py.bak_pauseprog`、`expand_web.py.bak_pauseprog`、`static/{expand.html,expand.js,style.css}.bak_pauseprog`。

### 11.10.27 频道扩展每号每日额度改为 3 条（2026-12-21 下午）

- `config.yaml`：`expand.max_posts_per_account_day: 3`、`expand.schedule.max_per_account_day: 3`、`max_total_per_day: 12`；`expand.py` DEFAULTS 与 `expand_web.py`/前端 fallback 默认同步为 3/12；settings `expand_schedule` 更新 `max_per_account_day=3, max_total_per_day=12`。
- 排期状态显示：扩展库存 `per_account_day=3`、`daily_total=12`；每号库存目标 = `inventory_days × 3`（当前 settings `inventory_days=5` → 每号15、总目标60）；当前库存33/60（可见已通过池仅2条，等下批已通过后可继续补满）。
- 验证：单测 66 项通过；Chrome 实测排期页「每号每日 3 条 · 每天 12 条」、账号今日额度 `x/3`；无 JS 报错。
- 备份：`expand.py.bak_3perday`、`expand_web.py.bak_3perday`、`static/expand.js.bak_3perday`、`config.yaml.bak_3perday`。

### 11.10.28 发现并加入面向男性用户，过滤百合/乙女等（2026-12-21 下午）

- 搜索关键词移除 `乙女游戏`，改为 `男性向`（`config.yaml` 与 DEFAULTS 同步，32 词）。
- `ACG_STRONG_KEYWORDS` 移除 `乙女`、加入 `男性向`；`NEG_KEYWORDS` 新增 `百合 / 乙女 / 女性向 / 女频 / 腐女 / 耽美 / 男男 / 双男主 / 逆后宫`，`filter_candidates` 命中任一负向词直接跳过，因此百合向、乙女向、女性向频道不进候选。
- 测试新增 `百合二次元交流`、`乙女游戏交流` 两个候选应被过滤；全套 66 项通过；web 已重启，配置确认 32 个关键词含 `男性向`、不含 `乙女游戏`。
- 备份：`expand.py.bak_malefilter`、`config.yaml.bak_malefilter`。

### 11.10.29 频道扩展素材来源修复：共享池复用主频道已排期/已发布帖子（2026-12-21 下午）

- 问题：`pick_content_post` 之前只取 `p.status='approved'` 且未被扩展占用的帖子；待审点「通过并排期」后帖子变主频道 `scheduled`，仍在 `post_pool` 但被排除，导致扩展一键排期素材见底（可见已通过仅2条）。
- 修复：`pick_content_post` 改为从共享 `post_pool` 取 `p.status IN ('approved','scheduled','published')` 的纯图文帖，仍排除已被扩展任务 `scheduled/publishing/published` 占用的帖子（每条素材扩展只复用一次，同频道同帖唯一）；主频道已排期/已发布帖子继续作为扩展素材，不再因「通过并排期」断供。
- 实测重启后扩展一键排期自动填满：`inventory_count=60/60`（settings `inventory_days=5`，每号每日3条，每天12条），每号库存 15/15；分布 12-21 5条、12-22~12-25 各12条、12-26 7条；overdue=0。发布台已通过 tab 仍按原规则隐藏已排期/已发布。
- 验证：新增 `test_pick_content_post_reuses_main_scheduled_and_published` 单测，全套 67 项通过。
- 备份：`expand.py.bak_reusesched`、`static/expand.js.bak_reusesched`。

### 11.10.30 「通过」只进入已通过池，不再直接排主频道（2026-12-21 下午）

- 后端：`Store.approve_to_pool(post_id)` 把 `pending/failed/approved/rejected` 置为 `status='approved', scheduled_at=NULL, reviewed_at=now, rejected_at=NULL, pinned=0, last_error=NULL` 并 `INSERT OR IGNORE post_pool(... added_by='approve')`；`POST /api/posts/<id>/approve` 改为调用 `approve_to_pool`（不再 `Planner.schedule_one`），已 scheduled/publishing/published/deleting/deleted 状态返回 409；响应 `{ok:true,status:'approved',in_pool:true}`。`Store.approve()` 仍保留给 `plan_fill`/`schedule_one` 内部排期使用。
- 前端 `app.js`：卡片快捷按钮/详情主按钮文案改为「通过」/「通过（进入已通过池）」，批量通过文案同步；详情页对 pending/rejected 不再显示排期时间输入框；卡片/详情/批量通过后 toast「已通过，进入共享已通过池（未排主频道）」；之后由发布台一键排期/频道扩展一键排期按库存分配。
- 验证：新增 `test_approve_to_pool_does_not_schedule`（pending→approved、scheduled_at NULL、in_pool=1、可见已通过+1），全套 68 项通过；实时 API 临时帖验证返回 `{ok:true,status:'approved',in_pool:true}` 后清理；Chrome 待审/已跳过卡片按钮标题确认「通过（进入已通过池）」。
- 备份：`store.py.bak_approveonly`、`web.py.bak_approveonly`、`static/app.js.bak_approveonly`。

### 11.10.31 发布台保存修改失败的修复（2026-12-21 傍晚）

- 现象：发布台编辑正文/图片/版块后点「保存修改」没有反应或一直不保存。
- 根因：`web.py` `_route_patch()` 开头已 `body = self._json()` 读取并消费了请求体，`/api/posts/<id>` 分支又调用 `self._patch_post(int(parts[2]), self._json())` 第二次读 body；第二次 `rfile.read(Content-Length)` 阻塞等待已不存在的字节，PATCH 500/连接断开，前端收不到响应所以无法保存。
- 修复：该分支改为 `self._patch_post(int(parts[2]), body)`，复用已解析 body。
- 验证：Chrome 实测修改正文点保存出现 toast「已保存」，网络 `PATCH /api/posts/423 → 200`，数据库文本更新成功（临时测试修改已还原）；单测 68 项通过；服务已重启。
- 备份：`web.py.bak_patchsave`。

### 11.10.32 频道扩展预设引流文案（追加正文末尾）（2026-12-21 傍晚）

- `expand_jobs` 新增列 `extra_text TEXT DEFAULT ''`（`ensure_schema` 自动 ALTER 迁移）；`config.yaml`/DEFAULTS 新增 `expand.traffic_text: "（AI角色女友/漫画）↓"`；DB setting `expand_traffic_text` 优先（用 `__unset__` 哨兵区分「未设置」与「保存为空」）。
- 文案处理 `expand.append_traffic_text(text, extra)`：放正文最后，前面换行；若正文已以该文案结尾则不重复；总长超 1000 时截断原正文保留引流文案。发布 `_publish_job` 时优先用该 job 的 `extra_text`，否则用当前全局预设，自动追加到 `post["text"]`（不改共享 posts 表，避免污染主频道）。
- `/expand` 排期页新增「预设引流文案」卡片：textarea `#trafficPresetText`（默认 `（AI角色女友/漫画）↓`）+ 「保存预设」`#trafficSave` + 「一键应用到所有帖子」`#trafficApply` + 状态提示；排期详情显示每条的「正文末尾引流文案」。已点击一键应用：60/60 条待发排期 `extra_text` 写入预设；新排期发布也会自动追加当前预设。
- API：`POST /api/expand/traffic/save {text}` 保存预设；`POST /api/expand/traffic/apply {text?}` 保存并 `UPDATE expand_jobs SET extra_text=? WHERE status='scheduled'`；`/api/expand/state` 的 `schedule` 增加 `traffic_text / traffic_applied`。
- 验证：新增 `test_traffic_text_append_and_apply`（换行/去重/1000 截断/写库），全套 69 项通过；Chrome 实测排期页预设文案与按钮、排期详情显示引流文案，无 JS 报错。
- 备份：`expand_store.py.bak_trafficpreset`、`expand.py.bak_trafficpreset`、`expand_web.py.bak_trafficpreset`、`static/expand.js.bak_trafficpreset`、`config.yaml.bak_trafficpreset`。

### 11.10.33 预设引流文案：一键去除 + 排期详情显示（2026-12-21 傍晚）

- 新增 `POST /api/expand/traffic/remove`：把 setting `expand_traffic_text` 保存为空字符串（因 `__unset__` 哨兵，后续不再回退 config 默认），并 `UPDATE expand_jobs SET extra_text='' WHERE status='scheduled'`，返回 `removed` 与最新 schedule；选「保存预设」输入新文案后可再次应用。
- `/expand` 排期设置卡片新增 `#trafficRemove`「一键去除预设文案」按钮（与「保存预设」「一键应用到所有帖子」并排）；`trafficAction(action)` 统一处理 save/apply/remove，toast 提示去除条数。
- 排期详情卡片 `scheduleJobDetail` 新增「发布正文预览（末尾自动附加预设引流文案）」`.preview-box#sjPreview`，按 `appendTrafficPreview(正文, 预设)` 实时显示最终发布文本（改正文时即时更新）；底部显示「正文末尾引流文案：xxx」或「当前未启用预设引流文案」。
- 实测 remove 清空60条、apply 重新写入60条，当前 60/60 已应用，详情预览显示 `眼淚
（AI角色女友/漫画）↓`；单测 69 项通过；Chrome 无 JS 报错。
- 备份：`expand_web.py.bak_trremove`、`static/expand.js.bak_trremove`。

### 11.10.34 频道扩展排期按频道平铺 + 发现任务卡住修复（2026-12-21 傍晚）

- **排期频道平铺**：`expand.plan_schedule` 末尾调用 `_rebalance_scheduled_channels(dbp, acc_channels)`，按账号把未钉住的 scheduled 扩展任务在已加入频道间按最小计数轮转移动（保留原 scheduled_at/account_uin，只改 guild_number；冲突跳过；幂等）。实测 60 条排期：217 三个频道 5/5/5（原 pd32871274 为 0），142 两频道 7/8，309 两频道 7/8，337 仅加入 pd83112089 15 条；7 个 joined 频道全部有帖。`POST /api/expand/schedule/plan` 结果新增 `rebalanced`，前端 toast 显示。
- **发现并加入卡住**：状态 `expand_status` 停在 `running:true phase=discover current_keyword=动漫头像`，原因是上一次后台任务在服务重启时线程消失但 DB 状态残留 running，前端按钮一直禁用；另 `_search_keyword` 的 `page.evaluate(fetch)` 无超时，网络卡住会永久挂起。
  - 新增 `expand.recover_stale_task(dbp)`：当 `_RUN_LOCK` 未占用但 status 仍在 discover/join/task 阶段 running 时，重置为 `running=false, paused=false, phase=task_interrupted, error=上次任务因服务重启中断，请重新点击「发现并加入」`；`/api/expand/state` 每次读取调用。
  - `_search_keyword` 内 fetch 加 AbortController 30s 超时，超时返回 `retcode=-1` 记日志并继续下个关键词，不再无限挂起。
- 验证：单测 71 项通过（新增频道平铺幂等测试、stale 状态恢复测试）；重启后 `/api/expand/state` 自动清除卡死状态，`/api/expand/schedule/plan` `rebalanced=0` 幂等；Chrome 页面按钮恢复可用；修复 `btnPauseTask` 先 toggle hidden 又被 className 覆盖导致常显的问题（现无任务时隐藏）。
- 备份：`expand.py.bak_balance`、`static/expand.js.bak_balance`、`expand_web.py.bak_stalestatus`。

### 11.10.35 频道扩展今日补满到午夜 0 点（2026-12-21 晚）

- 现象：今天（12-21）扩展已发 4 条、已排仅 3 条（18:21 / 19:55 / 21:31），21:31 之后到 0 点没排期；全库 scheduled 60/60 = 库存目标，创建循环 `inv_total >= inventory_target` 直接停手，不再补今天空档。
- 修复（`expand.plan_schedule`）：
  - 扩展窗口改为 `["12:30", "00:00"]`（`expand.DEFAULTS`、`config.yaml`、DB settings `expand_schedule`、`expand.js` 兜底）；`_sched_day_window` 对结束 `00:00` 按当天 `23:59:59` 处理，不跨到次日日期。
  - 创建循环对 `off == 0`（今天）不受整体库存 `inventory_target` 和单号库存 `inv_acc_cap` 拦截，仍严格受每号每日 `max_per_account_day`、每日总量 `max_total_per_day`、同号 120 分钟间隔、主频道前后 60 分钟避让（过去主帖按 120 分钟 gap）约束；今天排完后再回收最晚的未钉住未来排期（`_trim_future`：只删 `scheduled_at` 日期 > 今天且 `pinned=0` 的 scheduled job，被删任务帖子自动回到共享已通过池），保持整体库存 60/60、每号 15 条。结果新增 `trimmed` 字段并写日志。
- 实测（12-21 18:06）：后台排期自动补出 #161（142→pd68645320 23:12:38）和 #160（337→pd83112089 23:31:17），回收 2 条最晚未来排期；今日扩展排期 5 条（18:21 309 / 19:55 142 / 21:31 337 / 23:12 142 / 23:31 337）+ 已发 4 条，最后一条 23:31 贴近 0 点；后续日期 12-22~25 各 12、12-26 7，库存仍 60/60（四号各 15）。再点一键排期 `created=0, trimmed=0` 幂等。
  - 无法再多的原因：309 今日已 3/3（2 发 + 1 排）；217 剩 1 个额度但主频道 19:34/22:00/23:35 排期 + 120 分钟间隔无可用时段；142、337 各剩 1 个额度，但 23:12/23:31 再加 120 分钟已到次日 01:12/01:31 超出 0 点。
- 单测 72 项通过（新增 `test_schedule_fills_today_until_midnight`：铺满 6 条库存后今天补位、回收最晚未来排期、再排幂等）；UI 自查 `grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出。
- 备份：`expand.py.bak_today`、`static/expand.js.bak_today`、`config.yaml.bak_today`、`tests/test_expand.py.bak_today`、`data/qq_feed.db.bak_today`。

### 11.10.36 「发现并加入」扫不出新频道修复（2026-12-21 晚）

- 现象：`发现并加入` 18:10:51–18:13:19 跑完扫描 553、达标 6、入库 0、加入 0，频道数不增加。
- 诊断（`_tmp/diag_discover_funnel.py`，账号 217 实跑 32 词×2 页，原始 545 个频道）：
  - `max_members=3000` 卡掉 268 个（搜索结果的成员数中位数 2932、75 分位 22000，大量 ACG 频道 >3000）；仅 7 个通过成员范围且 6 个已加入、1 个已删除；
  - `parse_active` 只认「单天 N 人活跃」，不认「近期 N 人活跃」，且 `filter_candidates` 活跃判断只看 `recent_posts_7d`/`recent_joins`，不看 `daily_active`，导致 139 个「只显示活跃人数」的频道被误判不活跃；
  - `POST_RESTRICT_PATTERNS` 第 4 条 `(禁止|不允许…).{0,6}(发帖|发言|发布…)` 误伤内容规则：把「禁止一切打广告发布」「不允许开黄腔，发布」当成发帖限制过滤。
- 修复（`expand.py` / `config.yaml`）：
  - `max_members` 3000 → 100000（DEFAULTS 与 config.yaml）；`min_members` 仍 200；
  - `parse_active` 支持 `单天/今日/当日/近期/近7天/近一周 N 人活跃` 与 `N条发言/N发言`；
  - 活跃条件改为 `周发帖 >=10 OR 近期加入 >=10 OR daily_active >=10`；
  - 发帖限制正则收紧为「禁止/不允许/不能/无法/暂不/不支持 + 可选任何/一切/直接… + 可选在本频道… + 发帖/发言/发布(排除广告/引流/色情/黄/违规/垃圾/刷屏/外链/链接)/说话/评论」，新增 3 个误伤与 3 个真限制单测。
- 实测（18:27:30 重启后点发现并加入）：扫描 551、达标 50、入库 44 个候选；自动加入成功 7 个（217 加入 动漫番剧 pd91913611、二次元游戏壁纸频道 pd55623102；142 加入 AniMirage·次元幻境 壁纸库 pd87186628、二次元动漫壁纸 0z252onhdg；337 加入 Cos星穹宅舞图鉴 pd75931022、二次元游戏壁纸天堂 pd54566034；309 加入 Cosplay/jk甜妹社区 pd64018344），失败 0，跳过 37（各账号今日加入已达 3/天上限，剩余 37 个 candidate 明天可继续「只跑自动加入」）。频道总数 6 → 13 joined + 37 candidate。
- 单测 73 项通过（新增 `test_discover_yield_member_cap_and_active_parsing`，更新 `test_filter_and_score` 大频道样例为 150000）。
- 备份：`expand.py.bak_yield`、`config.yaml.bak_yield`、`tests/test_expand.py.bak_yield`。

### 11.10.37 频道扩展顶栏发布概况 + 未发布预警（2026-12-21 晚）

- **后端**：`expand.publish_overview(app)`（`/api/expand/state` 新增 `overview` 字段）：
  - 今日扩展已发/今日已排/每日额度（活跃账号数 × 每号每日额度）、待发排期/库存目标/库存天数、共享已通过可分配、下次排期（时间+频道+账号+帖子）、最近发布时间/频道/帖子；
  - 未发布预警 `overdue_jobs`：`scheduled` 到点超过 180 秒（`EXP_OVERDUE_GRACE_SECONDS`）或 `attempts>0 && last_error` 的重试中任务、`publishing` 卡住超过 10 分钟、`failed` 失败任务（频道已删除/禁用/拉黑或帖子已删除的陈旧失败自动排除）；每条带 `kind/status/overdue_seconds/last_error/guild_name/post_title`；
  - 账号状态：`login_ok/paused/pause_until/paused_reason/auth_hours_left/auth_expired/proxy_ok（30s 缓存 TCP 探活）/has_channel/joined_channels`；`schedule_enabled/extension_enabled/extension_paused/last_schedule/joined_channels/candidate_channels/today_joined/auth_warn_hours`。
- **前端 `/expand`**（全部复用发布台既有类名与 `style.css`，只新增 `.status-pill.clickable`）：
  - 顶栏右侧新增药丸：`今日 X/Y`、`排期 N/目标`、`下次 HH:MM`、`预警 N`（>0 红色闪烁，点击跳到第一条预警任务）、`账号状态`（头像叠放 + x/y 可用/掉线/暂停/代理异常）、`扩展运行中`；
  - 头部下方新增 `#exp-banner`（暂停账号 > 掉线 > 代理异常 > 票据将过期 > 扩展关闭/暂停 > 自动排期暂停 > 发现任务暂停 > 排期失败 > 库存为 0 > 无可用账号 的优先级提示）、`#exp-overdue-alert`（逐条列出未发布预警，点击 scheduled 跳排期详情、failed 跳记录详情；新预警 toast + 桌面通知）、`#exp-overview-card`（今日已发/已排、待发排期、可分配已通过、下次/最近发布、已加入频道/候选/今日新加入/账号可用/预警构成/上次排期）；
  - 标题栏同步警示 `⚠ N 条未发预警 · ⚠ N 个账号掉线 · 频道扩展 · QQ频道发布台`；`statusText()` 补充今日扩展与预警数。
- 验证：单测 74 项通过（新增 `test_publish_overview_overdue_and_accounts`）；Chrome 实测 `/expand` 无 JS 报错，顶栏显示「今日 2 / 12」「排期 60 / 60」「下次 19:55」「预警 1」「账号 4/4 可用」「扩展运行中」，预警条列出 #130 失败（no-request 截图，19:09），点击跳转记录 tab 显示失败详情；截图 `logs/expand_overview.png`；`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出。
- 备份：`expand.py.bak_overview`、`expand_web.py.bak_overview`、`static/expand.html.bak_overview`、`static/expand.js.bak_overview`、`static/style.css.bak_overview`、`docs/ui-design-system.md.bak_overview`、`tests/test_expand.py.bak_overview`。

### 11.10.38 解决今日未发布报警：频道「暂无发帖权限」（2026-12-21 晚）

- 报警：作业 #130（3092213701 → 网盘资源分享|动漫|游戏|漫画 pd96661637，帖子 #375）19:09 排期，连续 3 次 `no-request` 失败；补位作业 #168（帖子 #169）19:16 同样 `no-request` 失败。
- 根因（Chrome 实测点击发表时的完整网络/页面日志）：
  - 该频道点击「发表」后客户端直接弹 toast **「暂无发帖权限」**，不会发出 `PublishFeed` 请求；版块弹窗里交流区/动漫/电影/游戏全部 `disabled`，只能选「不选择版块」。这是账号在该频道无发帖权限，不是草稿或按钮遮挡。
  - 旧逻辑把 `no-request` 当按钮未就绪重试 3 次，最终记成 `no-request` 失败且每轮重新上传图片，旧草稿预览删不干净（删除 3 张后按钮失效），出现 12 个预览与 5 个期望不符，进一步触发客户端静默校验失败。
- 修复：
  - `publisher._wait_result`：无请求时检测页面提示 `(暂无发帖权限|没有发帖权限|无发帖权限|暂无发布权限|发帖权限不足|无权发帖|暂时无法发帖…)`，立即返回 `no-permission: 页面提示「…」`；`publish_post` 遇到 `no-permission` 不再重试点击。
  - `expand._is_permission_text()` + `_publish_job`：权限类失败直接 `status='failed'`（不重试），把频道置 `status='blocked', disabled=1`、成员关系置 `blocked` 拉黑；返回 `permission_denied=true`。
  - `plan_schedule`：scheduled 任务的原频道被禁用/拉黑/未加入时，不再直接标 failed，而是改派到同账号其它可用频道（按已排任务数最少、避开同帖冲突，保留原排期时间）。
  - `POST_RESTRICT_PATTERNS` 增加发帖权限/禁言类文本（加入/发现阶段也能识别）。
  - 草稿清理增强：`publish_post` 清草稿后若仍有残留预览，刷新页面重新进入编辑器再清（最多 2 轮）；上传后预览数与期望不一致（含多于期望）时再刷新清草稿重传一次，仍不一致就清掉残留并抛 `PublishError`（不再带着多余预览去点发表）；发布失败后也清一次草稿。
- 处置与验证：
  - 拉黑 `pd96661637`（status=blocked, disabled=1），309 剩 3 个可用频道；#130 错误更新为 `no-permission: 页面提示「暂无发帖权限」…`；调用一键排期后 #168 自动改派到 `pd60758920`（12-26 20:39:58），库存 60/60 保持。
  - `/api/expand/state` overview：`overdue_count=0, failed_count=0, scheduled_count=60/60, today_scheduled=4, next_at=19:55:35`；Chrome 实测顶栏「预警 0」（绿色）、预警条隐藏、标题无 ⚠、无 JS 报错。
  - 单测 74 项通过（`detect_post_restriction("暂无发帖权限")`、`_is_permission_text`、频道拉黑后 failed 任务不再计入未发布预警）。
- 备份：`publisher.py.bak_draftreload`、`publisher.py.bak_permblock`、`expand.py.bak_permblock`、`tests/test_expand.py.bak_permblock`。

### 11.10.39 已发布记录预览图补上引流尾图（2026-12-21 晚）

- 现象：`/expand`「已发布」tab 的帖子预览图片网格缺少发布时追加的引流图 `link_white_center.png`。
- 原因：`expand.attach_job_media()` 仅对 `scheduled/publishing` 追加尾图，`published` 被排除。
- 修复：状态条件改为 `("scheduled", "publishing", "published")`，已发布记录与排期一样在图片列表最后显示引流图（与真正发布内容一致）；`failed/rejected` 等不追加。
- 验证：单测 75 项通过（新增 `test_attach_job_media_includes_trailer_for_published`）；`/api/expand/deliveries?status=published` 的 `media_urls` 最后一项为 `/media/expand/link_white_center.png`；Chrome 实测已发布 #97 预览网格 2 张图（原图 + 引流图）均加载成功，无 JS 报错。今晚 19:55 的 #97 也在新发布器下发布成功（今日扩展 3/12）。
- 备份：`expand.py.bak_pubtrailer`、`tests/test_expand.py.bak_pubtrailer`。

### 11.10.40 #112「可畏」发布后帖子违规/审核中排查与修复（2026-12-21 晚）

- 现象：频道扩展 #112（337 → pd83112089 「galgame资源分享」，帖子 #336「可畏」）19:49 发布 API 返回 `retcode=0` 且生成 feed `B_3712296b9e6006001441152213398291500X60`，但频道列表看不到；作者自己打开直链显示正常（浏览2），其他账号打开显示 **「帖子违规」**（同批 #65「离恨烟」带同一迅雷链接也显示「帖子违规」，#170「呀吼！」在 pd87186628 也显示违规）。
- 原因：帖子文案里的 **迅雷网盘链接 `https://pan.xunlei.com/s/...` + 「二次元AI女友」广告式文案**触发频道/平台审核（图片本身最终可通过）。PublishFeed 接口当次仍返回成功，所以任务被记成 published，形成「已发布但频道不显示」。
- 处置：
  - 编辑 posts#336 文案去掉链接与「二次元AI女友」，改为 `可畏`；用已在该频道有正常过审记录的 1420286242 重新发布，feed `B_1a15296b6aa107001441152214154618220X60`；发布后短暂「帖子审核中」约 2–3 分钟，随后公开可见（频道首页「olive · 可畏 · 共6图」，直链无违规/审核中，浏览20）。
  - `expand_jobs#112` 最终：`post_id=336, account_uin=1420286242, status=published, scheduled_at=2026-12-21 21:31:17, published_at=2026-12-21 20:01:29, target_feed_id=B_1a15296b6aa107001441152214154618220X60`；已发布预览 6 张图（5 原图 + 引流尾图）。
  - 清理测试/重复 feed：删除 142 的 `B_7015…`（阿离）、`B_de14…`（带 AI 女友文案版）和 337 的 `B_6814…`（无链接但重复版）；`B_3712…` 已被平台清除（DelFeed5 返回 20074）。`posts#336` 从 `post_pool` 移除，避免旧文案再被自动复用。
  - 计划线程随后补出 #173（337 → pd75931022，20:51:54），今日剩余排期：20:51 #173、23:26 #161、23:31 #160。
- 备注：#65（帖子 #340「离恨烟」带同一迅雷链接）仍是隐藏违规状态，如需可见需同样去掉链接/广告文案后用正常账号重发。
- 备份：`data/qq_feed.db.bak_112fix`、`bak_112fix2`、`bak_112fix3`、`bak_112replace`、`bak_112clean`。

### 11.10.41 预设引流文案一键应用为空修复（2026-12-21 晚）

- 现象：点「一键应用到所有帖子」后，排期详情预览仍显示未应用预设文案。
- 原因：DB setting `expand_traffic_text` 之前被「一键去除/空应用」写成空字符串 `''`（`get_traffic_text` 用 `__unset__` 哨兵区分，所以不会回退 config 默认）；`#trafficPresetText` 有 `placeholder="（AI角色女友/漫画）↓"`，看起来像已填文案但实际 `value` 为空；点「一键应用」把空字符串写入 60 条 scheduled 的 `extra_text`，同时返回「已追加 60 条」，预览自然没有文案。
- 修复：
  - `expand_web.py` `/api/expand/traffic/apply`：`text` 为空返回 400「预设文案为空：请先输入预设文案再点「一键应用」」；当前生效文案为空也返回 400，不再把空字符串写入排期。
  - `expand.js` `trafficAction("apply")`：textarea 为空时直接 toast 报错并中止请求（「一键去除」仍单独清空）。
  - 已把预设恢复为 `（AI角色女友/漫画）↓` 并应用到全部 60 条 scheduled：`traffic_applied=60/60`，DB 60 条 `extra_text` 均为该文案。
- 验证：空 apply 返回 400；正常 apply 返回 `updated=60, text=（AI角色女友/漫画）↓`；Chrome 实测排期页「已显式应用 60/60 条待发」，排期卡片详情预览为 `甘雨秘书\n（AI角色女友/漫画）↓`，底部显示「正文末尾引流文案：（AI角色女友/漫画）↓」，无 JS 报错；单测 75 项通过。
- 备份：`expand_web.py.bak_applyempty`、`static/expand.js.bak_applyempty`。
- **再次变空修复（23:03）**：日志显示 23:02:09 又触发 `去除预设引流文案：60 条`（「一键去除预设文案」被点），DB 预设再次变空；23:03 起：
  - `/api/expand/traffic/apply` 当 body 的 text 为空时不覆盖已保存预设；若当前 DB 预设仍为空则自动回退 config 默认 `（AI角色女友/漫画）↓` 并写回 setting（不再报「预设文案为空」）；只有 config 默认也没有才 400。
  - 前端「一键去除预设文案」加 `confirm` 二次确认（防止误触清空）；去掉 apply 的空文案拦截，空文案直接请求后端走默认回退。
  - 修复 confirm 字符串被写成真实换行导致 `expand.js` 语法错误（`node --check` 通过）。
  - 已用空 text 调用 apply 验证：返回 `updated=60, text=（AI角色女友/漫画）↓`；DB setting 与 60 条 scheduled `extra_text` 均恢复为 `（AI角色女友/漫画）↓`，UI「已显式应用 60/60」，排期预览 `甘雨秘书\n（AI角色女友/漫画）↓`。
  - 备份：`expand_web.py.bak_applydefault`、`static/expand.js.bak_applydefault`。

### 11.10.42 单卡预设引流文案（2026-12-21 夜）

- 需求：频道扩展排期「每个单独的卡片」也要能应用自己的预设引流文案，而不只是全局一键应用。
- 后端：
  - `expand.TRAFFIC_NONE = "__none__"` + `effective_traffic_text(job, global_text)`：本卡自定义文案 > 全局预设；本卡 `extra_text == "__none__"` 时发布/预览不追加文案。`_publish_job` 改用该函数；`schedule_state.traffic_applied` 统计排除 `__none__`。
  - `POST /api/expand/schedule/job/<id>/update` 新增接受 `extra_text` 字段（普通文本按本卡自定义，`__none__` 表示本卡不追加；仅改文案不置 `pinned`，只有改时间/账号才 pin）。
- 前端排期卡片详情（`scheduleJobDetail` / `bindScheduleEditor`）：
  - 新增「本卡预设引流文案」textarea `#sjPreset`（默认显示本卡生效文案；输入时实时更新 `#sjPreview` 与底部 `#sjPresetNote`）。
  - 按钮 `#sjPresetApply`「应用到此帖」（只更新该 job 的 `extra_text`，不改全局、不动排期时间）、`#sjPresetDefault`「填入全局预设」、`#sjPresetClear`「移除此帖预设」（写 `__none__`，本卡发布不追加）。
  - 编辑正文后再点「保存修改」时若本卡文案有改动也会一并提交（空则写 `__none__`）。
- 验证：单测 76 项通过（新增 `test_effective_traffic_text_per_job`）；API 实测 job171 自定义 `本卡自定义↓` → `__none__` → 恢复全局均 ok 且 `pinned=0`；Chrome 实测卡片详情显示输入框与 3 个按钮，改文案预览实时变 `Cos一下神里绫华\n测试本卡文案↓`，清除后预览回到 `Cos一下神里绫华`、底部显示「本卡已设置：发布时不追加预设引流文案」，恢复后 60/60 全局文案；无 JS 报错。
- 备份：`expand.py.bak_perjob`、`expand_web.py.bak_perjob`、`static/expand.js.bak_perjob`、`tests/test_expand.py.bak_perjob`。
- **卡片列表直接加「应用预设」按钮（23:43）**：`jobCard` 的 `scheduled` 卡片操作区新增 `data-preset-jid` 按钮「应用预设」（在「立即发布」上方），点击不打开详情直接 `POST /api/expand/schedule/job/<id>/update {extra_text: 当前全局预设}`，toast 后刷新；全局预设为空时回退 config 默认 `schedule.traffic_default`（`schedule_state` 新增字段），详情「填入全局预设」同样回退默认。Chrome 实测排期 60 张卡片全部带「应用预设」按钮，点击 job171 从 `__none__` 恢复为 `（AI角色女友/漫画）↓`；之后重新全局应用 60/60。截图 `logs/expand_card_preset.png`。备份：`expand.py.bak_trafficdefault`、`static/expand.js.bak_cardpreset`。
- **点击后实时生效（23:48）**：之前应用/清除预设后要等 `refresh()` 全量返回或手动刷新，且已打开详情的 `schedEdit.preset_text` 缓存旧值不更新。现在：
  - 新增 `mergeJobResult(jid, r)`：用 update 接口返回的 `job` 合并更新 `state.schedule.scheduled`、`jobs` 以及当前 `schedEdit.preset_text`（清 presetDirty），随后立即 `renderAll()`；`refresh()` 改为后台静默对账。
  - 卡片「应用预设」、详情「应用到此帖」「移除此帖预设」全部走 `mergeJobResult + renderAll()`，预览 `#sjPreview` 与底部提示同步立即变化。
  - 全局「一键应用/保存/去除」新增 `mergeTrafficResult(r)`：按 id 回填 `extra_text`、更新 `traffic_text/traffic_default/traffic_applied` 后立即 `renderAll()`，不再用整份 raw schedule 覆盖（避免缩略图丢失）。
  - Chrome 实测：详情点清除→预览立刻从 `Cos一下神里绫华\n（AI角色女友/漫画）↓` 变为 `Cos一下神里绫华`；点卡片「应用预设」→ 预览/输入框立刻恢复带预设；全局恢复 60/60 后已重新应用默认文案。
  - 备份：`static/expand.js.bak_livepreset`。

### 11.10.43 单个已发布帖子重新排期（2026-12-22 凌晨）

- 后端：`expand.reschedule_published_job(app, job_id, scheduled_at=None)` + 路由 `POST /api/expand/schedule/job/<id>/reschedule {scheduled_at}`：
  - 仅 `status='published'` 任务可重排；校验账号启用、频道未禁用/拉黑、账号已加入频道、帖子存在且有效图文；时间不早于当前（不传默认当前+10 分钟）。
  - 同一 job 重置为 `status='scheduled'`：`published_at=NULL, target_feed_id='', attempts=0, last_error=''`，保留原 `extra_text`（本卡预设文案）、`account_uin`、`guild_number`，`pinned=1` 让自动排期保留所选时间（原有已发布 feed 不会删除，重发会产生一条新帖）。
- 前端 `/expand`：
  - 「已发布」每张卡片右侧新增「重新排期」按钮 `data-open-resched`，点击选中该卡并滚动聚焦到详情里的 `#rsAt`。
  - 已发布详情新增 `#rsBlock`：「重新排期时间」datetime-local `#rsAt`（默认当前+10 分钟）+「重新排期」`#rsBtn`；确认后调用 reschedule API，自动切到「排期」tab 并选中该任务。
- 验证：单测 77 项通过（新增 `test_reschedule_published_job`：published→scheduled、保留 extra_text、pinned=1、清空发布字段、非 published/过去时间拒绝）；Chrome 实测 #112 点卡片重新排期→确认框→自动切到排期 tab 并显示 `排期 61`，DB 变为 `scheduled / 2026-12-26 12:00:00 / pinned=1 / published_at=NULL / target_feed_id=''`；验证后已恢复 #112 原 published 状态，当前排期 60/60、overdue 0、failed 0。注：job#1 旧帖本地图文失效，重排会被后端拒绝「帖子无有效图文」。
- 备份：`expand.py.bak_resched`、`expand_web.py.bak_resched`、`static/expand.js.bak_resched`、`tests/test_expand.py.bak_resched`。

### 11.10.44 频道扩展今日只发 1 条 + 一键排期只排 48/60 修复（2026-12-22）

- **一键排期只排 48/60 根因**：
  1. `plan_schedule` 未来日期也用了 `max(ws_d, now+lead)` 作为当天起点，每天 12:30–15:00 的时段全被丢掉，容量从 12/天降到 6~7/天；
  2. 扩展同号最小间隔 `gap_minutes=120` + 主频道 4 条/天（间隔约 170 分）+ 主频道避让 60 分，两个主帖之间 `120+60 > 170` 塞不下扩展帖，容量只剩 1~2/号/天。
- **今日只发 1 条根因**：
  1. 12:25 服务重启时 Clash 代理还没监听，`plan_schedule` 把全部 60 条排期当成「超出库存」释放删光（active_accs=0 → inventory_target=0）；12:26 代理恢复后重排只剩 59 条且今日首条 12:30 的 217 发布页弹出「腾讯频道登录」扫码框（旧账号登录态失效），`publisher` 没识别弹窗，报「找不到编辑器」，重试两次后被推到 22:25；直到 14:56 才重新补排。
- **修复**：
  - `qq_feed/expand.py`：`DEFAULTS.schedule.gap_minutes` 120→90（config.yaml、DB settings `expand_schedule`、`expand.js` 兜底同步 90）；`plan_schedule` 开头 `active_uins` 为空直接返回 `skipped=no_eligible_accounts`，不动已有排期；暂时不可用账号（代理/登录未就绪）的 scheduled 任务保留并计入库存，不重排不释放；`_trim_future` 只回收可用账号的未来排期；未来日期 `day_start` 从窗口起点 12:30 起排（今天才从 now+lead 起），账号错峰偏移 0/5/10/15 分。
  - `qq_feed/publisher.py`：识别频道页「腾讯频道登录」弹窗（扫码框）并抛 `LoginRequired`，不再误报「找不到编辑器」。
  - DB 备份 `data/qq_feed.db.bak_todayfix`；代码备份 `expand.py.bak_todayfix`、`publisher.py.bak_loginmodal`、`config.yaml.bak_todayfix`、`static/expand.js.bak_todayfix`、`tests/test_expand.py.bak_todayfix`。
- **验证**：清空后重新一键排期 `created=60, inventory 60/60`：12-22~12-26 每天 12 条（4 号各 3），每号 15 条；`tests.test_expand` 新增 `test_plan_skips_when_no_eligible_accounts`，全套 78 项通过。14:59:24 自动发布 #250（217→原神｜星穹铁道美图区，feed `B_cd1f2a6b40290f001441152190095466160X60`），15:04:26 自动发布 #253（337→动漫ACG社区，feed `B_fa202a6be2030e001441152213398291500X60`）；当前 12-22 已发 3（含 00:11 #176）、今日待发 10、库存 60/60、overdue 0、failed 0，下一条 16:06。

### 11.10.45 频道扩展「必选版块」导致 no-request 超时未发布修复（2026-12-22 晚）

- **现象**：今日 18:30 排期 job=251（2175075194 → GalGame同好交流 `narcissu2nd`，帖子 #310「日常2」）连续 3 次发布失败 `no-request`（18:32 / 18:48 / 19:19），失败截图 `logs/publish_fail_1797938369.png`；随后补位 job=315 同样 19:22 `no-request`，今日发布数停在 6/12，页面出现超时/未发布预警。
- **根因**：`narcissu2nd` 的版块选择按钮默认文字是「不选择版块」（不是「选择版块」），但频道实际要求选择版块（点开菜单标题是「发表至版块（必选）」）。旧 `publisher._choose_section` 只处理按钮文字为「选择版块」的情况，直接 early-return，没选版块；点「发表」时客户端拦截并弹出必选版块菜单，不发 `PublishFeed` 请求 → `no-request`；同时图片预览浮层会拦截 Playwright 对版块按钮的常规点击（`img-container intercepts pointer events`）。
- **修复（`qq_feed/publisher.py`）**：
  - `_choose_section` 改用 `button.chose-channel-btn` 定位；未配置 section 时只要按钮文字是「选择版块」或「不选择版块」就打开菜单，读取 `.plate-container .title`：含「必选」时必须从 `.choice:not(.disabled)` 中排除「不选择版块」并自动选一个真实版块（优先 分享/美图/图片/壁纸/日常/资源/闲聊…，否则第一个非公告版块）；非必选频道按 Escape/再次点击关闭菜单保持原样。
  - 版块按钮/选项点击失败时退回 `evaluate("e => e.click()")`，绕过图片预览浮层；选择后校验按钮文字变化并打日志「已选择版块：xxx（按钮=xxx，必选=True）」。
- **验证**：
  - `_tmp/test_choose_section_251.py`：`narcissu2nd` 打开编辑器调用 `_choose_section` 后按钮 `不选择版块` → `日常分享`，菜单关闭、发表按钮 enabled。
  - `_tmp/test_publish_dryrun_narcissu.py`：对 #310 做 dry-run（上传 4 图 + 引流尾图），截图 `logs/dryrun_1797939070.png` 确认版块已选「日常分享」；未真实发布。
  - 重启发布台加载新 `publisher.py`（PID 变更）；19:30:06 job=257 成功发布（142 → 二次元动漫壁纸 `0z252onhdg`，feed `B_3d5f2a6bafc90d001441152214154618220X60`）。
  - 处置：失败 job=251 被排期自动释放清理（帖子 #310 自动回收到排期 job=316 → `pd68645320` @ 12-27 17:52）；当前 `/api/expand/state`：`today_published=7`、`today_scheduled=5`（合计 12）、`overdue_count=0`、`failed_count=0`、库存 60/60，下一条 20:06。
- 备份：`qq_feed/publisher.py.bak_section251`、`data/qq_feed.db.bak_251fix`。

### 11.10.46 帖子违规检测与标记（发帖台 + 频道扩展，2026-12-23 凌晨）

- **需求**：发帖/频道扩展里发布的帖子违规，或因为违规没发布成功，要在对应帖子标出；发布成功后才被平台屏蔽的也要标出。
- **数据字段**：`posts` 和 `expand_jobs` 各新增 `violation INTEGER DEFAULT 0`、`violation_reason`、`violation_at`、`violation_source`、`feed_poster_id`、`feed_create_time`、`feed_guild_id`、`feed_channel_id`、`violation_checked_at`；`Store._migrate` / `expand_store.ensure_schema` 自动 ALTER 迁移。
- **发布时检测**（`qq_feed/publisher.py` + `qq_feed/violation.py`）：
  - `PublishFeed` 响应解析 `data.feed.feed_violation_text / feed_violation_type / data.feed_violation_reason / feed_risk_info.risk_content`；`retcode!=0` 文案或页面 toast 命中违规词（`VIOLATION_RE`：违规/违反平台规则/审核未通过/已被平台屏蔽/低俗/色情/违规推广等）都返回 `violation: ...`。
  - 同时捕获请求和响应的 `poster.id / channelInfo.sign.guild_id / channel_id / createTime` 写入 `meta`，发布成功后落库到 posts/expand_jobs 的 feed_* 列，供后续巡检。
  - 发帖台失败：`Store.mark_failed_violation()` 直接置 `status='failed'`、`violation=1`、不再重试、不触发风控熔断，并从后续队列补位重排；扩展失败：job 置 failed+violation 并给共享 post 打 `violation_source='expand'`；成功发布会清空旧 violation 标记（允许改内容后重发）。
- **发布后巡检**（`qq_feed/violation.py`，web 启动时 `violation.start(app)` 起后台线程，20s 后首轮、之后每 600s）：
  - 从 `data/auth/<uin>.json` 读取发帖账号登录 cookie，按账号开无头 Chromium 临时 context（走账号代理），在 pd.qq.com 页面内调 `auth/trpc.qchannel.commreader.ComReader/GetFeedDetail`（`uint32_service_type=6`，body `feedId/userId/createTime/from=2/detail_type=1/channelSign{guild_id,channel_id}`）。
  - `feed_violation_text` / `feed_violation_reason` / `feed_violation_type!=0` -> 写 `violation=1, violation_source='audit'`；扩展 job 违规同时把共享 post 标记 `expand_audit`；无违规只更新 `violation_checked_at`/feed 元数据；日志写 `[violation] 巡检发现违规 ...`。
  - feed 元数据从 `logs/publish_api_*.json` 回填（createTime/poster/guild_id/channel_id），旧帖缺 `account_uin` 用 poster_id 反查已发布记录补账号。巡检回写改为网络请求结束后短事务逐条 commit，避免长时间持 SQLite 写锁导致 `database is locked`。
  - 首轮实测（00:00–00:08）：全部已发布 feed 巡检完成，标记 19 条 posts + 8 条 expand_jobs 违规（含 job#112 帖子“可畏”被平台屏蔽、job#261/#170/#160/#173/#252/#97 等）；已知历史违规 job#65/post#340 通过 `violation.set_job_violation(..., source='manual')` 人工补标。
- **API/UI 标记**：
  - `POST /api/posts/<id>/violation {violation:true/false, reason}` 人工标记/取消；`POST /api/violations/audit` 后台立即巡检。
  - 发帖台 `/`：卡片红底 `.card.violation` + 红标 `.violation-tag`「违规」（hover 显示原因）；详情顶部 `.blob-badge.violation-badge` + `违规记录` 卡片（原因/时间/来源）；`syncCurrent` 同步更新违规状态。
  - 频道扩展 `/expand`：发布记录/排期/已通过/账号详情卡片和表格显示红色 `违规` 徽标；job 详情和 pool 详情显示违规原因和时间；已通过违规帖子 `eligible=false`（“该帖子已被平台标记违规”）。
  - 调度保护：`Planner` 只从 `COALESCE(p.violation,0)=0` 的已通过帖子排主频道；`expand.pick_content_post` 跳过违规帖；已存在的排期/任务保留并标出，等待人工处理。
- **单测**：新增 `tests/test_violation.py` 6 项（违规文案、详情/发布响应解析、`_wait_result` 捕获 meta+违规、Store 状态与清标记、扩展 job/pool 违规不可复用）；与 plan_fill/overdue/merged/expand 合计 62 项全过；Chrome 实测发帖台与 `/expand` 违规标可显示、无 JS 报错、无内联样式。
- 备份：`qq_feed/store.py.bak_violation`、`qq_feed/expand_store.py.bak_violation`、`qq_feed/publisher.py.bak_violation`、`qq_feed/web.py.bak_violation`、`qq_feed/expand.py.bak_violation`、`qq_feed/expand_web.py.bak_violation`、`qq_feed/static/app.js.bak_violation`、`qq_feed/static/expand.js.bak_violation`、`qq_feed/static/style.css.bak_violation`、`docs/ui-design-system.md.bak_violation`。

### 11.10.47 「暂无发帖权限」核实 + 发现/加入过滤规则加强（2026-12-23）

- **根因（假阳性）**：未加入频道时，QQ 频道页编辑器占位默认就显示「暂无发帖权限」；旧 `join_channel` 加入前调用 `detect_page_post_restriction(page)` 扫整页 body，把所有未加入/未水合页面都判成无发帖权限并 blocked。实际加入并刷新页面后编辑器变成「期待你的分享...」，可正常发帖。
- **核实结果**（`_tmp/verify_blocked_channels.py` + `verify_blocked_resume.py`，结果 `_tmp/blocked_verify_results.json`）：
  - 原 28 个 blocked：25 个加入/刷新后确认有发帖权限（`has_permission`，含 1420286242 下 11 个、3372543343 下 6 个、3092213701 下 4 个等），3 个点击加入弹出「正确回答问题后，即可加入本频道 / 请使用最新版手机QQ打开链接加入频道」，桌面端无法加入（`pd21027461 蔚蓝档案｜什亭之箱`、`B1ueArchive 蔚蓝档案｜基沃托斯社区`、`pjskcn 初音未来：缤纷舞台`）。
  - 应用（DB 备份 `data/qq_feed.db.bak_blocked_verify_20261223`、`bak_blocked_verify2_20261223`）：24 个恢复 `status='joined', disabled=0, last_error=''` 并把 membership 置 joined；4 个删除并拉黑：`iwyno0xv0k 原神代肝`（命中新负向词代肝）、`pd21027461`、`B1ueArchive`、`pjskcn`。
  - 00:48 旧进程自动加入任务又把 10 个候选误判为 blocked（同因未加入占位）。重启加载新逻辑后用 `_tmp/resolve_blocked_autojoin.py` 复核：4 个加入成功（`7h4aj4im19 崩坏：星穹铁道表情包之地`、`manzhanyingdi1 漫展营地`、`pd58515405 囧次元☆动漫交流频道`、`yunmengdu0 云梦都 | 东方Project`），6 个删除并拉黑：`11qdfxh676 画画人[oc绘画]`、`wodehuihua 画师接稿约稿OC绘画画白菜联盟`（负向词约稿/接稿）、`5c342m9wns 蔚蓝档案｜沙勒咖啡厅`、`xa0mo4i93o 明日方舟`（需回答问题/手机QQ）、`wenyou8888 全文游频道x橙光易次元作者画师`（加入后仍暂无发帖权限）、`AzurLane0602 碧蓝航线`（点加入弹出「发送验证消息由管理员审核」，需人工审批）。
  - 清理不符合新过滤规则的旧候选：`5555588888A 千页绘画/约稿/画师`、`deaw0bd5j9 免费看全网短剧电影动漫`、`z1hez8ut3f 原神公益服`、`DongMan2Chuang`/`5rt5pbux5z`（男生头像/男头）。
  - 当前状态（12:47）：`expand_channels` = joined 48 / blocked 0 / candidate 4；删除黑名单 42 条；`/api/expand/schedule/plan` 后库存 120/120、今日已发 3、今日待发 9、overdue 0、failed 0；12:45:48 #271→`y4vtl9x7pg`、12:47:06 #404→`onanie0721`（本次新恢复频道）均发布成功。
- **代码改动（`qq_feed/expand.py`）**：
  - 发帖限制正则拆分 `POST_NO_PERMISSION_PATTERNS`；`detect_post_restriction(text, include_no_permission=True)`；新增加入方式/门槛正则（申请审核/仅邀请/付费/答题/实名/仅管理员/频道等级/粉丝牌/发帖需审核/绑定手机/关闭发帖/禁言等）；`JOIN_METHOD_BLOCK_RE` 增加 `回答问题|手机QQ打开|申请加频道|发送验证消息|由管理员审核`，新增 `JOIN_ANSWER_BLOCK_RE`。
  - `_check_joined_post_permission(page, url)`：加入后重新 `goto` 刷新页面，先查 `.publish-editor-container .user-name` 等编辑器文字（无权限/禁言/时长限制），编辑器解锁时只扫 `_joined_notice_text()`（编辑器/toast/notice/banner/announce 可见节点），**不再扫整页 body**，避免把帖子正文「4小时前……2评论」「1天前……评论」误判为限制；「违者禁言」不误伤（`禁言中`/`已被禁言`/`全员禁言` 才命中）；时长限制正则要求 `内/之内/以内/后/之后/以后`。
  - `join_channel`：加入前只查 `ch.description`，不再用页面占位判无权限；点击加入后检测弹窗：回答入群问题/手机 QQ 链接 → `发帖限制:加入需回答问题（需手机QQ）`；申请加频道/发送验证消息由管理员审核 → `发帖限制:加入需申请审核（需管理员审核）`；加入后走 `_check_joined_post_permission` 复核。
  - `run_auto_join`：加入失败若为 `暂无发帖权限/无权发帖/加入需回答问题/需手机QQ/加入需申请审核/需管理员审核/申请加频道` → `es.delete_channel` 硬删除并拉黑；其它临时限制（禁言/时长）仍 blocked+disabled。开始逐个处理候选前先 `candidate_filter_reason(ch)` 复检，不符合当前规则的旧候选同样删除并拉黑。
  - `NEG_KEYWORDS` 新增：短剧/影视/电影/电视剧/免费看/全网/资源站/下载站/网址导航/约稿/接稿/约画/代练/代肝/代充/代抽/代打/买号/卖号/收号/出号/接单/商务合作/推广/引流/福利姬/外围/伴游/公益服/私服/外挂/男生头像/男头；以及百合/乙女/女性向/女频/腐女/耽美/男男/双男主/逆后宫。
- **测试**：`tests/test_expand.py` 补充 `违者禁言`/帖子正文时长误判/加入申请审核与回答问题正则/`candidate_filter_reason` 用例；`python -m unittest tests.test_expand tests.test_violation tests.test_plan_fill tests.test_merged_deliveries` 52 项全过；`grep -n "<style\|style=" qq_feed/static/*.html qq_feed/static/*.js` 无输出。
- **部署**：发布台已重启加载新代码（PID 24152，12:45:10，由 guard 自动拉起）；新增诊断/核实脚本在 `_tmp/`（`verify_blocked_channels.py`、`verify_blocked_resume.py`、`diag_unresolved.py`、`diag_join_dialog*.py`、`resolve_blocked_autojoin.py`）。
- 备份：`qq_feed/expand.py.bak_restrictfix`（本轮前）、`qq_feed/expand.py.bak_blockedverify`、`qq_feed/expand.py.bak_joinapply`、`qq_feed/expand.py.bak_negkw`、`data/qq_feed.db.bak_blocked_verify_20261223`、`data/qq_feed.db.bak_blocked_verify2_20261223`。

### 11.10.47 频道扩展一键排期全频道平铺 + 每号每日上限可改（2026-12-23）
- 排期创建时每个账号按「该账号排期最少 → 最近最久没发 → 频道号」选频道（不再整轮只挑第一个频道），
  每条新增后更新计数；`_rebalance_scheduled_channels` 仍做最终平铺；`plan_schedule` 返回
  `channels_total / channels_covered / channels_missing`；`schedule_state.channels` 与页面排期
  卡片显示「频道覆盖 48/48 个频道」，toast 显示 `覆盖 X/Y 个频道`。
- 每号每日上限：settings `expand_acc_limit_<uin>`（1~50，`expand.max_posts_per_account_day`
  硬顶由 3 调到 50）；`expand.effective_limit_for / account_limits / set_account_limits`；
  排期创建/重排/`_account_ready_for_post`/`schedule_state`/`publish_overview` 全部按账号级额度，
  `daily_total = min(max_total_per_day, sum(limits))`，每号库存目标 = `inventory_days × 该号上限`；
  保存账号上限时把 `max_total_per_day` 同步为各号上限之和。
- API `POST /api/expand/schedule/account_limits {limits:{uin:n}}`（也支持单个 `uin,max_per_day`）；
  `/expand` 排期页「账号今日额度」表新增「每号每日上限（可改）」输入框 + 「保存账号上限」按钮，
  保存后点「一键排期」按新上限重铺。单测 `tests/test_expand.py` 新增
  `TestExpandPerAccountLimitAndChannelSpread`；全套 97 项通过。

### 11.10.47 超时未发（跨频道账号间隔冲突）+ 内容库上方纵向拖拽条（2026-12-23）

- **现象**：发布台出现 1 条超时未发 #302（排期 13:50:02，原指定 3092213701）。当天 309 的扩展任务 12:31 已发，90 分钟账号间隔到 14:01；13:50 所有号都在间隔/冷却里，调度器 `accmod.rank` 返回空就跳过，帖子一直停在原时间，直到 13:57 才回退到 2175075194 发出（`#302 指定账号 3092213701 不可用，回退到 2175075194`，13:57:37 published）。
- **根因**：
  1. 主频道排期只按上次发布算间隔，重排时还错误把保留的未来排期当 last_seen，导致所有候选时段都判冲突并走非严格兜底，把帖子塞回冲突时间；
  2. 调度线程遇到「到点帖存在但所有账号都在间隔里」只等待，超过 5 分钟 grace 才触发压缩重排，界面先出现「超时未发」；
  3. 扩展 `main_conflict` 对主频道未来时间只避让 `main_guard(60 分)`，没避让账号 `gap_minutes(90 分)`，扩展 16:50 与主频道 17:52 同号只差 62 分钟仍被保留。
- **修复**：
  - `qq_feed/planner.py`：新增 `_gap_ok(u,t,last_seen,busy_by_acc)`（最近发布主+扩展、main keep/pinned 绝对间隔）；`_pick_account(..., strict_gap=True)` 无可用账号返回空；`_reflow_today` 校验保留排期是否与已发/其他保留/钉住冲突，冲突转 missed，按 3 分钟步进找最早「槽位空闲+有账号可用」的时间；`_place` 无可用账号时按 5 分钟前探。扩展只把 `status='published'` 的时间当已发生占用（未来扩展排期由扩展侧避让主频道）。
  - `qq_feed/accounts.py`：新增 `next_available(cfg,store,now)` = 额度未满账号里 `max(now, 上次主/扩展发布 + gap_minutes)` 的最小值。
  - `qq_feed/web.py` 调度线程：到点帖存在且 `accmod.rank` 空时，直接 `db.set_scheduled` 到 `next_available()+2s` 并记日志 `所有账号间隔冷却中，已移到最早可用时间 HH:MM`；`_do_publish` 无候选账号改期也用 `next_available`，不再固定 +3 分钟反复撞间隔变超时。
  - `qq_feed/expand.py`：`main_conflict` 主频道未来/过去都按 `max(guard_sec, gap_s)`（90 分钟）避让。重启后扩展自动重排 24 条冲突排期；实测全库 main-vs-expand、main 内部、expand 内部同账号 <90 分钟冲突均为 0。
- **UI 纵向拖拽条**：`index.html` 把 `#banner/#overdue-alert/#ramp-card/#inventory-card` 包进 `#top-zone.top-zone`，下加 `#v-resizer.v-resizer`；`style.css` 增加 `.top-zone { height: var(--top-h, auto); overflow-y:auto }`、`.v-resizer` 手柄、`body.v-dragging`；`app.js` `initTopResizer()` 拖动调整 `--top-h`（0 ~ 视口-顶栏-140），存 `localStorage.qqfeed.topH`，双击复位。Playwright 实测 1440x900：初始 top-zone 158.5px，下拉 +120 → 279px 且 layout 高度同步减小，刷新保持 279，上拖 200 → 79px 可滚动，双击恢复 158.5，无 JS 报错；`grep "<style\|style="` 无输出。
- **验证**：`#302` 已 published（13:57:37，账号 2175075194），`/api/state` `overdue_count=0`；新增 `tests/test_plan_fill.py::TestAccountGapAvoidance` 2 项（reflow 避开已发扩展间隔、next_available 多号冷却）；全套 `python -m unittest discover -s tests` 99 项通过。重启后服务由 guard 拉起（PID 22740，14:01:35）。
- **备份**：`qq_feed/planner.py.bak_gapfix`、`qq_feed/web.py.bak_gapfix`、`qq_feed/expand.py.bak_gapfix`、`qq_feed/static/{index.html,style.css,app.js}.bak_topresize`、`docs/ui-design-system.md.bak_topresize`、`tests/test_plan_fill.py.bak_gapfix`。

### 11.10.48 合并记录便携 QQ 扫码登录按钮 + 失败根因（2026-12-23）

- **现象**：合并排期 15:18 起账号 `1420286242` 连续失败，`merged_sched_error_1420286242` =「账号 1420286242 不在快速登录列表（当前可快速登录 3092213701,3372543343,1512411401），需要先用便携 QQ 扫码登录该账号后再试」；页面只显示报错，没有扫码登录入口；`napcat.start()` 遇到不在快速登录列表直接返回错误，用户无法把该账号加入便携 QQ 快速登录。
- **修复（后端 `qq_feed/napcat.py`、`qq_feed/merged_web.py`）**：
  - 复用 NapCat WebUI（`:6099/api`，`sha256(token+'.napcat')` 登录）新增：`_webui_creds()`、`_webui_call()`、`_qr_png_b64()`（segno 把 `GetQQLoginQrcode` 返回的 QQ 登录链接渲染成 PNG data URL）、`qr_launch(cfg,uin)`（结束现有 QQ→启动 `QQ.exe --enable-logging -q uin`→等 `nc-boot.log` 含 `napcat imported ok` 且 WebUI 可用即返回，不等待上线，保留进程停在二维码页；最多 3 次）、`qr_status(cfg,uin)`（优先 OneBot 已上线；否则查 WebUI `CheckLoginStatus`/`GetQQLoginQrcode`，返回 `phase/qrcode/qr_png/message`；当前启动的是别的账号时返回 `other_running/running_uin`）、`qr_refresh(cfg)`（WebUI `RefreshQRcode`）。`start()` 在 QQ 以别的账号停在扫码页且注入成功时返回提示、不再 taskkill 打断扫码。
  - API：`POST /api/napcat/qr/start {uin}`、`GET /api/napcat/qr/status?uin=`、`POST /api/napcat/qr/refresh {uin}`；`qr/status` 检测到目标账号上线后把 `merged_sched_next_<uin>` 重置为当前时间，让合并排期立即重试（不用等 10 分钟退避）。
- **修复（前端 `static/merged.html`、`merged.js`、`style.css`）**：
  - `/merged` 顶栏新增「扫码登录」按钮 `#btnQrLogin`；弹窗 `#napcatQrModal`（复用 `.modal/.modal-card/.qr-wrap/.qr-ph/.qr-tip/.qr-status`，新增 `.qr-pick/.qr-actions`）：账号下拉（142/337/309/217）、二维码 `<img id="qrLoginImg">`、状态行、`重启并获取二维码`/`刷新二维码`/`完成`；打开时先查状态，若 QQ 已以某账号停在扫码页自动切到该账号并显示二维码；其他账号在线时提示并等用户确认后重启；每 2 秒轮询，检测到上线自动提示并刷新页面。`startNapcat` 失败且错误含「扫码/快速登录/登录列表」时自动打开扫码弹窗；合并超时预警条里遇到同类错误直接显示「扫码登录」按钮。
  - `docs/ui-design-system.md` 登记弹窗类；`grep "<style\|style="` 无输出。
- **实测**：16:09:50 调用 `POST /api/napcat/qr/start {"uin":"1420286242"}` 返回 `{ok:true,launched:true}`（启动前在线 337 被停止）；`GET /api/napcat/qr/status?uin=1420286242` 返回 `phase=waiting_qrcode`、二维码 URL、`qr_png` data URL；对 337 查状态返回 `other_running/running_uin=1420286242`。Playwright 实测 `/merged` 点「扫码登录」：弹窗已打开，1.8s→6s 后自动切到 142 并显示二维码（`imgNaturalW=270`，src data URL 746 字节），刷新后图片仍在，关闭正常，无 JS 报错；截图 `logs/merged_qr_modal.png`。当前便携 QQ 停在 142 扫码页等待手机扫码（`nc-boot.log` 16:09 注入成功）；扫码成功后 142 会进入快速登录列表并恢复合并排期。
- **测试**：新增 `tests/test_napcat_qr.py` 9 项（缺 uin/缺 exe、在线目标/其他账号在线/离线、`other_running`、QRCode 两个来源、已扫码等待初始化、刷新成功/失败）；全套 `python -m unittest discover -s tests` 108 项通过。
- **备份**：`qq_feed/napcat.py.bak_qrlogin`、`qq_feed/merged_web.py.bak_qrlogin`、`qq_feed/static/{merged.html,merged.js,style.css}.bak_qrlogin`、`docs/ui-design-system.md.bak_qrlogin`。

### 11.10.49 扫码后仍报错：群合并转发本地回显（节点 1.77MB 未压缩）+ 轮询误重置排期（2026-12-23）

- **现象**：用户扫码后 `/api/napcat/qr/status` 已 `online=true, uin=1420286242, nickname=Cile`，142 也已进入快速登录列表，但合并排期仍显示 `群消息未确认送达（可能是本地回显），请重新投递：local echo (real_seq=967, before_max=967)`。
- **根因 1**：`qq_feed/merged_core.py::prepare_stage_media` 默认阈值 `1800 * 1024`（1.8MB）；record #339 单节点 10 张图合计 **1,773,413 字节** 刚好低于阈值未压缩，QQ 原生 `multiForwardMsg` 返回本地回显（142 本地历史出现 `real_seq=967` 重复的 2146450189 / 990210709，但 337 视角群 1107533532 历史不存在；服务器 member `last_sent_time` 未更新）。阈值降到 **1400 * 1024** 后同一节点压到 ~1.02MB，发送通过 `real_seq` 递增校验。
- **根因 2**：`/api/napcat/qr/status` 上线后**每次轮询**都把 `merged_sched_next_<uin>` 重置为当前时间，导致失败帖每 30 秒重发一次（16:34/16:35 连续两次本地回显、还出现旧错误一直不消失）。改为只在 `merged_sched_error_<uin>` 含登录类关键词（快速登录/扫码/未登录/请先切换/需要先用/启动失败）时重置一次，并清空该错误和 `fail_since`；普通发送失败不再被状态轮询重置。
- **验证**：
  - 手动 `POST /api/merged/records/339/send {"send_uin":"1420286242","resend":true}`（压缩阈值 1400KB）返回 `ok=true, msg_id=1106011802`，timings stage14.0s/verify25.6s；组历史出现真实卡片 `1106011802 real_seq=970`（+频道卡 484422025），`merged_deliveries #102` source=resend。
  - 重置 next 后自动排期 16:38:38 投递 #269 成功（`msg_id=854875411, real_seq=971`，delivery #103，today=4/6）；`GET /api/merged/schedule?uin=1420286242` 当前 `last_error=""`, `overdue=false`, `next_text=12-23 18:03`。
  - 142 已恢复快速登录（WebUI quick list `3092213701,1420286242,3372543343,1512411401`）；当前在线 142。
  - 新增 `tests/test_merged_stage.py::test_default_threshold_compresses_15mb_node`，全套 **109 项单测通过**。
- **备份**：`qq_feed/merged_core.py.bak_echo_size`；`qq_feed/merged_web.py.bak_qrlogin`（已含后续 guard 修改前版本可作回滚基线）。

### 11.10.50 停止频道扩展全部发布任务（2026-12-23 16:54）

- 用户要求停止频道扩展所有发布任务：`POST /api/expand/control {"enabled":false,"paused":true}`、`POST /api/expand/schedule/save {"enabled":false}`；当时 job332 正在发布（337→180ig104sl，草稿清理卡住），用 `browser._kill_profile_chrome(data/profile_3372543343)` 结束发布浏览器（10 个 chrome 进程），job332 回到 scheduled/retry；随后 `POST /api/expand/schedule/clear` 删除全部 186 条 scheduled。
- 当前状态：`expand_enabled=0`, `expand_paused=1`, `expand_schedule.enabled=false`，`expand_jobs` 仅剩 published 17 + failed 2（job333 历史违规失败），scheduled=0、publishing=0；主频道发布台与合并排期不受影响。恢复：在 `/expand` 打开扩展并重新点「一键排期」。


### 11.10.51 扫码登录二维码出图提速（2026-12-29）

- **现象**：发布台账号「扫码」要 ~39s 才出二维码（14:06:22 启动浏览器，14:07:01 才截到码）。
- **根因**：`qr.capture` 对 ptlogin2 iframe 内 `#qrlogin_img` 调 `el.screenshot()`，跨域 iframe 的字体加载事件经常不回调，Playwright 卡在 `waiting for fonts to load` 实测 25.6s；其余固定 sleep（3s + reload + 2.5s + 2.5s + capture 2.5s）再占 ~13s。
- **修复**：
  - `qq_feed/qr.py`：优先在 iframe 内用 canvas `toDataURL` 直接导出二维码原图 PNG（~10ms，123×123，比 87×87 截图更清晰）；失败退回 `page.screenshot(clip=box)`（~40ms）；等 iframe/图片加载改为轮询（不再固定睡 2.5s），全程禁用 `el.screenshot()`。
  - `qq_feed/login_session.py`：force 模式启动时不再先注入旧 cookie；用 `ctx.add_init_script` 在页面脚本前清空 localStorage，首页只加载一次（去掉 reload）；登录按钮改为轮询，出现即点；二维码首屏失败 2s 后快速重试；日志新增「启动+打开页面 / 获取二维码」分段耗时。
  - `qq_feed/browser.py`：`launch()` 新增 `restore`（是否注入落盘 cookie）与 `slow_mo` 参数，登录会话传 `restore=not force, slow_mo=0`。
- **实测**：同一 profile 副本 + 代理 17891 走 `LoginSession(force=True)`，二维码出图从 **39s → 3.7s**，PNG 123×123 正常可扫；发布台已重启加载新代码。单测仅 `test_napcat_qr` 3 项因当前 QQ 进程在线状态失败（与本次改动无关）。
- **备份**：`qq_feed/qr.py.bak_qr_fast`、`qq_feed/login_session.py.bak_qr_fast`、`qq_feed/browser.py.bak_qr_fast`。

### 11.10.52 扫码登录在慢代理下显示「密码登录」而不是二维码（2026-12-29）

- **现象**：337（瑞士代理 17892，pd.qq.com 实测 7.4s）点扫码后弹窗里显示的是 ptlogin 的「密码登录」表单（日志 `二维码已更新 (iframe-element, 10852 bytes)`，耗时 14.3s），~46s 后才变成二维码。
- **根因**：ptlogin iframe 初始 HTML 先渲染「密码登录」视图，JS 资源加载完后才切到扫码视图；`qr.capture` 只等 12s，超时后回退把整个 iframe（密码登录页）截图返回成二维码；隐藏的 `#qrlogin_img` 已在 DOM 但未加载/不可见时也可能被误判。
- **修复**：
  - `qq_feed/qr.py`：`capture` 默认等待二维码就绪从 12s 提到 45s；`_capture_qr` 要求元素 `bounding_box()` 可见且 ≥60×60 才取图；若 ptlogin iframe 已存在但码还没好，返回 `(None, "ptlogin-loading")` 交给调用方重试，不再把密码登录页当二维码。
  - `qq_feed/login_session.py`：`_set_qr` 失败日志降为 debug（重试每 2s 一次，不刷屏）。
- **实测**：337 profile 副本 + 17892 走 `LoginSession(force=True)`：二维码 4.34s 出图（`iframe:#qrlogin_img`，2269 bytes，PNG 123×123 可扫）；发布台已重启。
- **备份**：`qq_feed/qr.py.bak_qr_wait`、`qq_feed/login_session.py.bak_qr_wait`。

### 11.10.53 发布台顶部警告条支持收起/展开（2026-12-29）

- **需求**：顶部警告（未登录/风控/票据过期）和「到排期时间未正常发布」超时提醒占位很大（超时提醒当前 100 条，展开高约 385px），每次刷新都整块冒出来，需要能隐藏/显示。
- **实现（`qq_feed/static/app.js`、`style.css`）**：
  - `#banner` 和 `#overdue-alert` 标题行右侧新增「收起 / 展开」按钮（`#banner-fold` / `#od-fold`）；收起后超时提醒仅剩一行标题（43px），banner 变一行「⚠ 警告已隐藏」。
  - 折叠状态存 `localStorage['qqfeed.fold']`（`{banner: sig, overdue: sig}`），按签名匹配：同样内容刷新后保持收起；内容变化（如新增超时帖、掉线账号变化）自动重新展开。
- **验证**：Playwright 实测超时提醒 385px → 收起 43px，刷新后保持收起，点「展开」恢复；无 JS 报错；`grep "<style\|style="` 无输出。
- **备份**：`qq_feed/static/app.js.bak_fold`、`qq_feed/static/style.css.bak_fold`、`docs/ui-design-system.md.bak_fold`。

### 11.10.54 顶部提醒/概况改为顶栏「提醒」按钮 + 右侧抽屉（2026-12-29）

- **需求**：页面正文不显示警告、爬坡档位、发布台库存、扩展发布概况、合并记录超时提醒；全部收到导航栏「提醒」按钮，点击后右侧抽屉滑出查看。
- **实现**：
  - 新增通用右侧抽屉样式 `.side-drawer` / `.side-drawer-panel` / `.side-drawer-head` / `.side-drawer-body`（`style.css` 第 5 节），遮罩点击 / 关闭按钮 / Esc 关闭；`.status-pill.has-alert` + `.notice-count` 显示提醒数量。
  - 发布台 `/`：顶栏状态区新增「提醒 N」药丸 `#btn-notices`；`#banner`、`#overdue-alert`、`#ramp-card`、`#inventory-card` 移入 `#side-drawer` 抽屉，移除页面内 `#top-zone` 与纵向拖动条；恢复 4 个块原有完整渲染（不再折叠）。
  - 频道扩展 `/expand`：顶栏新增「提醒 N」`#exp-btn-notices`（原「预警」药丸也可打开）；`#exp-banner`、`#exp-overdue-alert`、`#exp-overview-card` 移入 `#exp-side-drawer`。
  - 合并记录 `/merged`：顶栏新增「提醒」`#merged-btn-notices`；`#mergedOverdueAlert` 移入 `#merged-side-drawer`（无超时时显示「暂无提醒」）。
- **验证**：Playwright 三页实测：正文中上述元素均不可见；点顶部提醒按钮抽屉打开、内容完整显示（发布台超时 615px / 爬坡 192px / 库存 90px，扩展三块 43/117/142px，合并 123px）；关闭按钮、遮罩、Esc 均可关闭；无 JS 报错；`grep "<style\|style="` 无输出；新类已登记 `docs/ui-design-system.md`。
- **备份**：`qq_feed/static/{index,expand,merged}.html.bak_sidedrawer`、`qq_feed/static/{app,expand,merged}.js.bak_sidedrawer`、`qq_feed/static/style.css.bak_sidedrawer`、`docs/ui-design-system.md.bak_sidedrawer`。

### 11.10.55 合并记录账号列表与发布台账号解耦（2026-12-29）

- **现象**：在发布台「账号」里移除账号（如 3092213701）后，合并记录页的账号卡片也一起消失（合并记录页 `#acctStrip` 只剩 217/337/142）。
- **根因**：`merged_web._accounts_overview` 和 `_uin_nick` 都只遍历 `cfgmod.accounts()`（config.yaml accounts + data/accounts.yaml），而 `/api/accounts/remove` 只从 data/accounts.yaml 删除；`merged.schedule.accounts` / `merged.attribution_uin` 仍在使用这些账号，但合并页不再显示它们。
- **修复（`qq_feed/merged_web.py`）**：新增 `_merged_account_rows(app)`：发布台账号与「merged 排期账号（`sched.sched_uins`）+ 署名号（`merged.attribution_uin`，昵称取 `attribution_nick`）」取并集；`_accounts_overview` 与 `_uin_nick` 改用该并集。投递/排期本身原本走 `merged_sched.sched_uins`，不受影响。
- **验证**：重启后 `GET /api/accounts/overview` 返回 217/337/142/309（309 昵称 Fiona、attribution=true）；Playwright 打开 `/merged` 显示 4 张账号卡，309 标「署名专用」，无 JS 报错。仅暂存了本次改动，用户此前未提交的“允许投递账号/群校验”改动仍留在工作区。
- **备份**：`qq_feed/merged_web.py.bak_mergedacct`。

### 11.10.56 发布台「一键放回已通过」（2026-12-29）

- **需求**：已通过池里的「超时未发」帖（121 条 failed，均为 12-24 账号封禁期间发布失败并被打上 `violation=1`）既不在 `approved` 状态、又带违规标记，一键排期不会选它们，等于用不了；需要一键放回已通过。
- **实现**：
  - `qq_feed/web.py` 新增 `requeue_overdue_posts(db)` 与 `POST /api/posts/requeue_overdue`：把与超时提醒同范围的 `scheduled`（到点未发/等待重试）和 `failed` 帖批量改回 `status='approved'`、清空 `scheduled_at/account_uin/pinned/last_error/attempts`，并清除发布失败留下的 `violation*` 标记，补写 `post_pool`；`publishing` 中的帖子不动。
  - `qq_feed/static/index.html` 侧栏「一键排期」旁新增「一键放回已通过」按钮 `#btn-requeue`；`app.js` 新增 `requeueOverdue()`（确认弹窗、toast 回报放回条数/清除违规条数、刷新状态和列表）。
- **验证**：临时库副本执行 `requeue_overdue_posts`：`requeued=121, cleared_violation=121`，状态变为 approved=178，`Planner._main_pool_candidates()` 可选候选从 0 恢复到 120 条；重启发布台后 Playwright 确认按钮可见、切到「已通过」仍可见、无 JS 报错。
- **备份**：`qq_feed/web.py.bak_requeue`、`qq_feed/static/app.js.bak_requeue`、`qq_feed/static/index.html.bak_requeue`。

### 11.10.57 发布台新增「创建 QQ 频道」功能（2026-12-29）

- **需求**：在当前发布台直接创建 QQ 频道。
- **实现**：
  - 新增 `qq_feed/guild_create.py`：用所选发布账号的已登录浏览器 profile（同一把账号锁，headless/offscreen 跟随配置）打开 `pd.qq.com` → 点「创建」→ 选公开(1)/私密(2) → 下一步 → 上传头像（自动点裁剪弹窗「提交」，走 `guild_avatar_upload_pre` 拿 key）→ 填名称/简介 → 点「立即创建」；监听 `trpc.group_pro.guild_create.CreateGuildService/CreateGuild` 响应，返回 `guild_id / guild_number（base64 解码成 pd…）/ share_url`；失败时提取 `tipMsg/sec_ret.str_prompt/text_prompt` 等错误信息。无头像时用 PIL 生成 512×512 默认头像。
  - `qq_feed/web.py` 新增 `POST /api/guild/create {uin, name, desc, type, avatar(dataURL 可选)}`（头像 jpg/png/gif，≤8MB，base64 解码后写临时文件）。
  - 发布台顶栏新增「创建频道」按钮 + `#guild-modal` 弹窗（账号下拉、公开/私密、头像文件、名称 1-15 字、简介 10-300 字、校验提示与结果链接），`app.js` 新增 `openGuildCreate/closeGuildCreate/submitGuildCreate`（长度按 QQ 口径：ASCII 0.5、其它 1）。
- **实测**：用 217 账号调用 `POST /api/guild/create` 6.6s 成功创建测试频道（`guild_id=612827694101954534`，`guild_number` 解码为 `pd80373396`）；随后通过 `DeleteGuild` 接口（retcode=0）删除了该测试频道。Playwright 验证弹窗打开、账号下拉、简介长度校验、Esc 关闭均正常，无 JS 报错。
- **备份**：`qq_feed/{web.py,static/index.html,static/app.js,static/style.css}.bak_guildcreate`、`docs/ui-design-system.md.bak_guildcreate`。

### 11.10.58 创建频道接入发布台（采集来源 + 多目标同时发）Phase 1（2026-12-29）

- **PRD**：`docs/created-channel-integration-prd.md`（已确认：接入采集来源 + 附加发布目标，不接频道扩展；一键排期铺到所有频道；所有账号轮流发；每频道计一次额度；存量排期不补发；弹窗内启停管理）。
- **数据**：`Store` 新增 `publish_targets`（附加目标：guild_number/guild_id/name/share_url/owner_uin/section/enabled）与 `post_target_results`（post_id × guild_number 目标快照/结果：status/account_uin/target_feed_id/feed_*/attempts/last_error/published_at），`CREATE TABLE IF NOT EXISTS` 自动迁移；`approve_to_pool/reset/reject/requeue_overdue/_return_to_pool` 清理目标快照；`Store.last_published_at` 合并主帖与目标发布结果。
- **新模块**：`qq_feed/targets.py`（主频道+附加目标合并 `enabled_targets`、`active_target_count`、`upsert_created_target`、`set_created_target_enabled`（停用把 pending 行标 skipped）、`snapshot_post_targets`、`resolve_target_cfg`、`update_post_target`、`target_rows_state`）。
- **创建频道接入**：`POST /api/guild/create` 成功后自动写 `publish_targets(enabled=1)` 并补 `data/sources.json` QQ 来源（enabled=true、不自动拉取），返回 `target/source/warnings`；不写 expand 表。新增 `GET /api/guild/targets`、`POST /api/guild/targets/<guild_number>/enabled`。
- **排期/额度**：`Planner` 计算 `target_n = 启用目标数`，单号每日可发帖数 = `max_per_day // target_n`（`accounts.split_quotas/day_quotas/target_per_day` 支持 `target_n`）；一键排期/单条排期给新排期帖写当前目标快照，已排期旧帖（无快照）保持只发主频道；`inventory_summary` 按折算后的帖数目标计算。
- **多目标发布**：`publisher.verify_published/publish_post` 新增 `target` 参数；`web._publish_targets` 按目标快照逐频道发布（主频道优先，目标间 5–15s 停顿），单目标失败继续其它目标，已成功目标不重发；全部完成才 `mark_published`（`post_target_results` 记录各频道回执），部分失败沿用 `_fail_or_retry` 重试只补失败目标；内容违规立即停止并跳过剩余目标；无快照历史帖走原单目标逻辑。
- **界面**：创建频道弹窗下方新增「已创建频道（附加发布目标）」列表（启用/停用开关、打开链接、当前每条排期发到 N 个频道提示）；成功提示显示「已加入发布目标/采集来源」；帖子详情新增「发布目标」卡逐频道显示待发/已发布/失败/跳过与错误；新类登记 `docs/ui-design-system.md`。
- **验证**：新增 `tests/test_publish_targets.py` 4 项（目标快照/停用、额度折算、新排期快照且旧帖不补、部分失败重试只补失败目标）；全量 162 项单测通过。真实创建测试频道验证自动接入（target+source，不写扩展）及弹窗启停开关后，已删除测试频道与测试来源/目标行。发布台已重启。
- **备份**：`qq_feed/{store,planner,accounts,publisher,web}.py.bak_multitarget`、`qq_feed/static/{app.js,index.html,style.css}.bak_multitarget`、`data/{qq_feed.db,sources.json}.bak_multitarget_test`。

### 11.10.59 发布台主面板显示发布目标（2026-12-29）

- **需求**：上一步加的「已创建频道/附加发布目标」只在创建弹窗和帖子详情里，要显示到发布台主面板。
- **实现**：
  - `/api/state` 新增 `publish_targets: {main, extra:[{guild_number,name,share_url,owner_uin,enabled,in_sources,created_at}], target_count}`（`in_sources` 由 sources.json 判定）。
  - 发布台左侧栏（内容库头部与列表之间）新增 `#targets-panel`「发布目标」面板：摘要「主频道 + N 个新频道 · 每帖同时发 X 个频道（额度按频道次数折算）」，逐行展示主频道与已创建频道（名称/频道号/来源✓或来源未接入/启用停用按钮/打开链接）。
  - 面板随 `/api/state` 每 5 秒轮询刷新；停用/启用直接调 `POST /api/guild/targets/<gn>/enabled` 后刷新状态（弹窗打开时同步刷新弹窗列表）；样式新增 `.targets-panel` 等类并登记 UI 规范。
- **验证**：临时插入测试目标 `pdUITEST1` 后 Playwright 打开首页：面板显示 2 行（主频道 + 测试频道），摘要正确显示「每帖同时发 2 个频道」，点停用/启用后摘要变 1/2 且按钮文字切换，无 JS 报错；测试行已删除。发布台已重启。
- **备份**：`qq_feed/{web.py,static/index.html,static/app.js,static/style.css}.bak_targetpanel`。

### 11.10.60 发布频道取消主/次区分，所有频道平等同时发（2026-12-29）

- **用户反馈**：实际有两个频道，不应该分「主频道 / 附加（新）频道」，每个频道都要发。
- **数据迁移**：把当前 config 主频道 `pd78757535`（Cosplay美少女鉴赏频道）和用户 17:35 创建的真实频道 `pd47398793`（爱看cos的加菲猫，创建时旧版代码尚未接入）都登记进 `publish_targets(enabled=1)`；给 `pd47398793` 补采集来源 `qq_pd47398793`；给全部 84 条现有 scheduled 帖补齐两个频道的 pending 目标行（每频道各 84 条 pending）。
- **行为/结构**：
  - `targets.py`：`main_target(cfg, db)` 支持读取主频道在 `publish_targets` 的开关/名称；`all_targets / enabled_targets` 返回所有频道平等列表；`extra_targets` 自动排除主频道避免重复；新增 `row_target_enabled`；`set_created_target_enabled` 支持任意频道（含主频道）启停、禁止停用最后一个启用频道、重新启用时把已排期帖的 skipped 行恢复 pending；`ensure_targets_for_publish` 在发布时为历史/旧快照帖补齐当前全部启用频道。
  - `web.py`：`_do_publish` 所有非演练发布统一走 `_publish_targets`（不再有 legacy 只发主频道特例）；`_publish_targets` 统一按 `row_target_enabled` 判断跳过；`/api/state.publish_targets`、`GET /api/guild/targets` 返回统一 `targets` 列表（含主频道，标 is_main 仅内部用）；启停接口传 cfg 并处理「至少保留一个频道」。
  - 前端：侧栏面板改名为「发布频道」，摘要「共 N 个频道 · 每条排期同时发到 X 个启用频道（额度按频道次数折算）」，每行完全平等（名称/频道号/来源标记/停用启用/打开），不再显示「（主）/主频道/新频道/附加」；创建频道弹窗列表也显示全部频道；帖子详情去掉「（主频道）」标注；成功提示改「已加入发布频道（后续每条排期同时发到所有频道）」。
- **验证**：全量单测 162 项通过（新增 `test_ensure_adds_all_enabled_channels`）；Playwright 实测主面板/弹窗均显示两个频道且摘要「共 2 个频道 · 每条排期同时发到 2 个启用频道」，停用一个后临时把 84 条该频道待发行标 skipped、重新启用恢复 84 条 pending，无 JS 报错。
- **备份**：`qq_feed/{targets.py,web.py,static/app.js,static/index.html}.bak_equalchannels`、`data/{qq_feed.db,sources.json}.bak_equaltargets`。

### 11.10.61 双频道真实排期发布验收（2026-12-29）

- **测试方式**：临时把 config.yaml 217 账号 `max_per_day` 4→8（因 2 个频道折算后各号今日额度 2/2 已满、今日已发 6/6 达 target），重启发布台；调用 `POST /api/posts/541/schedule_at {"at":"2026-12-29 18:45:29"}` 把已通过池里帖子 #541（标题/正文「ootd」，1 图）真实排期；由调度线程自动到点发布。
- **结果（真实外发，两个频道均成功）**：
  - 帖子 #541 状态 `published`，`published_at=2026-12-29 18:46:18`，`account_uin=2175075194`，`target_feed_id=B_628f336b145e08001441152190095466160X60`（主目标兼容字段）。
  - `post_target_results` 两行均 `published`：
    - `pd78757535` Cosplay美少女鉴赏频道：`target_feed_id=B_628f336b145e08001441152190095466160X60`，`feed_guild_id=655241334099809978`，`feed_channel_id=746537658`，`published_at=18:45:54`；`logs/publish_api_1798541154.json` PublishFeed `retcode=0`。
    - `pd47398793` 爱看cos的加菲猫：`target_feed_id=B_7a8f336b36cd09001441152190095466160X60`，`feed_guild_id=671970004101960395`，`feed_channel_id=747512368`，`published_at=18:46:18`；`logs/publish_api_1798541178.json` PublishFeed `retcode=0`。
  - 两目标间隔 11 秒（18:45:54 → 18:46:05 开始第二个），未重复发主频道；日志见 18:45:33–18:46:18 `qq_feed.publisher` 两轮编辑器/上传/发表记录。
  - 外部核验：浏览器上下文 FeedClient 抓 `pd47398793` 帖子广场返回 `B_7a8f336b36cd09001441152190095466160X60｜ootd｜2026-12-29 18:46:18`；主频道 feed 列表因广场排序未在首页列出，但 PublishFeed 接口回执与 feed id/频道 id 已确认。
- **收尾**：已恢复 config.yaml `max_per_day: 4` 并重启；217 今日已发 3（额度 2，今日不再排发），目标面板仍为两个启用频道。

### 11.10.62 控制台直接修改每日发布数量 + 主频道补来源（2026-12-29）

- **主频道来源**：`Cosplay美少女鉴赏频道 pd78757535` 之前只是 target 未在 sources.json，现加入来源 `qq_pd78757535`（enabled=true、不自动拉取），面板两个频道均显示 `来源✓`。
- **控制台改数量**：左侧栏新增「每日发布数量」面板（位于「发布频道」下面）：
  - 显示当前「自动/自定义：每天 N 帖（每个启用频道各 N 条）」及「每条帖子同时发到 N 个启用频道，共 N×频道数 次频道发布/天；保存后点『一键排期』按新数量重铺」。
  - 输入 1–500 保存调用 `POST /api/publish/daily_posts {posts:N}`，写 settings `publish_daily_posts`；「恢复自动」清空该设置回到档位/账号上限自动计算；回车可直接保存。
  - 新增 `ramp.daily_posts_override/DAILY_POSTS_KEY`，`ramp.effective_target` 优先返回自定义值；`accounts.split_quotas/day_quotas` 支持 `ignore_caps`（自定义时按启用账号均分目标帖数，不受单号 `max_per_day` 限制）；`Planner.__init__/_place/_reflow_today` 与 `inventory_summary` 使用自定义目标；`/api/state` 新增 `daily_posts`、`daily_posts_override`。
- **验证**：单测新增 `test_daily_posts_override`（自动 6 → 自定义 12 均分 4/4/4 → 恢复自动 6）；全量单测通过。Playwright 实测面板输入 6→12 摘要与提示实时变化（24 次频道发布/天），点「恢复自动」回到 6 帖/天，无 JS 报错；当前 settings 已恢复为自动（override 空）。
- **备份**：`qq_feed/{ramp,accounts,planner,web}.py.bak_dailyposts`、`qq_feed/static/{app.js,index.html,style.css}.bak_dailyposts`。

### 11.10.63 发布频道与每日发布数量移入顶栏「发布设置」抽屉（2026-12-29）

- **需求**：把左侧栏的「发布频道」「每日发布数量」移到导航栏，做成右侧抽屉。
- **实现**：
  - `index.html`：顶部状态栏新增 `#btn-publish-settings`「发布设置」药丸（摘要 `#nav-publish-summary` 显示 `N 频道 · M 帖/天`）；`#targets-panel`、`#daily-panel` 从侧栏移入新的 `#settings-drawer` 右侧抽屉（复用 `.side-drawer` 结构，标题「发布频道与每日发布数量」）。
  - `app.js`：`initSideDrawer` 改为通用 `bindSideDrawer`，同时绑定提醒抽屉与发布设置抽屉（按钮打开、×/遮罩/Esc 关闭）；`loadState` 更新顶栏摘要；原有渲染/保存/启停逻辑沿用原 ID 不变。
  - `style.css`：抽屉内 `.targets-panel` 去外边距、列表不限高；UI 规范同步更新。
- **验证**：Playwright 实测侧栏不再显示两块面板；顶栏「发布设置」显示 `2 频道 · 12 帖/天`（当前库内自定义 12 帖/天），点击右侧滑出抽屉显示发布频道 2 行 + 每日发布数量面板，× / Esc 关闭正常，无 JS 报错。
- **备份**：`qq_feed/static/{index.html,app.js,style.css}.bak_settingsdrawer`、`docs/ui-design-system.md` 直接更新。

### 11.10.64 发布设置抽屉信息补全：排期影响因素 + 库存/档位/账号额度全部可改（2026-12-29）

- **需求**：说明排期帖子数量受哪些因素影响；库存天数等都要能在控制台改；全部控制与信息收进顶栏「发布设置」抽屉。
- **抽屉结构**（`#settings-drawer` → 「发布设置」）：
  1. **排期概况与影响因素**（新）`#schedule-overview`：逐项显示当前已排期/库存天数、每日发布条数（自定义/自动+档位/账号折算）、启用发布频道数与每天频道发布次数、库存目标 = 库存天数×每日条数、每号库存上限、已通过池可分配、发帖档位、账号总额度与自动折算上限、当前规则；底部说明最终排期 ≈ min(库存目标, 可重铺排期+已通过可分配)，受窗口/间隔限制。
  2. **发布频道**（原有）。
  3. **每日发布数量**（原有，可改/恢复自动）。
  4. **排期库存**（原在提醒抽屉，移入）：库存天数 1–60、每号库存上限 0–1000、保存库存，并补充库存目标公式说明。
  5. **发帖档位**（原在提醒抽屉，移入）：回退一档/晋级一档/继续爬坡 + 最近风控 + 说明（自动模式取档位与账号折算较小值，自定义每日条数优先）。
  6. **账号额度与间隔**（新增可编辑）`#account-limits-panel`：每个启用账号一行，可改「每日上限（频道发布次数 1–100）」「间隔（5–1440 分钟）」并保存；说明自动模式下单号帖数=上限÷启用频道数，自定义每日条数时不受上限限制。
  - 提醒抽屉 `#side-drawer` 只保留 banner/overdue 提醒。
- **接口/后端**：新增 `POST /api/accounts/limits {uin,max_per_day,gap_minutes}`；`config.set_account_limits` 更新 `data/accounts.yaml`（追加账号）与 `config.yaml` 对应账号块（正则只改 max_per_day/gap_minutes，保留注释），并同步内存 cfg + `reload_accounts()`。
- **验证**：Playwright 实测抽屉 6 个区块全部可见，排期概况显示 `排期 84/84 条 · 库存 7 天 · 每帖 2 频道` 等完整字段；库存天数改 5 保存后库存目标变 60 条（summary 84/60），恢复 7 回到 84；账号额度保存（4/90）提示成功且配置文件未被破坏（值仍 4/90）；提醒抽屉不再包含档位/库存卡；无 JS 报错。全量单测通过。
- **备份**：`qq_feed/{config,web}.py.bak_scheddrawer`、`qq_feed/static/{index.html,app.js,style.css}.bak_scheddrawer`。

### 11.10.65 添加账号改为弹二维码扫码、自动识别 QQ 号（2026-12-29）

- **需求**：账号面板点「添加账号」直接弹二维码，不再要求手输 QQ 号。
- **实现**：
  - `login_session.py`：`LoginSession` 新增 `new_account/new_name/new_cap/new_gap` 模式；空 profile 启动扫码页，登录成功（skey/p_skey）后从 cookie `p_uin/uin/superuin/pt2gguin` 识别 uin、`ptnick_<uin>`（hex UTF-8）识别昵称；`_finalize_new_account` 先把 cookie 保存到 `data/auth/<uin>.json`，关闭浏览器后把临时 profile 移到 `data/profile_<uin>`（目标已存在则复用旧目录），新账号写入 `data/accounts.yaml`（备注/昵称/上限/间隔）；若扫的是已有账号则只更新登录态不重复添加；失败/超时/取消自动清理临时 profile。
  - `web.py`：新增 `App.login_start_new`（会话 key `__new__`，独立锁，成功后 `reload_accounts` + 登录态写 setting）；`POST /api/login/start` 支持 `{new_account:true, name, max_per_day, gap_minutes}`。
  - `index.html`：账号弹窗去掉 QQ 号输入框，按钮改「添加账号（扫码）」；`app.js`：点击后调用新账号扫码会话（`qr/login/status?uin=__new__` 轮询，成功 toast 自动添加的 uin 并刷新账号列表，已存在则提示更新登录态）。
- **验证**：Playwright 实测账号弹窗无 QQ 号输入框，点「添加账号（扫码）」3.0s 弹出二维码并进入 `waiting`，关闭 QR 后会话取消、临时 profile 清理；新增 `tests/test_login_new_account.py` 3 项（cookie 识别 uin/昵称、已有账号不重复、新账号移动 profile 并写 accounts.yaml）；全量 167 项单测通过。
- **备份**：`qq_feed/{login_session.py,web.py}.bak_qradd`、`qq_feed/static/{index.html,app.js}.bak_qradd`、`docs/ui-design-system.md.bak_qradd`。

### 11.10.66 修复今日超时未发 #471：新频道未加入导致「暂无发帖权限」（2026-12-29）

- **现象**：`#471 想要一个穹和一样的妹妹吗` 19:38 发布时主频道（Cosplay美少女鉴赏频道）成功，新频道（爱看cos的加菲猫 pd47398793）失败 `no-permission: 页面提示「暂无发帖权限」`，帖进入 2 分钟后重试并出现在「超时未发」。
- **根因**：爱看cos的加菲猫由 2175075194 创建，只有创建账号是成员；1420286242 等其它轮转账号没加入该频道，无法发帖。
- **修复**：
  - 用 `expand.join_channel` 让 `1420286242 / 3372543343 / 1512411401` 全部加入 `pd47398793`（均返回「加入成功」）；随后手动 `POST /api/posts/471/publish`，只补发失败的新频道目标：19:41:35 成功 `B_6f9c336bac1406001441152216269931450X60`，帖子 `published`，两个频道均 published，overdue=0。
  - 防复发（`qq_feed/web.py`）：
    - 创建频道成功后台线程 `join_accounts_to_channel_async`：除创建账号外，其余启用的发布账号自动加入新频道；
    - 扫码新增账号成功后台 `join_account_to_targets_async`：新账号自动加入所有当前启用的发布频道（主频道+新建频道）；
    - 发布时兜底 `_join_target_with_ctx`：若某目标仍报 `no-permission/暂无发帖权限`，用当前账号浏览器打开目标频道点加入后立即重试该目标一次，不再直接判失败。
  - 修正 `test_daily_posts_override` 以适应新增第 4 个账号（动态计算自动折算上限/均分），全量 167 项单测通过；发布台已重启。
- **备份**：`qq_feed/web.py.bak_autojoin`。

### 11.10.67 新增 `/modupdate` MOD 每日更新群发（2026-12-29）

- **功能**：控制台新增「MOD更新」页面（顶栏第六项）：上传 wave-mod 每日更新导出的 `每日更新-YYYY.M.D.zip`（或直接多选图片）→ 缩略图预览 → 刷新/勾选 3372543343 的群 → 点「开始发布」。管理员 `2175075194` 对每个选中群发送一条合并消息（每张二维码预览图一个节点、按文件名自然排序、节点发送者为 217，>1400KB 自动压缩副本），`verify_group_forward` 校验落库后，群主 `3372543343` 紧跟发 `@全体成员 + 今日 MOD 更新`；按「日期+群」防重，可强制重发，`@全体` 失败可单独重试。
- **实现**：`qq_feed/modupdate_store.py`（`mod_batches/mod_images/mod_deliveries/mod_group_sel` 表）、`modupdate_core.py`（zip 校验/自然排序/拉群/两账号批量发送）、`modupdate_web.py`（`/api/modupdate/*`）、`static/modupdate.html` + `modupdate.js` + `style.css` 的 `.mu-*` 类（登记到 `docs/ui-design-system.md` 第 13 节）；`web.py` 路由挂载；`config.yaml` 新增 `mod_update:`；PRD `docs/mod-update-broadcast-prd.md`；单测 `tests/test_modupdate.py` 15 项。
- **实测**：用 `每日更新-2026.12.26.zip`（20 张）向 `test1`（1139262251）、`test2`（1015722570）发送成功；群历史确认两群各有一条 217 发出、20 个图片节点的合并消息，随后 337 发 `@[all] 今日 MOD 更新`；`/modupdate` Playwright 截图无 JS 错误；全量单测通过。
- **修复**：`_member_ok` 对 `get_group_member_info` 超时不再误判“不在群”（重试后若仍为超时则交给发送接口判定）。
- **2026-12-29 修复**：/modupdate 点击失败「切换到管理员 2175075194 失败：便携 QQ 当前正在等待 1420286242 扫码登录」：`modupdate_core._switch_account` 遇到别的账号停在扫码页时先 `napcat.stop` 再切；新增 `napcat.begin_op/end_op/op_busy` 跨任务占用锁（MOD 群发全程持锁，合并排期 `_tick_one` 让路并顺延 30s，`merged_web._send_one` 被占用时直接返回提示），避免群发中途被排期切号打断；复测 test1/test2 均成功。

### 11.10.68 新增 `/x` 推特运营页（2026-12-31）

- **功能**：控制台新增「推特」页面（顶栏末尾第七项）：自动导入 `_tmp/x_profile*` 本地 Chrome profile（已录入 @syq1081871、@JeanLoganYig）；账号资料/状态/养号阶段与代理配置；一键检测代理出口 IP + x.com 连通性并写回；确认/启动本地 SSH SOCKS 代理隧道并打开独立 Chrome 登录/发帖窗口；养号阶段计划（1 纯浏览→2 轻度互动→3 完善资料→4 试发内容）与每日动作日志；推文草稿/队列/发布历史（280 字校验、复制文案、打开发帖窗口、标记已发布/失败、回填推文链接）。
- **实现**：`qq_feed/x_store.py`（`x_accounts/x_warmup_logs/x_tweets` 表）、`x_core.py`（本地 profile 导入、curl 代理检测、SSH 隧道与 Chrome 启动、养号与推文账本）、`x_web.py`（`/api/x/*`）、`static/x.html` + `x.js` + `style.css` 的 `.x-*` 类（登记 `docs/ui-design-system.md` 第 14 节）；`web.py` 挂载 `/x`；`config.yaml` 新增 `x:` 段；单测 `tests/test_x_page.py` 6 项。
- **验证**：/x 页面 Playwright 无 JS 错误；真实检测 @JeanLoganYig 代理出口 43.135.10.175 HK / x.com 200，@syq1081871 出口 43.207.82.107 JP / x.com 200；UI 新建草稿→标记已发布→删除端到端通过；全量单测通过。
