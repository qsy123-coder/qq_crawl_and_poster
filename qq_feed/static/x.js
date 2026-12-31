(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  let state = null;
  let tab = "accounts";
  let selAccountId = null;
  let selTweetId = null;
  let addingAccount = false;
  let newTweet = false;

  const STATUS_CLS = {
    warming: "badge warn", active: "badge ok", limited: "badge bad",
    need_login: "badge", paused: "badge",
  };
  const TWEET_STATUS = {
    draft: ["草稿", "badge"], queued: ["已入队", "badge lake"],
    published: ["已发布", "badge ok"], failed: ["失败", "badge bad"],
  };
  const ACTION_LABEL = {
    browse: "浏览", follow: "关注", like: "点赞", profile: "改资料",
    secure: "账号安全", tweet: "发推", none: "未操作",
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
    toast._t = setTimeout(() => t.classList.remove("show"), 2600);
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

  function accountById(id) {
    return (state && state.accounts || []).find(a => Number(a.id) === Number(id)) || null;
  }
  function tweetById(id) {
    return (state && state.tweets || []).find(t => Number(t.id) === Number(id)) || null;
  }
  function initialOf(a) {
    const h = String((a && a.handle) || "?").replace("@", "");
    return h ? h.slice(0, 1).toUpperCase() : "?";
  }

  function renderStrip() {
    const sp = (state && state.strip) || {};
    $("#stripAccounts").textContent = `账号 ${sp.accounts || 0}`;
    $("#stripWarming").textContent = `养号中 ${sp.warming || 0}`;
    $("#stripActive").textContent = `正常 ${sp.active || 0}`;
    $("#stripLimited").textContent = `受限 ${sp.limited || 0}`;
    $("#stripDrafts").textContent = `草稿 ${sp.drafts || 0}`;
    $("#stripQueued").textContent = `队列 ${sp.queued || 0}`;
    $("#stripToday").textContent = `今日已发 ${sp.published_today || 0}`;
    $("#stripIp").textContent = `代理出口 ${sp.last_ip || "未检测"}`;
    $("#xHint").textContent = state ? `读取于 ${state.today}` : "读取状态…";
  }

  function renderTabs() {
    const accs = (state && state.accounts) || [];
    const tws = (state && state.tweets) || [];
    $("#c-accounts").textContent = String(accs.length);
    $("#c-queue").textContent = String(tws.filter(t => t.status === "draft" || t.status === "queued").length);
    $("#c-history").textContent = String(tws.filter(t => t.status === "published" || t.status === "failed").length);
    $$("#xTabs .seg").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  }

  function renderList() {
    const box = $("#xList");
    if (!state) { box.innerHTML = ""; return; }
    if (tab === "accounts") {
      const accs = state.accounts || [];
      $("#xSideHint").textContent = "点击账号管理代理、养号与登录窗口";
      if (!accs.length) {
        box.innerHTML = '<div class="x-empty">还没有账号，点右上「导入本地 Profile」或新建</div>';
        return;
      }
      box.innerHTML = accs.map(a => `<div class="x-row${Number(selAccountId) === Number(a.id) && !addingAccount ? " active" : ""}" data-acc="${a.id}">
        <span class="x-ava">${escapeHtml(initialOf(a))}</span>
        <div class="x-row-main">
          <div class="x-row-title">${escapeHtml(a.handle)} <span class="badge ${STATUS_CLS[a.status] || "badge"}">${escapeHtml(a.status_label || a.status)}</span></div>
          <div class="x-row-sub">${escapeHtml(a.display_name || "—")}</div>
          <div class="x-row-meta">${escapeHtml(a.stage_name || "")} · 今日养号 ${a.today_logged || 0} 条</div>
        </div>
      </div>`).join("");
      return;
    }
    const list = (state.tweets || []).filter(t => (tab === "queue"
      ? (t.status === "draft" || t.status === "queued")
      : (t.status === "published" || t.status === "failed")));
    $("#xSideHint").textContent = tab === "queue"
      ? "草稿与定时队列；复制文案后到 X 人工发布" : "已发布 / 失败推文记录";
    if (!list.length) {
      box.innerHTML = `<div class="x-empty">${tab === "queue" ? "队列为空，点「新建推文」" : "暂无发布历史"}</div>`;
      return;
    }
    box.innerHTML = list.map(t => {
      const st = TWEET_STATUS[t.status] || [t.status, "badge"];
      const content = String(t.content || "").replace(/\s+/g, " ").slice(0, 80);
      const when = t.status === "published" ? (t.published_at || "") : (t.scheduled_at || "");
      return `<div class="x-tweet-card${Number(selTweetId) === Number(t.id) && !newTweet ? " active" : ""}" data-tw="${t.id}">
        <div class="x-tweet-head">
          <span class="${st[1]}">${st[0]}</span>
          <span class="hint">${escapeHtml(t.account_handle || "未指定账号")}</span>
        </div>
        <div class="x-tweet-preview">${escapeHtml(content || "（空）")}</div>
        <div class="x-row-meta">${escapeHtml(when || "未设置时间")}</div>
      </div>`;
    }).join("");
  }

  function accountDetailHtml(a) {
    const stageOpts = Object.entries(state.stages || {}).map(([k, v]) =>
      `<option value="${k}"${Number(a.warmup_stage) === Number(k) ? " selected" : ""}>${escapeHtml(v.name)}</option>`).join("");
    const statusOpts = Object.entries(state.statuses || {}).map(([k, v]) =>
      `<option value="${k}"${a.status === k ? " selected" : ""}>${escapeHtml(v)}</option>`).join("");
    const checkCls = a.last_check_ok ? "x-check-ok" : (a.last_check_at ? "x-check-bad" : "");
    const checkText = a.last_check_at
      ? `${a.last_check_ok ? "代理/登录检测正常" : "检测异常"}：IP ${escapeHtml(a.last_check_ip || "—")} · ${escapeHtml(a.last_check_country || "—")} · x.com HTTP ${a.last_check_x || 0} · ${a.last_check_latency_ms || 0}ms` + (a.last_check_error ? ` · ${escapeHtml(a.last_check_error)}` : "")
      : "尚未检测代理与登录状态";
    const actions = (a.stage_actions || []).map(x =>
      `<option value="${x.key}">${escapeHtml(x.label)}</option>`).join("");
    const logs = (a.logs || []).map(l => `<tr>
      <td>${escapeHtml(l.date)}</td>
      <td>${escapeHtml(ACTION_LABEL[l.action] || l.action)}</td>
      <td>${escapeHtml(l.note || "")}</td>
      <td><button class="btn ghost small" data-act="del-log" data-id="${l.id}">删除</button></td>
    </tr>`).join("");
    return `<div class="post">
      <div class="post-head">
        <div class="post-badges">
          <span class="blob-badge st-published">${escapeHtml(a.handle)}</span>
          <span class="badge ${STATUS_CLS[a.status] || "badge"}">${escapeHtml(a.status_label || a.status)}</span>
          <span class="badge lake">${escapeHtml(a.stage_name || "")}</span>
        </div>
        <h2 class="post-title">${escapeHtml(a.display_name || a.handle)}</h2>
        <div class="post-meta"><span>Profile：${escapeHtml(a.profile_dir || "未绑定")}</span></div>
      </div>

      <div class="card-block">
        <div class="card-head"><h3>账号资料与代理</h3><span class="card-hint">修改后点保存</span></div>
        <div class="fields">
          <label class="field"><span>Handle</span><input class="input" id="xaHandle" value="${escapeHtml(a.handle || "")}"></label>
          <label class="field"><span>显示名称</span><input class="input" id="xaName" value="${escapeHtml(a.display_name || "")}"></label>
          <label class="field"><span>状态</span><select class="select full" id="xaStatus">${statusOpts}</select></label>
          <label class="field"><span>养号阶段</span><select class="select full" id="xaStage">${stageOpts}</select></label>
          <label class="field full"><span>本地 Chrome Profile 目录</span><input class="input" id="xaProfile" value="${escapeHtml(a.profile_dir || "")}" placeholder="_tmp/x_profile_xxx"></label>
          <label class="field full"><span>代理（socks5://127.0.0.1:10808 或 http://...；留空=系统代理/直连）</span><input class="input" id="xaProxy" value="${escapeHtml(a.proxy_server || "")}" placeholder="socks5://127.0.0.1:10808"></label>
          <label class="field full"><span>备注</span><textarea class="ta sm" id="xaNote" rows="2">${escapeHtml(a.note || "")}</textarea></label>
        </div>
        <div class="form-actions">
          <button class="btn primary" data-act="save-account">保存资料</button>
          <button class="btn danger" data-act="delete-account">删除账号</button>
        </div>
      </div>

      <div class="card-block">
        <div class="card-head"><h3>代理与登录窗口</h3><span class="card-hint" id="xCheckHint">${escapeHtml(a.last_check_at ? `上次检测 ${a.last_check_at}` : "")}</span></div>
        <div class="x-check ${checkCls}" id="xCheckBox">${checkText}</div>
        <div class="form-row x-actions-row">
          <button class="btn primary" data-act="check-account">检测代理与状态</button>
          <button class="btn ghost" data-act="tunnel-account">确认/启动代理隧道</button>
          <button class="btn ghost" data-act="open-account">打开 X 登录窗口</button>
          <button class="btn ghost" data-act="open-compose">打开发帖窗口</button>
        </div>
        <div class="hint">打开窗口会使用该账号独立 Chrome profile 和上面的代理；关掉窗口不影响数据。</div>
      </div>

      <div class="card-block">
        <div class="card-head"><h3>养号计划</h3><span class="card-hint">今日已记录 ${a.today_logged || 0} 条</span></div>
        <div class="x-stage-box">
          <b>${escapeHtml(a.stage_name || "")}</b>
          <p class="hint">${escapeHtml(a.stage_desc || "")}</p>
        </div>
        <div class="form-row">
          <select class="select" id="xWarmAction">${actions}</select>
          <input class="input w-320" id="xWarmNote" placeholder="备注（如：刷了首页和 anime 搜索 8 分钟）">
          <button class="btn primary" data-act="add-log">记录今日动作</button>
          <button class="btn ghost" data-act="advance-stage">推进到下一阶段</button>
        </div>
        <div class="tbl-wrap">
          <table class="tbl">
            <thead><tr><th>日期</th><th>动作</th><th>备注</th><th></th></tr></thead>
            <tbody>${logs || '<tr><td colspan="4" class="hint">还没有养号记录</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    </div>`;
  }

  function addAccountHtml() {
    const statusOpts = Object.entries(state.statuses || {}).map(([k, v]) =>
      `<option value="${k}"${k === "need_login" ? " selected" : ""}>${escapeHtml(v)}</option>`).join("");
    return `<div class="post">
      <div class="post-head">
        <div class="post-badges"><span class="blob-badge st-pending">新增账号</span></div>
        <h2 class="post-title">新增 X 账号</h2>
        <div class="post-meta"><span>填写 handle、本地 profile 目录与代理</span></div>
      </div>
      <div class="card-block">
        <div class="fields">
          <label class="field"><span>Handle</span><input class="input" id="xnHandle" placeholder="@name"></label>
          <label class="field"><span>显示名称</span><input class="input" id="xnName"></label>
          <label class="field"><span>状态</span><select class="select full" id="xnStatus">${statusOpts}</select></label>
          <label class="field full"><span>本地 Chrome Profile 目录</span><input class="input" id="xnProfile" placeholder="_tmp/x_profile_xxx"></label>
          <label class="field full"><span>代理</span><input class="input" id="xnProxy" value="${escapeHtml((state.config && state.config.default_proxy) || "")}" placeholder="socks5://127.0.0.1:10808"></label>
          <label class="field full"><span>备注</span><textarea class="ta sm" id="xnNote" rows="2"></textarea></label>
        </div>
        <div class="form-actions">
          <button class="btn primary" data-act="create-account">创建账号</button>
          <button class="btn ghost" data-act="cancel-add">取消</button>
        </div>
      </div>
    </div>`;
  }

  function tweetEditorHtml(tw, isNew) {
    const accounts = state.accounts || [];
    const t = tw || { account_id: (selAccountId || (accounts[0] && accounts[0].id) || 0), content: "", scheduled_at: "", status: "draft", note: "", tweet_url: "", error: "" };
    const accOpts = accounts.map(a => `<option value="${a.id}"${Number(t.account_id) === Number(a.id) ? " selected" : ""}>${escapeHtml(a.handle)} (${escapeHtml(a.status_label || a.status)})</option>`).join("");
    const content = String(t.content || "");
    const scheduledVal = String(t.scheduled_at || "").replace(" ", "T").slice(0, 16);
    const stOpts = ["draft", "queued", "published", "failed"].map(s =>
      `<option value="${s}"${t.status === s ? " selected" : ""}>${TWEET_STATUS[s][0]}</option>`).join("");
    const isSaved = !isNew && t.id;
    return `<div class="post">
      <div class="post-head">
        <div class="post-badges">
          <span class="blob-badge st-pending">${isNew ? "新建推文" : "推文 #" + t.id}</span>
          ${isSaved ? `<span class="badge ${(TWEET_STATUS[t.status] || ["", "badge"])[1]}">${(TWEET_STATUS[t.status] || [t.status])[0]}</span>` : ""}
        </div>
        <h2 class="post-title">${isNew ? "新建推文" : "编辑推文"}</h2>
        <div class="post-meta"><span>先保存草稿/入队；实际发推由你复制文案并在 X 窗口确认发布后标记</span></div>
      </div>
      <div class="card-block">
        <div class="fields">
          <label class="field"><span>发布账号</span><select class="select full" id="xtAccount">${accOpts || '<option value="0">（暂无账号）</option>'}</select></label>
          <label class="field"><span>计划时间（可选）</span><input class="input" id="xtSched" type="datetime-local" value="${escapeHtml(scheduledVal)}"></label>
          <label class="field full">
            <span>推文正文 <span class="counter" id="xtCounter">${content.length}/280</span></span>
            <textarea class="ta sm" id="xtContent" rows="6" maxlength="280" placeholder="推文正文（≤280 字）">${escapeHtml(content)}</textarea>
          </label>
          <label class="field"><span>状态</span><select class="select full" id="xtStatus">${stOpts}</select></label>
          <label class="field"><span>备注</span><input class="input" id="xtNote" value="${escapeHtml(t.note || "")}"></label>
          <label class="field full"><span>推文链接（发布后回填）</span><input class="input" id="xtUrl" value="${escapeHtml(t.tweet_url || "")}" placeholder="https://x.com/账号/status/..."></label>
          <label class="field full"><span>失败原因（可选）</span><input class="input" id="xtError" value="${escapeHtml(t.error || "")}"></label>
        </div>
        <div class="form-row x-actions-row">
          <button class="btn" data-act="save-tweet" data-status="draft">保存草稿</button>
          <button class="btn primary" data-act="save-tweet" data-status="queued">保存并排入队列</button>
          ${isSaved ? '<button class="btn ghost" data-act="copy-tweet">复制文案</button>' : ""}
          ${isSaved ? '<button class="btn ghost" data-act="open-compose-tweet">打开 X 发帖窗口</button>' : ""}
          ${isSaved ? '<button class="btn primary" data-act="mark-published">标记已发布</button>' : ""}
          ${isSaved ? '<button class="btn ghost" data-act="mark-failed">标记失败</button>' : ""}
          ${isSaved ? '<button class="btn danger" data-act="delete-tweet">删除</button>' : ""}
        </div>
        <div class="hint">提示：X 发帖窗口打开后粘贴文案发布；发布成功把推文链接填到上方「推文链接」再点「标记已发布」。</div>
      </div>
      ${isSaved && t.published_at ? `<div class="card-block">
        <div class="card-head"><h3>发布记录</h3></div>
        <div class="kv"><b>发布时间</b><span>${escapeHtml(t.published_at)}</span></div>
        ${t.tweet_url ? `<div class="kv"><b>链接</b><a href="${escapeHtml(t.tweet_url)}" target="_blank" rel="noreferrer">${escapeHtml(t.tweet_url)}</a></div>` : ""}
        ${t.error ? `<div class="kv"><b>错误</b><span class="m-err">${escapeHtml(t.error)}</span></div>` : ""}
      </div>` : ""}
    </div>`;
  }

  function renderRight() {
    const box = $("#xRight");
    if (!state) { box.innerHTML = '<div class="x-empty right">读取中…</div>'; return; }
    if (tab === "accounts") {
      if (addingAccount) { box.innerHTML = addAccountHtml(); return; }
      const a = accountById(selAccountId) || (state.accounts || [])[0];
      box.innerHTML = a ? accountDetailHtml(a) : `<div class="x-empty right">还没有账号。点顶部「导入本地 Profile」自动扫描本地 Chrome 配置，或右上「新建推文」旁的账号列表添加。</div>`;
      return;
    }
    if (tab === "queue") {
      if (newTweet) { box.innerHTML = tweetEditorHtml(null, true); return; }
      const t = tweetById(selTweetId);
      if (!t) {
        if (selTweetId) { box.innerHTML = '<div class="x-empty right">推文不存在</div>'; return; }
        const first = (state.tweets || []).find(x => x.status === "draft" || x.status === "queued");
        if (first) { selTweetId = first.id; box.innerHTML = tweetEditorHtml(first, false); return; }
        box.innerHTML = '<div class="x-empty right">队列为空。点右上「新建推文」创建草稿或排入发布队列。</div>';
        return;
      }
      box.innerHTML = tweetEditorHtml(t, false);
      return;
    }
    // history
    const t = tweetById(selTweetId) || (state.tweets || []).find(x => x.status === "published" || x.status === "failed");
    if (!t) { box.innerHTML = '<div class="x-empty right">暂无发布历史</div>'; return; }
    selTweetId = t.id;
    box.innerHTML = tweetEditorHtml(t, false);
  }

  function renderAll() {
    if (!state) return;
    renderStrip();
    renderTabs();
    renderList();
    renderRight();
  }

  async function load() {
    state = await api("/api/x/state");
    if (!selAccountId && state.accounts.length) selAccountId = state.accounts[0].id;
    if (selAccountId && !accountById(selAccountId)) selAccountId = state.accounts[0] ? state.accounts[0].id : null;
    renderAll();
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(() => true).catch(() => fallbackCopy(text));
    }
    return Promise.resolve(fallbackCopy(text));
  }
  function fallbackCopy(text) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.classList.add("hidden");
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  function accountFields() {
    return {
      id: selAccountId,
      handle: $("#xaHandle").value,
      display_name: $("#xaName").value,
      proxy_server: $("#xaProxy").value.trim(),
      status: $("#xaStatus").value,
      warmup_stage: Number($("#xaStage").value || 1),
      profile_dir: $("#xaProfile").value.trim(),
      note: $("#xaNote").value,
    };
  }
  function tweetFields(forcedStatus) {
    const sched = ($("#xtSched") && $("#xtSched").value || "").replace("T", " ");
    return {
      id: newTweet ? 0 : (selTweetId || 0),
      account_id: Number($("#xtAccount").value || 0),
      content: $("#xtContent").value,
      scheduled_at: sched ? sched + (sched.length === 16 ? ":00" : "") : "",
      status: forcedStatus || ($("#xtStatus") && $("#xtStatus").value) || "draft",
      note: $("#xtNote").value,
      tweet_url: $("#xtUrl") ? $("#xtUrl").value.trim() : "",
      error: $("#xtError") ? $("#xtError").value.trim() : "",
    };
  }

  async function act(name, el) {
    try {
      if (name === "save-account") {
        await api("/api/x/accounts/update", { method: "POST", body: accountFields() });
        toast("账号资料已保存");
        await load();
      } else if (name === "delete-account") {
        if (!confirm("确定删除该账号及其养号日志和推文？本地 Chrome profile 不会被删除。")) return;
        await api("/api/x/accounts/delete", { method: "POST", body: { id: selAccountId } });
        selAccountId = null;
        toast("账号已删除");
        await load();
      } else if (name === "check-account") {
        el.disabled = true; el.textContent = "检测中…";
        const r = await api("/api/x/accounts/check", { method: "POST", body: { id: selAccountId } });
        toast(r.ok ? `代理正常：${r.ip} · x.com ${r.x_status}` : `检测失败：${r.error || "未知错误"}`);
        await load();
      } else if (name === "tunnel-account") {
        const r = await api("/api/x/accounts/tunnel", { method: "POST", body: { id: selAccountId } });
        toast(r.detail || (r.ok ? "代理隧道就绪" : (r.error || "失败")));
      } else if (name === "open-account" || name === "open-compose") {
        const r = await api("/api/x/accounts/open", {
          method: "POST", body: { id: selAccountId, url: name === "open-compose" ? "compose" : "" },
        });
        toast(`已打开窗口：${r.url || ""}`);
      } else if (name === "add-log") {
        const a = accountById(selAccountId);
        await api("/api/x/warmup/log", {
          method: "POST",
          body: { account_id: selAccountId, action: $("#xWarmAction").value, note: $("#xWarmNote").value },
        });
        toast("养号记录已保存");
        await load();
      } else if (name === "del-log") {
        await api("/api/x/warmup/log/delete", { method: "POST", body: { id: Number(el.dataset.id) } });
        await load();
      } else if (name === "advance-stage") {
        const a = accountById(selAccountId);
        if (!a) return;
        if (Number(a.warmup_stage) >= 4) { toast("已在最高阶段"); return; }
        const r = await api("/api/x/warmup/stage", { method: "POST", body: { account_id: selAccountId } });
        toast(`已推进到：${(r.account && r.account.warmup_stage) || ""}`);
        await load();
      } else if (name === "create-account") {
        const body = {
          handle: $("#xnHandle").value.trim(),
          display_name: $("#xnName").value,
          profile_dir: $("#xnProfile").value.trim(),
          proxy_server: $("#xnProxy").value.trim(),
          status: $("#xnStatus").value,
          note: $("#xnNote").value,
        };
        const r = await api("/api/x/accounts/add", { method: "POST", body });
        selAccountId = r.account.id;
        addingAccount = false;
        toast("账号已创建");
        await load();
      } else if (name === "cancel-add") {
        addingAccount = false; renderAll();
      } else if (name === "save-tweet") {
        const st = el.dataset.status || "draft";
        const r = await api("/api/x/tweets/save", { method: "POST", body: tweetFields(st) });
        newTweet = false;
        selTweetId = r.tweet.id;
        toast(st === "queued" ? "已保存并排入队列" : "草稿已保存");
        await load();
      } else if (name === "delete-tweet") {
        if (!confirm("确定删除这条推文？")) return;
        await api("/api/x/tweets/delete", { method: "POST", body: { id: selTweetId } });
        selTweetId = null;
        toast("已删除");
        await load();
      } else if (name === "copy-tweet") {
        const t = tweetById(selTweetId);
        if (!t) return;
        const ok = await copyText(t.content || "");
        toast(ok ? "文案已复制" : "复制失败，请手动选中复制");
      } else if (name === "open-compose-tweet") {
        const t = tweetById(selTweetId);
        const aid = t ? t.account_id : selAccountId;
        const r = await api("/api/x/accounts/open", { method: "POST", body: { id: aid, url: "compose" } });
        toast(`已打开 X 发帖窗口：${r.url || ""}`);
      } else if (name === "mark-published") {
        const f = tweetFields();
        const r = await api("/api/x/tweets/status", {
          method: "POST", body: { id: selTweetId, status: "published", tweet_url: f.tweet_url },
        });
        toast("已标记为已发布");
        await load();
      } else if (name === "mark-failed") {
        const f = tweetFields();
        await api("/api/x/tweets/status", {
          method: "POST", body: { id: selTweetId, status: "failed", error: f.error || "发布失败" },
        });
        toast("已标记为失败");
        await load();
      }
    } catch (e) {
      toast(e.message);
    }
  }

  function initResizer() {
    const handle = $("#resizer"), layout = $(".layout");
    if (!handle || !layout) return;
    const MIN = 320, MAX = 820;
    const saved = parseInt(localStorage.getItem("qqfeed.sideW") || "", 10);
    if (saved >= MIN && saved <= MAX) layout.style.setProperty("--side-w", saved + "px");
    let dragging = false, startX = 0, startW = 0;
    handle.addEventListener("mousedown", (e) => {
      dragging = true; startX = e.clientX; startW = $(".sidebar").getBoundingClientRect().width;
      handle.classList.add("drag"); e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const w = Math.min(MAX, Math.max(MIN, startW + e.clientX - startX));
      layout.style.setProperty("--side-w", w + "px");
    });
    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false; handle.classList.remove("drag");
      try { localStorage.setItem("qqfeed.sideW", String(Math.round($(".sidebar").getBoundingClientRect().width))); } catch (e) { /* 忽略 */ }
    });
    handle.addEventListener("dblclick", () => {
      layout.style.setProperty("--side-w", "400px");
      try { localStorage.setItem("qqfeed.sideW", "400"); } catch (e) { /* 忽略 */ }
    });
  }

  function bind() {
    $("#btnRefresh").onclick = () => load().then(() => toast("已刷新")).catch(e => toast(e.message));
    $("#btnImport").onclick = async () => {
      try {
        const r = await api("/api/x/import", { method: "POST", body: {} });
        toast(`已导入 ${r.count} 个本地 Profile`);
        await load();
      } catch (e) { toast(e.message); }
    };
    $("#xTabs").onclick = (e) => {
      const b = e.target.closest(".seg");
      if (!b) return;
      tab = b.dataset.tab;
      addingAccount = false;
      if (tab !== "queue") newTweet = false;
      if (tab === "accounts") selAccountId = selAccountId || ((state.accounts || [])[0] || {}).id;
      renderAll();
    };
    $("#xList").onclick = (e) => {
      const row = e.target.closest("[data-acc]");
      if (row) {
        selAccountId = Number(row.dataset.acc); addingAccount = false; renderAll(); return;
      }
      const tw = e.target.closest("[data-tw]");
      if (tw) {
        selTweetId = Number(tw.dataset.tw); newTweet = false; renderAll();
      }
    };
    $("#btnNewTweet").onclick = () => {
      tab = "queue"; newTweet = true; selTweetId = null; addingAccount = false;
      renderAll();
    };
    $("#xRight").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-act]");
      if (btn) { act(btn.dataset.act, btn); return; }
      // 账号tab里找不到账号时可直接新建
    });
    $("#xRight").addEventListener("input", (e) => {
      if (e.target && e.target.id === "xtContent") {
        const n = e.target.value.length;
        const c = $("#xtCounter");
        if (c) { c.textContent = `${n}/280`; c.classList.toggle("over", n > 280); }
      }
    });
  }

  bind();
  initResizer();
  load().catch(e => toast("加载失败：" + e.message));
})();
