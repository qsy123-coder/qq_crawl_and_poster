/* QQ频道发布台 */
const S = {
  status: 'pending', posts: [], page: 1, total: 0,
  current: null, media: [], dirty: false, state: {}, q: '', busy: false,
  selected: new Set(), lastIdx: null, lb: null, loading: false, lastCounts: '',
  account: '', source: '', sort: 'newest',
  sourceCounts: {}, sourceCountsLoaded: false, avatarSig: '',
  badSig: '', warnSig: '', overdueSig: '', firstState: true,
  targets: [],
};

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const isVideoUrl = (u) => /\.(mp4|webm|mov|m4v)(\?|$)/i.test(String(u || ''));
const esc = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;');

const STATUS_LABEL = {
  pending: '待审核', approved: '已通过', scheduled: '已排期', publishing: '发布中',
  published: '已发布', failed: '发布失败', rejected: '已跳过',
  deleted: '已删除', deleting: '删除中',
};

function emptyState(msg = '左侧选一条帖子开始审核', hint = '只有通过审核的帖子才会进入发布队列') {
  return `<div class="empty-state"><span class="empty-mark" aria-hidden="true"></span><p>${esc(msg)}</p>${
    hint ? `<span class="empty-hint">${esc(hint)}</span>` : ''}</div>`;
}

function toast(msg, isErr) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast' + (isErr ? ' err' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add('hidden'), 2600);
}

async function rampAction(act) {
  if (act === 'rollback' && !confirm('回退一档并暂停爬坡？')) return;
  try {
    const r = await api(`/api/publish/ramp/${act}`, { method: 'POST', body: {} });
    const t = (r.ramp || {}).target || ((r.to !== undefined) ? r.to : '');
    toast(act === 'advance' ? `已晋级到 ${t} 条/运营日`
      : act === 'rollback' ? `已回退到 ${t} 条/运营日`
      : act === 'resume' ? '已继续爬坡（重新观察 2 个运营日）' : '已重置爬坡');
    await loadState();
  } catch (e) { toast('操作失败：' + e.message, true); }
}

function notifyLogin(body) {
  // 桌面通知：页面在后台也能看到掉线提醒
  try {
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    new Notification('QQ频道发布台 · 账号掉线', {
      body, tag: 'qqfeed-login', requireInteraction: true,
    });
  } catch (e) { /* 浏览器不支持通知就静默 */ }
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

/* ---------------- 菜单 ---------------- */
function closeMenus() {
  $$('.menu').forEach(m => m.classList.add('hidden'));
  $$('[aria-haspopup]').forEach(b => b.setAttribute('aria-expanded', 'false'));
}

function toggleMenu(menu, btn) {
  if (!menu) return;
  const willOpen = menu.classList.contains('hidden');
  closeMenus();
  if (willOpen) {
    menu.classList.remove('hidden');
    if (btn) btn.setAttribute('aria-expanded', 'true');
  }
}

/* ---------------- UI 状态持久化 ---------------- */
function saveUI() {
  try {
    localStorage.setItem('qqfeed.ui', JSON.stringify({
      status: S.status, q: S.q, account: S.account,
      source: S.source, sort: S.sort,
      current: S.current ? S.current.id : 0,
      scroll: $('#list').scrollTop,
      page: S.page,
    }));
  } catch (e) { /* 忽略 */ }
}

function loadUI() {
  try { return JSON.parse(localStorage.getItem('qqfeed.ui') || '{}'); }
  catch (e) { return {}; }
}

/* 右侧抽屉：顶部导航按钮打开，关闭按钮/遮罩/Esc 关闭 */
function bindSideDrawer(drawerSel, btnSel, closeSel) {
  const d = $(drawerSel);
  if (!d) return;
  const open = () => d.classList.remove('hidden');
  const close = () => d.classList.add('hidden');
  const btn = $(btnSel);
  if (btn) btn.onclick = open;
  const cl = $(closeSel);
  if (cl) cl.onclick = close;
  d.addEventListener('click', (e) => { if (e.target === d) close(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !d.classList.contains('hidden')) close();
  });
}
function initSideDrawer() {
  bindSideDrawer('#side-drawer', '#btn-notices', '#side-drawer-close');
  bindSideDrawer('#settings-drawer', '#btn-publish-settings', '#settings-drawer-close');
}

/* ---------------- 状态 ---------------- */
async function loadState() {
  try {
    const s = await api('/api/state');
    S.state = s;
    const accs0 = s.accounts || [];
    if (S.account && S.account !== 'none' && !accs0.some(a => a.uin === S.account)) {
      S.account = '';
    }
    const pool0 = s.sources || [];
    if (S.source.startsWith('src:')) {
      if (!pool0.some(x => x.value === S.source.slice(4))) S.source = '';
    } else if (S.source && !['kind:qq', 'kind:douyin'].includes(S.source)) {
      S.source = '';
    }
    let c = s.counts || {};
    let todayN = s.today_published || 0;
    let capN = s.capacity_per_day || 0;
    if (S.account === 'none') {
      c = s.unassigned_counts || {};
      todayN = 0;
      capN = '—';
    } else if (S.account) {
      const a0 = accs0.find(x => x.uin === S.account);
      if (a0) { c = a0.counts || {}; todayN = a0.today || 0; capN = a0.max_per_day; }
    }
    // 计数变化时只提示，不打断当前浏览
    const ck = JSON.stringify(c);
    if (S.lastCounts && ck !== S.lastCounts && !S.dirty) {
      $('#stale').classList.remove('hidden');
    }
    S.lastCounts = ck;

    $('#c-pending').textContent = c.pending || 0;
    $('#c-pool').textContent = c.pool || 0;
    $('#c-scheduled').textContent = c.scheduled || 0;
    $('#c-published').textContent = c.published || 0;
    $('#c-failed').textContent = c.failed || 0;
    $('#c-deleted').textContent = c.deleted || 0;
    $('#c-rejected').textContent = c.rejected || 0;
    $('#c-today').textContent = todayN;
    $('#c-capacity').textContent = capN;
    $('#c-queue').textContent = s.queue || 0;

    const pa = $('#btn-pause');
    pa.textContent = s.paused ? '恢复发布' : '暂停发布';
    pa.className = 'btn ' + (s.paused ? 'primary' : 'warn');

    const accs = s.accounts || [];
    const enN = accs.filter(a => a.enabled).length;
    const okN = accs.filter(a => a.enabled && a.login_ok === true).length;
    const enabled = accs.filter(a => a.enabled);
    const badAccs = enabled.filter(a => a.login_ok === false);
    const anyKnown = enabled.some(a => a.login_ok !== null && a.login_ok !== undefined);
    const avSig = enabled.map(a => a.uin).join(',');
    if (avSig !== S.avatarSig) {
      S.avatarSig = avSig;
      $('#login-avatars').innerHTML = avatarStackHTML(enabled);
    }
    const lb = $('#login-badge');
    lb.textContent = !enN ? '未配置账号'
      : (badAccs.length ? `${okN}/${enN} 已登录 · ${badAccs.length} 个掉线`
        : (anyKnown ? `账号 ${okN}/${enN} 已登录` : `账号 ${enN} 个 · 待检测`));
    $('#login-pill').className = 'status-pill account-summary'
      + (enN && okN === enN ? ' ok' : (badAccs.length ? ' bad' : ''));
    if (!$('#acct-modal').classList.contains('hidden')) renderAccounts();
    renderAcctFilter();
    renderSourceFilter();

    // 掉线提醒：新掉线的号弹 toast + 系统通知；标题加感叹号
    const badSig = badAccs.map(a => a.uin).sort().join(',');
    if (badSig !== S.badSig) {
      const prev = new Set((S.badSig || '').split(',').filter(Boolean));
      const newly = badAccs.filter(a => !prev.has(a.uin));
      if (!S.firstState && newly.length) {
        const who = newly.map(a => `${a.name}(${a.uin})`).join('、');
        toast(`账号掉线：${who}，请在「账号」里扫码`, true);
        notifyLogin(`${who} 登录失效，发布台需要重新扫码`);
      }
      S.badSig = badSig;
    }

    // 登录票据快过期（pd.qq.com 固定 48 小时，扫码可重置）提前提醒
    const warnH = s.expire_warn_hours || 12;
    const expSoon = enabled.filter(a => a.login_ok === true
      && typeof a.auth_hours_left === 'number' && a.auth_hours_left > 0
      && a.auth_hours_left <= warnH);
    const warnSig = expSoon.map(a => a.uin).sort().join(',');
    if (warnSig !== S.warnSig) {
      const prevW = new Set((S.warnSig || '').split(',').filter(Boolean));
      const newly = expSoon.filter(a => !prevW.has(a.uin));
      if (!S.firstState && newly.length) {
        const who = newly.map(a => `${a.name}(${a.uin})`).join('、');
        const h = Math.min(...newly.map(a => a.auth_hours_left));
        toast(`${who} 的登录将在 ${h} 小时内过期，建议扫码续期`, true);
        notifyLogin(`${who} 的频道登录即将过期，请在发布台扫码续期`);
      }
      S.warnSig = warnSig;
    }

    // ---- 发帖扩容（爬坡/风控） ----
    const rp = s.ramp || {};
    const rc = $('#ramp-card');
    const riskPaused = s.risk_paused_until && s.risk_paused_until * 1000 > Date.now();
    if (rc && rp.stages) {
      rc.classList.remove('hidden');
      const stage = (rp.stage || 0) + 1;
      const stageN = rp.stage_count || (rp.stages || []).length;
      $('#ramp-badge').textContent = `发帖档位 ${stage}/${stageN}`;
      let rt = `${rp.target || 0} 条/运营日 · 观察 ${rp.days_in_stage || 0}/${rp.days_per_stage || 2} 天`;
      if (rp.completed) rt = `${rp.target || 0} 条/运营日 · 已到最高档`;
      if (rp.hold && !riskPaused) rt += ' · 已熔断/回退，待「继续爬坡」';
      if (riskPaused) rt += ` · 熔断暂停至 ${new Date(s.risk_paused_until * 1000).toLocaleString()}`;
      if (rp.inventory_days !== undefined) rt += ` · 库存约 ${rp.inventory_days} 天`;
      $('#ramp-text').textContent = rt;
      $('#ramp-resume').classList.toggle('hidden', !(rp.hold || riskPaused));
      const evs = (rp.events || []).slice(0, 3);
      $('#ramp-events').innerHTML = evs.length
        ? '最近风控：' + evs.map(e => `<b>${esc(e.kind)}</b> ${esc(e.ts)} ${esc(e.account_uin || '')} ${esc((e.detail || '').slice(0, 40))}`).join(' ｜ ')
        : '';
    }

    // ---- 发布台库存（共享已通过分配） ----
    const inv = s.inventory || {};
    const ic = $('#inventory-card');
    if (ic && inv.days !== undefined) {
      ic.classList.remove('hidden');
      $('#inv-text').textContent =
        `排期 ${inv.scheduled || 0}/${inv.target || 0} 条（约 ${inv.days_actual || 0} 天）`
        + ` · 共享已通过可分配 ${inv.pool_available || 0} 条 · 日目标 ${inv.target_per_day || 0} 条`;
      if (document.activeElement !== $('#inv-days')) $('#inv-days').value = inv.days;
      if (document.activeElement !== $('#inv-peracct')) {
        $('#inv-peracct').value = inv.per_account_limit ?? 0;
      }
    }

    const banner = $('#banner');
    let text = '', err = false, warn = false, qrAcc = null;
    if (riskPaused) {
      const until = new Date(s.risk_paused_until * 1000).toLocaleString();
      text = `⛔ 风控熔断暂停中：已回退到 ${rp.target || '-'} 条/运营日，恢复时间 ${until}；恢复后需点「继续爬坡」才会继续加量。`;
      err = true;
    } else if (badAccs.length) {
      const names = badAccs.map(a => `${a.name}(${a.uin})`).join('、');
      const capLeft = enabled.filter(a => a.login_ok === true)
        .reduce((n, a) => n + (+a.max_per_day || 0), 0);
      text = badAccs.length === enN
        ? `⚠ 所有频道账号都未登录：${names}。发布已暂停，排期不会丢；扫码后自动补齐当天条数。`
        : `⚠ ${badAccs.length} 个账号掉线：${names}。今日可用额度只剩 ${capLeft} 条。`;
      err = true;
      qrAcc = badAccs[0];
    } else if (expSoon.length) {
      const names = expSoon.map(a => `${a.name}(${a.uin})`).join('、');
      const h = Math.min(...expSoon.map(a => a.auth_hours_left));
      text = `⏳ ${names} 的登录票据将在 ${h} 小时后过期（pd.qq.com 固定 48 小时），点「去扫码」续期。`;
      warn = true;
      qrAcc = expSoon[0];
    } else if (s.paused) {
      text = '已暂停：到点的帖子不会发出。';
    } else if (s.last_error && s.status === 'idle') {
      text = '上次操作失败：' + s.last_error;
    }
    if (text) {
      banner.innerHTML = `<span>${esc(text)}</span>` + (qrAcc
        ? ' <button type="button" class="btn small primary" id="banner-qr">去扫码</button>' : '');
      banner.className = 'banner' + (err ? ' err' : (warn ? ' warn' : ''));
      const bq = $('#banner-qr');
      if (bq && qrAcc) bq.onclick = () => { openAccounts(); openQrLogin(qrAcc.uin, qrAcc.name); };
    } else {
      banner.textContent = '';
      banner.className = 'banner hidden';
    }

    // ---- 到排期时间仍未正常发布的逐条提醒 ----
    const overdue = s.overdue_posts || [];
    const oa = $('#overdue-alert');
    const odSig = overdue.map(p => p.id).sort((a, b) => a - b).join(',');
    if (oa) {
      if (overdue.length) {
        const shown = overdue.slice(0, 8);
        oa.classList.remove('hidden');
        oa.innerHTML = `<div class="od-head">⏰ ${overdue.length} 条帖子已到排期时间但未正常发布（超过 ${s.overdue_grace_seconds || 60} 秒）</div>` +
          `<div class="od-list">` + shown.map(p => {
            const err = (p.last_error || '').split('\n')[0].slice(0, 100)
              || (p.status === 'failed' ? '发布失败' : '已到排期时间，尚未发布');
            const acc = p.account_uin ? accountName(p.account_uin) : '自动';
            return `<button type="button" class="od-item" data-id="${p.id}">` +
              `<b>#${p.id}</b><span>排期 ${esc(p.scheduled_at || '-')}</span>` +
              `<span>账号 ${esc(acc)}</span><span class="od-err">${esc(err)}</span></button>`;
          }).join('') +
          (overdue.length > 8 ? `<span class="od-more">还有 ${overdue.length - 8} 条未显示…</span>` : '') +
          `</div>`;
        oa.querySelectorAll('.od-item').forEach(b => {
          b.onclick = () => jumpToPost(+b.dataset.id);
        });
      } else {
        oa.classList.add('hidden');
        oa.innerHTML = '';
      }
      if (odSig !== S.overdueSig) {
        const prev = new Set((S.overdueSig || '').split(',').filter(Boolean));
        const newly = overdue.filter(p => !prev.has(String(p.id)));
        if (!S.firstState && newly.length) {
          toast(`⚠ ${newly.length} 条帖子到点未发布！`, true);
          try {
            if ('Notification' in window && Notification.permission === 'granted') {
              new Notification('QQ频道发布台 · 排期超时', {
                body: newly.slice(0, 3).map(p => `#${p.id} ${p.scheduled_at || ''}`).join('\n'),
                tag: 'qqfeed-overdue', requireInteraction: true,
              });
            }
          } catch (e) { /* 通知不可用忽略 */ }
        }
        S.overdueSig = odSig;
      }
    }

    const crawlBtn = $('#btn-crawl');
    const stopBtn = $('#btn-crawl-stop');
    const crawling = !!s.crawl_running;
    crawlBtn.disabled = crawling;
    crawlBtn.textContent = crawling ? '采集中…' : '采集';
    crawlBtn.className = 'btn small';
    if (stopBtn) {
      stopBtn.disabled = !crawling;
      stopBtn.className = crawling ? 'btn warn small' : 'btn ghost small';
    }

    renderTargetsPanel(s.publish_targets || {});
    renderDailyPanel(s);
    renderScheduleOverview(s);
    renderAccountLimits(s);
    const navPs = $('#nav-publish-summary');
    if (navPs) {
      const nCh = ((s.publish_targets || {}).targets || []).length;
      const nP = +(s.daily_posts || 0);
      navPs.textContent = `${nCh} 频道 · ${nP} 帖/天`;
    }

    const badge = (badAccs.length ? `⚠ ${badAccs.length} 个账号掉线 · ` : '')
      + (overdue.length ? `⚠ ${overdue.length} 条超时未发 · ` : '');
    document.title = badge + (s.status === 'publishing' ? '发布中… · ' : '') + 'QQ频道发布台';
    const noticeN = overdue.length + (text ? 1 : 0);
    const nb = $('#notice-badge');
    if (nb) nb.textContent = noticeN;
    const nbtn = $('#btn-notices');
    if (nbtn) nbtn.classList.toggle('has-alert', noticeN > 0);
    S.firstState = false;
  } catch (e) {
    console.warn('state', e);
  }
}

/* ---------------- 列表 ---------------- */
async function loadList(reset = true, keepScroll = false) {
  if (S.loading) return;
  if (!reset && S.posts.length >= S.total) return;
  S.loading = true;
  try {
    if (reset) { S.page = 1; S.posts = []; }
    const qs = new URLSearchParams({ status: S.status, page: S.page, sort: S.sort });
    if (S.q) qs.set('q', S.q);
    if (S.account) qs.set('account', S.account);
    if (S.source.startsWith('src:')) qs.set('source', S.source.slice(4));
    else if (S.source.startsWith('kind:')) qs.set('kind', S.source.slice(5));
    const data = await api('/api/posts?' + qs.toString());
    S.posts = reset ? data.posts : S.posts.concat(data.posts);
    S.total = data.total;
    S.sourceCounts = data.source_counts || {};
    S.sourceCountsLoaded = true;
    renderSourceFilter();
    renderList();
    if (reset) {
      if (!keepScroll) $('#list').scrollTop = 0;
      $('#stale').classList.add('hidden');
    }
    saveUI();
  } catch (e) {
    toast('加载失败：' + e.message, true);
  } finally {
    S.loading = false;
  }
  await fillViewport();
}

/* 首屏内容不足一屏时继续拉，直到可滚动或没有更多 */
async function fillViewport() {
  const l = $('#list');
  if (!l || S.loading || S.posts.length >= S.total) return;
  if (l.scrollHeight <= l.clientHeight + 80) {
    S.page += 1;
    await loadList(false);
  }
}

function bindListScroll() {
  const l = $('#list');
  let t = null;
  l.addEventListener('scroll', () => {
    clearTimeout(t);
    t = setTimeout(saveUI, 400);
    if (S.loading || S.posts.length >= S.total) return;
    if (l.scrollTop + l.clientHeight >= l.scrollHeight - 320) {
      S.page += 1;
      loadList(false);
    }
  }, { passive: true });
}

/* 刷新列表但保留页码、滚动位置和当前选中 */
async function refreshKeep() {
  const page = S.page;
  const list = $('#list');
  const scroll = list.scrollTop;
  const dscrollEl = $('#detail .detail-scroll');
  const dscroll = dscrollEl ? dscrollEl.scrollTop : 0;
  await loadList(true, true);
  while (S.page < page) {
    S.page += 1;
    await loadList(false, true);
  }
  list.scrollTop = scroll;
  const ds2 = $('#detail .detail-scroll');
  if (ds2) ds2.scrollTop = dscroll;
  saveUI();
}

/* 当前详情轮询：状态变了就就地更新，不动列表 */
async function syncCurrent() {
  if (!S.current || S.dirty) return;
  try {
    const d = await api('/api/posts/' + S.current.id);
    const np = d.post;
    const tSig = JSON.stringify(d.targets || []);
    if (np.status !== S.current.status || np.last_error !== S.current.last_error
        || !!np.overdue !== !!S.current.overdue || !!np.violation !== !!S.current.violation
        || (np.violation_reason || '') !== (S.current.violation_reason || '')
        || tSig !== JSON.stringify(S.targets || [])) {
      S.current = np;
      S.targets = (d.targets || []).slice();
      S.media = (np.media || []).slice();
      renderDetail();
      const card = document.querySelector(`.card[data-id="${np.id}"] .dot`);
      if (card) card.className = 'dot ' + np.status;
    }
  } catch (e) { /* 可能已被过滤掉 */ }
}

async function jumpToPost(id) {
  try {
    const d = await api('/api/posts/' + id);
    const p = d.post || {};
    const st = p.status === 'failed' ? 'failed' : 'scheduled';
    if (S.status !== st) {
      S.status = st;
      $$('#tabs .seg').forEach(x => x.classList.toggle('active', x.dataset.status === st));
      S.current = null; S.dirty = false; S.selected.clear(); S.lastIdx = null;
      $('#detail').innerHTML = emptyState();
      await loadList(true);
    }
    await selectPost(id);
    const card = document.querySelector(`.card[data-id="${id}"]`);
    if (card && card.scrollIntoView) card.scrollIntoView({ block: 'center' });
  } catch (e) { toast('打开失败：' + e.message, true); }
}

/* ---------------- 分栏拖拽 ---------------- */
function initResizer() {
  const handle = $('#resizer');
  const layout = $('.layout');
  const MIN = 320, MAX = 820, DEFAULT = 400;
  const saved = parseInt(localStorage.getItem('qqfeed.sideW') || '', 10);
  if (saved >= MIN && saved <= MAX) layout.style.setProperty('--side-w', saved + 'px');

  let dragging = false, startX = 0, startW = 0;
  handle.addEventListener('mousedown', (e) => {
    dragging = true;
    startX = e.clientX;
    startW = $('.sidebar').getBoundingClientRect().width;
    handle.classList.add('drag');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    e.preventDefault();
  });
  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    const w = Math.min(MAX, Math.max(MIN, startW + e.clientX - startX));
    layout.style.setProperty('--side-w', w + 'px');
  });
  window.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove('drag');
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    const w = parseInt(getComputedStyle(layout).getPropertyValue('--side-w'), 10);
    if (w) localStorage.setItem('qqfeed.sideW', String(w));
  });
  handle.addEventListener('dblclick', () => {
    layout.style.setProperty('--side-w', DEFAULT + 'px');
    localStorage.removeItem('qqfeed.sideW');
  });
}

/* ---------------- 上方区域 / 内容库 纵向拖拽 ---------------- */
function initTopResizer() {
  const handle = $('#v-resizer');
  const zone = $('#top-zone');
  if (!handle || !zone) return;
  const MIN = 0;
  const KEY = 'qqfeed.topH';
  const maxH = () => {
    const tb = document.querySelector('.topbar');
    const top = tb ? tb.getBoundingClientRect().height : 64;
    return Math.max(80, window.innerHeight - top - 140);
  };
  const applyH = (h) => {
    const clamped = Math.min(maxH(), Math.max(MIN, Math.round(h)));
    document.body.style.setProperty('--top-h', clamped + 'px');
    return clamped;
  };
  const saved = parseInt(localStorage.getItem(KEY) || '', 10);
  if (saved >= MIN) applyH(saved);

  let dragging = false, startY = 0, startH = 0;
  handle.addEventListener('mousedown', (e) => {
    dragging = true;
    startY = e.clientY;
    startH = zone.getBoundingClientRect().height;
    handle.classList.add('drag');
    document.body.classList.add('v-dragging');
    e.preventDefault();
  });
  window.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    applyH(startH + e.clientY - startY);
  });
  window.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove('drag');
    document.body.classList.remove('v-dragging');
    const h = Math.round(zone.getBoundingClientRect().height);
    localStorage.setItem(KEY, String(h));
  });
  handle.addEventListener('dblclick', () => {
    document.body.style.removeProperty('--top-h');
    localStorage.removeItem(KEY);
  });
  window.addEventListener('resize', () => {
    const cur = parseInt(localStorage.getItem(KEY) || '', 10);
    if (cur >= MIN) applyH(cur);
  });
}

/* ---------------- 来源池 ---------------- */
let lastSourceSig = '';
let lastCountSig = '';

function sourcePool() {
  return (S.state && S.state.sources) || [];
}

function sourceInfo(p) {
  const val = p.source_guild || '';
  const row = sourcePool().find(s => s.value === val);
  if (row) {
    const name = (row.kind === 'douyin' && row.name === '抖音作者' && p.author)
      ? p.author : (row.name || val);
    return { value: val, kind: row.kind, kindLabel: row.kind_label || 'QQ频道', name };
  }
  const kind = val.startsWith('douyin:') ? 'douyin' : 'qq';
  return {
    value: val,
    kind,
    kindLabel: kind === 'douyin' ? '抖音' : 'QQ频道',
    name: kind === 'douyin' ? (p.author || '抖音作者') : (val || '未知来源'),
  };
}

function cardTime(p) {
  if (p.status === 'scheduled' || p.status === 'publishing') {
    return ['排', p.scheduled_at || p.published_at || p.created_at];
  }
  if (p.status === 'published' || p.status === 'deleted' || p.status === 'deleting') {
    return ['发', p.published_at || p.scheduled_at || p.created_at];
  }
  return ['源', p.created_at || p.fetched_at];
}

/* 卡片快捷操作图标 */
const CARD_ICONS = {
  check: '<path d="M3 8.4l3.2 3L13 5.2"/>',
  play: '<path d="M5.6 3.4L12 8l-6.4 4.6z"/>',
  x: '<path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/>',
  undo: '<path d="M4 7.5h6a3 3 0 0 1 0 6H7"/><path d="M7 4.5l-3 3 3 3"/>',
  eye: '<path d="M1.5 8S4 4 8 4s6.5 4 6.5 4S12 12 8 12 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="1.6"/>',
  copy: '<rect x="5.5" y="5.5" width="7" height="7" rx="1.5"/><path d="M10 5.5V3.8A1.3 1.3 0 0 0 8.7 2.5H3.8A1.3 1.3 0 0 0 2.5 3.8v4.9A1.3 1.3 0 0 0 3.8 10H5.5"/>',
  trash: '<path d="M3 4.5h10M6.2 4.5V3h3.6v1.5M4.5 4.5l.6 8.2h5.8l.6-8.2"/><path d="M6.8 7v3M9.2 7v3"/>',
  archive: '<path d="M2.5 5h11v2h-11z"/><path d="M3.6 7v5.6h8.8V7"/><path d="M6.2 9.6h3.6"/>',
};

function iconSvg(name) {
  return `<svg viewBox="0 0 16 16" aria-hidden="true">${CARD_ICONS[name] || ''}</svg>`;
}

function cardActionsHTML(p) {
  const btn = (act, icon, title, cls = '', disabled = false) =>
    `<button type="button" class="icon-act ${cls}" data-act="${act}" title="${esc(title)}" aria-label="${esc(title)}"${disabled ? ' disabled' : ''}>${iconSvg(icon)}</button>`;
  const out = [];
  if (p.status === 'pending' || p.status === 'failed' || p.status === 'approved') {
    out.push(btn('approve', 'check', '通过（进入已通过池）', 'primary'));
    out.push(btn('publish', 'play', '立即发布'));
    out.push(btn('reject', 'x', '跳过这条', 'danger'));
  } else if (p.status === 'scheduled') {
    out.push(btn('publish', 'play', '立即发布', 'primary'));
    out.push(btn('reset', 'undo', '取消排期（回到待审核）'));
    out.push(btn('dry', 'eye', '演练发布'));
  } else if (p.status === 'published') {
    const hasFeed = !!p.target_feed_id;
    out.push(btn('copy', 'copy', hasFeed ? '复制 feed id' : '没有 feed id，先同步', '', !hasFeed));
    out.push(btn('mark', 'archive', '标记已删（仅本地）'));
    out.push(btn('delete', 'trash', hasFeed ? '从频道删除' : '没有 feed id，先同步', 'danger', !hasFeed));
  } else if (p.status === 'deleted') {
    const hasFeed = !!p.target_feed_id;
    out.push(btn('copy', 'copy', hasFeed ? '复制 feed id' : '没有 feed id', '', !hasFeed));
  } else if (p.status === 'rejected') {
    out.push(btn('approve', 'check', '通过（进入已通过池）', 'primary'));
    out.push(btn('reject', 'x', '跳过这条', 'danger'));
    out.push(btn('reset', 'undo', '恢复到待审核'));
  } else if (p.status === 'publishing' || p.status === 'deleting') {
    out.push(`<button class="icon-act" disabled title="${p.status === 'publishing' ? '发布中…' : '删除中…'}"><span class="spin"></span></button>`);
  }
  if (p.in_pool) {
    out.push(btn('unpool', 'archive', '取消通过（放回待审核）'));
  }
  return out.length ? `<div class="card-actions">${out.join('')}</div>` : '';
}

function sourceOptionsHTML(pool) {
  const qq = pool.filter(s => s.kind === 'qq');
  const dy = pool.filter(s => s.kind === 'douyin');
  const opt = (s) => `<option value="src:${esc(s.value)}" data-base="${esc(s.name)}">${esc(s.name)}</option>`;
  const out = [
    '<option value="" data-base="全部来源">全部来源</option>',
    '<option value="kind:qq" data-base="全部 QQ 频道">全部 QQ 频道</option>',
    '<option value="kind:douyin" data-base="全部抖音">全部抖音</option>',
  ];
  if (qq.length) out.push(`<optgroup label="QQ频道">${qq.map(opt).join('')}</optgroup>`);
  if (dy.length) out.push(`<optgroup label="抖音">${dy.map(opt).join('')}</optgroup>`);
  return out.join('');
}

function renderSourceFilter() {
  const box = $('#source-filter');
  if (!box) return;
  const pool = sourcePool();
  const sig = JSON.stringify(pool.map(s => [s.value, s.kind, s.name]));
  if (sig !== lastSourceSig) {
    lastSourceSig = sig;
    lastCountSig = '';
    box.innerHTML = sourceOptionsHTML(pool);
  }
  if (box.value !== S.source) box.value = S.source;
  if (S.sourceCountsLoaded) paintSourceCounts(box);
}

function paintSourceCounts(box) {
  const counts = S.sourceCounts || {};
  const sig = JSON.stringify(counts);
  if (sig === lastCountSig) return;
  lastCountSig = sig;
  const total = Object.values(counts).reduce((a, b) => a + (+b || 0), 0);
  let qqN = 0, dyN = 0;
  sourcePool().forEach(s => {
    const n = +counts[s.value] || 0;
    if (s.kind === 'douyin') dyN += n; else qqN += n;
  });
  [...box.options].forEach(o => {
    const base = o.dataset.base || '';
    let n = 0;
    if (o.value === '') n = total;
    else if (o.value === 'kind:qq') n = qqN;
    else if (o.value === 'kind:douyin') n = dyN;
    else if (o.value.startsWith('src:')) n = +counts[o.value.slice(4)] || 0;
    o.textContent = `${base}（${n}）`;
  });
}

function cardHtmlHTML(p) {
  const media = p.media || [];
  const img = media.find(m => m.exists && m.url && !isVideoUrl(m.url));
  const vid = media.find(m => m.exists && m.url && isVideoUrl(m.url));
  const thumb = img
    ? `<img src="${img.url}" loading="lazy" alt="">`
    : (vid ? `<video src="${vid.url}" muted playsinline preload="metadata"></video>`
           : `<div class="none">无图</div>`);
  const acctBadge = p.account_uin
    ? `<span class="thumb-acct" title="发布账号 ${esc(accountName(p.account_uin))} · ${esc(p.account_uin)}">${avatarHTML(p.account_uin)}</span>`
    : '';
  const t = (p.text || '(无正文)').replace(/\s+/g, ' ');
  const st = p.status;
  const sel = S.selected.has(p.id);
  const src = sourceInfo(p);
  const [tLabel, tVal] = cardTime(p);
  const timeText = tVal ? `${tLabel} ${shortTime(tVal)}` : '';
  const sub = [];
  if (p.author && p.author !== src.name) sub.push(`<span class="author">${esc(p.author)}</span>`);
  if (p.section && p.section !== src.kindLabel && p.section !== p.author) {
    sub.push(`<span>${esc(p.section.slice(0, 12))}</span>`);
  }
  return `<div class="card ${sel ? 'sel' : ''} ${S.current && S.current.id === p.id ? 'active' : ''}${p.overdue ? ' overdue' : ''}${p.violation ? ' violation' : ''}" data-id="${p.id}">
    <span class="chk"></span>
    <div class="thumb">${thumb}${acctBadge}</div>
    <div class="card-body">
      <div class="t">${esc(t)}</div>
      <div class="m">
        <span class="dot ${st}"></span>
        <span class="src-tag ${esc(src.kind)}">${esc(src.kindLabel)}</span>
        <span class="src-name" title="${esc(src.name)}">${esc(src.name)}</span>
        ${timeText ? `<span class="time">${esc(timeText)}</span>` : ''}
        ${p.overdue ? '<span class="overdue-tag">超时未发</span>' : ''}
        ${p.violation ? `<span class="violation-tag" title="${esc(p.violation_reason || '平台判定违规')}">违规</span>` : ''}
        ${p.in_pool ? '<span class="pool-tag" title="已通过，可在发布台和频道扩展共用">已通过</span>' : ''}
      </div>
      ${sub.length ? `<div class="m2">${sub.join('<span>·</span>')}</div>` : ''}
    </div>
    ${cardActionsHTML(p)}
  </div>`;
}

function cardSig(p) {
  const src = sourceInfo(p);
  return JSON.stringify([
    p.id, p.status, p.text || '', p.media || [], p.account_uin || '',
    p.target_feed_id || '', p.source || p.source_key || '', p.source_url || '',
    p.section || '', p.author || '', p.created_at || '', p.fetched_at || '',
    p.scheduled_at || '', p.published_at || '', p.last_error || '',
    src.kind, src.name, src.kindLabel, p.vote_up || 0, p.comments || 0,
    p.overdue ? 1 : 0, p.in_pool ? 1 : 0,
    p.violation ? 1 : 0, p.violation_reason || '', p.violation_at || '',
    p.violation_source || '',
  ]);
}

function updateListMore() {
  const more = $('#list-more');
  if (!more) return;
  if (!S.posts.length) {
    more.classList.add('hidden');
  } else {
    more.classList.remove('hidden');
    more.textContent = S.posts.length >= S.total
      ? `已加载全部 ${S.total} 条`
      : '向下滚动加载更多…';
  }
  updateSelBar();
}

function bindCardHandlers(box) {
  $$('.card', box).forEach((el, idx) => el.onclick = (e) => onCardClick(e, +el.dataset.id, idx));
  $$('.icon-act', box).forEach(b => {
    b.onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (b.disabled) return;
      cardAction(b.dataset.act, +b.closest('.card').dataset.id, b);
    };
  });
  $$('.card-actions', box).forEach(el => {
    el.onclick = (e) => e.stopPropagation();
  });
}

/* 列表渲染：按 data-id 复用 DOM，只替换内容有变化的卡片，避免整列表重绘/图片闪烁/滚动跳动 */
function renderList() {
  const box = $('#list');
  const keepTop = box.scrollTop;
  if (!S.posts.length) {
    const msg = S.q ? `没有匹配「${S.q}」的帖子`
      : S.source ? '这个来源下暂无帖子'
      : (S.status === 'pending' ? '没有待审核的帖子，点右上角「立即采集」'
        : S.status === 'failed' ? '没有失败的帖子'
        : '暂无数据');
    const html = `<div class="empty-state compact"><span class="empty-mark" aria-hidden="true"></span><p>${esc(msg)}</p></div>`;
    if (box.dataset.emptyHtml !== html) {
      box.innerHTML = html;
      box.dataset.emptyHtml = html;
    }
    box.scrollTop = keepTop;
    updateListMore();
    return;
  }
  delete box.dataset.emptyHtml;
  const empty = box.querySelector(':scope > .empty-state');
  if (empty) empty.remove();

  const existing = {};
  [...box.children].forEach(el => {
    if (el.classList && el.classList.contains('card') && el.dataset.id) {
      existing[String(el.dataset.id)] = el;
    } else if (!el.classList || !el.classList.contains('card')) {
      el.remove();
    }
  });
  const desired = [];
  const seen = new Set();
  S.posts.forEach(p => {
    const id = String(p.id);
    seen.add(id);
    let el = existing[id];
    const sig = cardSig(p);
    if (!el || el.__sig !== sig) {
      const tmp = document.createElement('div');
      tmp.innerHTML = cardHtmlHTML(p);
      const neu = tmp.firstElementChild;
      neu.__sig = sig;
      if (el) el.replaceWith(neu);
      el = neu;
    } else {
      const sel = S.selected.has(p.id);
      el.classList.toggle('sel', sel);
      el.classList.toggle('active', !!(S.current && S.current.id === p.id));
    }
    desired.push(el);
  });
  // 移除不再属于当前列表的旧卡片
  Object.keys(existing).forEach(id => {
    if (!seen.has(id)) {
      const el = existing[id];
      if (el && el.parentNode === box) el.remove();
    }
  });
  // 保持顺序但不移动已在正确位置的节点
  for (let i = 0; i < desired.length; i++) {
    const el = desired[i];
    const cur = box.children[i];
    if (cur !== el) box.insertBefore(el, cur || null);
  }
  while (box.children.length > desired.length) {
    box.removeChild(box.lastElementChild);
  }
  bindCardHandlers(box);
  box.scrollTop = keepTop;
  updateListMore();
}

/* ---------------- 多选 ---------------- */
function onCardClick(e, id, idx) {
  if (e.ctrlKey || e.metaKey) {
    if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id);
    S.lastIdx = idx;
    renderList();
    return;
  }
  if (e.shiftKey && S.lastIdx != null) {
    const [a, b] = S.lastIdx < idx ? [S.lastIdx, idx] : [idx, S.lastIdx];
    for (let i = a; i <= b; i++) S.selected.add(S.posts[i].id);
    S.lastIdx = idx;
    renderList();
    return;
  }
  S.lastIdx = idx;
  if (S.selected.size) { S.selected.clear(); }
  renderList();
  selectPost(id);
}

/* 就地移除卡片，避免整列表重绘/滚动跳动 */
function removeCardFromList(id) {
  S.posts = S.posts.filter(x => x.id !== id);
  S.total = Math.max(0, S.total - 1);
  S.selected.delete(id);
  const el = document.querySelector(`.card[data-id="${id}"]`);
  if (el) el.remove();
  updateListMore();
  saveUI();
}

function clearDetailIf(id) {
  if (S.current && S.current.id === id) {
    S.current = null; S.media = []; S.dirty = false;
    $('#detail').innerHTML = emptyState();
  }
}

function dropPostCard(id) {
  removeCardFromList(id);
  clearDetailIf(id);
}

/* 卡片状态变化后离开当前列表：就地移除并刷新统计；详情保持并刷新该条状态 */
async function afterCardLeft(id) {
  if (S.status !== 'pool') removeCardFromList(id);
  await loadState();
  if (S.status === 'pool') await refreshKeep();
  if (S.current && S.current.id === id) {
    try {
      const d = await api('/api/posts/' + id);
      S.current = d.post;
      S.media = (d.post.media || []).slice();
      renderDetail();
    } catch {
      clearDetailIf(id);
    }
  }
  saveUI();
}

/* 列表卡片上的快捷操作 */
async function cardAction(act, id, btn) {
  const p = S.posts.find(x => x.id === id);
  if (!p) return;
  const card = btn ? btn.closest('.card') : null;
  const btns = card ? $$('.icon-act', card) : (btn ? [btn] : []);
  const preview = (p.text || '').replace(/\s+/g, ' ').slice(0, 40);

  // 有未保存的正文时先处理，避免切详情时丢改动
  if (S.dirty) {
    if (S.current && S.current.id === id) {
      if (!await saveIfDirty()) return;
    } else if (!confirm('另一条帖子还有未保存的修改，继续会丢弃这些修改。继续？')) {
      return;
    } else {
      S.dirty = false;
    }
  }

  if (act === 'copy') {
    if (!p.target_feed_id) return toast('没有 feed id', true);
    try {
      await navigator.clipboard.writeText(p.target_feed_id);
      toast('已复制 feed id');
    } catch (e) {
      toast('复制失败', true);
    }
    return;
  }

  if (act === 'unpool') {
    try {
      await api('/api/pool/remove', { method: 'POST', body: JSON.stringify({ post_id: id }) });
      await api(`/api/posts/${id}/reset`, { method: 'POST' });
      p.in_pool = 0;
      p.status = 'pending';
      toast('已取消通过，放回待审核');
      await switchToPending();
    } catch (e) { toast('取消通过失败：' + e.message, true); }
    return;
  }
  if (act === 'publish' && !confirm(`立即发布这条到目标频道？\n\n「${preview}」`)) return;
  if (act === 'mark' && !confirm('只在本地标记为已删除？\n不会动频道里的帖子。')) return;
  if (act === 'delete') {
    if (!p.target_feed_id) return toast('没有目标 feed id，先「工具 → 同步 feed id」', true);
    if (!confirm(`确认从频道删除这条帖子？\n\n「${preview}」\nfeed: ${p.target_feed_id}\n\n删除后无法恢复。`)) return;
  }

  btns.forEach(b => { b.disabled = true; });
  if (card) card.classList.add('busy');
  let done = false;
  try {
    if (act === 'approve') {
      await api(`/api/posts/${id}/approve`, {
        method: 'POST', body: JSON.stringify({}),
      });
      toast('已通过，进入共享「已通过」池（未排主频道）');
      await afterCardLeft(id);
    } else if (act === 'publish') {
      const r = await api(`/api/posts/${id}/publish`, { method: 'POST' });
      toast(r.queued ? '已加入发布队列' : '已在队列中');
      setTimeout(afterAction, 1800);
    } else if (act === 'reject') {
      if (p.status === 'rejected') {
        toast('已跳过');
      } else {
        await api(`/api/posts/${id}/reject`, { method: 'POST' });
        dropPostCard(id);
        toast('已跳过');
        await loadState();
      }
    } else if (act === 'reset') {
      await api(`/api/posts/${id}/reset`, { method: 'POST' });
      toast(p.status === 'scheduled' ? '已取消排期，回到待审核' : '已恢复到待审核');
      await afterCardLeft(id);
    } else if (act === 'dry') {
      const r = await api(`/api/posts/${id}/dryrun`, { method: 'POST' });
      toast(r.queued ? '演练已入队，约 20 秒后看 logs/dryrun_*.png' : '已在队列中');
      await afterAction();
    } else if (act === 'mark') {
      await api(`/api/posts/${id}/mark_deleted`, { method: 'POST' });
      toast('已标记为删除');
      await afterCardLeft(id);
    } else if (act === 'delete') {
      await api(`/api/posts/${id}/delete`, { method: 'POST' });
      toast('删除中…');
      removeCardFromList(id);
      clearDetailIf(id);
      await loadState();
      setTimeout(afterAction, 12000);
    } else {
      return;
    }
    if (['approve', 'reject', 'reset', 'mark', 'delete'].includes(act)) {
      S.selected.delete(id);
    }
    done = true;
  } catch (e) {
    toast(e.message, true);
  } finally {
    // 发布后列表马上会刷新，保持按钮禁用，防止连点重复入队
    if (!done || act !== 'publish') btns.forEach(b => { b.disabled = false; });
    if (card) card.classList.remove('busy');
  }
}

function updateSelBar() {
  const bar = $('#selbar');
  const n = S.selected.size;
  bar.classList.toggle('hidden', n === 0);
  $('#selcount').textContent = `已选 ${n} 条`;
}

function clearSel() {
  S.selected.clear();
  renderList();
}

function selectAllPage() {
  S.posts.forEach(p => S.selected.add(p.id));
  renderList();
}

async function batchAction(kind) {
  const ids = [...S.selected];
  if (!ids.length) return;
  const verb = kind === 'approve' ? '通过（进入已通过池）' : '跳过';
  if (kind !== 'reject' && !confirm(`批量${verb} ${ids.length} 条？`)) return;
  let ok = 0, fail = 0;
  const doneIds = [];
  for (const id of ids) {
    try {
      await api(`/api/posts/${id}/${kind}`, { method: 'POST', body: JSON.stringify({}) });
      ok++; doneIds.push(id);
    } catch (e) { fail++; }
  }
  toast(`已${verb} ${ok} 条${fail ? `，失败 ${fail} 条` : ''}`, fail > 0);
  S.selected.clear();
  if (kind === 'reject') {
    doneIds.forEach(dropPostCard);
    await loadState();
  } else {
    const curId = S.current && S.current.id;
    doneIds.forEach(removeCardFromList);
    await loadState();
    if (curId && doneIds.includes(curId)) await afterCardLeft(curId);
  }
}

function shortTime(s) {
  if (!s) return '';
  return s.length >= 16 ? s.slice(5, 16) : s;
}

async function selectPost(id) {
  if (S.dirty && S.current && S.current.id !== id) {
    if (!confirm('当前修改还没保存，切换会丢失。继续？')) return;
  }
  S.dirty = false;
  const data = await api('/api/posts/' + id);
  S.current = data.post;
  S.targets = (data.targets || []).slice();
  S.media = (data.post.media || []).slice();
  renderList();
  renderDetail();
  saveUI();
}

/* ---------------- 详情 ---------------- */
function mediaGridHTML(editable) {
  if (!S.media.length) {
    return `<div class="media-empty" id="media-empty">这条帖子没有图片</div>`;
  }
  return `<div class="media ${S.media.length === 1 ? 'single' : ''}" id="media">${S.media.map((m, i) => `
    <div class="mitem ${m.exists ? '' : 'missing'}" draggable="${editable && m.exists}" data-i="${i}">
      ${m.exists ? (isVideoUrl(m.url)
        ? `<video src="${m.url}" controls playsinline preload="metadata"></video>`
        : `<img src="${m.url}" alt="">`) : '文件丢失'}
      ${m.exists && editable ? `<button class="del" data-del="${i}" title="删除">×</button>` : ''}
      <span class="idx">${i + 1}</span>
    </div>`).join('')}</div>`;
}

function actionBarHTML(p, canEdit) {
  const isPending = p.status === 'pending' || p.status === 'failed' || p.status === 'approved';
  const isRejected = p.status === 'rejected';
  const isScheduled = p.status === 'scheduled';
  const isPublished = p.status === 'published';

  const menu = [];
  if (isPending) {
    menu.push(`<button id="a-dry" role="menuitem">演练发布</button>`);
    menu.push(`<button id="a-reject" role="menuitem" class="danger">跳过这条</button>`);
  } else if (isRejected) {
    menu.push(`<button id="a-reject" role="menuitem" class="danger">跳过这条</button>`);
    menu.push(`<button id="a-reset" role="menuitem">恢复到待审核</button>`);
  } else if (isScheduled) {
    menu.push(`<button id="a-dry" role="menuitem">演练发布</button>`);
    menu.push(`<button id="a-reset" role="menuitem">取消排期</button>`);
  } else if (isPublished) {
    menu.push(`<button id="a-mark" role="menuitem">标记已删（仅本地）</button>`);
    menu.push(p.target_feed_id
      ? `<button id="a-delete" role="menuitem" class="danger">从频道删除</button>`
      : `<button role="menuitem" class="danger" disabled title="没有目标 feed id，先点「工具 → 同步 feed id」">从频道删除</button>`);
  }

  let primary = '';
  if (isPending || isRejected) primary = `<button class="btn primary" id="a-approve">通过</button>`;
  else if (isScheduled) primary = `<button class="btn primary" id="a-publish">立即发布</button>`;

  menu.push(p.in_pool
    ? `<button id="a-pool" role="menuitem">取消通过</button>`
    : `<button id="a-pool" role="menuitem">标记为已通过</button>`);

  const schedule = isScheduled ? `
    <label class="schedule-field">
      <span>排期时间</span>
      <input type="datetime-local" id="at" class="input"
             value="${isScheduled ? toLocalInput(p.scheduled_at) : ''}">
    </label>` : '';

  const note = (p.status === 'publishing') ? '正在发布…'
    : (p.status === 'deleting') ? '正在删除…' : '';

  return `<footer class="actionbar">
    ${schedule}
    ${note ? `<span class="actionbar-note">${note}</span>` : `
    <div class="actionbar-actions">
      ${canEdit ? `<button class="btn ghost hidden" id="a-save" disabled>保存修改</button>` : ''}
      ${isPending ? `<button class="btn" id="a-publish">立即发布</button>` : ''}
      ${isScheduled ? `<button class="btn" id="a-schedule">改时间</button>` : ''}
      ${(isPublished || p.status === 'deleted') ? `<button class="btn" id="a-copy">复制 feed id</button>` : ''}
      ${menu.length ? `<div class="menu-wrap">
        <button class="btn ghost" id="a-more" aria-haspopup="true" aria-expanded="false">更多 <span class="caret" aria-hidden="true">▾</span></button>
        <div class="menu menu-up hidden" id="a-more-menu" role="menu">${menu.join('')}</div>
      </div>` : ''}
      ${primary}
    </div>`}
  </footer>`;
}

function detailAcctMenuHTML(p) {
  const rows = accounts();
  const enabled = rows.filter(a => a.enabled);
  const auto = !p.account_uin;
  const items = [`<button type="button" class="acct-item ${auto ? 'active' : ''}"
      data-acct="" role="option" aria-selected="${auto}">
    <span class="acct-item-avatar">${avatarStackHTML(enabled, 3) || '<span class="avatar-none">A</span>'}</span>
    <span class="acct-item-main"><b>自动</b><small>按今日额度轮转</small></span>
  </button>`];
  rows.forEach(a => {
    items.push(`<button type="button" class="acct-item ${p.account_uin === a.uin ? 'active' : ''}"
        data-acct="${esc(a.uin)}" role="option" aria-selected="${p.account_uin === a.uin}">
      ${avatarHTML(a.uin, 'md', `${a.name} · ${a.uin}`)}
      <span class="acct-item-main"><b>${esc(a.name)}</b><small>${esc(a.uin)}${a.enabled ? '' : ' · 停用'}</small></span>
      <span class="acct-item-meta">${acctLoginDot(a)}${a.today || 0}/${a.max_per_day || 0}</span>
    </button>`);
  });
  return items.join('');
}

function paintDetailAcct(p) {
  const label = $('#acct-btn-label');
  const av = $('#acct-btn-avatar');
  if (label && av) {
    if (p.account_uin) {
      label.textContent = accountName(p.account_uin);
      av.innerHTML = avatarHTML(p.account_uin, 'sm', `${accountName(p.account_uin)} · ${p.account_uin}`);
    } else {
      label.textContent = '自动（按今日额度轮转）';
      av.innerHTML = avatarStackHTML(accounts().filter(a => a.enabled), 3)
        || '<span class="avatar-none sm">A</span>';
    }
  }
  $$('#acct-detail-menu .acct-item').forEach(it => {
    const on = (it.dataset.acct || '') === (p.account_uin || '');
    it.classList.toggle('active', on);
    it.setAttribute('aria-selected', on ? 'true' : 'false');
  });
}

function paintDetailAcctInfo(p) {
  const kv = $('.kv');
  let el = $('#d-acct-info');
  if (!p.account_uin) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    if (!kv) return;
    el = document.createElement('span');
    el.id = 'd-acct-info';
    el.className = 'acct-inline';
    kv.appendChild(el);
  }
  el.innerHTML = `${avatarHTML(p.account_uin, 'xs')} <b>${esc(accountName(p.account_uin))}</b> · ${esc(p.account_uin)}`;
}

function renderDetail() {
  const p = S.current;
  const box = $('#detail');
  if (!p) { box.innerHTML = emptyState(); return; }
  const oldScroller = $('#detail .detail-scroll');
  const keepDetailTop = oldScroller ? oldScroller.scrollTop : 0;

  const canEdit = ['pending', 'approved', 'scheduled', 'failed', 'rejected'].includes(p.status);
  const src = sourceInfo(p);
  const info = [];
  if (p.source_url) info.push(`<a href="${esc(p.source_url)}" target="_blank" rel="noreferrer">源帖</a>`);
  if (p.scheduled_at) info.push(`排期 <b>${esc(p.scheduled_at)}</b>`);
  if (p.published_at) info.push(`发布 <b>${esc(p.published_at)}</b>`);
  if (p.target_feed_id) info.push(`feed <b>${esc(p.target_feed_id)}</b>`);
  if (p.attempts) info.push(`尝试 <b>${esc(p.attempts)}</b>`);
  if (p.account_uin) {
    info.push(`<span class="acct-inline" id="d-acct-info">${avatarHTML(p.account_uin, 'xs')} <b>${esc(accountName(p.account_uin))}</b> · ${esc(p.account_uin)}</span>`);
  }

  box.innerHTML = `<div class="detail-inner">
    <div class="detail-scroll">
      <article class="post">
        <header class="post-head">
          <div class="post-badges">
            <span class="blob-badge st-${esc(p.status)}">${esc(STATUS_LABEL[p.status] || p.status)}</span>
            ${p.overdue ? '<span class="blob-badge overdue-badge">⚠ 超时未发布</span>' : ''}
            ${p.violation ? '<span class="blob-badge violation-badge">违规</span>' : ''}
          </div>
          <h2 class="post-title">${esc(p.author || '未知作者')}</h2>
          <div class="post-meta">
            <span>来源 <span class="src-tag ${esc(src.kind)}">${esc(src.kindLabel)}</span> <b>${esc(src.name)}</b></span>
            ${p.section && p.section !== src.kindLabel ? `<span>版块 <b>${esc(p.section)}</b></span>` : ''}
            <span>源发布时间 <b>${esc(p.created_at || '-')}</b></span>
            <span>抓取 <b>${esc((p.fetched_at || '').slice(0, 16))}</b></span>
          </div>
        </header>

        ${p.violation ? `<section class="card-block error-card violation-card">
          <div class="card-head"><h3>违规记录</h3><span class="card-hint">${esc({
            audit: '平台审核巡检', expand_audit: '频道扩展巡检',
            publish: '发布时检测', manual: '人工标记',
          }[p.violation_source] || '违规检测')}${p.violation_at ? ' · ' + esc(p.violation_at) : ''}</span></div>
          <p class="err-text">${esc(p.violation_reason || '平台判定该帖子违规')}</p>
        </section>` : ''}
        ${p.last_error ? `<section class="card-block error-card">
          <div class="card-head"><h3>上次错误</h3></div>
          <p class="err-text">${esc(p.last_error)}</p>
        </section>` : ''}
        ${(S.targets || []).length ? `<section class="card-block">
          <div class="card-head">
            <h3>发布频道</h3>
            <span class="card-hint">${S.targets.filter(t => t.status === 'published').length}/${S.targets.filter(t => t.status !== 'skipped').length} 已发布</span>
          </div>
          <div class="target-list">${S.targets.map(t => {
            const stLabel = { pending: '待发', publishing: '发布中', published: '已发布', failed: '失败', skipped: '已跳过' }[t.status] || t.status;
            return `<div class="target-row">
              <span class="tr-name">${esc(t.name || t.guild_number)}</span>
              <span class="tr-gn">${esc(t.guild_number || '')}</span>
              <span class="tr-status ${esc(t.status || '')}">${esc(stLabel)}</span>
              ${t.published_at ? `<span class="gtr-gn">${esc(t.published_at)}</span>` : ''}
              ${t.account_uin ? `<span class="gtr-gn">账号 ${esc(accountName(t.account_uin))}</span>` : ''}
              ${t.last_error ? `<span class="tr-err" title="${esc(t.last_error)}">${esc(t.last_error)}</span>` : ''}
            </div>`;
          }).join('')}</div>
        </section>` : ''}

        <section class="card-block">
          <div class="card-head">
            <h3>图片</h3>
            <span class="card-hint">${canEdit ? '拖拽排序 · 点 × 删除' : '点击查看大图'}</span>
          </div>
          <div id="media-holder">${mediaGridHTML(canEdit)}</div>
        </section>

        <section class="card-block">
          <div class="card-head">
            <h3>正文</h3>
            <span class="counter" id="cnt">0 / 1000</span>
          </div>
          <textarea class="ta" id="txt" maxlength="1000" placeholder="正文"
            ${canEdit ? '' : 'readonly'}>${esc(p.text || '')}</textarea>
        </section>

        <section class="card-block">
          <div class="card-head"><h3>发布设置</h3></div>
          <div class="fields">
            <label class="field">
              <span>目标版块（留空 = 不选择）</span>
              <input class="input" id="section" list="sections"
                     value="${esc(p.publish_section || '')}" placeholder="如 二次元"
                     ${canEdit ? '' : 'disabled'}>
            </label>
            <div class="field">
              <span>发布账号（默认自动轮转）</span>
              <div class="menu-wrap acct-detail-wrap">
                <button type="button" class="input acct-detail-btn" id="acct-btn"
                        aria-haspopup="true" aria-expanded="false" ${canEdit ? '' : 'disabled'}>
                  <span id="acct-btn-avatar" class="acct-current-avatar"></span>
                  <span id="acct-btn-label" class="acct-current-label"></span>
                  <span class="caret" aria-hidden="true">▾</span>
                </button>
                <div id="acct-detail-menu" class="menu menu-up acct-menu hidden" role="listbox" aria-label="发布账号">
                  ${detailAcctMenuHTML(p)}
                </div>
              </div>
            </div>
          </div>
          <datalist id="sections">
            <option value="二次元"><option value="Cos图/视频"><option value="宅舞/才艺"><option value="闲聊/其他">
          </datalist>
          ${info.length ? `<div class="kv">${info.join('')}</div>` : ''}
        </section>
      </article>
    </div>
    ${actionBarHTML(p, canEdit)}
  </div>`;

  bindDetail(p, canEdit);
  const newScroller = $('#detail .detail-scroll');
  if (newScroller) newScroller.scrollTop = keepDetailTop;
}

function bindDetail(p, canEdit) {
  paintDetailAcct(p);

  const acctBtn = $('#acct-btn');
  if (acctBtn && !acctBtn.disabled) {
    acctBtn.onclick = (e) => {
      e.stopPropagation();
      toggleMenu($('#acct-detail-menu'), acctBtn);
    };
    $$('#acct-detail-menu .acct-item').forEach(it => {
      it.onclick = async (e) => {
        e.stopPropagation();
        closeMenus();
        const val = it.dataset.acct || '';
        try {
          await api('/api/posts/' + p.id, {
            method: 'PATCH', body: JSON.stringify({ account_uin: val }),
          });
          p.account_uin = val;
          paintDetailAcct(p);
          paintDetailAcctInfo(p);
          toast('发布账号：' + (val ? accountName(val) : '自动（按今日额度轮转）'));
          refreshKeep();
        } catch (err) {
          toast(err.message, true);
        }
      };
    });
  }

  const txt = $('#txt');
  const cnt = $('#cnt');
  const upd = () => {
    cnt.textContent = `${txt.value.length} / 1000`;
    cnt.classList.toggle('over', txt.value.length > 1000);
  };
  upd();
  txt.oninput = () => { upd(); markDirty(); };
  $('#section').oninput = markDirty;

  if ($('#a-save')) $('#a-save').onclick = () => saveIfDirty(true);
  if ($('#a-approve')) $('#a-approve').onclick = approve;
  if ($('#a-reject')) $('#a-reject').onclick = reject;
  if ($('#a-pool')) $('#a-pool').onclick = togglePool;
  if ($('#a-publish')) $('#a-publish').onclick = publishNow;
  if ($('#a-dry')) $('#a-dry').onclick = dryRun;
  if ($('#a-reset')) $('#a-reset').onclick = resetPost;
  if ($('#a-schedule')) $('#a-schedule').onclick = scheduleAt;
  if ($('#a-copy')) $('#a-copy').onclick = () => {
    navigator.clipboard.writeText(S.current.target_feed_id || '').then(
      () => toast('已复制'), () => toast('复制失败', true));
  };
  if ($('#a-delete')) $('#a-delete').onclick = deletePost;
  if ($('#a-mark')) $('#a-mark').onclick = markDeleted;

  const more = $('#a-more');
  if (more) more.onclick = (e) => {
    e.stopPropagation();
    toggleMenu($('#a-more-menu'), more);
  };

  bindMedia(canEdit);
}

function bindMedia(editable = true) {
  const grid = $('#media');
  if (!grid) return;
  let dragIdx = null;
  let dragging = false;

  // 浏览大图：任何状态都可以
  $$('.mitem', grid).forEach(it => {
    const idx = +it.dataset.i;
    it.addEventListener('click', (e) => {
      if (e.target.closest('.del') || dragging) return;
      const m = S.media[idx];
      if (m && m.exists) openLightbox(idx);
    });
  });
  if (!editable) return;

  grid.addEventListener('dragstart', (e) => {
    const it = e.target.closest('.mitem');
    if (!it) return;
    dragIdx = +it.dataset.i;
    dragging = true;
    e.dataTransfer.effectAllowed = 'move';
  });
  grid.addEventListener('dragend', () => setTimeout(() => { dragging = false; }, 150));
  grid.addEventListener('dragover', (e) => {
    e.preventDefault();
    $$('.mitem', grid).forEach(x => x.classList.remove('dragover'));
    const it = e.target.closest('.mitem');
    if (it) it.classList.add('dragover');
  });
  grid.addEventListener('drop', (e) => {
    e.preventDefault();
    const it = e.target.closest('.mitem');
    if (!it || dragIdx == null) return;
    const to = +it.dataset.i;
    if (to !== dragIdx) {
      const [m] = S.media.splice(dragIdx, 1);
      S.media.splice(to, 0, m);
      markDirty();
      renderMediaPanel();
    }
    dragIdx = null;
  });
  $$('.del', grid).forEach(btn => btn.onclick = (e) => {
    e.stopPropagation();
    const i = +btn.dataset.del;
    S.media.splice(i, 1);
    markDirty();
    renderMediaPanel();
  });
}

function renderMediaPanel() {
  const holder = $('#media-holder');
  if (!holder) return;
  holder.innerHTML = mediaGridHTML(true);
  bindMedia(true);
}

function markDirty() {
  S.dirty = true;
  const b = $('#a-save');
  if (b) {
    b.disabled = false;
    b.classList.remove('hidden');
  }
}

async function saveIfDirty(showToast = false) {
  if (!S.dirty || !S.current) return true;
  const body = {
    text: $('#txt') ? $('#txt').value : (S.current.text || ''),
    media: S.media.filter(m => m.exists).map(m => m.path),
    publish_section: $('#section') ? $('#section').value.trim() : (S.current.publish_section || ''),
  };
  try {
    await api('/api/posts/' + S.current.id, { method: 'PATCH', body: JSON.stringify(body) });
    S.current.text = body.text;
    S.current.publish_section = body.publish_section;
    S.dirty = false;
    const b = $('#a-save');
    if (b) {
      b.disabled = true;
      b.classList.add('hidden');
    }
    if (showToast) toast('已保存');
    return true;
  } catch (e) {
    toast('保存失败：' + e.message, true);
    return false;
  }
}

/* ---------------- 操作 ---------------- */
function readAt() {
  const el = $('#at');
  if (!el || !el.value) return '';
  // datetime-local: 2026-12-04T21:30 -> 2026-12-04 21:30:00
  return el.value.replace('T', ' ') + (el.value.length === 16 ? ':00' : '');
}

function toLocalInput(s) {
  if (!s) return '';
  return s.slice(0, 16).replace(' ', 'T');
}

async function approve() {
  if (!await saveIfDirty()) return;
  try {
    await api(`/api/posts/${S.current.id}/approve`, {
      method: 'POST', body: JSON.stringify({}),
    });
    toast('已通过，进入共享「已通过」池（未排主频道）');
    await afterAction();
  } catch (e) { toast(e.message, true); }
}

async function scheduleAt() {
  if (!await saveIfDirty()) return;
  const at = readAt();
  if (!at) return toast('先选一个时间', true);
  try {
    const r = await api(`/api/posts/${S.current.id}/schedule_at`, {
      method: 'POST', body: JSON.stringify({ at }),
    });
    toast(`已改到：${r.scheduled_at}`);
    await afterAction();
  } catch (e) { toast(e.message, true); }
}

async function switchToPending() {
  S.status = 'pending';
  $$('#tabs .seg').forEach(x => x.classList.toggle('active', x.dataset.status === 'pending'));
  S.current = null; S.media = []; S.dirty = false;
  S.selected.clear(); S.lastIdx = null;
  $('#detail').innerHTML = emptyState();
  saveUI();
  await loadState();
  await loadList(true);
}

async function togglePool() {
  const p = S.current;
  if (!p) return;
  const inPool = !!p.in_pool;
  try {
    if (inPool) {
      await api('/api/pool/remove', { method: 'POST', body: JSON.stringify({ post_id: p.id }) });
      await api(`/api/posts/${p.id}/reset`, { method: 'POST' });
      p.in_pool = 0;
      p.status = 'pending';
      toast('已取消通过，放回待审核');
      await switchToPending();
      return;
    }
    await api('/api/pool/add', { method: 'POST', body: JSON.stringify({ post_ids: [p.id] }) });
    p.in_pool = 1;
    toast('已标记为已通过');
    await loadState();
    if (S.status === 'pool') { await refreshKeep(); }
    renderDetail();
  } catch (e) { toast(e.message, true); }
}

async function reject() {
  const id = S.current.id;
  if (S.current && S.current.status === 'rejected') { toast('已跳过'); return; }
  try {
    await api(`/api/posts/${id}/reject`, { method: 'POST' });
    dropPostCard(id);
    toast('已跳过');
    await loadState();
  } catch (e) { toast(e.message, true); }
}

async function resetPost() {
  try {
    await api(`/api/posts/${S.current.id}/reset`, { method: 'POST' });
    toast('已恢复');
    await afterAction();
  } catch (e) { toast(e.message, true); }
}

async function publishNow() {
  if (!await saveIfDirty()) return;
  if (!confirm('立即发布这条到目标频道？')) return;
  try {
    const r = await api(`/api/posts/${S.current.id}/publish`, { method: 'POST' });
    toast(r.queued ? '已加入发布队列' : '已在队列中');
    setTimeout(afterAction, 1500);
  } catch (e) { toast(e.message, true); }
}

async function dryRun() {
  if (!await saveIfDirty()) return;
  try {
    const r = await api(`/api/posts/${S.current.id}/dryrun`, { method: 'POST' });
    toast(r.queued ? '演练已入队，约 20 秒后查看 logs/dryrun_*.png' : '已在队列中');
    setTimeout(loadState, 3000);
  } catch (e) { toast(e.message, true); }
}

async function deletePost() {
  const p = S.current;
  if (!p) return;
  const preview = (p.text || '').replace(/\s+/g, ' ').slice(0, 40);
  if (!confirm(`确认从频道删除这条帖子？\n\n「${preview}」\nfeed: ${p.target_feed_id}\n\n删除后无法恢复。`)) return;
  try {
    await api(`/api/posts/${p.id}/delete`, { method: 'POST' });
    toast('删除中…');
    // 立刻从当前列表移除，删除要开浏览器，约 10 秒完成
    removeCardFromList(p.id);
    clearDetailIf(p.id);
    await loadState();
    setTimeout(afterAction, 12000);
  } catch (e) { toast(e.message, true); }
}

async function markDeleted() {
  if (!confirm('只在本地标记为已删除？\n不会动频道里的帖子。')) return;
  try {
    await api(`/api/posts/${S.current.id}/mark_deleted`, { method: 'POST' });
    toast('已标记为删除');
    await afterAction();
  } catch (e) { toast(e.message, true); }
}

async function afterAction() {
  await loadState();
  await refreshKeep();
  if (S.current) {
    try {
      const d = await api('/api/posts/' + S.current.id);
      S.current = d.post;
      S.media = (d.post.media || []).slice();
      renderDetail();
    } catch { /* 已被过滤掉 */ }
  }
  saveUI();
}

async function togglePause() {
  try {
    const r = await api('/api/control', {
      method: 'POST', body: JSON.stringify({ paused: !S.state.paused }),
    });
    toast(r.paused ? '已暂停发布' : '已恢复发布');
    await loadState();
  } catch (e) { toast(e.message, true); }
}

async function crawl() {
  try {
    await api('/api/crawl', { method: 'POST' });
    toast('采集已启动，稍后刷新列表');
    setTimeout(() => { loadState(); loadList(true); }, 6000);
  } catch (e) { toast(e.message, true); }
}

async function saveInventory() {
  const days = +($('#inv-days') && $('#inv-days').value);
  const per = +($('#inv-peracct') && $('#inv-peracct').value);
  if (!Number.isFinite(days) || days < 1) return toast('库存天数至少 1 天', true);
  if (!Number.isFinite(per) || per < 0) return toast('每号库存上限从 0 开始', true);
  try {
    const r = await api('/api/publish/inventory', {
      method: 'POST',
      body: JSON.stringify({ days, per_account_limit: per }),
    });
    const inv = r.inventory || {};
    toast(`库存已保存：${inv.days || days} 天 / 上限 ${inv.per_account_limit ?? per}；点「一键排期」重新分配`);
    $('#inv-hint').textContent = '已保存';
    await loadState();
  } catch (e) { toast('保存库存失败：' + e.message, true); }
}

async function planAll() {
  const b = $('#btn-plan-all');
  if (!b || b.disabled) return;
  b.disabled = true;
  const oldText = b.textContent;
  b.textContent = '排期中…';
  try {
    const r = await api('/api/posts/plan', { method: 'POST', body: JSON.stringify({}) });
    const extra = [];
    if (r.repacked) extra.push(`重铺 ${r.repacked} 条`);
    if (r.returned) extra.push(`退回已通过 ${r.returned} 条`);
    if (r.dup) extra.push(`跳过重复 ${r.dup} 条`);
    if (r.inventory_target) extra.push(`库存 ${r.inventory_scheduled ?? 0}/${r.inventory_target} 条`);
    if (r.pending_left) extra.push(`已通过剩余 ${r.pending_left} 条`);
    toast(`发布台一键排期完成：新排期 ${r.scheduled} 条${extra.length ? '（' + extra.join('，') + '）' : ''}`);
    S.selected.clear();
    await loadState();
    if (S.current) {
      try {
        const d = await api('/api/posts/' + S.current.id);
        S.current = d.post;
        S.media = (d.post.media || []).slice();
        renderDetail();
      } catch { /* 已被过滤掉 */ }
    }
    await loadList(true);
  } catch (e) { toast('排期失败：' + e.message, true); }
  finally { b.disabled = false; b.textContent = oldText; }
}

async function requeueOverdue() {
  const b = $('#btn-requeue');
  if (!b || b.disabled) return;
  if (!confirm('把「超时未发」的帖子全部放回已通过池？')) return;
  b.disabled = true;
  const oldText = b.textContent;
  b.textContent = '放回中…';
  try {
    const r = await api('/api/posts/requeue_overdue', { method: 'POST', body: JSON.stringify({}) });
    const extra = r.cleared_violation ? `，已清除违规标记 ${r.cleared_violation} 条` : '';
    toast(`已放回已通过：${r.requeued || 0} 条${extra}`);
    S.selected.clear();
    await loadState();
    await loadList(true);
  } catch (e) { toast('放回失败：' + e.message, true); }
  finally { b.disabled = false; b.textContent = oldText; }
}

async function syncRemote() {
  toast('正在同步目标频道…');
  try {
    const r = await api('/api/sync', { method: 'POST' });
    toast(`同步完成：扫描 ${r.scanned} 条，补全 ${r.updated.length} 条`);
    await afterAction();
  } catch (e) { toast('同步失败：' + e.message, true); }
}

/* ---------------- 发布目标面板（主频道 + 创建频道） ---------------- */
function renderTargetsPanel(info) {
  const box = $('#targets-list');
  const sum = $('#targets-summary');
  if (!box) return;
  const list = info.targets || [];
  const total = info.target_count || list.filter(t => t.enabled).length || 1;
  if (sum) sum.textContent = `共 ${list.length} 个频道 · 每条排期同时发到 ${total} 个启用频道（额度按频道次数折算）`;
  const rowHTML = (t) => `<div class="target-row ${t.enabled ? '' : 'off'}">
    <span class="tr-name">${esc(t.name || t.guild_number || '')}</span>
    <span class="tr-gn">${esc(t.guild_number || '')}</span>
    <span class="tp-tag ${t.in_sources ? 'ok' : 'warn'}">${t.in_sources ? '来源✓' : '来源未接入'}</span>
    <span class="sp"></span>
    <button type="button" class="btn ${t.enabled ? 'ghost' : 'primary'} small tp-toggle" data-gn="${esc(t.guild_number)}" data-enabled="${t.enabled ? '1' : '0'}">${t.enabled ? '停用' : '启用'}</button>
    <a href="${esc(t.share_url || ('https://pd.qq.com/g/' + (t.guild_number || '')))}" target="_blank" rel="noreferrer">打开</a>
  </div>`;
  box.innerHTML = list.map(rowHTML).join('') +
    (list.length ? '' : '<div class="target-empty">还没有发布频道</div>');
  box.querySelectorAll('.tp-toggle').forEach(b => {
    b.onclick = async () => {
      const gn = b.dataset.gn;
      const next = b.dataset.enabled !== '1';
      b.disabled = true;
      try {
        await api(`/api/guild/targets/${encodeURIComponent(gn)}/enabled`, {
          method: 'POST', body: JSON.stringify({ enabled: next }),
        });
        toast(next ? `已启用频道 ${gn}` : `已停用频道 ${gn}`);
        await loadState();
        if (!$('#guild-modal').classList.contains('hidden')) loadGuildTargets();
      } catch (e) {
        toast('切换失败：' + e.message, true);
        b.disabled = false;
      }
    };
  });
}

/* ---------------- 每日发布数量面板 ---------------- */
function renderDailyPanel(s) {
  const inp = $('#daily-posts');
  const sum = $('#daily-summary');
  const hint = $('#daily-hint');
  if (!inp || !sum) return;
  const n = +(s.daily_posts || 0);
  const ov = +(s.daily_posts_override || 0);
  const N = +(((s.publish_targets || {}).target_count) || 1);
  if (document.activeElement !== inp) inp.value = n || '';
  sum.textContent = `${ov ? '自定义' : '自动'}：每天 ${n} 帖（每个启用频道各 ${n} 条）`;
  if (hint) hint.textContent = `每条帖子同时发到 ${N} 个启用频道，共 ${n * N} 次频道发布/天；保存后点「一键排期」按新数量重铺`;
}

/* ---------------- 排期概况 / 账号额度 ---------------- */
function renderScheduleOverview(s) {
  const box = $('#sched-factors');
  const sum = $('#sched-summary');
  const note = $('#sched-note');
  if (!box) return;
  const inv = s.inventory || {};
  const rp = s.ramp || {};
  const tinfo = s.publish_targets || {};
  const targets = tinfo.targets || [];
  const enabledCh = targets.filter(t => t.enabled).length || tinfo.target_count || 1;
  const dayN = +(s.daily_posts || inv.target_per_day || 0);
  const ov = +(s.daily_posts_override || 0);
  const accs = (s.accounts || []).filter(a => a.enabled);
  const capSum = accs.reduce((n, a) => n + (+a.configured_max_per_day || 0), 0);
  const autoCap = accs.reduce((n, a) => n + Math.floor((+a.configured_max_per_day || 0) / enabledCh), 0);
  const perLimit = +(inv.per_account_limit || 0);
  const days = +(inv.days || 0);
  const sched = +(inv.scheduled || 0);
  const target = +(inv.target || 0);
  const pool = +(inv.pool_available || 0);
  const rampTarget = +(rp.target || 0);
  const stage = (+rp.stage || 0) + 1;
  const stageN = rp.stage_count || ((rp.stages || []).length) || '-';
  const rows = [
    ['当前已排期', `<b>${sched}</b> 条（约 ${inv.days_actual ?? 0} 天）`],
    ['每日发布条数', ov ? `自定义 <b>${dayN}</b> 帖/天` : `自动 <b>${dayN}</b> 帖/天（档位目标 ${rampTarget} / 账号折算 ${autoCap}）`],
    ['启用发布频道', `${enabledCh} 个（每条帖同时发到 ${enabledCh} 个频道，共 ${dayN * enabledCh} 次频道发布/天）`],
    ['库存天数', `<b>${days}</b> 天（可在下面「排期库存」修改）`],
    ['库存目标', `${days} 天 × ${dayN} 帖/天 = <b>${target}</b> 条`],
    ['每号库存上限', perLimit ? `${perLimit} 条/号` : '不限（0）'],
    ['已通过池可分配', `<b>${pool}</b> 条（重铺时最多能补这么多新帖）`],
    ['发帖档位', `第 ${stage}/${stageN} 档 · 目标 ${rampTarget} 条/天` +
      (rp.hold ? ' · 已熔断/回退，待点「继续爬坡」' : '') + (rp.completed ? ' · 已到最高档' : '')],
    ['账号总额度', `${accs.length} 个启用账号，每日上限合计 ${capSum}（频道发布次数）；自动模式折算上限 ${autoCap} 帖/天`],
  ];
  if (ov) rows.push(['当前规则', '已设置自定义每日发布条数，优先于档位和单号上限，在启用账号间均分']);
  box.innerHTML = rows.map(([k, v]) =>
    `<div class="factor-row"><span class="fk">${esc(k)}</span><span class="fv">${v}</span></div>`).join('');
  if (sum) sum.textContent = `排期 ${sched}/${target} 条 · 库存 ${days} 天 · 每帖 ${enabledCh} 频道`;
  if (note) {
    note.textContent = `最终排期条数 ≈ min(库存目标 ${target}, 现有可重铺排期 + 已通过可分配 ${pool})，同时受时间窗口与账号间隔限制；改完数字后点侧栏「一键排期」重铺。`;
  }
}

let lastAcctLimSig = '';
function renderAccountLimits(s) {
  const box = $('#acct-limits');
  const sum = $('#acct-lim-summary');
  if (!box) return;
  if (box.contains(document.activeElement)) return;
  const accs = (s.accounts || []).filter(a => a.enabled);
  const N = Math.max(1, ((s.publish_targets || {}).target_count) || 1);
  const autoCap = accs.reduce((n, a) => n + Math.floor((+a.configured_max_per_day || 0) / N), 0);
  const sig = JSON.stringify(accs.map(a => [a.uin, a.name, a.configured_max_per_day, a.gap_minutes])) + '|' + N;
  if (sig === lastAcctLimSig) return;
  lastAcctLimSig = sig;
  if (sum) sum.textContent = `${accs.length} 个账号 · 自动模式折算上限 ${autoCap} 帖/天`;
  if (!accs.length) { box.innerHTML = '<div class="guild-target-empty">没有启用的发布账号</div>'; return; }
  box.innerHTML = accs.map(a => `<div class="acct-limit-row" data-uin="${esc(a.uin)}">
    <span class="al-name">${esc(a.name || a.uin)}</span><span class="al-uin">${esc(a.uin)}</span>
    <span class="sp"></span>
    <label>每日上限 <input class="input num al-cap" type="number" min="1" max="100" value="${+a.configured_max_per_day || 0}" title="频道发布次数上限"></label>
    <label>间隔m <input class="input num al-gap" type="number" min="5" max="1440" value="${+a.gap_minutes || 90}"></label>
    <button type="button" class="btn ghost small al-save">保存</button>
  </div>`).join('');
  box.querySelectorAll('.al-save').forEach(b => {
    b.onclick = async () => {
      const row = b.closest('.acct-limit-row');
      const uin = row.dataset.uin;
      const cap = parseInt(row.querySelector('.al-cap').value, 10);
      const gap = parseInt(row.querySelector('.al-gap').value, 10);
      if (!Number.isFinite(cap) || cap < 1 || cap > 100) return toast('每日上限范围 1–100', true);
      if (!Number.isFinite(gap) || gap < 5 || gap > 1440) return toast('间隔范围 5–1440 分钟', true);
      b.disabled = true;
      try {
        await api('/api/accounts/limits', {
          method: 'POST', body: JSON.stringify({ uin, max_per_day: cap, gap_minutes: gap }),
        });
        toast(`已保存账号 ${uin}：每日上限 ${cap}、间隔 ${gap} 分钟`);
        lastAcctLimSig = '';
        await loadState();
      } catch (e) { toast('保存失败：' + e.message, true); b.disabled = false; }
    };
  });
}

async function saveDailyPosts(auto) {
  const inp = $('#daily-posts');
  const body = auto ? { auto: true } : { posts: parseInt((inp && inp.value) || '', 10) };
  if (!auto && (!Number.isFinite(body.posts) || body.posts < 1 || body.posts > 500)) {
    return toast('每日发布条数范围 1–500', true);
  }
  try {
    const r = await api('/api/publish/daily_posts', { method: 'POST', body: JSON.stringify(body) });
    toast(auto ? `已恢复自动：每天 ${r.daily_posts} 帖`
      : `已保存：每天 ${r.daily_posts} 帖（每个启用频道各 ${r.daily_posts} 条）`);
    await loadState();
  } catch (e) { toast('保存失败：' + e.message, true); }
}

/* ---------------- 创建 QQ 频道 ---------------- */
function qqTextWeight(s) {
  let n = 0;
  for (const ch of String(s || '')) {
    const c = ch.codePointAt(0);
    n += (c >= 32 && c <= 126) ? 0.5 : 1;
  }
  return n;
}

function readFileDataURL(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result || ''));
    fr.onerror = () => reject(new Error('读取头像文件失败'));
    fr.readAsDataURL(file);
  });
}

function setGuildMsg(text, cls) {
  const el = $('#guild-msg');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'guild-msg' + (cls ? ' ' + cls : '');
}

function openGuildCreate() {
  const sel = $('#guild-uin');
  const rows = accounts().filter(a => a.enabled && a.login_ok !== false);
  const fallback = rows.length ? rows : accounts().filter(a => a.enabled);
  sel.innerHTML = fallback.map(a =>
    `<option value="${esc(a.uin)}">${esc(a.name && a.name !== a.uin ? a.name + '（' + a.uin + '）' : a.uin)}${a.login_ok === true ? '' : ' · 未登录'}</option>`
  ).join('');
  if (S.account && fallback.some(a => a.uin === S.account)) sel.value = S.account;
  $('#guild-avatar').value = '';
  $('#guild-name').value = '';
  $('#guild-desc').value = '';
  const r1 = document.querySelector('input[name="guild-type"][value="1"]');
  if (r1) r1.checked = true;
  setGuildMsg(fallback.length ? '' : '没有可用账号，请先在「账号」里添加并扫码', fallback.length ? '' : 'err');
  $('#guild-modal').classList.remove('hidden');
  loadGuildTargets();
  $('#guild-name').focus();
}

function closeGuildCreate() {
  $('#guild-modal').classList.add('hidden');
}

async function loadGuildTargets() {
  const box = $('#guild-targets');
  const cnt = $('#guild-target-count');
  if (!box) return;
  try {
    const r = await api('/api/guild/targets');
    const list = r.targets || [];
    if (cnt) {
      const on = list.filter(x => x.enabled).length;
      cnt.textContent = `共 ${list.length} 个频道，当前每条排期同时发到 ${on} 个启用频道`;
    }
    if (!list.length) {
      box.innerHTML = '<div class="guild-target-empty">还没有发布频道</div>';
      return;
    }
    box.innerHTML = list.map(t => `<div class="guild-target-row ${t.enabled ? '' : 'off'}" data-gn="${esc(t.guild_number)}">
      <span class="gtr-name">${esc(t.name || t.guild_number)}</span>
      <span class="gtr-gn">${esc(t.guild_number)}</span>
      ${t.owner_uin ? `<span class="gtr-owner">创建号 ${esc(t.owner_uin)}</span>` : ''}
      <span class="sp"></span>
      <a href="${esc(t.share_url || ('https://pd.qq.com/g/' + t.guild_number))}" target="_blank" rel="noreferrer">打开</a>
      <button type="button" class="btn ${t.enabled ? 'ghost' : 'primary'} small gtr-toggle" data-gn="${esc(t.guild_number)}" data-enabled="${t.enabled ? '1' : '0'}">${t.enabled ? '停用' : '启用'}</button>
    </div>`).join('');
    box.querySelectorAll('.gtr-toggle').forEach(b => {
      b.onclick = async () => {
        const gn = b.dataset.gn;
        const next = b.dataset.enabled !== '1';
        b.disabled = true;
        try {
          await api(`/api/guild/targets/${encodeURIComponent(gn)}/enabled`, {
            method: 'POST', body: JSON.stringify({ enabled: next }),
          });
          toast(next ? `已启用频道 ${gn}` : `已停用频道 ${gn}`);
          await loadGuildTargets();
          loadState();
        } catch (e) {
          toast('切换失败：' + e.message, true);
          b.disabled = false;
        }
      };
    });
  } catch (e) {
    box.innerHTML = `<div class="guild-target-empty">读取已创建频道失败：${esc(e.message)}</div>`;
  }
}

async function submitGuildCreate() {
  const btn = $('#guild-submit');
  if (!btn || btn.disabled) return;
  const uin = ($('#guild-uin') && $('#guild-uin').value) || '';
  const name = (($('#guild-name') && $('#guild-name').value) || '').trim();
  const desc = (($('#guild-desc') && $('#guild-desc').value) || '').trim();
  const typeEl = document.querySelector('input[name="guild-type"]:checked');
  const gtype = typeEl ? +typeEl.value : 1;
  const file = ($('#guild-avatar') && $('#guild-avatar').files && $('#guild-avatar').files[0]) || null;
  if (!uin) return setGuildMsg('没有可用账号，请先在「账号」里添加并扫码', 'err');
  if (!name) return setGuildMsg('请填写频道名称', 'err');
  if (qqTextWeight(name) > 15) return setGuildMsg('频道名称最多 15 个字（英文按 0.5 计）', 'err');
  if (qqTextWeight(desc) < 10) return setGuildMsg('频道简介至少 10 个字', 'err');
  if (qqTextWeight(desc) > 300) return setGuildMsg('频道简介最多 300 个字', 'err');
  let avatar = '';
  if (file) {
    if (file.size > 5 * 1024 * 1024) return setGuildMsg('头像图片最多 5MB', 'err');
    try { avatar = await readFileDataURL(file); }
    catch (e) { return setGuildMsg(e.message, 'err'); }
  }
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = '创建中…';
  setGuildMsg('正在打开浏览器并创建频道（约 30–90 秒），请不要重复点击…');
  try {
    const r = await api('/api/guild/create', {
      method: 'POST',
      body: JSON.stringify({ uin, name, desc, type: gtype, avatar }),
    });
    const msg = $('#guild-msg');
    msg.className = 'guild-msg ok';
    const bits = [];
    if (r.target) bits.push('已加入发布频道（后续每条排期同时发到所有频道）');
    if (r.source) bits.push('已加入采集来源');
    if ((r.warnings || []).length) bits.push('注意：' + r.warnings.join('；'));
    msg.innerHTML = `创建成功：<b>${esc(r.name || name)}</b>（频道号 ${esc(r.guild_number || '-')}）` +
      (r.share_url ? ` · <a href="${esc(r.share_url)}" target="_blank" rel="noreferrer">打开频道</a>` : '') +
      (bits.length ? `<div class="guild-msg-sub">${esc(bits.join(' · '))}</div>` : '');
    toast(`频道创建成功：${r.guild_number || r.guild_id || name}`);
    loadState();
    loadSources().catch(() => {});
    loadGuildTargets();
  } catch (e) {
    setGuildMsg('创建失败：' + e.message, 'err');
    toast('创建频道失败：' + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

/* ---------------- 多账号 / 扫码登录 ---------------- */
const QR = { timer: null, lastTs: 0, done: false, uin: '', name: '' };

function accounts() { return (S.state && S.state.accounts) || []; }

function accountByUin(uin) {
  return accounts().find(a => a.uin === uin) || null;
}

function accountName(uin) {
  const a = accountByUin(uin);
  return a ? (a.name || a.uin) : (uin || '');
}

function avatarUrl(uin) {
  return '/api/avatar?uin=' + encodeURIComponent(uin);
}

function avatarHTML(uin, cls = '', title = '') {
  return `<img class="avatar ${cls}" src="${avatarUrl(uin)}" alt="" decoding="async"${
    title ? ` title="${esc(title)}"` : ''}>`;
}

function avatarStackHTML(rows, max = 4) {
  const list = (rows || []).slice(0, max);
  const extra = (rows || []).length - list.length;
  const tip = (rows || []).map(a => a.name).join(' / ');
  return `<span class="avatar-stack"${tip ? ` title="${esc(tip)}"` : ''}>${
    list.map(a => avatarHTML(a.uin, '', `${a.name} · ${a.uin}`)).join('')
  }${extra > 0 ? `<span class="avatar-more">+${extra}</span>` : ''}</span>`;
}

function acctLoginDot(a) {
  const cls = a.login_ok === true ? 'published' : a.login_ok === false ? 'failed' : '';
  const title = a.login_ok === true ? '已登录' : a.login_ok === false ? '未登录' : '未检测';
  return `<span class="dot ${cls}" title="${title}"></span>`;
}

let lastAcctSig = '';

function acctMenuHTML() {
  const rows = accounts();
  const enabled = rows.filter(a => a.enabled);
  const todaySum = enabled.reduce((n, a) => n + (+a.today || 0), 0);
  const capSum = enabled.reduce((n, a) => n + (+a.max_per_day || 0), 0);
  const items = [];
  items.push(`<button type="button" class="acct-item ${S.account === '' ? 'active' : ''}"
      data-acct="" role="option" aria-selected="${S.account === ''}">
    <span class="acct-item-avatar">${avatarStackHTML(enabled, 3) || '<span class="avatar-none">—</span>'}</span>
    <span class="acct-item-main"><b>全部账号</b><small>所有已启用账号</small></span>
    <span class="acct-item-meta">${todaySum}/${capSum}</span>
  </button>`);
  rows.forEach(a => {
    items.push(`<button type="button" class="acct-item ${S.account === a.uin ? 'active' : ''}"
        data-acct="${esc(a.uin)}" role="option" aria-selected="${S.account === a.uin}">
      ${avatarHTML(a.uin, 'md', `${a.name} · ${a.uin}`)}
      <span class="acct-item-main"><b>${esc(a.name)}</b><small>${esc(a.uin)}${a.enabled ? '' : ' · 停用'}</small></span>
      <span class="acct-item-meta">${acctLoginDot(a)}${a.today || 0}/${a.max_per_day || 0}</span>
    </button>`);
  });
  items.push(`<button type="button" class="acct-item ${S.account === 'none' ? 'active' : ''}"
      data-acct="none" role="option" aria-selected="${S.account === 'none'}">
    <span class="avatar-none md">—</span>
    <span class="acct-item-main"><b>未分配</b><small>还没分到具体账号</small></span>
  </button>`);
  return items.join('');
}

function paintAcctFilter() {
  const label = $('#acct-filter-label');
  const av = $('#acct-filter-avatar');
  if (!label || !av) return;
  if (S.account === 'none') {
    label.textContent = '未分配';
    av.innerHTML = '<span class="avatar-none sm">—</span>';
  } else if (S.account) {
    const a = accountByUin(S.account);
    label.textContent = a ? a.name : S.account;
    av.innerHTML = avatarHTML(S.account, 'sm', a ? `${a.name} · ${a.uin}` : S.account);
  } else {
    label.textContent = '全部账号';
    av.innerHTML = avatarStackHTML(accounts().filter(a => a.enabled), 3)
      || '<span class="avatar-none sm">—</span>';
  }
}

function renderAcctFilter() {
  paintAcctFilter();
  const menu = $('#acct-filter-menu');
  if (!menu) return;
  const rows = accounts();
  const sig = JSON.stringify(rows.map(a => [a.uin, a.name, a.enabled, a.login_ok, a.today, a.max_per_day]))
    + '|' + S.account;
  if (sig === lastAcctSig) return;
  // 菜单开着的时候不重建，避免打断点击；关闭后下一次轮询再更新
  if (!menu.classList.contains('hidden')) return;
  lastAcctSig = sig;
  menu.innerHTML = acctMenuHTML();
  $$('#acct-filter-menu .acct-item').forEach(it => {
    it.onclick = (e) => {
      e.stopPropagation();
      closeMenus();
      switchAccount(it.dataset.acct);
    };
  });
}

function switchAccount(v) {
  if (S.account === v) return;
  S.account = v;
  S.lastCounts = '';
  S.current = null;
  S.dirty = false;
  S.selected.clear();
  S.lastIdx = null;
  $('#detail').innerHTML = emptyState();
  renderAcctFilter();
  loadState();
  loadList(true);
}

function acctBadge(a) {
  if (a.login_ok === true) return '<span class="badge ok">已登录</span>';
  if (a.login_ok === false) return '<span class="badge bad">未登录</span>';
  return '<span class="badge">未知</span>';
}

function renderAccounts() {
  const box = $('#acct-list');
  if (!box) return;
  const rows = accounts();
  if (!rows.length) {
    box.innerHTML = '<div class="empty-state mini"><p>没有配置账号（config.yaml accounts）</p></div>';
    return;
  }
  box.innerHTML = rows.map(a => `
    <div class="acct-row${a.login_ok === false ? ' offline' : ''}" data-uin="${esc(a.uin)}">
      ${avatarHTML(a.uin, 'md', `${a.name} · ${a.uin}`)}
      <div class="acct-main">
        <div class="acct-name">${esc(a.name)} <span class="muted">${esc(a.uin)}</span>
          ${a.enabled ? '' : '<span class="badge">停用</span>'} ${acctBadge(a)}
        </div>
        <div class="acct-sub">今日 ${a.today}/${a.max_per_day}${a.configured_max_per_day != null ? `（档位额度，上限 ${a.configured_max_per_day}）` : ''} · 间隔 ${a.gap_minutes}m ·
          代理 ${a.proxy ? ((a.proxy_status && a.proxy_status.ok === true) ? '出口 ' + esc(a.proxy_status.ip || '正常') : '已配置') : '直连'} ·
          上次 ${esc((a.last_published_at || '-').slice(0, 16))}</div>
        <div class="acct-proxy-row">
          <input class="input acct-proxy-input" value="${esc(a.proxy || '')}" placeholder="代理 http://user:pass@host:port（留空=直连）">
          <input class="input acct-proxy-exp" value="${esc(a.proxy_expected_ip || '')}" placeholder="期望IP(可选)">
          <button type="button" class="btn small primary a-proxy-save">保存</button>
          <button type="button" class="btn small ghost a-proxy-check">测试</button>
        </div>
      </div>
      <div class="acct-actions">
        <button class="btn small ghost a-check">检测</button>
        <button class="btn small primary a-qr">扫码</button>
        ${a.source === 'extra' ? '<button class="btn small danger a-del">移除</button>' : ''}
      </div>
    </div>`).join('');
  rows.forEach(a => {
    const row = box.querySelector(`.acct-row[data-uin="${a.uin.replace(/"/g, '')}"]`);
    if (!row) return;
    row.querySelector('.a-check').onclick = () => checkOne(a.uin);
    row.querySelector('.a-qr').onclick = () => openQrLogin(a.uin, a.name);
    row.querySelector('.a-proxy-save').onclick = () => saveProxy(a.uin, row);
    row.querySelector('.a-proxy-check').onclick = () => testProxy(a.uin);
    const del = row.querySelector('.a-del');
    if (del) del.onclick = () => removeAccount(a.uin);
  });
}

async function saveProxy(uin, row) {
  const proxy = (row.querySelector('.acct-proxy-input').value || '').trim();
  const exp = (row.querySelector('.acct-proxy-exp').value || '').trim();
  try {
    const r = await api('/api/accounts/proxy', {
      method: 'POST', body: JSON.stringify({ uin, proxy, proxy_expected_ip: exp }),
    });
    toast(r.proxy ? '代理已保存（立即生效）' : '已清空代理（直连）');
    await loadState();
    renderAccounts();
  } catch (e) { toast('保存失败：' + e.message, true); }
}

async function testProxy(uin) {
  toast('正在测试出口 IP（约 10~20 秒）…');
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 60000);
    const res = await fetch('/api/publish/proxy_check', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ uin }), signal: ctrl.signal,
    });
    clearTimeout(timer);
    const r = await res.json().catch(() => ({}));
    if (!res.ok || r.ok === false) {
      const msg = r.error || `HTTP ${res.status}`;
      toast('测试失败：' + msg + (/timed out|超时/i.test(msg) ? '（检查代理地址/端口/账号密码）' : ''), true);
    } else {
      toast('出口 IP：' + r.ip + (r.fallback ? `（备用节点，主 IP ${r.expected}）` : ''));
    }
    await loadState();
    renderAccounts();
  } catch (e) {
    toast('测试失败：' + (e.name === 'AbortError' ? '60 秒无响应，代理可能不可用' : e.message), true);
  }
}

let SRC_POLL = null, SRC_DATA = [], SRC_RUNNING = false;

async function stopCrawl() {
  try {
    const r = await api('/api/crawl/stop', { method: 'POST', body: JSON.stringify({}) });
    toast(r.stop_requested ? '已请求停止采集，当前页处理完后停止…' : '当前没有采集任务');
    await loadState();
    if (!$('#sources-modal').classList.contains('hidden')) loadSources(true);
  } catch (e) { toast('停止失败：' + e.message, true); }
}

async function openSources() {
  $('#sources-modal').classList.remove('hidden');
  await loadSources();
  if (SRC_POLL) clearInterval(SRC_POLL);
  SRC_POLL = setInterval(() => {
    if (!$('#sources-modal').classList.contains('hidden')) loadSources(true);
  }, 2500);
}

function closeSources() {
  $('#sources-modal').classList.add('hidden');
  if (SRC_POLL) { clearInterval(SRC_POLL); SRC_POLL = null; }
}

async function loadSources(silent) {
  try {
    const j = await api('/api/sources');
    SRC_DATA = j.sources || [];
    renderSources(j);
  } catch (e) {
    if (!silent) toast('加载来源失败：' + e.message, true);
  }
}

function renderSources(j) {
  const box = $('#sources-list');
  if (!box) return;
  const running = !!(j && j.crawl_running);
  SRC_RUNNING = running;
  const pa = $('#src-pull-all');
  if (pa) {
    pa.disabled = false;
    pa.textContent = running ? '停止采集' : '拉取全部启用来源';
    pa.className = running ? 'btn small warn' : 'btn small';
  }
  if (!SRC_DATA.length) {
    box.innerHTML = '<div class="empty-state mini"><p>还没有来源，粘贴频道分享链接或抖音主页添加</p></div>';
    return;
  }
  box.innerHTML = SRC_DATA.map(s => {
    const st = s.status || {};
    const kindLabel = s.kind === 'douyin' ? '抖音' : 'QQ频道';
    let statusLine = '尚未拉取';
    if (st.last_at) {
      statusLine = `${st.ok ? '成功' : '失败'} · ${esc(st.last_at)} · ${st.pages || '-'} 页 · 新增 ${st.new || 0} · 跳过 ${st.seen || 0}` +
        (st.duration_s !== undefined ? ` · ${st.duration_s}s` : '') +
        (st.error ? ` · 错误：${esc(st.error)}` : '');
    }
    const logs = (st.log_tail || []).slice(-6).join('\n');
    return `<div class="acct-row src-row${s.enabled ? '' : ' disabled'}" data-sid="${esc(s.id)}">
      <div class="acct-main">
        <div class="acct-name">
          <span class="badge ${s.kind === 'douyin' ? '' : 'ok'}">${kindLabel}</span>
          <b>${esc(s.name || s.value)}</b>
          <span class="muted">${esc(s.value || '')}</span>
          <label class="src-toggle"><input type="checkbox" class="src-enabled" ${s.enabled ? 'checked' : ''}> 启用</label>
        </div>
        <div class="acct-sub src-url">${esc(s.url || '')} · 默认 ${s.max_pages || 5} 页</div>
        <div class="acct-sub src-status ${st.ok === false ? 'err' : ''}">${statusLine}</div>
        ${logs ? `<pre class="src-logs">${esc(logs)}</pre>` : ''}
      </div>
      <div class="acct-actions">
        <button type="button" class="btn small primary src-pull" ${running ? 'disabled' : ''}>拉取</button>
        <button type="button" class="btn small ghost src-edit">编辑</button>
        <button type="button" class="btn small danger src-del">删除</button>
      </div>
    </div>`;
  }).join('');
  SRC_DATA.forEach(s => {
    const row = box.querySelector(`.src-row[data-sid="${String(s.id).replace(/"/g, '')}"]`);
    if (!row) return;
    row.querySelector('.src-enabled').onchange = (e) => patchSource(s.id, { enabled: e.target.checked });
    row.querySelector('.src-pull').onclick = () => pullSource(s.id);
    row.querySelector('.src-edit').onclick = () => editSource(s);
    row.querySelector('.src-del').onclick = () => deleteSource(s);
  });
}

async function patchSource(id, body) {
  try {
    await api('/api/sources/' + encodeURIComponent(id), { method: 'PATCH', body: JSON.stringify(body) });
    toast('已保存');
    await loadSources();
    loadState();
  } catch (e) { toast('保存失败：' + e.message, true); }
}

async function pullSource(id) {
  const pages = parseInt(($('#src-pull-pages') && $('#src-pull-pages').value) || '5', 10) || 5;
  try {
    await api('/api/sources/' + encodeURIComponent(id) + '/pull', { method: 'POST', body: JSON.stringify({ pages }) });
    toast(`已开始拉取（${pages} 页）`);
    await loadSources();
  } catch (e) { toast('拉取失败：' + e.message, true); }
}

async function editSource(s) {
  const name = prompt('来源名称', s.name || '');
  if (name === null) return;
  const raw = prompt('链接或频道号（不改请直接确定）', s.url || s.value || '');
  if (raw === null) return;
  const pages = prompt('默认拉取页数（1-20）', String(s.max_pages || 5));
  if (pages === null) return;
  const body = { name, max_pages: parseInt(pages, 10) || 5 };
  if (raw && raw !== (s.url || '')) body.url = raw;
  await patchSource(s.id, body);
}

async function deleteSource(s) {
  if (!confirm(`删除来源「${s.name || s.value}」？已抓取的历史帖子不会删除。`)) return;
  try {
    await api('/api/sources/' + encodeURIComponent(s.id), { method: 'DELETE' });
    toast('已删除来源');
    await loadSources();
    loadState();
  } catch (e) { toast('删除失败：' + e.message, true); }
}

async function addSource() {
  const kind = $('#src-kind').value;
  const raw = ($('#src-input').value || '').trim();
  if (!raw) return toast('先粘贴链接或填频道号', true);
  const name = ($('#src-name').value || '').trim();
  const pages = parseInt($('#src-pages').value || '5', 10) || 5;
  const btn = $('#src-add-btn');
  btn.disabled = true;
  btn.textContent = '解析中…';
  try {
    const r = await api('/api/sources', {
      method: 'POST', body: JSON.stringify({ kind, url: raw, name, pages, max_pages: pages }),
    });
    toast(r.pull_started ? `已添加并开始拉取：${r.source.name}` : `已添加：${r.source.name}`);
    $('#src-input').value = '';
    $('#src-name').value = '';
    await loadSources();
    loadState();
  } catch (e) { toast('添加失败：' + e.message, true); }
  finally { btn.disabled = false; btn.textContent = '添加并拉取'; }
}

async function pullAllSources() {
  if (SRC_RUNNING) return stopCrawl();
  const pages = parseInt(($('#src-pull-pages') && $('#src-pull-pages').value) || '5', 10) || 5;
  try {
    const r = await api('/api/sources/pull_all', { method: 'POST', body: JSON.stringify({ pages }) });
    toast(`已开始拉取全部（${r.count} 个来源，${pages} 页）`);
    await loadSources();
  } catch (e) { toast('拉取失败：' + e.message, true); }
}

function openAccounts() {
  renderAccounts();
  $('#acct-modal').classList.remove('hidden');
  if ($('#acct-name')) $('#acct-name').focus();
}

async function addAccount() {
  const name = ($('#acct-name').value || '').trim();
  const cap = parseInt($('#acct-cap').value || '4', 10);
  const gap = parseInt($('#acct-gap').value || '90', 10);
  if (!Number.isFinite(cap) || cap < 1 || cap > 100) return toast('每日上限范围 1–100', true);
  if (!Number.isFinite(gap) || gap < 5 || gap > 1440) return toast('间隔范围 5–1440 分钟', true);
  QR.done = false;
  QR.lastTs = 0;
  QR.uin = '__new__';
  QR.name = '新账号';
  $('#qr-who').textContent = '新增账号（扫码后自动识别 QQ 号）';
  $('#qr-avatar').innerHTML = '';
  $('#qr-uin').textContent = '扫码后自动识别';
  $('#qr-img').classList.add('hidden');
  $('#qr-img').src = '';
  $('#qr-ph').classList.remove('hidden');
  $('#qr-ph').textContent = '正在启动无头浏览器…';
  qrStatus('准备中…');
  qrShow(true);
  try {
    const r = await api('/api/login/start', {
      method: 'POST',
      body: JSON.stringify({
        new_account: true, name, max_per_day: cap, gap_minutes: gap, timeout: 240,
      }),
    });
    qrRender(r);
    startQrPoll();
  } catch (e) {
    qrStatus(e.message, 'err');
    $('#qr-ph').textContent = '启动失败';
  }
}

async function removeAccount(uin) {
  if (!confirm('移除账号 ' + uin + '？profile 目录会保留。')) return;
  try {
    await api('/api/accounts/remove', {
      method: 'POST', body: JSON.stringify({ uin }),
    });
    toast('已移除 ' + uin);
    await loadState();
    renderAccounts();
  } catch (e) { toast(e.message, true); }
}

async function checkOne(uin) {
  const a = accountByUin(uin) || { uin, name: uin };
  toast('检测 ' + a.name + ' …');
  try {
    const r = await api('/api/check_login', {
      method: 'POST', body: JSON.stringify({ uin }),
    });
    if (r.login_ok === null) toast(r.error || (a.name + ' 登录态未知，稍后重试'), true);
    else toast(a.name + (r.login_ok ? ' 已登录' : ' 未登录，请扫码'), !r.login_ok);
    await loadState();
    renderAccounts();
  } catch (e) { toast(e.message, true); }
}

async function checkLogin() {
  const rows = accounts().filter(a => a.enabled);
  if (!rows.length) { toast('没有配置账号', true); return; }
  for (const a of rows) {
    try {
      const r = await api('/api/check_login', {
        method: 'POST', body: JSON.stringify({ uin: a.uin }),
      });
      if (r.login_ok === null) { toast(r.error || ('跳过 ' + a.uin), true); break; }
      toast(a.uin + (r.login_ok ? ' 已登录' : ' 未登录'), !r.login_ok);
    } catch (e) { toast(e.message, true); break; }
  }
  await loadState();
  renderAccounts();
}

function qrStatus(text, cls) {
  const el = $('#qr-status');
  el.textContent = text || '';
  el.className = 'qr-status' + (cls ? ' ' + cls : '');
}

function qrShow(show) { $('#qr-modal').classList.toggle('hidden', !show); }

function stopQrPoll() {
  if (QR.timer) { clearInterval(QR.timer); QR.timer = null; }
}

function startQrPoll() {
  stopQrPoll();
  QR.timer = setInterval(pollQr, 1500);
}

async function openQrLogin(uin, name) {
  QR.done = false;
  QR.lastTs = 0;
  QR.uin = uin;
  QR.name = name || uin;
  $('#qr-who').textContent = QR.name;
  $('#qr-avatar').innerHTML = avatarHTML(uin, '', QR.name);
  $('#qr-uin').textContent = uin;
  $('#qr-img').classList.add('hidden');
  $('#qr-img').src = '';
  $('#qr-ph').classList.remove('hidden');
  $('#qr-ph').textContent = '正在启动无头浏览器…';
  qrStatus('准备中…');
  qrShow(true);
  try {
    const r = await api('/api/login/start', {
      method: 'POST', body: JSON.stringify({ uin, timeout: 240 }),
    });
    qrRender(r);
    startQrPoll();
  } catch (e) {
    qrStatus(e.message, 'err');
    $('#qr-ph').textContent = '启动失败';
  }
}

async function pollQr() {
  try {
    const st = await api('/api/login/status?uin=' + encodeURIComponent(QR.uin));
    qrRender(st);
  } catch (e) { /* 服务重启等瞬断，下个 tick 再试 */ }
}

function qrRender(st) {
  if (!st) return;
  if (st.qr_ts && st.qr_ts !== QR.lastTs) {
    QR.lastTs = st.qr_ts;
    const img = $('#qr-img');
    img.src = `/api/login/qr?uin=${encodeURIComponent(QR.uin)}&t=${st.qr_ts}`;
    img.classList.remove('hidden');
    $('#qr-ph').classList.add('hidden');
  }
  const label = {
    idle: '未开始',
    starting: '正在启动浏览器…',
    waiting: st.qr_ts
      ? (st.expires_in ? `请用手机 QQ 扫码登录（${st.expires_in}s）` : '请用手机 QQ 扫码登录')
      : (st.message || '正在获取二维码…'),
    success: '登录成功 ✓',
    timeout: '超时：二维码已失效，请重新发起',
    error: '失败：' + (st.error || st.message || '未知错误'),
    cancelled: '已取消',
  }[st.state] || st.message || st.state;
  const cls = st.state === 'success' ? 'ok'
    : (st.state === 'error' || st.state === 'timeout') ? 'err' : '';
  qrStatus(label, cls);

  if (st.state === 'success' && !QR.done) {
    QR.done = true;
    stopQrPoll();
    const created = st.created_uin || '';
    const msg = st.new_account
      ? (created ? (st.created_existing ? `账号 ${created} 已存在，已更新登录态` : `已添加账号 ${created}`)
        : '登录成功')
      : (QR.name + ' 登录成功');
    toast(msg);
    loadState().then(renderAccounts);
    setTimeout(() => {
      qrShow(false);
      $('#qr-img').src = '';
      if (st.new_account && created && !st.created_existing && $('#acct-name')) {
        $('#acct-name').value = '';
      }
      if (!$('#acct-modal').classList.contains('hidden')) renderAccounts();
      renderAcctFilter();
    }, 1200);
  } else if (['timeout', 'error', 'cancelled'].includes(st.state)) {
    stopQrPoll();
  }
}

async function closeQrLogin() {
  stopQrPoll();
  qrShow(false);
  $('#qr-img').src = '';
  try {
    await api('/api/login/stop', {
      method: 'POST', body: JSON.stringify({ uin: QR.uin }),
    });
  } catch (e) { /* 无会话 */ }
}

/* ---------------- 大图 ---------------- */
function openLightbox(idx) {
  const imgs = S.media.map((m, i) => ({ url: m.url, i, exists: m.exists }))
    .filter(m => m.exists);
  const pos = imgs.findIndex(m => m.i === idx);
  if (pos < 0) return;
  S.lb = { imgs, pos };
  renderLightbox();
  $('#lightbox').classList.remove('hidden');
}

function renderLightbox() {
  const { imgs, pos } = S.lb;
  const url = imgs[pos].url;
  const img = $('#lb-img');
  const vid = $('#lb-video');
  if (isVideoUrl(url)) {
    img.classList.add('hidden');
    img.src = '';
    vid.classList.remove('hidden');
    vid.src = url;
    vid.play().catch(() => {});
  } else {
    vid.pause();
    vid.classList.add('hidden');
    vid.removeAttribute('src');
    img.classList.remove('hidden');
    img.src = url;
  }
  $('#lb-count').textContent = imgs.length > 1 ? `${pos + 1} / ${imgs.length}` : '';
  const show = imgs.length > 1 ? 'visible' : 'hidden';
  $('#lb-prev').style.visibility = show;
  $('#lb-next').style.visibility = show;
}

function stepLightbox(d) {
  if (!S.lb) return;
  const n = S.lb.imgs.length;
  S.lb.pos = (S.lb.pos + d + n) % n;
  renderLightbox();
}

function closeLightbox() {
  $('#lightbox').classList.add('hidden');
  $('#lb-img').src = '';
  const vid = $('#lb-video');
  vid.pause();
  vid.classList.add('hidden');
  vid.removeAttribute('src');
  S.lb = null;
}

/* ---------------- 初始化 ---------------- */
function bindTop() {
  $('#btn-pause').onclick = togglePause;
  $('#btn-crawl').onclick = crawl;
  $('#btn-crawl-stop').onclick = stopCrawl;
  $('#btn-check').onclick = checkLogin;
  $('#btn-sync').onclick = syncRemote;
  $('#proxy-clear-btn').onclick = async () => {
    if (!confirm('清空全部账号的代理，恢复直连？')) return;
    try {
      await api('/api/accounts/proxy_clear', { method: 'POST', body: {} });
      toast('已清空全部代理（直连）');
      await loadState();
      renderAccounts();
    } catch (e) { toast('清空失败：' + e.message, true); }
  };
  $('#proxy-batch-btn').onclick = async () => {
    const text = ($('#proxy-batch') && $('#proxy-batch').value) || '';
    if (!text.trim()) return toast('先粘贴代理（每行：QQ号 代理地址）', true);
    try {
      const r = await api('/api/accounts/proxy_batch', {
        method: 'POST', body: JSON.stringify({ text }),
      });
      toast(`已保存 ${r.updated.length} 条` + ((r.errors && r.errors.length) ? `，${r.errors.length} 行未识别` : ''));
      $('#proxy-batch').value = '';
      await loadState();
      renderAccounts();
    } catch (e) { toast('批量保存失败：' + e.message, true); }
  };
  $('#ramp-advance').onclick = () => rampAction('advance');
  $('#ramp-rollback').onclick = () => rampAction('rollback');
  $('#ramp-resume').onclick = () => rampAction('resume');
  $('#btn-sources').onclick = openSources;
  $('#btn-plan-all').onclick = planAll;
  $('#btn-requeue').onclick = requeueOverdue;
  if ($('#daily-save')) $('#daily-save').onclick = () => saveDailyPosts(false);
  if ($('#daily-auto')) $('#daily-auto').onclick = () => saveDailyPosts(true);
  if ($('#daily-posts')) $('#daily-posts').onkeydown = (e) => {
    if (e.key === 'Enter') { e.preventDefault(); saveDailyPosts(false); }
  };
  $('#inv-save').onclick = saveInventory;
  $('#sources-close').onclick = closeSources;
  $('#sources-modal').onclick = (e) => { if (e.target.id === 'sources-modal') closeSources(); };
  $('#src-add-btn').onclick = addSource;
  $('#src-pull-all').onclick = pullAllSources;
  $('#btn-accounts').onclick = () => {
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {});
    }
    openAccounts();
  };
  $('#btn-create-guild').onclick = openGuildCreate;
  $('#guild-close').onclick = closeGuildCreate;
  $('#guild-cancel').onclick = closeGuildCreate;
  $('#guild-modal').onclick = (e) => { if (e.target.id === 'guild-modal') closeGuildCreate(); };
  $('#guild-submit').onclick = submitGuildCreate;

  $('#btn-tools').onclick = (e) => {
    e.stopPropagation();
    toggleMenu($('#tools-menu'), $('#btn-tools'));
  };

  $('#acct-add-btn').onclick = addAccount;
  $('#qr-close').onclick = closeQrLogin;
  $('#qr-modal').onclick = (e) => { if (e.target.id === 'qr-modal') closeQrLogin(); };
  $('#acct-close').onclick = () => $('#acct-modal').classList.add('hidden');
  $('#acct-modal').onclick = (e) => {
    if (e.target.id === 'acct-modal') $('#acct-modal').classList.add('hidden');
  };

  $('#btn-refresh').onclick = refreshKeep;
  $('#sel-all').onclick = selectAllPage;
  $('#sel-approve').onclick = () => batchAction('approve');
  $('#sel-reject').onclick = () => batchAction('reject');
  $('#sel-clear').onclick = clearSel;

  $('#lb-close').onclick = closeLightbox;
  $('#lb-prev').onclick = () => stepLightbox(-1);
  $('#lb-next').onclick = () => stepLightbox(1);
  $('#lightbox').onclick = (e) => { if (e.target.id === 'lightbox') closeLightbox(); };

  $('#acct-filter-btn').onclick = (e) => {
    e.stopPropagation();
    renderAcctFilter();
    toggleMenu($('#acct-filter-menu'), $('#acct-filter-btn'));
  };

  $('#source-filter').onchange = (e) => {
    const v = e.target.value;
    if (S.dirty && !confirm('当前修改还没保存，切换来源会丢失。继续？')) {
      e.target.value = S.source;
      return;
    }
    S.source = v;
    S.current = null;
    S.dirty = false;
    S.selected.clear();
    S.lastIdx = null;
    $('#detail').innerHTML = emptyState();
    renderSourceFilter();
    saveUI();
    loadList(true);
  };

  $('#sort-select').onchange = (e) => {
    S.sort = e.target.value;
    saveUI();
    loadList(true);
  };

  // 点菜单项后收起；点空白处收起全部菜单
  document.addEventListener('click', (e) => {
    if (e.target.closest('.menu button')) { closeMenus(); return; }
    if (!e.target.closest('.menu-wrap')) closeMenus();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeMenus();
      if (!$('#acct-modal').classList.contains('hidden')) $('#acct-modal').classList.add('hidden');
      if (!$('#guild-modal').classList.contains('hidden')) closeGuildCreate();
      if (!$('#qr-modal').classList.contains('hidden')) closeQrLogin();
    }
    if ($('#lightbox').classList.contains('hidden')) return;
    if (e.key === 'Escape') closeLightbox();
    else if (e.key === 'ArrowLeft') stepLightbox(-1);
    else if (e.key === 'ArrowRight') stepLightbox(1);
  });

  $$('#tabs .seg').forEach(t => t.onclick = () => {
    if (S.dirty && !confirm('当前修改还没保存，切换会丢失。继续？')) return;
    $$('#tabs .seg').forEach(x => x.classList.remove('active'));
    t.classList.add('active');
    S.status = t.dataset.status;
    S.current = null; S.dirty = false; S.selected.clear(); S.lastIdx = null;
    $('#detail').innerHTML = emptyState();
    loadList(true);
  });
  let tmr;
  $('#search').oninput = (e) => {
    clearTimeout(tmr);
    tmr = setTimeout(() => { S.q = e.target.value.trim(); loadList(true); }, 300);
  };
}

async function boot() {
  bindTop();
  initResizer();
  initTopResizer();
  initSideDrawer();
  bindListScroll();

  // 恢复上次的标签页 / 搜索 / 选中帖 / 滚动位置
  const ui = loadUI();
  if (ui.q) { S.q = ui.q; $('#search').value = ui.q; }
  if (ui.account) S.account = ui.account;
  if (ui.source) S.source = ui.source;
  if (ui.sort) S.sort = ui.sort;
  const sortSel = $('#sort-select');
  if (![...sortSel.options].some(o => o.value === S.sort)) S.sort = 'newest';
  sortSel.value = S.sort;
  if (ui.status) {
    S.status = ui.status;
    $$('#tabs .seg').forEach(t => t.classList.toggle('active', t.dataset.status === ui.status));
  }

  await loadState();
  renderAcctFilter();
  await loadList(true);

  const wantPage = Math.max(1, ui.page || 1);
  while (S.page < wantPage) {
    S.page += 1;
    await loadList(false);
  }
  if (ui.current) {
    try { await selectPost(ui.current); } catch (e) { /* 已不存在 */ }
  }
  $('#list').scrollTop = ui.scroll || 0;
  saveUI();

  // 只轮询状态，不再整表重载；有新数据用「列表有更新」提示
  setInterval(loadState, 5000);
  setInterval(syncCurrent, 6000);
}

boot();
