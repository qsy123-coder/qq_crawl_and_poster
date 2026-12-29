(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  let state = null;
  let selected = new Set();
  let search = "";
  let pollTimer = null;

  const STATUS_TEXT = {
    pending: "待发", sending: "发送中", card_sent: "卡片成功·待@",
    sent: "已成功", sent_at_failed: "卡片成功·@失败", failed: "失败",
    skipped: "已跳过（不在群）",
  };
  const STATUS_CLS = {
    pending: "badge", sending: "badge warn", card_sent: "badge lake",
    sent: "badge ok", sent_at_failed: "badge warn", failed: "badge bad",
    skipped: "badge warn",
  };

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove("show"), 2400);
  }

  async function api(path, opts = {}) {
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) throw new Error(j.error || j.message || `HTTP ${r.status}`);
    return j;
  }

  function fmtSize(n) {
    n = +n || 0;
    if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
    if (n >= 1024) return Math.round(n / 1024) + " KB";
    return n + " B";
  }

  function groupAvatar(gid) {
    if (!/^\d{5,16}$/.test(String(gid || ""))) return "";
    return `https://p.qlogo.cn/gh/${gid}/${gid}/100`;
  }

  function fileToB64(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => {
        const s = String(fr.result || "");
        resolve(s.includes(",") ? s.split(",")[1] : s);
      };
      fr.onerror = () => reject(new Error("读取文件失败"));
      fr.readAsDataURL(file);
    });
  }

  // ---------- 渲染 ----------
  function renderBatches() {
    const box = $("#batchList");
    const batches = (state && state.batches) || [];
    const cur = state && state.date_key;
    if (!batches.length) {
      box.innerHTML = '<div class="mu-empty">还没有批次，上传当天的 zip 开始</div>';
      return;
    }
    box.innerHTML = batches.map(b => {
      const active = b.date_key === cur ? " active" : "";
      return `<div class="card mu-batch${active}" data-date="${escapeHtml(b.date_key)}">
        <div class="thumb"><span class="none">${escapeHtml((b.date_key || "").slice(5))}</span></div>
        <div class="card-body">
          <div class="t">${escapeHtml(b.date_key)}</div>
          <div class="m">${b.image_count || 0} 张 · ${escapeHtml(b.source_name || "未命名")}</div>
        </div>
      </div>`;
    }).join("");
  }

  function renderImages() {
    const imgs = (state && state.batch && state.batch.images) || [];
    $("#pillImages").textContent = String(imgs.length);
    $("#imgCountHint").textContent = `${imgs.length} 张 · 按文件名自然顺序`;
    $("#batchDateBadge").textContent = state && state.batch ? state.batch.date_key : "未选择批次";
    $("#batchSrcBadge").textContent = state && state.batch && state.batch.source_name
      ? state.batch.source_name : "";
    $("#imgEmpty").classList.toggle("hidden", imgs.length > 0);
    $("#thumbs").innerHTML = imgs.map(im => `<div class="mu-thumb">
      <div class="mu-thumb-img"><img src="${escapeHtml(im.url)}" alt="${escapeHtml(im.filename)}" loading="lazy"></div>
      <div class="mu-thumb-meta">
        <b>#${im.seq}</b>
        <span title="${escapeHtml(im.filename)}">${escapeHtml(im.filename)}</span>
      </div>
      <div class="mu-thumb-sub">${im.width || "?"}×${im.height || "?"} · ${fmtSize(im.size)}</div>
    </div>`).join("");
  }

  function renderGroups() {
    const groups = (state && state.groups) || [];
    const kw = search.trim().toLowerCase();
    const list = groups.filter(g => !kw ||
      String(g.id).includes(kw) || String(g.name || "").toLowerCase().includes(kw));
    $("#groupHint").textContent = groups.length
      ? `337 的群 ${groups.length} 个 · 已勾选 ${selected.size} 个`
      : "还没有群列表，点「刷新群列表」";
    $("#pillSel").textContent = String(selected.size);
    $("#selHint").textContent = groups.length
      ? `其中 217 同时在群 ${groups.filter(g => g.in_sender).length} 个`
      : "";
    if (!list.length) {
      $("#groupList").innerHTML = `<div class="mu-empty">${groups.length ? "没有匹配的群" : "点「刷新群列表」拉取 3372543343 的群"}</div>`;
      return;
    }
    $("#groupList").innerHTML = list.map(g => {
      const d = g.delivery || {};
      const st = d.status || "";
      const checked = selected.has(String(g.id)) ? " checked" : "";
      const ava = groupAvatar(g.id);
      const avaHtml = ava
        ? `<img class="g-ava sm" src="${escapeHtml(ava)}" alt="" loading="lazy" onerror="this.classList.add('hidden')">`
        : "";
      const badges = [];
      badges.push(g.in_sender
        ? '<span class="tp-tag ok">217 在群</span>'
        : '<span class="tp-tag bad">217 不在群</span>');
      if (st) {
        badges.push(`<span class="${STATUS_CLS[st] || "badge"}">${STATUS_TEXT[st] || st}</span>`);
      }
      const err = d.error ? `<div class="m-err">${escapeHtml(d.error)}</div>` : "";
      const ids = [
        d.card_msg_id ? `卡片 ${escapeHtml(d.card_msg_id)}` : "",
        d.at_msg_id ? `@ ${escapeHtml(d.at_msg_id)}` : "",
      ].filter(Boolean).join(" · ");
      return `<div class="row-item mu-group">
        <label class="mu-group-main">
          <input type="checkbox" class="mu-gchk" data-gid="${escapeHtml(g.id)}"${checked}>
          ${avaHtml}
          <span class="row-title">${escapeHtml(g.name || g.id)}</span>
          <span class="gid">${escapeHtml(g.id)}</span>
          <span class="gcnt">${g.member_count ? g.member_count + " 人" : "人数未知"}</span>
          ${badges.join(" ")}
        </label>
        <div class="row-meta mu-group-side">${ids}${err}</div>
      </div>`;
    }).join("");
  }

  function renderHistory() {
    const rows = (state && state.history) || [];
    $("#histEmpty").classList.toggle("hidden", rows.length > 0);
    $("#histBody").innerHTML = rows.map(h => {
      const st = h.status || "";
      return `<tr>
        <td>${escapeHtml(h.date_key)}</td>
        <td><span class="row-title">${escapeHtml(h.group_name || h.group_id)}</span><br><span class="hint">${escapeHtml(h.group_id)}</span></td>
        <td><span class="${STATUS_CLS[st] || "badge"}">${STATUS_TEXT[st] || st || "—"}</span></td>
        <td>${escapeHtml(h.card_msg_id || "—")}</td>
        <td>${escapeHtml(h.at_msg_id || "—")}</td>
        <td>${escapeHtml(h.sent_at || "—")}</td>
        <td><span class="hint">${escapeHtml(h.error || h.verify || "")}</span></td>
      </tr>`;
    }).join("");
  }

  function renderRunning() {
    const run = (state && state.running) || {};
    const box = $("#runBox");
    const running = !!run.running;
    const show = running || (run.finished_at && run.results && run.results.length);
    box.classList.toggle("hidden", !show);
    const total = Math.max(1, +run.total || 1);
    const done = Math.min(total, +run.done || 0);
    const pr = $("#runProgress");
    pr.max = total;
    pr.value = running ? done : (run.error && !done ? 0 : done);
    if (running) {
      const phaseMap = {
        starting: "准备中", switch_sender: "切换到管理员 2175075194",
        send_cards: "217 正在发送合并消息", switch_owner: "切换到群主 3372543343",
        send_at: "337 正在 @全体成员",
      };
      $("#runHint").textContent = "运行中…";
      $("#runText").textContent = `${phaseMap[run.phase] || run.phase || "运行中"} · 当前群 ${run.current || "—"} · 已完成 ${done}/${total}`;
    } else if (run.error) {
      $("#runHint").textContent = "已结束";
      $("#runText").textContent = run.error;
    } else {
      $("#runHint").textContent = "已完成";
      $("#runText").textContent = `共 ${total} 个群 · 结果 ${done} 条`;
    }
    const results = run.results || [];
    $("#runResults").innerHTML = results.map(r => `<div class="mu-res ${r.ok ? "ok" : "bad"}">
      <b>${escapeHtml(r.name || r.group_id)}</b>
      <span class="hint">${escapeHtml(r.group_id)}</span>
      <span>${r.ok ? "成功" : "失败" + (r.error ? "：" + escapeHtml(r.error) : "")}</span>
    </div>`).join("");

    const hasAtFail = (state.groups || []).some(g => g.selected && g.delivery &&
      g.delivery.card_msg_id && !g.delivery.at_msg_id);
    $("#btnRetryAt").classList.toggle("hidden", !hasAtFail);
    $("#btnStart").disabled = running;
    $("#btnStart").textContent = running ? "发布中…" : "开始发布";
  }

  function renderAll() {
    if (!state) return;
    renderBatches();
    renderImages();
    renderGroups();
    renderHistory();
    renderRunning();
  }

  // ---------- 数据 ----------
  async function load(dateKey) {
    const q = dateKey ? "?date=" + encodeURIComponent(dateKey) : "";
    const s = await api("/api/modupdate/state" + q);
    state = s;
    selected = new Set((s.groups || []).filter(g => g.selected).map(g => String(g.id)));
    renderAll();
    if (s.running && s.running.running) schedulePoll();
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      try {
        await load(state && state.date_key);
      } catch (e) {
        pollTimer = setTimeout(schedulePoll, 3000);
      }
    }, 2000);
  }

  async function saveSelection() {
    try {
      await api("/api/modupdate/groups/select", {
        method: "POST", body: { group_ids: [...selected] },
      });
    } catch (e) { toast(e.message); }
  }

  async function uploadZip(file) {
    if (!file) return;
    toast("读取 zip…");
    const b64 = await fileToB64(file);
    $("#uploadHint").textContent = "上传解析中…";
    try {
      const r = await api("/api/modupdate/upload", {
        method: "POST", body: { filename: file.name, data_b64: b64 },
      });
      const skip = (r.skipped || []).length;
      toast(`已导入 ${r.date_key} · ${r.count} 张` + (skip ? `，跳过 ${skip} 张` : ""));
      await load(r.date_key);
    } catch (e) {
      toast("上传失败：" + e.message);
    } finally {
      $("#uploadHint").textContent = "选择 wave-mod「每日更新」导出的 每日更新-YYYY.M.D.zip（分享卡片 PNG，带二维码）";
    }
  }

  async function uploadImages(files) {
    if (!files || !files.length) return;
    $("#uploadHint").textContent = "上传图片中…";
    try {
      const arr = [];
      for (const f of files) {
        arr.push({ name: f.name, data_b64: await fileToB64(f) });
      }
      const r = await api("/api/modupdate/upload", {
        method: "POST", body: { filename: files[0].name, images: arr },
      });
      toast(`已导入 ${r.date_key} · ${r.count} 张`);
      await load(r.date_key);
    } catch (e) {
      toast("上传失败：" + e.message);
    } finally {
      $("#uploadHint").textContent = "选择 wave-mod「每日更新」导出的 每日更新-YYYY.M.D.zip（分享卡片 PNG，带二维码）";
    }
  }

  async function startSend(retryAt) {
    if (!state || !state.batch || !state.batch.images.length) {
      return toast("请先上传当天的图片");
    }
    const gids = [...selected];
    if (!gids.length) return toast("请先勾选目标群");
    const force = $("#forceResend").checked;
    if (!retryAt) {
      const msg = `确认向 ${gids.length} 个群发布 ${state.date_key} 的 ${state.batch.images.length} 张二维码预览图？\n` +
        "2175075194 发合并消息 → 3372543343 @全体成员" + (force ? "\n（已勾选强制重发：已成功的群也会重发）" : "");
      if (!window.confirm(msg)) return;
    }
    $("#btnStart").disabled = true;
    try {
      await api(retryAt ? "/api/modupdate/retry_at" : "/api/modupdate/start", {
        method: "POST",
        body: { date_key: state.date_key, group_ids: gids, force },
      });
      toast(retryAt ? "已开始补发 @全体" : "已开始发布");
      await load(state.date_key);
      schedulePoll();
    } catch (e) {
      toast(e.message);
      $("#btnStart").disabled = false;
    }
  }

  async function refreshGroups() {
    const btn = $("#btnRefreshGroups");
    btn.disabled = true;
    btn.textContent = "拉取中…";
    try {
      const r = await api("/api/modupdate/groups/refresh", { method: "POST", body: {} });
      toast(`已拉取 ${r.count} 个群`);
      await load(state && state.date_key);
    } catch (e) {
      toast("刷新失败：" + e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "刷新群列表";
    }
  }

  // ---------- 事件 ----------
  function bind() {
    $("#btnRefresh").onclick = () => load(state && state.date_key).catch(e => toast(e.message));
    $("#btnUploadZip").onclick = () => $("#zipFile").click();
    $("#btnUploadImages").onclick = () => $("#imgFiles").click();
    $("#zipFile").onchange = async (e) => {
      const f = e.target.files && e.target.files[0];
      e.target.value = "";
      try { await uploadZip(f); } catch (err) { toast(err.message); }
    };
    $("#imgFiles").onchange = async (e) => {
      const files = [...(e.target.files || [])];
      e.target.value = "";
      await uploadImages(files);
    };

    $("#batchList").onclick = async (e) => {
      const card = e.target.closest(".mu-batch");
      if (!card) return;
      try { await load(card.dataset.date); } catch (err) { toast(err.message); }
    };

    $("#groupSearch").oninput = (e) => { search = e.target.value || ""; renderGroups(); };
    $("#groupList").onchange = (e) => {
      const chk = e.target.closest(".mu-gchk");
      if (!chk) return;
      const gid = String(chk.dataset.gid);
      if (chk.checked) selected.add(gid); else selected.delete(gid);
      renderGroups();
      renderRunning();
      saveSelection();
    };
    $("#btnRefreshGroups").onclick = refreshGroups;
    $("#btnSelTest").onclick = async () => {
      const kws = ((state && state.config && state.config.test_groups) || ["test1", "test2"])
        .map(k => String(k).toLowerCase());
      selected = new Set((state.groups || [])
        .filter(g => kws.some(k => String(g.name || "").toLowerCase().includes(k)))
        .map(g => String(g.id)));
      renderGroups();
      renderRunning();
      await saveSelection();
      toast(`已选中 ${selected.size} 个测试群`);
    };
    $("#btnSelAll").onclick = async () => {
      selected = new Set((state.groups || []).map(g => String(g.id)));
      renderGroups(); renderRunning();
      await saveSelection();
    };
    $("#btnSelNone").onclick = async () => {
      selected = new Set();
      renderGroups(); renderRunning();
      await saveSelection();
    };
    $("#btnStart").onclick = () => startSend(false);
    $("#btnRetryAt").onclick = () => startSend(true);
  }

  function initResizer() {
    const handle = $("#resizer");
    const layout = $(".layout");
    if (!handle || !layout) return;
    const MIN = 320, MAX = 820;
    const saved = parseInt(localStorage.getItem("qqfeed.sideW") || "", 10);
    if (saved >= MIN && saved <= MAX) layout.style.setProperty("--side-w", saved + "px");
    let dragging = false, startX = 0, startW = 0;
    handle.addEventListener("mousedown", (e) => {
      dragging = true;
      startX = e.clientX;
      startW = $(".sidebar").getBoundingClientRect().width;
      handle.classList.add("drag");
      e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const w = Math.min(MAX, Math.max(MIN, startW + e.clientX - startX));
      layout.style.setProperty("--side-w", w + "px");
    });
    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      handle.classList.remove("drag");
      const w = Math.round($(".sidebar").getBoundingClientRect().width);
      try { localStorage.setItem("qqfeed.sideW", String(w)); } catch (err) { /* 忽略 */ }
    });
    handle.addEventListener("dblclick", () => {
      layout.style.setProperty("--side-w", "400px");
      try { localStorage.setItem("qqfeed.sideW", "400"); } catch (err) { /* 忽略 */ }
    });
  }

  bind();
  initResizer();
  load().catch(e => toast("加载失败：" + e.message));
})();
