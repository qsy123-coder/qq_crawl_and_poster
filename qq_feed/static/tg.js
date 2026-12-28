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

  async function refresh() {
    try {
      const j = await api("/api/tg/state");
      renderState(j);
      await loadList();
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
  state.timer = setInterval(() => {
    if (state.task && state.task.running) refresh();
  }, 4000);
})();
