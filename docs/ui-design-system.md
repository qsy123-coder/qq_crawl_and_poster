# QQ频道发布台 · UI 设计规范（唯一来源）

> 适用范围：发布台全部 Web 页面（`/`、`/merged`、`/traffic`、`/expand` 及以后新增页面）。
> 唯一实现：`qq_feed/static/style.css`。
> **任何页面不得再写 `<style>` 块、不得写 `style="..."` 内联样式、不得在 JS 里拼 `el.style.*` 来做视觉。**
> 需要新样式 → 先在 `style.css` 的「组件」区按本规范补类，并在本文档登记，再在页面里用类名。

---

## 1. 风格定位：自然有机风（Organic Editorial）

- **气质**：大地色、纸与布质感、大圆角、不规则 blob 小装饰、衬线大标题 + 无衬线正文。
- **底色**：奶油纸 `--cream`；**分区**：亚麻布 `--linen`；**文字**：树皮棕 `--bark`。
- **强调**：鼠尾草绿 `--sage`（主操作/选中）、陶土橙 `--terracotta`（警告/待审）、湖水青 `--lake`（排期/信息）、砖红 `--brick`（危险/失败）。
- **形状**：卡片 28–32px 圆角；输入 20px 圆角；按钮/标签/搜索框为 999px 胶囊；小头像/缩略图 14–18px 圆角。
- **标题**：Fraunces 衬线（`--font-serif`）；正文 Inter / 系统字体（`--font-sans`）。字体由 `style.css` 顶部 `@import` 统一加载，页面不再单独引字体。
- **质感**：`body::after` 固定极淡纸纹（唯一允许的全局装饰）。
- **禁止**：纯白卡片、纯灰底（`#f5f5f3`/`#fff`）、12px 小圆角、直角按钮、其他色系、渐变按钮、emoji 图标堆砌。

---

## 2. 设计令牌（CSS Variables，全部定义在 `style.css :root`）

| 类别 | 令牌 | 值 / 用途 |
|---|---|---|
| 主色 | `--bark` `--cream` `--linen` | `#5c4033` 文字/主按钮；`#faf6f1` 页面底；`#e9e0d4` 卡片分区 |
| 强调 | `--sage` `--terracotta` `--lake` `--brick` | `#8b9d77` `#d4a373` `#75a191` `#97523a` |
| 文字层级 | `--bark-70` `--bark-55` `--bark-40` | 正文次要 / 说明 / 占位 |
| 线条 | `--line` `--line-soft` | 输入边框 / 分隔线 |
| 淡色底 | `--sage-15` `--sage-25` `--terracotta-15` `--lake-12` | 选中、待审、信息底 |
| 语义 | `--ok` `--ok-bg` `--warn` `--warn-bg` `--info` `--info-bg` `--danger` `--danger-bg` `--danger-border` `--danger-ink` | 状态标签、错误、超时提醒 |
| 字体 | `--font-serif` `--font-sans` | 标题 / 正文 |
| 圆角 | `--radius-card`(32) `--radius-panel`(28) `--radius-card-sm`(22) `--radius-input`(20) `--radius-btn`(999) | |
| 阴影 | `--shadow-soft` `--shadow-modal` | 菜单/卡片悬停 / 弹窗 |
| 布局 | `--side-w`(400) `--page-max`(1180) | 发布台左栏宽 / 文档型页面内容最大宽 |

**禁止在组件里写十六进制颜色**（除 `:root` 令牌定义）。需要新色先加语义令牌。

---

## 3. 字体与字号

| 用途 | 类 / 元素 | 字体 | 字号 |
|---|---|---|---|
| 品牌标题 | `.brand-text h1` | serif 500 | 20px |
| 品牌副标题 | `.brand-text span` | sans | 10.5px，大写间距 |
| 页面/面板标题 | `.panel-head h2`、`.card-head h3` | serif 500 | 18px |
| 大数字（排期倒计时） | `.sched-big b`、`.stat b` | serif 500 | 26px / 22px |
| 详情大标题 | `.post-title` | serif 500 | 30px |
| 弹窗标题 | `.modal-head h2` | serif 500 | 24px |
| 正文 | `body` | sans | 15px / 1.7 |
| 列表/表格正文 | `.card .t`、`.tbl` | sans | 13.5px / 12.5px |
| 说明文字 | `.hint` `.note` `.row-meta` `.post-meta` | sans | 12–12.5px，`--bark-40/55` |

---

## 4. 页面骨架

### 4.1 公共顶栏（四个页面完全一致）

```html
<header class="topbar">
  <div class="brand">
    <span class="brand-mark" aria-hidden="true"></span>
    <div class="brand-text">
      <h1>QQ频道发布台</h1>
      <span>页面副标题</span>
    </div>
  </div>
  <nav class="topnav" aria-label="主导航">
    <a class="nav-item active" href="/">发布台</a>
    <a class="nav-item" href="/merged">合并记录</a>
    <a class="nav-item" href="/traffic">引流配置</a>
    <a class="nav-item" href="/expand">频道扩展</a>
  </nav>
  <!-- 可选：状态药丸 -->
  <div class="topbar-status">…</div>
  <!-- 可选：右侧操作按钮 -->
  <div class="topbar-actions">…</div>
</header>
```

- 当前页对应 `.nav-item` 加 `active`。
- 状态用 `.status-pill`（`ok` / `bad` 修饰）；顶栏纯文字状态用 `.topbar-note`（单行省略）。
- 副标题：发布台 `审核 · 排期 · 发布`；合并记录 `合并聊天记录`；引流配置 `引流模板与目标`；频道扩展 `频道发现与复用`。

### 4.2 两种 body 模式

| 模式 | `body` class | 用途 | 内容容器 |
|---|---|---|---|
| 固定工作台 | 无（默认） | 发布台 `/`、引流配置 `/traffic`、频道扩展 `/expand`：左栏列表 + 拖拽条 + 右栏详情，左右各自滚动 | `<main class="layout">`（`.sidebar` + `.resizer` + `.detail`） |
| 文档流 | `page` | `/merged`：整页纵向滚动，顶栏 sticky | `<main class="page-main wide">` + `.merged-grid`（也可用 `.page-main` 宽 1180 居中） |

```html
<body class="page">
  <header class="topbar">…</header>
  <main class="page-main">
    <section class="panel">…</section>
    <section class="panel">…</section>
  </main>
</body>
```

- 多面板纵向间距由 `.panel { margin-bottom: 18px }` 自带。
- 合并记录两栏：`<main class="page-main wide"><div class="merged-grid"><section class="stack">…</section><aside class="stack">…</aside></div></main>`。
- 发布台 `/` 顶部提示/爬坡/库存包在 `.top-zone`（`height: var(--top-h, auto)`，可滚动），其下 `.v-resizer` 纵向拖拽条拖动改变上方区域与内容库的高度分配（高度存 `localStorage.qqfeed.topH`，双击复位；窄屏隐藏）。`body.v-dragging` 拖拽中光标。
- 工作台模式细节：左栏 `.sidebar` 宽 `--side-w`（默认 400，可拖拽，宽度存 `localStorage.qqfeed.sideW`，各工作台页面共用）；`.sidebar-head` 依次放 `.sidebar-title`（`h2` + `.content-actions` 按钮组）、`.hint`、`.segmented` 分区页签、`.search-wrap`、`.filter-row` 输入；下面是 `.list`。右栏 `.detail > .detail-inner > .detail-scroll`，内容放 `.post`（标题区 `.post-head` + `.card-block` 卡片块）。

---

## 5. 组件目录（只允许使用以下类名）

### 5.1 按钮 `.btn`

| 类 | 用途 |
|---|---|
| `.btn` | 默认透明胶囊按钮 |
| `.btn.primary` | 主操作（深棕实底） |
| `.btn.ghost` | 次级操作（描边） |
| `.btn.warn` | 暂停/警告类（陶土淡底） |
| `.btn.danger` | 删除/拒绝（砖红字） |
| `.btn.small` | 紧凑尺寸（卡片内、工具栏） |
| `disabled` 属性 | 置灰禁用 |

`<a>` 也可直接用 `.btn`（已去下划线）。按钮文字 ≤ 8 个汉字；主操作每屏最多一个。

### 5.1.1 工作台分区页签 / 列表卡

- 左栏分区用 `.segmented`（3 列）或 `.segmented.cols-4`（4 列，紧凑字号）。
- 左栏列表项复用 `.card`（60px `.thumb` + `.card-body` + 可选 `.card-actions` 状态点），当前项加 `.active`。
- 右栏顶部标题区复用 `.post-head` / `.post-badges` / `.post-title` / `.post-meta`；内容块用 `.card-block`。

### 5.2 表单

```html
<div class="fields">
  <label class="field">
    <span>字段名</span>
    <input class="input" placeholder="…">
  </label>
  <label class="field full">
    <span>多行</span>
    <textarea class="ta sm"></textarea>
  </label>
</div>
<div class="form-actions">
  <button class="btn primary">保存</button>
  <span class="hint" id="hint"></span>
</div>
```

| 类 | 说明 |
|---|---|
| `.fields` | 自适应网格（min 220px），`gap 16px` |
| `.field` | 纵向标签 + 控件；`.field.full { grid-column: 1/-1 }` |
| `.input` | 单行输入 / 下拉；`.input.narrow` 窄，`.input.num` 数字窄 |
| `.select` | 胶囊型下拉（筛选器用） |
| `.ta` | 多行文本（默认高 180px）；`.ta.sm` 88px |
| `.search` + `.search-wrap` / `.search-icon` | 带放大镜的搜索框 |
| `.check-row` | 复选框行 |
| `.preview-box` | 只读预览文本块 |
| `.form-row` | 横向表单行（含 select / input / 按钮） |
| `.w-220` `.w-260` `.w-320` `.w-420` | 配合 `.input` / `<select>` 的宽度工具类（上限 100%） |

下拉选项直接用原生 `<select class="input">` 或 `.select`。

### 5.3 面板 / 卡片

| 类 | 用途 |
|---|---|
| `.panel` | 文档流页面的大区块（亚麻底、28px 圆角、内边距 22/24） |
| `.panel-head` | 面板标题行：`<h2>` + `.panel-hint` / `.row` 工具 |
| `.stack` | 纵向 flex，gap 20 |
| `.card-block` | 详情页内部卡片（已有） |
| `.card-head` `.card-hint` | 详情卡片标题行 |
| `.row` `.row-between` | 横向 flex 工具栏（可换行） |
| `.sp` | 弹性占位（`flex:1`） |
| `.hint` `.note` `.muted` | 说明文字 |

### 5.4 标签 / 状态

| 类 | 用途 |
|---|---|
| `.badge` | 中性状态（blob 圆角） |
| `.badge.ok` `.badge.warn` `.badge.bad` | 成功 / 待审 / 失败 |
| `.status-pill`（顶栏） | 汇总数字药丸，`.ok`/`.bad` 修饰；`.clickable` 可点击（如频道扩展「预警」药丸） |
| `.blob-badge.st-*` | 发布台帖子状态（已有） |
| `.card.violation` `.violation-tag` `.blob-badge.violation-badge` | 发布台/合并记录里平台判定违规的帖子标红（红点 tag / 徽标 / 卡片描边） |
| `.src-tag` | 来源频道/抖音标记 |
| `.g-info-chip` | 群信息胶囊：`<span class="g-info-chip"><img class="g-ava sm"> <b>群名</b> <span class="gcnt">123 人</span></span>` |

### 5.5 指标卡 `.stat-grid` / `.stat`

```html
<div class="stat-grid">
  <div class="stat">已发现频道<b>12</b></div>
  <div class="stat">已加入频道<b>6</b></div>
</div>
```

### 5.6 表格 `.tbl`

```html
<div class="tbl-wrap">
  <table class="tbl">
    <thead><tr><th>列</th>…</tr></thead>
    <tbody><tr><td>…</td>…</tr></tbody>
  </table>
</div>
```

- 必须使用 `<thead>` + `<tbody>`；空数据行用 `<td colspan="N" class="muted">暂无数据…</td>`。
- 单元格内辅助信息用 `<div class="muted">`；错误用 `<div class="err-text">`；状态用 `.badge`；缩略图 `.thumb-sm`；图标按钮 `.btn.small`。
- 表格承载不下时在 `.tbl-wrap` 内横向滚动。

### 5.7 行列表 `.row-list` / `.row-item`

用于预设列表、投递目标列表、来源列表等。

```html
<div class="row-list">
  <div class="row-item">
    <div class="row-main">
      <img class="g-ava" src="…">
      <span class="row-title">名称</span>
      <span class="row-meta">说明</span>
    </div>
    <button class="btn small danger">删除</button>
  </div>
</div>
```

### 5.8 弹窗 / 抽屉 / 浮层

| 类 | 用途 |
|---|---|
| `.modal` + `.modal-card`（`.wide` 620px） | 居中弹窗（发布台账号/来源/扫码） |
| `.modal-head` + `.icon-btn` | 弹窗标题 + 关闭 |
| `.m-modal` + `.m-panel`（合并记录右侧抽屉） | 仅合并记录模块使用 |
| `.menu-wrap` + `.menu` | 下拉菜单 |
| `.toast`（发布台）、`.m-toast`（合并记录） | 底部胶囊提示 |
| `.spin`（发布台）、`.m-mini-spin` / `.m-busy`（合并记录） | 加载态 |
| `.lightbox` | 图片/视频大图预览 |
| `.empty-state`（`.compact` `.mini`） | 空状态；`.empty-mark` 为 blob 装饰 |
| `.banner`（`.err` `.warn`） / `.overdue-alert` | 提示条；发布台/频道扩展/合并记录均收进右侧抽屉，不在页面正文显示 |
| `.side-drawer` + `.side-drawer-panel` / `.side-drawer-head` / `.side-drawer-body` | 右侧抽屉（固定定位、半透明遮罩、贴右滑出；顶栏「提醒」「发布设置」药丸按钮分别打开 `#side-drawer` / `#settings-drawer`，关闭按钮/遮罩/Esc 关闭） |
| `.status-pill.has-alert` / `.notice-count` | 顶栏「提醒」入口的高亮与数量徽标 |
| `.guild-form` / `.guild-type-row` / `.guild-radio` / `.guild-desc` / `.guild-msg` | 发布台「创建 QQ 频道」弹窗表单（复用 `.modal-card.wide` / `.field` / `.form-row`） |
| `.guild-targets-wrap` / `.guild-targets-head` / `.guild-targets` / `.guild-target-row` / `.guild-target-empty` / `.guild-msg-sub` | 创建频道弹窗里的发布频道列表（所有频道平等展示、启停按钮） |
| `.target-list` / `.target-row` / `.tr-name` / `.tr-gn` / `.tr-status`（`.published` `.failed` `.skipped`） / `.tr-err` | 帖子详情里的多目标发布状态 |
| `.targets-panel` / `.targets-panel-head` / `.targets-panel-title` / `.targets-summary` / `.targets-list` / `.target-empty` / `.tp-tag`（`.ok` `.warn`） / `.tp-toggle` | 发布设置抽屉「发布频道」面板（全部发布频道平等展示、来源接入标记、启停开关、当前每帖发布频道数） |
| `.daily-panel` / `.daily-edit` / `.daily-num` / `.daily-unit` | 发布设置抽屉「每日发布数量」面板（输入每天帖数、保存、恢复自动） |
| `.sched-factors` / `.factor-row`（`.fk` `.fv`） / `.factor-note` | 发布设置抽屉「排期概况与影响因素」信息列表与说明 |
| `.acct-limits` / `.acct-limit-row` / `.al-name` / `.al-uin` / `.al-cap` / `.al-gap` / `.al-save` | 发布设置抽屉「账号额度与间隔」可编辑账号行 |

### 5.9 群/账号头像

- 头像：`.avatar`（`.xs` `.sm` `.md`），`.avatar-stack` 叠放。
- 群头像：`.g-ava`（默认 20px，`.sm` 18、`.md` 24、`.inline` 14），无图占位 `.avatar-none`。
- 昵称/账号/群号小字：`.m-nick` `.m-uin` `.gid` `.gcnt`（合并记录模块内）。

### 5.10 库存分配与频道扩展专用类

| 类 | 用途 |
|---|---|
| `.inventory-card` | 发布台顶部库存条（与 `.ramp-card` 复用，稍小上边距） |
| `.ramp-field` | 库存条里的标签 + 数字输入组合 |
| `.inv-num` | 库存数字输入宽度（76px） |
| `.card.clickable` | 频道扩展列表中可点击的卡片（替代内联 cursor） |
| `.exp-empty.pad-sm` | 小号空状态内边距 |
| `.exp-actions-top` | 排期编辑操作区顶部对齐 |
| `.exp-top-note` | 排期说明段落上边距 |
| `.exp-params-grid` | 排期参数 4 列网格（窄屏 2 列） |
| `.exp-check-field` | 复选框标签行 |
| `.exp-min0` / `.exp-head-inline` / `.ch-mini-sub` | 频道扩展详情布局辅助 |
| `.exp-inventory-row` | 扩展库存输入行（库存天数 / 每号库存上限 / 保存库存） |
| `.segmented.cols-6` | 频道扩展 6 个页签（频道/排期/已发布/已通过/账号/记录）紧凑页签栏 |
| `.exp-task-progress` / `.exp-progress` | 频道扩展发现+加入后台任务进度条（原生 `<progress>`，显示阶段/关键词/页码/频道计数/百分比/暂停状态） |
| `.mt-4` `.mt-8` `.mt-10` `.mt-12` `.mb-0` | 小间距工具类（≤12px） |

---

## 6. 页面模块约定

### 6.1 `/` 发布台
沿用原有 `.topbar` + `.layout`（`.sidebar` 列表 / `.resizer` / `.detail` 详情）+ 弹窗。侧栏标题右侧按钮组固定用 `.content-actions`；状态筛选 `.segmented`。

### 6.2 `/merged` 合并记录
`body.page` + `.page-main.wide` + `.merged-grid`：
- 左栏 `.stack`：账号面板（`.panel` + `.m-accts` + `.m-groups`）、拉取面板（`.row` 工具条）、记录面板（`.tabs`/`.tab m-tab` + `.m-list` 卡片网格 + `.m-empty`）。
- 右栏 `.stack`：定时排期面板（`.sched-*`）。
- 详情为右侧抽屉 `.m-modal > .m-panel`，编辑节点 `.m-node`。
- 合并记录专属类（`m-*`、`sched-*`、`g-*`）集中在 `style.css` 第 10 节，不散落到页面。

### 6.3 `/traffic` 引流配置（工作台布局，参考发布台）
固定工作台 `.layout`：
- 左栏 `.sidebar`：标题「引流配置」+「重新读取」；`.segmented` 三个分区页签 **全局默认 / 按目标覆盖 / 投递目标**；`#sideList` 列表卡：
  - 全局默认：引流预设卡片（点击选中预设，右侧按钮再载入/应用）；
  - 按目标覆盖 / 投递目标：投递目标卡片（覆盖页点击目标直接切换并读取覆盖）。
- 右栏 `.detail` 三个 `.post.t-view` 按页签切换显隐：
  - 全局默认：模板内容（`.fields` 表单 + `preview-box`）+ 引流预设管理（`pSel` / 载入 / 应用全局 / 删除 / 保存预设 / `row-list`）。
  - 按目标覆盖：目标与预设选择（`oTarget` + `.g-info-chip` + `oLoad`；`oPreset` + 套用）+ 覆盖内容 `.fields`。
  - 投递目标：添加目标 `.form-row` + 目标列表 `row-list`。

### 6.4 `/expand` 频道扩展（工作台布局，参考发布台）
固定工作台 `.layout`：
- 左栏 `.sidebar`：标题「频道扩展」+ 四个操作按钮（立即发现并加入 / 只跑自动加入 / 立即发布一条 / 开关扩展）；`.hint` 操作反馈；`.segmented.cols-4` 四个页签 **频道 / 帖子池 / 账号 / 记录**（带数量）；搜索框；发现关键词输入；手动添加频道输入。
  - `#expList` 列表卡：频道（头像 / 状态 / 群号 / 人数 / 评分）、帖子池（缩略图 / 标题 / 状态 / 张数）、账号（头像 / 登录 / 日额度）、发布记录（帖子 / 频道 / 状态 / 时间）。频道卡点击切换右侧详情。
- 右栏 `.detail`：顶部 `.post-head`（运行状态 blob + 数量 badges + 标题 + 上次发现时间）+ `运行概览` `.card-block`（`.stat-grid` 9 项指标 + `#statusLine`）；其下按页签渲染：
  - 频道：所选频道详情（资料 `.kv` + 简介/评分理由 + 禁用/删除按钮）、账号加入记录、该频道发布记录表。
  - 帖子池：加入帖子（`poolPick` + 加入按钮）+ 帖子池 `.tbl`。
  - 账号：账号 `.tbl`（掉线/暂停可恢复）。
  - 记录：发布记录 `.tbl`。

---

## 7. 状态与语义色映射

| 状态 | 背景 | 文字 |
|---|---|---|
| 待审 / 警告 | `--terracotta-15` | `--warn` |
| 已通过 / 成功 / 在线 | `--sage-25` | `--ok` |
| 已排期 / 已投递 / 信息 | `--lake-12` | `--info` |
| 失败 / 掉线 / 拒绝 / 超时 | `--danger-bg` | `--danger-ink`（强调数字 `--danger`） |
| 中性 / 禁用 | `rgba(92,64,51,.08)` | `--bark-55` |

---

## 8. 禁止清单（Code Review 必查）

1. 页面 HTML 里出现 `<style>` 块 → 打回，样式进 `style.css`。
2. HTML / JS 模板里出现 `style="…"`、`el.style.xxx = …` 做视觉 → 打回，改用类名；显隐用 `.hidden` + `classList`。
3. 组件里写 `#fff` / `#f5f5f3` / `#1d1d1b` 等裸色值 → 打回，用令牌。
4. 页面自造一套按钮/卡片/表格类名（如旧的 `t-btn` `e-card` `qc-btn`）→ 打回，用 `.btn` `.panel` `.tbl`。
5. 字体圆角阴影写死数值 → 用 `--radius-*` `--shadow-*` `--font-*`。
6. 每个页面各写一份顶栏 → 用第 4.1 节公共顶栏。
7. 手机/窄屏是否可用：新组件须在 `@media (max-width: 900px)` 下不溢出（`.tbl-wrap` 可横向滚动）。

---

## 9. 新页面模板

```html
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>页面名 · QQ频道发布台</title>
<link rel="stylesheet" href="/style.css">
</head>
<body class="page">
<header class="topbar">
  <div class="brand">
    <span class="brand-mark" aria-hidden="true"></span>
    <div class="brand-text"><h1>QQ频道发布台</h1><span>页面副标题</span></div>
  </div>
  <nav class="topnav" aria-label="主导航">
    <a class="nav-item" href="/">发布台</a>
    <a class="nav-item" href="/merged">合并记录</a>
    <a class="nav-item" href="/traffic">引流配置</a>
    <a class="nav-item" href="/expand">频道扩展</a>
  </nav>
  <div class="topbar-actions"><!-- 可选操作 --></div>
</header>
<main class="page-main">
  <section class="panel">
    <div class="panel-head"><h2>区块标题</h2><span class="panel-hint">说明</span></div>
    <!-- .fields / .tbl / .row-list / .stat-grid -->
  </section>
</main>
<script src="/xxx.js"></script>
</body>
</html>
```

新增样式只能追加到 `style.css` 对应分区，并在本文件第 5 节登记类名与用法。

---

## 10. 变更记录

- 2026-12-20：建立本规范；`style.css` 收编合并记录全部样式；`/traffic`、`/expand` 从白底灰卡片重做为自然有机风；四页顶栏统一；清除页面 `<style>` 与内联样式。
- 2026-12-20：`/expand`、`/traffic` 重构为与发布台一致的「左栏列表 + 拖拽条 + 右栏详情」工作台布局（分区页签 + 卡片列表 + 详情块）。
- 2026-12-20：发布台/扩展加入库存分配 UI；`expand.html` 的 `<style>` 迁入 `style.css`（10.0 节），`expand.js` 内联 style 全部改类名，四页自查 `grep "<style\|style="` 无输出。
- 2026-12-21：`/expand` 顶栏增加发布概况药丸（今日已发/额度、排期/库存、下次、未发布预警、账号状态 + 头像叠放）、`#exp-banner` 提示条、`#exp-overdue-alert` 未发布预警条、`#exp-overview-card` 扩展发布概况卡（全部复用发布台既有类名，仅新增 `.status-pill.clickable`）。

- 2026-12-23：发布台新增 `.top-zone` + `.v-resizer` 纵向拖拽条（调整上方提示/爬坡/库存区与内容库高度，持久化 `qqfeed.topH`）；修复排期与扩展同账号间隔冲突导致的超时未发（到期无可用账号时顺延到最早可用时间，扩展避让主频道同步使用完整账号间隔）。

- 2026-12-23：`/merged` 顶栏新增「扫码登录」按钮 + `#napcatQrModal` 扫码登录弹窗（复用 `.modal/.modal-card/.qr-wrap/.qr-ph/.qr-tip/.qr-status/.qr-actions`），支持选账号、重启便携 QQ、刷新二维码和自动检测登录成功。

---

## 12. TG 搬运审核台 `/tg`

- 页面：`body.page` + `.page-main.wide` + `.merged-grid`（左列表 `.panel` + `.tabs .tab` + `.m-list`，右概览 `.stat-grid` + 帖子详情 `.post-head` / `.fields` / `.preview-box`）。
- 公共顶栏新增最后一个导航项：`<a class="nav-item" href="/tg">TG搬运</a>`（`/`、`/expand`、`/merged`、`/traffic`、`/tg` 一致）。
- 新增类：`.tg-media-grid`（媒体九宫格）、`.tg-media-tile`（缩略图/视频方块）、`.tg-detail-actions`（详情操作按钮行）、`.tg-preview-text`（发布预览滚动区）。
- 规则不变：不写 `<style>`、不写 `style="..."`、JS 不写 `el.style.*`。

### /tg 今日看板新增类（2026-12-28）

- `.tg-dash`：看板顶部区块（位于 `.merged-grid` 上方）。
- `.tg-dash-bar`：频道/订阅/服务器/同步状态药丸行（复用 `.badge`）。
- `.tg-dash-grid`：看板 2 列网格；`.tg-dash-wide` 跨两列。
- `.tg-dash-list` / `.tg-dash-item` / `.tg-dash-thumb` / `.tg-dash-item-main` / `.tg-dash-item-title`：排期时间线/优先队列条目。
- `.tg-dash-log`：服务器健康日志/最近任务文本块。
- `.tg-dash-health-grid` / `.tg-dash-kv`：健康信息键值格。

### /tg 单屏工作台（2026-12-28 重排）

- 页面骨架改为固定工作台：`body`（非 `body.page`）+ 公共 `.topbar` + 顶部状态条 `.tg-strip` + `<main class="layout tg-layout">`（`.sidebar` + `.resizer` + `.detail`），整页不滚动，仅左侧 `.list` 与右侧 `.detail-scroll` 内部滚动。
- 新增类：`.tg-strip`（顶部状态条；`.spacer` 右侧留白）、`.tg-strip-note`（镜像说明）、`.badge.lake`（下一条排期信息药丸）、`.tg-row-btn`（来源列表可点击行）、`.tg-right-empty`（右侧空态提示）。
- 左侧 `.segmented.cols-5` 页签：待审 / 今日已发 / 排期 / 来源 / 健康；右侧复用 `.post-head`、`.card-block`、`.stat-grid`、`.kv`、`.tg-media-grid`、`.tg-dash-log`。

---

## 13. MOD 更新群发 `/modupdate`

- 页面：`body` + 公共顶栏 + `<main class="layout">`（`.sidebar` 批次列表与上传入口 + `.resizer` + `.detail` / `.detail-inner` / `.detail-scroll` / `.post` / `.card-block`），顶栏最后追加 `<a class="nav-item" href="/modupdate">MOD更新</a>`（六个页面一致）。
- 新增类：
  - `.mu-side-note`：左栏底部流程说明区。
  - `.mu-batch`：侧栏日期批次卡片（复用 `.card` / `.thumb` / `.card-body`，`.active` 高亮当前批次）。
  - `.mu-empty`：空态提示（复用 `.m-empty` 语义，作为 /modupdate 专用类）。
  - `.mu-thumbs` / `.mu-thumb` / `.mu-thumb-img` / `.mu-thumb-meta` / `.mu-thumb-sub`：二维码预览图网格与序号/文件名/尺寸信息。
  - `.mu-groups` / `.mu-group` / `.mu-group-main` / `.mu-group-side`：目标群勾选列表（复用 `.row-item` / `.g-ava` / `.gid` / `.gcnt` / `.tp-tag` / `.badge`），`.mu-group .tp-tag.bad` 表示管理员不在群。
  - `.mu-progress` / `.mu-progress-raw`：发布进度条（原生 `<progress>`）。
  - `.mu-results` / `.mu-res`：本次运行逐群结果（`.ok` / `.bad` 语义色）。
- 投递历史复用 `.tbl-wrap` / `.tbl`；确认框使用浏览器 `confirm()`，不新增弹窗样式。
- 规则不变：不写 `<style>`、不写 `style="..."`；仅拖拽条沿用既有 `--side-w` CSS 变量写法。

---

## 14. 推特运营 `/x`

- 页面：`body` + 公共顶栏 + `.tg-strip` 状态条 + `<main class="layout tg-layout">`（`.sidebar` 列表 + `.resizer` + `.detail` / `.detail-scroll` / `.post`）。顶栏最后追加 `<a class="nav-item" href="/x">推特</a>`（全部页面一致）。
- 左侧 `.segmented` 三页签：账号 / 发推队列 / 发布历史；列表项复用 `.badge` / `.badge.lake`。
- 新增类：
  - `.x-row` / `.x-ava` / `.x-row-main` / `.x-row-title` / `.x-row-sub` / `.x-row-meta`：账号列表行与首字母圆形头像（`.x-row.active` 选中）。
  - `.x-tweet-card` / `.x-tweet-head` / `.x-tweet-preview`：推文队列/历史卡片。
  - `.x-empty`（`.right` 详情区空态）：空列表提示。
  - `.x-check`（`.x-check-ok` / `.x-check-bad`）：代理与登录状态检测结果条。
  - `.x-actions-row`：详情操作按钮换行容器。
  - `.x-stage-box`：养号阶段说明块。
- 复用 `.fields` / `.field` / `.input` / `.select.full` / `.ta` / `.counter` / `.tbl-wrap` / `.tbl` / `.kv` / `.form-row` / `.btn`。
- 规则不变：不写 `<style>`、不写 `style="..."`；拖拽条沿用既有 `--side-w` CSS 变量写法。
