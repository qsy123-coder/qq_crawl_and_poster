# QQ 频道发帖扩容与防风控 PRD

> 版本 v0.2 · 2026-12-15 · 状态：待确认
> 关联代码：`qq_feed/planner.py`、`qq_feed/web.py`、`qq_feed/accounts.py`、`qq_feed/store.py`、`qq_feed/publisher.py`、`qq_feed/browser.py`、`qq_feed/config.py`、`qq_feed/static/app.js`、`config.yaml`、`data/accounts.yaml`
> 关联记忆：`CLAUDE.md` §11.10

## 背景与问题

QQ 频道发帖（`pd.qq.com`）当前稳定在 **8 条/天**：4 个账号（2175075194 / 3372543343 / 1420286242 / 3092213701）各 2 条，同号间隔 90 分钟，窗口 `09:30–23:00`。

现在要**提高每日发帖数量与频率**，但必须满足：

1. 平台侧不能触发风控（验证码/滑块、掉登录、发帖被限、账号受限）；
2. 有可执行的测试与灰度节奏，出问题能自动止损、可回滚；
3. 目前 4 个账号共用同一出口 IP、同一 Chrome 版本与近似指纹，容易被「同设备多号」关联，需要做**账号级网络与指纹隔离**。

已确认的产品决策（2026-12-15 访谈）：

- 目标：**16 条/运营日**，4 个账号各 4 条；
- 扩量杠杆：**提高单号额度（2→4）+ 每号固定独立出口 IP + 每号完整指纹隔离**；不新增账号；
- 窗口：**12:30–次日 01:00**，按「运营日」计数（00:00–01:00 发出的帖子算前一天）；
- 灰度：**阶梯爬坡 8 → 10 → 12 → 14 → 16，每档 2 个运营日**，线上真发；
- 风控处置：**自动回退到上一档 + 暂停 24 小时 + 面板/桌面提醒**；
- 出口 IP：用户已有 **每号一条固定代理**；每号固定绑定一个 IP，不轮换；
- 指纹：**完整隔离**（viewport/UA/时区/硬件参数/WebRTC 屏蔽/确定性 canvas+WebGL 噪声，跨次启动保持稳定）。

## 目标 / 非目标

### 目标

- 4 个账号 `max_per_day` 提到 4，日目标由爬坡状态机控制：`8 → 10 → 12 → 14 → 16`，每档满 2 个运营日且无风控事件自动进下一档。
- 每个账号固定走自己的代理出口（`data/accounts.yaml` 新增 `proxy` 字段），**代理不可用则拒绝发布，绝不回退直连**。
- 每账号独立且稳定的浏览器指纹，避免同设备多号关联；WebRTC 不泄露真实 IP。
- 支持跨零点窗口 `12:30–次日 01:00`，所有统计改为**运营日口径**。
- 风控信号检测与自动回退/暂停 24h；面板显示当前档位、观察进度、代理状态、风控事件。
- 提供单测、模拟日回放、线上灰度观察清单与一键回滚。

### 非目标（本期明确不做）

- 不做验证码自动破解/绕过；检测到验证码只做熔断与告警。
- 不新增发布账号；不改内容采集/筛选规则；不动合并记录（`/merged`）排期。
- 不做按小时级复杂节律（工作日/周末差异）；只有「每档固定条数 + 均匀铺槽」。
- 不采购/代管代理；代理由用户提供，代码只负责绑定、探测与失败熔断。
- 不改 Playwright 发布步骤本身（除指纹注入与风控信号上报钩子）。

## 用户故事

1. 作为站长，打开 `/` 能看到「当前档位：10 条/日（第 1/2 天）→ 下一档 12 条/日」，以及每个账号绑定的代理与在线状态。
2. 作为站长，出现验证码/掉登录/限制返回时，系统自动回到上一档并停发 24 小时，面板红条提示原因和恢复时间。
3. 作为站长，我能一键晋级/回退/重新开始爬坡，已排期帖子按新目标重排。
4. 作为站长，00:40 发的帖子仍算前一天的第 N 条，跨零点不会多排或少排。
5. 作为站长，某个账号的代理挂了时，宁可不发也不走直连，面板黄条提示更换代理。
6. 作为站长，我能看到风控事件、档位变更、每号最近发布/失败/代理出口 IP 的记录。

## 方案设计

### 1. 运营日口径

- 运营日 `D` 窗口：**`[D 12:30:00, D+1 01:00:00)`**。
- `op_day(dt)`：`12:30–23:59` → 当天；`00:00–01:00` → 前一天；`01:00–12:30` → 窗口外（规划归属当天，但不允许排期/发布）。
- `Store.count_today/count_day`、`Planner._published/_total/_usage`、`accounts.rank/pick_for_day/stats`、`web.state()` 的今日统计全部改为时间区间查询 `scheduled_at/published_at ∈ [D 12:30:00, D+1 01:00:00)`；不改表结构、不回填历史。

### 2. 跨零点窗口与排期

- `publish.daily_window: ["12:30", "01:00"]`；`Planner._window(D)` 返回 `(D 12:30, D+1 01:00)`。
- `reflow()` 按运营日推进：`max(now+2min, D 12:30) → D+1 01:00`，装不下顺延、不够从后续运营日拉。
- 01:00–12:30 不发布；12:30 前开机只做备排。
- 16 条 / 12.5h ≈ 47 分钟一条；4 号轮转后同号约 3 小时一条（≥90 分钟）；`MIN_SPACING` 保持 15 分钟，抖动按 `min(jitter, spacing*0.15)`。

### 3. 账号额度与日目标

- 4 个账号 `max_per_day: 4`；`publish.daily_target: 16`；有效目标 = `min(ramp.target, sum(enabled caps))`。
- 非整倍数档位（10/14 条）由 `reflow()` 按当天用量轮转分配（例如 10 → 3/3/2/2，14 → 4/4/3/3）。

### 4. 出口 IP 隔离（每号固定代理）

- **配置**：`data/accounts.yaml` / `config.yaml` 每个账号增加：
  ```yaml
  proxy: "http://127.0.0.1:7891"      # 或 socks5://user:pass@host:port
  ```
  支持 HTTP/SOCKS5；账号与代理一一固定，不做轮换。
- **启动**：`browser.launch(..., proxy=...)` 把代理传给 Playwright 持久化上下文；有代理时不再加 `--no-proxy-server`，同时加：
  - `--force-webrtc-ip-handling-policy=disable_non_proxied_udp`
  - `--webrtc-ip-handling-policy=disable_non_proxied_udp`
  - 初始化脚本里屏蔽 `RTCPeerConnection` / `webkitRTCPeerConnection`（或返回空实现），防止 WebRTC 泄露本机 IP。
- **失败关闭（fail-closed）**：启动发布前做代理可用性检查（本地端口连通 + 访问 `https://myip.ipip.net` 或 `https://api.ipify.org` 拿出口 IP，5 秒超时）；代理不可用 / 出口 IP 与配置不符 → 不发布、不切换直连，记录事件并在面板提示。发布过程中 `page.goto` 走代理失败同理。
- **固定性**：同账号每次发布出口 IP 保持一致；出口地区与 locale/时区保持一致（国内代理用 `zh-CN` + `Asia/Shanghai`；如使用海外代理需同步时区/语言，否则本身是异常信号）。
- **取舍**：不用「每次发布轮换 IP」——同账号 IP 频繁跳变比固定 IP 更容易被识别；也不做全账号共享一条代理（等于没隔离）。

### 5. 浏览器指纹隔离（完整、按账号稳定）

以 `uin` 为种子，为每个账号生成**固定**指纹参数（首次生成后写入 `data/fingerprints/<uin>.json`，后续复用，避免每次启动变化）：

| 维度 | 做法 |
|---|---|
| 窗口/屏幕 | viewport + deviceScaleFactor 按账号从预设池分配（如 1920×1080@1、1536×864@1.25、1440×900@1、1366×768@1） |
| UA / Client Hints | 按本机 Chrome 主版本生成，账号间在 Windows 平台/版本细节上有差异；同步 `navigator.userAgentData`，避免 UA 与提示不一致 |
| 硬件参数 | `navigator.hardwareConcurrency`（4/8/12/16）、`deviceMemory`（4/8/16）按号分配 |
| WebGL | `getParameter(UNMASKED_VENDOR_WEBGL/RENDERER)` 返回该账号固定的常见 ANGLE/D3D11 字符串 |
| Canvas / Audio | `toDataURL`、`getImageData`、`OfflineAudioContext` 加入由 uin 派生的**微小确定性扰动**（同号每次一致，不同号不同） |
| WebRTC | 禁用非代理 UDP，屏蔽 RTCPeerConnection 泄露 |
| Headless 特征 | 发布改用 `headless=False + offscreen=True`（屏外有头，贴合现有“有头过验证码”的经验），并移除 `HeadlessChrome` UA 痕迹 |
| 语言/时区 | 与出口 IP 地区一致（默认 `zh-CN`、`Asia/Shanghai`） |
| 其他 | 保持现有 `webdriver=undefined`、`--disable-blink-features=AutomationControlled`；每号独立 profile 目录不变 |

- 只做「每号稳定且互不相同」的指纹，不做每次随机（随机反而像异常）；不伪造不存在的浏览器特性导致 JS 报错。
- 指纹生成器做成独立模块 `qq_feed/fingerprint.py`，`browser.launch()` 读取后注入 init script 与上下文参数。
- 扫码登录、登录检测、发布、删除统一走同一账号的代理与指纹，避免登录时一套、发布时另一套。

### 6. 爬坡状态机

- `settings.publish_ramp`（JSON）：`enabled / stage / stages [8,10,12,14,16] / stage_started_at / stage_started_op_day / days_in_stage / history`。
- 晋级：当前档位满 2 个实际运行且成功发布内容的运营日、期间无风控事件 → 自动 `stage+1` 并 `reflow()`；到 16 后完成。
- 关机日不计入观察天数；内容库存不足时暂停晋级。
- 面板按钮：晋级一档 / 回退一档 / 重新开始爬坡。

### 7. 风控信号与自动回退

| 信号 | 检测位置 | 阈值 |
|---|---|---|
| 发布失败（retcode≠0 / 找不到编辑器 / 发表按钮超时 / 页面异常） | `web._fail_or_retry`、`publisher.publish_post` | 同一运营日 ≥2 次 |
| 掉登录 / 被踢 | `session_state=="out"`、登录守卫 | 单次 |
| 验证码 / 校验页 / 安全验证 | `publisher` 页面检测 `gcaptcha/TEO/验证码/滑块/安全验证/操作频繁` | 单次 |
| 平台限制类返回 | 发布 API message 含 `频繁/限制/封禁/违规/稍后再试/操作过快` | 单次 |

- 触发：写 `publish_risk_events` → `stage=max(0,stage-1)` + `reflow()` → `publish_pause_until=now+24h`（冻结排期）→ 面板红色 banner + 桌面通知；暂停到期自动恢复当前回退档位，**不自动继续爬坡**，需人工点「继续爬坡」重置 2 天观察期。
- 代理故障不计入平台风控事件：单独记为 `proxy_error`，暂停该账号发布并面板提示；其他账号仍可发布。
- 网络类异常（ERR_INTERNET_DISCONNECTED、浏览器启动失败、页面未就绪）不算风控事件。
- 同类事件 10 分钟内去重。

### 8. 面板与接口

- `GET /api/publish/ramp`：档位/目标/观察进度/历史/最近风控事件/暂停截止/每号代理与出口 IP/指纹摘要/库存可支撑天数。
- `POST /api/publish/ramp/advance|rollback|resume|reset`。
- `GET /api/state` 增加 `ramp`、`risk_paused_until`、每账号 `proxy` 状态。
- `/` 页面增加「发帖扩容」卡片与顶栏档位徽标；banner 优先级：风控暂停 > 账号掉线 > 代理故障 > 登录快过期 > 普通暂停。
- 风控事件保留 90 天，启动时清理。

### 9. 内容库存保护

- 16 条/天需要每天 ≥16 条可发内容；面板显示可支撑天数。
- 可支撑 <1.5 天时暂停晋级并黄色提示；库存为 0 时有多少发多少，不硬凑。

## 数据与接口变更

- 新表 `publish_risk_events(id, ts, op_day, kind, account_uin, detail, stage)`。
- `settings` 新键：`publish_ramp`（JSON）、`publish_pause_until`（时间戳）、`publish_proxy_status`（每号最近出口 IP/检测时间/错误）。
- 新文件：`data/fingerprints/<uin>.json`（按 uin 生成后固定）、`qq_feed/fingerprint.py`。
- `config.yaml`：
  ```yaml
  publish:
    daily_window: ["12:30", "01:00"]
    daily_target: 16
    ramp:
      enabled: true
      stages: [8, 10, 12, 14, 16]
      days_per_stage: 2
      pause_hours: 24
  ```
- `data/accounts.yaml` / `config.yaml`：4 个账号 `max_per_day: 4`，每个账号增加 `proxy`。
- 无破坏性迁移：只加表/加键/加文件；上线时按新运营日重排一次。

## 边界与异常

- **跨零点**：00:59 发出的帖子仍计入前一天；新一天从 12:30 开始。
- **代理挂了**：fail-closed，该账号不发，绝不直连；其余账号继续，面板黄条提示。
- **代理出口 IP 变化**（用户换了节点）：检测到变化时暂停该号并提示确认，避免账号 IP 漂移。
- **指纹冲突**：若两个账号被分到同一组 UA/硬件组合，生成器自动顺延下一预设；同号跨重启必须完全一致。
- **登录 48 小时过期**：扫码恢复后不重置爬坡档位，除非发生过风控熔断。
- **发布失败重试**：沿用 `retry_max=3`/15 分钟；最终失败才计风控事件。
- **人工暂停**：现有 `paused` 优先，不触发风控事件。

## 验收标准（可逐条勾选）

- [ ] `op_day` 与区间统计单测覆盖 00:00、00:59、01:00、12:29、12:30、23:59。
- [ ] 12:30 前不发布；12:30–次日 01:00 内按运营日铺满目标条数。
- [ ] 4 号 `max_per_day=4`；16 条档位每号 4 条；同号两条间隔 ≥90 分钟。
- [ ] 爬坡：档 0 满 2 个运营日无风控自动晋 10，依次到 16；关机日不计。
- [ ] 每号请求经各自固定代理出口；用探针接口核对 4 个号出口 IP 互不相同且与配置一致；代理断开时该号拒绝发布且不出现直连请求。
- [ ] WebRTC 测试页面不泄露本机内网/公网 IP；`navigator.webdriver` 为 undefined。
- [ ] 4 个号指纹字段（viewport、UA、hardwareConcurrency、WebGL renderer、canvas hash）互不相同，且同一号重启后完全一致。
- [ ] 注入「掉登录/验证码/限制返回」→ 立即回退一档 + 暂停 24h + 面板/桌面提醒；2 次发布失败同理；单次网络失败不触发。
- [ ] 24h 后自动恢复但不自动晋级；人工点「继续爬坡」后重新计 2 天。
- [ ] 面板可手动晋级/回退/重新开始，操作即时生效并 `reflow`。
- [ ] 跨零点 23:59 与次日 00:30 的帖子计入同一运营日，合计等于目标。
- [ ] 库存 <1.5 天时暂停晋级并提示。
- [ ] 回滚：去掉 `proxy`、`max_per_day=2`、`daily_target=8`、窗口 `09:30–23:00`、清空 ramp/pause 后行为与改造前一致。

## 测试计划

### 单测（pytest + 临时 SQLite）
- 运营日映射、区间统计、`reflow` 跨零点（12:30 开机、00:30 仍在发、23:59 剩 2 条、目标 8/10/12/14/16 各跑一遍）。
- 爬坡状态机推进/关机日/风控回退/去抖/库存暂停。
- 风控信号分类（失败、掉登录、验证码、限制类、代理错误、网络错误）。
- 指纹生成器：同 uin 稳定、不同 uin 互异、预设池不冲突。

### 代理与指纹测试
- 代理探针：对每个账号启动浏览器访问 `https://api.ipify.org`，断言出口 IP = 配置代理出口且 4 号互不相同；禁用代理端口时断言发布被拒绝且无直连。
- WebRTC 泄露测试页：断言不返回本机 IP。
- 指纹一致性：同一账号连续启动两次，记录 UA/viewport/WebGL/canvas hash 完全相同；4 个账号两两不同。
- Playwright dry-run（`/api/posts/<id>/dryrun`）在每号代理+指纹下通过截图确认编辑器可用。

### 集成 / 模拟日回放
- fake clock + 复制 DB 推进 10 个运营日：8→10→12→14→16；注入风控事件验证回退、暂停、恢复。
- 代理失败场景：单号代理断开，验证该号跳过、其余正常。

### 线上灰度
- 第 1–2 运营日 10 条/日（3/3/2/2），第 3–4 12 条/日，第 5–6 14 条/日，第 7 天起 16 条/日（4/4/4/4）。
- 每日核对：发布成功率 100%、零验证码、零掉登录、零限制返回、同号间隔 ≥90 分钟、4 号出口 IP 固定、`publish_risk_events` 为空、内容库存 ≥1.5 天。
- 任一风控信号自动熔断；人工也可一键回退。

## 分期

1. **P1**：运营日 + 跨零点窗口 + 单号额度 4 + 爬坡状态机（8→10→12→14→16）+ 风控事件与自动回退/暂停 + 面板/API + 单测。
2. **P2**：每号固定代理 + 代理探针/fail-closed + `fingerprint.py` 完整指纹 + WebRTC 屏蔽 + 代理/指纹测试。
   > 建议 P2 与 P1 同批上线：先带代理与指纹跑 8 条档 1~2 天确认无异常，再启动爬坡。
3. **P3**（后续）：风控事件趋势、按账号失败率统计、内容库存自动采集提示、可选更高档位。

## 风险与回滚

- 风险：即使做了 IP/指纹隔离，平台仍可能按账号行为/内容限流；代理质量差（共享/机房 IP）本身会提高验证码概率。缓解：固定住宅/移动 IP、完整稳定指纹、阶梯爬坡、同号 90 分钟间隔、自动回退 + 24h 暂停、每日核对指标。
- 回滚：
  - 立即停用扩容：面板「回退一档」到底，或 `POST /api/publish/ramp/rollback`；
  - 停用代理/指纹：从 `accounts.yaml` 移除 `proxy`，`fingerprint.enabled: false`，恢复 `--no-proxy-server` 原逻辑；
  - 完整恢复基线：`max_per_day=2`、`daily_target=8`、`daily_window=["09:30","23:00"]`，清空 `publish_ramp`/`publish_pause_until`，重启服务；
  - 新表/新文件（`publish_risk_events`、`data/fingerprints/`）不影响旧逻辑，可保留或删除。
- 不可逆操作：无（不改历史帖子、不删数据）；灰度期间已发布内容对外可见，只能停发。
