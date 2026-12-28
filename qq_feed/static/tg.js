/* TG 搬运审核台：纯 API + 既有样式类，不写内联样式。 */
(() => {
  const state = {
    status: "pending",
    selected: null,
    post: null,
    counts: {},
    task: {},
    timer: null,
    remoteTimer: null,
    dashboard: null,
    serverOffset: 0,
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

  function hint(msg) {
    $("tgHint").textContent = msg;
  }

  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {}));
    const j = await r.json().catch(() => ({ ok: false, error: "bad json" }));
    if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
    return j;
  }

  function fmtCounts(c) {
    for (const k of ["pending", "approved", "scheduled", "published", "failed", "rejected", "all"]) {
      const el = $("c-" + k);
      if (el) el.textContent = c[k] ?? 0;
    }
  }

  function renderState(j) {
    state.counts = j.counts || {};
    state.task = j.task || {};
    fmtCounts(state.counts);
    const st = j.stats || {};
    $("tgStats").innerHTML = `
      <div class="stat"><span>待审</span><b>${j.counts.pending ?? 0}</b></div>
      <div class="stat"><span>已发布</span><b>${j.counts.published ?? 0}</b></div>
      <div class="stat"><span>到期排期</span><b>${j.due_count ?? 0}</b></div>
      <div class="stat"><span>点击 / 注册</span><b>${st.clicks ?? 0} / ${st.registers ?? 0}</b></div>`;
    const c = j.config || {};
    const rows = [
      ["目标频道", c.channel_username ? "@" + c.channel_username : (c.channel_id_set ? "已配置 ID" : "未配置")],
      ["Bot Token", c.bot_token_set ? "已配置" : "未配置"],
      ["采集 API", c.api_configured ? "已配置" : "未配置"],
      ["网站", c.website_url || "未配置"],
      ["转化率", (st.click_to_register_pct ?? 0) + "%"],
    ];
    $("tgCfg").innerHTML = rows.map(([k, v]) =>
      `<div><span>${esc(k)}</span> <b>${esc(v)}</b></div>`).join("");
    $("tgCfgHint").textContent = `${(j.sources || []).length} 个来源`;
    if (c.remote_view) {
      $("tgHint").textContent = c.remote_error
        ? `服务器托管中（同步失败：${c.remote_error}）`
        : `服务器托管中 · 只读镜像 ${c.remote_updated_at || ""}`;
      if (!state.remoteTimer) state.remoteTimer = setInterval(() => refresh(), 15000);
    }
    const running = state.task.running;
    $("tgTaskHint").textContent = running
      ? `采集运行中（${state.task.started_at || ""}）`
      : (state.task.error ? "上次任务失败：" + state.task.error : "采集任务空闲");
    $("btnCollect").disabled = !!running;
    $("btnCollect").textContent = running ? "采集中…" : "采集最新";

    const src = $("srcList");
    src.innerHTML = (j.sources || []).map((s) => `
      <div class="row-item">
        <div class="row-main">
          <b>${esc(s.channel)}</b> <span class="muted">${esc(s.name || "")}</span>
          <div class="muted">上次 ${esc(s.last_scanned_at || "-")} · last_msg_id=${s.last_msg_id || 0}${s.last_error ? " · " + esc(s.last_error) : ""}</div>
        </div>
        <button class="btn ghost small" data-del-src="${esc(s.channel)}">删除</button>
      </div>`).join("");
    src.querySelectorAll("[data-del-src]").forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("删除来源 " + b.dataset.delSrc + "？已入库帖子不受影响")) return;
      try { await api("/api/tg/sources/delete", { method: "POST", body: JSON.stringify({ channel: b.dataset.delSrc }) }); toast("已删除来源"); await refresh(); }
      catch (e) { toast(e.message, true); }
    }));
  }

  function renderList(posts) {
    const list = $("tgList");
    $("tgEmpty").classList.toggle("hidden", posts.length > 0);
    list.innerHTML = posts.map((p) => {
      const thumb = p.thumb_url
        ? `<div class="thumb"><img src="${esc(p.thumb_url)}" alt="" loading="lazy"></div>`
        : `<div class="thumb"><span class="none">无图</span></div>`;
      const cap = (p.caption || "（无正文）").slice(0, 80);
      const active = state.selected === p.id ? " active" : "";
      return `<div class="card${active}" data-id="${p.id}">
        ${thumb}
        <div class="card-body">
          <div class="t">${esc(cap)}</div>
          <div class="m"><span>#${p.id}</span><span>${esc(p.source_channel)}</span><span>${p.media_count} 媒体</span><span>👁 ${p.views || 0}</span></div>
          <div class="m"><span class="badge">${esc(STATUS_LABEL[p.status] || p.status)}</span><span>${esc(p.created_at || "")}</span></div>
        </div>
        <div class="card-actions"></div>
      </div>`;
    }).join("");
    list.querySelectorAll(".card").forEach((el) => el.addEventListener("click", () => selectPost(+el.dataset.id)));
  }

  function previewText(caption) {
    const c = $("tgCfg");
    const text = (caption || "").trim();
    return text + "\n\n（发布时自动追加固定签名 / 广告文案 / 带 start 参数的网站链接）";
  }

  function renderDetail(p) {
    state.post = p;
    $("tgDetail").classList.remove("hidden");
    $("detailHint").textContent = `#${p.id} · ${STATUS_LABEL[p.status] || p.status}`;
    $("dStatus").textContent = STATUS_LABEL[p.status] || p.status;
    $("dSource").textContent = p.source_channel || "-";
    $("dTitle").textContent = (p.caption || "（无正文）").split("\n")[0].slice(0, 60) || "（无正文）";
    $("dMeta").textContent = `创建 ${p.created_at || "-"} · ${p.media_count} 媒体` +
      (p.published_at ? ` · 发布 ${p.published_at}` : "") +
      (p.scheduled_at ? ` · 排期 ${p.scheduled_at}` : "");
    $("dMedia").innerHTML = (p.media || []).map((m) => {
      const src = m.kind === "video" ? m.url : (m.thumb_url || m.url);
      if (m.kind === "video" && m.url) return `<a class="tg-media-tile" href="${esc(m.url)}" target="_blank" rel="noopener"><video src="${esc(m.url)}" preload="metadata"></video></a>`;
      const img = m.thumb_url || m.url;
      const href = m.url || p.source_url || img || "#";
      if (img) return `<a class="tg-media-tile" href="${esc(href)}" target="_blank" rel="noopener"><img src="${esc(img)}" alt="" loading="lazy"></a>`;
      return `<a class="tg-media-tile" href="${esc(href)}" target="_blank" rel="noopener"><span class="none">视频</span></a>`;
    }).join("");
    $("dCaption").value = p.caption || "";
    $("dTags").value = p.tags || "";
    $("dSchedule").value = (p.scheduled_at || "").replace(" ", "T").slice(0, 16);
    $("dPreview").textContent = previewText(p.caption);
    const err = $("dError");
    err.textContent = p.last_error || "";
    err.classList.toggle("hidden", !p.last_error);
    const disabled = p.status === "published" || p.status === "publishing";
    ["btnApprove", "btnSave", "btnSchedule", "btnPublish", "btnReject", "btnReset"].forEach((id) => {
      $(id).disabled = false;
    });
    if (p.status !== "rejected") $("btnReject").disabled = false;
  }

  async function selectPost(id) {
    state.selected = id;
    document.querySelectorAll("#tgList .card").forEach((el) => el.classList.toggle("active", +el.dataset.id === id));
    try {
      const j = await api(`/api/tg/posts/${id}`);
      renderDetail(j.post);
    } catch (e) { toast(e.message, true); }
  }

  async function loadList() {
    const q = encodeURIComponent($("tgSearch").value.trim());
    const j = await api(`/api/tg/posts?status=${encodeURIComponent(state.status)}&q=${q}&limit=200`);
    fmtCounts(j.counts);
    renderList(j.posts || []);
    if (state.selected && !(j.posts || []).some((p) => p.id === state.selected)) {
      state.selected = null;
      state.post = null;
      $("tgDetail").classList.add("hidden");
      $("detailHint").textContent = "点左侧卡片查看";
    }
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
    let sec = Math.floor((t - serverNow()) / 1000);
    if (sec <= 0) return "即将发布";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return `还有 ${h ? h + "h " : ""}${m}m ${String(s).padStart(2, "0")}s`;
  }
  function thumbBox(p) {
    if (p.thumb_url) return `<div class="tg-dash-thumb"><img src="${esc(p.thumb_url)}" alt="" loading="lazy"></div>`;
    return `<div class="tg-dash-thumb"><span class="none">${esc(p.media_kind || "无图")}</span></div>`;
  }
  function renderDash(d) {
    state.dashboard = d;
    const srv = parseServerTime(d.server_time);
    if (srv) state.serverOffset = srv - Date.now();
    const h = d.health || {}, r = d.remote || {};
    $("dashMeta").textContent = `今日 ${d.today || ""} · 镜像更新 ${r.updated_at || "-"}${r.error ? " · " + r.error : ""}`;
    $("dashChannel").textContent = `频道 ${d.channel ? "@" + d.channel : (state.channel || "")}`;
    $("dashSubs").textContent = `订阅 ${h.subscribers == null ? "—" : h.subscribers}`;
    $("dashServerTime").textContent = `服务器 ${String(d.server_time || "").slice(5, 16) || "—"}`;
    const cronEl = $("dashCron");
    if (!h.cron_active) { cronEl.className = "badge warn"; cronEl.textContent = "cron 未知"; }
    else if (h.cron_active === "active" && h.cron_file !== false) { cronEl.className = "badge ok"; cronEl.textContent = "cron 正常"; }
    else { cronEl.className = "badge bad"; cronEl.textContent = "cron 异常"; }
    const pEl = $("dashPaused");
    pEl.className = "badge " + (d.schedule_paused ? "warn" : "ok");
    pEl.textContent = d.schedule_paused ? "排期已暂停" : "排期正常";
    const syncEl = $("dashSync");
    syncEl.className = "badge " + (r.ok ? "ok" : "bad");
    syncEl.textContent = `同步 ${r.sync_at ? String(r.sync_at).slice(11, 19) : "—"}`;
    const next = d.next_scheduled_at || "";
    const remaining = d.today_remaining == null ? "不限" : d.today_remaining;
    $("dashStats").innerHTML = `
      <div class="stat"><span>今日已发</span><b>${d.published_today ?? 0}/${d.max_per_day || "∞"}</b></div>
      <div class="stat"><span>今日剩余</span><b>${remaining}</b></div>
      <div class="stat"><span>待审</span><b>${d.counts.pending ?? 0}</b></div>
      <div class="stat"><span>排期</span><b>${d.counts.scheduled ?? 0}</b></div>
      <div class="stat"><span>失败 / 跳过</span><b>${d.counts.failed ?? 0} / ${d.counts.rejected ?? 0}</b></div>
      <div class="stat"><span>下一条</span><b id="dashNextTime">${next ? esc(String(next).slice(11, 16)) : "—"}</b></div>
      <div class="stat"><span>倒计时</span><b id="dashNextCount">—</b></div>
      <div class="stat"><span>发布间隔</span><b>${d.gap_minutes ?? "—"} 分钟</b></div>`;
    const rows = d.today_published || [];
    $("dashTodayBody").innerHTML = rows.map((p) => `<tr>
      <td>${esc(String(p.published_at || "").slice(11, 16))}</td>
      <td>${esc(p.source_channel || "")}</td>
      <td>${thumbBox(p)}</td>
      <td><div>${esc(p.title || "")}</div><div class="muted">#${p.id} · ${esc(p.media_kind || "")} · ${p.media_count || 0} 媒体</div></td>
      <td>👁 ${p.views || 0}</td>
      <td>${p.published_url ? `<a class="btn ghost small" href="${esc(p.published_url)}" target="_blank" rel="noopener">查看</a>` : "-"}</td>
    </tr>`).join("");
    $("dashTodayEmpty").classList.toggle("hidden", rows.length > 0);
    $("dashTodayHint").textContent = `${rows.length} 条`;
    const sched = d.scheduled || [];
    const queue = sched.length ? sched : (d.next_queue || []);
    $("dashTimelineHint").textContent = sched.length ? (sched.length + " 条已排期") : ("无排期 · 待审优先 " + queue.length + " 条");
    $("dashTimeline").innerHTML = queue.length ? queue.map((p) => {
      const when = p.scheduled_at ? String(p.scheduled_at).slice(5, 16) : "待排期";
      return `<div class="tg-dash-item">${thumbBox(p)}
        <div class="tg-dash-item-main">
          <div class="tg-dash-item-title">${esc(p.title || "")}</div>
          <div class="muted">${esc(when)} · ${esc(p.source_channel || "")} · #${p.id} · 👁 ${p.views || 0}</div>
        </div>
        <span class="badge">${esc(p.media_kind || "")}</span></div>`;
    }).join("") : `<div class="hint">暂无排期或待审内容</div>`;
    const srcs = d.sources || [];
    $("dashSourcesHint").textContent = `${srcs.length} 个源`;
    $("dashSourcesBody").innerHTML = srcs.map((x) => `<tr>
      <td><b>${esc(x.channel || "")}</b><div class="muted">${esc(x.name || "")}</div></td>
      <td><span class="badge ${x.enabled ? "ok" : "warn"}">${x.enabled ? "启用" : "停用"}</span></td>
      <td>${x.total || 0}</td><td>${x.pending || 0}</td><td>${x.scheduled || 0}</td>
      <td>${x.published || 0}</td><td>${x.rejected || 0}</td><td>${x.today_new || 0}</td>
      <td>${x.avg_views || 0} / ${x.max_views || 0}</td>
      <td>${esc(String(x.last_scanned_at || "-").slice(5, 16))}<div class="muted">msg ${x.last_msg_id || 0}</div></td>
      <td><div>${esc(x.last_title || "-")}</div>${x.last_error ? `<div class="err-text">${esc(x.last_error)}</div>` : ""}</td>
    </tr>`).join("") || `<tr><td colspan="11" class="muted">暂无源数据</td></tr>`;
    const nx = h.next || {};
    const runs = (h.recent_runs || []).slice(0, 5).map((x) =>
      `${x.finished_at || x.started_at || ""} ${x.kind || ""} ok=${x.ok} ${String(x.detail || "").slice(0, 140)}`).join("\n");
    const logs = (h.cron_log_tail || []).slice(-6).join("\n");
    $("dashHealthHint").textContent = h.server_time ? ("服务器 " + h.server_time) : "";
    $("dashHealth").innerHTML = `
      <div class="tg-dash-health-grid">
        <div class="tg-dash-kv">服务器时间 <b>${esc(h.server_time || "—")}</b></div>
        <div class="tg-dash-kv">频道订阅 <b>${h.subscribers == null ? "—" : h.subscribers}</b></div>
        <div class="tg-dash-kv">排期状态 <b>${d.schedule_paused ? "已暂停" : "正常"}</b></div>
        <div class="tg-dash-kv">cron <b>${esc(h.cron_active || "未知")}${h.cron_file === false ? "（缺 crontab）" : ""}</b></div>
        <div class="tg-dash-kv">下次 tick <b>${esc(String(nx.tick || "—").slice(11, 16))}</b></div>
        <div class="tg-dash-kv">明日采集 <b>${esc(String(nx.collect || "—").slice(11, 16))}</b></div>
        <div class="tg-dash-kv">明日备份 <b>${esc(String(nx.backup || "—").slice(11, 16))}</b></div>
        <div class="tg-dash-kv">明日健康检查 <b>${esc(String(nx.health || "—").slice(11, 16))}</b></div>
      </div>
      <div class="hint">最近任务</div>
      <div class="tg-dash-log">${esc(runs || "暂无")}</div>
      <div class="hint">cron.log 尾部</div>
      <div class="tg-dash-log">${esc(logs || "暂无")}</div>`;
    updateCountdowns();
  }
  function updateCountdowns() {
    const d = state.dashboard;
    if (!d) return;
    const el = $("dashNextCount");
    if (!el) return;
    if (d.next_scheduled_at) el.textContent = countdownText(d.next_scheduled_at);
    else if (d.schedule_paused) el.textContent = "已暂停";
    else if (d.max_per_day && d.published_today >= d.max_per_day) el.textContent = "今日已达上限";
    else el.textContent = "等待排期";
  }
  async function loadDashboard() {
    try {
      const d = await api("/api/tg/dashboard");
      renderDash(d);
    } catch (e) {
      $("dashMeta").textContent = "看板加载失败：" + e.message;
    }
  }

  async function refresh() {
    try {
      const j = await api("/api/tg/state");
      state.channel = (j.config || {}).channel_username || "";
      renderState(j);
      await loadList();
      await loadDashboard();
      if (state.selected) {
        try { const d = await api(`/api/tg/posts/${state.selected}`); renderDetail(d.post); } catch (_) {}
      }
    } catch (e) { hint("刷新失败：" + e.message); }
  }

  async function act(action, body) {
    if (!state.selected) return;
    try {
      const j = await api(`/api/tg/posts/${state.selected}/${action}`, { method: "POST", body: JSON.stringify(body || {}) });
      if (j.post) { renderDetail(j.post); state.post = j.post; }
      toast("操作成功");
      await refresh();
    } catch (e) { toast(e.message, true); }
  }

  function bind() {
    document.querySelectorAll("#tabs .tab").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll("#tabs .tab").forEach((x) => x.classList.toggle("active", x === b));
      state.status = b.dataset.status;
      state.selected = null;
      $("tgDetail").classList.add("hidden");
      loadList().catch((e) => toast(e.message, true));
    }));
    let searchT;
    $("tgSearch").addEventListener("input", () => { clearTimeout(searchT); searchT = setTimeout(() => loadList().catch(() => {}), 250); });
    $("btnRefresh").addEventListener("click", () => refresh());
    $("btnCollect").addEventListener("click", async () => {
      try {
        await api("/api/tg/collect", { method: "POST", body: JSON.stringify({ dry_run: false }) });
        toast("已开始采集");
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("btnBackfill").addEventListener("click", async () => {
      if (!confirm("往前回填最近 50 条（只收图片，已入库的自动跳过）？")) return;
      try {
        await api("/api/tg/collect", { method: "POST", body: JSON.stringify({ backfill: 50, photos_only: true }) });
        toast("已开始回填历史图片");
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("btnBulkApprove").addEventListener("click", async () => {
      if (!confirm("把所有待审帖标记为已通过？")) return;
      try {
        const j = await api("/api/tg/bulk", { method: "POST", body: JSON.stringify({ action: "approve", limit: 200 }) });
        toast(`已通过 ${j.approved} 条`);
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("btnBulkSchedule").addEventListener("click", async () => {
      if (!confirm("把待审/已通过帖按 5 分钟间隔批量排期？")) return;
      try {
        const j = await api("/api/tg/bulk", { method: "POST", body: JSON.stringify({ action: "schedule", limit: 200 }) });
        toast(`已排期 ${j.scheduled || 0} 条`);
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("btnPublishDue").addEventListener("click", async () => {
      if (!confirm("立即发布所有到期排期帖子？")) return;
      try {
        const j = await api("/api/tg/publish_due", { method: "POST", body: JSON.stringify({}) });
        toast(`到期发布 ${j.count} 条`);
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("btnAddSource").addEventListener("click", async () => {
      const channel = $("srcChannel").value.trim();
      if (!channel) { toast("请填写源频道", true); return; }
      try {
        await api("/api/tg/sources", { method: "POST", body: JSON.stringify({ channel, name: $("srcName").value.trim() }) });
        $("srcChannel").value = ""; $("srcName").value = "";
        toast("已添加来源");
        await refresh();
      } catch (e) { toast(e.message, true); }
    });
    $("dCaption").addEventListener("input", () => { $("dPreview").textContent = previewText($("dCaption").value); });
    $("btnApprove").addEventListener("click", () => act("approve"));
    $("btnReject").addEventListener("click", () => act("reject"));
    $("btnReset").addEventListener("click", () => act("reset"));
    $("btnSave").addEventListener("click", () => act("patch", { caption: $("dCaption").value, tags: $("dTags").value }));
    $("btnSchedule").addEventListener("click", () => {
      const v = $("dSchedule").value;
      if (!v) { toast("请选择排期时间", true); return; }
      act("schedule", { scheduled_at: v.replace("T", " ") });
    });
    $("btnPublish").addEventListener("click", () => {
      if (!confirm("立即发布这条帖子到目标频道？")) return;
      act("publish", {});
    });
  }

  bind();
  refresh();
  setInterval(updateCountdowns, 1000);
  state.timer = setInterval(() => {
    if (state.task && state.task.running) refresh();
  }, 4000);
})();
