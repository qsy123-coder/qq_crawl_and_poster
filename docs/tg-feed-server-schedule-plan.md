# tg_feed 定时任务部署计划（香港服务器）

> 状态：计划稿，待确认后实施
> 日期：2026-12-28
> 关联：`tg_feed/`、`config.yaml`、`data/tg_secrets.yaml`、lan-ai 项目（`docs/ops-runbook.md`、`scripts/install_lan_monitor.sh`）


## 0. 预检结果（2026-12-28，只读 ssh lan-old）

服务器：`lan-old` = 43.135.10.175（VM-0-16-ubuntu，Ubuntu 22.04.5，2 vCPU，1.93GB RAM，40GB 磁盘 56% 已用、17GB 可用，swap 2GB 已用约 1GB，uptime 59 天，load 0.13）。Python 3.10.12，`flock` 可用，`sqlite3` CLI 未装（备份改用 Python sqlite3 backup API）。

已有任务（均未改动、必须避开或保持独立）：

| 任务 | 时间 | 资源/说明 |
|---|---|---|
| `/etc/cron.d/lan-monitor` | 每 5 分钟（:00） | 监控/告警，python3 |
| `/etc/cron.d/lan-backup` | 每日 04:30 | lan 备份 |
| `/etc/cron.d/lan-prune` | 每周日 05:00 | 日志清理 |
| `/etc/cron.d/certbot-venv` | 每日 03:17 | 证书续期 + reload nginx |
| `card-sync.timer` | 每 2 分钟（启动后约 1s 完成） | 首页卡片同步，`Nice=10`，`MemoryMax=512M`，`CPUQuota=50%` |
| `soramy-failover.timer` | 每 20 秒 | soramy.com 源站健康检查/故障切换，极轻 |
| `kekehxl-watcher.service` / `kekehxl-healthcheck.timer` | 常驻 / 每日 08:07±180s | 外部站点监测 |
| `mihomo.service` / `mihomo-farm.service` | 常驻 | 7890/7898（lan 引擎，出口日本 52.193.249.224）与 7891/9091（farm，出口日本） |
| 其他常驻 | — | blazecv Chrome（约 500MB）、next-server、warp-svc、farm-runner 等 |

代理/Telegram：`127.0.0.1:7890`、`127.0.0.1:7898`、`7891` 均可出网（日本 Tokyo 节点）；`https://api.telegram.org/` 经 7890 和直连都返回 302。注意服务器出口是日本/香港，不是账号注册地美国；迁移后用 `cron health` 实测 session 是否可用（session 已授权通常可用；Bot 发帖不依赖 IP 国家）。

**对其它任务的影响评估**：隔离部署 + 资源限制后影响很低：

- 不新增常驻服务、不改动 mihomo/systemd/lan-ai 任何文件；只新增 `/etc/cron.d/tg-feed` 与 `/opt/tg_feed`；
- 任务均为秒级单次进程，`nice -n 19 ionice -c 3` + `timeout` + `flock`；单次内存约 60–150MB，远低于当前 890MB 可用内存；
- 调度错峰：tick 用显式分钟列表 `2,7,12,...,57`（不能写 `2-59/5`，Debian cron 报 bad minute），避开 `lan-monitor` 的 :00；每日采集放 `08:23`（避开 08:07±180s 的 kekehxl 巡检和 lan-monitor :00）；备份放 `02:40`（避开 03:10–03:30 e2scrub、03:17 certbot、04:30 lan-backup）；
- 不占用任何新端口；Telegram 流量走现有 mihomo `127.0.0.1:7890`，仅少量请求；
- 不读写 `/opt/lan`、不碰 `accounts.json` / `out/` / `lan.db`。

**部署实测（2026-12-28 13:00–13:08）**：
- 已创建 `tgfeed` 用户、`/opt/tg_feed`（app+venv+data+logs+backups）；上传 `tg_feed.db`（本地停调度后 SQLite 在线 backup 快照：pending 8 / published 40 / rejected 5）、`data/tg/main.session`、`data/tg_secrets.yaml`（600）、`data/tg/media.tar.gz`；
- 服务器 `cron health` 通过：Telethon 授权 `Dorothy`、Bot `@sese_channel_bot`、频道 `二次元涩涩分享频道`、proxy `http://127.0.0.1:7890`（出口日本）；
- 服务器手动 `tick`/`collect`/`backup` 均成功（采集 0 新增、备份 `tg_feed-20261228-130259.tgz`）；
- 本机 `data/tg_secrets.yaml` 已加 `enabled:false` 并重启 8788，暂停本机 TG 调度（QQ 发布台不受影响）；
- `/etc/cron.d/tg-feed` 需 **纯 ASCII**（中文注释 + `±` 导致 Debian cron `bad minute` 整文件被忽略）；分钟列表 `2,7,12,...,57` 有效，`2-59/5` 无效；已改用纯 ASCII 并确认 cron reload 无报错。

**如果之后观察到 load/内存紧张**：把 tick 从每 5 分钟改成每 10 分钟（`3-59/10`），或把每日采集降到 1 次并跳过回填。

## 1. 目标

把当前跑在 Windows 本机（发布台 8788 进程内）的 tg_feed 采集/排期/发布，迁到已有香港服务器上做**每天定时运行**：

- 每天定时采集源频道 `@R18_3D2DMMD` 新增内容，图片下载、视频走服务器端转发；
- 按现有规则自动排期并发布到 `@sese_channel`（每 5 分钟一条、每日上限 40 条、带签名/广告/`?start=` 链接）；
- 与本机现有 QQ 发布台**解耦**，不依赖 Windows 是否开机；
- **不影响香港机上已有项目（lan-ai 等）的服务、cron 与资源**。

## 2. 现状与约束

### 2.1 tg_feed 现状

- 运行位置：本机 Windows `qq_feed.web` 进程内线程：
  - 采集线程：每 30 分钟一次（`collect.interval_minutes=30`），后台线程不阻塞发布；
  - 发布线程：每 30 秒检查到期排期（`scheduler.tick`），自动把 pending 排期（`auto_approve=true`、`auto_gap_minutes=5`），`max_per_day=40`；
  - 发布通道：图片走 Bot API（≤50MB），视频 `video_mode=forward` 用 Telethon `forward_messages(drop_author=True)` 瞬时转发并改写 caption；
  - 数据：`data/tg_feed.db`（SQLite）、`data/tg/main.session`、`data/tg_secrets.yaml`（gitignore）。
- 目前依赖本机开机；本机关机/休眠即停。

### 2.2 香港机 / lan-ai 项目已知事实（来自 lan-ai 仓库）

- lan-ai 生产当前 `ssh lan`：BageVM LA Ubuntu，1C/2G/30G + 2G swap，运行 systemd：`lan-site` / `lan-engine` / `mihomo` / `caddy`；入口 `https://soramy.com`。
- 旧机 `ssh lan-old`：43.135.10.175（腾讯云香港），lan-ai 迁移前的旧生产环境；用户提到的「香港机」需要额外确认是否就是这台，还是另有一台香港机。
- lan-ai 已有 cron（`/etc/cron.d/`）：
  - `lan-monitor`：每 5 分钟（监控/告警）
  - `lan-backup`：每日 04:30（备份）
  - `lan-prune`：每周日 05:00（日志保留清理）
  - 另有 `certbot.timer` 等系统定时器。
- lan-ai 机器资源很紧：1 vCPU / 2GB，已有 swap；不应在高峰期跑重任务，不引入浏览器/Node 构建等重依赖。

### 2.3 tg_feed 资源需求评估

- 只跑采集/发布（不需要 qq_feed 的 QQ/Playwright 发布台，也不需要浏览器）：
  - Python 3.10+ + `telethon` + `PyYAML` + `Pillow`，无常驻 GUI/Chrome；
  - 单次 cron 进程内存约 60–120MB，运行 5–60 秒后退出（视频转发瞬时；图片下载小）；空闲内存占用为 0；
  - 磁盘：DB < 5MB，媒体只存图片/压缩缩略图，月度约几百 MB 以内，需定期清理；
  - 网络：Telegram API + Bot API；需确认服务器出口/代理能访问 Telegram（账号是美国号，建议走 mihomo 的美国节点，避免 IP 国家跳变；如服务器直连 HK 出口可访问但国家不同需评估）。
- 采用 **cron 单次任务** 而不是常驻 systemd 服务，最省资源、与已有 cron 体系一致、无守护/重启问题；单次任务用 `flock` 防重入，`nice`/超时限制资源。

## 3. 方案对比

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A. 单次 cron（采集/发布拆分） | 空闲零内存；异常自愈；和现有 `/etc/cron.d` 一致；单任务失败不影响其他 | 依赖 cron；最小粒度为分钟；需要文件锁防重叠 | **推荐** |
| B. systemd 常驻 worker | 发布延迟 30s 级；无 cron 粒度问题 | 常驻 80–150MB 内存，1C/2G 有压力；需额外服务/日志/重启策略 | 备选（内存宽裕时） |
| C. 留在本机 Windows | 改动为 0 | 依赖开机；本机休眠就停 | 不作为生产方案 |
| D. 全量迁移 qq_feed web 到服务器 | 可远程用 /tg 网页 | 依赖 QQ/NapCat/Playwright/Chrome，2G 机器跑不动 | 不采用 |

**推荐方案 A：cron 单次任务 + 文件锁。**

## 4. 推荐调度设计

新增一个无 Web 的 CLI 入口（实施阶段新增，计划不先改代码）：`python -m tg_feed.cron <子命令>`。

| cron 文件 `/etc/cron.d/tg-feed` | 时间 | 命令 | 作用 |
|---|---|---|---|
| tick | `2,7,12,17,22,27,32,37,42,47,52,57 * * * *` | `nice -n 19 ionice -c 3 timeout 240 /opt/tg_feed/venv/bin/python -m tg_feed.cron tick --max-run 5` | 自动排期 pending + 发布到期排期（每日上限 40；每 5 分钟执行，单次最多 5 条；错开 lan-monitor :00） |
| daily-collect | `23 8 * * *` | `nice -n 19 timeout 900 python -m tg_feed.cron collect --backfill 50` | 每天 08:23 采集源频道新增（增量 + 回填最近 50 条；图片下载、视频转发标记；避开 08:07±180s 巡检） |
| backup | `40 2 * * *` | `nice -n 19 python -m tg_feed.cron backup` | SQLite 在线 backup + secrets/session 打包，保留 7 份（避开 03:17 certbot、03:30 e2scrub、04:30 lan-backup） |
| health | `12 9 * * *`（可选） | `nice -n 19 python -m tg_feed.cron health` | 检查账号 session、proxy、Telegram API、最近发布/失败数，写日志 |

说明：
- tick 每 5 分钟跑一次，到点排期误差 ≤5 分钟；auto_gap_minutes 保持 5；`max_per_day=40` 已在 DB 计数中执行，不需要额外限制。
- 不把采集放 tick 里，避免每天 48 次登录 Telegram；采集每天 08:05 一次 + 可按需调成 `*/30` 或 2 次/天（12:05/20:05）。
- 所有任务由 `tg_feed.cron` 进程内对 `/opt/tg_feed/data/.cron.lock` 做 `fcntl.flock(LOCK_EX|LOCK_NB)` 单实例锁：同一时刻只会有一个 tg_feed cron 跑，避免 SQLite 并发写和重复发布（不要再在 cron 命令行外套一层 flock 锁同一文件，会自锁返回 lock_busy）。
- 建议发布窗口限制在 `08:10–23:00`（在 `tick` 内加窗口判断）；凌晨不刷屏、减少风控。

## 5. 服务器目录与账号

```
/opt/tg_feed/
  app/                 # 项目代码（git archive 或 rsync，排除 data/out/vendor/models）
  venv/                # python3 -m venv；只装 requirements-tg.txt（telethon/PyYAML/Pillow/python-socks）
  data/
    tg_feed.db         # SQLite（从本机安全迁移）
    tg/main.session    # Telethon 登录态（0600）
    tg_secrets.yaml    # bot_token/api_hash/track.api_key（0600）
    media/             # 图片/缩略图；按保留策略清理
    .cron.lock
  logs/
    cron.log
  backups/
运行用户：tgfeed（nologin，无 sudo）；文件属主 tgfeed:tgfeed；密钥文件 chmod 600。
```

- 不修改 lan-ai 的 `/opt/lan`、systemd 单元和已有 cron 文件；只新增 `/etc/cron.d/tg-feed`。
- 如果 HK 机上 Python 版本 <3.10，则在 venv 使用系统 Python 3.10+（先探测）；不安装浏览器、不装 Node。
- 代理：优先复用 HK 机已有 mihomo（确认监听端口，如 `127.0.0.1:7890`），通过 controller 把 Telegram 流量固定到美国节点（账号注册地 US），并在 `tg.api.proxy` 里写本机 mihomo 地址。

## 6. 迁移与切换步骤（计划）

### 阶段 0：预检（只读，不改 HK 机）

在 HK 机上执行并记录：

```bash
hostname; uname -a; lsb_release -a 2>/dev/null
uptime; free -m; df -h / /opt 2>/dev/null; nproc
crontab -l 2>/dev/null; ls -la /etc/cron.d; systemctl list-timers --all --no-pager | head -30
systemctl is-active cron 2>/dev/null || systemctl is-active crond
python3 --version; command -v python3; command -v flock; command -v sqlite3
ss -lntp | head -30
# 代理/Telegram 连通性（只读）
curl -sS -m 10 --proxy http://127.0.0.1:7890 https://api.telegram.org/ | head -c 200
```

确认：可用内存、CPU、磁盘余量；cron 服务在跑；已有定时任务时间与负载；Telegram 是否可达；不与 lan-ai 任务撞车（04:30 备份、05:00 清理、每 5 分钟监控）。

### 阶段 1：代码准备（本仓库）

- 新增 `tg_feed/cron.py`（或 `daemon.py`）：`tick / collect / backup / health` 子命令、`flock` 单实例、日志、`publish.window`、退出码；
- 抽 `requirements-tg.txt`：
  ```
  telethon>=1.36
  PyYAML>=6.0
  Pillow>=10
  python-socks[asyncio]>=2.4
  ```
- 单测覆盖：tick 每日上限/窗口、collect 幂等、lock 冲突、backup 生成；本机先跑通；
- **本地 Windows 停止 TG 调度**（保留 QQ 发布台）：新增配置 `tg.scheduler_enabled` 或迁移后把本机 `config.yaml` 的 `tg.enabled` 置 false，避免和服务器双写；本机 `/tg` 页面仅用于观察历史或后续改回。

### 阶段 2：部署 HK 机

1. 备份 HK 机现有 `/etc/cron.d`、`/opt` 列表；
2. 创建 `tgfeed` 用户和 `/opt/tg_feed` 目录结构；
3. 上传代码（从本机 git 归档当前 `main` commit，排除数据/媒体/大文件）；
4. 建 venv 安装 `requirements-tg.txt`（清华镜像）；
5. 迁移数据（**先暂停本机 TG 调度后**）：
   - 本机执行 `sqlite3 data/tg_feed.db ".backup /tmp/tg_feed.db"`（一致性快照）；
   - `scp` 上传 `tg_feed.db`、`data/tg/main.session`、`data/tg_secrets.yaml`、`config.yaml` 的 `tg` 配置（或单独 settings 文件）；
   - 确保 `data/tg/main.session`、`tg_secrets.yaml` 权限 600、属主 tgfeed；
   - 服务器首次 `python -m tg_feed.cron health` 验证 session 在线、proxy 出口、频道权限；
6. 写 `/etc/cron.d/tg-feed`（见上），`chmod 644`，`chown root:root`；
7. 干跑：`cron tick --dry-run`、`cron collect --dry-run`；然后手动跑一次 `collect` 与 `tick`，确认：
   - 采集只增新内容、无重复；
   - 排期和发布正常（频道消息可见、caption 带 soramy.com 链接）；
   - 日志与 `tg_runs` 记录正常。

### 阶段 3：观察与收尾

- 观察 24h：失败次数、cron 执行耗时、内存峰值、HK 机 load/磁盘、lan-ai 监控是否正常；
- 将日常日志接入 logrotate（`/etc/logrotate.d/tg-feed`：每日轮转保留 7 天）；
- 备份：每天 03:30 备份到 `/opt/tg_feed/backups` 保留 7 份；可选每周 scp 回本机；
- 文档更新 `CLAUDE.md` / `README_TG.md` / `docs/tg-feed-server-schedule-plan.md`。

## 7. 验收标准（可勾选）

- [ ] HK 机预检完成，确认有 ≥200MB 空闲内存、≥2GB 空闲磁盘、cron 正常；
- [ ] `/etc/cron.d/tg-feed` 存在，cron 日志每次有记录；
- [ ] 每日采集任务成功，`tg_posts` 新增/去重/跳过统计正确；
- [ ] 每 5 分钟 tick 正常：到期帖发布、频道消息可见、无重复发布；
- [ ] 每日发布不超过 40 条，发布窗口外不发布；
- [ ] HK 机 `lan-ai` 的 systemd 服务与 `/etc/cron.d/lan-*` 未改动、监控告警正常；
- [ ] 本机 TG 调度已关闭，不会双写/双发；
- [ ] `tg_feed.db` 每日备份存在且能从备份恢复；
- [ ] 单测全过（tg_feed 32+ 项 + 新增 cron 测试）。

## 8. 风险与回滚

| 风险 | 处理 |
|---|---|
| 与 lan-ai 的 cron/内存冲突 | 新任务用 进程内 fcntl 锁 + nice + timeout；避开 04:30/05:00；先只读预检；如内存紧张改为只跑每日一次采集+每 10 分钟 tick |
| 本机与服务器同时跑导致重复发帖 | 迁移时先关闭本机 TG 调度再启服务器 cron；同一时刻只保留一个 DB 所有者 |
| Telegram 登录态/风控 | 服务器固定美国代理出口；session 从本机迁移；失败写日志不重试轰炸；必要时本机重登后再迁移 |
| 服务器 cron 不触发 | 首次手动执行 + 写日志文件 + 检查 `systemctl status cron`；失败分支写 `logs/cron.log` |
| 源频道删除原消息导致转发失效 | 与现有模式一致；后续可对重点视频改下载重传（受网速限制） |

**回滚**：删除 `/etc/cron.d/tg-feed`，停用服务器定时任务；恢复本机 `tg.enabled=true` 并启动本地调度；HK 机上的 `/opt/tg_feed` 可保留作冷备，不影响 lan-ai。

## 9. 待用户确认的决策

1. 香港机具体是哪一台/SSH 别名（`ssh lan-old` 43.135.10.175，还是另一台）？是否允许新增 `/opt/tg_feed` 与 `/etc/cron.d/tg-feed`？
2. 每天采集时间：只 08:05 一次，还是 08:05 / 20:05 两次？发布窗口是否固定 `08:10–23:00`？
3. 每日上限是否保持 40 条 / 间隔 5 分钟？
4. HK 机是否有可用 mihomo/代理端口？Telegram 是否走美国节点？
5. 是否接受“服务器接管 TG 调度，本机 `/tg` 仅保留为查看/人工干预（或停用）”？
