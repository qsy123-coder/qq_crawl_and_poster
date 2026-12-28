/* TG 搬运控制台：顶部状态条 + 左列表 + 右详情（单屏工作台，禁止内联样式）。 */
(() => {
  const state = {
    tab: "pending",
    selected: null,
    selectedSource: null,
    posts: [],
    dash: null,
    counts: {},
    config: {},
    serverOffset: 0,
    refreshTimer: null,
  };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
  const STATUS_LABEL = {
    pending: "待审", approved: "已通过", scheduled: "排期",
    publishing: "发布中", published: "已发布", failed: "失败", rejected: "已跳过",
  };

  function toast(msg, err = false) {
    const el = $("tgToast");
    el.textContent = msg;
    el.classList.toggle("err", !!err);
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    const j = await r.json().catch(() => ({ ok: false, error: "bad json" }));
    if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
    return j;
  }

  function parseServerTime(s) {
    const m = String(s || "").match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})/);
    if (!m) return null;
    return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime();
  }
  function serverNow() { return Date.now() + (state.serverOffset || 0); }
  function countdownText(target) {
    const t = parseServerTime(target);
    if (!t) return "";
    const sec = Math.floor((t - serverNow()) / 1000);
    if (sec <= 0) return "即将发布";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return `${h ? h + "h " : ""}${m}m ${String(s).padStart(2, "0")}s`;
  }
  function fmtHM(s) { return String(s || "").slice(11, 16) || "—"; }
  function fmtDT(s) { return String(s || "").slice(5, 16) || "—"; }
  function firstLine(t) { return String(t || "").split("\n")[0] || "（无正文）"; }

  function thumbHtml(p, cls = "thumb") {
    if (p.thumb_url) return `<div class="${cls}"><img src="${esc(p.thumb_url)}" alt="" loading="lazy"></div>`;
    return `<div class="${cls}"><span class="none">${esc(p.media_kind || "无图")}</span></div>`;
  }

  function renderStrip() {
    const d = state.dash || {};
    const h = d.health || {};
    const r = d.remote || {};
    $("stripChannel").textContent = d.channel ? "@" + d.channel : (state.config.channel_username || "频道");
    $("stripSubs").textContent = `订阅 ${h.subscribers == null ? "—" : h.subscribers}`;
    $("stripToday").textContent = `今日 ${d.published_today ?? 0}/${d.max_per_day || "∞"}`;
    $("stripPending").textContent = `待审 ${d.counts?.pending ?? 0}`;
    $("stripScheduled").textContent = `排期 ${d.counts?.scheduled ?? 0}`;
    const paused = !!d.schedule_paused;
    const limitHit = d.max_per_day && (d.published_today ?? 0) >= d.max_per_day;
    let nextEl = $("stripNext");
    if (paused) { nextEl.textContent = "排期已暂停"; nextEl.className = "badge warn"; }
    else if (d.next_scheduled_at) {
      nextEl.textContent = `下一条 ${fmtHM(d.next_scheduled_at)} · ${countdownText(d.next_scheduled_at)}`;
      nextEl.className = "badge lake";
    } else if (limitHit) { nextEl.textContent = "今日已达上限"; nextEl.className = "badge warn"; }
    else { nextEl.textContent = "等待排期"; nextEl.className = "badge"; }
    const cronEl = $("stripCron");
    if (!h.cron_active) { cronEl.textContent = "cron 未知"; cronEl.className = "badge warn"; }
    else if (h.cron_active === "active" && h.cron_file !== false) { cronEl.textContent = "cron 正常"; cronEl.className = "badge ok"; }
    else { cronEl.textContent = "cron 异常"; cronEl.className = "badge bad"; }
    $("stripNote").textContent = r.error ? `同步异常：${r.error}` : `托管镜像 · 更新 ${r.updated_at ? String(r.updated_at).slice(5, 19) : "—"}`;
    $("tgHint").textContent = r.ok ? "服务器托管中（只读）" : "镜像同步异常";
  }

  function renderTabs() {
    const d = state.dash || {};
    $("c-pending").textContent = d.counts?.pending ?? 0;
    $("c-today").textContent = (d.today_published || []).length;
    $("c-scheduled").textContent = d.counts?.scheduled ?? 0;
    $("c-sources").textContent = (d.sources || []).length;
    document.querySelectorAll("#tabs .seg").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));
    $("tgSearchWrap").classList.toggle("hidden", state.tab === "sources" || state.tab === "health");
  }

  function filteredPosts() {
    const q = ($("tgSearch").value || "").trim().toLowerCase();
    if (!q) return state.posts;
    return state.posts.filter((p) => (String(p.caption || "") + " " + String(p.source_channel || "") + " " + String(p.tags || "")).toLowerCase().includes(q));
  }

  function postCard(p, extra = "") {
    const active = state.selected === p.id ? " active" : "";
    const when = p.scheduled_at ? fmtDT(p.scheduled_at) : (p.published_at ? fmtHM(p.published_at) : "");
    return `<div class="card${active}" data-id="${p.id}">
      ${thumbHtml(p)}
      <div class="card-body">
        <div class="t">${esc(firstLine(p.caption).slice(0, 90))}</div>
        <div class="m"><span>#${p.id}</span><span>${esc(p.source_channel)}</span><span>👁 ${p.views || 0}</span>${when ? `<span>${esc(when)}</span>` : ""}${extra}</div>
      </div>
      <div class="card-actions"></div>
    </div>`;
  }

  function renderList() {
    const list = $("tgList");
    const d = state.dash || {};
    if (state.tab === "pending" || state.tab === "today" || state.tab === "timeline") {
      const items = state.tab === "pending" ? filteredPosts() : state.posts;
      list.innerHTML = items.map((p) => postCard(p, state.tab === "today" ? `<span class="badge">${esc(p.media_kind || "")}</span>` : "")).join("")
        || `<div class="m-empty">暂无内容</div>`;
      list.querySelectorAll(".card").forEach((el) => el.addEventListener("click", () => selectPost(+el.dataset.id)));
      return;
    }
    if (state.tab === "sources") {
      const srcs = d.sources || [];
      list.innerHTML = srcs.map((x) => `<div class="row-item tg-row-btn${state.selectedSource === x.channel ? " active" : ""}" data-ch="${esc(x.channel)}">
        <div class="row-main">
          <b>${esc(x.channel)}</b> <span class="badge ${x.enabled ? "ok" : "warn"}">${x.enabled ? "启用" : "停用"}</span>
          <div class="muted">${esc(x.name || "")} · 总 ${x.total || 0} · 待审 ${x.pending || 0} · 已发 ${x.published || 0}</div>
          <div class="muted">👁 均 ${x.avg_views || 0} / 高 ${x.max_views || 0} · 今日 +${x.today_new || 0}</div>
        </div>
      </div>`).join("") || `<div class="m-empty">暂无源</div>`;
      list.querySelectorAll("[data-ch]").forEach((el) => el.addEventListener("click", () => {
        state.selectedSource = el.dataset.ch;
        renderList();
        renderRight();
      }));
      return;
    }
    const h = d.health || {};
    const nx = h.next || {};
    list.innerHTML = `
      <div class="row-item"><div class="row-main"><b>服务器</b><div class="muted">${esc(h.server_time || "—")} · 订阅 ${h.subscribers == null ? "—" : h.subscribers}</div></div></div>
      <div class="row-item"><div class="row-main"><b>cron</b><div class="muted">${esc(h.cron_active || "未知")}${h.cron_file === false ? " · 缺 crontab" : ""} · 下次 tick ${esc(fmtHM(nx.tick))}</div></div></div>
      <div class="row-item"><div class="row-main"><b>每日任务</b><div class="muted">采集 ${esc(fmtHM(nx.collect))} · 备份 ${esc(fmtHM(nx.backup))} · 健康 ${esc(fmtHM(nx.health))}</div></div></div>
      <div class="row-item"><div class="row-main"><b>最近任务</b><div class="muted">${(h.recent_runs || []).length} 条记录</div></div></div>`;
  }

  async function controlAct(action, params, confirmText) {
    if (confirmText && !confirm(confirmText)) return null;
    try {
      const j = await api("/api/tg/control", { method: "POST", body: JSON.stringify({ action, params }) });
      let msg = "操作成功";
      if (action === "publish_next") msg = `已发布 #${j.post_id}（msg ${(j.msg_ids || []).join(",")}）`;
      else if (action === "pause") msg = "已暂停自动排期";
      else if (action === "resume") msg = "已开启自动排期";
      else if (action === "collect_now") msg = "采集完成";
      else if (action === "update_config") msg = "参数已保存";
      else if (action === "source_toggle") msg = j.enabled ? "已启用源" : "已停用源";
      else if (action === "source_add") msg = `已新增源 ${j.channel}${j.joined ? "（已加入）" : ""}`;
      toast(msg);
      await refresh();
      return j;
    } catch (e) { toast(e.message, true); return null; }
  }

  function bindOverviewControls(d) {
    const h = d.health || {};
    const on = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
    on("ctlCollect", () => controlAct("collect_now", {}, "立即让服务器执行一轮增量采集？"));
    on("ctlPause", () => controlAct(d.schedule_paused ? "resume" : "pause", {},
      d.schedule_paused ? "开启自动排期？" : "暂停自动排期（不影响立即发下一条）？"));
    on("ctlPublish", () => controlAct("publish_next", {},
      `立即发布下一条（忽略窗口/每日上限）？\n当前排期 ${d.counts?.scheduled ?? 0} 条，待审 ${d.counts?.pending ?? 0} 条`));
    on("ctlSave", () => {
      const params = {
        max_per_day: $("ctlMax").value.trim(),
        gap_minutes: $("ctlGap").value.trim(),
        window_start: $("ctlWinS").value.trim(),
        window_end: $("ctlWinE").value.trim(),
      };
      controlAct("update_config", params, "保存发布参数到服务器 config.yaml？");
    });
    if ($("ctlMax")) $("ctlMax").value = d.max_per_day ?? "";
    if ($("ctlGap")) $("ctlGap").value = d.gap_minutes ?? "";
    if ($("ctlWinS")) $("ctlWinS").value = (d.window || [])[0] || "";
    if ($("ctlWinE")) $("ctlWinE").value = (d.window || [])[1] || "";
  }

  function renderOverview() {
    const d = state.dash || {};
    const h = d.health || {};
    const srcs = d.sources || [];
    $("tgRight").innerHTML = `
      <div class="post-head">
        <div class="post-badges">
          <span class="badge ok">${esc(d.channel ? "@" + d.channel : "频道")}</span>
          <span class="badge ${d.schedule_paused ? "warn" : "ok"}">${d.schedule_paused ? "排期暂停" : "自动排期中"}</span>
        </div>
        <h2 class="post-title">TG 搬运工作台</h2>
        <div class="post-meta">今日 ${esc(d.today || "—")} · 订阅 ${h.subscribers == null ? "—" : h.subscribers} · 间隔 ${d.gap_minutes ?? "—"} 分钟 · 窗口 ${esc((d.window || []).join("–") || "全天")}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>今日概览</h3><span class="card-hint">${(d.scheduled || []).length ? "已有排期" : "暂无排期，按播放量优先"}</span></div>
        <div class="stat-grid">
          <div class="stat"><span>今日已发</span><b>${d.published_today ?? 0}/${d.max_per_day || "∞"}</b></div>
          <div class="stat"><span>今日剩余</span><b>${d.today_remaining == null ? "不限" : d.today_remaining}</b></div>
          <div class="stat"><span>待审</span><b>${d.counts?.pending ?? 0}</b></div>
          <div class="stat"><span>排期</span><b>${d.counts?.scheduled ?? 0}</b></div>
          <div class="stat"><span>失败 / 跳过</span><b>${d.counts?.failed ?? 0} / ${d.counts?.rejected ?? 0}</b></div>
          <div class="stat"><span>下一条</span><b>${d.next_scheduled_at ? esc(fmtHM(d.next_scheduled_at)) : "—"}</b></div>
        </div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>各源</h3><span class="card-hint">${srcs.length} 个源</span></div>
        <div class="kv">${srcs.map((x) => `<div><span>${esc(x.channel)}</span> <b>总 ${x.total || 0} · 待审 ${x.pending || 0} · 已发 ${x.published || 0} · 今日 +${x.today_new || 0}</b></div>`).join("") || "<div>暂无源</div>"}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>服务器</h3><span class="card-hint">${h.cron_active === "active" ? "cron 正常" : esc(h.cron_active || "未知")}</span></div>
        <div class="kv">
          <div><span>服务器时间</span> <b>${esc(h.server_time || "—")}</b></div>
          <div><span>下次 tick</span> <b>${esc(fmtHM((h.next || {}).tick))}</b></div>
          <div><span>每日采集</span> <b>${esc(fmtHM((h.next || {}).collect))}</b></div>
          <div><span>同步</span> <b>${esc(d.remote?.sync_at || "—")}</b></div>
        </div>
      </div>
      ${state.config.remote_view ? `<div class="card-block">
        <div class="card-head"><h3>紧急控制</h3><span class="card-hint">SSH 白名单</span></div>
        <div class="form-row">
          <button class="btn primary small" id="ctlCollect">立即采集</button>
          <button class="btn ghost small" id="ctlPause">${d.schedule_paused ? "开启排期" : "暂停排期"}</button>
          <button class="btn ghost small" id="ctlPublish">立即发下一条</button>
        </div>
        <div class="fields">
          <label class="field"><span>每日上限</span><input class="input" id="ctlMax" type="number" min="1" max="200"></label>
          <label class="field"><span>间隔分钟</span><input class="input" id="ctlGap" type="number" min="1" max="240"></label>
          <label class="field"><span>窗口开始</span><input class="input" id="ctlWinS" placeholder="08:10"></label>
          <label class="field"><span>窗口结束</span><input class="input" id="ctlWinE" placeholder="23:00"></label>
        </div>
        <div class="form-row">
          <button class="btn ghost small" id="ctlSave">保存参数</button>
          <span class="hint">发布参数修改会写入服务器 config.yaml 并自动备份</span>
        </div>
      </div>` : ""}
      <div class="tg-right-empty">从左侧选择一个帖子查看详情。</div>`;
    if (state.config.remote_view) bindOverviewControls(d);
  }

  function renderPost(p) {
    const remote = !!state.config.remote_view;
    const media = (p.media || []).map((m) => {
      const img = m.thumb_url || m.url;
      const href = m.url || p.source_url || img || "#";
      if (m.kind === "video" && m.url) return `<a class="tg-media-tile" href="${esc(m.url)}" target="_blank" rel="noopener"><video src="${esc(m.url)}" preload="metadata"></video></a>`;
      if (img) return `<a class="tg-media-tile" href="${esc(href)}" target="_blank" rel="noopener"><img src="${esc(img)}" alt="" loading="lazy"></a>`;
      return `<a class="tg-media-tile" href="${esc(href)}" target="_blank" rel="noopener"><span class="none">${esc(m.kind || "媒体")}</span></a>`;
    }).join("");
    const actions = remote ? "" : `
      <div class="tg-detail-actions">
        <button class="btn primary small" data-act="approve">通过</button>
        <button class="btn ghost small" data-act="save">保存修改</button>
        <button class="btn ghost small" data-act="publish">立即发布</button>
        <button class="btn danger small" data-act="reject">跳过</button>
        <button class="btn ghost small" data-act="reset">重置待审</button>
      </div>`;
    $("tgRight").innerHTML = `
      <div class="post-head">
        <div class="post-badges">
          <span class="badge">${esc(STATUS_LABEL[p.status] || p.status)}</span>
          <span class="badge">${esc(p.source_channel || "")}</span>
          <span class="badge">👁 ${p.views || 0}</span>
          ${p.media_kind ? `<span class="badge">${esc(p.media_kind)}</span>` : ""}
        </div>
        <h2 class="post-title">${esc(firstLine(p.caption).slice(0, 80))}</h2>
        <div class="post-meta">#${p.id} · 源消息 ${p.source_msg_id || "-"} · 抓取 ${esc(p.created_at || "-")}${p.scheduled_at ? " · 排期 " + esc(p.scheduled_at) : ""}${p.published_at ? " · 发布 " + esc(p.published_at) : ""}</div>
      </div>
      ${media ? `<div class="tg-media-grid">${media}</div>` : ""}
      ${p.last_error ? `<p class="err-text">${esc(p.last_error)}</p>` : ""}
      <div class="card-block">
        <div class="card-head"><h3>正文</h3><span class="card-hint">发布时自动追加签名/广告/网站链接</span></div>
        <div class="preview-box tg-preview-text">${esc(p.caption || "（无正文）")}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>链接与信息</h3></div>
        <div class="kv">
          <div><span>源消息</span> <b>${p.source_url ? `<a href="${esc(p.source_url)}" target="_blank" rel="noopener">${esc(p.source_url)}</a>` : "-"}</b></div>
          ${p.published_url ? `<div><span>频道帖子</span> <b><a href="${esc(p.published_url)}" target="_blank" rel="noopener">${esc(p.published_url)}</a></b></div>` : ""}
          <div><span>网站链接</span> <b>${esc((state.config.website_url || "") + "?start=" + (p.start_token || ""))}</b></div>
          <div><span>标签</span> <b>${esc(p.tags || "-")}</b></div>
        </div>
      </div>
      ${actions}`;
    if (!remote) bindPostActions(p);
  }

  function bindPostActions(p) {
    $("tgRight").querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", async () => {
      const act = b.dataset.act;
      try {
        if (act === "save") {
          await api(`/api/tg/posts/${p.id}/patch`, { method: "POST", body: JSON.stringify({ caption: p.caption || "", tags: p.tags || "" }) });
        } else if (act === "publish") {
          if (!confirm("立即发布这条帖子？")) return;
          await api(`/api/tg/posts/${p.id}/publish`, { method: "POST", body: JSON.stringify({}) });
        } else {
          await api(`/api/tg/posts/${p.id}/${act}`, { method: "POST", body: JSON.stringify({}) });
        }
        toast("操作成功");
        await refresh();
      } catch (e) { toast(e.message, true); }
    }));
  }

  function renderSourceRight() {
    const srcs = (state.dash || {}).sources || [];
    const x = srcs.find((s) => s.channel === state.selectedSource) || srcs[0];
    if (!x) { $("tgRight").innerHTML = `<div class="tg-right-empty">暂无源数据</div>`; return; }
    $("tgRight").innerHTML = `
      <div class="post-head">
        <div class="post-badges">
          <span class="badge ${x.enabled ? "ok" : "warn"}">${x.enabled ? "启用" : "停用"}</span>
          <span class="badge">${esc(x.channel || "")}</span>
        </div>
        <h2 class="post-title">${esc(x.name || x.channel || "源频道")}</h2>
        <div class="post-meta">最后扫描 ${esc(x.last_scanned_at || "—")} · last_msg_id ${x.last_msg_id || 0}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>数量统计</h3></div>
        <div class="stat-grid">
          <div class="stat"><span>总入库</span><b>${x.total || 0}</b></div>
          <div class="stat"><span>待审</span><b>${x.pending || 0}</b></div>
          <div class="stat"><span>排期</span><b>${x.scheduled || 0}</b></div>
          <div class="stat"><span>已发布</span><b>${x.published || 0}</b></div>
          <div class="stat"><span>已跳过</span><b>${x.rejected || 0}</b></div>
          <div class="stat"><span>今日新增</span><b>${x.today_new || 0}</b></div>
        </div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>播放量质量</h3></div>
        <div class="kv">
          <div><span>平均播放</span> <b>${x.avg_views || 0}</b></div>
          <div><span>最高播放</span> <b>${x.max_views || 0}</b></div>
          <div><span>最近入库</span> <b>${esc(x.last_title || "-")}</b></div>
        </div>
      </div>
      ${x.last_error ? `<div class="card-block"><div class="card-head"><h3>上次错误</h3></div><p class="err-text">${esc(x.last_error)}</p></div>` : ""}
      <div class="card-block">
        <div class="card-head"><h3>源管理</h3><span class="card-hint">SSH 白名单</span></div>
        <div class="form-row">
          <button class="btn ghost small" id="srcToggle">${x.enabled ? "停用该源" : "启用该源"}</button>
        </div>
        <div class="form-row">
          <input class="input w-260" id="srcNewChannel" placeholder="@新源频道">
          <input class="input narrow" id="srcNewName" placeholder="备注名">
          <button class="btn ghost small" id="srcAddBtn">新增源</button>
        </div>
      </div>`;
    if (state.config.remote_view) {
      const tgBtn = $("srcToggle");
      if (tgBtn) tgBtn.addEventListener("click", () => controlAct("source_toggle",
        { channel: x.channel, enabled: x.enabled ? 0 : 1 },
        x.enabled ? `停用源 ${x.channel}？` : `启用源 ${x.channel}？`));
      const addBtn = $("srcAddBtn");
      if (addBtn) addBtn.addEventListener("click", () => {
        const ch = $("srcNewChannel").value.trim();
        const name = $("srcNewName").value.trim();
        if (!ch) { toast("请填写源频道", true); return; }
        controlAct("source_add", { channel: ch, name }, `新增并加入源 ${ch}？`);
      });
    }
  }

  function renderHealthRight() {
    const d = state.dash || {};
    const h = d.health || {};
    const nx = h.next || {};
    const runs = (h.recent_runs || []).map((x) => `${x.finished_at || x.started_at || ""}  ${x.kind || ""}  ok=${x.ok}  ${String(x.detail || "").slice(0, 160)}`).join("\n") || "暂无";
    const logs = (h.cron_log_tail || []).slice(-6).join("\n") || "暂无";
    $("tgRight").innerHTML = `
      <div class="post-head">
        <div class="post-badges">
          <span class="badge ${h.cron_active === "active" ? "ok" : "bad"}">cron ${esc(h.cron_active || "未知")}</span>
          <span class="badge ${d.schedule_paused ? "warn" : "ok"}">${d.schedule_paused ? "排期已暂停" : "排期正常"}</span>
        </div>
        <h2 class="post-title">服务器健康</h2>
        <div class="post-meta">${esc(h.server_time || "—")} · 订阅 ${h.subscribers == null ? "—" : h.subscribers} · 镜像 ${esc(d.remote?.updated_at || "—")}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>计划任务</h3></div>
        <div class="kv">
          <div><span>下次 tick</span> <b>${esc(nx.tick || "—")}</b></div>
          <div><span>每日采集</span> <b>${esc(nx.collect || "—")}</b></div>
          <div><span>每日备份</span> <b>${esc(nx.backup || "—")}</b></div>
          <div><span>每日健康</span> <b>${esc(nx.health || "—")}</b></div>
          <div><span>同步时间</span> <b>${esc(d.remote?.sync_at || "—")}</b></div>
        </div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>最近任务</h3></div>
        <div class="tg-dash-log">${esc(runs)}</div>
      </div>
      <div class="card-block">
        <div class="card-head"><h3>cron.log</h3></div>
        <div class="tg-dash-log">${esc(logs)}</div>
      </div>`;
  }

  function renderRight() {
    if (state.tab === "health") return renderHealthRight();
    if (state.tab === "sources") return renderSourceRight();
    if (state.selected) {
      const p = state.posts.find((x) => x.id === state.selected);
      if (p) return renderPost(p);
      api(`/api/tg/posts/${state.selected}`).then((j) => renderPost(j.post)).catch(() => renderOverview());
      return;
    }
    renderOverview();
  }

  async function selectPost(id) {
    state.selected = id;
    renderList();
    let p = state.posts.find((x) => x.id === id);
    if (!p) {
      try { p = (await api(`/api/tg/posts/${id}`)).post; } catch (e) { toast(e.message, true); return; }
    }
    renderPost(p);
  }

  async function loadList() {
    if (state.tab === "pending") {
      const q = encodeURIComponent(($("tgSearch").value || "").trim());
      const j = await api(`/api/tg/posts?status=pending&q=${q}&limit=200`);
      state.posts = j.posts || [];
    } else if (state.tab === "today") {
      state.posts = (state.dash?.today_published || []).slice();
    } else if (state.tab === "timeline") {
      const d = state.dash || {};
      state.posts = (d.scheduled && d.scheduled.length ? d.scheduled : (d.next_queue || [])).slice();
    }
    renderList();
  }

  async function refresh() {
    try {
      const [st, d] = await Promise.all([api("/api/tg/state"), api("/api/tg/dashboard")]);
      state.config = st.config || {};
      state.dash = d;
      state.counts = d.counts || st.counts || {};
      const srv = parseServerTime(d.server_time);
      if (srv) state.serverOffset = srv - Date.now();
      renderStrip();
      renderTabs();
      await loadList();
      renderRight();
    } catch (e) {
      $("tgHint").textContent = "刷新失败：" + e.message;
    }
  }

  function bind() {
    document.querySelectorAll("#tabs .seg").forEach((b) => b.addEventListener("click", async () => {
      state.tab = b.dataset.tab;
      state.selected = null;
      state.selectedSource = null;
      renderTabs();
      await loadList();
      renderRight();
    }));
    let t;
    $("tgSearch").addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(() => { loadList().then(renderRight).catch(() => {}); }, 200);
    });
    $("btnRefresh").addEventListener("click", () => refresh());
    const layout = document.querySelector(".tg-layout");
    const rz = $("resizer");
    if (layout && rz) {
      let dragging = false;
      rz.addEventListener("mousedown", (e) => { dragging = true; rz.classList.add("drag"); e.preventDefault(); });
      window.addEventListener("mousemove", (e) => {
        if (!dragging) return;
        const w = Math.max(320, Math.min(620, e.clientX));
        layout.style.setProperty("--side-w", w + "px");
        localStorage.setItem("qqfeed.tgSideW", String(w));
      });
      window.addEventListener("mouseup", () => { dragging = false; rz.classList.remove("drag"); });
      rz.addEventListener("dblclick", () => {
        layout.style.removeProperty("--side-w");
        localStorage.removeItem("qqfeed.tgSideW");
      });
    }
    const saved = parseInt(localStorage.getItem("qqfeed.tgSideW") || "0", 10);
    if (saved && layout) layout.style.setProperty("--side-w", saved + "px");
  }

  bind();
  refresh();
  setInterval(() => {
    const d = state.dash;
    const el = $("stripNext");
    if (d && el && !d.schedule_paused && d.next_scheduled_at) {
      el.textContent = `下一条 ${fmtHM(d.next_scheduled_at)} · ${countdownText(d.next_scheduled_at)}`;
    }
  }, 1000);
  state.refreshTimer = setInterval(() => refresh(), 15000);
})();
