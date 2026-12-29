(() => {
  const $ = s => document.querySelector(s);
  let state = null, channels = [], jobs = [], pool = [], poolCands = [];
  let tab = "channels", selectedCh = null, selectedAcct = null, query = "", poolPickVal = "";
  let acctDetail = null, acctDetailUin = null, acctLoading = false, selectedPool = null;
  let selectedJob = null, acctMenuSig = "", schedEdit = null;
  let lastOverdueSig = null, firstOverdueState = true;
  const EXP_ACCT_KEY = "qqfeed.expand.account";
  let curAcct = "";
  try { curAcct = localStorage.getItem(EXP_ACCT_KEY) || ""; } catch (e) { curAcct = ""; }

  function withAcct(path) {
    if (!curAcct) return path;
    return path + (path.includes("?") ? "&" : "?") + "account=" + encodeURIComponent(curAcct);
  }
  const accountsAll = () => ((state && state.accounts) || []);
  const curAccount = () => accountsAll().find(a => String(a.uin) === String(curAcct)) || null;
  let timer = null;

  async function api(path, opts = {}) {
    const { body, ...rest } = opts;
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...rest,
      body: body ? JSON.stringify(body) : undefined,
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || j.ok === false) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  /* 右侧提醒抽屉：顶部「提醒」按钮打开，关闭按钮/遮罩/Esc 关闭 */
  function initSideDrawer() {
    const d = $("#exp-side-drawer");
    const btn = $("#exp-btn-notices");
    if (!d) return;
    const open = () => d.classList.remove("hidden");
    const close = () => d.classList.add("hidden");
    if (btn) btn.onclick = open;
    const pill = $("#exp-overdue-pill");
    if (pill) pill.onclick = open;
    const cl = $("#exp-side-drawer-close");
    if (cl) cl.onclick = close;
    d.addEventListener("click", (e) => { if (e.target === d) close(); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !d.classList.contains("hidden")) close();
    });
  }
  const fmtTime = s => s ? String(s).slice(5, 16) : "-";
  const appendTrafficPreview = (text, extra) => {
    let base = String(text || "").replace(/\s+$/, "");
    extra = String(extra || "").trim();
    if (!extra) return base;
    if (base.endsWith(extra)) return base;
    if (base.length + 1 + extra.length > 1000) {
      base = base.slice(0, Math.max(0, 1000 - extra.length - 1)).replace(/\s+$/, "");
    }
    return (base ? base + "\n" : "") + extra;
  };
  const TRAFFIC_NONE = "__none__";
  const globalTraffic = () => String((state && state.schedule && state.schedule.traffic_text) || "").trim();
  const defaultTraffic = () => String((state && state.schedule && state.schedule.traffic_default) || "").trim();
  const jobTraffic = j => {
    const raw = String((j && j.extra_text) || "").trim();
    if (raw === TRAFFIC_NONE) return "";
    return raw || globalTraffic();
  };
  const mergeJobResult = (jid, r) => {
    const jb = r && r.job;
    if (!jb || !state) return;
    const list = (state.schedule && state.schedule.scheduled) || [];
    const idx = list.findIndex(x => String(x.id) === String(jid));
    if (idx >= 0) list[idx] = Object.assign({}, list[idx], jb);
    const jdx = jobs.findIndex(x => String(x.id) === String(jid));
    if (jdx >= 0) jobs[jdx] = Object.assign({}, jobs[jdx], jb);
    if (schedEdit && String(schedEdit.jobId) === String(jid)) {
      const merged = idx >= 0 ? list[idx] : jb;
      schedEdit.preset_text = jobTraffic(merged);
      schedEdit.presetDirty = false;
    }
  };
  const mergeTrafficResult = (r) => {
    const rs = r && r.schedule;
    if (!rs || !state || !state.schedule) return;
    state.schedule.traffic_text = rs.traffic_text || "";
    if (rs.traffic_default !== undefined) state.schedule.traffic_default = rs.traffic_default;
    if (rs.traffic_applied !== undefined) state.schedule.traffic_applied = rs.traffic_applied;
    const map = {};
    (rs.scheduled || []).forEach(x => { map[String(x.id)] = x.extra_text; });
    (state.schedule.scheduled || []).forEach(x => {
      if (Object.prototype.hasOwnProperty.call(map, String(x.id))) x.extra_text = map[String(x.id)];
    });
  };
  const toLocalInput = s => s ? String(s).trim().replace(" ", "T").slice(0, 16) : "";
  const defaultReschedAt = () => {
    const d = new Date(Date.now() + 10 * 60000);
    const p = n => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  };
  const qlogo = gn => `https://p.qlogo.cn/gh/${encodeURIComponent(gn)}/${encodeURIComponent(gn)}/100`;
  const channelAvatar = c => (c && c.icon) ? c.icon : (c ? qlogo(c.guild_number || c.gn || "") : "");
  const acctLabelOf = uin => {
    const a = accountsAll().find(x => String(x.uin) === String(uin));
    return a ? `${a.name || a.uin}` : String(uin || "");
  };
  const avatarStackHTML = (rows, max = 4) => {
    const list = (rows || []).slice(0, max);
    const extra = (rows || []).length - list.length;
    const tip = (rows || []).map(a => `${a.name || a.uin}(${a.uin})`).join(" / ");
    return `<span class="avatar-stack"${tip ? ` title="${esc(tip)}"` : ""}>`
      + list.map(a => `<img class="avatar" src="/api/avatar?uin=${encodeURIComponent(a.uin)}" alt="" decoding="async" title="${esc((a.name || a.uin) + " · " + a.uin)}">`).join("")
      + (extra > 0 ? `<span class="avatar-more">+${extra}</span>` : "") + `</span>`;
  };

  function toast(msg, err) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = msg;
    el.className = "toast" + (err ? " err" : "");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  /* ---------------- 分栏拖拽（与发布台同一套） ---------------- */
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

  /* ---------------- 数据过滤 ---------------- */
  const match = (...parts) => {
    if (!query) return true;
    const hay = parts.filter(Boolean).join(" ").toLowerCase();
    return hay.includes(query);
  };
  const sortedChannels = () => channels.slice().sort((a, b) => (b.score || 0) - (a.score || 0));
  const filteredChannels = () => sortedChannels().filter(c =>
    match(c.name, c.guild_number, c.source_keyword, c.description));
  const filteredPool = () => pool.filter(p =>
    match("#" + p.id, p.text, p.title, p.author, p.source_guild, p.status));
  const filteredJobs = (gn) => jobs.filter(j =>
    (!gn || String(j.guild_number) === String(gn)) &&
    match("#" + j.post_id, j.post_title, j.post_text, j.guild_name, j.guild_number, j.account_uin, j.status));

  /* ---------------- 状态 ---------------- */
  function renderState() {
    const s = state;
    if (!s) return;
    const tag = $("#enabledTag");
    tag.textContent = s.enabled ? (s.paused ? "已暂停" : "扩展运行中") : "扩展已关闭";
    tag.className = "status-pill " + (s.enabled && !s.paused ? "ok" : "bad");
    const tb = $("#btnToggle");
    tb.textContent = s.enabled ? "暂停扩展" : "开启扩展";
    tb.title = s.enabled ? "暂停扩展（自动发现/自动排期/自动发布）" : "开启扩展";
    tb.className = s.enabled ? "btn warn small" : "btn primary small";
    const task = s.status || {};
    const taskBusy = !!(task.running || task.paused);
    const btnDisc = $("#btnDiscover"), btnJoin = $("#btnJoin");
    if (btnDisc) {
      btnDisc.disabled = taskBusy;
      btnDisc.textContent = task.paused ? "已暂停…" : (task.running ? "发现中…" : "发现并加入");
    }
    if (btnJoin) btnJoin.disabled = taskBusy;
    const btnPauseTask = $("#btnPauseTask");
    if (btnPauseTask) {
      btnPauseTask.textContent = task.paused ? "继续" : "暂停";
      btnPauseTask.className = (!taskBusy ? "hidden " : "")
        + (task.paused ? "btn primary small" : "btn ghost small");
    }
    const progBox = $("#taskProgress"), progBar = $("#taskProgressBar"), progTxt = $("#taskProgressText");
    if (progBox && progBar && progTxt) {
      if (taskBusy) {
        progBox.classList.remove("hidden");
        const pct = Math.max(0, Math.min(100, Math.round(Number(task.progress || 0))));
        progBar.value = pct;
        const phaseNames = {
          discover: "搜索频道", filter: "筛选候选", save: "写入候选",
          discover_done: "发现完成", join: "自动加入", join_done: "完成",
          discover_error: "发现失败", join_error: "加入失败", task_error: "任务失败",
          publish_manual: "手动发布",
        };
        const phase = phaseNames[task.phase] || task.phase || "处理中";
        const bits = [];
        bits.push(task.paused ? "已暂停（当前步骤完成后停住）" : "进行中");
        bits.push(phase);
        if (task.current_keyword) bits.push(`搜索「${task.current_keyword}」${task.keyword_index || 0}/${task.keyword_total || "?"}`);
        else if (task.keyword_total) bits.push(`关键词 ${task.keyword_index || 0}/${task.keyword_total}`);
        if (task.page && task.current_keyword) bits.push(`第 ${task.page}/${task.pages || "?"} 页`);
        if (task.total) bits.push(`频道 ${task.index || 0}/${task.total}${task.current_channel ? " · " + task.current_channel : ""}`);
        if (task.scanned) bits.push(`扫描 ${task.scanned}`);
        if (task.matched) bits.push(`达标 ${task.matched}`);
        if (task.saved) bits.push(`入库 ${task.saved}`);
        if (task.joined) bits.push(`加入 ${task.joined}`);
        if (task.failed) bits.push(`失败 ${task.failed}`);
        if (task.skipped) bits.push(`跳过 ${task.skipped}`);
        bits.push(`${pct}%`);
        progTxt.textContent = bits.join(" · ");
      } else {
        progBox.classList.add("hidden");
      }
    }
    /* ---------------- 顶栏发布概况 / 未发布预警（仿发布台） ---------------- */
    const ov = s.overview || {};
    const setText = (sel, val) => { const el = $(sel); if (el) el.textContent = val; };
    const ovAccs = ov.accounts || [];
    const enN2 = ovAccs.length;
    const badLogin = ovAccs.filter(a => a.login_ok === false);
    const pausedAccs = ovAccs.filter(a => a.paused);
    const proxyBadAccs = ovAccs.filter(a => a.proxy_ok === false);
    const authSoonAccs = ovAccs.filter(a => a.login_ok !== false && Number(a.auth_hours_left) > 0
      && Number(a.auth_hours_left) <= Number(ov.auth_warn_hours || 12));
    const okAccs = ovAccs.filter(a => a.login_ok !== false && !a.paused && a.proxy_ok !== false);
    const pubN = Number(ov.today_published || 0);
    const quotaN = Number(ov.today_quota || 0);
    const schedN = Number(ov.scheduled_count || 0);
    const invTargetN = Number(ov.inventory_target || 0);
    setText("#exp-today", pubN);
    setText("#exp-quota", quotaN || "—");
    const pillToday = $("#exp-today-pill");
    if (pillToday) {
      pillToday.title = `今日扩展已发布 ${pubN} / 每日额度 ${quotaN} 条 · 今日已排 ${ov.today_scheduled || 0} 条 · 剩余额度 ${ov.today_remaining ?? Math.max(0, quotaN - pubN)} 条`;
      pillToday.className = "status-pill" + (quotaN && pubN >= quotaN ? " ok" : "");
    }
    setText("#exp-sched-count", schedN);
    setText("#exp-sched-target", invTargetN);
    const pillSched = $("#exp-sched-pill");
    if (pillSched) {
      pillSched.title = `待发排期 ${schedN} / 库存目标 ${invTargetN} 条（${ov.inventory_days || 0} 天 × ${ov.daily_total || 0} 条/天）· 共享已通过可分配 ${ov.pool_available || 0} 条`;
      pillSched.className = "status-pill" + (invTargetN && schedN >= invTargetN ? " ok" : (enN2 && schedN === 0 ? " bad" : ""));
    }
    setText("#exp-next-at", ov.next_at ? String(ov.next_at).slice(11, 16) : "—");
    const pillNext = $("#exp-next-pill");
    if (pillNext) {
      const nj = ov.next_job;
      pillNext.title = nj ? `下一条排期：${nj.scheduled_at} · ${nj.guild_name || nj.guild_number} · 账号 ${nj.account_uin} · 帖子 #${nj.post_id}` : "暂无待发排期";
    }
    const odList = ov.overdue_jobs || [];
    const odN = Number(ov.overdue_count ?? odList.length);
    setText("#exp-overdue-count", odN);
    const pillOd = $("#exp-overdue-pill");
    if (pillOd) {
      pillOd.className = "status-pill clickable" + (odN ? " bad" : " ok");
      pillOd.title = odN
        ? `${odN} 条未发布预警：到点未发/重试中 ${ov.overdue_time_count ?? odN} 条、失败 ${ov.failed_count || 0} 条（点击查看第一条）`
        : "没有未发布预警";
      pillOd.onclick = () => { const first = odList[0]; if (first) jumpToJob(first.id, first.status); };
    }
    const avBox2 = $("#exp-login-avatars");
    if (avBox2) avBox2.innerHTML = avatarStackHTML(ovAccs);
    const lb2 = $("#exp-login-badge");
    if (lb2) {
      lb2.textContent = !enN2 ? "未配置账号"
        : (badLogin.length ? `${okAccs.length}/${enN2} 可用 · ${badLogin.length} 掉线`
          : (pausedAccs.length ? `${okAccs.length}/${enN2} 可用 · ${pausedAccs.length} 暂停`
            : (proxyBadAccs.length ? `${okAccs.length}/${enN2} 可用 · ${proxyBadAccs.length} 代理异常`
              : `账号 ${okAccs.length}/${enN2} 可用`)));
    }
    const pillLogin2 = $("#exp-login-pill");
    if (pillLogin2) {
      pillLogin2.className = "status-pill account-summary"
        + (enN2 && okAccs.length === enN2 ? " ok" : ((badLogin.length || proxyBadAccs.length || (enN2 && !okAccs.length)) ? " bad" : ""));
      pillLogin2.title = ovAccs.map(a => `${a.name}(${a.uin}) ${a.login_ok === false ? "掉线" : (a.paused ? "暂停" : (a.proxy_ok === false ? "代理异常" : "可用"))}${a.auth_hours_left ? " 票据剩" + a.auth_hours_left + "h" : ""}`).join(" / ");
    }
    const expBanner = $("#exp-banner");
    let hasBanner = false;
    if (expBanner) {
      let bt = "", be = false, bw = false;
      const namesOf = arr => arr.map(a => `${a.name}(${a.uin})`).join("、");
      if (pausedAccs.length) {
        bt = `⛔ ${pausedAccs.length} 个账号扩展暂停中：` + pausedAccs.map(a =>
          `${a.name}(${a.uin})${a.paused_reason ? " · " + a.paused_reason : ""}${a.paused_until_text ? "（至 " + a.paused_until_text + "）" : ""}`).join("；")
          + "。暂停期间不排期、不发布。";
        be = true;
      } else if (badLogin.length) {
        bt = badLogin.length === enN2
          ? `⚠ 所有扩展账号都未登录：${namesOf(badLogin)}。排期不会丢，在发布台「账号」里扫码后自动恢复。`
          : `⚠ ${badLogin.length} 个扩展账号掉线：${namesOf(badLogin)}。可用额度剩 ${okAccs.length * Number(ov.per_account_day || 0)} 条。`;
        be = true;
      } else if (proxyBadAccs.length) {
        bt = `⚠ ${proxyBadAccs.length} 个账号代理不可用：${namesOf(proxyBadAccs)}。对应账号不会排期、不会发布。`;
        be = true;
      } else if (authSoonAccs.length) {
        const hMin = Math.min(...authSoonAccs.map(a => Number(a.auth_hours_left) || 0));
        bt = `⏳ ${namesOf(authSoonAccs)} 的登录票据将在 ${hMin} 小时后过期（pd.qq.com 固定 48 小时），请在发布台扫码续期。`;
        bw = true;
      } else if (!s.enabled) {
        bt = "扩展已关闭：自动发现、自动排期与自动发布均已停止。";
        bw = true;
      } else if (s.paused) {
        bt = "已暂停扩展：到点的排期不会自动发布，排期保持不动。";
        bw = true;
      } else if (ov.schedule_enabled === false) {
        bt = "自动排期已暂停：不会自动补排期；手动「立即发布」仍可用。";
        bw = true;
      } else if (s.status && s.status.paused) {
        bt = "发现并加入任务已暂停，点上方「继续」恢复。";
        bw = true;
      } else if (ov.last_schedule && ov.last_schedule.ok === false) {
        bt = "上次自动排期失败：" + String(ov.last_schedule.error || "未知错误").slice(0, 160);
        bw = true;
      } else if (enN2 && !schedN) {
        bt = "待发排期为 0，库存为空：到「排期」页点「一键排期」补充库存。";
        bw = true;
      } else if (enN2 && !okAccs.length) {
        bt = "没有可用扩展账号（账号需启用、已登录、未暂停、代理可用）。";
        be = true;
      }
      if (bt) {
        hasBanner = true;
        expBanner.innerHTML = `<span>${esc(bt)}</span>`;
        expBanner.className = "banner" + (be ? " err" : (bw ? " warn" : ""));
      } else {
        expBanner.textContent = "";
        expBanner.className = "banner hidden";
      }
    }
    const ovCard = $("#exp-overview-card");
    if (ovCard) {
      if (ov.today !== undefined) {
        ovCard.classList.remove("hidden");
        const nextT = ov.next_at ? fmtTime(ov.next_at) : "无";
        const lastT = ov.last_published_at ? fmtTime(ov.last_published_at) : "无";
        const lp = ov.last_published;
        setText("#exp-overview-text",
          `今日已发 ${pubN}/${quotaN || "—"} 条 · 今日已排 ${ov.today_scheduled || 0} 条 · 待发排期 ${schedN}/${invTargetN} 条（${ov.inventory_days || 0} 天）`
          + ` · 共享已通过可分配 ${ov.pool_available || 0} 条 · 下次 ${nextT} · 最近发布 ${lastT}`);
        const exBits = [
          `已加入频道 ${ov.joined_channels || 0}`,
          `候选 ${ov.candidate_channels || 0}`,
          `今日新加入 ${ov.today_joined || 0}`,
          `账号可用 ${okAccs.length}/${enN2}`,
          `未发预警 ${odN} 条（到点/重试 ${ov.overdue_time_count || 0} · 失败 ${ov.failed_count || 0}）`,
        ];
        if (lp) exBits.push(`最近发布：${lp.guild_name || lp.guild_number} · 帖子 #${lp.post_id}`);
        if (ov.last_schedule && ov.last_schedule.at) {
          exBits.push(`上次排期 ${fmtTime(ov.last_schedule.at)} 新增${ov.last_schedule.created || 0} 保留${ov.last_schedule.kept || 0}${ov.last_schedule.trimmed ? " 回收" + ov.last_schedule.trimmed : ""}`);
        }
        const oex = $("#exp-overview-extra");
        if (oex) oex.textContent = exBits.join(" ｜ ");
      } else {
        ovCard.classList.add("hidden");
      }
    }
    const oda = $("#exp-overdue-alert");
    if (oda) {
      if (odList.length) {
        const shownOd = odList.slice(0, 8);
        oda.classList.remove("hidden");
        oda.innerHTML = `<div class="od-head">⏰ ${odN} 条扩展排期未正常发布（到点超过 ${ov.overdue_grace_seconds || 180} 秒 / 重试中 / 失败）</div>`
          + `<div class="od-list">` + shownOd.map(j => {
            const kindTxt = j.kind === "failed" ? "失败" : (j.kind === "retrying" ? "重试中" : (j.kind === "publishing" ? "发布中" : "超时未发"));
            const err = (j.last_error || "").split("\n")[0].slice(0, 110)
              || (j.kind === "failed" ? "发布失败" : (j.kind === "retrying" ? "上次发布失败，等待重试" : "已到排期时间，尚未发布"));
            return `<button type="button" class="od-item" data-od-job="${j.id}" data-od-status="${esc(j.status)}">`
              + `<b>#${j.id}</b><span>${esc(kindTxt)}</span><span>帖子 #${j.post_id}</span>`
              + `<span>排期 ${esc(fmtTime(j.scheduled_at))}</span>`
              + `<span>${esc(j.guild_name || j.guild_number)}</span>`
              + `<span>账号 ${esc(acctLabelOf(j.account_uin))}</span>`
              + `<span class="od-err">${esc(err)}</span></button>`;
          }).join("")
          + (odList.length > 8 ? `<span class="od-more">还有 ${odList.length - 8} 条未显示…</span>` : "")
          + `</div>`;
        oda.querySelectorAll("[data-od-job]").forEach(b => {
          b.onclick = () => jumpToJob(+b.dataset.odJob, b.dataset.odStatus);
        });
      } else {
        oda.classList.add("hidden");
        oda.innerHTML = "";
      }
      const sig = odList.map(j => `${j.id}:${j.status}:${j.kind}`).join(",");
      if (sig !== lastOverdueSig) {
        const prev = new Set((lastOverdueSig || "").split(",").filter(Boolean).map(x => x.split(":")[0]));
        const newly = odList.filter(j => !prev.has(String(j.id)));
        if (!firstOverdueState && newly.length) {
          toast(`⚠ ${newly.length} 条扩展排期未正常发布！`, true);
          try {
            if ("Notification" in window && Notification.permission === "granted") {
              new Notification("QQ频道扩展 · 未发布预警", {
                body: newly.slice(0, 3).map(j => `#${j.id} ${j.scheduled_at || ""} ${j.kind === "failed" ? "失败" : "未发布"}`).join("\n"),
              });
            }
          } catch (e) { /* ignore */ }
        }
        lastOverdueSig = sig;
      }
    }
    document.title = (odN ? `⚠ ${odN} 条未发预警 · ` : "")
      + (badLogin.length ? `⚠ ${badLogin.length} 个账号掉线 · ` : "") + "频道扩展 · QQ频道发布台";
    const noticeN = odN + (hasBanner ? 1 : 0);
    const ncnt = $("#exp-notice-count");
    if (ncnt) ncnt.textContent = noticeN;
    const nbtn = $("#exp-btn-notices");
    if (nbtn) nbtn.classList.toggle("has-alert", noticeN > 0);
    firstOverdueState = false;

    const sl = $("#statusLine");
    if (sl) sl.textContent = statusText();
    $("#c-ch").textContent = channels.length;
    $("#c-sched").textContent = (s.schedule && s.schedule.scheduled_count) || 0;
    $("#c-pub").textContent = jobs.filter(j => j.status === "published").length;
    $("#c-pool").textContent = pool.length;
    $("#c-acct").textContent = (s.accounts || []).length;
    $("#c-jobs").textContent = jobs.length;
  }

  function statCards() {
    const st = (state && state.stats) || {};
    const cards = [
      ["已发现频道", st.channels || 0],
      ["候选", st.candidate || 0],
      ["已加入频道", st.joined_channels || 0],
      ["账号进群次数", st.memberships || 0],
      ["待发布", st.scheduled || 0],
      ["已发布", st.published || 0],
      ["失败", st.failed || 0],
      ["拉黑/拦截", st.blocked || 0],
      ["已通过", st.pool || 0],
    ];
    return cards.map(([k, v]) => `<div class="stat">${esc(k)}<b>${v}</b></div>`).join("");
  }

  function statusText() {
    const status = (state && state.status) || {};
    const last = status.last ? JSON.stringify(status.last) : "";
    const stateTxt = status.paused ? "已暂停" : (status.running ? "运行中…" : "空闲");
    let p = "";
    if (status.running || status.paused) {
      p = [status.phase || "", status.current_keyword ? `搜索「${status.current_keyword}」` : "",
        status.current_channel ? `频道 ${status.current_channel}` : "",
        status.detail || "", `${Math.round(Number(status.progress || 0))}%`].filter(Boolean).join(" · ");
    }
    const ov = (state && state.overview) || {};
    return `${stateTxt} ${p || status.phase || ""} ${status.error ? "错误：" + status.error : ""} ` +
      `${last ? "· " + last.slice(0, 180) : ""} · 上次发现：${(state && state.last_discover_at) || "无"}` +
      ` · 今日扩展 ${ov.today_published || 0}/${ov.today_quota || 0} · 预警 ${ov.overdue_count || 0}`;
  }

  /* ---------------- 左栏列表 ---------------- */
  function channelCard(c) {
    const gn = c.guild_number;
    const av = esc((c.icon) ? c.icon : qlogo(gn));
    const dot = c.disabled ? "rejected" : (c.status === "joined" ? "published" : (c.status === "blocked" ? "failed" : "pending"));
    const stCls = c.status === "joined" ? "ok" : (c.status === "blocked" ? "bad" : "warn");
    return `<div class="card ${selectedCh === gn ? "active" : ""}" data-gn="${esc(gn)}">
      <div class="thumb"><img src="${av}" loading="lazy" alt="" onerror="this.classList.add('hidden')"><span class="none">频道</span></div>
      <div class="card-body">
        <div class="t"><b>${esc(c.name || gn)}</b></div>
        <div class="m"><span class="src-tag">${esc(c.status || "-")}</span><span class="src-name">${esc(gn)}</span><span class="time">${c.member_count || 0} 人</span></div>
        <div class="m2"><span class="author">评分 ${c.score || 0}</span><span>· ${esc(c.source_keyword || "无关键词")}</span>${c.disabled ? '<span class="badge bad">禁用</span>' : ""}</div>
      </div>
      <div class="card-actions">
        <span class="dot ${dot}"></span>
        <button class="btn ghost small" data-toggle-ch="${esc(gn)}" data-dis="${c.disabled ? 0 : 1}" title="${c.disabled ? "恢复频道" : "禁用频道"}">${c.disabled ? "恢复" : "禁用"}</button>
        <button class="btn danger small" data-del-ch="${esc(gn)}" data-name="${esc(c.name || gn)}" title="彻底删除频道">删除</button>
      </div>
    </div>`;
  }

  function poolCard(p) {
    const thumb = p.thumb_url
      ? `<img src="${esc(p.thumb_url)}" loading="lazy" alt="">`
      : `<span class="none">无图</span>`;
    const stCls = (p.status === "published" || p.status === "scheduled") ? "ok" : "warn";
    const active = String(selectedPool || "") === String(p.id);
    return `<div class="card clickable ${active ? "active" : ""}" data-pid="${p.id}">
      <div class="thumb">${thumb}</div>
      <div class="card-body">
        <div class="t"><b>#${p.id}</b> ${esc((p.text || p.title || "").slice(0, 36))}</div>
        <div class="m"><span class="badge ${stCls}">${esc(p.status)}</span>${p.violation ? '<span class="badge bad" title="平台判定违规">违规</span>' : ''}<span class="src-name">${esc(p.author || "未知作者")}</span><span class="time">${p.image_count || 0} 图</span></div>
        <div class="m2"><span>${esc(p.source_guild || "")}</span></div>
      </div>
    </div>`;
  }

  function acctCard(a) {
    const av = `/api/avatar?uin=${encodeURIComponent(a.uin)}`;
    const active = String(curAcct || "") === String(a.uin);
    return `<div class="card clickable ${active ? "active" : ""}" data-uin="${esc(a.uin)}">
      <div class="thumb"><img src="${av}" loading="lazy" alt="" onerror="this.classList.add('hidden')"><span class="none">号</span></div>
      <div class="card-body">
        <div class="t"><b>${esc(a.name || a.uin)}</b></div>
        <div class="m"><span class="badge ${a.login_ok ? "ok" : "bad"}">${a.login_ok ? "已登录" : "掉线"}</span><span class="time">${esc(a.uin)}</span></div>
        <div class="m2"><span>主 ${a.main_day || 0}/${a.max_per_day || 0}</span><span>· 扩 ${a.expand_planned_day || 0}/${a.max_posts_per_day || 0}</span>${a.paused ? '<span class="badge bad">暂停</span>' : ""}</div>
      </div>
    </div>`;
  }

  function jobCard(j) {
    const stCls = j.status === "published" ? "ok" : (j.status === "failed" ? "bad" : "warn");
    const active = String(selectedJob || "") === String(j.id);
    const thumb = j.thumb_url
      ? `<img src="${esc(j.thumb_url)}" loading="lazy" alt="" onerror="this.classList.add('hidden')"><span class="none">#${j.id}</span>`
      : `<span class="none">#${j.id}</span>`;
    const pubBtn = j.status === "scheduled"
      ? `<div class="card-actions"><button type="button" class="btn ghost small" data-preset-jid="${j.id}" title="应用当前全局预设文案到这条排期">应用预设</button><button type="button" class="btn primary small" data-pub-jid="${j.id}" title="跳过排期时间，立即发布到对应频道">立即发布</button></div>`
      : (j.status === "published"
        ? `<div class="card-actions"><button type="button" class="btn ghost small" data-open-resched="${j.id}" title="打开并设置重新排期时间">重新排期</button></div>`
        : "");
    return `<div class="card clickable ${active ? "active" : ""}" data-jid="${j.id}">
      <div class="thumb">${thumb}</div>
      <div class="card-body">
        <div class="t"><b>#${j.post_id}</b> ${esc((j.post_title || j.post_text || "").slice(0, 34))}</div>
        <div class="m"><span class="badge ${stCls}">${esc(j.status)}</span>${j.violation ? '<span class="badge bad" title="平台判定违规">违规</span>' : ''}<span class="src-name">${esc(j.guild_name || j.guild_number)}</span></div>
        <div class="m2"><span>${esc(j.account_uin || "")}</span><span>· ${esc(fmtTime(j.published_at || j.scheduled_at || j.created_at))}</span></div>
      </div>${pubBtn}
    </div>`;
  }

  function jumpToJob(id, status) {
    selectedJob = +id; schedEdit = null;
    tab = (status === "scheduled") ? "schedule" : "jobs";
    document.querySelectorAll("#expTabs .seg").forEach(x => {
      x.classList.toggle("active", x.dataset.tab === tab);
    });
    renderAll();
    const dt = $("#expDetail");
    if (dt) dt.scrollTop = 0;
    const box = $("#expList");
    const card = box && box.querySelector(`.card[data-jid="${id}"]`);
    if (card && card.scrollIntoView) card.scrollIntoView({ block: "center" });
  }

  async function publishJobNow(jid) {
    if (!confirm(`立即发布排期 #${jid}？\n\n会跳过排期时间，按当前账号/频道立即发布。`)) return;
    try {
      await api(`/api/expand/schedule/job/${jid}/publish_now`, { method: "POST", body: {}, keepalive: true });
      toast(`已开始立即发布 #${jid}`);
      selectedJob = null; schedEdit = null;
      await refresh();
    } catch (e) { toast("立即发布失败：" + e.message, true); }
  }

  async function applyPresetToJob(jid) {
    const preset = globalTraffic() || defaultTraffic();
    if (!preset) { toast("预设文案为空，请先到排期设置里填写", true); return; }
    try {
      const r = await api(`/api/expand/schedule/job/${jid}/update`, {
        method: "POST", body: { extra_text: preset },
      });
      mergeJobResult(jid, r);
      renderAll();
      toast(`已把预设文案应用到排期 #${jid}`);
      refresh();
    } catch (e) { toast("应用预设失败：" + e.message, true); }
  }

  function bindPublishNow(root) {
    root.querySelectorAll("[data-pub-jid]").forEach(b => {
      b.onclick = (e) => {
        e.preventDefault(); e.stopPropagation();
        publishJobNow(b.dataset.pubJid);
      };
    });
    root.querySelectorAll("[data-preset-jid]").forEach(b => {
      b.onclick = (e) => {
        e.preventDefault(); e.stopPropagation();
        applyPresetToJob(b.dataset.presetJid);
      };
    });
  }

  function sideEmpty(text) {
    return `<div class="empty-state compact"><span class="empty-mark"></span><p>${esc(text)}</p></div>`;
  }

  function renderSide() {
    const box = $("#expList");
    if (!box) return;
    const top = box.scrollTop;
    if (tab === "channels") {
      const rows = filteredChannels();
      box.innerHTML = rows.length ? rows.map(channelCard).join("")
        : sideEmpty(query ? "没有匹配的频道" : "还没有发现频道，点上方「立即发现并加入」");
      box.querySelectorAll(".card[data-gn]").forEach(el => el.onclick = () => {
        selectedCh = el.dataset.gn;
        renderAll();
      });
      bindChannelButtons(box);
    } else if (tab === "schedule") {
      const rows = ((state && state.schedule && state.schedule.scheduled) || [])
        .slice().sort((a, b) => String(a.scheduled_at || "").localeCompare(String(b.scheduled_at || "")))
        .filter(j => match("#" + j.post_id, j.post_title, j.post_text, j.guild_name, j.guild_number, j.account_uin, j.status));
      box.innerHTML = rows.length ? rows.map(jobCard).join("")
        : sideEmpty("暂无排期任务，点右侧「立即排期」生成");
      box.querySelectorAll(".card[data-jid]").forEach(el => el.onclick = () => {
        selectedJob = +el.dataset.jid; schedEdit = null; renderAll();
      });
      bindPublishNow(box);
    } else if (tab === "published") {
      const rows = filteredJobs().filter(j => j.status === "published")
        .sort((a, b) => String(b.published_at || "").localeCompare(String(a.published_at || "")));
      if (rows.length && !rows.some(j => String(j.id) === String(selectedJob))) selectedJob = rows[0].id;
      box.innerHTML = rows.length ? rows.map(jobCard).join("")
        : sideEmpty(query ? "没有匹配的已发布帖子" : "暂无已发布帖子");
      box.querySelectorAll(".card[data-jid]").forEach(el => el.onclick = () => {
        selectedJob = +el.dataset.jid; renderAll();
      });
      box.querySelectorAll("[data-open-resched]").forEach(b => b.onclick = (e) => {
        e.preventDefault(); e.stopPropagation();
        selectedJob = +b.dataset.openResched;
        renderAll();
        const inp = document.querySelector("#rsAt");
        if (inp) { inp.focus(); if (inp.scrollIntoView) inp.scrollIntoView({ block: "center" }); }
      });
    } else if (tab === "pool") {
      const rows = filteredPool();
      if (rows.length && !rows.some(p => String(p.id) === String(selectedPool))) {
        selectedPool = rows[0].id;
      }
      box.innerHTML = rows.length ? rows.map(poolCard).join("")
        : sideEmpty(query ? "没有匹配的帖子" : "已通过为空");
      box.querySelectorAll(".card[data-pid]").forEach(el => el.onclick = () => {
        selectedPool = +el.dataset.pid;
        renderAll();
      });
    } else if (tab === "accounts") {
      const rows = accountsAll().filter(a => match(a.name, a.uin));
      box.innerHTML = rows.length ? rows.map(acctCard).join("") : sideEmpty("没有账号");
      box.querySelectorAll(".card[data-uin]").forEach(el => el.onclick = () => {
        switchAcct(el.dataset.uin);
      });
    } else {
      const rows = filteredJobs();
      if (rows.length && !rows.some(j => String(j.id) === String(selectedJob))) selectedJob = rows[0].id;
      box.innerHTML = rows.length ? rows.map(jobCard).join("")
        : sideEmpty(query ? "没有匹配的记录" : "暂无发布记录");
      box.querySelectorAll(".card[data-jid]").forEach(el => el.onclick = () => {
        selectedJob = +el.dataset.jid; renderAll();
      });
      bindPublishNow(box);
    }
    box.scrollTop = top;
  }

  /* ---------------- 右栏详情 ---------------- */
  function jobsTable(rows) {
    return `<table class="tbl">
      <thead><tr><th>#</th><th>帖子</th><th>频道</th><th>账号</th><th>状态</th><th>时间</th><th>错误/feed</th></tr></thead><tbody>` +
      (rows.length ? rows.map(j => `<tr>
        <td>${j.id}</td>
        <td>#${j.post_id} ${esc((j.post_title || j.post_text || "").slice(0, 24))}</td>
        <td>${esc(j.guild_name || j.guild_number)}<div class="muted">${esc(j.guild_number)}</div></td>
        <td>${esc(j.account_uin || "")}</td>
        <td><span class="badge ${j.status === "published" ? "ok" : (j.status === "failed" ? "bad" : "warn")}">${esc(j.status)}</span>${j.violation ? ' <span class="badge bad">违规</span>' : ''}
            <div class="muted">尝试 ${j.attempts || 0}</div></td>
        <td>${fmtTime(j.published_at || j.scheduled_at || j.created_at)}</td>
        <td>${j.violation ? `<span class="err-text">${esc((j.violation_reason || "平台判定违规").slice(0, 70))}</span>` : esc((j.target_feed_id || j.last_error || "").slice(0, 80))}</td>
      </tr>`).join("") : `<tr><td colspan="7" class="muted">暂无发布记录</td></tr>`) + `</tbody></table>`;
  }

  function poolTable(rows) {
    return `<table class="tbl" id="poolTbl">
      <thead><tr><th>帖子</th><th>主频道状态</th><th>图片</th><th>扩展已发</th><th>入池时间</th><th>操作</th></tr></thead><tbody>` +
      (rows.length ? rows.map(p => {
        const thumb = p.thumb_url
          ? `<img class="thumb-sm" src="${esc(p.thumb_url)}" loading="lazy" alt="">`
          : `<div class="thumb-sm"></div>`;
        const stCls = (p.status === "published" || p.status === "scheduled") ? "ok" : "warn";
        const used = p.expand_published
          ? `${p.expand_published} 次 / ${p.expand_channels} 个频道<div class="muted">${esc(fmtTime(p.last_expand_at))}</div>`
          : '<span class="muted">未发过</span>';
        return `<tr>
          <td><div class="cell-flex">${thumb}
            <div><b>#${p.id} ${esc((p.text || p.title || "").slice(0, 42))}</b>
              <div class="muted">${esc(p.author || "")}${p.source_guild ? " · " + esc(p.source_guild) : ""}</div>
              ${p.eligible ? "" : `<div class="err-text">${esc(p.ineligible_reason || "不可用")}</div>`}
            </div></div></td>
          <td><span class="badge ${stCls}">${esc(p.status)}</span></td>
          <td>${p.image_count || 0} 张</td>
          <td>${used}</td>
          <td>${fmtTime(p.added_at)}<div class="muted">${esc(p.added_by || "")}</div></td>
          <td><button class="btn small danger" data-pool-del="${p.id}">取消通过</button></td>
        </tr>`;
      }).join("") : `<tr><td colspan="6" class="muted">已通过为空：在发布台审核通过 / 发布成功的图文帖会自动进入已通过，也可以在上面从内容库选择。</td></tr>`) + `</tbody></table>`;
  }

  function acctTable() {
    const accounts = (state && state.accounts) || [];
    return `<table class="tbl" id="acctTbl">
      <thead><tr><th>账号</th><th>登录</th><th>今日加入</th><th>累计加入</th><th>今日扩展发布</th><th>状态</th></tr></thead><tbody>` +
      (accounts.length ? accounts.map(a => `<tr>
        <td>${esc(a.name)}<div class="muted">${esc(a.uin)}</div></td>
        <td>${a.login_ok ? '<span class="badge ok">已登录</span>' : '<span class="badge bad">掉线</span>'}
            <div class="muted">${a.auth_hours_left ? "票据剩 " + a.auth_hours_left + "h" : ""}</div></td>
        <td>${a.joined_today}/${a.max_join_per_day}</td>
        <td>${a.joined_total}</td>
        <td>${a.expand_today}/${a.max_posts_per_day}</td>
        <td>${a.paused ? `<span class="badge bad">暂停</span> <span class="muted">${esc(a.paused_reason)}</span>
              <button class="btn small" data-resume="${esc(a.uin)}">恢复</button>` : '<span class="badge ok">可用</span>'}</td>
      </tr>`).join("") : `<tr><td colspan="6" class="muted">没有账号</td></tr>`) + `</tbody></table>`;
  }

  function bindChannelButtons(root) {
    root.querySelectorAll("[data-toggle-ch]").forEach(b => {
      b.onclick = async (e) => {
        e.preventDefault(); e.stopPropagation();
        try {
          await api(`/api/expand/channels/${encodeURIComponent(b.dataset.toggleCh)}/toggle`, {
            method: "POST", body: { disabled: b.dataset.dis === "1" } });
          await refresh();
        } catch (err) { toast("操作失败：" + err.message, true); }
      };
    });
    root.querySelectorAll("[data-del-ch]").forEach(b => {
      b.onclick = async (e) => {
        e.preventDefault(); e.stopPropagation();
        const gn = b.dataset.delCh, name = b.dataset.name || gn;
        if (!confirm(`彻底删除频道「${name}」(${gn})？\n\n将同时删除该频道的账号加入记录和全部发布任务记录，\n且以后自动发现不会再把它加回来。`)) return;
        try {
          const delRes = await api(`/api/expand/channels/${encodeURIComponent(gn)}/delete`, {
            method: "POST", body: {}, keepalive: true });
          if (selectedCh === gn) selectedCh = null;
          const extra = (delRes.rejoined && delRes.rejoined.length)
            ? `；已给无频道账号补加入频道并重排库存` : "";
          toast(`已删除频道 ${gn}${extra}`);
          await refresh();
        } catch (err) { toast("删除失败：" + err.message, true); }
      };
    });
  }

  function scheduleJobDetail(j) {
    if (!schedEdit || String(schedEdit.jobId) !== String(j.id)) {
      schedEdit = {
        jobId: j.id,
        scheduled_at: j.scheduled_at || "",
        account_uin: j.account_uin || "",
        text: j.post_text || "",
        media_urls: (j.media_urls || []).slice(),
        preset_text: jobTraffic(j),
        presetDirty: false,
      };
    }
    const ch = channels.find(c => String(c.guild_number) === String(j.guild_number));
    const chAv = (ch && ch.icon) ? ch.icon : (j.guild_number ? qlogo(j.guild_number) : "");
    const joined = ((ch && ch.joined_by) || []).map(m => String(m.account_uin));
    if (j.account_uin && !joined.includes(String(j.account_uin))) joined.push(String(j.account_uin));
    if (!joined.length) joined.push(String(schedEdit.account_uin || ""));
    const acctOptions = joined.filter(Boolean).map(u =>
      `<option value="${esc(u)}" ${String(schedEdit.account_uin) === String(u) ? "selected" : ""}>${esc(acctLabelOf(u))}（${esc(u)}）</option>`
    ).join("");
    const imgs = schedEdit.media_urls || [];
    const media = imgs.length
      ? `<div class="sched-imgs">${imgs.map((u, i) => `<div class="sched-img">
          <a href="${esc(u)}" target="_blank" rel="noreferrer"><img src="${esc(u)}" loading="lazy" alt=""></a>
          <div class="sched-img-ops">
            <button type="button" class="btn ghost small" data-media-left="${i}" ${i === 0 ? "disabled" : ""} title="前移">←</button>
            <button type="button" class="btn ghost small" data-media-right="${i}" ${i === imgs.length - 1 ? "disabled" : ""} title="后移">→</button>
            <button type="button" class="btn danger small" data-media-del="${i}" title="删除这张图片">×</button>
          </div>
        </div>`).join("")}</div>`
      : `<div class="exp-empty pad-sm">没有图片（至少保留 1 张才能发布）</div>`;
    const err = j.last_error ? `<p class="err-text mt-10">上次错误：${esc(String(j.last_error).slice(0, 500))}</p>` : "";
    const feed = j.target_feed_id ? `<p class="note mt-10">feed：<b>${esc(j.target_feed_id)}</b></p>` : "";
    const presetText = String(schedEdit.preset_text ?? jobTraffic(j)).trim();
    const presetIsNone = String(j.extra_text || "").trim() === TRAFFIC_NONE;
    const previewText = appendTrafficPreview(schedEdit.text || "", presetText);
    return `<div class="card-block">
      <div class="card-head">
        <h3><img class="channel-head-av" src="${esc(chAv)}" alt="" onerror="this.classList.add('hidden')">排期 #${j.id} · 帖子 #${j.post_id}</h3>
        <div class="row">
          <span class="badge warn">${esc(j.status)}</span>
          ${j.pinned ? '<span class="badge">手动固定</span>' : ""}
          ${j.attempts ? `<span class="badge">尝试 ${j.attempts}</span>` : ""}
        </div>
      </div>
      <div class="compact-kv">
        <span>频道 <b>${esc(j.guild_name || j.guild_number)}</b>（${esc(j.guild_number)}）</span>
        <span>作者 <b>${esc(j.post_author || "-")}</b></span>
        <span>创建时间 <b>${esc(j.created_at || "-")}</b></span>
        <span>图片 <b>${imgs.length} 张</b></span>
      </div>
      <div class="sched-edit-grid">
        <label>排期时间
          <input class="input" type="datetime-local" id="sjAt" value="${esc(toLocalInput(schedEdit.scheduled_at))}">
        </label>
        <label>发布账号（仅显示已加入该频道的账号）
          <select class="input" id="sjAcct">${acctOptions}</select>
        </label>
        <label>操作
          <div class="exp-actions exp-actions-top">
            <button type="button" class="btn primary small" id="sjPublishNow" title="跳过排期时间，立即发布到对应频道">立即发布</button>
            <button type="button" class="btn ghost small" id="sjSave">保存修改</button>
            <button type="button" class="btn ghost small" id="sjReset">重置</button>
            <button type="button" class="btn ghost small" data-sched-back="1">← 返回排期设置</button>
          </div>
        </label>
      </div>
      <div class="sched-text">
        <label class="muted">正文（最多 1000 字；修改会同步到已通过的这条帖子）</label>
        <textarea class="input" id="sjText" maxlength="1000" placeholder="正文">${esc(schedEdit.text || "")}</textarea>
      </div>
      <div class="sched-text">
        <label class="muted">发布正文预览（末尾自动附加本卡引流文案）</label>
        <div class="preview-box" id="sjPreview">${esc(previewText || "(无正文)")}</div>
      </div>
      <div class="sched-text">
        <label class="muted">本卡预设引流文案（只作用于这条排期；留空可填入全局预设再改）</label>
        <textarea class="input" id="sjPreset" maxlength="300" placeholder="输入本卡预设引流文案（如：（AI角色女友/漫画）↓）">${esc(schedEdit.preset_text || "")}</textarea>
        <div class="exp-actions mt-8">
          <button type="button" class="btn primary small" id="sjPresetApply" title="把上面的文案只应用到这条排期">应用到此帖</button>
          <button type="button" class="btn ghost small" id="sjPresetDefault" title="把全局预设文案填入输入框">填入全局预设</button>
          <button type="button" class="btn ghost small" id="sjPresetClear" title="这条排期发布时不追加预设文案">移除此帖预设</button>
          <span class="hint" id="sjPresetHint"></span>
        </div>
      </div>
      <div class="mt-12">
        <div class="muted">图片（←/→ 调整发布顺序，× 删除，至少保留 1 张）</div>
        ${media}
      </div>
      <p class="note mt-10">发布时默认在图片末尾附加频道引流图（data/media/expand/link_white_center.png，可在 config.yaml 的 expand.trailer_image 修改）。保存后该排期时间会标记为手动固定，自动排期不会再改这条的时间。</p>
      ${presetText ? `<p class="note" id="sjPresetNote">本卡正文末尾引流文案：${esc(presetText)}</p>` : `<p class="note" id="sjPresetNote">${presetIsNone ? "本卡已设置：发布时不追加预设引流文案" : "当前未启用预设引流文案"}</p>`}
      ${feed}${err}
    </div>`;
  }

  function scheduleDetail() {
    const sch = (state && state.schedule) || {};
    const cfg = sch.config || {};
    const win = cfg.window || ["12:30", "00:00"];
    const risk = (sch.risk_log || []).slice(-3).reverse();
    const accRows = (sch.accounts || []).map(a => `<tr>
      <td>${esc(a.name)}<div class="muted">${esc(a.uin)}</div></td>
      <td>已发 ${a.main_published_today || 0} / ${a.main_quota || a.max_per_day || 0}<div class="muted">今日已排 ${a.main_scheduled_today || 0}</div></td>
      <td>已发 ${a.expand_published_today || 0} / ${a.expand_quota || invPerDay}<div class="muted">今日已排 ${a.expand_scheduled_today || 0}</div></td>
      <td><input class="input num inv-num exp-acc-limit" data-uin="${esc(a.uin)}" type="number" min="1" max="50" value="${a.expand_quota || invPerDay}" title="该账号每日扩展发帖上限"></td>
      <td>${a.expand_inventory || 0} / ${a.expand_inventory_target || invPerAccTarget}</td>
      <td>${a.paused ? `<span class="badge bad">暂停</span>` : '<span class="badge ok">可用</span>'}</td>
    </tr>`).join("");
    const schRows = (sch.scheduled || []).slice().sort((a, b) =>
      String(a.scheduled_at || "").localeCompare(String(b.scheduled_at || "")));
    const last = sch.last || {};
    const inv = sch.inventory || {};
    const invDays = inv.days ?? cfg.inventory_days ?? 3;
    const invPerDay = inv.per_account_day ?? cfg.max_per_account_day ?? 3;
    const invDaily = inv.daily_total ?? ((cfg.max_total_per_day ?? 12));
    const invActive = inv.active_accounts ?? 0;
    const invCount = inv.scheduled_count ?? sch.scheduled_count ?? 0;
    const invTarget = inv.target ?? (invDays * invDaily);
    const invPerAccTarget = inv.per_account_target ?? (invDays * invPerDay);
    const lastText = last.at ? `${fmtTime(last.at)} 新增${last.created ?? 0} 重排${last.rescheduled ?? 0} 释放${last.dropped ?? 0} 保留${last.kept ?? 0}${last.error ? " · " + esc(last.error) : ""}` : "尚未运行";
    const summary = `窗口 ${esc(win[0])}–${esc(win[1])} · 间隔 ${cfg.gap_minutes ?? 90} 分（抖动 ${cfg.jitter_minutes ?? 20}）· 每号每日默认 ${invPerDay} 条（可按账号单独改）· 每日总量 ${invDaily} 条 · 库存 ${invDays} 天（共 ${invTarget} 条）· 主频道避让 ${cfg.main_guard_minutes ?? 60} 分 · 风控暂停 ${cfg.risk_pause_hours ?? 6}h`;
    const chCov = sch.channels || {};
    const covText = chCov.total ? `${chCov.covered ?? 0}/${chCov.total} 个频道` : "—";
    return `<div class="card-block">
      <div class="card-head">
        <h3>定时排期</h3>
        <div class="row">
          <span class="badge ${cfg.enabled ? "ok" : "warn"}">${cfg.enabled ? "自动排期开启" : "自动排期暂停"}</span>
          <span class="badge">排期中 ${sch.scheduled_count || 0}</span>
          <span class="badge">下次 ${esc(fmtTime(sch.next_at) || "-")}</span>
          ${sch.overdue ? `<span class="badge bad">逾期 ${sch.overdue}</span>` : ""}
        </div>
      </div>
      <div class="compact-kv">
        <span>今日已排 <b>${sch.today_scheduled || 0}</b></span>
        <span>今日库存进度 <b>${invCount}/${invTarget} 条</b></span>
        <span>每号每日默认 <b>${invPerDay} 条</b> · ${invActive} 个号每天 <b>${invDaily} 条</b></span>
        <span>每号库存 <b>${invPerAccTarget} 条</b>（${invDays} 天）</span>
        <span>频道覆盖 <b>${esc(covText)}</b></span>
        <span>上次排期 <b>${esc(lastText)}</b></span>
      </div>
      <div class="form-row exp-inventory-row">
        <span class="badge">扩展库存</span>
        <span class="ramp-text" id="schInvText">排期 ${invCount}/${invTarget} 条 · 每号每日 ${invPerDay} 条 · 每天 ${invDaily} 条</span>
        <label class="ramp-field">库存天数
          <input class="input num inv-num" type="number" min="1" max="30" id="schInvDays" value="${invDays}">
        </label>
        <button class="btn ghost small" id="schedSaveInv" title="保存扩展库存后，点「一键排期」把库存补到对应天数">保存库存</button>
        <span class="hint" id="schedInvHint"></span>
      </div>
      <div class="form-row">
        <button class="btn primary" id="schedPlan">一键排期</button>
        <button class="btn ghost" id="schedToggle">${cfg.enabled ? "暂停自动排期" : "开启自动排期"}</button>
        <button class="btn danger" id="schedClear">清空未发排期</button>
        <span class="hint" id="schedHint"></span>
      </div>
      <p class="note exp-top-note">两个「一键排期」互相独立，素材都来自共享「已通过」内容池（含主频道已排期/已发布但未被扩展用过的帖子，每条素材扩展复用一次）；点「一键排期」按库存天数把扩展排期补满并平铺到账号已加入的所有频道；扩展每天与主频道并行发帖，账号每日上限可在下方「账号今日额度」单独修改，时间自动避开主频道前后避让。</p>
      <details class="more-ops">
        <summary>排期参数：${summary}</summary>
        <div class="form-row exp-params-grid">
          <label class="field"><span>窗口开始</span><input class="input" type="time" id="schWinStart" value="${esc(win[0])}"></label>
          <label class="field"><span>窗口结束</span><input class="input" type="time" id="schWinEnd" value="${esc(win[1])}"></label>
          <label class="field"><span>同号最小间隔（分）</span><input class="input" type="number" min="15" max="1440" id="schGap" value="${cfg.gap_minutes ?? 90}"></label>
          <label class="field"><span>抖动上限（分）</span><input class="input" type="number" min="0" max="180" id="schJitter" value="${cfg.jitter_minutes ?? 20}"></label>
          <label class="field"><span>每号每日扩展额度</span><input class="input" type="number" min="1" max="10" id="schMaxAcc" value="${invPerDay}"></label>
          <label class="field"><span>所有号每日扩展总量</span><input class="input" type="number" min="1" max="100" id="schMaxTotal" value="${invDaily}"></label>
          <label class="field"><span>主频道前后避让（分）</span><input class="input" type="number" min="0" max="360" id="schMainGuard" value="${cfg.main_guard_minutes ?? 60}"></label>
          <label class="field"><span>风控暂停（小时）</span><input class="input" type="number" min="1" max="72" id="schRiskPause" value="${cfg.risk_pause_hours ?? 6}"></label>
          <label class="field exp-check-field">
            <input type="checkbox" id="schRespectCap" ${cfg.respect_account_cap === false ? "" : "checked"}>
            <span>受账号每日总上限约束</span>
          </label>
          <div class="field"><button class="btn primary small" id="schedSave">保存参数</button></div>
        </div>
      </details>
      ${risk.length ? `<div class="form-row mt-8">${risk.map(r => `<span class="err-text">⚑ ${esc(fmtTime(r.ts))} ${esc(r.uin)} ${esc(r.kind)} ${esc(String(r.detail || "").slice(0, 80))}</span>`).join("")}</div>` : ""}
    </div>
    <div class="card-block">
      <div class="card-head"><h3>预设引流文案</h3><span class="card-hint">追加到扩展帖正文最后 · 已显式应用 ${sch.traffic_applied || 0}/${sch.scheduled_count || 0} 条待发</span></div>
      <div class="sched-text">
        <textarea class="input" id="trafficPresetText" maxlength="300" placeholder="（AI角色女友/漫画）↓">${esc(sch.traffic_text || "")}</textarea>
      </div>
      <div class="exp-actions mt-8">
        <button type="button" class="btn primary small" id="trafficSave">保存预设</button>
        <button type="button" class="btn ghost small" id="trafficApply">一键应用到所有帖子</button>
        <button type="button" class="btn danger small" id="trafficRemove">一键去除预设文案</button>
        <span class="hint" id="trafficHint"></span>
      </div>
      <p class="note mt-8">新排期发布时默认自动追加当前预设文案；已有待发排期点「一键应用」后立即生效；「一键去除」会清空所有待发排期的预设文案并停用当前预设。</p>
    </div>
    <div class="card-block">
      <div class="card-head"><h3>账号今日额度</h3><span class="card-hint">主频道与扩展每天并行：每号每日扩展上限可单独修改（保存后点「一键排期」生效）；${invActive || "4"} 个号每天共 ${invDaily} 条；库存 ${invDays} 天 = ${invTarget} 条</span></div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>账号</th><th>主频道今日已发 / 额度</th><th>扩展今日已发 / 额度</th><th>每号每日上限（可改）</th><th>扩展库存 / 目标</th><th>状态</th></tr></thead>
        <tbody>${accRows || '<tr><td colspan="6" class="muted">没有账号</td></tr>'}</tbody>
      </table></div>
      <div class="form-row mt-8">
        <button class="btn primary small" id="saveAccLimits" type="button">保存账号上限</button>
        <span class="hint" id="accLimitsHint">修改每号每日帖子上限后点保存，再点「一键排期」重新平铺排期</span>
      </div>
    </div>`;
  }

  function bindSchedule(root) {
    const hint = root.querySelector("#schedHint");
    const save = async (extra, msg) => {
      const body = Object.assign({
        window: [root.querySelector("#schWinStart").value, root.querySelector("#schWinEnd").value],
        gap_minutes: +root.querySelector("#schGap").value,
        jitter_minutes: +root.querySelector("#schJitter").value,
        max_per_account_day: +root.querySelector("#schMaxAcc").value,
        max_total_per_day: +root.querySelector("#schMaxTotal").value,
        inventory_days: +root.querySelector("#schInvDays").value,
        main_guard_minutes: +root.querySelector("#schMainGuard").value,
        risk_pause_hours: +root.querySelector("#schRiskPause").value,
        respect_account_cap: root.querySelector("#schRespectCap").checked,
      }, extra || {});
      const r = await api("/api/expand/schedule/save", { method: "POST", body });
      if (state) state.schedule = r.schedule;
      toast(msg || "排期参数已保存");
      await refresh();
    };
    const sp = root.querySelector("#schedSave");
    if (sp) sp.onclick = async () => {
      try { await save({}, "排期参数已保存"); }
      catch (e) { if (hint) hint.textContent = "保存失败：" + e.message; }
    };
    const spi = root.querySelector("#schedSaveInv");
    if (spi) spi.onclick = async () => {
      try {
        await save({}, "扩展库存已保存；点「一键排期」补满库存");
        const hi = $("#schedInvHint"); if (hi) hi.textContent = "已保存";
      } catch (e) {
        const hi = $("#schedInvHint"); if (hi) hi.textContent = "保存失败：" + e.message;
      }
    };
    const sal = root.querySelector("#saveAccLimits");
    if (sal) sal.onclick = async () => {
      const limits = {};
      root.querySelectorAll(".exp-acc-limit").forEach(inp => {
        const uin = inp.dataset.uin;
        const v = parseInt(inp.value, 10);
        if (uin && v >= 1) limits[uin] = Math.min(50, v);
      });
      const ah = root.querySelector("#accLimitsHint");
      if (!Object.keys(limits).length) { if (ah) ah.textContent = "请先填写有效的账号上限（1-50）"; return; }
      sal.disabled = true;
      try {
        const r = await api("/api/expand/schedule/account_limits", { method: "POST", body: { limits } });
        if (state) state.schedule = r.schedule;
        toast("账号每日上限已保存；点「一键排期」按新上限重新平铺");
        await refresh();
      } catch (e) {
        if (ah) ah.textContent = "保存失败：" + e.message;
      } finally { sal.disabled = false; }
    };
    const st = root.querySelector("#schedToggle");
    if (st) st.onclick = async () => {
      const cur = !!(state && state.schedule && state.schedule.config && state.schedule.config.enabled);
      try { await save({ enabled: !cur }, cur ? "已暂停自动排期" : "已开启自动排期"); }
      catch (e) { if (hint) hint.textContent = e.message; }
    };
    const sp2 = root.querySelector("#schedPlan");
    if (sp2) sp2.onclick = async () => {
      if (hint) hint.textContent = "排期中…";
      try {
        const r = await api("/api/expand/schedule/plan", { method: "POST", body: {}, keepalive: true });
        const q = r.result || {};
        const cov = q.channels_total ? `，覆盖 ${q.channels_covered ?? 0}/${q.channels_total} 个频道` : "";
        toast(`扩展一键排期完成：新增 ${q.created ?? 0}，重排 ${q.rescheduled ?? 0}，频道平铺 ${q.rebalanced ?? 0}${cov}，释放 ${q.dropped ?? 0}，保留 ${q.kept ?? 0}（库存 ${q.inventory_count ?? 0}/${q.inventory_target ?? 0} 条）`);
        if (state) state.schedule = r.schedule;
        await refresh();
      } catch (e) { if (hint) hint.textContent = "排期失败：" + e.message; }
    };
    const tHint = root.querySelector("#trafficHint");
    const trafficAction = async (action) => {
      const ta = root.querySelector("#trafficPresetText");
      const text = ta ? ta.value.trim() : "";
      if (action === "remove" && !confirm("一键去除预设文案？\n\n会清空当前预设并移除全部待发排期的引流文案，需要时再点「一键应用」恢复。")) {
        return;
      }
      const path = action === "apply" ? "/api/expand/traffic/apply"
        : action === "remove" ? "/api/expand/traffic/remove"
        : "/api/expand/traffic/save";
      try {
        const r = await api(path, {
          method: "POST", body: action === "remove" ? {} : { text },
        });
        mergeTrafficResult(r);
        if (action === "apply") {
          toast(`已追加预设文案到 ${r.updated || 0} 条待发帖子`);
          if (tHint) tHint.textContent = `已应用 ${r.updated || 0} 条`;
        } else if (action === "remove") {
          toast(`已从 ${r.removed || 0} 条待发帖子去除预设文案`);
          if (tHint) tHint.textContent = `已去除 ${r.removed || 0} 条`;
        } else {
          toast("预设引流文案已保存");
          if (tHint) tHint.textContent = "已保存";
        }
        renderAll();
        refresh();
      } catch (e) { if (tHint) tHint.textContent = "操作失败：" + e.message; }
    };
    const tSaveBtn = root.querySelector("#trafficSave");
    if (tSaveBtn) tSaveBtn.onclick = () => trafficAction("save");
    const tApplyBtn = root.querySelector("#trafficApply");
    if (tApplyBtn) tApplyBtn.onclick = () => trafficAction("apply");
    const tRemoveBtn = root.querySelector("#trafficRemove");
    if (tRemoveBtn) tRemoveBtn.onclick = () => trafficAction("remove");
    const cl = root.querySelector("#schedClear");
    if (cl) cl.onclick = async () => {
      if (!confirm("清空所有未发排期？已发布的记录不受影响。")) return;
      try {
        const r = await api("/api/expand/schedule/clear", { method: "POST", body: {} });
        toast(`已清空 ${r.cleared || 0} 条未发排期`);
        if (state) state.schedule = r.schedule;
        await refresh();
      } catch (e) { if (hint) hint.textContent = e.message; }
    };
  }

  function channelDetail(c) {
    if (!c) return `<div class="card-block"><div class="empty-state compact"><span class="empty-mark"></span><p>左侧选一个频道查看详情</p></div></div>`;
    const gn = c.guild_number;
    const stCls = c.status === "joined" ? "ok" : (c.status === "blocked" ? "bad" : "warn");
    const by = (c.joined_by || []).map(m => {
      const acc = ((state && state.accounts) || []).find(a => String(a.uin) === String(m.account_uin));
      const nm = acc && acc.name ? `${acc.name}（${m.account_uin}）` : m.account_uin;
      return `${esc(nm)} · ${esc(fmtTime(m.joined_at))}`;
    });
    const chJobs = jobs.filter(j => String(j.guild_number) === String(gn));
    const visibleJobs = chJobs.slice(0, 8);
    return `<div class="card-block">
      <div class="card-head">
        <h3><img class="channel-head-av" src="${esc(c.icon || qlogo(gn))}" alt="" onerror="this.classList.add('hidden')">${esc(c.name || gn)}</h3>
        <div class="row">
          <span class="badge ${stCls}">${esc(c.status || "-")}</span>
          ${c.disabled ? '<span class="badge bad">已禁用</span>' : ""}
          <span class="badge">评分 ${c.score || 0}</span>
        </div>
      </div>
      <div class="compact-kv">
        <span>频道号 <b>${esc(gn)}</b></span>
        <span>成员 <b>${c.member_count || 0} 人</b></span>
        <span>日活 <b>${c.daily_active || 0}</b> · 日发言 <b>${c.daily_messages || 0}</b></span>
        <span>关键词 <b>${esc(c.source_keyword || "-")}</b></span>
        <span>已加入账号：<b>${by.length ? by.join("；") : "无"}</b></span>
      </div>
      ${c.description ? `<p class="note">${esc(c.description)}</p>` : ""}
      ${c.score_reason ? `<p class="note">评分理由：${esc(c.score_reason)}</p>` : ""}
      ${c.last_error ? `<p class="err-text">${esc(c.last_error)}</p>` : ""}
      <div class="form-actions">
        <button class="btn ghost small" data-toggle-ch="${esc(gn)}" data-dis="${c.disabled ? 0 : 1}">${c.disabled ? "恢复频道" : "禁用频道"}</button>
        <button class="btn danger small" data-del-ch="${esc(gn)}" data-name="${esc(c.name || gn)}">删除频道</button>
      </div>
    </div>
    <div class="card-block">
      <div class="card-head"><h3>该频道发布记录</h3><span class="card-hint">${chJobs.length} 条</span></div>
      <div class="tbl-wrap">${jobsTable(visibleJobs)}</div>
      ${chJobs.length > visibleJobs.length ? `<details class="more-ops"><summary>查看全部 ${chJobs.length} 条记录</summary><div class="tbl-wrap mt-8">${jobsTable(chJobs)}</div></details>` : ""}
    </div>`;
  }

  function poolDetail() {
    const opts = (poolCands.length ? poolCands : []).map(p =>
      `<option value="${p.id}">#${p.id} [${esc(p.status)}] ${esc(p.excerpt)}${p.author ? " · " + esc(p.author) : ""}</option>`
    ).join("") || `<option value="">没有可加入的内容库帖子</option>`;
    const rows = filteredPool();
    const p = rows.find(x => String(x.id) === String(selectedPool)) || rows[0] || null;
    if (p) selectedPool = p.id;
    const body = p ? `<div class="card-block">
      <div class="card-head">
        <h3>帖子 #${p.id}</h3>
        <div class="row">
          <span class="badge ${(p.status === "published" || p.status === "scheduled") ? "ok" : "warn"}">${esc(p.status)}</span>
          ${p.violation ? '<span class="badge bad">违规</span>' : ''}
          <span class="badge">${p.image_count || 0} 张图</span>
          ${p.eligible ? '<span class="badge ok">可复用</span>' : `<span class="badge bad">${esc(p.ineligible_reason || "不可用")}</span>`}
        </div>
      </div>
      ${p.violation ? `<p class="err-text">违规：${esc(p.violation_reason || "平台判定该帖子违规")}${p.violation_at ? "（" + esc(p.violation_at) + "）" : ""}</p>` : ""}
      <div class="pool-detail-head">
        ${p.thumb_url ? `<img class="mini-thumb" src="${esc(p.thumb_url)}" loading="lazy" alt="">` : `<div class="mini-thumb"></div>`}
        <div class="exp-min0">
          <div><b>${esc((p.text || p.title || "").slice(0, 120) || "(无正文)")}</b></div>
          <div class="muted mt-4">${esc(p.author || "未知作者")}${p.source_guild ? " · " + esc(p.source_guild) : ""} · 入池 ${esc(fmtTime(p.added_at))}（${esc(p.added_by || "-")}）</div>
          <div class="muted">扩展已发：${p.expand_published ? `${p.expand_published} 次 / ${p.expand_channels} 个频道（最近 ${esc(fmtTime(p.last_expand_at))}）` : "未发过"}</div>
        </div>
      </div>
      <div class="form-actions">
        <button class="btn danger small" data-pool-del="${p.id}">取消通过</button>
      </div>
    </div>` : `<div class="card-block"><div class="empty-state compact"><span class="empty-mark"></span><p>已通过为空</p></div></div>`;
    return `<div class="card-block">
      <div class="card-head"><h3>通过帖子</h3><span class="card-hint">从发布台内容库挑选图文帖</span></div>
      <div class="form-row">
        <select class="input w-420" id="poolPick">${opts}</select>
        <button class="btn primary" id="btnPoolAdd">标记已通过</button>
        <span class="hint" id="poolHint"></span>
      </div>
      <p class="note mb-0">发布台审核通过 / 发布成功的图文帖会自动进入已通过；扩展只从已通过的帖子里挑帖。</p>
    </div>${body}`;
  }

  const MAIN_ST_LABEL = {
    pending: "待审核", scheduled: "已排期", publishing: "发布中",
    published: "已发布", failed: "失败", deleted: "已删除",
  };

  function accountDetail() {
    const a = ((state && state.accounts) || []).find(x => String(x.uin) === String(curAcct));
    if (!a) return `<div class="card-block"><div class="empty-state compact"><span class="empty-mark"></span><p>左侧选择一个账号查看发布信息</p></div></div>`;
    const d = (acctDetail && String(acctDetailUin || "") === String(curAcct)) ? acctDetail : null;
    const acc = d ? d.account : a;
    const sm = d ? (d.summary || {}) : {};
    const risk = d ? (d.risk_log || []) : [];
    const chans = d ? (d.channels || []) : [];
    const sched = d ? (d.expand_scheduled || []) : [];
    const myJobs = d ? (d.expand_jobs || []) : [];
    const mainPosts = d ? (d.main_posts || []) : [];
    const av = `/api/avatar?uin=${encodeURIComponent(acc.uin || a.uin)}`;
    const paused = !!(acc.paused ?? a.paused);
    const head = `<div class="card-block">
      <div class="card-head">
        <h3 class="exp-head-inline">
          <img class="channel-head-av sm" src="${av}" onerror="this.classList.add('hidden')" alt="">
          ${esc(acc.name || a.name || a.uin)} <span class="muted">${esc(acc.uin || a.uin)}</span>
        </h3>
        <div class="row">
          ${(acc.login_ok ?? a.login_ok) ? '<span class="badge ok">已登录</span>' : '<span class="badge bad">掉线</span>'}
          ${paused ? '<span class="badge bad">扩展暂停</span>' : '<span class="badge ok">扩展可用</span>'}
          ${(acc.enabled ?? a.enabled) ? "" : '<span class="badge bad">账号停用</span>'}
        </div>
      </div>
      ${d ? `<div class="compact-kv">
        <span>主频道：今日已发 <b>${sm.main_published ?? 0}</b> · 已排+已发 <b>${sm.main_day ?? 0}</b> / 档位 <b>${sm.quota_today ?? 0}</b> / 账号上限 <b>${sm.hard_cap ?? acc.max_per_day ?? 0}</b></span>
        <span>扩展：今日已发 <b>${sm.expand_published ?? 0}</b> · 今日排期 <b>${sm.expand_scheduled_count ?? 0}</b> / 每日额度 <b>${sm.expand_quota ?? acc.max_posts_per_day ?? a.max_posts_per_day ?? 3}</b> · 库存 <b>${sm.expand_inventory ?? 0}/${sm.expand_inventory_target ?? 0}</b></span>
        <span>主频道与扩展并行（合计今日 <b>${sm.main_plus_expand ?? 0}</b> 条）</span>
        <span>最近主频道 <b>${esc(sm.last_main || "-")}</b></span>
        <span>最近扩展 <b>${esc(sm.last_expand || "-")}</b></span>
        <span>下次主频道 <b>${esc(sm.next_main || "-")}</b></span>
        <span>下次扩展 <b>${esc(sm.next_expand || "-")}</b></span>
        <span>间隔 <b>${acc.gap_minutes ?? a.gap_minutes ?? 0} 分</b> · 加入频道 <b>${acc.joined_total ?? a.joined_total ?? 0}</b>${acc.proxy ? ` · 代理 <b>${esc(acc.proxy)}</b>` : ""}</span>
      </div>
      ${paused ? `<div class="form-actions"><span class="err-text">暂停：${esc(acc.paused_reason || "")}${acc.pause_until ? "（至 " + esc(new Date(acc.pause_until * 1000).toLocaleString()) + "）" : ""}</span><button class="btn small" data-resume="${esc(a.uin)}">恢复账号</button></div>` : ""}
      ` : `<div class="hint">正在加载账号发布信息…</div>`}
    </div>`;
    if (!d) {
      if (!acctLoading) loadAccountDetail(curAcct);
      return head;
    }
    const chanRows = chans.map(c => `<tr>
      <td><img class="ch-mini-av" src="${esc(c.icon || qlogo(c.guild_number))}" alt="" onerror="this.classList.add('hidden')"><b>${esc(c.name || c.guild_number)}</b><div class="muted ch-mini-sub">${esc(c.guild_number)}</div></td>
      <td>${esc(fmtTime(c.last_delivery) || "-")}</td>
      <td>${esc(fmtTime(c.cooldown_until) || "-")}</td>
      <td>${c.published_count || 0} 次</td>
    </tr>`).join("");
    const mainRows = mainPosts.slice(0, 6).map(p => `<tr>
      <td>#${p.id}</td>
      <td><span class="badge ${p.status === "published" ? "ok" : (p.status === "failed" || p.status === "deleted" ? "bad" : "warn")}">${esc(MAIN_ST_LABEL[p.status] || p.status)}</span>${p.violation ? ' <span class="badge bad">违规</span>' : ''}</td>
      <td>${esc(fmtTime(p.scheduled_at || p.published_at) || "-")}</td>
      <td>${esc((p.excerpt || "").slice(0, 42))}${p.violation ? `<div class="err-text">${esc((p.violation_reason || "平台判定违规").slice(0, 60))}</div>` : ""}</td>
    </tr>`).join("");
    const more = (title, html) => `<details class="more-ops"><summary>${title}</summary>${html}</details>`;
    return head + `
    <div class="card-block">
      <div class="card-head"><h3>已加入扩展频道</h3><span class="card-hint">${chans.length} 个</span></div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>频道</th><th>最近扩展发布</th><th>冷却到</th><th>已发</th></tr></thead>
        <tbody>${chanRows || '<tr><td colspan="4" class="muted">该账号还没有加入扩展频道</td></tr>'}</tbody>
      </table></div>
    </div>
    <div class="card-block">
      <div class="card-head"><h3>扩展排期</h3><span class="card-hint">${sched.length} 条</span></div>
      <div class="tbl-wrap">${jobsTable(sched)}</div>
    </div>
    <div class="card-block">
      <div class="card-head"><h3>扩展发布记录</h3><span class="card-hint">${myJobs.length} 条</span></div>
      ${myJobs.length > 6 ? more(`展开全部 ${myJobs.length} 条发布记录`, `<div class="tbl-wrap mt-8">${jobsTable(myJobs)}</div>`) : `<div class="tbl-wrap">${jobsTable(myJobs)}</div>`}
    </div>
    <div class="card-block">
      <div class="card-head"><h3>主频道排期 / 发布</h3><span class="card-hint">共 ${mainPosts.length} 条，最近 ${Math.min(6, mainPosts.length)} 条</span></div>
      <div class="tbl-wrap"><table class="tbl">
        <thead><tr><th>#</th><th>状态</th><th>时间</th><th>内容</th></tr></thead>
        <tbody>${mainRows || '<tr><td colspan="4" class="muted">该账号在主频道暂无排期或发布记录</td></tr>'}</tbody>
      </table></div>
      ${mainPosts.length > 6 ? more(`查看全部主频道记录（${mainPosts.length} 条）`, `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>#</th><th>状态</th><th>排期</th><th>发布</th><th>内容</th><th>feed/错误</th></tr></thead><tbody>${mainPosts.map(p => `<tr><td>#${p.id}</td><td>${esc(MAIN_ST_LABEL[p.status] || p.status)}${p.violation ? ' <span class="badge bad">违规</span>' : ''}</td><td>${esc(fmtTime(p.scheduled_at) || "-")}</td><td>${esc(fmtTime(p.published_at) || "-")}</td><td>${esc((p.excerpt || "").slice(0, 46))}</td><td>${p.violation ? `<span class="err-text">${esc((p.violation_reason || "平台判定违规").slice(0, 60))}</span>` : esc((p.target_feed_id || p.last_error || "").slice(0, 60))}</td></tr>`).join("")}</tbody></table></div>`) : ""}
    </div>
    ${risk.length ? more(`风控记录（${risk.length} 条）`, risk.map(r => `<p class="err-text">${esc(r.ts)} · ${esc(r.kind)} · ${esc(r.detail)}</p>`).join("")) : ""}`;
  }

  async function loadAccountDetail(uin) {
    if (!uin) return;
    acctLoading = true;
    try {
      const d = await api("/api/expand/account_detail?uin=" + encodeURIComponent(uin));
      if (String(curAcct || "") === String(uin)) {
        acctDetail = d; acctDetailUin = uin;
      }
    } catch (e) {
      toast("加载账号信息失败：" + e.message, true);
    } finally {
      acctLoading = false;
      if (tab === "accounts" && String(curAcct || "") === String(uin)) renderAll();
    }
  }

  function jobDetail() {
    const all = filteredJobs();
    const list = tab === "published"
      ? all.filter(j => j.status === "published")
        .sort((a, b) => String(b.published_at || "").localeCompare(String(a.published_at || "")))
      : all;
    const j = list.find(x => String(x.id) === String(selectedJob)) || list[0] || null;
    if (!j) return `<div class="card-block"><div class="empty-state compact"><span class="empty-mark"></span><p>${query ? "没有匹配的发布记录" : (tab === "published" ? "暂无已发布帖子" : "暂无发布记录")}</p></div></div>`;
    selectedJob = j.id;
    const stCls = j.status === "published" ? "ok" : (j.status === "failed" ? "bad" : "warn");
    const imgs = j.media_urls || [];
    const media = imgs.length
      ? `<div class="exp-media-grid">${imgs.map(u => `<a href="${esc(u)}" target="_blank" rel="noreferrer"><img src="${esc(u)}" loading="lazy" alt=""></a>`).join("")}</div>`
      : "";
    const resched = tab === "published" ? `<div class="card-block" id="rsBlock">
      <div class="card-head"><h3>重新排期</h3><span class="card-hint">原已发布帖子不会删除；按新时间在原频道再发一条</span></div>
      <div class="sched-edit-grid">
        <label>重新排期时间
          <input class="input" type="datetime-local" id="rsAt" value="${esc(defaultReschedAt())}">
        </label>
        <label>操作
          <div class="exp-actions exp-actions-top">
            <button type="button" class="btn primary small" id="rsBtn">重新排期</button>
          </div>
        </label>
      </div>
      <p class="note mt-8">会在原频道 ${esc(j.guild_name || j.guild_number)} 用账号 ${esc(j.account_uin || "-")} 按所选时间重新发布；保留本卡预设文案，原任务从已发布移回排期队列。</p>
    </div>` : "";
    return `<div class="card-block">
      <div class="card-head">
        <h3>${tab === "published" ? "已发布" : "发布任务"} #${j.id} · 帖子 #${j.post_id}</h3>
        <div class="row">
          <span class="badge ${stCls}">${esc(j.status)}</span>
          ${j.violation ? '<span class="badge bad">违规</span>' : ''}
          <span class="badge">尝试 ${j.attempts || 0}</span>
        </div>
      </div>
      <div class="compact-kv">
        <span>频道 <b>${esc(j.guild_name || j.guild_number)}</b>（${esc(j.guild_number)}）</span>
        <span>账号 <b>${esc(j.account_uin || "-")}</b></span>
        <span>排期时间 <b>${esc(j.scheduled_at || "-")}</b></span>
        <span>发布时间 <b>${esc(j.published_at || "-")}</b></span>
        ${j.post_author ? `<span>作者 <b>${esc(j.post_author)}</b></span>` : ""}
      </div>
      ${media}
      <p class="note mt-10">内容：${esc((j.post_title || j.post_text || "").slice(0, 180) || "(无正文)")}</p>
      ${j.violation ? `<p class="err-text">违规：${esc(j.violation_reason || "平台判定该帖子违规")}${j.violation_at ? "（" + esc(j.violation_at) + "）" : ""}</p>` : ""}
      ${j.target_feed_id ? `<p class="note">feed：<b>${esc(j.target_feed_id)}</b></p>` : ""}
      ${j.last_error ? `<p class="err-text">错误：${esc(String(j.last_error).slice(0, 500))}</p>` : ""}
    </div>${resched}`;
  }

  function acctMenuHTML() {
    const rows = accountsAll();
    const enabled = rows.filter(a => a.enabled);
    const imgs = enabled.slice(0, 3).map(a =>
      `<img src="/api/avatar?uin=${encodeURIComponent(a.uin)}" alt="" onerror="this.classList.add('hidden')">`).join("");
    const mainSum = enabled.reduce((n, a) => n + (+a.main_day || 0), 0);
    const expSum = enabled.reduce((n, a) => n + (+a.expand_planned_day || 0), 0);
    const items = [`<button type="button" class="acct-item ${!curAcct ? "active" : ""}"
        data-acct="" role="option" aria-selected="${!curAcct}">
      <span class="acct-item-avatar">${imgs ? `<span class="exp-av-stack">${imgs}</span>` : '<span class="avatar-none">—</span>'}</span>
      <span class="acct-item-main"><b>全部账号</b><small>显示所有频道 / 排期 / 记录</small></span>
      <span class="acct-item-meta">主 ${mainSum} · 扩 ${expSum}</span>
    </button>`];
    rows.forEach(a => {
      const active = String(curAcct) === String(a.uin);
      const paused = a.paused ? " · 暂停" : "";
      const login = a.login_ok === false ? " · 掉线" : "";
      items.push(`<button type="button" class="acct-item ${active ? "active" : ""}"
          data-acct="${esc(a.uin)}" role="option" aria-selected="${active}">
        <span class="acct-item-avatar"><img src="/api/avatar?uin=${encodeURIComponent(a.uin)}" alt="" onerror="this.classList.add('hidden')"></span>
        <span class="acct-item-main"><b>${esc(a.name || a.uin)}</b><small>${esc(a.uin)}${login}${paused}</small></span>
        <span class="acct-item-meta">主 ${a.main_day || 0} · 扩 ${a.expand_planned_day || 0}/${a.max_per_day || 0}</span>
      </button>`);
    });
    return items.join("");
  }

  function closeAcctMenu() {
    const menu = $("#expAcctMenu"), btn = $("#expAcctBtn");
    if (menu) menu.classList.add("hidden");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  function renderAcctSwitch(force) {
    const rows = accountsAll();
    if (curAcct && !rows.some(a => String(a.uin) === String(curAcct))) {
      curAcct = "";
      try { localStorage.setItem(EXP_ACCT_KEY, ""); } catch (e) {}
    }
    const a = curAccount();
    const label = $("#expAcctLabel"), av = $("#expAcctAvatar"), menu = $("#expAcctMenu");
    if (label) label.textContent = curAcct ? (a && a.name ? a.name : curAcct) : "全部账号";
    if (av) {
      if (curAcct) {
        av.innerHTML = `<img class="exp-acct-avatar" src="/api/avatar?uin=${encodeURIComponent(curAcct)}" alt="" onerror="this.classList.add('hidden')">`;
      } else {
        const imgs = rows.filter(x => x.enabled).slice(0, 3).map(x =>
          `<img src="/api/avatar?uin=${encodeURIComponent(x.uin)}" alt="" onerror="this.classList.add('hidden')">`).join("");
        av.innerHTML = imgs ? `<span class="exp-av-stack">${imgs}</span>` : '<span class="avatar-none sm">—</span>';
      }
    }
    if (!menu) return;
    if (!force && !menu.classList.contains("hidden")) return;
    if (!force && acctMenuSig === JSON.stringify(rows) + "|" + curAcct) return;
    acctMenuSig = JSON.stringify(rows) + "|" + curAcct;
    menu.innerHTML = acctMenuHTML();
    menu.querySelectorAll(".acct-item").forEach(it => {
      it.onclick = (e) => {
        e.stopPropagation();
        switchAcct(it.dataset.acct || "");
      };
    });
  }

  function switchAcct(v) {
    const next = String(v || "").trim();
    closeAcctMenu();
    if (next === curAcct) return;
    curAcct = next;
    try { localStorage.setItem(EXP_ACCT_KEY, curAcct); } catch (e) {}
    selectedCh = null; selectedPool = null; selectedJob = null; schedEdit = null; poolPickVal = "";
    selectedAcct = curAcct || null;
    acctDetail = null; acctDetailUin = null;
    const list = $("#expList"); if (list) list.scrollTop = 0;
    const det = $("#expDetail"); if (det) det.scrollTop = 0;
    const hint = $("#hint"); if (hint) hint.textContent = curAcct ? "已切换账号，加载中…" : "已切换为全部账号，加载中…";
    renderAcctSwitch(true);
    refresh();
  }

  function allAccountsView() {
    const rows = accountsAll();
    if (!rows.length) return `<div class="exp-empty"><b>没有账号</b>先在发布台配置账号</div>`;
    const tiles = rows.map(a => {
      const av = `/api/avatar?uin=${encodeURIComponent(a.uin)}`;
      const active = String(curAcct) === String(a.uin);
      return `<div class="exp-account-tile ${active ? "active" : ""}" data-acct="${esc(a.uin)}" title="点击切换到该账号">
        <img src="${av}" alt="" onerror="this.classList.add('hidden')">
        <div class="tile-main">
          <div class="tile-name">${esc(a.name || a.uin)}
            <span class="badge ${a.login_ok ? "ok" : "bad"}">${a.login_ok ? "已登录" : "掉线"}</span>
            ${a.paused ? '<span class="badge bad">暂停</span>' : ""}
            ${a.enabled ? "" : '<span class="badge">停用</span>'}
          </div>
          <div class="muted">${esc(a.uin)}</div>
          <div class="tile-sub">主频道今日已发 ${a.main_published_today || 0} / 额度 ${a.main_quota || a.max_per_day || 0} · 已排 ${a.main_scheduled_today || 0}<br>
            扩展今日已发 ${a.expand_published_today || 0} / 额度 ${a.expand_quota || a.max_posts_per_day || 0} · 已排 ${a.expand_scheduled_today || 0} · 库存 ${a.expand_inventory || 0}/${a.expand_inventory_target || 0}<br>
            主频道与扩展并行，每号每日扩展额度 ${a.expand_quota || a.max_posts_per_day || 0} 条</div>
        </div>
      </div>`;
    }).join("");
    return `<div class="card-block">
      <div class="card-head"><h3>账号总览</h3><span class="card-hint">点击账号切换整页数据（频道 / 排期 / 已通过 / 记录）</span></div>
      <div class="exp-account-grid">${tiles}</div>
    </div>`;
  }

  function bindScheduleEditor(root, job) {
    const at = root.querySelector("#sjAt");
    const acct = root.querySelector("#sjAcct");
    const txt = root.querySelector("#sjText");
    if (at) at.oninput = () => { if (schedEdit) schedEdit.scheduled_at = at.value; };
    if (acct) acct.onchange = () => { if (schedEdit) schedEdit.account_uin = acct.value; };
    const presetEl = root.querySelector("#sjPreset");
    const curPreset = () => {
      if (presetEl) return presetEl.value.trim();
      return String((schedEdit && schedEdit.preset_text !== undefined) ? schedEdit.preset_text : jobTraffic(job)).trim();
    };
    const refreshPreview = () => {
      const tt = txt ? txt.value : (schedEdit ? schedEdit.text : "");
      const pv = root.querySelector("#sjPreview");
      if (pv) pv.textContent = appendTrafficPreview(tt, curPreset()) || "(无正文)";
      const note = root.querySelector("#sjPresetNote");
      if (note) {
        const cp = curPreset();
        note.textContent = cp ? `本卡正文末尾引流文案：${cp}` : "当前未启用预设引流文案";
      }
    };
    if (txt) txt.oninput = () => {
      if (schedEdit) schedEdit.text = txt.value;
      refreshPreview();
    };
    if (presetEl) presetEl.oninput = () => {
      if (schedEdit) { schedEdit.preset_text = presetEl.value; schedEdit.presetDirty = true; }
      refreshPreview();
    };
    const pApply = root.querySelector("#sjPresetApply");
    if (pApply) pApply.onclick = async () => {
      if (!schedEdit) return;
      const val = presetEl ? presetEl.value.trim() : "";
      if (!val) return toast("请先输入本卡预设文案，或点「填入全局预设」", true);
      pApply.disabled = true;
      try {
        const r = await api(`/api/expand/schedule/job/${job.id}/update`, {
          method: "POST", body: { extra_text: val },
        });
        mergeJobResult(job.id, r);
        schedEdit = null;
        renderAll();
        toast(`已把预设文案应用到排期 #${job.id}`);
        refresh();
      } catch (e) {
        toast("应用失败：" + e.message, true);
        pApply.disabled = false;
      }
    };
    const pDefault = root.querySelector("#sjPresetDefault");
    if (pDefault) pDefault.onclick = () => {
      if (presetEl) {
        presetEl.value = globalTraffic() || defaultTraffic();
        if (schedEdit) { schedEdit.preset_text = presetEl.value; schedEdit.presetDirty = true; }
        refreshPreview();
        if (!presetEl.value) toast("预设文案为空，请先到排期设置里填写", true);
      }
    };
    const pClear = root.querySelector("#sjPresetClear");
    if (pClear) pClear.onclick = async () => {
      pClear.disabled = true;
      try {
        const r = await api(`/api/expand/schedule/job/${job.id}/update`, {
          method: "POST", body: { extra_text: TRAFFIC_NONE },
        });
        mergeJobResult(job.id, r);
        schedEdit = null;
        renderAll();
        toast(`已去除排期 #${job.id} 的预设文案`);
        refresh();
      } catch (e) {
        toast("去除失败：" + e.message, true);
        pClear.disabled = false;
      }
    };
    root.querySelectorAll("[data-media-left]").forEach(b => b.onclick = () => {
      if (!schedEdit) return;
      const i = +b.dataset.mediaLeft;
      if (i > 0 && i < schedEdit.media_urls.length) {
        const arr = schedEdit.media_urls;
        [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
        renderDetail();
      }
    });
    root.querySelectorAll("[data-media-right]").forEach(b => b.onclick = () => {
      if (!schedEdit) return;
      const i = +b.dataset.mediaRight;
      const arr = schedEdit.media_urls;
      if (i >= 0 && i < arr.length - 1) {
        [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]];
        renderDetail();
      }
    });
    root.querySelectorAll("[data-media-del]").forEach(b => b.onclick = () => {
      if (!schedEdit) return;
      if (schedEdit.media_urls.length <= 1) {
        toast("至少保留 1 张图片", true);
        return;
      }
      schedEdit.media_urls.splice(+b.dataset.mediaDel, 1);
      renderDetail();
    });
    const save = root.querySelector("#sjSave");
    if (save) save.onclick = async () => {
      if (!schedEdit) return;
      if (!schedEdit.scheduled_at) return toast("请选择排期时间", true);
      if (!schedEdit.media_urls.length) return toast("至少保留 1 张图片", true);
      save.disabled = true;
      try {
        const body = {
          scheduled_at: String(schedEdit.scheduled_at).replace("T", " "),
          account_uin: schedEdit.account_uin,
          text: schedEdit.text,
          media_urls: schedEdit.media_urls,
          account_filter: curAcct || "",
        };
        if (schedEdit.presetDirty) {
          const pv = String(schedEdit.preset_text || "").trim();
          body.extra_text = pv || TRAFFIC_NONE;
        }
        await api(`/api/expand/schedule/job/${job.id}/update`, {
          method: "POST", body,
        });
        schedEdit = null;
        toast("排期修改已保存（时间已固定）");
        await refresh();
      } catch (e) {
        toast("保存失败：" + e.message, true);
        save.disabled = false;
      }
    };
    const pnow = root.querySelector("#sjPublishNow");
    if (pnow) pnow.onclick = () => publishJobNow(job.id);
    const reset = root.querySelector("#sjReset");
    if (reset) reset.onclick = () => {
      schedEdit = null;
      renderDetail();
    };
  }

  function renderDetail() {
    const box = $("#expDetail");
    if (!box) return;
    const top = box.scrollTop;
    const s = state || {};
    const running = !!(s.enabled && !s.paused);
    let body = "";
    if (tab === "channels") {
      let c = channels.find(x => x.guild_number === selectedCh);
      if (!c) {
        const first = filteredChannels()[0];
        c = first || null;
        selectedCh = c ? c.guild_number : null;
      }
      body = channelDetail(c);
    } else if (tab === "schedule") {
      const schRows = ((state && state.schedule && state.schedule.scheduled) || []);
      const sel = (selectedJob !== null && selectedJob !== undefined)
        ? schRows.find(j => String(j.id) === String(selectedJob)) : null;
      if (sel) {
        body = scheduleJobDetail(sel);
      } else {
        selectedJob = null;
        body = scheduleDetail();
      }
    } else if (tab === "published") {
      body = jobDetail();
    } else if (tab === "pool") {
      body = poolDetail();
    } else if (tab === "accounts") {
      body = curAcct ? accountDetail() : allAccountsView();
    } else {
      body = jobDetail();
    }
    const tabTitle = ({ channels: "频道", schedule: "排期", published: "已发布", pool: "已通过", accounts: "账号", jobs: "记录" })[tab] || "";
    const ca = curAccount();
    const ctx = `<div class="exp-context">
      <div class="exp-ctx-left">
        ${curAcct ? `<img class="exp-ctx-avatar" src="/api/avatar?uin=${encodeURIComponent(curAcct)}" alt="" onerror="this.classList.add('hidden')">` : ""}
        <div class="exp-ctx-title">${esc(curAcct ? (ca && ca.name ? ca.name : curAcct) : "全部账号")}${curAcct ? ` <span class="muted">${esc(curAcct)}</span>` : ""} · ${tabTitle}</div>
      </div>
      <div class="exp-ctx-sub">${esc(statusText())}</div>
    </div>`;
    const openDetails = [...box.querySelectorAll("details.more-ops")].map(d => d.open);
    box.innerHTML = `<div class="post">${ctx}${body}</div>`;
    box.querySelectorAll("details.more-ops").forEach((d, i) => {
      if (openDetails[i] !== undefined) d.open = openDetails[i];
    });
    box.scrollTop = top;

    if (tab === "pool") {
      const sel = $("#poolPick");
      if (sel && poolPickVal && [...sel.options].some(o => o.value === poolPickVal)) sel.value = poolPickVal;
      if (sel) sel.onchange = () => { poolPickVal = sel.value; };
      const add = $("#btnPoolAdd");
      if (add) add.onclick = async () => {
        const pid = +($("#poolPick").value || 0);
        if (!pid) return;
        try {
          await api("/api/expand/pool/add", { method: "POST", body: { post_ids: [pid] } });
          $("#poolHint").textContent = `已标记为已通过 #${pid}`;
          await loadPool();
        } catch (e) { $("#poolHint").textContent = "加入失败：" + e.message; }
      };
      box.querySelectorAll("[data-pool-del]").forEach(b => {
        b.onclick = async () => {
          const pid = b.dataset.poolDel;
          if (!confirm(`取消通过帖子 #${pid}？\n\n帖子本身仍保留在发布台内容库里，只是不再被频道扩展复用。`)) return;
          try {
            await api("/api/expand/pool/remove", { method: "POST", body: { post_id: +pid } });
            toast(`已取消通过 #${pid}`);
            await loadPool();
          } catch (e) { toast("取消通过失败：" + e.message, true); }
        };
      });
    }
    if (tab === "channels") {
      bindChannelButtons(box);
    }
    if (tab === "schedule") {
      bindSchedule(box);
      const schRows = ((state && state.schedule && state.schedule.scheduled) || []);
      const selJob = (selectedJob !== null && selectedJob !== undefined)
        ? schRows.find(j => String(j.id) === String(selectedJob)) : null;
      if (selJob) bindScheduleEditor(box, selJob);
      box.querySelectorAll("[data-sched-back]").forEach(b => b.onclick = () => {
        selectedJob = null; schedEdit = null;
        renderAll();
      });
    }
    if (tab === "accounts") {
      if (curAcct) {
        box.querySelectorAll("[data-resume]").forEach(b => b.onclick = async () => {
          await api("/api/expand/account/resume", { method: "POST", body: { uin: b.dataset.resume } });
          await refresh();
        });
        if (!acctDetail || String(acctDetailUin || "") !== String(curAcct)) {
          if (!acctLoading) loadAccountDetail(curAcct);
        }
      } else {
        box.querySelectorAll(".exp-account-tile").forEach(el => {
          el.onclick = () => switchAcct(el.dataset.acct || "");
        });
      }
    }
    if (tab === "published") {
      const rsBtn = box.querySelector("#rsBtn");
      if (rsBtn) rsBtn.onclick = async () => {
        const atEl = box.querySelector("#rsAt");
        const at = (atEl ? atEl.value : "").replace("T", " ").trim();
        if (!at) return toast("请选择重新排期时间", true);
        if (!confirm(`将已发布 #${selectedJob} 重新排期到 ${at}？\n\n会在原频道再发布一次，原已发布的帖子不会删除。`)) return;
        rsBtn.disabled = true;
        try {
          const r = await api(`/api/expand/schedule/job/${selectedJob}/reschedule`, {
            method: "POST", body: { scheduled_at: at },
          });
          const newAt = (r.job && r.job.scheduled_at) || at;
          toast(`已重新排期 #${selectedJob}：${newAt}`);
          tab = "schedule"; schedEdit = null; selectedJob = +((r.job && r.job.id) || selectedJob);
          document.querySelectorAll("#expTabs .seg").forEach(x => x.classList.toggle("active", x.dataset.tab === tab));
          await refresh();
        } catch (e) {
          toast("重新排期失败：" + e.message, true);
          rsBtn.disabled = false;
        }
      };
    }
  }

  function renderAll() {
    renderState();
    renderAcctSwitch();
    renderSide();
    const box = $("#expDetail");
    const ae = document.activeElement;
    if (tab === "schedule" && box && ae && box.contains(ae) &&
        ["INPUT", "SELECT", "TEXTAREA"].includes(ae.tagName)) return;
    renderDetail();
  }

  /* ---------------- 加载 ---------------- */
  async function loadPool() {
    try {
      const poolQs = [];
      if (query) poolQs.push("q=" + encodeURIComponent(query));
      if (curAcct) poolQs.push("account=" + encodeURIComponent(curAcct));
      const candQs = query ? ("?q=" + encodeURIComponent(query)) : "";
      const [pl, cd] = await Promise.all([
        api("/api/expand/pool" + (poolQs.length ? "?" + poolQs.join("&") : "")),
        api("/api/expand/pool/candidates" + candQs),
      ]);
      pool = pl.posts || []; poolCands = cd.posts || [];
      renderAll();
    } catch (e) { toast("加载已通过失败：" + e.message, true); }
  }

  async function refresh() {
    try {
      const [st, ch, jb] = await Promise.all([
        api(withAcct("/api/expand/state")),
        api(withAcct("/api/expand/channels")),
        api(withAcct("/api/expand/deliveries")),
      ]);
      state = st; channels = ch.channels || []; jobs = jb.jobs || [];
      await loadPool();
      const hint = $("#hint");
      if (hint && hint.textContent.includes("加载中")) hint.textContent = "";
      if (tab === "accounts" && curAcct) {
        try {
          const d = await api("/api/expand/account_detail?uin=" + encodeURIComponent(curAcct));
          if (String(curAcct) === String(d.account && d.account.uin)) {
            acctDetail = d; acctDetailUin = curAcct;
            renderAll();
          }
        } catch (e) { /* 自动刷新失败不打扰 */ }
      }
    } catch (e) {
      const sl = $("#statusLine");
      if (sl) sl.textContent = "刷新失败：" + e.message;
      else toast("刷新失败：" + e.message, true);
    }
  }

  async function startAction(path, body, text) {
    try {
      // keepalive：请求已提交后即使马上点别的页面/关闭当前页，也不会被浏览器中止；
      // 服务端收到后也是立刻起后台线程跑任务。
      await api(path, { method: "POST", body: body || {}, keepalive: true });
      $("#hint").textContent = text;
      refresh();
      if (path === "/api/expand/discover" || path === "/api/expand/join") {
        setTimeout(() => { refresh(); }, 600);
        setTimeout(() => { refresh(); }, 1600);
      }
    } catch (e) { $("#hint").textContent = e.message; }
  }

  /* ---------------- 事件绑定 ---------------- */
  $("#expTabs").addEventListener("click", (e) => {
    const b = e.target.closest(".seg");
    if (!b) return;
    tab = b.dataset.tab;
    if (tab === "schedule" || tab === "published") { selectedJob = null; schedEdit = null; }
    document.querySelectorAll("#expTabs .seg").forEach(x => x.classList.toggle("active", x === b));
    renderSide();
    renderDetail();
  });

  let searchTmr;
  $("#expSearch").addEventListener("input", (e) => {
    query = e.target.value.trim().toLowerCase();
    renderSide();
    renderDetail();
    clearTimeout(searchTmr);
    searchTmr = setTimeout(loadPool, 350);
  });

  $("#btnDiscover").onclick = () => startAction("/api/expand/discover",
    { keywords: $("#kwInput").value.trim() || undefined }, "已开始发现并自动加入（后台执行，可暂停）…");
  const btnPauseTask = $("#btnPauseTask");
  if (btnPauseTask) btnPauseTask.onclick = async () => {
    const cur = !!((state && state.status && state.status.paused));
    try {
      const r = await api("/api/expand/task/pause", {
        method: "POST", body: { paused: !cur }, keepalive: true,
      });
      if (state && r.status) state.status = r.status;
      toast(!cur ? "已暂停：当前步骤完成后停住" : "已继续任务");
      await refresh();
    } catch (e) { toast("暂停操作失败：" + e.message, true); }
  };
  $("#btnJoin").onclick = () => startAction("/api/expand/join", {}, "已开始自动加入…");
  $("#btnRun").onclick = () => startAction("/api/expand/run", {}, "已触发一次发布…");
  $("#btnToggle").onclick = async () => {
    const want = !(state && state.enabled);
    await startAction("/api/expand/control", { enabled: want }, want ? "扩展已开启" : "扩展已关闭");
  };
  $("#btnAdd").onclick = async () => {
    try {
      await api("/api/expand/channels", { method: "POST", body: { guild_number: $("#chAdd").value.trim() } });
      $("#chAdd").value = ""; $("#addHint").textContent = "已添加";
      await refresh();
    } catch (e) { $("#addHint").textContent = e.message; }
  };

  const expAcctBtn = $("#expAcctBtn");
  if (expAcctBtn) {
    expAcctBtn.onclick = (e) => {
      e.stopPropagation();
      const menu = $("#expAcctMenu");
      const willOpen = menu.classList.contains("hidden");
      renderAcctSwitch(true);
      menu.classList.toggle("hidden", !willOpen);
      expAcctBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    };
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".exp-acct-wrap")) closeAcctMenu();
  });
  renderAcctSwitch(true);
  initResizer();
  initSideDrawer();
  refresh().then(() => { timer = setInterval(refresh, 5000); });
})();
