(() => {
  const $ = s => document.querySelector(s);
  let cardTpl = null;
  let presets = [];
  let activeTab = "global";
  const TAB_HINTS = { global: "全局默认模板与引流预设", override: "为单个目标设置专属引流", targets: "管理可投递的群或「我」" };

  async function api(path, opts = {}) {
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }

  function cardFromFields(prefix = "c") {
    const c = JSON.parse(JSON.stringify(cardTpl || {}));
    const contact = (c.meta || {}).contact || {};
    contact.title = $(`#${prefix}Title`).value || contact.title || "";
    contact.tag = $(`#${prefix}Tag`)?.value || contact.tag || "QQ频道";
    contact.hostUin = $(`#${prefix}HostUin`)?.value || contact.hostUin || "";
    contact.jumpUrl = $(`#${prefix}Jump`).value || contact.jumpUrl || "";
    contact.hostUrl = contact.jumpUrl;
    contact.iconImage = $(`#${prefix}Icon`)?.value || contact.iconImage || "";
    contact.buttonDesc = $(`#${prefix}Btn`)?.value || contact.buttonDesc || "点击加入";
    contact.expire = $(`#${prefix}Expire`)?.value || contact.expire || "0";
    c.meta = { ...(c.meta || {}), contact };
    c.app = c.app || "com.tencent.channel.invite";
    c.view = c.view || "contact";
    c.desc = c.desc || "[频道邀请]";
    c.prompt = c.prompt || "[频道邀请]";
    c.ver = c.ver || "0.0.0.1";
    return c;
  }

  function fillCard(c, prefix = "c") {
    const contact = ((c || {}).meta || {}).contact || {};
    if ($(`#${prefix}Title`)) $(`#${prefix}Title`).value = contact.title || "";
    if ($(`#${prefix}Tag`)) $(`#${prefix}Tag`).value = contact.tag || "QQ频道";
    if ($(`#${prefix}HostUin`)) $(`#${prefix}HostUin`).value = contact.hostUin || "";
    if ($(`#${prefix}Jump`)) $(`#${prefix}Jump`).value = contact.jumpUrl || contact.hostUrl || "";
    if ($(`#${prefix}Icon`)) $(`#${prefix}Icon`).value = contact.iconImage || "";
    if ($(`#${prefix}Btn`)) $(`#${prefix}Btn`).value = contact.buttonDesc || "点击加入";
    if ($(`#${prefix}Expire`)) $(`#${prefix}Expire`).value = contact.expire || "0";
  }

  function preview() {
    const footer = $("#gFooter").value.trim();
    const links = $("#gLinks").value.split("\n").map(s => s.trim()).filter(Boolean);
    $("#gPreview").textContent = [footer, ...links].filter(Boolean).join("\n") || "（空）";
  }

  function isSendCard(v) {
    return !(v === false || v === 0 || v === "0" || v === "false");
  }

  function formFields() {
    return {
      header_text: $("#gHeader").value,
      footer_text: $("#gFooter").value,
      links: $("#gLinks").value.split("\n").map(s => s.trim()).filter(Boolean),
      send_card: $("#gSendCard").checked,
      card: cardFromFields("c"),
    };
  }

  function fillGlobalForm(t) {
    t = t || {};
    if (t.card) cardTpl = t.card;
    $("#gHeader").value = t.header_text || "";
    $("#gFooter").value = t.footer_text || "";
    $("#gLinks").value = (t.links || []).join("\n");
    $("#gSendCard").checked = isSendCard(t.send_card);
    fillCard(t.card || cardTpl || {}, "c");
    preview();
  }

  function presetSummary(p) {
    const foot = String(p.footer_text || "").trim().replace(/\s+/g, " ");
    const links = (p.links || []).length;
    const card = ((p.card || {}).meta || {}).contact || {};
    const parts = [
      foot ? `末尾：${foot.length > 24 ? foot.slice(0, 24) + "…" : foot}` : "无末尾文案",
      links ? `${links} 个链接` : "无链接",
      card.title ? `卡：${card.title}` : "",
      isSendCard(p.send_card) ? "发频道卡" : "不发卡",
    ];
    return parts.filter(Boolean).join(" · ");
  }

  function renderPresets() {
    const sel = $("#pSel"), osel = $("#oPreset");
    if (!sel || !osel) return;
    const keepP = sel.value, keepO = osel.value;
    const opts = presets.length
      ? presets.map(p => `<option value="${p.id}">${escHtml(p.name)}</option>`).join("")
      : '<option value="">（暂无预设）</option>';
    sel.innerHTML = opts;
    osel.innerHTML = opts;
    if (presets.some(p => String(p.id) === String(keepP))) sel.value = keepP;
    if (presets.some(p => String(p.id) === String(keepO))) osel.value = keepO;
    const list = $("#pList");
    if (!list) return;
    list.innerHTML = presets.length
      ? presets.map(p => `<div class="row-item"><div class="row-main">` +
          `<span class="row-title">${escHtml(p.name)}</span><span class="row-meta">${escHtml(presetSummary(p))}</span>` +
          `</div></div>`).join("")
      : '<div class="row-item"><span class="row-meta">还没有预设：调好下方全局模板后，填名称点「保存当前全局配置为预设」</span></div>';
    renderSide();
  }

  function presetById(id) {
    return presets.find(p => String(p.id) === String(id)) || null;
  }

  async function loadGlobal() {
    const j = await api("/api/merged/traffic");
    const t = j.traffic || j.default || {};
    presets = j.presets || [];
    cardTpl = t.card || j.default.card;
    fillGlobalForm({
      header_text: t.header_text || "",
      footer_text: t.footer_text || "",
      links: t.links || [],
      send_card: isSendCard(t.send_card),
      card: cardTpl,
    });
    renderPresets();
  }

  $("#pSave").onclick = async () => {
    const name = ($("#pName").value || "").trim();
    if (!name) { $("#pHint").textContent = "先填写预设名称"; return; }
    try {
      const existing = presets.find(p => p.name === name);
      const body = { name, ...formFields() };
      if (existing) body.id = existing.id;
      const r = await api("/api/merged/traffic/presets", { method: "POST", body });
      presets = r.presets || [];
      renderPresets();
      if (r.id) $("#pSel").value = String(r.id);
      $("#pHint").textContent = existing
        ? `已更新预设「${name}」` : `已保存预设「${name}」`;
    } catch (e) { $("#pHint").textContent = e.message; }
  };

  $("#pLoadGlobal").onclick = () => {
    const p = presetById($("#pSel").value);
    if (!p) { $("#pHint").textContent = "还没有预设"; return; }
    fillGlobalForm(p);
    $("#pName").value = p.name;
    $("#pHint").textContent = `已载入「${p.name}」到全局表单，点下方「保存全局模板」生效`;
  };

  $("#pApplyGlobal").onclick = async () => {
    const p = presetById($("#pSel").value);
    if (!p) { $("#pHint").textContent = "还没有预设"; return; }
    try {
      await api("/api/merged/traffic", { method: "POST", body: {
        header_text: p.header_text || "",
        footer_text: p.footer_text || "",
        links: p.links || [],
        card: p.card || {},
        send_card: isSendCard(p.send_card),
      }});
      await loadGlobal();
      $("#pSel").value = String(p.id);
      $("#pHint").textContent = `已应用到全局默认：「${p.name}」`;
    } catch (e) { $("#pHint").textContent = e.message; }
  };

  $("#pDelete").onclick = async () => {
    const p = presetById($("#pSel").value);
    if (!p) { $("#pHint").textContent = "还没有预设"; return; }
    if (!confirm(`删除引流预设「${p.name}」？`)) return;
    try {
      const r = await api(`/api/merged/traffic/presets/${p.id}/delete`, {
        method: "POST", body: {},
      });
      presets = r.presets || [];
      renderPresets();
      $("#pHint").textContent = `已删除预设「${p.name}」`;
    } catch (e) { $("#pHint").textContent = e.message; }
  };

  $("#oPresetApply").onclick = async () => {
    const p = presetById($("#oPreset").value);
    if (!p) { $("#oPresetHint").textContent = "还没有预设"; return; }
    const [ttype, tid] = ($("#oTarget").value || "group:").split(":");
    const targetId = tid || $("#oTargetId").value;
    if (ttype !== "self" && !targetId) {
      $("#oPresetHint").textContent = "先选目标或填群号"; return;
    }
    try {
      await api("/api/merged/traffic/target", { method: "POST", body: {
        target_type: ttype,
        target_id: targetId,
        header_text: p.header_text || "",
        footer_text: p.footer_text || "",
        links: p.links || [],
        card: p.card || {},
        send_card: isSendCard(p.send_card),
      }});
      $("#oPresetHint").textContent = `已应用预设「${p.name}」为当前目标覆盖`;
      $("#oLoad").click();
    } catch (e) { $("#oPresetHint").textContent = e.message; }
  };

  $("#gSave").onclick = async () => {
    try {
      await api("/api/merged/traffic", { method: "POST", body: {
        header_text: $("#gHeader").value,
        footer_text: $("#gFooter").value,
        links: $("#gLinks").value.split("\n").map(s => s.trim()).filter(Boolean),
        send_card: $("#gSendCard").checked,
        card: cardFromFields("c"),
      }});
      $("#gHint").textContent = "已保存，下一条投递立即生效";
      preview();
    } catch (e) { $("#gHint").textContent = e.message; }
  };
  ["gFooter", "gLinks"].forEach(id => $("#" + id).addEventListener("input", preview));

  function escHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }
  function gAvatar(gid) {
    const s = String(gid || "").trim();
    if (!/^\d{5,16}$/.test(s)) return "";
    return `https://p.qlogo.cn/gh/${s}/${s}/100`;
  }
  function gCount(n) {
    n = +n || 0;
    return n > 0 ? `${n} 人` : "人数未知";
  }
  let targetsCache = [];
  function renderTargetInfo() {
    const sel = $("#oTarget"), box = $("#oTargetInfo");
    if (!sel || !box) return;
    const [tt, tid] = (sel.value || "group:").split(":");
    if (tt === "self") { box.classList.add("hidden"); box.innerHTML = ""; return; }
    const t = targetsCache.find(x =>
      x.target_type === tt && String(x.target_id) === String(tid));
    if (!t) { box.classList.add("hidden"); box.innerHTML = ""; return; }
    const av = gAvatar(tid);
    box.classList.remove("hidden");
    box.innerHTML = (av ? `<img class="g-ava" src="${av}" alt="" onerror="this.classList.add('hidden')">` : "") +
      `<b>${escHtml(t.name || tid)}</b><span>${escHtml(tid)}</span>` +
      `<span class="gcnt">${gCount(t.member_count)}</span>`;
  }

  async function loadTargets() {
    const j = await api("/api/merged/targets");
    targetsCache = j.targets || [];
    const sel = $("#oTarget");
    sel.innerHTML = targetsCache.map(t => {
      const label = t.target_type === "self"
        ? `${t.name}（我）`
        : `${t.name || t.target_id}（${t.target_id}${t.member_count ? " · " + t.member_count + " 人" : ""}）`;
      return `<option value="${t.target_type}:${t.target_id}">${escHtml(label)}</option>`;
    }).join("");
    sel.onchange = () => { renderTargetInfo(); renderSide(); };
    renderTargetInfo();
    $("#targetList").innerHTML = targetsCache.map(t => {
      const isGroup = t.target_type === "group";
      const av = isGroup ? gAvatar(t.target_id) : "";
      const dstat = (t.delivered_records
        ? ` · 已收 ${t.delivered_records} 条记录` : "") +
        (t.last_delivered_at ? ` · 最近 ${escHtml(t.last_delivered_at)}` : "");
      const meta = isGroup
        ? `${escHtml(t.target_type)} · ${escHtml(t.target_id)} · ${gCount(t.member_count)}${dstat}`
        : `${escHtml(t.target_type)} · 我${dstat}`;
      return `<div class="row-item"><div class="row-main">` +
        (av ? `<img class="g-ava" src="${av}" alt="" onerror="this.classList.add('hidden')">` : "") +
        `<span class="row-title">${escHtml(t.name)}</span><span class="row-meta">${meta}</span></div>
       <button class="btn small danger" data-id="${t.id}">删除</button></div>`;
    }).join("");
    document.querySelectorAll("#targetList button[data-id]").forEach(b => b.onclick = async () => {
      await api(`/api/merged/targets/${b.dataset.id}`, { method: "POST", body: {} });
      await loadTargets();
    });
    renderSide();
  }

  $("#oLoad").onclick = async () => {
    const [ttype, tid] = ($("#oTarget").value || "group:").split(":");
    const j = await api(`/api/merged/traffic/target?type=${encodeURIComponent(ttype)}&id=${encodeURIComponent(tid || $("#oTargetId").value)}`);
    const o = j.override || {};
    $("#oHeader").value = o.header_text || "";
    $("#oFooter").value = o.footer_text || "";
    $("#oLinks").value = (o.links || []).join("\n");
    fillCard(o.card || {}, "o");
    $("#oHint").textContent = o.id ? "已读取覆盖" : "暂无覆盖，保存后生效";
  };

  $("#oSave").onclick = async () => {
    const [ttype, tid] = ($("#oTarget").value || "group:").split(":");
    try {
      await api("/api/merged/traffic/target", { method: "POST", body: {
        target_type: ttype, target_id: tid || $("#oTargetId").value,
        header_text: $("#oHeader").value,
        footer_text: $("#oFooter").value,
        links: $("#oLinks").value.split("\n").map(s => s.trim()).filter(Boolean),
        card: cardFromFields("o"),
        send_card: true,
      }});
      $("#oHint").textContent = "覆盖已保存";
    } catch (e) { $("#oHint").textContent = e.message; }
  };
  $("#oClear").onclick = () => { ["oHeader", "oFooter", "oLinks", "oTitle", "oJump"].forEach(id => { const el = $("#" + id); if (el) el.value = ""; }); };

  $("#nAdd").onclick = async () => {
    await api("/api/merged/targets", { method: "POST", body: {
      name: $("#nName").value || "目标", target_type: $("#nType").value,
      target_id: $("#nType").value === "self" ? "self" : $("#nId").value,
    }});
    $("#nName").value = ""; $("#nId").value = "";
    await loadTargets();
  };

  /* ---------------- 左栏导航 / 列表 / 分栏拖拽 ---------------- */
  function renderSide() {
    const box = $("#sideList");
    if (!box) return;
    const top = box.scrollTop;
    if (activeTab === "global") {
      const curSel = $("#pSel") ? $("#pSel").value : "";
      box.innerHTML = presets.length
        ? presets.map(p => {
            const cur = String(curSel) === String(p.id);
            return `<div class="card ${cur ? "active" : ""}" data-pid="${p.id}">
              <div class="thumb"><span class="none">预设</span></div>
              <div class="card-body">
                <div class="t"><b>${escHtml(p.name)}</b></div>
                <div class="m2"><span class="author">${escHtml(presetSummary(p))}</span></div>
              </div>
            </div>`;
          }).join("")
        : `<div class="empty-state compact"><span class="empty-mark"></span><p>还没有预设</p></div>`;
      box.querySelectorAll(".card[data-pid]").forEach(el => el.onclick = () => {
        const sel = $("#pSel");
        if (sel) sel.value = el.dataset.pid;
        $("#pHint").textContent = "已选中预设；可点右侧「载入到全局表单」或「应用到全局默认」";
        renderSide();
      });
    } else {
      const curKey = $("#oTarget") ? $("#oTarget").value : "";
      box.innerHTML = targetsCache.length
        ? targetsCache.map(t => {
            const key = `${t.target_type}:${t.target_id}`;
            const isGroup = t.target_type === "group";
            const av = isGroup ? gAvatar(t.target_id) : "";
            const cur = activeTab === "override" && curKey === key;
            return `<div class="card ${cur ? "active" : ""}" data-tkey="${escHtml(key)}">
              <div class="thumb">${av ? `<img src="${av}" alt="" onerror="this.classList.add('hidden')"><span class="none">群</span>` : `<span class="none">我</span>`}</div>
              <div class="card-body">
                <div class="t"><b>${escHtml(t.name)}</b></div>
                <div class="m"><span class="src-tag">${escHtml(t.target_type)}</span><span class="src-name">${isGroup ? escHtml(t.target_id) : "我"}</span><span class="time">${isGroup ? gCount(t.member_count) : ""}</span></div>
                <div class="m2"><span>已收 ${t.delivered_records || 0} 条</span>${t.last_delivered_at ? `<span>· 最近 ${escHtml(t.last_delivered_at)}</span>` : ""}</div>
              </div>
            </div>`;
          }).join("")
        : `<div class="empty-state compact"><span class="empty-mark"></span><p>还没有投递目标</p></div>`;
      box.querySelectorAll(".card[data-tkey]").forEach(el => el.onclick = () => {
        if (activeTab !== "override") return;
        const sel = $("#oTarget");
        if (sel && [...sel.options].some(o => o.value === el.dataset.tkey)) {
          sel.value = el.dataset.tkey;
          renderTargetInfo();
          $("#oLoad").click();
          renderSide();
        }
      });
    }
    box.scrollTop = top;
  }

  function switchTab(t) {
    activeTab = t;
    document.querySelectorAll("#tTabs .seg").forEach(x => x.classList.toggle("active", x.dataset.tab === t));
    document.querySelectorAll(".t-view").forEach(v => v.classList.toggle("hidden", v.dataset.view !== t));
    const hint = $("#sideHint");
    if (hint) hint.textContent = TAB_HINTS[t] || "";
    renderSide();
    const d = $("#tDetail");
    if (d) d.scrollTop = 0;
  }

  function initResizer() {
    const handle = $("#resizer");
    const layout = $(".layout");
    if (!handle || !layout) return;
    const MIN = 320, MAX = 820, DEFAULT = 400;
    const saved = parseInt(localStorage.getItem("qqfeed.sideW") || "", 10);
    if (saved >= MIN && saved <= MAX) layout.style.setProperty("--side-w", saved + "px");
    let dragging = false, startX = 0, startW = 0;
    handle.addEventListener("mousedown", (e) => {
      dragging = true;
      startX = e.clientX;
      startW = $(".sidebar").getBoundingClientRect().width;
      handle.classList.add("drag");
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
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
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      const w = parseInt(getComputedStyle(layout).getPropertyValue("--side-w"), 10);
      if (w) localStorage.setItem("qqfeed.sideW", String(w));
    });
    handle.addEventListener("dblclick", () => {
      layout.style.setProperty("--side-w", DEFAULT + "px");
      localStorage.removeItem("qqfeed.sideW");
    });
  }

  document.querySelectorAll("#tTabs .seg").forEach(b => b.onclick = () => switchTab(b.dataset.tab));
  const reloadBtn = $("#btnReload");
  if (reloadBtn) reloadBtn.onclick = async () => {
    try { await loadGlobal(); await loadTargets(); renderSide(); }
    catch (e) { alert(e.message); }
  };
  initResizer();

  (async () => { await loadGlobal(); await loadTargets(); switchTab("global"); })().catch(e => alert(e.message));
})();
