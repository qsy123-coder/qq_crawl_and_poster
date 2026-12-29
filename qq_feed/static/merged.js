(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  let state = { status: "pending", targets: [], config: {}, schedUin: "" };
  let current = null;

  const UI_KEY = "qqfeed.merged.ui";
  function saveUI() {
    try {
      localStorage.setItem(UI_KEY, JSON.stringify({
        status: state.status,
        uin: ($("#switchUin") && $("#switchUin").value) || "",
        schedUin: state.schedUin || "",
        groupFilter: (typeof groupFilter !== "undefined" ? groupFilter : ""),
      }));
    } catch (e) { /* 忽略 */ }
  }
  function loadUI() {
    try { return JSON.parse(localStorage.getItem(UI_KEY) || "{}"); } catch (e) { return {}; }
  }
  /* 右侧提醒抽屉：顶部「提醒」按钮打开，关闭按钮/遮罩/Esc 关闭 */
  function initSideDrawer() {
    const d = $("#merged-side-drawer");
    const btn = $("#merged-btn-notices");
    if (!d) return;
    const open = () => d.classList.remove("hidden");
    const close = () => d.classList.add("hidden");
    if (btn) btn.onclick = open;
    const cl = $("#merged-side-drawer-close");
    if (cl) cl.onclick = close;
    d.addEventListener("click", (e) => { if (e.target === d) close(); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !d.classList.contains("hidden")) close();
    });
  }

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 2200);
  }

  function showBusy(text, sub) {
    $("#busyText").textContent = text;
    $("#busySub").textContent = sub || "";
    const b = $("#busy");
    b.className = "m-busy open";
    b.querySelector(".m-spinner").textContent = "";
  }

  function finishBusy(ok, text, sub) {
    const b = $("#busy");
    b.classList.add(ok ? "done" : "err");
    $("#busyText").textContent = text;
    $("#busySub").textContent = sub || "";
    return new Promise(r => setTimeout(() => {
      b.className = "m-busy";
      r();
    }, ok ? 750 : 1500));
  }

  // 投递：遮罩动画 + 按钮内联转圈，避免点了没反应
  async function sendRecord(id, btn, body = {}) {
    body = { ...body, send_uin: $("#switchUin").value };
    const old = btn ? btn.innerHTML : "";
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="m-mini-spin"></span>投递中…';
    }
    showBusy("正在投递…", "已准备好的记录约 10 秒；未准备会先切署名号上传");
    try {
      const res = await api(`/api/merged/records/${id}/send`, { method: "POST", body });
      await finishBusy(true, "投递成功", res.msg_id ? "消息 ID " + res.msg_id : "");
      toast(res.msg_id ? "已投递 " + res.msg_id : "已投递");
      return res;
    } catch (e) {
      await finishBusy(false, "投递失败", e.message);
      toast(e.message);
      throw e;
    } finally {
      if (btn) { btn.disabled = false; btn.innerHTML = old; }
    }
  }

  async function api(path, opts = {}) {
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    return j;
  }

  function groupAvatarUrl(gid) {
    const s = String(gid == null ? "" : gid).trim();
    if (!/^\d{5,16}$/.test(s)) return "";
    return `https://p.qlogo.cn/gh/${s}/${s}/100`;
  }
  function groupAvatarHtml(gid, cls = "") {
    const u = groupAvatarUrl(gid);
    if (!u) return "";
    return `<img class="g-ava${cls ? " " + cls : ""}" src="${escapeAttr(u)}" alt="" loading="lazy" onerror="this.classList.add('hidden')">`;
  }
  function fmtGroupCount(n) {
    n = +n || 0;
    return n > 0 ? `${n} 人` : "人数未知";
  }
  function groupInfoFromState(gid) {
    gid = String(gid == null ? "" : gid);
    if (!gid) return null;
    if (typeof acctList !== "undefined" && Array.isArray(acctList)) {
      for (const a of acctList) {
        for (const g of (a.groups || [])) {
          if (String(g.id) === gid) return g;
        }
      }
    }
    return null;
  }
  function targetInfosForRecord(r) {
    const acc = (typeof acctList !== "undefined" ? acctList : []).find(a => a.uin === $("#switchUin").value);
    const accGroups = (acc && acc.groups) || [];
    const gids = new Set(accGroups.map(g => String(g.id)));
    const disabled = new Set(accGroups.filter(g => g.enabled === false).map(g => String(g.id)));
    const base = (state.targets || [])
      .filter(t => !(t.target_type === "group" && disabled.has(String(t.target_id))));
    const seen = new Set(base.map(t => `${t.target_type}:${t.target_id}`));
    const extra = accGroups
      .filter(g => g.enabled !== false && !seen.has(`group:${g.id}`))
      .map(g => ({ target_type: "group", target_id: String(g.id), name: g.name || g.id,
                   member_count: g.member_count || 0 }))
      .sort((x, y) => (y.member_count || 0) - (x.member_count || 0));
    return { list: [...base, ...extra], accGroups, gids, disabled };
  }
  function targetInfoHtml(t) {
    if (!t) return "";
    if ((t.target_type || "self") === "self") {
      return `<span class="g-info-chip"><b>${escapeHtml(t.name || "我自己")}</b><span class="gid">（我）</span></span>`;
    }
    const gid = String(t.target_id || "");
    const gi = (t.member_count ? null : groupInfoFromState(gid)) || {};
    const cnt = t.member_count || gi.member_count || 0;
    return `<span class="g-info-chip">${groupAvatarHtml(gid)}<b>${escapeHtml(t.name || gi.name || gid)}</b>` +
      `<span class="gid">${escapeHtml(gid)}</span><span class="gcnt">${fmtGroupCount(cnt)}</span></span>`;
  }
  function updateSourceInfo() {
    const sel = $("#source"), box = $("#sourceInfo");
    if (!sel || !box) return;
    let gid = "";
    const v = sel.value || "";
    if (v === "relay") gid = String((state.config || {}).relay_group || "");
    else if (v === "group") gid = String((state.config || {}).source_group || "");
    else if (v.startsWith("gid:")) gid = v.slice(4);
    const g = gid ? ((state.fetchGroupMap || {})[gid] || {}) : null;
    if (!g) { box.classList.add("hidden"); box.innerHTML = ""; return; }
    box.classList.remove("hidden");
    box.innerHTML = `${groupAvatarHtml(gid)}<b>${escapeHtml(g.name || gid)}</b>` +
      `<span class="gid">${escapeHtml(gid)}</span><span class="gcnt">${fmtGroupCount(g.member_count)}</span>`;
  }

  function schedItemHtml(x, showGroup) {
    if (!x) return "";
    const img = x.thumb ? `<img src="${escapeAttr(x.thumb)}" alt="">` : `<div class="ph"></div>`;
    const name = x.sender || ("#" + x.id);
    const title = (x.title && x.title !== name) ? " · " + escapeHtml(x.title) : "";
    const l1 = `${escapeHtml(name)}${title}`;
    const gid = x.group_id || "";
    const gPart = (showGroup !== false && x.group)
      ? ` → ${gid ? groupAvatarHtml(gid, "inline") : ""}<span class="sched-group-name">${escapeHtml(x.group)}</span>` +
        (gid ? `<span class="gcnt">（${fmtGroupCount(x.group_member_count)}）</span>` : "")
      : "";
    const l2 = `#${x.id} · ${x.images || 0} 图${gPart}` +
      (x.sent_at ? ` · ${escapeHtml(x.sent_at)}` : "");
    return `${img}<div class="t"><div class="l1" title="${escapeAttr(l1)}">${l1}</div><div class="l2">${l2}</div></div>`;
  }

  function renderSchedule(s) {
    if (!s) return;
    const line = $("#schedLine");
    if (line) line.innerHTML = `<span class="qc-dot ${s.enabled ? "on" : ""}"></span>${s.enabled ? "开启" : "暂停"} · ${escapeHtml(accountLabel(s.uin))}${s.self ? " · 测试模式" : ""}`;
    const nx = $("#schedNext");
    if (nx) nx.textContent = s.enabled ? (s.next_text || "—") : "已暂停";
    const nh = $("#schedNextHint");
    if (nh) nh.textContent = s.enabled ? "下一轮" : "";
    const tg = $("#schedTarget");
    if (tg) {
      if (s.self) tg.textContent = "自己（测试）";
      else if (s.group) tg.innerHTML = `${groupAvatarHtml(s.group.id)}<b>${escapeHtml(s.group.name || s.group.id)}</b>` +
        `<span class="gid">${escapeHtml(s.group.id)}</span><span class="gcnt">${fmtGroupCount(s.group.member_count)}</span>`;
      else tg.textContent = "无可用群";
    }
    const td = $("#schedToday");
    if (td) td.textContent = `${s.today}/${s.max_per_day}`;

    const qh = $("#schedQueueH");
    if (qh) qh.textContent = `下一条要发的内容 · 队列 ${s.queue || 0}`;
    const nc = $("#schedNextCard");
    if (nc) nc.innerHTML = s.next_record ? schedItemHtml(s.next_record, false)
      : `<div class="ph"></div><div class="t"><div class="l1 qc-mute">队列为空</div></div>`;

    const setv = (id, v) => { const el = $(id); if (el && document.activeElement !== el) el.value = v; };
    setv("#schedGap", s.gap_minutes);
    setv("#schedJitter", s.jitter_minutes);
    setv("#schedMax", s.max_per_day);
    if (s.window && s.window.length === 2) {
      setv("#schedWinStart", s.window[0]);
      setv("#schedWinEnd", s.window[1]);
    }
    const btn = $("#btnSchedToggle");
    if (btn) { btn.textContent = s.enabled ? "暂停排期" : "开启排期"; btn.dataset.on = s.enabled ? "1" : "0"; }
    const sb = $("#btnSchedSelf");
    if (sb) { sb.textContent = s.self ? "关闭测试（改发群）" : "测试发给自己"; sb.dataset.on = s.self ? "1" : "0"; }

    const box = $("#schedGroups");
    if (box && s.groups) {
      box.innerHTML = s.groups.map((g, i) => {
        const on = i === s.current_index;
        return `<div class="g ${on ? "cur" : ""}" data-idx="${i}" title="${escapeAttr(g.name || g.id)}">
          <span class="idx">${i + 1}</span>
          ${groupAvatarHtml(g.id)}
          <span class="nm">${escapeHtml(g.name || g.id)}</span>
          <span class="cnt">${fmtGroupCount(g.member_count)} · 已收 ${g.delivered_records || 0} 条</span>
          <span class="tag ${on ? "" : "wait"}">${on ? "本轮" : "待轮"}</span>
        </div>`;
      }).join("");
      const curEl = box.querySelector(".g.cur");
      if (curEl && curEl.scrollIntoView) curEl.scrollIntoView({ block: "nearest" });
      box.querySelectorAll(".g").forEach(el => {
        el.onclick = async () => {
          const idx = +el.dataset.idx;
          if (idx === s.current_index) return;
          try {
            const j = await api("/api/merged/schedule/cursor", { method: "POST", body: { delta: idx - s.current_index, uin: s.uin } });
            renderSchedule(j.schedule); toast("游标已切换");
          } catch (e) { toast(e.message); }
        };
      });
    }

    const rc = $("#schedRecent");
    if (rc) {
      const rows = s.recent || [];
      rc.innerHTML = rows.length
        ? rows.map(x => `<div class="r">${schedItemHtml(x)}</div>`).join("")
        : `<div class="hint">还没有排期记录</div>`;
    }
    renderMergedOverdue(s);
  }

  function renderMergedOverdue(s) {
    const box = $("#mergedOverdueAlert");
    if (!box) return;
    const nb = $("#merged-notice-count");
    const nbtn = $("#merged-btn-notices");
    const noN = $("#mergedNoNotice");
    if (!s || !s.overdue) {
      box.classList.add("hidden");
      box.innerHTML = "";
      if (nb) nb.textContent = "0";
      if (nbtn) nbtn.classList.remove("has-alert");
      if (noN) noN.classList.remove("hidden");
      return;
    }
    if (nb) nb.textContent = "1";
    if (nbtn) nbtn.classList.add("has-alert");
    if (noN) noN.classList.add("hidden");
    const sec = Math.max(0, +s.overdue_seconds || 0);
    const dur = sec < 60 ? "<1 分钟" : `${Math.round(sec / 60)} 分钟`;
    const rec = s.next_record
      ? `#${s.next_record.id} ${s.next_record.sender || ""}${s.next_record.title && s.next_record.title !== s.next_record.sender ? " · " + s.next_record.title : ""}`
      : "队列为空";
    const grp = s.group ? `${s.group.name || s.group.id}（${s.group.id}）` : "无可用群";
    const reason = s.last_error
      || (s.overdue_kind === "missed"
        ? `已过计划时间 ${s.next_text || ""} 仍未投递`
        : "排期未执行");
    const needQr = /扫码|快速登录|登录列表|启动失败|未登录/.test(reason);
    box.classList.remove("hidden");
    box.innerHTML =
      `<div class="od-head">⏰ 合并记录排期超时未发：已超时 ${dur}（今日 ${s.today || 0}/${s.max_per_day || 0} 条）</div>` +
      `<div class="od-list"><div class="od-item">` +
      `<b>下一条 ${escapeHtml(rec)}</b>` +
      `<span>目标 ${escapeHtml(grp)}</span>` +
      `<span>下一轮 ${escapeHtml(s.next_text || "—")}</span>` +
      `<span class="od-err" title="${escapeAttr(reason)}">${escapeHtml(reason)}</span>` +
      (needQr ? `<button type="button" class="btn primary small" data-qr-login="${escapeAttr(s.uin || "")}">扫码登录 ${escapeHtml(accountLabel(s.uin) || s.uin || "便携 QQ")}</button>` : "") +
      `</div></div>`;
    const qb = box.querySelector("[data-qr-login]");
    if (qb) qb.onclick = (e) => { e.stopPropagation(); openQrLogin(qb.dataset.qrLogin || s.uin || ""); };
  }

  async function loadFetchSources() {
    try {
      const uin = $("#switchUin") ? $("#switchUin").value : "";
      const j = await api("/api/merged/fetch/sources" + (uin ? `?uin=${encodeURIComponent(uin)}` : ""));
      const sel = $("#source");
      const prev = sel.value;
      const fmap = {};
      fmap[String(j.relay_group || "")] = { id: String(j.relay_group || ""),
        name: j.relay_group_name || "消息中转群", member_count: j.relay_group_member_count || 0 };
      fmap[String(j.source_group || "")] = { id: String(j.source_group || ""),
        name: j.source_group_name || "源群", member_count: j.source_group_member_count || 0 };
      (j.groups || []).forEach(g => { fmap[String(g.id)] = g; });
      state.fetchGroupMap = fmap;
      const relayName = j.relay_group_name && j.relay_group_name !== "消息中转群"
        ? `${j.relay_group_name} · ` : "";
      const srcName = j.source_group_name && j.source_group_name !== "源群"
        ? `${j.source_group_name} · ` : "";
      const opts = [
        `<option value="relay">消息中转群 ${escapeHtml(relayName)}${escapeHtml(j.relay_group)}（${fmtGroupCount(j.relay_group_member_count)}）</option>`,
        `<option value="group">源群 ${escapeHtml(srcName)}${escapeHtml(j.source_group)}（${fmtGroupCount(j.source_group_member_count)}）</option>`,
        `<option value="allowed">所有允许群（当前账号）</option>`,
        `<option value="every">全部群（含禁用）</option>`,
      ];
      (j.groups || []).forEach(g => opts.push(
        `<option value="gid:${escapeHtml(g.id)}">${escapeHtml(g.name || g.id)}（${escapeHtml(g.id)} · ${fmtGroupCount(g.member_count)}）</option>`));
      sel.innerHTML = opts.join("");
      if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
      updateSourceInfo();
    } catch (e) { /* 保留默认 */ }
  }

  async function loadState() {
    const only = $("#onlyMine");
    const params = [];
    if (only && only.checked && $("#switchUin").value) {
      params.push("account=" + encodeURIComponent($("#switchUin").value));
    }
    if (state.schedUin) params.push("uin=" + encodeURIComponent(state.schedUin));
    const seq = ++stateSeq;
    const j = await api("/api/merged/state" + (params.length ? "?" + params.join("&") : ""));
    if (seq !== stateSeq) return;   // 已有更新的请求，丢弃过期结果
    if (j.schedule && j.schedule.uin && !state.schedUin) state.schedUin = j.schedule.uin;
    renderSchedule(j.schedule);
    state.targets = j.targets || [];
    state.config = j.config || {};
    updateSourceInfo();
    const n = j.napcat || {};
    state.napcat = n;
    const selUin = ($("#switchUin") && $("#switchUin").value) || "";
    const onlineUin = n.online ? String(n.uin) : "";
    if (onlineUin && selUin && onlineUin !== selUin) {
      $("#napcatStatus").textContent =
        `NapCat 当前在线 ${onlineUin} ${n.nickname || ""} · 选中账号 ${selUin}（投递时会自动切号）`;
    } else if (onlineUin) {
      $("#napcatStatus").textContent =
        `NapCat 在线 ${onlineUin} ${n.nickname || ""} · packet ${n.packet ? "可用" : "不可用"} · 已占用该账号（手机/电脑登录会互踢）`;
    } else if (n.running) {
      $("#napcatStatus").textContent =
        `NapCat 未上线 · QQ 已启动但未登录（可能需要扫码）· 投递前会自动切号`;
    } else {
      $("#napcatStatus").textContent =
        `NapCat 离线 · 未运行 · ${selUin ? "选中账号 " + selUin + " 待启动" : "账号未占用，可自由登录"}`;
    }
    if (n.uin && !userPicked) $("#switchUin").value = n.uin;
    const c = j.counts || {};
    for (const k of ["pending", "approved", "sent", "failed", "rejected"]) {
      const el = $("#c-" + k);
      if (el) el.textContent = c[k] || 0;
    }
  }

  function statusName(s) {
    return { pending: "待审", approved: "已通过", sent: "已投递", failed: "失败", rejected: "已跳过" }[s] || s;
  }

  async function loadRecords() {
    const only = $("#onlyMine");
    const accFilter = (only && only.checked)
      ? `&account=${encodeURIComponent($("#switchUin").value)}` : "";
    const seq = ++recordsSeq;
    const j = await api(`/api/merged/records?status=${state.status}&limit=200${accFilter}`);
    if (seq !== recordsSeq) return;   // 账号/标签在请求期间变了，丢弃旧响应
    const list = $("#list");
    list.innerHTML = "";
    const rows = j.records || [];
    state.rows = rows;
    $("#empty").classList.toggle("hidden", !!rows.length);
    for (const r of rows) {
      const thumb = (r.images && r.images[0] && r.images[0].media_url) || "";
      const el = document.createElement("div");
      el.className = "m-item";
      el.innerHTML = `
        <div class="m-thumb">${thumb ? `<img src="${thumb}" loading="lazy">`
          : (r.video_count ? `<span class="m-video-badge">▶ 视频${r.video_count > 1 ? ` ×${r.video_count}` : ""}</span>`
            : "<span>无图</span>")}</div>
        <div class="m-body">
          <div class="m-acctline">
            ${(r.attribution || {}).uin ? `<img class="m-ava" src="/api/avatar?uin=${encodeURIComponent(r.attribution.uin)}" onerror="this.classList.add('hidden')">` : ""}
            <b class="m-nick">${escapeHtml((r.attribution || {}).nick || (r.attribution || {}).uin || "署名未知")}</b>
            ${(r.attribution || {}).uin ? `<span class="m-uin">${escapeHtml(r.attribution.uin)}</span>` : ""}
            <span class="m-gname" title="来源群 ${escapeAttr(r.source_group_name || r.source_group || "")}">${groupAvatarHtml(r.source_group, "sm")}<span class="gname-txt">来源群 ${escapeHtml(r.source_group_name || r.source_group || "")}${r.source_group && String(r.source_group_name || "") !== String(r.source_group) ? `（${escapeHtml(r.source_group)}）` : ""}</span><span class="gcnt">${fmtGroupCount(r.source_group_member_count)}</span></span>
          </div>
          <div><b>${r.sender || "聊天记录"}</b> <span class="m-status ${r.status}">${statusName(r.status)}</span></div>
          <div class="m-meta">${r.image_count} 图${r.video_count ? ` · ${r.video_count} 视频` : ""} · ${r.fetched_at || ""}${r.delivery_group_count ? ` · 已发 ${r.delivery_group_count} 群` : ""}${r.sent_by ? ` · 由 ${escapeHtml(accountLabel(r.sent_by))} 投递` : ""}${r.stage_attr ? ` · 署名 ${escapeHtml(accountLabel(r.stage_attr))}` : ""}${r.staged ? " · 已准备" : ""}</div>
          ${r.reject_reason ? `<div class="m-meta">原因：${r.reject_reason}</div>` : ""}
          ${r.error ? `<div class="m-meta m-err">${r.error}</div>` : ""}
          <div class="m-actions">
            <button class="m-btn" data-act="detail">详情</button>
            ${r.status === "pending" || r.status === "approved" ? `<button class="m-btn primary" data-act="approve">通过</button>` : ""}
            ${r.status === "pending" ? `<button class="m-btn danger" data-act="reject">跳过</button>` : ""}
            ${r.status === "approved" || r.status === "failed" ? `<button class="m-btn primary" data-act="send">投递</button>` : ""}
            ${r.status === "sent" ? `<button class="m-btn" data-act="resend">再投递</button>` : ""}
          </div>
        </div>`;
      el.querySelector('[data-act="detail"]').onclick = () => openDetail(r.id);
      // 整张卡片可点开详情（操作按钮除外）
      el.onclick = (ev) => {
        if (ev.target.closest("button")) return;
        openDetail(r.id);
      };
      const ap = el.querySelector('[data-act="approve"]');
      if (ap) ap.onclick = async () => {
        try {
          await api(`/api/merged/records/${r.id}/review`, { method: "POST", body: { action: "approve" } });
          toast("已通过"); await refresh();
        } catch (e) { toast("通过失败：" + e.message); }
      };
      const rj = el.querySelector('[data-act="reject"]');
      if (rj) rj.onclick = async () => {
        try {
          await api(`/api/merged/records/${r.id}/review`, { method: "POST", body: { action: "reject" } });
          toast("已跳过"); await refresh();
        } catch (e) { toast("跳过失败：" + e.message); }
      };
      const sd = el.querySelector('[data-act="send"]');
      if (sd) sd.onclick = () => sendRecord(r.id, sd).then(refresh).catch(() => {});
      const rs = el.querySelector('[data-act="resend"]');
      if (rs) rs.onclick = () => {
        if (!confirm("再投递一遍？目标会话里会多一条相同的合并记录。")) return;
        sendRecord(r.id, rs, { resend: true }).then(refresh).catch(() => {});
      };
      list.appendChild(el);
    }
    const c = j.counts || {};
    for (const k of ["pending", "approved", "sent", "failed", "rejected"]) {
      const el = $("#c-" + k);
      if (el) el.textContent = c[k] || 0;
    }
  }

  async function stageAll() {
    const rows = state.rows || [];
    const ids = rows.filter(r => r.status === "approved" && !r.staged).map(r => r.id);
    if (!ids.length) { toast("没有需要准备的记录"); return; }
    showBusy("正在准备署名节点…", `${ids.length} 条 · 会先切到署名号，逐条上传`);
    try {
      const res = await api("/api/merged/stage_batch", { method: "POST", body: { ids } });
      const ok = (res.results || []).filter(x => x.ok).length;
      await finishBusy(true, "准备完成", `${ok}/${ids.length} 条`);
      toast(`已准备 ${ok} 条`);
    } catch (e) {
      await finishBusy(false, "准备失败", e.message || "");
    }
    await refresh();
  }

  async function refresh() { await loadState(); await loadRecords(); }

  function targetOptions(sel, r) {
    const { list, accGroups, gids } = targetInfosForRecord(r);
    return list.map(t => {
      const val = `${t.target_type}:${t.target_id}`;
      const cur = `${r.target_type || "self"}:${r.target_id || "self"}`;
      let label;
      if (t.target_type === "self") {
        label = `${t.name}（我）`;
      } else {
        const gg = accGroups.find(x => String(x.id) === String(t.target_id));
        const cntN = t.member_count || (gg && gg.member_count) || 0;
        const cnt = cntN ? ` · ${cntN} 人` : "";
        const nm = t.name || (gg && gg.name) || t.target_id;
        label = `${nm}（${t.target_id}${cnt}）`;
        if (gids.size && !gids.has(String(t.target_id))) {
          label += " · 不在该号群列表";
        }
      }
      return `<option value="${val}" ${val === cur ? "selected" : ""}>${label}</option>`;
    }).join("");
  }

  function renderPanel(r) {
    current = r;
    const p = $("#panel");
    // 当前投递账号不能是记录里出现过的发送者
    const curUin = $("#switchUin").value;
    const conflict = (r.nodes || []).some(n => String(n.user_id) === curUin);
    const delMap = new Map();
    for (const d of (r.deliveries || [])) {
      const key = `${d.target_type}:${d.target_id}`;
      let x = delMap.get(key);
      if (!x) { x = { ...d, count: 0, last_at: d.sent_at || "" }; delMap.set(key, x); }
      x.count += 1;
    }
    const delList = [...delMap.values()].sort((a, b) =>
      String(b.last_at || "").localeCompare(String(a.last_at || "")));
    const deliveryHtml = `<label class="m-label">已发过的群（${delList.length}）</label>` +
      (delList.length
        ? `<div class="m-deliv">${delList.map(d => {
            const isG = d.target_type === "group";
            return `<div class="m-deliv-row">` +
              (isG ? groupAvatarHtml(d.target_id, "sm") : `<span class="m-deliv-self">我</span>`) +
              `<b>${escapeHtml(d.target_name || d.target_id)}</b>` +
              (isG ? `<span class="m-deliv-gid">${escapeHtml(d.target_id)}</span>` : "") +
              (isG && d.group_member_count ? `<span class="m-deliv-gcnt">${fmtGroupCount(d.group_member_count)}</span>` : "") +
              `<span class="m-deliv-cnt">×${d.count} 次</span>` +
              `<span class="m-deliv-time">${escapeHtml(d.last_at || "")}</span>` +
              (d.account_uin ? `<span class="m-deliv-acct">${escapeHtml(accountLabel(d.account_uin))}</span>` : "") +
              `</div>`;
          }).join("")}</div>`
        : `<div class="m-deliv-empty">还没发过任何群</div>`);
    const nodesHtml = (r.nodes || []).map((n, ni) => {
      const segs = n.message || [];
      const imgs = [], texts = [], vids = [];
      segs.forEach((s, si) => {
        if (s.type === "video") {
          const d = s.data || {};
          if (d.media_url) {
            vids.push(`<div class="m-img"><video src="${d.media_url}" controls playsinline preload="metadata"></video></div>`);
          } else {
            vids.push(`<div class="m-img m-video-missing"><span>视频不可用<br><small>源文件已被 QQ 清理，无法播放</small></span></div>`);
          }
          return;
        }
        if (s.type === "image") {
          const d = s.data || {};
          imgs.push(`<div class="m-img"><img src="${d.media_url || ""}" loading="lazy"><button class="del" data-ni="${ni}" data-si="${si}">×</button><button class="mv" data-ni="${ni}" data-si="${si}" data-dir="-1">↑</button><button class="mv" data-ni="${ni}" data-si="${si}" data-dir="1">↓</button></div>`);
        } else if (s.type === "text") {
          texts.push(`<textarea class="m-text" data-ni="${ni}" data-si="${si}">${(s.data || {}).text || ""}</textarea>`);
        }
      });
      if (!imgs.length && !texts.length && !vids.length) return "";
      return `<div class="m-node">
        <div class="m-node-head">
          <span>${n.nickname || "QQ用户"} · ${n.time ? new Date(n.time * 1000).toLocaleString() : ""}</span>
          <button type="button" class="m-node-del" data-ni="${ni}" title="删除这条消息">删除这条消息</button>
        </div>
        ${imgs.length ? `<div class="m-imgs">${imgs.join("")}</div>` : ""}
        ${vids.length ? `<div class="m-imgs">${vids.join("")}</div>` : ""}
        ${texts.join("")}
      </div>`;
    }).join("");

    p.innerHTML = `
      <div class="m-row"><h2 class="m-panel-title">记录 #${r.id}</h2><span class="sp"></span>
        <button class="m-btn" id="pClose">关闭</button></div>
      <div class="m-meta">${r.sender || ""} · ${r.image_count} 图 · 卡片 ${r.card_msg_id}</div>
      ${r.source_group ? `<div class="m-ginfo-line">${groupAvatarHtml(r.source_group, "md")}<span>来源群</span><b>${escapeHtml(r.source_group_name || r.source_group)}</b>${String(r.source_group_name || "") !== String(r.source_group) ? `<span class="gid">${escapeHtml(r.source_group)}</span>` : ""}<span class="gcnt">${fmtGroupCount(r.source_group_member_count)}</span></div>` : ""}
      ${deliveryHtml}
      ${(() => {
        const missVid = (r.nodes || []).reduce((n, node) => n +
          ((node.message || []).filter(s => s.type === "video"
            && !((s.data || {}).media_url)).length), 0);
        return missVid ? `<div class="m-warn">⚠ ${missVid} 个视频源文件缺失（已被 QQ 清理），投递时会自动跳过；先用 QQ 打开这张卡片再点「重拉媒体」可尝试恢复。</div>` : "";
      })()}
      ${(state.trafficPresets || []).length ? `<label class="m-label">引流预设</label>
      <div class="m-actions m-actions-tight">
        <select class="m-field m-preset-select" id="pTrafficPreset">${(state.trafficPresets || []).map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("")}</select>
        <button class="m-btn" id="pApplyPreset" type="button">套用预设</button>
      </div>` : ""}
      <label class="m-label">开头文案（可选）</label>
      <input class="m-field" id="pHeader" value="${escapeAttr(r.header_text || "")}" placeholder="记录最前面的一句话">
      <label class="m-label">末尾文案</label>
      <input class="m-field" id="pFooter" value="${escapeAttr(r.footer_text || "")}" placeholder="留空使用全局模板">
      <label class="m-label">链接（每行一个）</label>
      <textarea class="m-field" id="pLinks" rows="3">${escapeHtml((r.links || []).join("\n"))}</textarea>
      <label class="m-label">投递目标</label>
      <select class="m-field" id="pTarget">${targetOptions(null, r)}</select>
      <div class="target-info" id="pTargetInfo"></div>
      ${conflict ? `<div class="m-warn">⚠ 这条记录里包含 ${escapeHtml(curUin)} 自己发送的消息，不能由该账号投递，请切换其他账号。</div>` : ""}
      <div class="m-actions m-actions-gap">
        <button class="m-btn primary" id="pSave">保存修改</button>
        <button class="m-btn" id="pRefetch" title="重新展开卡片并下载媒体（视频被 QQ 清理后用）">重拉媒体</button>
        <button class="m-btn" id="pApprove">通过</button>
        ${["pending", "approved", "failed"].includes(r.status)
          ? `<button class="m-btn danger" id="pReject">跳过</button>` : ""}
        <button class="m-btn primary" id="pSend" ${conflict ? 'disabled title="记录中包含该账号发送的消息"' : ""}>${r.status === "sent" ? "再投递" : "投递"}</button>
      </div>
      ${nodesHtml || '<div class="m-empty">没有可编辑节点</div>'}`;

    const pTargetSel = $("#pTarget");
    if (pTargetSel) {
      const syncTargetInfo = () => {
        const box = $("#pTargetInfo");
        if (!box) return;
        const [tt, tid] = (pTargetSel.value || "self:self").split(":");
        const found = targetInfosForRecord(current).list.find(x =>
          `${x.target_type}:${String(x.target_id)}` === `${tt}:${tid}`);
        box.innerHTML = targetInfoHtml(found || { target_type: tt, target_id: tid, name: tid });
      };
      pTargetSel.onchange = syncTargetInfo;
      syncTargetInfo();
    }
    $("#pClose").onclick = closeModal;
    p.querySelectorAll(".m-node-del").forEach(b => b.onclick = () => {
      const ni = +b.dataset.ni;
      if (!confirm("从这条记录里移除这条消息？点「保存修改」或直接投递后生效。")) return;
      current.nodes = collectNodes();   // 先收下其它文本框的改动，避免重渲染丢失
      current.nodes.splice(ni, 1);
      renderPanel(current);
      toast("已移除该消息，点「保存修改」生效");
    });
    const apPreset = $("#pApplyPreset");
    if (apPreset) apPreset.onclick = () => {
      const p = (state.trafficPresets || []).find(x =>
        String(x.id) === String(($("#pTrafficPreset") || {}).value));
      if (!p) return;
      $("#pHeader").value = p.header_text || "";
      $("#pFooter").value = p.footer_text || "";
      $("#pLinks").value = (p.links || []).join("\n");
      if (current) {
        current.header_text = p.header_text || "";
        current.footer_text = p.footer_text || "";
        current.links = p.links || [];
      }
      toast(`已套用引流预设「${p.name}」，点「保存修改」或直接投递生效`);
    };
    p.querySelectorAll(".m-img .del").forEach(b => b.onclick = () => {
      const ni = +b.dataset.ni, si = +b.dataset.si;
      current.nodes[ni].message.splice(si, 1);
      renderPanel(current);
    });
    p.querySelectorAll(".m-img .mv").forEach(b => b.onclick = () => {
      const ni = +b.dataset.ni, si = +b.dataset.si, dir = +b.dataset.dir;
      const msg = current.nodes[ni].message;
      let j = si + dir;
      while (j >= 0 && j < msg.length && msg[j].type !== "image") j += dir;
      if (j < 0 || j >= msg.length) return;
      [msg[si], msg[j]] = [msg[j], msg[si]];
      renderPanel(current);
    });
    $("#pSave").onclick = saveCurrent;
    $("#pRefetch").onclick = async () => {
      const btn = $("#pRefetch");
      btn.disabled = true;
      btn.textContent = "重拉中…";
      try {
        const j = await api(`/api/merged/records/${current.id}/refetch`, {
          method: "POST", body: {},
        });
        if (j.playable) {
          toast(`重拉完成：${j.playable}/${j.videos} 个视频可播放`);
        } else {
          toast(`重拉完成：${j.videos} 个视频源文件仍缺失，先在 QQ 里打开一次这张卡片再重拉`);
        }
        await openDetail(current.id);
        await refresh();
      } catch (e) {
        toast("重拉失败：" + e.message);
      } finally {
        btn.disabled = false;
        btn.textContent = "重拉媒体";
      }
    };
    $("#pApprove").onclick = async () => {
      try {
        await saveCurrent();
        await api(`/api/merged/records/${current.id}/review`, { method: "POST", body: { action: "approve" } });
        toast("已通过"); closeModal(); await refresh();
      } catch (e) { toast("通过失败：" + e.message); }
    };
    const rjBtn = $("#pReject");
    if (rjBtn) rjBtn.onclick = async () => {
      if (!confirm("跳过这条记录？之后可在「已跳过」里找回来。")) return;
      try {
        await api(`/api/merged/records/${current.id}/review`, { method: "POST", body: { action: "reject" } });
        toast("已跳过"); closeModal(); await refresh();
      } catch (e) { toast("跳过失败：" + e.message); }
    };
    $("#pSend").onclick = async () => {
      const btn = $("#pSend");
      btn.disabled = true;
      try {
        await saveCurrent(true);
      } catch (e) {
        btn.disabled = false;
        toast(e.message);
        return;
      }
      const [ttype, tid] = ($("#pTarget").value || "self:self").split(":");
      const body = { target_type: ttype, target_id: tid };
      const dup = (current.deliveries || []).filter(d =>
        d.target_type === ttype && (ttype === "self" || String(d.target_id) === String(tid)));
      if (dup.length) {
        const latest = dup[0];
        const nm = latest.target_name || (ttype === "self" ? "自己（测试）" : tid);
        if (!confirm(`这条记录已经在「${nm}」发过 ${dup.length} 次（最近 ${latest.sent_at || latest.last_at || ""}），仍要再发吗？`)) {
          btn.disabled = false;
          return;
        }
      } else if (current.status === "sent") {
        if (!confirm("再投递一遍？目标会话里会多一条相同的合并记录。")) { btn.disabled = false; return; }
        body.resend = true;
      }
      try {
        await sendRecord(current.id, btn, body);
        closeModal();
        await refresh();
      } catch (e) { /* 已提示 */ }
      finally { btn.disabled = false; }
    };
  }

  function collectNodes() {
    const n = JSON.parse(JSON.stringify(current.nodes || []));
    $$("#panel textarea.m-text").forEach(t => {
      const ni = +t.dataset.ni, si = +t.dataset.si;
      if (n[ni] && n[ni].message[si]) n[ni].message[si].data = { ...(n[ni].message[si].data || {}), text: t.value };
    });
    return n;
  }

  async function saveCurrent(silent = false) {
    const [ttype, tid] = ($("#pTarget").value || "self:self").split(":");
    const body = {
      header_text: $("#pHeader").value,
      footer_text: $("#pFooter").value,
      links: $("#pLinks").value.split("\n").map(s => s.trim()).filter(Boolean),
      target_type: ttype, target_id: tid,
      nodes: collectNodes(),
    };
    await api(`/api/merged/records/${current.id}`, { method: "PATCH", body });
    current.nodes = body.nodes;
    current.header_text = body.header_text;
    current.footer_text = body.footer_text;
    current.links = body.links;
    if (!silent) toast("已保存");
  }

  async function openDetail(id) {
    const [j, tr] = await Promise.all([
      api(`/api/merged/records/${id}`),
      api("/api/merged/traffic").catch(() => ({ presets: [] })),
    ]);
    state.trafficPresets = tr.presets || [];
    renderPanel(j.record);
    $("#modal").classList.add("open");
  }
  function closeModal() { $("#modal").classList.remove("open"); current = null; }
  // 点左侧黑色遮罩关闭；Esc 同样关闭
  $("#modal").addEventListener("click", (e) => {
    if (e.target && e.target.id === "modal") closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("#modal").classList.contains("open")) closeModal();
  });

  function escapeHtml(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  function escapeAttr(s) { return escapeHtml(s); }

  $("#tabs").onclick = e => {
    const b = e.target.closest(".m-tab");
    if (!b || !b.dataset.status) return;
    $$(".m-tab").forEach(x => x.classList.toggle("active", x === b));
    state.status = b.dataset.status;
    saveUI();
    loadRecords().catch(e => toast(e.message));
  };

  $("#btnFetch").onclick = async () => {
    const btn = $("#btnFetch");
    const old = btn.textContent;
    btn.disabled = true; btn.textContent = "拉取中…";
    const t0 = Date.now();
    $("#fetchHint").textContent = "拉取中…（展开合并记录 + 下载图片 + 筛选，可能要 10–30 秒）";
    toast("开始拉取…");
    const timer = setInterval(() => {
      $("#fetchHint").textContent = `拉取中… 已等待 ${Math.round((Date.now() - t0) / 1000)}s`;
    }, 1000);
    try {
      const j = await api("/api/merged/fetch", {
        method: "POST",
        body: {
          source: $("#source").value,
          profile: ($("#profile") && $("#profile").value) || "standard",
          uin: $("#switchUin").value || "",
        },
      });
      clearInterval(timer);
      $("#fetchHint").textContent = (j.mode === "allowed")
        ? `扫描 ${(j.groups || []).length} 个允许群：共 ${j.total} 张卡，新增待审 ${j.pending}，自动跳过 ${j.rejected}，已存在 ${j.skipped || 0}，失败 ${j.errors || 0}`
        : `共 ${j.total} 条：新增待审 ${j.pending}，自动跳过 ${j.rejected}，已存在跳过 ${j.skipped || 0}，失败 ${j.errors || 0}`
          + (j.more ? ` · 还有更早的，再点一次继续（已存在的会自动跳过）` : "");
      // 强度模式：已有卡片会自动跳过，想继续往更早翻直接再点一次
      toast(`拉取完成：新增 ${j.pending} 条`);
      if (j.pending > 0) {
        // 新记录是「未分配」，直接切到待审页，避免看起来像 0 条
        state.status = "pending";
        document.querySelectorAll("#tabs .m-tab").forEach(x =>
          x.classList.toggle("active", x.dataset.status === "pending"));
        saveUI();
      }
      await refresh();
    } catch (e) {
      clearInterval(timer);
      $("#fetchHint").textContent = "拉取失败：" + e.message;
      toast("拉取失败：" + e.message);
    } finally {
      clearInterval(timer);
      btn.disabled = false; btn.textContent = old;
    }
  };

  let acctList = [];
  let userPicked = !!loadUI().uin;
  let acctLoadedOnce = false;
  let recordsSeq = 0;
  let stateSeq = 0;
  let expandedUin = null; // 点击账号后才展开群聊
  let groupFilter = "allow"; // allow | deny | all

  async function loadAccounts() {
    try {
      const j = await api("/api/accounts/overview");
      acctList = (j.accounts || []).filter(a => a.enabled !== false);
      if (!acctList.length) return;
      const sel = $("#switchUin");
      const prev = sel.value || loadUI().uin || "";
      sel.innerHTML = acctList.map(a => {
        const label = a.name && a.name !== a.uin ? `${a.uin}（${a.name}）` : a.uin;
        return `<option value="${a.uin}">${label}</option>`;
      }).join("");
      const savedUin = loadUI().uin;
      const want = (savedUin && acctList.some(a => a.uin === savedUin))
        ? savedUin
        : (j.online_uin || prev || acctList[0].uin);
      sel.value = acctList.some(a => a.uin === want) ? want : acctList[0].uin;
      renderAccts();
      renderGroups();
      if (!acctLoadedOnce) {
        // 账号列表就绪后再按恢复的账号拉一次数据，避免首屏用了空筛选
        acctLoadedOnce = true;
        loadFetchSources().catch(() => {});
        loadState().catch(() => {});
        loadRecords().catch(() => {});
      }
    } catch (e) { /* 保留默认 */ }
  }

  function accountLabel(uin) {
    const a = acctList.find(x => x.uin === String(uin));
    return a ? (a.name && a.name !== a.uin ? a.name : a.uin) : String(uin);
  }

  function avatarImg(uin) {
    return `<img src="/api/avatar?uin=${encodeURIComponent(uin)}" alt="" onerror="this.classList.add('hidden')">`;
  }

  function renderAccts() {
    const box = $("#acctStrip");
    if (!box) return;
    const cur = $("#switchUin").value;
    box.innerHTML = acctList.map(a => {
      const sel = a.uin === cur;
      const exp = sel && expandedUin === a.uin;
      return `<div class="m-acct ${sel ? "sel" : ""} ${a.online ? "online" : ""}" data-uin="${a.uin}">
        ${avatarImg(a.uin)}
        <div class="m-acct-main">
          <div class="nm">${escapeHtml(a.name && a.name !== a.uin ? a.name : a.uin)}</div>
          <div class="sub">${a.uin} · ${a.online ? "在线" : "离线"} · ${(a.groups || []).length} 群 ·
            待审 ${(a.counts || {}).pending || 0} · 通过 ${(a.counts || {}).approved || 0} ·
            已投 ${a.sent || 0}${a.sent_today ? `（今日 ${a.sent_today}）` : ""} ·
            失败 ${(a.counts || {}).failed || 0}${a.attribution ? " · 署名专用" : ""}</div>
        </div>
        <button class="m-btn small acct-groups-btn" data-uin="${a.uin}">${exp ? "收起" : "群聊"} ${(a.groups || []).length}</button>
        <span class="dot2"></span>
      </div>`;
    }).join("");
    // 点账号 = 选中并查看下面的投递数据；群聊用单独按钮
    const selectAccount = (uin) => {
      userPicked = true;
      $("#switchUin").value = uin;
      expandedUin = null;
      renderAccts();
      renderGroups();
      const only = $("#onlyMine");
      if (only) only.checked = true;
      state.status = "pending";
      document.querySelectorAll("#tabs .m-tab").forEach(x =>
        x.classList.toggle("active", x.dataset.status === "pending"));
      state.schedUin = uin;
      saveUI();
      loadFetchSources().catch(() => {});
      loadSchedule(uin);
      loadState().catch(() => {});
      loadRecords().catch(() => {});
    };
    const toggleGroups = (uin) => {
      const same = $("#switchUin").value === uin;
      userPicked = true;
      $("#switchUin").value = uin;
      expandedUin = (same && expandedUin === uin) ? null : uin;
      renderAccts();
      renderGroups();
    };
    box.querySelectorAll(".m-acct").forEach(el => {
      const uin = el.dataset.uin;
      el.onclick = (e) => {
        if (e.target.closest(".acct-groups-btn")) return;
        selectAccount(uin);
      };
      const btn = el.querySelector(".acct-groups-btn");
      if (btn) btn.onclick = (e) => { e.stopPropagation(); toggleGroups(uin); };
    });
  }

  function renderGroups() {
    const box = $("#acctGroups");
    if (!box) return;
    const cur = $("#switchUin").value;
    const a = acctList.find(x => x.uin === cur);
    const show = !!a && expandedUin === cur;
    box.classList.toggle("hidden", !show);
    if (!show) { box.innerHTML = ""; return; }
    const all = a.groups || [];
    const allow = all.filter(g => g.enabled !== false);
    const deny = all.filter(g => g.enabled === false);
    const list = groupFilter === "deny" ? deny : groupFilter === "all" ? all : allow;
    box.innerHTML =
      `<div class="g-bar">
         <span class="g-count">${all.length} 群（允许 ${allow.length} / 禁用 ${deny.length}）</span>
         <span class="m-gfilter" id="gFilter">
           <button data-f="all" class="${groupFilter === "all" ? "on" : ""}">全部</button>
           <button data-f="allow" class="${groupFilter === "allow" ? "on" : ""}">允许</button>
           <button data-f="deny" class="${groupFilter === "deny" ? "on" : ""}">禁用</button>
         </span>
       </div>
       <div class="g-bulk">
         <button class="m-btn small" id="btnAllowAll">全部允许</button>
         <button class="m-btn small" id="btnDenyAll">全部禁用</button>
         <span class="g-ts">${a.groups_ts ? "更新于 " + escapeHtml(a.groups_ts) : ""}</span>
       </div>
       <div class="g-list">` +
      (list.length
        ? list.map(g => {
            const gid = encodeURIComponent(g.id);
            const on = g.enabled !== false;
            const cnt = g.member_count ? `${g.member_count} 人` : "";
            return `<div class="g ${on ? "" : "off"}" title="${escapeHtml(g.name || g.id)}">` +
              `<img src="https://p.qlogo.cn/gh/${gid}/${gid}/100" alt="" onerror="this.classList.add('hidden')">` +
              `<span class="gname">${escapeHtml(g.name || g.id)}</span>` +
              `<span class="cnt">${fmtGroupCount(g.member_count)}</span>` +
              `<button class="gper ${on ? "" : "bad"}" data-gid="${escapeHtml(String(g.id))}" data-on="${on ? 1 : 0}">` +
              `${on ? "允许" : "禁用"}</button></div>`;
          }).join("")
        : `<div class="g">${all.length ? "没有符合当前过滤的群" : "暂无缓存（该号需在线过一次才会抓取）"}</div>`) +
      `</div>`;
    $("#gFilter").onclick = (e) => {
      const b = e.target.closest("button[data-f]");
      if (!b) return;
      groupFilter = b.dataset.f;
      saveUI();
      renderGroups();
    };
    $("#btnAllowAll").onclick = (e) => { e.stopPropagation(); bulkPermission(true); };
    $("#btnDenyAll").onclick = (e) => { e.stopPropagation(); bulkPermission(false); };
    box.querySelectorAll(".gper").forEach(btn => btn.onclick = async (e) => {
      e.stopPropagation();
      const gid = btn.dataset.gid;
      const nextOn = btn.dataset.on !== "1";
      try {
        await api("/api/accounts/groups/permission", {
          method: "POST",
          body: { uin: $("#switchUin").value, group_id: gid, enabled: nextOn },
        });
        const a = acctList.find(x => x.uin === $("#switchUin").value);
        const g = a && (a.groups || []).find(x => String(x.id) === String(gid));
        if (g) g.enabled = nextOn;
        renderGroups();
        toast(nextOn ? "已允许该号在此群投递" : "已禁用该号在此群投递");
      } catch (err) { toast(err.message); }
    });
  }

  // ---------------- 便携 QQ 扫码登录 ----------------
  let qrPoll = null;
  function setQrStatus(text, cls) {
    const el = $("#qrLoginStatus");
    if (!el) return;
    el.textContent = text || "";
    el.className = "qr-status" + (cls ? " " + cls : "");
  }
  function showQrImage(dataUrl, phText) {
    const img = $("#qrLoginImg"), ph = $("#qrLoginPh");
    if (!img || !ph) return;
    if (dataUrl) {
      img.src = dataUrl;
      img.classList.remove("hidden");
      ph.classList.add("hidden");
    } else {
      img.classList.add("hidden");
      img.removeAttribute("src");
      ph.classList.remove("hidden");
      if (phText != null) ph.textContent = phText;
    }
  }
  function stopQrPolling() {
    if (qrPoll) { clearInterval(qrPoll); qrPoll = null; }
  }
  function renderQrStatus(j) {
    const uin = String((j && j.uin) || $("#qrLoginUin").value || "");
    const phone = $("#qrLoginPhone");
    if (phone) phone.textContent = uin || "-";
    $("#qrLoginDone").classList.toggle("hidden", !(j && j.online));
    if (!j) return;
    if (j.online && String(j.uin) === uin) {
      showQrImage("", "登录成功");
      setQrStatus(`登录成功：${j.uin} ${j.nickname || ""}`, "ok");
      return;
    }
    if (j.phase === "other_online") {
      showQrImage("", j.message || "当前在线其他账号");
      setQrStatus(j.message || (`当前在线的是 ${j.other_online || "其他账号"}，需要重启便携 QQ 才能登录 ${uin}`), "err");
      return;
    }
    if (j.phase === "other_running") {
      showQrImage("", j.message || "当前启动的是其他账号");
      setQrStatus(j.message || "当前启动的是其他账号，请切换账号或重启便携 QQ", "err");
      return;
    }
    if (j.qr_png) {
      showQrImage(j.qr_png);
      setQrStatus(j.message || "请用手机 QQ 扫码登录", j.login_error ? "err" : "");
      return;
    }
    showQrImage("", j.message || "正在获取二维码…");
    setQrStatus(j.message || "", j.login_error ? "err" : "");
  }
  async function qrPollOnce(uin, silent) {
    try {
      const j = await api(`/api/napcat/qr/status?uin=${encodeURIComponent(uin)}`);
      renderQrStatus(j);
      return j;
    } catch (e) {
      if (!silent) setQrStatus(e.message || "获取状态失败", "err");
      return null;
    }
  }
  function startQrPolling(uin) {
    stopQrPolling();
    qrPoll = setInterval(async () => {
      if ($("#napcatQrModal").classList.contains("hidden")) { stopQrPolling(); return; }
      const j = await qrPollOnce(uin, true);
      if (j && j.online && String(j.uin) === String(uin)) {
        stopQrPolling();
        onQrLoginSuccess(uin);
      }
    }, 2000);
  }
  function onQrLoginSuccess(uin) {
    toast(`便携 QQ ${uin} 登录成功`);
    setTimeout(async () => {
      closeQrLogin();
      await refresh().catch(() => {});
    }, 900);
  }
  async function qrStart() {
    const uin = $("#qrLoginUin").value;
    if (!uin) return;
    const cur = state.napcat || {};
    if (cur.online && String(cur.uin) !== String(uin)) {
      if (!confirm(`获取 ${uin} 的登录二维码会重启便携 QQ，当前在线的 ${cur.uin} 会暂时下线，继续？`)) return;
    }
    stopQrPolling();
    const btn = $("#qrLoginStart");
    btn.disabled = true;
    $("#qrLoginRefresh").disabled = true;
    showQrImage("", "正在重启便携 QQ 并获取二维码…");
    setQrStatus("正在启动便携 QQ，约 10–20 秒…");
    try {
      const j = await api("/api/napcat/qr/start", { method: "POST", body: { uin } });
      if (!j || j.ok === false) throw new Error((j && j.error) || "启动便携 QQ 失败");
      if (j.online && String(j.uin) === String(uin)) {
        renderQrStatus({ ...j, uin });
        onQrLoginSuccess(uin);
        return;
      }
      await qrPollOnce(uin);
      startQrPolling(uin);
    } catch (e) {
      showQrImage("", "启动失败");
      setQrStatus(e.message || "启动便携 QQ 失败", "err");
      toast(e.message || "启动失败");
    } finally {
      btn.disabled = false;
      $("#qrLoginRefresh").disabled = false;
    }
  }
  async function openQrLogin(uin) {
    const sel = $("#qrLoginUin");
    const want = String(uin || ($("#switchUin") && $("#switchUin").value) || "");
    if (want && [...sel.options].some(o => o.value === want)) sel.value = want;
    $("#napcatQrModal").classList.remove("hidden");
    const target = sel.value;
    $("#qrLoginPhone").textContent = target;
    showQrImage("", "正在读取二维码状态…");
    setQrStatus("");
    const j = await qrPollOnce(target, true);
    if (j && j.online && String(j.uin) === String(target)) {
      onQrLoginSuccess(target);
      return;
    }
    if (j && j.phase === "other_running" && j.running_uin) {
      sel.value = j.running_uin;
      $("#qrLoginPhone").textContent = j.running_uin;
      const j2 = await qrPollOnce(j.running_uin, true);
      if (j2 && j2.qr_png) { startQrPolling(j.running_uin); return; }
      if (j2 && j2.online && String(j2.uin) === String(j.running_uin)) {
        onQrLoginSuccess(j.running_uin);
        return;
      }
      return;
    }
    if (j && j.qr_png) { startQrPolling(target); return; }
    if (j && (j.phase === "starting" || j.phase === "waiting" || j.phase === "logging_in"
              || j.phase === "waiting_qrcode")) {
      startQrPolling(target);
      return;
    }
    if (j && j.phase === "other_online") {
      // 其他账号在线：等用户点「重启并获取二维码」，避免直接踢掉正在投递的账号
      return;
    }
    // 离线：直接启动并获取二维码
    await qrStart();
  }
  function closeQrLogin() {
    stopQrPolling();
    $("#napcatQrModal").classList.add("hidden");
  }

  // 启动/切换都要几十秒，统一走遮罩 + 计时
  async function startNapcat(uin, title) {
    const btnStart = $("#btnStart"), btnSwitch = $("#btnSwitch");
    btnStart.disabled = true; btnSwitch.disabled = true;
    showBusy(title, "冷启动约 20–50 秒，需要时请在弹出的 QQ 窗口扫码");
    const t0 = Date.now();
    const timer = setInterval(() => {
      const s = Math.round((Date.now() - t0) / 1000);
      const sub = $("#busySub");
      if (sub) sub.textContent = `已等待 ${s} 秒 · 需要时请在 QQ 窗口扫码`;
    }, 1000);
    try {
      const j = await api("/api/napcat/start", { method: "POST", body: { uin } });
      clearInterval(timer);
      const ok = !!j.ok;
      await finishBusy(ok, ok ? "已上线" : "启动超时",
        ok ? `账号 ${j.uin || uin}` : (j.error || ""));
      toast(ok ? "便携 QQ 已上线" : (j.error || "启动失败"));
      if (!ok && /扫码|快速登录|登录列表/.test(j.error || "")) openQrLogin(uin);
    } catch (e) {
      clearInterval(timer);
      await finishBusy(false, "启动失败", e.message);
      toast(e.message);
    } finally {
      btnStart.disabled = false; btnSwitch.disabled = false;
      await refresh().catch(() => {});
    }
  }

  $("#btnStart").onclick = () => startNapcat($("#switchUin").value, "正在启动便携 QQ…");
  $("#btnQrLogin").onclick = () => openQrLogin($("#switchUin").value);
  $("#qrLoginClose").onclick = closeQrLogin;
  $("#qrLoginDone").onclick = closeQrLogin;
  $("#qrLoginStart").onclick = () => qrStart();
  $("#qrLoginUin").onchange = () => {
    stopQrPolling();
    const v = $("#qrLoginUin").value;
    $("#qrLoginPhone").textContent = v;
    showQrImage("", "点击「重启并获取二维码」");
    setQrStatus("已切换账号，点击按钮获取二维码");
  };
  $("#qrLoginRefresh").onclick = async () => {
    const uin = $("#qrLoginUin").value;
    const btn = $("#qrLoginRefresh");
    btn.disabled = true;
    setQrStatus("正在刷新二维码…");
    try {
      const j = await api("/api/napcat/qr/refresh", { method: "POST", body: { uin } });
      renderQrStatus(j);
      if (j.refresh && j.refresh.ok === false) toast(j.refresh.error || "刷新失败");
      if (j.online && String(j.uin) === String(uin)) onQrLoginSuccess(uin);
      else startQrPolling(uin);
    } catch (e) {
      setQrStatus(e.message || "刷新失败", "err");
    } finally { btn.disabled = false; }
  };
  $("#napcatQrModal").addEventListener("click", (e) => {
    if (e.target && e.target.id === "napcatQrModal") closeQrLogin();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("#napcatQrModal") && !$("#napcatQrModal").classList.contains("hidden")) closeQrLogin();
  });

  // 账号列表由页面底部的启动流程统一加载，避免用静态默认账号先拉一次
  async function bulkPermission(enabled) {
    const uin = $("#switchUin").value;
    const verb = enabled ? "全部允许" : "全部禁用";
    if (!confirm(`确定把账号 ${uin} 的所有群设为「${verb}」？`)) return;
    showBusy(`正在${verb}…`, "批量更新群投递权限");
    try {
      const j = await api("/api/accounts/groups/permission", {
        method: "POST", body: { uin, all: true, enabled },
      });
      await finishBusy(true, `已${verb}`, `禁用 ${j.disabled.length} 个群`);
      toast(`已${verb}`);
      await loadAccounts();
    } catch (e) {
      await finishBusy(false, `${verb}失败`, e.message);
      toast(e.message);
    }
  }



  $("#onlyMine").onchange = () => {
    saveUI();
    loadState().catch(() => {});
    loadRecords().catch(e => toast(e.message));
  };
  $("#btnStageAll").onclick = () => stageAll().catch(e => toast(e.message));
  async function loadSchedule(uin) {
    try {
      const q = uin ? `?uin=${encodeURIComponent(uin)}` : "";
      const j = await api("/api/merged/schedule" + q);
      if (j.schedule) {
        renderSchedule(j.schedule);
        if (j.schedule.uin) state.schedUin = j.schedule.uin;
        saveUI();
      }
    } catch (e) { /* 保留旧面板 */ }
  }
  async function schedCall(path, body, okMsg) {
    try {
      const payload = { ...(body || {}) };
      if (state.schedUin) payload.uin = state.schedUin;
      const j = await api(path, { method: "POST", body: payload });
      if (j.schedule) renderSchedule(j.schedule);
      if (okMsg) toast(okMsg);
      return j;
    } catch (e) { toast(e.message); }
  }
  $("#btnSchedToggle").onclick = async () => {
    const on = $("#btnSchedToggle").dataset.on !== "1";
    await schedCall("/api/merged/schedule", { enabled: on }, on ? "排期已开启" : "排期已暂停");
  };
  $("#btnSchedSelf").onclick = async () => {
    const on = $("#btnSchedSelf").dataset.on !== "1";
    if (!on && !confirm("关闭测试模式后，排期会按允许的群轮换投递。继续？")) return;
    await schedCall("/api/merged/schedule/self", { on, uin: state.schedUin },
      on ? "已切到测试模式：先发给自己" : "已关闭测试：恢复发群");
  };
  $("#btnSchedSkip").onclick = () => schedCall("/api/merged/schedule/cursor", { delta: 1 }, "已跳到下一个群");
  $("#btnSchedReset").onclick = () => schedCall("/api/merged/schedule/cursor", { reset: true }, "游标已归零");
  $("#btnSchedSave").onclick = () => schedCall("/api/merged/schedule/config", {
    gap_minutes: +$("#schedGap").value || 90,
    jitter_minutes: +$("#schedJitter").value || 0,
    max_per_day: +$("#schedMax").value || 1,
    window_start: $("#schedWinStart").value || "12:30",
    window_end: $("#schedWinEnd").value || "23:00",
  }, "排期参数已保存");
  $("#btnSchedRun").onclick = async () => {
    if (!confirm(state.schedUin && $("#schedTarget") && $("#schedTarget").textContent === "自己（测试）"
      ? "现在立刻测试投递一条给自己？" : "现在立刻投递一条到当前群？")) return;
    showBusy("正在按排期投递…",
      `会切到署名号准备，再用 ${accountLabel(state.schedUin) || "当前投递号"} 发送`);
    try {
      const j = await api("/api/merged/schedule/run", { method: "POST", body: { uin: state.schedUin } });
      const r = j.result || {};
      const ok = !!r.ok;
      await finishBusy(ok, ok ? "排期投递成功" : "排期未执行",
        ok ? `记录 #${r.rid || "?"} → ${r.group || ""}` : (r.skipped || r.result?.error || ""));
      if (j.schedule) renderSchedule(j.schedule);
      await refresh();
    } catch (e) { await finishBusy(false, "排期投递失败", e.message || ""); }
  };
  setInterval(() => loadAccounts().catch(() => {}), 30000);
  setInterval(async () => {
    try {
      const q = state.schedUin ? `?uin=${encodeURIComponent(state.schedUin)}` : "";
      const j = await api("/api/merged/schedule" + q);
      renderSchedule(j.schedule);
    } catch (e) {}
  }, 20000);
  $("#btnStop").onclick = async () => { await api("/api/napcat/stop", { method: "POST", body: {} }); toast("已停止"); await refresh(); };

  // 释放账号：停掉便携 QQ，等 OneBot 真正离线，之后手机/电脑才能登
  $("#btnRelease").onclick = async () => {
    if (!confirm("停止便携 QQ，把投递账号释放给手机/电脑登录？\n\n释放后无法投递，重新投递前需要再启动（会要求扫码）。")) return;
    showBusy("正在释放账号…", "停止便携 QQ 并等待离线");
    try {
      const j = await api("/api/napcat/stop", { method: "POST", body: {} });
      const ok = !!j.released;
      await finishBusy(ok, ok ? "账号已释放" : "仍在线",
        ok ? "现在可以在手机/电脑登录该账号" : (j.hint || "OneBot 仍在线"));
      toast(ok ? "已释放，可以去登录了" : (j.hint || "释放失败"));
      await refresh();
    } catch (e) {
      await finishBusy(false, "释放失败", e.message);
      toast(e.message);
    }
  };
  $("#btnSwitch").onclick = async () => {
    if (!confirm("切换账号会重启便携 QQ，确定？")) return;
    await startNapcat($("#switchUin").value, "正在切换账号…");
  };

  // 恢复上次的标签页 / 账号 / 只看我的 / 排期账号
  initSideDrawer();
  const uiSaved = loadUI();
  if (uiSaved.status) {
    state.status = uiSaved.status;
    document.querySelectorAll("#tabs .m-tab").forEach(x =>
      x.classList.toggle("active", x.dataset.status === uiSaved.status));
  }
  // 账号视图默认按选中账号过滤；不持久化，避免刷新后变全局
  $("#onlyMine").checked = true;
  if (uiSaved.schedUin) state.schedUin = uiSaved.schedUin;
  if (uiSaved.groupFilter) groupFilter = uiSaved.groupFilter;

  loadAccounts()
    .then(() => {
      const srcSel = $("#source");
      if (srcSel) srcSel.onchange = updateSourceInfo;
      loadState().catch(() => {}); loadRecords().catch(() => {});
    })
    .catch(() => refresh().catch(e => toast(e.message)));
})();
