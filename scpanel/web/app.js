/* SLAI 算力面板：页面逻辑。
 *
 * 数据只来自本机后端（同源 /api/*）。所有来自数据的文字都用 textContent 写入。
 */
(function () {
  'use strict';

  // =================================================================== token

  /* The API token goes in the X-SCPanel-Token header. The backend only puts it into the
   * page when the request for the page itself carried it, so it is kept in localStorage
   * (per origin, which includes the port) for reloads that only have the cookie. */
  var TOKEN_KEY = 'scpanel_token';

  function storedToken() {
    try { return window.localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; }
  }

  function readToken() {
    var meta = document.querySelector('meta[name="scpanel-token"]');
    var fromMeta = meta ? meta.getAttribute('content') || '' : '';
    var url = new URL(window.location.href);
    var fromUrl = url.searchParams.get('t') || '';
    var stored = storedToken();
    // A filled meta tag means the backend accepted this load's token. With an empty tag a
    // ?t= in the address was not accepted, so the stored token is the better guess.
    var t = fromMeta || stored || fromUrl;
    if (t && t !== stored) {
      try { window.localStorage.setItem(TOKEN_KEY, t); } catch (e) { /* storage may be unavailable */ }
    }
    if (url.searchParams.has('t') || url.searchParams.has('c')) {
      // Keep the token and the one-time launch code (already used) out of the address bar and history.
      url.searchParams.delete('t');
      url.searchParams.delete('c');
      window.history.replaceState(null, '', url.pathname + url.search + url.hash);
    }
    return t;
  }

  var TOKEN = readToken();

  // =================================================================== utils

  function $(id) { return document.getElementById(id); }

  function add(parent, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(parent, x); }); return; }
    if (typeof c === 'string' || typeof c === 'number') parent.appendChild(document.createTextNode(String(c)));
    else parent.appendChild(c);
  }

  function el(tag, attrs) {
    var e = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === 'class') e.className = v;
        else if (k === 'text') e.textContent = String(v);
        else if (k === 'style') Object.keys(v).forEach(function (p) { e.style.setProperty(p, v[p]); });
        else if (k.slice(0, 2) === 'on' && typeof v === 'function') e.addEventListener(k.slice(2), v);
        else e.setAttribute(k, v === true ? '' : String(v));
      });
    }
    for (var i = 2; i < arguments.length; i++) add(e, arguments[i]);
    return e;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function fill(node) {
    clear(node);
    for (var i = 1; i < arguments.length; i++) add(node, arguments[i]);
    return node;
  }

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function pad2(n) { return n < 10 ? '0' + n : String(n); }
  function nowSec() { return Date.now() / 1000; }

  function fmtNum(v, digits) {
    if (!isNum(v)) return '—';
    var d = digits || 0;
    var r = Math.pow(10, d);
    return (Math.round(v * r) / r).toLocaleString('zh-CN', { maximumFractionDigits: d });
  }
  function fmtInt(v) { return fmtNum(v, 0); }
  function fmtGpu(v) { return isNum(v) ? fmtNum(v, v % 1 ? 1 : 0) + ' 卡' : '—'; }
  function fmtJob(v) { return isNum(v) ? fmtNum(v, v % 1 ? 1 : 0) + ' 个' : '—'; }

  function minParts(m) {
    if (!isNum(m)) return ['—', ''];
    if (m < 1) return ['<1', '分钟'];
    if (m < 60) return [String(Math.round(m)), '分钟'];
    if (m < 48 * 60) {
      var h = m / 60;
      return [String(h < 10 ? Math.round(h * 10) / 10 : Math.round(h)), '小时'];
    }
    return [String(Math.round(m / 144) / 10), '天'];
  }
  function fmtMin(m) { var p = minParts(m); return p[1] ? p[0] + ' ' + p[1] : p[0]; }
  function fmtSec(s) { return isNum(s) ? fmtMin(s / 60) : '—'; }

  function fmtBytes(b) {
    if (!isNum(b)) return '—';
    var units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    var i = 0, v = b;
    while (Math.abs(v) >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (Math.round(v * 10) / 10) + ' ' + units[i];
  }

  var TB = Math.pow(1024, 4);

  /* AFS sizes come from sco in steps of 0.1 TB; derived values get no finer precision. */
  function fmtCoarseBytes(b, scale) {
    if (!isNum(b)) return '—';
    if (!(scale >= TB)) return fmtBytes(b);
    var tb = Math.round(b / TB * 10) / 10;
    if (tb === 0 && b > 0) return '不到 0.1 TB';
    return tb.toFixed(1) + ' TB';
  }

  function fmtTime(t) {
    if (!isNum(t)) return '—';
    var d = new Date(t * 1000);
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtTimeFull(t) {
    if (!isNum(t)) return '—';
    var d = new Date(t * 1000);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
  }
  function fmtClock(t) {
    if (!isNum(t)) return '—';
    var d = new Date(t * 1000);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtAgo(t) {
    if (!isNum(t)) return '—';
    var s = Math.max(0, nowSec() - t);
    if (s < 5) return '刚刚';
    if (s < 60) return Math.floor(s) + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
    return Math.floor(s / 86400) + ' 天前';
  }

  function toast(msg, isError) {
    var t = el('div', { 'class': 'toast' + (isError ? ' is-error' : ''), role: isError ? 'alert' : 'status' }, msg);
    $('toasts').appendChild(t);
    setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, isError ? 7000 : 4000);
  }

  // ================================================================ labels

  var PHASES = {
    running: { label: '运行中' },
    queued: { label: '排队中' },
    starting: { label: '启动中' },
    recovering: { label: '恢复中' },
    stopping: { label: '停止中' },
    succeeded: { label: '已完成', icon: '✓' },
    failed: { label: '失败', icon: '✕' },
    stopped: { label: '已停止', icon: '■' },
    deleted: { label: '已删除', icon: '–' },
    unknown: { label: '未知' }
  };
  var PHASE_ORDER = ['running', 'starting', 'recovering', 'stopping', 'queued', 'succeeded', 'failed', 'stopped', 'deleted', 'unknown'];
  var QUOTA = { SPOT: '闲时', RESERVED: '标准', UNKNOWN: '未知' };
  var CCI_STATES = { RUNNING: '运行中', SUSPENDED: '已暂停', PROGRESSING: '处理中', PENDING: '等待中', FAILED: '失败', STOPPED: '已停止' };
  var LEVELS = { info: '信息', warn: '警告', error: '错误' };
  var KINDS = {
    job_running: '任务开跑', job_finished: '任务完成', job_failed: '任务失败', job_stopped: '任务停止',
    queue_long: '排队过久', afs_high: '存储将满', reserved_idle: '标准卡空闲', source_error: '数据源出错',
    source_recovered: '数据源恢复', afs_detected: '识别存储卷', notify_test: '测试通知', gpu_idle: '显卡可能空闲'
  };
  var SOURCES = { jobs_active: '活跃任务', jobs_recent: '新任务', cci: 'CCI 应用', afs: 'AFS 存储' };
  var ERROR_KINDS = {
    not_found: '未找到', too_large: '返回数据过大', rate_limited: '请求过于频繁', auth: '认证失败',
    timeout: '超时', not_installed: '找不到 sco', server: '服务端错误', forbidden_command: '命令被拦截'
  };
  var WORKER_PHASES = { running: '运行中', pending: '等待中', succeeded: '已完成', failed: '失败', unknown: '未知' };

  function workerPhase(p) {
    if (!p) return '—';
    return WORKER_PHASES[String(p).toLowerCase()] || p;
  }

  function phasePill(phase) {
    var p = PHASES[phase] || PHASES.unknown;
    return el('span', { 'class': 'pill ph-' + (PHASES[phase] ? phase : 'unknown') },
      p.icon ? el('span', { 'class': 'st-ico', 'aria-hidden': 'true' }, p.icon) : null, p.label);
  }

  /* level: good | info | warn | serious | error | neutral */
  function stIcon(level, srText) {
    var glyph = { good: '✓', info: 'i', warn: '!', serious: '!', error: '✕', neutral: '·' }[level] || '·';
    var cls = { good: 'st-good', info: 'st-info', warn: 'st-warn', serious: 'st-serious', error: 'st-error' }[level] || 'st-neutral';
    return el('span', { 'class': 'st ' + cls },
      el('span', { 'class': 'st-ico', 'aria-hidden': 'true' }, glyph),
      srText ? el('span', { 'class': 'sr-only' }, srText) : null);
  }

  function meTag() { return el('span', { 'class': 'tag tag-me' }, '我'); }
  function quotaText(q) { return QUOTA[q] || q || '—'; }
  function clusterLabel(name, display) { return display || name || '—'; }

  function gpuText(j) {
    if (j.gpus > 0) return j.gpus + ' 卡';
    if (j.mig > 0) return 'MIG ×' + j.mig;
    return '0 卡';
  }

  // =================================================================== API

  // Generic English messages from the HTTP layer of the backend.
  var HTTP_ERRORS = {
    'not found': '接口不存在',
    'forbidden host': '访问地址不被允许',
    'forbidden origin': '请求来源不被允许',
    'request too large': '请求太大',
    'bad Content-Length': '请求格式不正确',
    'invalid job name': '任务名不合法'
  };

  function httpErrorText(status, data) {
    var msg = data && typeof data.error === 'string' ? data.error : '';
    if (status === 401 || (status === 403 && /token/i.test(msg))) return '会话已过期';
    if (HTTP_ERRORS[msg]) return HTTP_ERRORS[msg];
    if (status >= 500 && (!msg || msg === 'internal error')) return '后端出错（HTTP ' + status + '）';
    return msg || '请求失败（HTTP ' + status + '）';
  }

  function isAuthFailure(status, data) {
    var msg = data && typeof data.error === 'string' ? data.error : '';
    return status === 401 || (status === 403 && msg !== 'forbidden host' && msg !== 'forbidden origin');
  }

  function api(path, opts) {
    opts = opts || {};
    var method = opts.method || 'GET';
    var sent = TOKEN;
    var headers = { 'Accept': 'application/json' };
    if (sent) headers['X-SCPanel-Token'] = sent;
    var init = { method: method, headers: headers, credentials: 'same-origin', cache: 'no-store' };
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(path, init).then(function (r) {
      return r.text().then(function (txt) {
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }
        if (isAuthFailure(r.status, data)) {
          // Another tab may have stored the token of a restarted backend; try that once.
          var fresh = storedToken();
          if (!opts.retried && fresh && fresh !== sent) {
            TOKEN = fresh;
            return api(path, { method: opts.method, body: opts.body, retried: true });
          }
          if (method === 'GET') { if (r.status === 401) S.authLost = true; }
          else S.tokenStale = true;
          renderBanner();
        }
        if (!r.ok) {
          var err = new Error(httpErrorText(r.status, data));
          err.status = r.status;
          err.data = data;
          throw err;
        }
        if (method === 'GET') S.authLost = false;
        else if (S.tokenStale) { S.tokenStale = false; renderBanner(); }
        return data;
      });
    }, function () {
      var err = new Error('连不上本机后端');
      err.network = true;
      throw err;
    });
  }

  // =========================================================== preferences

  /* UI preferences are saved in the backend's config.json ("ui"), because the macOS app
   * gets a new port and fresh web storage on every launch. localStorage only caches them
   * so the first paint already uses them. */
  var UI_CACHE_KEY = 'scpanel.ui';

  function readUiCache() {
    try {
      var v = JSON.parse(window.localStorage.getItem(UI_CACHE_KEY) || '{}');
      return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
    } catch (e) { return {}; }
  }

  /* The backend writes the saved theme into <html data-theme> when it serves the page, so
   * the first paint is right even with empty web storage. Like config.ui once it arrives,
   * it wins over the local cache. */
  function servedTheme() {
    var t = document.documentElement.getAttribute('data-theme');
    return t === 'auto' || t === 'light' || t === 'dark' ? t : null;
  }

  // touched: keys changed on this page, which win over the backend's copy when it arrives.
  var prefs = { ui: readUiCache(), touched: {}, timer: null, saving: false, again: false, loaded: false };
  if (servedTheme()) prefs.ui.theme = servedTheme();

  function pref(key, dflt) {
    var v = prefs.ui[key];
    return v === undefined || v === null ? dflt : v;
  }

  function writeUiCache() {
    try { window.localStorage.setItem(UI_CACHE_KEY, JSON.stringify(prefs.ui)); } catch (e) { /* ignore */ }
  }

  function setPref(key, value) {
    // The backend keeps strings up to 64 characters; longer ones stay for this page only.
    if (typeof value === 'string' && value.length > 64) return;
    if (prefs.ui[key] === value) return;
    prefs.ui[key] = value;
    prefs.touched[key] = true;
    writeUiCache();
    clearTimeout(prefs.timer);
    prefs.timer = setTimeout(savePrefs, 800);
  }

  function savePrefs() {
    // The whole object is sent, so wait until the backend's copy has been merged in.
    if (!prefs.loaded) { prefs.timer = setTimeout(savePrefs, 800); return; }
    prefs.timer = null;
    if (prefs.saving) { prefs.again = true; return; }
    prefs.saving = true;
    var body = {};
    Object.keys(prefs.ui).forEach(function (k) { body[k] = prefs.ui[k]; });
    api('/api/config', { method: 'POST', body: { ui: body } }).then(function (cfg) {
      if (S.config && cfg && cfg.ui) S.config.ui = cfg.ui;
    }, function () {
      // Not fatal: the preference still applies on this page and stays in the local cache.
    }).then(function () {
      prefs.saving = false;
      if (prefs.again) { prefs.again = false; savePrefs(); }
    });
  }

  function oneOf(v, allowed, dflt) { return allowed.indexOf(v) >= 0 ? v : dflt; }

  function themePref() {
    var t = pref('theme', 'auto');
    return t === 'system' ? 'auto' : oneOf(t, ['auto', 'light', 'dark'], 'auto');
  }

  function uiFromPrefs() {
    var scope = pref('trend_scope', 'ws');
    return {
      // The workspace page's trend: the whole workspace or one cluster.
      trendScope: typeof scope === 'string' && scope && scope !== 'mine' ? scope : 'ws',
      trendMetric: oneOf(pref('trend_metric'), ['g', 'j'], 'g'),
      trendRange: oneOf(pref('trend_range'), [1, 6, 24, 168], 24),
      // The overview's trend of my own jobs.
      mineMetric: oneOf(pref('mine_trend_metric'), ['g', 'j'], 'g'),
      mineRange: oneOf(pref('mine_trend_range'), [1, 6, 24, 168], 24),
      gpuRange: oneOf(pref('gpu_range'), [6, 24, 168], 24),
      qHours: oneOf(pref('queue_hours'), [6, 24, 72, 168], 24),
      qQuota: oneOf(pref('queue_quota'), ['ALL', 'SPOT', 'RESERVED'], 'ALL')
    };
  }

  /* Called once with config.ui from the backend. */
  function applyServerPrefs(ui) {
    if (prefs.loaded) return;
    prefs.loaded = true;
    if (!ui || typeof ui !== 'object' || Array.isArray(ui)) return;
    if (!Object.keys(ui).length) {
      // Nothing saved on this backend yet: start from what this browser remembers.
      if (Object.keys(prefs.ui).length && !prefs.timer) prefs.timer = setTimeout(savePrefs, 800);
      return;
    }
    var local = prefs.ui;
    prefs.ui = {};
    Object.keys(ui).forEach(function (k) { prefs.ui[k] = ui[k]; });
    // Changes made in the first moments, before this answer arrived, are kept.
    Object.keys(prefs.touched).forEach(function (k) { prefs.ui[k] = local[k]; });
    writeUiCache();
    syncUiFromPrefs();
  }

  function syncUiFromPrefs() {
    var u = uiFromPrefs();
    var hoursChanged = u.qHours !== S.ui.qHours;
    var gpuChanged = u.gpuRange !== S.ui.gpuRange;
    S.ui.trendScope = u.trendScope;
    S.ui.trendScopeWanted = u.trendScope;
    S.ui.trendMetric = u.trendMetric;
    S.ui.trendRange = u.trendRange;
    S.ui.mineMetric = u.mineMetric;
    S.ui.mineRange = u.mineRange;
    S.ui.gpuRange = u.gpuRange;
    S.ui.qHours = u.qHours;
    S.ui.qQuota = u.qQuota;
    applyTheme(themePref(), false);
    setSeg($('trend-metric'), S.ui.trendMetric);
    setSeg($('trend-range'), S.ui.trendRange);
    setSeg($('mine-trend-metric'), S.ui.mineMetric);
    setSeg($('mine-trend-range'), S.ui.mineRange);
    setSeg($('gpu-range'), S.ui.gpuRange);
    setSeg($('q-hours'), S.ui.qHours);
    setSeg($('q-quota'), S.ui.qQuota);
    if (S.tab === 'overview' || S.tab === 'workspace') loadHistory(false);
    if (hoursChanged && S.tab === 'queue') loadWaits(true);
    if (gpuChanged && S.tab === 'nodes') loadGpuHistory(true);
    renderTab();
  }

  // ================================================================= state

  var INITIAL_UI = uiFromPrefs();

  // A demo copy marks its title, as the macOS app marks its window. The Windows tray also
  // relies on it: it only raises a window whose title is exactly its own (scpanel/desktop/
  // win32.py), so a real copy never brings a demo copy's window to the front, or the reverse.
  // The backend fills the meta tag, so the mark is there before the first snapshot arrives.
  var DEMO_MARK = '（演示数据）';

  function pageIsDemo() {
    var meta = document.querySelector('meta[name="scpanel-demo"]');
    return !!meta && meta.getAttribute('content') === '1';
  }

  var S = {
    demo: pageIsDemo(),
    snap: null,
    renderedAt: null,
    connErr: null,
    authLost: false,
    tokenStale: false,
    tab: 'overview',
    config: null,
    about: null,
    hist: {},   // hours -> {data, at, loading, error}: /api/history answers
    spark: null, sparkAt: 0,
    gpu: null, gpuAt: 0, gpuLoading: false, gpuError: null,
    gpuHist: null, gpuHistAt: 0, gpuHistLoading: false,
    gpuSampling: false,
    waits: null, waitsAt: 0, waitsLoading: false,
    afsHist: null, afsHistAt: 0,
    aossHist: null, aossHistAt: 0, aossScanning: false, aossReadyLocal: 0, aossSig: null, aossOpen: {},
    events: {},
    eventsLoaded: false,
    refreshing: false,
    snapTimer: null,
    ui: {
      trendScope: INITIAL_UI.trendScope,
      trendScopeWanted: INITIAL_UI.trendScope,
      trendMetric: INITIAL_UI.trendMetric,
      trendRange: INITIAL_UI.trendRange,
      mineMetric: INITIAL_UI.mineMetric,
      mineRange: INITIAL_UI.mineRange,
      gpuRange: INITIAL_UI.gpuRange,
      qHours: INITIAL_UI.qHours,
      qQuota: INITIAL_UI.qQuota,
      evLevel: '',
      evKind: ''
    },
    jf: { mine: false, cluster: '', phase: '', quota: '', q: '' },
    gf: { cluster: '', quota: '', state: '', q: '' },
    cf: { mine: false, state: '', cluster: '', q: '' },
    wizard: { open: false, step: 1, dismissed: false }
  };
  try { S.wizard.dismissed = window.sessionStorage.getItem('scpanel.wizardDismissed') === '1'; } catch (e) { /* ignore */ }

  // ============================================================ segmented

  function setSeg(seg, value) {
    var btns = seg.querySelectorAll('button[data-value]');
    btns.forEach(function (b) {
      var on = b.getAttribute('data-value') === String(value);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.setAttribute('tabindex', on ? '0' : '-1');
    });
  }

  function bindSeg(seg, onChange) {
    seg.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-value]');
      if (!b || !seg.contains(b)) return;
      setSeg(seg, b.getAttribute('data-value'));
      onChange(b.getAttribute('data-value'));
    });
    seg.addEventListener('keydown', function (e) {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      var btns = Array.prototype.slice.call(seg.querySelectorAll('button[data-value]'));
      var i = btns.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      var n = btns[(i + (e.key === 'ArrowLeft' ? btns.length - 1 : 1)) % btns.length];
      n.focus();
      n.click();
    });
  }

  // ================================================================ theme

  function applyTheme(theme, save) {
    theme = oneOf(theme, ['auto', 'light', 'dark'], 'auto');
    if (save) setPref('theme', theme);
    if (theme === 'auto') document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', theme);
    setSeg($('theme-seg'), theme);
  }

  // ================================================================= tabs

  var TABS = ['overview', 'workspace', 'nodes', 'jobs', 'queue', 'users', 'cci', 'storage', 'events', 'settings'];
  var TAB_TITLES = {
    overview: '总览', workspace: '全空间', nodes: '节点与显卡', jobs: '任务', queue: '排队分析', users: '成员',
    cci: 'CCI', storage: '存储', events: '事件', settings: '设置'
  };

  function showTab(name) {
    if (TABS.indexOf(name) < 0) name = 'overview';
    var changed = S.tab !== name;
    S.tab = name;
    // A link may ask for a part of the page (for example the filtered node table) instead of its top.
    var target = S.scrollTarget;
    S.scrollTarget = null;
    S.scrollHold = null;
    if (changed && !target) window.scrollTo(0, 0);
    TABS.forEach(function (t) { $('tab-' + t).hidden = t !== name; });
    document.querySelectorAll('#sidenav a').forEach(function (a) {
      if (a.getAttribute('data-tab') === name) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    updateTitle();
    Charts.hideTip();
    renderTab();
    loadForTab(false);
    if (target && $(target)) {
      $(target).scrollIntoView({ block: 'start' });
      // The parts above the target may still be loading and push it down when their data comes
      // in (on the nodes page: the sampling status and table, and the trend chart).
      if (name === 'nodes') S.scrollHold = { id: target, tab: name, until: Date.now() + 10000, wait: { gpu: 1, hist: 1 } };
    }
  }

  /* Bring the target of a jump back into view after a part of the page has rendered with its
   * data (``part``: 'gpu' or 'hist'). Stops once those parts are in, after 10 seconds, on
   * another page, or as soon as the user scrolls, clicks or types (see releaseScroll). */
  function keepScroll(part) {
    var h = S.scrollHold;
    if (!h) return;
    var node = $(h.id);
    if (h.tab !== S.tab || Date.now() > h.until || !node) { S.scrollHold = null; return; }
    node.scrollIntoView({ block: 'start' });
    if (part) delete h.wait[part];
    if (!Object.keys(h.wait).length) S.scrollHold = null;
  }

  function releaseScroll() { S.scrollHold = null; }

  /* Open the nodes page at its node table (filters first). */
  function goNodeTable() {
    S.scrollTarget = 'gpu-filters';
    goTab('nodes');
  }

  function updateTitle() {
    var tab = TAB_TITLES[S.tab] || TAB_TITLES.overview;
    document.title = tab + ' · SLAI 算力面板' + (S.demo ? DEMO_MARK : '');
  }

  function goTab(name) {
    if (window.location.hash !== '#' + name) window.location.hash = name;
    else showTab(name);
  }

  function renderTab() {
    var t = S.tab;
    if (t === 'settings') { renderSettings(); return; }
    if (t === 'events') { renderEvents(); return; }
    if (!S.snap) return;
    if (t === 'overview') renderOverview();
    else if (t === 'workspace') renderWorkspace();
    else if (t === 'nodes') renderNodes();
    else if (t === 'jobs') renderJobs();
    else if (t === 'queue') renderQueue();
    else if (t === 'users') renderUsers();
    else if (t === 'cci') renderCci();
    else if (t === 'storage') renderStorage();
  }

  function loadForTab(force) {
    var t = S.tab;
    if (t === 'overview') { loadHistory(force); loadSpark(force); }
    else if (t === 'workspace') { loadHistory(force); loadSpark(force); }
    else if (t === 'nodes') { loadGpu(force); loadGpuHistory(force); }
    else if (t === 'queue') loadWaits(force);
    else if (t === 'storage') { loadAfsHistory(force); loadAossHistory(force); }
    else if (t === 'events') loadEvents();
    else if (t === 'settings') { loadConfig(true); loadAbout(); }
  }

  // ============================================================== header

  function computeStatus() {
    if (S.authLost) return { state: 'auth', text: '会话过期' };
    if (S.connErr) return S.connErr.network ? { state: 'down', text: '后端无响应' } : { state: 'down', text: '后端出错' };
    var snap = S.snap;
    if (!snap) return { state: 'loading', text: '连接中' };
    if (snap.setup_required) return { state: 'setup', text: '未设置' };
    var src = snap.sources.jobs_active;
    if (src.ok === false && (src.updated_at === null || (src.fails || 0) >= 3 ||
        src.error_kind === 'auth' || src.error_kind === 'not_installed')) {
      return { state: 'error', text: '出错' };
    }
    if (src.ok === null || src.ok === undefined) return { state: 'pending', text: '首次采集中' };
    var stale = Object.keys(snap.sources).some(function (k) { return snap.sources[k].stale; });
    if (src.ok !== true || stale) return { state: 'stale', text: '数据过期' };
    var bf = backfill();
    if (bf && !bf.done) return bf.error ? { state: 'stale', text: '回填失败' } : { state: 'pending', text: '回填中' };
    return { state: 'ok', text: '实时' };
  }

  // ------------------------------------------------------------ backfill

  function backfill() {
    var src = S.snap && S.snap.sources ? S.snap.sources.jobs_recent : null;
    return src && src.backfill ? src.backfill : null;
  }

  /* Why figures over the last ``hours`` hours may be incomplete; null when they are not. */
  function partialText(hours) {
    var src = S.snap && S.snap.sources ? S.snap.sources.jobs_recent : null;
    // Before the first collection the overview says so on its own.
    if (!src || S.snap.setup_required || !fetched('jobs_active')) return null;
    var bf = src.backfill;
    if (bf && !bf.done) {
      if (bf.error) return '历史回填失败，数字还不完整（5 分钟后重试）';
      return '历史回填中（已取 ' + (bf.pages || 0) + ' 页），数字还不完整';
    }
    if (isNum(src.coverage_from) && isNum(hours) && nowSec() - hours * 3600 < src.coverage_from - 600) {
      return '本机只有 ' + fmtTime(src.coverage_from) + ' 之后提交的任务记录，数字可能偏小';
    }
    return null;
  }

  function partialNode(text) {
    return text ? el('span', { 'class': 'partial' }, stIcon('info', '提示'), text) : null;
  }

  /* Fill a note element with the partial-data hint, or hide it. */
  function setPartialNote(node, text) {
    node.hidden = !text;
    if (text) fill(node, partialNode(text));
    else clear(node);
  }

  function backfillText(bf) {
    if (!bf) return '—';
    if (bf.done) return '已完成（' + (bf.pages || 0) + ' 页，' + (bf.jobs || 0) + ' 个任务）';
    if (bf.error) return '回填失败：' + bf.error + '（5 分钟后重试）';
    return '进行中（已取 ' + (bf.pages || 0) + ' 页，' + (bf.jobs || 0) + ' 个任务）';
  }

  function renderHeader() {
    var snap = S.snap;
    var cfg = snap ? snap.config : null;
    $('ctx-ws').textContent = cfg ? (cfg.workspace || '未设置') : '—';
    $('ctx-user').textContent = cfg ? (cfg.user_name || '未设置') : '—';
    $('demo-badge').hidden = !(snap && snap.demo);
    if (snap && !!snap.demo !== S.demo) {
      S.demo = !!snap.demo;
      updateTitle();
    }

    var st = computeStatus();
    var btn = $('status');
    btn.setAttribute('data-state', st.state);
    $('status-text').textContent = st.text;
    btn.setAttribute('aria-label', '数据状态：' + st.text + '（点击查看各数据源）');

    var chip = $('alert-chip');
    var alerts = snap ? snap.alerts || [] : [];
    if (alerts.length) {
      var hasErr = alerts.some(function (a) { return a.level === 'error'; });
      chip.hidden = false;
      chip.className = 'alert-chip' + (hasErr ? ' is-error' : '');
      fill(chip, stIcon(hasErr ? 'error' : 'warn'), alerts.length + ' 条告警');
    } else {
      chip.hidden = true;
    }

    if (snap && !snap.setup_required) {
      var ws = snap.summary.ws;
      $('nav-jobs').textContent = isNum(snap.sources.jobs_active.updated_at) ? String((snap.jobs || []).length) : '';
      $('nav-users').textContent = ws.active_users ? String(ws.active_users) : '';
      var cci = snap.summary.cci;
      $('nav-cci').textContent = cci.apps ? cci.running + '/' + cci.apps : '';
      $('nav-storage').textContent = snap.afs && isNum(snap.afs.used_pct) ? Math.round(snap.afs.used_pct) + '%' : '';
      var mix = snap.node_mix && snap.node_mix.running;
      $('nav-nodes').textContent = snap.config.user_name && mix && mix.nodes ? String(mix.nodes) : '';
    } else {
      ['nav-jobs', 'nav-users', 'nav-cci', 'nav-storage', 'nav-nodes'].forEach(function (id) { $(id).textContent = ''; });
    }
    if (!$('status-pop').hidden) renderStatusPop();
    renderBanner();
    tick();
  }

  /* Relative times marked with data-ago inside ``host`` ("2 分钟前"), brought up to date in
   * place; left alone while text in ``host`` is selected, so the selection stays. */
  function refreshAgo(host) {
    if (!host || selectionInside(host)) return;
    var spans = host.querySelectorAll('[data-ago]');
    for (var i = 0; i < spans.length; i++) {
      var text = fmtAgo(Number(spans[i].getAttribute('data-ago'))) + (spans[i].getAttribute('data-ago-suffix') || '');
      if (spans[i].textContent !== text) spans[i].textContent = text;
    }
  }

  function tick() {
    if (S.tab === 'nodes') { updateSampleButton(); refreshAgo($('gpu-table')); }
    if (S.tab === 'storage') { updateAossButton(); refreshAgo($('aoss-section')); }
    var u = $('updated');
    var snap = S.snap;
    if (!snap || snap.setup_required) { u.textContent = ''; u.removeAttribute('title'); return; }
    var t = snap.sources.jobs_active.updated_at;
    u.textContent = isNum(t) ? '更新于 ' + fmtAgo(t) : '尚未取到数据';
    if (isNum(t)) u.title = '活跃任务最近一次成功获取：' + fmtTimeFull(t);
  }

  var EXPIRED = '会话已过期，请从应用菜单（菜单栏或托盘）或终端给出的链接重新打开。';

  function renderBanner() {
    var b = $('banner');
    if (S.authLost) {
      b.hidden = false;
      b.className = 'banner';
      fill(b, el('strong', null, EXPIRED), '后端可能已经重启，下面显示的是最后一次获取到的数据。');
      return;
    }
    if (S.connErr) {
      b.hidden = false;
      b.className = 'banner';
      var head = S.connErr.network ? '连接不上本机后端。' : S.connErr.message + '。';
      fill(b, el('strong', null, head), '下面显示的是最后一次获取到的数据，面板会自动重试。');
      return;
    }
    if (S.tokenStale) {
      b.hidden = false;
      b.className = 'banner is-warn';
      fill(b, el('strong', null, EXPIRED), '页面仍会自动更新，但暂时不能保存设置或手动刷新。');
      return;
    }
    b.hidden = true;
  }

  function renderStatusPop() {
    var pop = $('status-pop');
    var snap = S.snap;
    clear(pop);
    pop.appendChild(el('h4', null, '数据源'));
    if (!snap) { pop.appendChild(el('div', { 'class': 'muted' }, '还没有拿到快照。')); return; }
    if (snap.setup_required) {
      pop.appendChild(el('div', { 'class': 'muted' }, '还没有设置工作空间，采集器暂停中。'));
      return;
    }
    var ul = el('ul', { 'class': 'src-list' });
    Object.keys(SOURCES).forEach(function (k) {
      var s = snap.sources[k];
      if (!s) return;
      var level, state;
      if (s.enabled === false) { level = 'neutral'; state = '未启用'; }
      else if (s.ok === true && !s.stale) { level = 'good'; state = '正常'; }
      else if (s.ok === true && s.stale) { level = 'warn'; state = '过期'; }
      else if (s.ok === false) { level = 'error'; state = '失败'; }
      else { level = 'neutral'; state = '等待中'; }
      var meta = [];
      if (isNum(s.updated_at)) meta.push(fmtAgo(s.updated_at));
      if (isNum(s.latency_ms)) meta.push(s.latency_ms + ' ms');
      if (isNum(s.count)) meta.push(s.count + ' 条');
      var li = el('li', null,
        stIcon(level, state),
        el('span', null, el('strong', null, SOURCES[k]), ' ', el('span', { 'class': 'muted' }, state)),
        el('span', { 'class': 'muted small num' }, meta.join(' · ')));
      if (s.ok === false && s.error) {
        li.appendChild(el('div', { 'class': 'src-err' },
          (ERROR_KINDS[s.error_kind] || s.error_kind || '错误') + (s.fails ? '（连续 ' + s.fails + ' 轮）' : '') + '：' + s.error));
      }
      if (k === 'jobs_recent' && s.backfill && !s.backfill.done) {
        li.appendChild(el('div', { 'class': 'src-err' }, s.backfill.error
          ? '回填失败：' + s.backfill.error + '（5 分钟后重试）'
          : '正在回填历史任务：已取 ' + (s.backfill.pages || 0) + ' 页、' + (s.backfill.jobs || 0) + ' 个任务'));
      }
      ul.appendChild(li);
    });
    pop.appendChild(ul);
    var c = snap.collector || {};
    var notes = [];
    if (isNum(c.cycle_ms)) notes.push('上一轮采集耗时 ' + (c.cycle_ms / 1000).toFixed(1) + ' 秒');
    if (isNum(snap.config.poll_seconds)) notes.push('每 ' + snap.config.poll_seconds + ' 秒一轮');
    if (snap.demo) notes.push('演示模式，数据为模拟生成');
    if (notes.length) pop.appendChild(el('p', { 'class': 'note' }, notes.join('；') + '。'));
  }

  function toggleStatusPop(force) {
    var pop = $('status-pop');
    var open = force !== undefined ? force : pop.hidden;
    pop.hidden = !open;
    $('status').setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) renderStatusPop();
  }

  function doRefresh() {
    if (S.refreshing) return;
    var btn = $('btn-refresh');
    var before = S.snap && S.snap.collector ? S.snap.collector.last_cycle_at : null;
    var started = Date.now();
    S.refreshing = true;
    btn.disabled = true;
    btn.textContent = '刷新中…';
    function finish() {
      S.refreshing = false;
      btn.disabled = false;
      btn.textContent = '立即刷新';
      loadForTab(true);
      if (S.tab !== 'overview') loadSpark(true);
    }
    api('/api/refresh', { method: 'POST' }).then(function () {
      (function poll() {
        loadSnapshot(true).then(function () {
          var now = S.snap && S.snap.collector ? S.snap.collector.last_cycle_at : null;
          if ((now && now !== before) || Date.now() - started > 45000 || S.connErr) { finish(); return; }
          setTimeout(poll, 1000);
        });
      })();
    }, function (e) {
      toast('刷新失败：' + e.message, true);
      finish();
    });
  }

  // ========================================================= data table

  function DataTable(host, o) {
    this.host = host;
    this.o = o;
    this.sortKey = o.sortKey || null;
    this.sortDir = o.sortDir || 'desc';
    this.page = 0;
    this.pageSize = o.pageSize || 0;
    this.rows = [];
  }

  // True while a periodic snapshot refresh is re-rendering the current tab.
  var backgroundRender = false;

  function selectionInside(node) {
    var sel = window.getSelection ? window.getSelection() : null;
    if (!sel || sel.isCollapsed || !sel.rangeCount) return false;
    return node.contains(sel.anchorNode) || node.contains(sel.focusNode);
  }

  DataTable.prototype.update = function (rows) {
    this.rows = rows || [];
    // Rebuilding would drop text the user is selecting; the next refresh catches up.
    if (backgroundRender && selectionInside(this.host)) return;
    this.render();
  };

  DataTable.prototype.rowKey = function (r) {
    var k = this.o.rowKey ? this.o.rowKey(r) : (r.name || r.user);
    return k === null || k === undefined ? '' : String(k);
  };

  /* Remember which control inside ``host`` has keyboard focus, so a rebuild can restore it. */
  function tableFocus(host) {
    var a = document.activeElement;
    if (!a || a === document.body || !host.contains(a)) return null;
    if (a.matches('tr[data-key]')) {
      return { row: a.getAttribute('data-key'), index: Array.prototype.indexOf.call(a.parentNode.children, a) };
    }
    var th = a.closest('th[data-col]');
    if (th) return { col: th.getAttribute('data-col') };
    if (a.hasAttribute('data-pager')) return { pager: a.getAttribute('data-pager') };
    return null;
  }

  function restoreTableFocus(host, memo) {
    if (!memo) return;
    var target = null, i;
    if (memo.row !== undefined) {
      var rows = host.querySelectorAll('tbody tr[data-key]');
      for (i = 0; i < rows.length && !target; i++) if (rows[i].getAttribute('data-key') === memo.row) target = rows[i];
      if (!target && rows.length) target = rows[Math.min(memo.index, rows.length - 1)];
    } else if (memo.col) {
      var ths = host.querySelectorAll('th[data-col]');
      for (i = 0; i < ths.length && !target; i++) if (ths[i].getAttribute('data-col') === memo.col) target = ths[i].querySelector('button');
    } else if (memo.pager) {
      var btns = host.querySelectorAll('[data-pager]');
      for (i = 0; i < btns.length; i++) {
        if (btns[i].disabled) continue;
        if (!target || btns[i].getAttribute('data-pager') === memo.pager) target = btns[i];
      }
    }
    if (target) target.focus({ preventScroll: true });
  }

  /* A visible table row for ``key`` (used to return focus after the drawer closes). */
  function findRow(key) {
    var rows = document.querySelectorAll('tr[data-key][tabindex]');
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].getAttribute('data-key') === key && rows[i].offsetParent !== null) return rows[i];
    }
    return null;
  }

  DataTable.prototype.column = function (key) {
    for (var i = 0; i < this.o.columns.length; i++) if (this.o.columns[i].key === key) return this.o.columns[i];
    return null;
  };

  DataTable.prototype.sorted = function () {
    var rows = this.rows.slice();
    var col = this.sortKey ? this.column(this.sortKey) : null;
    if (!col) return rows;
    var get = col.sort || function (r) { return r[col.key]; };
    var dir = this.sortDir === 'asc' ? 1 : -1;
    rows.sort(function (a, b) {
      var x = get(a), y = get(b);
      var xn = x === null || x === undefined || x === '', yn = y === null || y === undefined || y === '';
      if (xn && yn) return 0;
      if (xn) return 1;
      if (yn) return -1;
      if (typeof x === 'string' || typeof y === 'string') return String(x).localeCompare(String(y), 'zh-CN') * dir;
      return (x - y) * dir;
    });
    return rows;
  };

  DataTable.prototype.render = function () {
    var self = this, o = this.o, host = this.host;
    var focus = tableFocus(host);
    // A rebuild keeps a wide table scrolled sideways where it was.
    var oldWrap = host.querySelector('.table-wrap');
    var scrollLeft = oldWrap ? oldWrap.scrollLeft : 0;
    clear(host);
    var rows = this.sorted();
    if (!rows.length) {
      Charts.empty(host, o.emptyTitle || '没有符合条件的记录', o.emptyText);
      return;
    }
    var pages = this.pageSize ? Math.ceil(rows.length / this.pageSize) : 1;
    if (this.page >= pages) this.page = pages - 1;
    if (this.page < 0) this.page = 0;
    var shown = this.pageSize ? rows.slice(this.page * this.pageSize, (this.page + 1) * this.pageSize) : rows;

    var table = el('table', { 'class': 'data' });
    var hr = el('tr');
    o.columns.forEach(function (c) {
      var th = el('th', { scope: 'col', 'class': c.num ? 'num' : null, title: c.title || null, 'data-col': c.key });
      if (c.sortable === false) {
        th.textContent = c.label;
      } else {
        var active = self.sortKey === c.key;
        if (active) th.setAttribute('aria-sort', self.sortDir === 'asc' ? 'ascending' : 'descending');
        th.appendChild(el('button', {
          type: 'button', 'class': 'th-btn',
          onclick: function () {
            if (self.sortKey === c.key) self.sortDir = self.sortDir === 'asc' ? 'desc' : 'asc';
            else { self.sortKey = c.key; self.sortDir = c.firstDir || (c.num ? 'desc' : 'asc'); }
            self.page = 0;
            self.render();
          }
        }, c.label, el('span', { 'class': 'sort-ind', 'aria-hidden': 'true' }, active ? (self.sortDir === 'asc' ? '▲' : '▼') : '')));
      }
      hr.appendChild(th);
    });
    table.appendChild(el('thead', null, hr));
    var tbody = el('tbody');
    shown.forEach(function (r) {
      var cls = [];
      if (o.onRow) cls.push('clickable');
      if (o.isMine && o.isMine(r)) cls.push('is-mine');
      var tr = el('tr', { 'class': cls.join(' ') || null, 'data-key': self.rowKey(r) });
      if (o.onRow) {
        tr.setAttribute('tabindex', '0');
        tr.addEventListener('click', function () { o.onRow(r); });
        tr.addEventListener('keydown', function (e) {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); o.onRow(r); }
        });
      }
      o.columns.forEach(function (c) {
        var v = c.render ? c.render(r) : r[c.key];
        tr.appendChild(el('td', { 'class': c.num ? 'num' : null }, v === null || v === undefined || v === '' ? '—' : v));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    var wrap = el('div', { 'class': 'table-wrap' }, table);
    host.appendChild(wrap);

    if (pages > 1 || o.showTotal) {
      var pager = el('div', { 'class': 'pager' }, el('span', null, '共 ' + rows.length + ' 条'));
      if (pages > 1) {
        pager.appendChild(el('button', {
          type: 'button', 'class': 'btn', 'data-pager': 'prev', disabled: this.page === 0 ? true : null,
          onclick: function () { self.page--; self.render(); }
        }, '上一页'));
        pager.appendChild(el('span', { 'class': 'num' }, '第 ' + (this.page + 1) + ' / ' + pages + ' 页'));
        pager.appendChild(el('button', {
          type: 'button', 'class': 'btn', 'data-pager': 'next', disabled: this.page >= pages - 1 ? true : null,
          onclick: function () { self.page++; self.render(); }
        }, '下一页'));
      }
      host.appendChild(pager);
    }
    // Only once the pager is back: setting it earlier lays the page out without the pager,
    // and a page scrolled to the bottom would jump up by the pager's height.
    if (scrollLeft) wrap.scrollLeft = scrollLeft;
    restoreTableFocus(host, focus);
  };

  function cellName(main, sub, mine) {
    return [
      el('span', { 'class': 'cell-main', title: main }, main, mine ? [' ', meTag()] : null),
      sub && sub !== main ? el('span', { 'class': 'cell-sub', title: sub }, sub) : null
    ];
  }

  function syncSelect(select, options, current) {
    // Rebuild a <select> only when its options change, keeping the current value.
    var sig = JSON.stringify(options);
    if (select.__sig !== sig) {
      clear(select);
      options.forEach(function (op) { select.appendChild(el('option', { value: op[0] }, op[1])); });
      select.__sig = sig;
    }
    var values = options.map(function (op) { return op[0]; });
    select.value = values.indexOf(current) >= 0 ? current : values[0];
    return select.value;
  }

  // ============================================================= overview

  function kpiTile(o) {
    var box = el('div', { 'class': 'kpi' + (o.partial ? ' is-partial' : ''), title: o.title || null });
    box.appendChild(el('div', { 'class': 'kpi-label' },
      o.key ? el('span', { 'class': 'kpi-key', style: { background: o.key }, 'aria-hidden': 'true' }) : null, o.label));
    box.appendChild(el('div', { 'class': 'kpi-value' }, o.value, o.unit ? el('span', { 'class': 'kpi-unit' }, o.unit) : null));
    (o.sub || []).forEach(function (s) { if (s) box.appendChild(el('div', { 'class': 'kpi-sub' }, s)); });
    if (o.spark && o.spark.length > 1) {
      var sp = el('div', { 'class': 'kpi-spark', title: '近 6 小时' });
      box.appendChild(sp);
      Charts.spark(sp, o.spark, { color: o.key || 'var(--s1)' });
    }
    if (o.ring) {
      var rg = el('div', { 'class': 'kpi-ring' });
      box.appendChild(rg);
      Charts.ring(rg, o.ring);
    }
    return box;
  }

  function joinSep(parts) {
    var out = [];
    parts.filter(function (p) { return p !== null && p !== undefined && p !== ''; }).forEach(function (p, i) {
      if (i) out.push(el('span', { 'class': 'sep', 'aria-hidden': 'true' }, '·'));
      out.push(p);
    });
    return out;
  }

  function sparkValues(path) {
    if (!S.spark || !S.spark.points || S.spark.points.length < 2) return null;
    var pts = S.spark.points;
    var n = 24;
    var t1 = nowSec(), t0 = t1 - 6 * 3600;
    var buckets = [];
    for (var i = 0; i < n; i++) buckets.push([]);
    pts.forEach(function (p) {
      var k = Math.floor((p.t - t0) / (t1 - t0) * n);
      if (k >= 0 && k < n) {
        var v = path(p);
        if (isNum(v)) buckets[k].push(v);
      }
    });
    return buckets.map(function (b) { return b.length ? b.reduce(function (a, x) { return a + x; }, 0) / b.length : null; });
  }

  function renderAlerts(host, alerts) {
    clear(host);
    alerts = (alerts || []).slice();
    // Errors first; keep the strip short when many jobs trip the same warning.
    alerts.sort(function (a, b) { return (a.level === 'error' ? 0 : 1) - (b.level === 'error' ? 0 : 1); });
    var LIMIT = 3;
    var hidden = S.ui.alertsExpanded ? 0 : Math.max(0, alerts.length - LIMIT);
    alerts.slice(0, alerts.length - hidden).forEach(function (a) {
      var action = null;
      if (a.kind === 'gpu_idle') {
        action = el('button', {
          type: 'button', 'class': 'btn-link',
          onclick: function () { setGpuFilters({ state: 'idle' }); goNodeTable(); }
        }, '查看节点');
      } else if (a.job) {
        action = el('button', { type: 'button', 'class': 'btn-link', onclick: function () { openJob(a.job); } }, '查看任务');
      } else if (a.kind === 'source_error') {
        action = el('button', { type: 'button', 'class': 'btn-link', onclick: function () { toggleStatusPop(true); } }, '查看数据源');
      } else if (a.kind === 'afs_high') {
        action = el('button', { type: 'button', 'class': 'btn-link', onclick: function () { goTab('storage'); } }, '查看存储');
      } else if (a.kind === 'reserved_idle') {
        action = el('button', {
          type: 'button', 'class': 'btn-link',
          onclick: function () { setJobFilters({ mine: true }); goTab('jobs'); }
        }, '查看我的任务');
      }
      host.appendChild(el('div', { 'class': 'alert lv-' + (a.level === 'error' ? 'error' : 'warn'), role: 'alert' },
        stIcon(a.level === 'error' ? 'error' : 'warn', LEVELS[a.level] || ''),
        el('div', null, el('div', { 'class': 'alert-title' }, a.title), a.body ? el('div', { 'class': 'alert-body' }, a.body) : null),
        action));
    });
    if (alerts.length > LIMIT) {
      host.appendChild(el('div', null, el('button', {
        type: 'button', 'class': 'btn-link',
        onclick: function () { S.ui.alertsExpanded = !S.ui.alertsExpanded; renderAlerts(host, S.snap ? S.snap.alerts : []); }
      }, S.ui.alertsExpanded ? '收起' : '还有 ' + hidden + ' 条告警，展开')));
    }
  }

  function setupCallout(host) {
    clear(host);
    var box = el('div', { 'class': 'card' });
    Charts.empty(box, '还没有设置工作空间', '填写工作空间名称和你的账号名后，面板就会开始采集数据。');
    box.appendChild(el('div', { style: { 'text-align': 'center', 'margin-bottom': '10px' } },
      el('button', { type: 'button', 'class': 'btn btn-primary', onclick: function () { openWizard(true); } }, '打开设置向导')));
    host.appendChild(box);
  }

  function renderOverview() {
    var snap = S.snap;
    var alertsHost = $('ov-alerts');
    var me = snap.config.user_name;
    if (snap.setup_required) {
      clear($('ov-scope'));
      setupCallout(alertsHost);
      ['kpi-mine', 'mine-cluster-bars', 'mine-trend-chart', 'mine-trend-table', 'ov-nodes', 'ov-gpu'].forEach(function (id) { clear($(id)); });
      $('mine-trend-note').textContent = '';
      return;
    }
    var wsLink = el('a', { href: '#workspace' }, '全空间');
    fill($('ov-scope'), me
      ? ['只显示账号 ', el('span', { 'class': 'mono' }, me), ' 自己的使用情况；整个工作空间的数字在“', wsLink, '”页。']
      : ['还没有设置账号名，这一页没有可显示的内容；整个工作空间的数字在“', wsLink, '”页。']);
    renderAlerts(alertsHost, snap.alerts);
    if (snap.sources.jobs_active.ok === null) {
      alertsHost.appendChild(el('div', { 'class': 'alert' }, stIcon('info'),
        el('div', null, el('div', { 'class': 'alert-title' }, '正在进行首次采集'),
          el('div', { 'class': 'alert-body' }, '第一次通常需要十几秒；历史任务会在后台继续回填。'))));
    }
    renderMineKpis();
    if (!me) {
      meHint($('mine-cluster-bars'), '你在各集群的卡数');
      meHint($('mine-trend-chart'), '你自己的运行与排队趋势');
      meHint($('ov-nodes'), '你的节点构成');
      meHint($('ov-gpu'), '你的显卡利用率');
      $('mine-trend-note').textContent = '';
      clear($('mine-trend-table'));
      return;
    }
    renderMineClusterBars();
    renderMineTrend();
    renderOvNodes();
    renderOvGpu();
  }

  /* Whether a source has delivered data at least once. */
  function fetched(name) {
    var s = S.snap && S.snap.sources ? S.snap.sources[name] : null;
    return !!s && isNum(s.updated_at);
  }

  function waitingText(name) {
    var s = S.snap.sources[name] || {};
    return s.ok === false ? '还没取到数据（获取失败）' : '等待首次采集';
  }

  function cciSummaryText(cci) {
    if (fetched('cci')) {
      return joinSep(['CCI 运行中 ' + fmtInt(cci.running) + ' / ' + fmtInt(cci.apps) + ' 个应用',
        cci.running_gpus ? '占 ' + fmtGpu(cci.running_gpus) : null]);
    }
    return (S.snap.sources.cci || {}).ok === false ? 'CCI 获取失败' : 'CCI 还没取到';
  }

  function renderWsKpis() {
    var snap = S.snap;
    var ws = snap.summary.ws, cci = snap.summary.cci;
    var have = fetched('jobs_active');
    var wait = have ? null : waitingText('jobs_active');
    function v(x) { return have ? fmtInt(x) : '—'; }
    fill($('kpi-ws'),
      kpiTile({
        label: '运行中', key: 'var(--c-run)', value: v(ws.running_gpus), unit: '卡',
        sub: [have ? joinSep([fmtJob(ws.running_jobs) + '任务', '闲时 ' + fmtGpu(ws.spot_running_gpus), '标准 ' + fmtGpu(ws.reserved_running_gpus)]) : wait],
        spark: sparkValues(function (p) { return p.ws && p.ws.rg; })
      }),
      kpiTile({
        label: '排队中', key: 'var(--c-queue)', value: v(ws.queued_gpus), unit: '卡',
        sub: [have ? joinSep([fmtJob(ws.queued_jobs) + '任务', '闲时 ' + fmtGpu(ws.spot_queued_gpus), '标准 ' + fmtGpu(ws.reserved_queued_gpus)]) : wait],
        spark: sparkValues(function (p) { return p.ws && p.ws.qg; })
      }),
      kpiTile({
        label: '启动中 / 恢复中', value: v(ws.starting_jobs) + ' / ' + v(ws.recovering_jobs), unit: '个',
        sub: [!have ? wait : ws.starting_gpus ? '启动中占 ' + fmtGpu(ws.starting_gpus) : '没有任务在启动']
      }),
      kpiTile({
        label: '活跃成员', value: v(ws.active_users), unit: '人',
        sub: [cciSummaryText(cci)]
      })
    );
  }

  /* Shown in place of my own figures while no account name is set. */
  function meHint(host, what) {
    fill(host, el('div', { 'class': 'kpi kpi-hint' },
      el('div', null, '在设置里填写你的账号名后，这里会显示' + (what || '你自己的使用情况') + '。 ',
        el('button', { type: 'button', 'class': 'btn-link', onclick: function () { goTab('settings'); } }, '去设置'))));
  }

  function renderMineKpis() {
    var snap = S.snap;
    var mine = snap.summary.mine;
    var have = fetched('jobs_active');
    var wait = have ? null : waitingText('jobs_active');
    function v(x) { return have ? fmtInt(x) : '—'; }
    var host = $('kpi-mine');
    if (!snap.config.user_name) {
      meHint(host, '你自己的运行、排队和标准卡占用；全空间的数字在“全空间”页');
      return;
    }
    mine = mine || {};
    var quota = mine.reserved_quota_gpus || snap.config.reserved_quota_gpus || 0;
    var used = mine.reserved_running_gpus || 0;
    var idle = (snap.alerts || []).filter(function (a) { return a.kind === 'reserved_idle'; })[0];
    var idleMin = idle && /(\d+)\s*分钟/.exec(idle.body || '');
    var resSub;
    if (quota <= 0) resSub = el('span', { 'class': 'muted' }, '未设置标准卡配额');
    else if (!have) resSub = wait;
    else if (used < quota) {
      resSub = el('span', { 'class': 'st' }, stIcon('warn', '警告'),
        '有 ' + (quota - used) + ' 张标准卡空着' + (idleMin ? '，已 ' + idleMin[1] + ' 分钟' : ''));
    } else resSub = el('span', { 'class': 'st' }, stIcon('good', '正常'), '标准卡已用满');
    var partial = have ? partialText(24) : null;
    fill(host,
      kpiTile({
        label: '我在运行', key: 'var(--c-run)', value: v(mine.running_gpus), unit: '卡',
        sub: [have ? joinSep([fmtJob(mine.running_jobs) + '任务', '闲时 ' + fmtGpu(mine.spot_running_gpus), '标准 ' + fmtGpu(mine.reserved_running_gpus)]) : wait],
        spark: sparkValues(function (p) { return p.mine && p.mine.rg; })
      }),
      kpiTile({
        label: '我在排队', key: 'var(--c-queue)', value: v(mine.queued_gpus), unit: '卡',
        sub: [have ? joinSep([fmtJob(mine.queued_jobs) + '任务', mine.starting_jobs ? '启动中 ' + fmtJob(mine.starting_jobs) : null]) : wait],
        spark: sparkValues(function (p) { return p.mine && p.mine.qg; })
      }),
      kpiTile({
        label: '标准卡占用', value: v(used) + ' / ' + fmtInt(quota), unit: '卡',
        sub: [resSub],
        ring: quota > 0 && have ? {
          value: used, max: quota, size: 46, stroke: 6, color: used >= quota ? 'var(--c-run)' : 'var(--warning)',
          ariaLabel: '标准卡占用 ' + used + ' / ' + quota
        } : null
      }),
      kpiTile({
        label: '近 24 小时', value: have ? fmtNum(mine.gpu_hours_24h, 1) : '—', unit: 'GPU 时',
        partial: !!partial,
        sub: [
          have ? joinSep(['完成 ' + fmtInt(mine.finished_24h), '失败 ' + fmtInt(mine.failed_24h) +
            (mine.maybe_preempted_24h ? '（其中可能被回收 ' + fmtInt(mine.maybe_preempted_24h) + '）' : '')]) : wait,
          partialNode(partial)
        ],
        title: '可能被回收：闲时任务开跑后变为失败，可能是资源被回收，也可能是程序本身出错'
      })
    );
  }

  var QUOTA_SERIES = [
    { label: '运行 · 闲时', color: 'var(--c-run)' },
    { label: '运行 · 标准', color: 'var(--c-run-res)' },
    { label: '排队 · 闲时', color: 'var(--c-queue)' },
    { label: '排队 · 标准', color: 'var(--c-queue-res)' }
  ];

  function renderClusterBars() {
    var rows = (S.snap.clusters || []).map(function (c) {
      var sp = c.by_quota.SPOT, rs = c.by_quota.RESERVED;
      return {
        key: c.name,
        label: clusterLabel(c.name, c.display_name),
        sub: c.kind === 'debug' ? '调试集群' : '计算集群',
        values: [sp.running_gpus, rs.running_gpus, sp.queued_gpus, rs.queued_gpus],
        tip: [
          { label: '运行中任务', value: fmtJob(c.running_jobs) },
          { label: '排队中任务', value: fmtJob(c.queued_jobs) }
        ]
      };
    });
    Charts.hbars($('cluster-bars'), {
      series: QUOTA_SERIES, rows: rows,
      fmt: function (v) { return fmtGpu(v); },
      totalFmt: function (t) { return fmtGpu(t); },
      ariaLabel: '各集群运行与排队卡数，按闲时和标准资源拆分',
      emptyTitle: '还没有集群数据',
      onClick: function (r) { setJobFilters({ cluster: r.key }); goTab('jobs'); }
    });
  }

  var _clusterTable = null;
  function clusterTable() {
    if (_clusterTable) return _clusterTable;
    function q(c, k) { return c.by_quota && c.by_quota[k] ? c.by_quota[k] : {}; }
    _clusterTable = new DataTable($('cluster-table'), {
      emptyTitle: '还没有集群数据',
      onRow: function (c) { setJobFilters({ cluster: c.name }); goTab('jobs'); },
      columns: [
        {
          key: 'name', label: '集群',
          render: function (c) {
            return [
              el('span', { 'class': 'cell-main cl-name' }, clusterLabel(c.name, c.display_name), ' ',
                el('span', { 'class': 'tag' }, c.kind === 'debug' ? '调试' : '计算')),
              c.display_name && c.display_name !== c.name ? el('span', { 'class': 'cell-sub' }, c.name) : null
            ];
          }
        },
        { key: 'running_gpus', label: '运行', num: true, render: function (c) { return fmtGpu(c.running_gpus) + ' / ' + fmtJob(c.running_jobs); } },
        { key: 'queued_gpus', label: '排队', num: true, render: function (c) { return fmtGpu(c.queued_gpus) + ' / ' + fmtJob(c.queued_jobs); } },
        {
          key: 'spot', label: '闲时 运行/排', num: true, title: '闲时（SPOT）资源的运行卡数 / 排队卡数',
          sort: function (c) { return q(c, 'SPOT').running_gpus; },
          render: function (c) { return fmtInt(q(c, 'SPOT').running_gpus) + ' / ' + fmtInt(q(c, 'SPOT').queued_gpus) + ' 卡'; }
        },
        {
          key: 'res', label: '标准 运行/排', num: true, title: '标准（RESERVED）资源的运行卡数 / 排队卡数',
          sort: function (c) { return q(c, 'RESERVED').running_gpus; },
          render: function (c) { return fmtInt(q(c, 'RESERVED').running_gpus) + ' / ' + fmtInt(q(c, 'RESERVED').queued_gpus) + ' 卡'; }
        },
        { key: 'oldest_queue_min', label: '最久排队', num: true, render: function (c) { return fmtMin(c.oldest_queue_min); } },
        {
          key: 'wait', label: '6h 排队 P50/P90', num: true, title: '近 6 小时开跑任务的排队时间中位数 / 90 分位',
          sort: function (c) { return c.wait_recent ? c.wait_recent.p50 : null; },
          render: function (c) {
            var w = c.wait_recent || {};
            if (!w.n) return el('span', { 'class': 'muted' }, '无样本');
            return [fmtMin(w.p50) + ' / ' + fmtMin(w.p90), el('span', { 'class': 'cell-sub' }, w.n + ' 个样本')];
          }
        },
        {
          key: 'eta_1gpu_spot_min', label: '1 卡闲时预计', num: true,
          render: function (c) {
            if (!isNum(c.eta_1gpu_spot_min)) return el('span', { 'class': 'muted' }, '样本不足');
            return ['约 ' + fmtMin(c.eta_1gpu_spot_min), isNum(c.eta_samples) ? el('span', { 'class': 'cell-sub' }, c.eta_samples + ' 个样本') : null];
          }
        },
        { key: 'started_1h', label: '1h 开跑/结束', num: true, title: '近 1 小时开跑的任务数 / 结束的任务数', render: function (c) { return fmtInt(c.started_1h) + ' / ' + fmtInt(c.finished_1h); } },
        {
          key: 'failed_spot_1h', label: '1h 闲时失败', num: true,
          title: '近 1 小时失败的闲时任务；下方小字是开跑后 15 分钟内就失败的个数（可能是被回收，也可能是程序出错）',
          render: function (c) {
            return [fmtInt(c.failed_spot_1h), c.short_spot_fail_1h ? el('span', { 'class': 'cell-sub' }, '其中 ' + c.short_spot_fail_1h + ' 个开跑 15 分钟内') : null];
          }
        },
        {
          key: 'cci_running', label: 'CCI 运行', num: true,
          render: function (c) { return fetched('cci') ? fmtInt(c.cci_running) : '—'; }
        }
      ]
    });
    return _clusterTable;
  }

  function renderMineClusterBars() {
    var by = {}, order = [];
    (S.snap.jobs || []).forEach(function (j) {
      if (!j.mine || (j.phase !== 'running' && j.phase !== 'queued')) return;
      var k = j.cluster || '?';
      if (!by[k]) { by[k] = { display: j.cluster_display, v: [0, 0, 0, 0], rj: 0, qj: 0 }; order.push(k); }
      var r = by[k], g = j.gpus || 0, res = j.quota === 'RESERVED';
      if (j.phase === 'running') { r.v[res ? 1 : 0] += g; r.rj++; } else { r.v[res ? 3 : 2] += g; r.qj++; }
    });
    var known = clusterOrder();
    order.sort(function (a, b) {
      var ia = known.indexOf(a), ib = known.indexOf(b);
      return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib) || (a < b ? -1 : a > b ? 1 : 0);
    });
    Charts.hbars($('mine-cluster-bars'), {
      series: QUOTA_SERIES,
      rows: order.map(function (k) {
        var r = by[k];
        return {
          key: k, label: clusterLabel(k, r.display), sub: clusterKind(k) === 'debug' ? '调试集群' : '计算集群',
          values: r.v,
          tip: [{ label: '我在运行的任务', value: fmtJob(r.rj) }, { label: '我在排队的任务', value: fmtJob(r.qj) }]
        };
      }),
      fmt: function (v) { return fmtGpu(v); },
      totalFmt: function (t) { return fmtGpu(t); },
      ariaLabel: '我在各集群运行与排队的卡数，按闲时和标准资源拆分',
      emptyTitle: fetched('jobs_active') ? '你现在没有运行或排队的任务' : waitingText('jobs_active'),
      onClick: function (r) { setJobFilters({ mine: true, cluster: r.key }); goTab('jobs'); }
    });
  }

  function renderTrendScope() {
    var snap = S.snap;
    var opts = [['ws', '全空间']];
    (snap.clusters || []).forEach(function (c) { opts.push(['c:' + c.name, '集群 ' + clusterLabel(c.name, c.display_name)]); });
    // Ask for the saved scope each time: a cluster that is missing now may come back.
    S.ui.trendScope = syncSelect($('trend-scope'), opts, S.ui.trendScopeWanted);
  }

  /* The workspace page's trend: the whole workspace or one cluster. */
  function renderTrend() {
    var scope = S.ui.trendScope;
    var sel = $('trend-scope');
    drawTrend({
      host: $('trend-chart'), note: $('trend-note'), table: $('trend-table'),
      hours: +S.ui.trendRange || 24, metric: S.ui.trendMetric,
      scopeName: sel.selectedOptions && sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : '',
      pick: function (p) {
        if (scope === 'ws') return p.ws || {};
        return (p.c && p.c[scope.slice(2)]) || {};
      },
      extra: function (p, g, val) {
        if (scope.indexOf('c:') !== 0 || !g) return [];
        return [
          { label: '闲时运行', value: fmtGpu(val(p.spot_rg)) },
          { label: '标准运行', value: fmtGpu(val(p.res_rg)) },
          { label: '闲时排队', value: fmtGpu(val(p.spot_qg)) },
          { label: '标准排队', value: fmtGpu(val(p.res_qg)) }
        ];
      }
    });
  }

  /* The overview's trend: my own jobs only. */
  function renderMineTrend() {
    drawTrend({
      host: $('mine-trend-chart'), note: $('mine-trend-note'), table: $('mine-trend-table'),
      hours: +S.ui.mineRange || 24, metric: S.ui.mineMetric, scopeName: '我的',
      pick: function (p) { return p.mine || {}; },
      extra: function (p, g, val) { return g ? [{ label: '标准运行', value: fmtGpu(val(p.res_g)) }] : []; }
    });
  }

  function drawTrend(o) {
    var host = o.host;
    var entry = histEntry(o.hours);
    var hist = entry.data;
    host.classList.toggle('is-refreshing', !!entry.loading && !!hist);
    if (!hist) {
      fill(host, el('div', { 'class': 'loading' }, entry.error ? '历史数据获取失败：' + entry.error : '正在加载历史数据…'));
      o.note.textContent = '';
      clear(o.table);
      return;
    }
    var g = o.metric === 'g';
    var hours = hist.hours;
    var pts = hist.points || [];
    function val(x) { return isNum(x) ? x : 0; }
    var times = pts.map(function (p) { return p.t; });
    var rk = g ? 'rg' : 'rj', qk = g ? 'qg' : 'qj';
    var unit = g ? ' 卡' : ' 个';
    var fmtV = function (v) { return fmtNum(v, v % 1 ? 1 : 0) + unit; };
    var t1 = nowSec(), t0 = t1 - hours * 3600;
    Charts.line(host, {
      times: times,
      domain: [t0, t1],
      height: 230,
      integer: true,
      series: [
        { label: '运行中', color: 'var(--c-run)', area: true, values: pts.map(function (p) { return val(o.pick(p)[rk]); }) },
        { label: '排队中', color: 'var(--c-queue)', area: true, values: pts.map(function (p) { return val(o.pick(p)[qk]); }) }
      ],
      yFmt: fmtV,
      yAxisFmt: function (v) { return fmtNum(v); },
      emptyTitle: '这个时间范围内还没有历史数据',
      emptyText: '面板运行一段时间后这里会出现曲线。',
      ariaLabel: o.scopeName + (g ? '运行与排队卡数' : '运行与排队任务数') + '趋势',
      extra: function (i) {
        var p = o.pick(pts[i]);
        var out = o.extra(p, g, val);
        if (g) {
          out.push({ label: '运行任务', value: fmtJob(val(p.rj)) });
          out.push({ label: '排队任务', value: fmtJob(val(p.qj)) });
        } else {
          out.push({ label: '运行卡数', value: fmtGpu(val(p.rg)) });
          out.push({ label: '排队卡数', value: fmtGpu(val(p.qg)) });
        }
        return out;
      }
    });
    var note = '';
    if (times.length && times[0] > t0 + Math.max(600, hours * 3600 * 0.05)) {
      note = '本机从 ' + fmtTime(times[0]) + ' 开始记录历史，之前没有数据。';
    }
    if (hours > 24 && times.length) note += (note ? ' ' : '') + '较长的时间范围按时间段取平均值。';
    o.note.textContent = note;
    // table view (newest first, at most 60 rows)
    var step = Math.max(1, Math.ceil(pts.length / 60));
    var rows = [];
    for (var i = pts.length - 1; i >= 0; i -= step) {
      var p = o.pick(pts[i]);
      rows.push([fmtTime(pts[i].t), fmtV(val(p[rk])), fmtV(val(p[qk]))]);
    }
    fill(o.table, Charts.dataTable([{ label: '时间' }, { label: '运行中', num: true }, { label: '排队中', num: true }], rows));
  }

  // ============================================================ workspace

  function renderWorkspace() {
    var snap = S.snap;
    if (snap.setup_required) {
      setupCallout($('kpi-ws'));
      clear($('cluster-bars'));
      clear($('trend-chart'));
      clear($('trend-table'));
      $('trend-note').textContent = '';
      clusterTable().update([]);
      setPartialNote($('cluster-partial'), null);
      return;
    }
    renderWsKpis();
    renderClusterBars();
    clusterTable().update(snap.clusters || []);
    setPartialNote($('cluster-partial'), partialText(6));
    renderTrendScope();
    renderTrend();
  }

  // ================================================================ nodes

  var GPU_ERRORS = {
    timeout: '超时', auth: '认证失败', login: '登录容器失败', no_nvidia_smi: '容器里没有 nvidia-smi',
    smi_error: 'nvidia-smi 出错', parse: '输出无法解析', not_found: '任务或节点已不存在', rate_limited: '请求过于频繁',
    not_installed: '找不到 sco', unsupported: '本平台不支持', workers: '取 worker 列表失败', server: '其他错误'
  };

  function fmtPct(v, digits) { return isNum(v) ? fmtNum(v, digits === undefined ? (v < 10 && v % 1 ? 1 : 0) : digits) + '%' : '—'; }

  function workerLabel(w) {
    w = w || '';
    var i = w.lastIndexOf('-worker-');
    return i >= 0 ? w.slice(i + 1) : w;
  }

  /* The sampler's status: whichever of /api/gpu's answer and the snapshot's copy is newer
   * (both come from the same function on the server; the snapshot is newer right after the
   * settings, the account or a round changed). */
  function gpuStatus() {
    var fromSnap = S.snap ? S.snap.gpu || null : null;
    if (S.gpu && S.gpu.status && (!fromSnap || S.gpuAt / 1000 >= (S.snap.generated_at || 0))) return S.gpu.status;
    return fromSnap || (S.gpu && S.gpu.status) || null;
  }

  function gpuErrorText(errors) {
    return Object.keys(errors || {}).sort(function (a, b) { return errors[b] - errors[a]; }).map(function (k) {
      return (GPU_ERRORS[k] || k) + ' ' + errors[k];
    }).join(' · ');
  }

  function mixRow(mix, gpus) {
    var rows = (mix && mix.by_gpus) || [];
    for (var i = 0; i < rows.length; i++) if (rows[i].gpus === gpus) return rows[i];
    return { gpus: gpus, nodes: 0, gpu_total: 0, jobs: 0, models: [] };
  }

  function modelText(models) {
    return (models || []).map(function (m) { return m.name; }).filter(Boolean).slice(0, 2).join('、');
  }

  /* Tiles for 1-, 2-, 4- and 8-GPU workers, plus one for any other size. */
  function mixTiles(mix, compact) {
    var box = el('div', { 'class': 'mix-grid' + (compact ? ' is-compact' : '') });
    [1, 2, 4, 8].forEach(function (g) {
      var r = mixRow(mix, g);
      box.appendChild(el('div', { 'class': 'mix-tile' + (r.nodes ? '' : ' is-zero') },
        el('div', { 'class': 'kpi-label' }, g + ' 卡节点'),
        el('div', { 'class': 'mix-value' }, fmtInt(r.nodes), el('span', { 'class': 'kpi-unit' }, '个')),
        el('div', { 'class': 'kpi-sub' }, r.nodes ? joinSep([fmtGpu(r.gpu_total), fmtJob(r.jobs) + '任务']) : '没有'),
        !compact && r.nodes && modelText(r.models) ? el('div', { 'class': 'kpi-sub' }, modelText(r.models)) : null));
    });
    var other = ((mix && mix.by_gpus) || []).filter(function (r) { return !r.standard && r.nodes; });
    if (other.length) {
      box.appendChild(el('div', { 'class': 'mix-tile' },
        el('div', { 'class': 'kpi-label' }, '其它卡数'),
        el('div', { 'class': 'mix-value' }, fmtInt(other.reduce(function (a, r) { return a + r.nodes; }, 0)),
          el('span', { 'class': 'kpi-unit' }, '个')),
        el('div', { 'class': 'kpi-sub' }, other.map(function (r) {
          return (r.gpus ? r.gpus + ' 卡' : '0 卡（CPU 或 MIG）') + ' ×' + r.nodes;
        }).join('，'))));
    }
    return box;
  }

  function modelsLine(run) {
    var models = (run && run.models) || [];
    if (!models.length) return null;
    return el('p', { 'class': 'note' }, '显卡：', joinSep(models.map(function (m) {
      return m.name + '（' + fmtGpu(m.gpus) + (m.source === 'spec' ? '，按规格描述' : '') + '）';
    })));
  }

  function renderOvNodes() {
    var host = $('ov-nodes');
    var mix = S.snap.node_mix || {};
    if (!fetched('jobs_active')) { fill(host, el('div', { 'class': 'loading' }, waitingText('jobs_active'))); return; }
    var run = mix.running || {}, q = mix.queued || {};
    fill(host,
      el('div', { 'class': 'mix-total' }, '在跑 ', el('b', null, fmtInt(run.nodes || 0) + ' 个节点'), '，共 ',
        el('b', null, fmtGpu(run.gpus || 0)),
        q.nodes ? '；排队中 ' + fmtInt(q.nodes) + ' 个节点、' + fmtGpu(q.gpus) : ''),
      mixTiles(run, true),
      modelsLine(run));
  }

  function meterRow(label, pct) {
    return el('div', { 'class': 'meter-row' },
      el('span', { 'class': 'meter-label' }, label),
      Charts.meter({ value: isNum(pct) ? pct : 0, max: 100, ariaLabel: label, valueText: fmtPct(pct), level: '' }),
      el('b', { 'class': 'num' }, fmtPct(pct)));
  }

  /* Why there are no GPU figures; null when sampling is on and has data. */
  function gpuBlocker(g) {
    if (!g) return null;
    if (g.reason === 'unsupported') return { text: g.reason_text || '本平台暂不支持显卡采样', settings: false };
    if (g.reason === 'disabled') return { text: '显卡采样已在设置里关闭。', settings: true };
    return null;
  }

  var NO_NODES_TEXT = '你现在没有在跑的节点，不需要采样';

  /* True once the active jobs have been read and none of my jobs has a running node. */
  function noRunningNodes() {
    return fetched('jobs_active') && !(((S.snap && S.snap.node_mix) || {}).running || {}).nodes;
  }

  /* Title and detail line for "no GPU figures yet" (sampling is on). */
  function gpuEmptyText(g) {
    var r = g.round;
    var why = r && r.errors && Object.keys(r.errors).length ? '失败原因：' + gpuErrorText(r.errors) : null;
    if (noRunningNodes()) return [NO_NODES_TEXT, '有在跑的任务时，每 ' + fmtSec(g.interval_seconds || 300) + '采一轮。'];
    if (g.running || g.elsewhere) return ['正在采样…', why];
    if (r) {
      return ['上一轮 ' + fmtClock(r.started_at) + ' 没有采到数据',
        why || (isNum(g.next_round_at) ? '下一轮约 ' + fmtClock(g.next_round_at) + '。' : null)];
    }
    return ['还没有采样数据', '第一轮在任务数据取到后开始，之后每 ' + fmtSec(g.interval_seconds || 300) + '一轮。'];
  }

  function renderOvGpu() {
    var host = $('ov-gpu');
    var g = S.snap.gpu || {};
    var block = gpuBlocker(g);
    clear(host);
    if (block) {
      Charts.empty(host, block.text, '节点构成不需要 exec，照常显示。');
      if (block.settings) {
        host.appendChild(el('div', { style: { 'text-align': 'center' } },
          el('button', { type: 'button', 'class': 'btn', onclick: function () { goTab('settings'); } }, '去设置')));
      }
      return;
    }
    var sm = g.summary || {};
    if (!sm.gpus) {
      var empty = gpuEmptyText(g);
      Charts.empty(host, empty[0], empty[1]);
      return;
    }
    host.appendChild(el('div', { 'class': 'gpu-sum' },
      meterRow('平均 GPU 利用率', sm.avg_util),
      meterRow('平均显存占用', sm.avg_mem_pct)));
    host.appendChild(el('p', { 'class': 'note' }, joinSep([
      '采样 ' + sm.gpus + ' 张卡 / ' + sm.nodes + ' 个节点',
      '低利用率 ' + sm.low_gpus + ' 张',
      sm.idle_gpus ? el('span', { 'class': 'st' }, stIcon('warn', '警告'), '可能空闲 ' + sm.idle_gpus + ' 张') : null,
      '更新于 ' + fmtAgo(sm.newest_at)
    ])));
  }

  function renderNodes() {
    var snap = S.snap;
    var me = snap.config.user_name;
    var scope = $('nodes-scope');
    if (snap.setup_required) {
      clear(scope);
      setupCallout($('gpu-status'));
      ['mix-running', 'mix-breakdown', 'mix-queued', 'gpu-kpis', 'gpu-trend', 'gpu-trend-table'].forEach(function (id) { clear($(id)); });
      $('gpu-count').textContent = '';
      clearGpuTable('完成设置后显示你的节点');
      return;
    }
    fill(scope, me
      ? ['只看账号 ', el('span', { 'class': 'mono' }, me), ' 自己的在跑节点。显卡数据来自对这些节点执行的只读 exec：在容器里运行一条固定的 nvidia-smi 查询，不改动任何东西。']
      : '还没有设置账号名，不知道哪些节点是你的。');
    if (!me) {
      meHint($('gpu-status'), '你的在跑节点和每张卡的利用率');
      ['mix-running', 'mix-breakdown', 'mix-queued', 'gpu-kpis', 'gpu-trend', 'gpu-trend-table'].forEach(function (id) { clear($(id)); });
      $('gpu-count').textContent = '';
      clearGpuTable('填写账号名后显示你的节点');
      return;
    }
    renderGpuStatus();
    renderMix();
    renderGpuKpis();
    renderGpuTrend();
    renderGpuTable();
    keepScroll(null);
  }

  function sampleWait() {
    var g = gpuStatus();
    var ready = g && isNum(g.manual_ready_at) ? g.manual_ready_at : null;
    if (isNum(S.gpuReadyLocal) && (!ready || S.gpuReadyLocal > ready)) ready = S.gpuReadyLocal;
    return ready ? Math.max(0, Math.ceil(ready - nowSec())) : 0;
  }

  /* The button is never `disabled`: that would drop keyboard focus to the page when it is
   * pressed. It is marked aria-disabled instead and sampleNow ignores presses meanwhile. */
  function sampleBlocked() {
    var g = gpuStatus() || {};
    return S.gpuSampling || !!g.running || !!g.elsewhere || sampleWait() > 0;
  }

  function updateSampleButton() {
    var btn = $('btn-gpu-sample');
    if (!btn) return;
    var g = gpuStatus() || {};
    var wait = sampleWait();
    var busy = S.gpuSampling || !!g.running || !!g.elsewhere;
    btn.setAttribute('aria-disabled', busy || wait > 0 ? 'true' : 'false');
    btn.textContent = busy ? '采样中…' : wait > 0 ? '立即采样（' + wait + ' 秒后可用）' : '立即采样';
  }

  function renderGpuStatus() {
    var host = $('gpu-status');
    var g = gpuStatus();
    // The card is rebuilt every few seconds while a round runs; keep keyboard focus on the button.
    var focused = document.activeElement && document.activeElement.id === 'btn-gpu-sample';
    clear(host);
    if (!g) return;
    var block = gpuBlocker(g);
    var head = el('div', { 'class': 'card-head' }, el('h3', null, '显卡采样'));
    host.appendChild(head);
    if (block) {
      host.appendChild(el('div', { 'class': 'alert' }, stIcon('info', '提示'),
        el('div', null, el('div', { 'class': 'alert-title' }, block.text),
          el('div', { 'class': 'alert-body' }, '下面的节点构成按任务规格统计，不需要 exec，照常显示。')),
        block.settings ? el('button', { type: 'button', 'class': 'btn-link', onclick: function () { goTab('settings'); } }, '去设置') : null));
      return;
    }
    head.appendChild(el('button', { type: 'button', 'class': 'btn', id: 'btn-gpu-sample', 'aria-disabled': 'false', onclick: sampleNow }, '立即采样'));
    var r = g.round;
    var lines = [];
    if (g.running) {
      lines.push(el('div', { 'class': 'st' }, stIcon('info', '进行中'), '正在采样…'));
    } else if (g.elsewhere) {
      lines.push(el('div', { 'class': 'st' }, stIcon('info', '进行中'),
        '同一个数据目录下的另一份面板正在采样，采完后这里显示它的结果。'));
    }
    if (r) {
      var parts = ['上一轮 ' + fmtTime(r.started_at) + (r.manual ? '（手动）' : '') + '：采了 ' + fmtInt(r.planned) + ' 个节点',
        '成功 ' + fmtInt(r.sampled), '失败 ' + fmtInt(r.failed)];
      if (r.skipped) {
        parts.push('跳过 ' + fmtInt(r.skipped) + ' 个（' + (r.aborted ? '本轮提前结束' : '每轮最多 ' + fmtInt(g.max_nodes) + ' 个') +
          '，没轮到的下一轮先采）');
      }
      if (r.not_ready) parts.push(fmtInt(r.not_ready) + ' 个 worker 还没就绪');
      if (isNum(r.duration_s)) parts.push('用时 ' + fmtSec(r.duration_s));
      lines.push(el('div', null, joinSep(parts)));
      if (r.errors && Object.keys(r.errors).length) {
        lines.push(el('div', { 'class': 'st' }, stIcon('warn', '警告'), '失败原因：' + gpuErrorText(r.errors)));
      }
      if (r.aborted) {
        lines.push(el('div', { 'class': 'st' }, stIcon('warn', '警告'), '遇到“' + (GPU_ERRORS[r.aborted] || r.aborted) +
          '”，本轮提前结束：换一个节点也会一样失败。'));
      }
    } else if (!g.running && !g.elsewhere) {
      lines.push(el('div', { 'class': 'muted' }, noRunningNodes() ? NO_NODES_TEXT + '。' : '还没有采样过。第一轮在任务数据取到后开始。'));
    }
    var next = isNum(g.next_round_at) && !g.running
      ? (g.next_round_at <= nowSec() + 5 ? '下一轮马上开始' : '下一轮约 ' + fmtClock(g.next_round_at))
      : null;
    lines.push(el('div', { 'class': 'muted' }, joinSep([next,
      '每 ' + fmtSec(g.interval_seconds) + ' 一轮', '同时最多 ' + g.concurrency + ' 个节点', '单个节点超时 ' + g.timeout_seconds + ' 秒'])));
    lines.forEach(function (n) { host.appendChild(n); });
    host.appendChild(el('p', { 'class': 'note' }, '“立即采样”至少隔 ' + (g.manual_min_interval || 60) +
      ' 秒才能再按一次。采样间隔、并发数和每轮上限可以在设置里调整，也可以关闭显卡采样。'));
    updateSampleButton();
    if (focused) $('btn-gpu-sample').focus({ preventScroll: true });
  }

  function sampleNow() {
    if (sampleBlocked()) return;
    S.gpuSampling = true;
    updateSampleButton();
    api('/api/gpu/sample', { method: 'POST' }).then(function (d) {
      toast(d.started ? '已开始采样，节点多时需要几分钟' : '已经在采样了');
    }, function (e) {
      if (e.data && isNum(e.data.retry_after)) S.gpuReadyLocal = nowSec() + e.data.retry_after;
      toast('现在不能采样：' + e.message, true);
    }).then(function () {
      S.gpuSampling = false;
      setTimeout(function () { loadGpu(true); }, 800);
    });
  }

  function renderMix() {
    var snap = S.snap;
    var mix = snap.node_mix || {};
    var run = mix.running || {}, q = mix.queued || {};
    var have = fetched('jobs_active');
    if (!have) {
      fill($('mix-running'), el('div', { 'class': 'loading' }, waitingText('jobs_active')));
      clear($('mix-breakdown'));
      clear($('mix-queued'));
      return;
    }
    fill($('mix-running'),
      el('div', { 'class': 'mix-total' }, '在跑 ', el('b', null, fmtInt(run.nodes || 0) + ' 个节点'), '，共 ',
        el('b', null, fmtGpu(run.gpus || 0)), '，来自 ' + fmtJob(run.jobs || 0) + '任务'),
      mixTiles(run, false),
      modelsLine(run));

    var sizes = [1, 2, 4, 8];
    function cells(m) {
      var other = ((m && m.by_gpus) || []).filter(function (r) { return !r.standard; })
        .reduce(function (a, r) { return a + r.nodes; }, 0);
      return sizes.map(function (g) { var n = mixRow(m, g).nodes; return n ? String(n) : '—'; })
        .concat([other ? String(other) : '—', fmtInt(m ? m.nodes : 0), fmtGpu(m ? m.gpus : 0)]);
    }
    var rows = [];
    ['SPOT', 'RESERVED'].forEach(function (k) {
      var m = run.by_quota ? run.by_quota[k] : null;
      if (m && m.nodes) rows.push([quotaText(k) + '资源'].concat(cells(m)));
    });
    (run.by_cluster || []).forEach(function (c) {
      ['SPOT', 'RESERVED'].forEach(function (k) {
        var m = c.by_quota ? c.by_quota[k] : null;
        if (m && m.nodes) rows.push([clusterLabel(c.name, c.display_name) + ' · ' + quotaText(k)].concat(cells(m)));
      });
    });
    var cols = [{ label: '范围' }].concat(sizes.map(function (g) { return { label: g + ' 卡', num: true }; }))
      .concat([{ label: '其它', num: true }, { label: '节点', num: true }, { label: '卡数', num: true }]);
    var bd = $('mix-breakdown');
    if (rows.length) fill(bd, Charts.dataTable(cols, rows), el('p', { 'class': 'note' }, '表里是节点个数。'));
    else { clear(bd); Charts.empty(bd, '你现在没有在跑的节点'); }

    var qh = $('mix-queued');
    if (!q.nodes) { clear(qh); Charts.empty(qh, '你现在没有排队中的任务'); return; }
    var qrows = [];
    ['SPOT', 'RESERVED'].forEach(function (k) {
      var m = q.by_quota ? q.by_quota[k] : null;
      if (m && m.nodes) qrows.push([quotaText(k) + '资源'].concat(cells(m)));
    });
    fill(qh,
      el('div', { 'class': 'mix-total' }, '排队中 ', el('b', null, fmtInt(q.nodes) + ' 个节点'), '，共 ',
        el('b', null, fmtGpu(q.gpus)), '，来自 ' + fmtJob(q.jobs) + '任务'),
      mixTiles(q, true),
      Charts.dataTable(cols, qrows));
  }

  function renderGpuKpis() {
    var g = gpuStatus() || {};
    var host = $('gpu-kpis');
    if (gpuBlocker(g)) { clear(host); return; }
    var sm = g.summary || {};
    var run = (S.snap.node_mix || {}).running || {};
    var th = g.thresholds || { low_util_pct: 5, idle_mem_pct: 10 };
    var have = !!sm.gpus;
    fill(host,
      kpiTile({
        label: '采样到的卡', value: have ? fmtInt(sm.gpus) : '—', unit: '张',
        sub: [have ? fmtInt(sm.nodes) + ' 个节点，在跑 ' + fmtInt(run.nodes || 0) + ' 个' : gpuEmptyText(g)[0],
          have && sm.models && sm.models.length ? sm.models.map(function (m) { return m.name; }).join('、') : null]
      }),
      kpiTile({
        label: '平均 GPU 利用率', key: 'var(--c-run)', value: have ? fmtNum(sm.avg_util, 0) : '—', unit: '%',
        sub: [have ? '每张卡在一次采样里读几次取平均' : null],
        ring: have && isNum(sm.avg_util) ? { value: sm.avg_util, max: 100, size: 46, stroke: 6, color: 'var(--c-run)', ariaLabel: '平均 GPU 利用率 ' + fmtPct(sm.avg_util) } : null
      }),
      kpiTile({
        label: '平均显存占用', key: 'var(--s3)', value: have ? fmtNum(sm.avg_mem_pct, 0) : '—', unit: '%',
        sub: [have && isNum(sm.avg_mem_util) ? '显存读写繁忙度 ' + fmtPct(sm.avg_mem_util) + '（utilization.memory）' : null],
        ring: have && isNum(sm.avg_mem_pct) ? { value: sm.avg_mem_pct, max: 100, size: 46, stroke: 6, color: 'var(--s3)', ariaLabel: '平均显存占用 ' + fmtPct(sm.avg_mem_pct) } : null
      }),
      kpiTile({
        label: '低利用率的卡', value: have ? fmtInt(sm.low_gpus) : '—', unit: '张',
        sub: [have ? '利用率低于 ' + th.low_util_pct + '%' : null,
          have && sm.idle_gpus ? el('span', { 'class': 'st' }, stIcon('warn', '警告'), '其中 ' + sm.idle_gpus + ' 张可能空闲') : null],
        title: '可能空闲：连续两次采样利用率都低于 ' + th.low_util_pct + '%，并且显存占用低于 ' + th.idle_mem_pct + '%'
      })
    );
  }

  function renderGpuTrend() {
    var host = $('gpu-trend');
    var h = S.gpuHist;
    var g = gpuStatus() || {};
    if (gpuBlocker(g) && !(h && h.points && h.points.length)) {
      clear(host);
      Charts.empty(host, gpuBlocker(g).text);
      $('gpu-trend-note').textContent = '';
      clear($('gpu-trend-table'));
      return;
    }
    host.classList.toggle('is-refreshing', !!S.gpuHistLoading && !!h);
    if (!h) { fill(host, el('div', { 'class': 'loading' }, '正在加载…')); return; }
    var pts = h.points || [];
    var t1 = nowSec(), t0 = t1 - h.hours * 3600;
    Charts.line(host, {
      times: pts.map(function (p) { return p.t; }),
      domain: [t0, t1],
      height: 210,
      yMax: 100,
      series: [
        { label: '平均 GPU 利用率', color: 'var(--c-run)', values: pts.map(function (p) { return isNum(p.util) ? p.util : null; }) },
        { label: '平均显存占用', color: 'var(--s3)', values: pts.map(function (p) { return isNum(p.mem_pct) ? p.mem_pct : null; }) }
      ],
      yFmt: function (v) { return fmtPct(v, 0); },
      yAxisFmt: function (v) { return fmtNum(v) + '%'; },
      // One point per round; rounds start a period apart (an interval, more when they run long).
      gapSeconds: Math.max(3 * (g.period_seconds || g.interval_seconds || 300), 1200),
      extra: function (i) {
        var p = pts[i];
        return [{ label: '采样到的卡', value: fmtInt(p.gpus) + ' 张' }, { label: '低利用率', value: fmtInt(p.low) + ' 张' }];
      },
      emptyTitle: '这个时间范围内还没有采样数据',
      emptyText: '每轮采样后记一个点。',
      ariaLabel: '我的平均 GPU 利用率和显存占用趋势（%）'
    });
    $('gpu-trend-note').textContent = h.hours > 24 && pts.length ? '较长的时间范围按时间段取平均值。' : '';
    var step = Math.max(1, Math.ceil(pts.length / 60));
    var rows = [];
    for (var i = pts.length - 1; i >= 0; i -= step) {
      rows.push([fmtTime(pts[i].t), fmtPct(pts[i].util, 0), fmtPct(pts[i].mem_pct, 0), fmtInt(pts[i].gpus) + ' 张']);
    }
    fill($('gpu-trend-table'), Charts.dataTable([{ label: '时间' }, { label: 'GPU 利用率', num: true },
      { label: '显存占用', num: true }, { label: '卡数', num: true }], rows));
  }

  function nodeAvg(r, field) {
    var vals = (r.gpus || []).map(function (g) { return g[field]; }).filter(isNum);
    return vals.length ? vals.reduce(function (a, b) { return a + b; }, 0) / vals.length : null;
  }

  /* Every reading of one GPU in a line, e.g. "GPU 0：利用率 79%，显存 72.2 / 79.6 GiB（读写繁忙 36%），67°C，
   * 501 / 700 W，3 个进程". The same text is the tooltip of both of its bars. */
  function gpuReadings(g) {
    var parts = ['利用率 ' + (isNum(g.util) ? fmtPct(g.util, 0) : '无数据')];
    var mem = isNum(g.mem_used_mib) && isNum(g.mem_total_mib)
      ? '显存 ' + fmtNum(g.mem_used_mib / 1024, 1) + ' / ' + fmtNum(g.mem_total_mib / 1024, 1) + ' GiB'
      : '显存 ' + (isNum(g.mem_pct) ? fmtPct(g.mem_pct, 0) : '无数据');
    if (isNum(g.mem_util)) mem += '（读写繁忙 ' + fmtPct(g.mem_util, 0) + '）';
    parts.push(mem);
    if (isNum(g.temp_c)) parts.push(fmtInt(g.temp_c) + '°C');
    if (isNum(g.power_w)) parts.push(fmtInt(g.power_w) + (isNum(g.power_limit_w) ? ' / ' + fmtInt(g.power_limit_w) : '') + ' W');
    if (isNum(g.procs)) parts.push(fmtInt(g.procs) + ' 个进程');
    if (g.maybe_idle) parts.push('可能空闲');
    else if (g.low) parts.push('利用率低');
    return 'GPU ' + g.index + '：' + parts.join('，');
  }

  function gpuBars(r, field) {
    var gpus = r.gpus || [];
    if (!gpus.length) return null;
    var label = field === 'util' ? 'GPU 利用率' : '显存占用';
    var box = el('span', {
      'class': 'gbars' + (field === 'util' ? '' : ' gbars-mem'), role: 'img',
      'aria-label': label + '。' + gpus.map(gpuReadings).join('；')
    });
    gpus.forEach(function (g) {
      var v = g[field];
      var cls = 'gbar';
      if (field === 'util' && g.maybe_idle) cls += ' is-idle';
      else if (field === 'util' && g.low) cls += ' is-low';
      if (!isNum(v)) cls += ' is-na';
      var bar = el('span', { 'class': cls, title: gpuReadings(g) });
      bar.appendChild(el('span', { 'class': 'gbar-fill', style: { height: (isNum(v) ? Math.max(0, Math.min(100, v)) : 0) + '%' } }));
      box.appendChild(bar);
    });
    return el('span', { 'class': 'gcell' }, box, el('span', { 'class': 'gbar-avg num' }, fmtPct(nodeAvg(r, field), 0)));
  }

  var _gpuTable = null;
  function gpuTable() {
    if (_gpuTable) return _gpuTable;
    function maxOf(r, f) {
      var v = (r.gpus || []).map(function (g) { return g[f]; }).filter(isNum);
      return v.length ? Math.max.apply(null, v) : null;
    }
    function sumOf(r, f) {
      var v = (r.gpus || []).map(function (g) { return g[f]; }).filter(isNum);
      return v.length ? v.reduce(function (a, b) { return a + b; }, 0) : null;
    }
    _gpuTable = new DataTable($('gpu-table'), {
      pageSize: 30, sortKey: 'util', sortDir: 'asc', rowKey: function (r) { return r.key; },
      onRow: function (r) { openJob(r.job); },
      emptyTitle: '没有符合条件的节点',
      columns: [
        {
          key: 'job', label: '任务', sort: function (r) { return r.display_name || r.job; },
          render: function (r) { return cellName(r.display_name || r.job, r.job + ' · ' + workerLabel(r.worker)); }
        },
        { key: 'cluster', label: '集群', render: function (r) { return clusterLabel(r.cluster, r.cluster_display); } },
        { key: 'quota', label: '资源', render: function (r) { return quotaText(r.quota); } },
        {
          key: 'node_gpus', label: '卡数', num: true,
          render: function (r) {
            var name = r.gpus && r.gpus.length ? r.gpus[0].name : r.spec_desc;
            return [r.node_gpus + ' 卡', name ? el('span', { 'class': 'cell-sub' }, name) : null];
          }
        },
        {
          key: 'util', label: 'GPU 利用率', firstDir: 'asc', sort: function (r) { return nodeAvg(r, 'util'); },
          render: function (r) { return gpuBars(r, 'util'); }
        },
        {
          key: 'mem', label: '显存', sort: function (r) { return nodeAvg(r, 'mem_pct'); },
          render: function (r) {
            var used = sumOf(r, 'mem_used_mib'), total = sumOf(r, 'mem_total_mib');
            var bars = gpuBars(r, 'mem_pct');
            return bars ? [bars, isNum(used) && isNum(total) ? el('span', { 'class': 'cell-sub' },
              fmtNum(used / 1024, 0) + ' / ' + fmtNum(total / 1024, 0) + ' GiB') : null] : null;
          }
        },
        {
          key: 'temp', label: '温度', num: true, sort: function (r) { return maxOf(r, 'temp_c'); },
          render: function (r) { var t = maxOf(r, 'temp_c'); return isNum(t) ? '最高 ' + fmtInt(t) + '°C' : null; }
        },
        {
          key: 'power', label: '功耗', num: true, sort: function (r) { return sumOf(r, 'power_w'); },
          render: function (r) {
            var p = sumOf(r, 'power_w'), lim = sumOf(r, 'power_limit_w');
            return isNum(p) ? fmtInt(p) + (isNum(lim) ? ' / ' + fmtInt(lim) : '') + ' W' : null;
          }
        },
        {
          key: 'procs', label: '进程', num: true, sort: function (r) { return (r.procs || []).length; },
          render: function (r) { return r.gpus && r.gpus.length ? fmtInt((r.procs || []).length) : null; }
        },
        {
          key: 't', label: '采样于', num: true, sort: function (r) { return r.sampled_at || r.t; },
          render: function (r) {
            if (r.state === 'pending') return el('span', { 'class': 'muted' }, '还没采样');
            var out = [];
            // tick() keeps the relative time current in place (data-ago), without rebuilding the table.
            if (isNum(r.sampled_at)) {
              out.push(el('span', { title: fmtTimeFull(r.sampled_at), 'data-ago': String(r.sampled_at), 'data-ago-suffix': r.stale ? '（较旧）' : '' },
                fmtAgo(r.sampled_at) + (r.stale ? '（较旧）' : '')));
            }
            if (r.state === 'error') {
              out.push(el('span', { 'class': 'tag tag-warn', title: r.error || '' }, (out.length ? '最近一次' : '') + (GPU_ERRORS[r.error_kind] || '失败')));
            }
            return out;
          }
        }
      ]
    });
    return _gpuTable;
  }

  function gpuMatches(r) {
    var f = S.gf;
    if (f.cluster && r.cluster !== f.cluster) return false;
    if (f.quota && r.quota !== f.quota) return false;
    var gpus = r.gpus || [];
    if (f.state === 'low' && !gpus.some(function (g) { return g.low; })) return false;
    if (f.state === 'idle' && !gpus.some(function (g) { return g.maybe_idle; })) return false;
    if (f.state === 'busy' && (!gpus.length || gpus.some(function (g) { return g.low; }))) return false;
    if (f.state === 'error' && r.state !== 'error') return false;
    if (f.state === 'pending' && r.state !== 'pending') return false;
    var q = f.q.trim().toLowerCase();
    if (q) {
      var hay = [r.job, r.display_name, r.worker, r.cluster, r.cluster_display].join(' ').toLowerCase();
      var words = q.split(/\s+/);
      for (var i = 0; i < words.length; i++) if (hay.indexOf(words[i]) < 0) return false;
    }
    return true;
  }

  function setGpuFilters(patch) {
    S.gf = { cluster: '', quota: '', state: '', q: '' };
    Object.keys(patch || {}).forEach(function (k) { S.gf[k] = patch[k]; });
    $('gf-quota').value = S.gf.quota;
    $('gf-state').value = S.gf.state;
    $('gf-q').value = S.gf.q;
    if (_gpuTable) _gpuTable.page = 0;
  }

  function clearGpuTable(title) {
    var t = gpuTable();
    t.o.emptyTitle = title;
    S.gpuTableSig = null;
    t.update([]);
  }

  /* What the node table shows; a refresh that changes none of it does not rebuild the table.
   * The "sampled" column's relative time is kept current in place by tick() (refreshAgo). */
  function gpuTableSig(rows, t) {
    return JSON.stringify([t.o.emptyTitle, rows.map(function (r) {
      return [r.key, r.state, r.t, r.sampled_at, r.stale, r.error_kind, r.node_gpus, (r.gpus || []).length];
    })]);
  }

  /* ``background``: a periodic refresh (polling during a round, or the snapshot timer). It leaves
   * the table alone while the pointer is over it, so the reading under the pointer (a bar's
   * tooltip) stays put and the rows do not move under a click; the table catches up when the
   * pointer leaves, or after GPU_TABLE_HOLD_MS if the pointer stays. Text selected in the table
   * holds it until the selection is gone (see the selectionchange handler). */
  var GPU_TABLE_HOLD_MS = 60000;

  function renderGpuTable(background) {
    var rows = S.gpu ? S.gpu.nodes || [] : [];
    var clusters = [['', '全部']], seen = {};
    rows.forEach(function (r) {
      if (r.cluster && !seen[r.cluster]) { seen[r.cluster] = 1; clusters.push([r.cluster, clusterLabel(r.cluster, r.cluster_display)]); }
    });
    if (S.gf.cluster && !seen[S.gf.cluster]) clusters.push([S.gf.cluster, S.gf.cluster]);
    S.gf.cluster = syncSelect($('gf-cluster'), clusters, S.gf.cluster);
    $('gf-quota').value = S.gf.quota;
    $('gf-state').value = S.gf.state;
    var shown = rows.filter(gpuMatches);
    $('gpu-count').textContent = !S.gpu ? '' : shown.length === rows.length ? String(rows.length) : shown.length + ' / ' + rows.length;
    var t = gpuTable();
    if (!S.gpu) t.o.emptyTitle = S.gpuError ? '获取失败：' + S.gpuError : '正在加载…';
    else if (!rows.length) {
      t.o.emptyTitle = gpuBlocker(gpuStatus()) ? '没有显卡明细'
        : noRunningNodes() ? NO_NODES_TEXT
        : (gpuStatus() || {}).round ? '还没有可以采样的节点（原因见上方“显卡采样”）' : '还没有你的节点信息（第一轮采样后出现）';
    }
    else t.o.emptyTitle = '没有符合条件的节点';
    var sig = gpuTableSig(shown, t);
    t.rows = shown;
    if (background || backgroundRender) {
      if (sig === S.gpuTableSig) return;
      // Rows on screen stay while the pointer is on them or text in them is selected; a
      // "loading" or empty state is replaced at once.
      var host = $('gpu-table');
      var selecting = selectionInside(host);
      if (shown.length && host.querySelector('tbody tr') && (selecting || host.matches(':hover'))) {
        if (!S.gpuTablePending) S.gpuTableHeldAt = Date.now();
        S.gpuTablePending = true;
        if (selecting) return;
        var left = GPU_TABLE_HOLD_MS - (Date.now() - S.gpuTableHeldAt);
        if (left > 0) {
          // Catch up when the hold runs out, not at the next refresh after it.
          clearTimeout(S.gpuTableTimer);
          S.gpuTableTimer = setTimeout(function () { if (S.gpuTablePending && S.tab === 'nodes') renderGpuTable(true); }, left + 50);
          return;
        }
      }
    }
    clearTimeout(S.gpuTableTimer);
    S.gpuTableSig = sig;
    S.gpuTablePending = false;
    t.render();
  }

  // ================================================================= jobs

  var _jobTables = null;

  function jobColumns(recent) {
    var cols = [
      {
        key: 'phase', label: recent ? '结果' : '阶段',
        sort: function (j) { return PHASE_ORDER.indexOf(j.phase); }, firstDir: 'asc',
        render: function (j) {
          return [phasePill(j.phase), j.maybe_preempted ? [' ', el('span', { 'class': 'tag tag-warn', title: '闲时任务开跑后变为失败：可能是资源被回收，也可能是程序本身出错' }, '可能被回收')] : null];
        }
      },
      {
        key: 'name', label: '任务',
        sort: function (j) { return j.display_name || j.name; },
        render: function (j) { return cellName(j.display_name || j.name, j.name, j.mine); }
      },
      { key: 'user', label: '成员', render: function (j) { return el('span', { 'class': 'mono' }, j.user || '—'); } },
      {
        key: 'cluster', label: '集群',
        render: function (j) { return clusterLabel(j.cluster, j.cluster_display); }
      },
      { key: 'quota', label: '资源', render: function (j) { return quotaText(j.quota); } },
      {
        key: 'gpus', label: '卡数', num: true,
        sort: function (j) { return j.gpus || 0; },
        render: function (j) { return [gpuText(j), j.nodes > 1 ? el('span', { 'class': 'cell-sub' }, j.nodes + ' 个节点') : null]; }
      },
      {
        key: 'spec', label: '规格',
        sort: function (j) { return j.spec_desc || j.spec; },
        render: function (j) { return cellName(j.spec_desc || j.spec || '—', j.spec_desc ? j.spec : ''); }
      },
      {
        key: 'wait_s', label: recent ? '排队用时' : '排队', num: true,
        title: recent ? '从提交到开跑' : '排队中的任务显示已等待的时间',
        render: function (j) { return fmtSec(j.wait_s); }
      },
      { key: 'run_s', label: recent ? '运行时长' : '已运行', num: true, render: function (j) { return fmtSec(j.run_s); } }
    ];
    if (recent) {
      cols.push({
        key: 'end', label: '结束于', num: true,
        sort: function (j) { return j.completed || j.suspended || j.updated; },
        render: function (j) { return fmtTime(j.completed || j.suspended || j.updated); }
      });
    } else {
      cols.push({ key: 'created', label: '提交于', num: true, render: function (j) { return fmtTime(j.created); } });
    }
    return cols;
  }

  /* Identifies one run of a job, like model.job_key: a name can be reused after the job is
   * deleted, so the lists may hold two records with the same name. */
  function runKey(j) {
    return (j.name || '') + ':' + (j.uid || Math.floor(j.created || 0));
  }

  /* Whether two records describe the same run of a job (model.same_run). */
  function sameRun(a, b) {
    if (!a || !b || a.name !== b.name) return false;
    if (a.uid && b.uid) return a.uid === b.uid;
    return Math.floor(a.created || 0) === Math.floor(b.created || 0);
  }

  function jobTables() {
    if (_jobTables) return _jobTables;
    var onRow = function (j) { openJob(j.name, j); };
    var isMine = function (j) { return j.mine; };
    _jobTables = {
      active: new DataTable($('jobs-active'), {
        columns: jobColumns(false), pageSize: 25, onRow: onRow, isMine: isMine, rowKey: runKey,
        emptyTitle: '没有符合条件的活跃任务'
      }),
      recent: new DataTable($('jobs-recent'), {
        columns: jobColumns(true), pageSize: 25, onRow: onRow, isMine: isMine, rowKey: runKey,
        emptyTitle: '没有符合条件的已结束任务'
      })
    };
    return _jobTables;
  }

  function jobMatches(j) {
    var f = S.jf;
    if (f.mine && !j.mine) return false;
    if (f.cluster && j.cluster !== f.cluster) return false;
    if (f.phase && j.phase !== f.phase) return false;
    if (f.quota && j.quota !== f.quota) return false;
    var q = f.q.trim().toLowerCase();
    if (q) {
      var hay = [j.name, j.display_name, j.user, j.spec, j.spec_desc, j.image, j.cluster, j.cluster_display].join(' ').toLowerCase();
      var words = q.split(/\s+/);
      for (var i = 0; i < words.length; i++) if (hay.indexOf(words[i]) < 0) return false;
    }
    return true;
  }

  function setJobFilters(patch) {
    S.jf = { mine: false, cluster: '', phase: '', quota: '', q: '' };
    Object.keys(patch || {}).forEach(function (k) { S.jf[k] = patch[k]; });
    syncJobFilterInputs();
    if (_jobTables) { _jobTables.active.page = 0; _jobTables.recent.page = 0; }
  }

  function syncJobFilterInputs() {
    $('jf-mine').checked = !!S.jf.mine;
    $('jf-quota').value = S.jf.quota;
    $('jf-q').value = S.jf.q;
    if (S.snap) renderJobFilterOptions();
  }

  function renderJobFilterOptions() {
    var snap = S.snap;
    var clusters = [['', '全部']];
    var seen = {};
    (snap.clusters || []).forEach(function (c) { seen[c.name] = 1; clusters.push([c.name, clusterLabel(c.name, c.display_name)]); });
    if (S.jf.cluster && !seen[S.jf.cluster]) clusters.push([S.jf.cluster, S.jf.cluster]);
    S.jf.cluster = syncSelect($('jf-cluster'), clusters, S.jf.cluster);
    var phases = [['', '全部']].concat(PHASE_ORDER.filter(function (p) { return p !== 'unknown'; }).map(function (p) { return [p, PHASES[p].label]; }));
    S.jf.phase = syncSelect($('jf-phase'), phases, S.jf.phase);
    $('jf-mine').disabled = !snap.config.user_name;
  }

  function renderJobs() {
    var snap = S.snap;
    if (snap.setup_required) {
      jobTables().active.update([]);
      jobTables().recent.update([]);
      setPartialNote($('jobs-recent-partial'), null);
      return;
    }
    renderJobFilterOptions();
    var waiting = fetched('jobs_active') ? null : waitingText('jobs_active');
    jobTables().active.o.emptyTitle = waiting || '没有符合条件的活跃任务';
    jobTables().recent.o.emptyTitle = waiting || '没有符合条件的已结束任务';
    setPartialNote($('jobs-recent-partial'), partialText(snap.config.history_hours || 24));
    var active = (snap.jobs || []).filter(jobMatches);
    var recent = (snap.recent || []).filter(jobMatches);
    $('jobs-active-count').textContent = active.length === (snap.jobs || []).length ? String(active.length) : active.length + ' / ' + (snap.jobs || []).length;
    $('jobs-recent-count').textContent = recent.length === (snap.recent || []).length ? String(recent.length) : recent.length + ' / ' + (snap.recent || []).length;
    $('jobs-recent-hint').textContent = '近 ' + (snap.config.history_hours || 24) + ' 小时内结束的任务（最多 300 条）';
    jobTables().active.update(active);
    jobTables().recent.update(recent);
  }

  // ================================================================ drawer

  // key: runKey of the record the drawer was opened for, to find its row again.
  var drawer = { seq: 0, key: null, returnFocus: null };

  /* The newest record with this name, which is the run sco describes when asked by name. */
  function findJob(name) {
    var snap = S.snap;
    if (!snap) return null;
    var best = null;
    [snap.jobs || [], snap.recent || []].forEach(function (list) {
      list.forEach(function (j) {
        if (j.name === name && (!best || (j.created || 0) > (best.created || 0))) best = j;
      });
    });
    return best;
  }

  /* While the drawer or the wizard is open, everything behind it is inert, which keeps
   * keyboard focus and screen readers inside the dialog. */
  function syncModal() {
    var modal = S.wizard.open || !$('drawer').hidden;
    [
      [document.querySelector('.topbar'), modal],
      [document.querySelector('.layout'), modal],
      [$('drawer'), S.wizard.open],
      [$('drawer-backdrop'), S.wizard.open]
    ].forEach(function (p) {
      if (p[1]) p[0].setAttribute('inert', '');
      else p[0].removeAttribute('inert');
    });
  }

  /* ``row`` is the record of the table row that was clicked; it stands for one run. Without
   * it (alerts, events) the newest run of the name is meant. */
  function openJob(name, row) {
    if (!name) return;
    Charts.hideTip();
    toggleStatusPop(false);
    if ($('drawer').hidden) drawer.returnFocus = document.activeElement;
    $('drawer').hidden = false;
    $('drawer-backdrop').hidden = false;
    syncModal();
    var cached = row || findJob(name);
    drawer.key = cached ? runKey(cached) : null;
    var my = ++drawer.seq;
    if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(name)) {
      renderDrawer(name, cached, null, { error: '这个任务名无法通过 sco 查询详情。' });
      $('drawer-close').focus();
      return;
    }
    renderDrawer(name, cached, null, { loading: true });
    $('drawer-close').focus();
    api('/api/job?name=' + encodeURIComponent(name)).then(function (d) {
      if (my !== drawer.seq) return;
      // sco describes a job by name, which gives its newest run. For an earlier run of the
      // same name, keep showing the local record instead of the newer run's details.
      if (row && d.job && !sameRun(row, d.job)) {
        renderDrawer(name, row, null, {
          older: function () {
            if (my !== drawer.seq) return;
            renderDrawer(name, d.job, d, {});
            $('drawer-close').focus();
          }
        });
        return;
      }
      renderDrawer(name, d.job, d, {});
    }, function (e) {
      if (my !== drawer.seq) return;
      var msg = e.status === 404 ? '任务已不存在（可能已被删除）。' : '获取详情失败：' + e.message;
      renderDrawer(name, cached, null, { error: msg });
    });
  }

  function closeDrawer() {
    if ($('drawer').hidden) return;
    drawer.seq++;
    $('drawer').hidden = true;
    $('drawer-backdrop').hidden = true;
    syncModal();
    // The row that opened the drawer may have been rebuilt by a refresh meanwhile.
    var back = drawer.returnFocus;
    if (!(back && back.isConnected && back !== document.body)) back = drawer.key ? findRow(drawer.key) : null;
    if (back && back.focus) back.focus({ preventScroll: true });
  }

  function kvList(pairs) {
    var dl = el('dl', { 'class': 'kv' });
    pairs.forEach(function (p) {
      if (!p) return;
      dl.appendChild(el('dt', null, p[0]));
      dl.appendChild(el('dd', null, p[1] === null || p[1] === undefined || p[1] === '' ? '—' : p[1]));
    });
    return dl;
  }

  function renderDrawer(name, job, detail, st) {
    var title = job ? (job.display_name || job.name) : name;
    $('drawer-title').textContent = title;
    var copyBtn = el('button', {
      type: 'button', 'class': 'btn-link', title: '复制任务名',
      onclick: function () {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(name).then(function () { toast('已复制任务名'); }, function () { toast('复制失败', true); });
        }
      }
    }, '复制');
    fill($('drawer-sub'), el('span', { 'class': 'mono' }, name), copyBtn,
      job ? phasePill(job.phase) : null, job && job.mine ? meTag() : null);

    var body = $('drawer-body');
    clear(body);
    if (st.loading) body.appendChild(el('div', { 'class': 'drawer-status' }, '正在通过 sco 获取最新详情…'));
    if (st.error) body.appendChild(el('div', { 'class': 'alert lv-error' }, stIcon('error', '错误'), el('div', null, st.error)));
    if (st.older) {
      body.appendChild(el('div', { 'class': 'alert' }, stIcon('info', '提示'),
        el('div', null, '这是同名任务较早的一次运行，sco 已查不到它的详情，下面是本机记录的信息。'),
        el('button', { type: 'button', 'class': 'btn-link', onclick: st.older }, '查看最新一次运行')));
    }
    if (detail) body.appendChild(el('div', { 'class': 'drawer-status' }, '详情获取于 ' + fmtTimeFull(nowSec())));
    if (!job) {
      if (!st.loading && !st.error) body.appendChild(el('div', { 'class': 'empty' }, '没有这个任务的信息。'));
      return;
    }

    body.appendChild(el('h4', null, '概况'));
    var res = [];
    if (job.gpus > 0) res.push(job.gpus + ' 卡');
    if (job.mig > 0) res.push('MIG ' + job.mig + ' 份');
    if (job.cpu) res.push(fmtNum(job.cpu, 1) + ' 核 CPU');
    if (job.mem_gib) res.push(fmtNum(job.mem_gib, 1) + ' GiB 内存');
    body.appendChild(kvList([
      ['成员', [el('span', { 'class': 'mono' }, job.user || '—'), job.mine ? [' ', meTag()] : null]],
      ['集群', clusterLabel(job.cluster, job.cluster_display) + (job.cluster_display && job.cluster !== job.cluster_display ? '（' + job.cluster + '）' : '')],
      ['资源类型', quotaText(job.quota) + (job.priority ? ' · 优先级 ' + job.priority : '')],
      ['规格', (job.spec_desc || '—') + (job.spec ? '（' + job.spec + '）' : '')],
      ['资源', res.join(' · ') || '—'],
      ['副本', fmtInt(job.ready) + ' / ' + fmtInt(job.nodes) + ' 就绪'],
      ['镜像', job.image ? el('span', { 'class': 'mono' }, job.image) : '—'],
      ['状态', [phasePill(job.phase), ' ', el('span', { 'class': 'mono muted' }, job.state || '')]]
    ]));

    body.appendChild(el('h4', null, '时间线'));
    var tl = el('ol', { 'class': 'timeline' });
    tl.appendChild(el('li', { 'class': 'done' }, el('div', { 'class': 'tl-title' }, '提交'),
      el('div', { 'class': 'tl-time' }, fmtTimeFull(job.created))));
    var terminal = ['succeeded', 'failed', 'stopped', 'deleted'].indexOf(job.phase) >= 0;
    if (isNum(job.started)) {
      tl.appendChild(el('li', { 'class': 'done' }, el('div', { 'class': 'tl-title' }, '开始运行'),
        el('div', { 'class': 'tl-time' }, fmtTimeFull(job.started)),
        el('div', { 'class': 'tl-dur' }, '排队 ' + fmtSec(job.wait_s))));
    } else if (job.phase === 'queued' || job.phase === 'starting') {
      tl.appendChild(el('li', { 'class': 'pending' }, el('div', { 'class': 'tl-title' }, job.phase === 'queued' ? '排队中' : '启动中'),
        el('div', { 'class': 'tl-dur' }, '已等待 ' + fmtSec(isNum(job.created) ? nowSec() - job.created : null))));
    } else if (terminal) {
      tl.appendChild(el('li', { 'class': 'pending' }, el('div', { 'class': 'tl-title' }, '没有开始运行')));
    }
    var endT = job.completed || job.suspended || (terminal ? job.updated : null);
    if (terminal) {
      var cls = job.phase === 'succeeded' ? 'is-ok' : job.phase === 'failed' ? 'is-fail' : 'done';
      tl.appendChild(el('li', { 'class': cls }, el('div', { 'class': 'tl-title' }, (PHASES[job.phase] || PHASES.unknown).label),
        el('div', { 'class': 'tl-time' }, fmtTimeFull(endT)),
        isNum(job.run_s) ? el('div', { 'class': 'tl-dur' }, '运行 ' + fmtSec(job.run_s)) : null));
    } else if (isNum(job.started)) {
      tl.appendChild(el('li', { 'class': 'pending' }, el('div', { 'class': 'tl-title' }, (PHASES[job.phase] || PHASES.unknown).label),
        el('div', { 'class': 'tl-dur' }, '已运行 ' + fmtSec(isNum(job.run_s) ? job.run_s : nowSec() - job.started))));
    }
    body.appendChild(tl);
    if (job.maybe_preempted) {
      body.appendChild(el('p', { 'class': 'note' }, '这是闲时任务，开跑后变为失败：可能是资源被回收，也可能是程序出错，请查看日志确认。'));
    }

    body.appendChild(el('h4', null, 'Worker'));
    if (st.loading) {
      body.appendChild(el('div', { 'class': 'loading' }, '正在获取…'));
    } else if (detail) {
      if (detail.workers_error) {
        body.appendChild(el('div', { 'class': 'alert' }, stIcon('warn', '警告'), el('div', null, '获取 worker 失败：' + detail.workers_error)));
      }
      var workers = detail.workers || [];
      if (workers.length) {
        var wt = Charts.dataTable(
          [{ label: '名称' }, { label: '资源' }, { label: '节点 IP' }, { label: 'Pod IP' }, { label: '状态' }],
          workers.map(function (w) { return [w.name || '—', w.resource || '—', w.host_ip || '—', w.pod_ip || '—', workerPhase(w.phase)]; }));
        wt.classList.add('worker-table');
        body.appendChild(wt);
      } else if (!detail.workers_error) {
        body.appendChild(el('div', { 'class': 'muted' }, ['queued', 'starting', 'running', 'recovering', 'stopping'].indexOf(job.phase) >= 0
          ? '还没有 worker（排队中的任务不会分配 worker）。' : '任务已结束，没有 worker 信息。'));
      }
    } else {
      body.appendChild(el('div', { 'class': 'muted' }, st.older ? '这次运行已经查不到 worker 信息。' : '需要获取到最新详情后才能显示。'));
    }
  }

  // ================================================================= queue

  function clusterOrder() {
    var names = [];
    if (S.snap) (S.snap.clusters || []).forEach(function (c) { names.push(c.name); });
    if (S.waits) Object.keys(S.waits.clusters || {}).sort().forEach(function (n) { if (names.indexOf(n) < 0) names.push(n); });
    return names;
  }

  function clusterColor(name) {
    var i = clusterOrder().indexOf(name);
    return i >= 0 && i < 8 ? 'var(--s' + (i + 1) + ')' : 'var(--muted-mark)';
  }

  function clusterDisplay(name) {
    var c = S.snap ? (S.snap.clusters || []).filter(function (x) { return x.name === name; })[0] : null;
    return c ? clusterLabel(c.name, c.display_name) : name;
  }

  function clusterKind(name) { return (name || '').indexOf('debug') >= 0 ? 'debug' : 'computing'; }

  function renderConclusion() {
    var host = $('q-conclusion');
    var all = S.snap.clusters || [];
    var comp = all.filter(function (c) { return c.kind === 'computing'; });
    if (!comp.length) comp = all;
    var withEta = comp.filter(function (c) { return isNum(c.eta_1gpu_spot_min); });
    withEta.sort(function (a, b) { return a.eta_1gpu_spot_min - b.eta_1gpu_spot_min; });
    var best = withEta[0];
    var left = el('div');
    left.appendChild(el('p', { 'class': 'conclusion-q' }, '现在交一个 1 卡闲时任务，大概要等多久？'));
    if (best) {
      var parts = minParts(best.eta_1gpu_spot_min);
      var sp = best.by_quota.SPOT;
      left.appendChild(el('div', { 'class': 'hero' }, '约 ' + parts[0], el('span', { 'class': 'hero-unit' }, parts[1])));
      left.appendChild(el('div', { 'class': 'hero-where' }, '交到 ', el('strong', null, clusterLabel(best.name, best.display_name)),
        withEta.length > 1 ? '（各计算集群里最快）' : ''));
      left.appendChild(el('div', { 'class': 'hero-basis' },
        '依据：近 6 小时在该集群开跑的 ' + (best.eta_samples || 0) + ' 个 1 卡闲时任务的排队中位数。' +
        '当前该集群闲时排队 ' + fmtJob(sp.queued_jobs) + '任务、' + fmtGpu(sp.queued_gpus) +
        (isNum(best.oldest_queue_min) ? '，最久的已等 ' + fmtMin(best.oldest_queue_min) : '') + '。'));
    } else {
      left.appendChild(el('div', { 'class': 'hero' }, '暂无估计'));
      var anyP50 = comp.filter(function (c) { return c.wait_recent && isNum(c.wait_recent.p50); })
        .sort(function (a, b) { return a.wait_recent.p50 - b.wait_recent.p50; })[0];
      left.appendChild(el('div', { 'class': 'hero-basis' },
        '近 6 小时各集群开跑的 1 卡闲时任务都少于 3 个，样本不够。' +
        (anyP50 ? '参考：' + clusterLabel(anyP50.name, anyP50.display_name) + ' 近 6 小时所有任务的排队中位数是 ' + fmtMin(anyP50.wait_recent.p50) + '。' : '')));
    }
    left.appendChild(el('p', { 'class': 'note' }, '这是历史中位数，实际等待还取决于之后别人的提交和闲时资源的回收，仅供参考。'));

    var rows = comp.map(function (c) {
      var sp = c.by_quota.SPOT;
      return [
        clusterLabel(c.name, c.display_name),
        isNum(c.eta_1gpu_spot_min) ? '约 ' + fmtMin(c.eta_1gpu_spot_min) : '样本不足',
        fmtInt(c.eta_samples || 0) + ' 个',
        fmtJob(sp.queued_jobs) + ' / ' + fmtGpu(sp.queued_gpus),
        fmtMin(c.oldest_queue_min),
        c.wait_recent && c.wait_recent.n ? fmtMin(c.wait_recent.p50) + ' / ' + fmtMin(c.wait_recent.p90) : '无样本'
      ];
    });
    var right = el('div', null,
      Charts.dataTable([
        { label: '集群' }, { label: '1 卡闲时预计', num: true }, { label: '样本', num: true },
        { label: '闲时排队 任务/卡', num: true }, { label: '最久排队', num: true }, { label: '近 6h 全部 P50 / P90', num: true }
      ], rows));
    fill(host, left, right);
  }

  function binLabel(b) {
    return b.hi === null || b.hi === undefined ? '≥' + b.lo : b.lo + '–' + b.hi;
  }

  function binTitle(b) {
    if (b.hi === null || b.hi === undefined) return '排队 ' + fmtMin(b.lo) + ' 以上';
    return '排队 ' + fmtMin(b.lo) + ' 到 ' + fmtMin(b.hi);
  }

  function renderQueue() {
    var snap = S.snap;
    if (snap.setup_required) {
      setupCallout($('q-conclusion'));
      clear($('q-clusters'));
      clear($('q-trend'));
      setPartialNote($('q-partial'), null);
      return;
    }
    setPartialNote($('q-partial'), partialText(S.waits ? S.waits.hours : S.ui.qHours));
    renderConclusion();
    var host = $('q-clusters');
    var waits = S.waits;
    if (!waits) {
      fill(host, el('div', { 'class': 'card loading' }, S.waitsError ? '排队统计获取失败：' + S.waitsError : '正在加载排队统计…'));
      clear($('q-trend'));
      return;
    }
    host.classList.toggle('is-refreshing', !!S.waitsLoading);
    var quota = S.ui.qQuota;
    var qLabel = { ALL: '全部', SPOT: '闲时', RESERVED: '标准' }[quota];
    var names = clusterOrder().filter(function (n) { return waits.clusters && waits.clusters[n]; });
    clear(host);
    if (!names.length) {
      host.appendChild(el('div', { 'class': 'card' }, Charts.empty(el('div'), '这个窗口内没有任务开跑', '换一个更长的统计窗口试试。')));
    }
    names.forEach(function (name) {
      var block = waits.clusters[name][quota] || { n: 0 };
      var card = el('div', { 'class': 'card' });
      card.appendChild(el('div', { 'class': 'card-head' },
        el('h3', null, clusterDisplay(name), ' ', el('span', { 'class': 'tag' }, clusterKind(name) === 'debug' ? '调试' : '计算')),
        el('span', { 'class': 'hint' }, qLabel + '资源 · 近 ' + windowText(waits.hours))));
      if (!block.n) {
        Charts.empty(card, '没有' + (quota === 'ALL' ? '' : qLabel) + '任务开跑', '这个窗口内该集群没有样本。');
        host.appendChild(card);
        return;
      }
      card.appendChild(el('div', { 'class': 'stats-line' },
        el('span', null, '样本', el('b', null, block.n + ' 个')),
        el('span', null, 'P50', el('b', null, fmtMin(block.p50))),
        el('span', null, 'P90', el('b', null, fmtMin(block.p90))),
        el('span', null, '平均', el('b', null, fmtMin(block.mean))),
        el('span', null, '最长', el('b', null, fmtMin(block.max)))));
      var chart = el('div', { 'class': 'chart' });
      card.appendChild(chart);
      host.appendChild(card);
      Charts.columns(chart, {
        bars: (block.hist || []).map(function (b) {
          return {
            label: binLabel(b), value: b.n, title: binTitle(b),
            tip: [{ label: '占比', value: (block.n ? Math.round(b.n / block.n * 1000) / 10 : 0) + '%' }]
          };
        }),
        color: 'var(--s1)',
        height: 170,
        yFmt: function (v) { return fmtInt(v) + ' 个任务'; },
        xTitle: '排队时长（分钟）',
        ariaLabel: clusterDisplay(name) + ' 排队时长分布'
      });
      var bg = block.by_gpus || {};
      var keys = Object.keys(bg).sort(function (a, b) { return +a - +b; });
      if (keys.length) {
        card.appendChild(el('div', { 'class': 'sub-title' }, '按卡数'));
        card.appendChild(Charts.dataTable(
          [{ label: '每个任务的卡数' }, { label: '样本', num: true }, { label: 'P50', num: true }, { label: 'P90', num: true }],
          keys.map(function (k) {
            return [k === '0' ? '0 卡（CPU 或 MIG）' : k + ' 卡', bg[k].n + ' 个', fmtMin(bg[k].p50), fmtMin(bg[k].p90)];
          })));
      }
    });
    renderWaitTrend();
  }

  function windowText(h) {
    return h % 24 === 0 && h >= 48 ? (h / 24) + ' 天' : h + ' 小时';
  }

  function renderWaitTrend() {
    var waits = S.waits;
    var trend = waits.trend || [];
    var names = clusterOrder().filter(function (n) { return trend.some(function (r) { return r.c && r.c[n]; }); });
    var times = trend.map(function (r) { return r.t; });
    var t1 = nowSec(), t0 = t1 - waits.hours * 3600;
    Charts.line($('q-trend'), {
      times: times,
      domain: [t0, t1],
      height: 220,
      dots: times.length <= 48,
      gapSeconds: 3700,
      series: names.map(function (n) {
        return {
          label: clusterDisplay(n), color: clusterColor(n),
          values: trend.map(function (r) { return r.c && r.c[n] && isNum(r.c[n].p50) ? r.c[n].p50 : null; })
        };
      }),
      yFmt: fmtMin,
      yAxisFmt: function (v) { return fmtNum(v) + (v ? '' : ''); },
      title: function (t) { return fmtTime(t) + ' 起的一小时'; },
      extra: function (i) {
        var r = trend[i];
        return names.filter(function (n) { return r.c && r.c[n]; }).map(function (n) {
          return { label: clusterDisplay(n) + ' 样本', value: r.c[n].n + ' 个' };
        });
      },
      emptyTitle: '这个窗口内没有任务开跑',
      ariaLabel: '各集群按小时的排队中位数（分钟）'
    });
    var rows = trend.slice().reverse().map(function (r) {
      return [fmtTime(r.t)].concat(names.map(function (n) {
        var x = r.c && r.c[n];
        return x ? fmtMin(x.p50) + '（' + x.n + ' 个）' : '—';
      }));
    });
    fill($('q-trend-table'), Charts.dataTable([{ label: '小时' }].concat(names.map(function (n) { return { label: clusterDisplay(n), num: true }; })), rows));
  }

  // ================================================================= users

  var _usersTable = null;

  function usersTable() {
    if (_usersTable) return _usersTable;
    _usersTable = new DataTable($('users-table'), {
      isMine: function (u) { return u.mine; },
      onRow: function (u) { setJobFilters({ q: u.user }); goTab('jobs'); },
      emptyTitle: '还没有成员数据',
      columns: [
        { key: 'user', label: '成员', render: function (u) { return [el('span', { 'class': 'mono' }, u.user), u.mine ? [' ', meTag()] : null]; } },
        { key: 'running_gpus', label: '运行', num: true, render: function (u) { return fmtGpu(u.running_gpus) + ' / ' + fmtJob(u.running_jobs); } },
        { key: 'queued_gpus', label: '排队', num: true, render: function (u) { return fmtGpu(u.queued_gpus) + ' / ' + fmtJob(u.queued_jobs); } },
        { key: 'jobs_24h', label: '24h 提交', num: true, render: function (u) { return fmtJob(u.jobs_24h); } },
        { key: 'gpu_hours_24h', label: '24h GPU 时', num: true, render: function (u) { return fmtNum(u.gpu_hours_24h, 1); } },
        { key: 'failed_24h', label: '24h 失败', num: true, render: function (u) { return fmtJob(u.failed_24h); } }
      ]
    });
    return _usersTable;
  }

  function userLabel(u) { return u.user + (u.mine ? '（我）' : ''); }

  function renderUsers() {
    var snap = S.snap;
    var users = snap.users || [];
    var notes = [];
    if (!snap.config.show_other_users) notes.push('已在设置中关闭“显示其他成员”，这里只列出你自己。');
    if (!snap.config.user_name) notes.push('还没有设置账号名，无法标出“我”。');
    $('users-note').textContent = notes.join(' ');
    var have = fetched('jobs_active');
    setPartialNote($('users-partial'), have ? partialText(24) : null);
    var LIMIT = 15;

    var nowRows = users.filter(function (u) { return u.running_gpus + u.queued_gpus > 0 || u.mine; });
    nowRows.sort(function (a, b) { return (b.running_gpus + b.queued_gpus) - (a.running_gpus + a.queued_gpus) || b.running_gpus - a.running_gpus; });
    var nowTop = nowRows.slice(0, LIMIT);
    var meNow = nowRows.filter(function (u) { return u.mine; })[0];
    if (meNow && nowTop.indexOf(meNow) < 0) nowTop.push(meNow);
    Charts.hbars($('users-now'), {
      series: [{ label: '运行中', color: 'var(--c-run)' }, { label: '排队中', color: 'var(--c-queue)' }],
      rows: nowTop.map(function (u) {
        return {
          key: u.user, label: userLabel(u), highlight: u.mine,
          values: [u.running_gpus, u.queued_gpus],
          tip: [{ label: '运行任务', value: fmtJob(u.running_jobs) }, { label: '排队任务', value: fmtJob(u.queued_jobs) }]
        };
      }),
      fmt: fmtGpu, totalFmt: fmtGpu,
      emptyTitle: have ? '现在没有人在运行或排队' : waitingText('jobs_active'),
      ariaLabel: '各成员当前运行与排队卡数',
      onClick: function (r) { setJobFilters({ q: r.key }); goTab('jobs'); }
    });

    var hRows = users.filter(function (u) { return u.gpu_hours_24h > 0 || u.mine; });
    hRows.sort(function (a, b) { return b.gpu_hours_24h - a.gpu_hours_24h; });
    var hTop = hRows.slice(0, LIMIT);
    var meH = hRows.filter(function (u) { return u.mine; })[0];
    if (meH && hTop.indexOf(meH) < 0) hTop.push(meH);
    Charts.hbars($('users-hours'), {
      series: [{ label: 'GPU 时', color: 'var(--s1)' }],
      rows: hTop.map(function (u) {
        return {
          key: u.user, label: userLabel(u), highlight: u.mine, values: [u.gpu_hours_24h],
          tip: [{ label: '24h 提交', value: fmtJob(u.jobs_24h) }, { label: '24h 失败', value: fmtJob(u.failed_24h) }]
        };
      }),
      fmt: function (v) { return fmtNum(v, 1) + ' GPU 时'; },
      emptyTitle: have ? '近 24 小时还没有 GPU 用量' : waitingText('jobs_active'),
      ariaLabel: '各成员近 24 小时 GPU 时',
      onClick: function (r) { setJobFilters({ q: r.key }); goTab('jobs'); }
    });
    usersTable().o.emptyTitle = have ? '还没有成员数据' : waitingText('jobs_active');
    usersTable().update(users);
  }

  // =================================================================== CCI

  var _cciTable = null;

  function cciPill(state) {
    var cls = state === 'RUNNING' ? 'cci-running' : state === 'PROGRESSING' ? 'cci-progressing' : '';
    return el('span', { 'class': 'pill ' + cls }, CCI_STATES[state] || state || '未知');
  }

  function cciTable() {
    if (_cciTable) return _cciTable;
    _cciTable = new DataTable($('cci-table'), {
      pageSize: 25,
      isMine: function (a) { return a.mine; },
      emptyTitle: '没有符合条件的应用',
      columns: [
        { key: 'state', label: '状态', render: function (a) { return cciPill(a.state); } },
        { key: 'display_name', label: '应用', render: function (a) { return cellName(a.display_name || a.name, a.name, a.mine); } },
        { key: 'cluster', label: '集群', render: function (a) { return clusterLabel(a.cluster, a.cluster_display); } },
        {
          key: 'gpus', label: '规格', sort: function (a) { return a.gpus || 0; },
          render: function (a) {
            var parts = [];
            parts.push((a.gpus || 0) + ' 卡');
            if (isNum(a.vcpu)) parts.push(a.vcpu + ' vCPU');
            if (isNum(a.mem_gib)) parts.push(a.mem_gib + ' GiB');
            return cellName(parts.join(' · '), a.spec);
          }
        },
        { key: 'ready', label: '副本 就绪/总数', num: true, render: function (a) { return fmtInt(a.ready) + ' / ' + fmtInt(a.total); } },
        { key: 'user', label: '创建者', render: function (a) { return [el('span', { 'class': 'mono' }, a.user || '—'), a.mine ? [' ', meTag()] : null]; } },
        { key: 'created', label: '创建于', num: true, render: function (a) { return fmtTime(a.created); } },
        { key: 'priority', label: '优先级' }
      ]
    });
    return _cciTable;
  }

  function cciMatches(a) {
    var f = S.cf;
    if (f.mine && !a.mine) return false;
    if (f.state && a.state !== f.state) return false;
    if (f.cluster && a.cluster !== f.cluster) return false;
    var q = f.q.trim().toLowerCase();
    if (q) {
      var hay = [a.name, a.display_name, a.user, a.spec, a.cluster, a.cluster_display].join(' ').toLowerCase();
      if (hay.indexOf(q) < 0) return false;
    }
    return true;
  }

  function renderCci() {
    var snap = S.snap;
    var apps = snap.cci_apps || [];
    var sum = snap.summary.cci;
    var src = snap.sources.cci || {};
    var have = fetched('cci');
    // Before the first successful listing there is nothing to count; say so instead of 0.
    var noData = have ? null : src.ok === false ? 'CCI 获取失败' : '还没取到 CCI 数据';
    function v(x) { return have ? fmtInt(x) : '—'; }
    fill($('cci-kpis'),
      kpiTile({ label: '应用总数', value: v(sum.apps), unit: '个', sub: [noData] }),
      kpiTile({
        label: '运行中', key: 'var(--c-run)', value: v(sum.running), unit: '个',
        sub: [!have ? null : sum.running_gpus ? '占 ' + fmtGpu(sum.running_gpus) : '不占 GPU']
      }),
      kpiTile({ label: '我的运行中', value: v(sum.mine_running), unit: '个', sub: [snap.config.user_name ? null : '未设置账号名'] }),
      kpiTile({
        label: '数据更新', value: isNum(src.updated_at) ? fmtAgo(src.updated_at) : '—',
        sub: [src.ok === false ? el('span', { 'class': 'st' }, stIcon('error', '错误'), '获取失败：' + (src.error || '')) : (isNum(src.latency_ms) ? '耗时 ' + src.latency_ms + ' ms' : null)]
      })
    );

    var byState = {};
    apps.forEach(function (a) { byState[a.state || '?'] = (byState[a.state || '?'] || 0) + 1; });
    var stateRows = Object.keys(byState).sort(function (a, b) { return byState[b] - byState[a]; }).map(function (k) {
      return { key: k, label: CCI_STATES[k] || k, values: [byState[k]] };
    });
    Charts.hbars($('cci-by-state'), {
      series: [{ label: '应用数', color: 'var(--s1)' }], rows: stateRows, fmt: fmtJob,
      emptyTitle: noData || '没有 CCI 应用', ariaLabel: '各状态的 CCI 应用数',
      onClick: function (r) { S.cf.state = r.key; $('cf-state').value = r.key; cciTable().page = 0; renderCci(); }
    });

    var byCluster = {};
    apps.forEach(function (a) {
      var k = a.cluster || '?';
      if (!byCluster[k]) byCluster[k] = { run: 0, other: 0, display: a.cluster_display };
      if (a.state === 'RUNNING') byCluster[k].run++; else byCluster[k].other++;
    });
    var clRows = clusterOrder().concat(Object.keys(byCluster).sort()).filter(function (k, i, arr) {
      return byCluster[k] && arr.indexOf(k) === i;
    }).map(function (k) {
      return { key: k, label: clusterLabel(k, byCluster[k].display), values: [byCluster[k].run, byCluster[k].other] };
    });
    Charts.hbars($('cci-by-cluster'), {
      series: [{ label: '运行中', color: 'var(--c-run)' }, { label: '其他状态', color: 'var(--muted-mark)' }],
      rows: clRows, fmt: fmtJob, emptyTitle: noData || '没有 CCI 应用', ariaLabel: '各集群的 CCI 应用数',
      onClick: function (r) { S.cf.cluster = r.key; cciTable().page = 0; renderCci(); }
    });

    var states = [['', '全部']].concat(Object.keys(byState).sort().map(function (k) { return [k, CCI_STATES[k] || k]; }));
    if (S.cf.state && !byState[S.cf.state]) states.push([S.cf.state, CCI_STATES[S.cf.state] || S.cf.state]);
    S.cf.state = syncSelect($('cf-state'), states, S.cf.state);
    var cls = [['', '全部']].concat(clRows.map(function (r) { return [r.key, r.label]; }));
    S.cf.cluster = syncSelect($('cf-cluster'), cls, S.cf.cluster);
    $('cf-mine').disabled = !snap.config.user_name;

    var shown = apps.filter(cciMatches);
    $('cci-count').textContent = !have ? '' : shown.length === apps.length ? String(apps.length) : shown.length + ' / ' + apps.length;
    cciTable().o.emptyTitle = noData || (apps.length ? '没有符合条件的应用' : '没有 CCI 应用');
    cciTable().o.emptyText = !have && src.ok === false && src.error ? src.error : null;
    cciTable().update(shown);
  }

  // =============================================================== storage

  function renderStorage() {
    renderAfs();
    renderAoss();
  }

  function renderAfs() {
    var snap = S.snap;
    var host = $('afs-main');
    var afs = snap.afs;
    var src = snap.sources.afs || {};
    clear(host);
    if (snap.setup_required) { setupCallout(host); return; }
    if (!afs) {
      var toSettings = true;
      if (src.enabled === false) {
        Charts.empty(host, '还没有 AFS 存储数据',
          '在设置里填写 AFS 卷 ID 和目录；留空时面板会从你的任务挂载信息里自动识别（需要先设置账号名，并且你有挂载了 AFS 的任务）。');
      } else if (src.ok === false) {
        Charts.empty(host, 'AFS 存储获取失败', '可以在设置里检查 AFS 卷 ID 和目录，面板会按轮询间隔自动重试。');
        if (src.error) {
          host.appendChild(el('div', { 'class': 'alert lv-error' }, stIcon('error', '错误'), el('div', null, '获取失败：' + src.error)));
        }
      } else if (!src.updated_at) {
        Charts.empty(host, '正在获取 AFS 用量…', '第一次查询可能需要十几秒。');
        toSettings = false;
      } else {
        var cfg = S.config || {};
        var dir = cfg.afs_dir || ('/' + (cfg.user_name || snap.config.user_name || ''));
        Charts.empty(host, '没有找到这个目录的配额', '卷里没有找到目录 ' + dir + ' 的配额，请在设置里检查 AFS 目录。');
      }
      if (toSettings) {
        host.appendChild(el('div', { style: { 'text-align': 'center' } },
          el('button', { type: 'button', 'class': 'btn', onclick: function () { goTab('settings'); } }, '去设置')));
      }
      fill($('afs-trend'));
      return;
    }
    var pct = afs.used_pct;
    var warnPct = S.config && S.config.notify ? S.config.notify.afs_warn_pct : 90;
    var level = isNum(pct) && pct >= Math.max(warnPct, 97) ? 'error' : isNum(pct) && pct >= warnPct ? 'warn' : '';
    var left = el('div');
    left.appendChild(el('div', { 'class': 'kpi-label' }, '已用 / 配额'));
    left.appendChild(el('div', { 'class': 'afs-big' }, afs.used_text || fmtBytes(afs.used_bytes),
      el('span', { 'class': 'kpi-unit' }, ' / ' + (afs.quota_text || fmtBytes(afs.quota_bytes)) + (isNum(pct) ? '（' + fmtNum(pct, 1) + '%）' : ''))));
    var meterWrap = el('div', { 'class': 'afs-meter' });
    meterWrap.appendChild(Charts.meter({
      value: isNum(pct) ? pct : 0, max: 100, level: level,
      ariaLabel: 'AFS 用量', valueText: isNum(pct) ? fmtNum(pct, 1) + '%' : '未知'
    }));
    var meterBox = meterWrap.firstChild;
    meterBox.appendChild(el('span', { 'class': 'meter-mark', style: { left: warnPct + '%' }, 'aria-hidden': 'true' }));
    meterWrap.appendChild(el('div', { 'class': 'afs-scale' }, el('span', null, '0'),
      el('span', { 'class': 'afs-warn-label ' + (warnPct >= 50 ? 'is-before' : 'is-after'), style: { left: warnPct + '%' } }, '告警线 ' + warnPct + '%'),
      el('span', null, afs.quota_text || '')));
    left.appendChild(meterWrap);
    if (level) {
      left.appendChild(el('div', { 'class': 'st' }, stIcon(level === 'error' ? 'error' : 'warn', '警告'),
        '用量已超过 ' + warnPct + '%，注意清理。'));
    }
    var remain = isNum(afs.quota_bytes) && isNum(afs.used_bytes) ? Math.max(0, afs.quota_bytes - afs.used_bytes) : null;
    left.appendChild(el('p', { 'class': 'note' }, '剩余约 ' + fmtCoarseBytes(remain, afs.quota_bytes) +
      '。sco 返回的容量只精确到 0.1 TB（约 100 GB），所以增速和写满时间是粗略估计，样本越久越准。'));

    var growth = afs.growth_bytes_per_day;
    var growthText = isNum(growth) ? (growth >= 0 ? '+' : '−') + fmtBytes(Math.abs(growth)) + ' / 天' : '数据不足（需要 6 小时以上的样本）';
    var fullText;
    if (isNum(afs.days_to_full)) {
      fullText = '约 ' + fmtNum(afs.days_to_full, afs.days_to_full < 10 ? 1 : 0) + ' 天后（' +
        fmtTime(nowSec() + afs.days_to_full * 86400).slice(0, 5) + ' 前后）';
    } else if (isNum(growth) && growth <= 0) {
      fullText = '用量没有增长';
    } else {
      fullText = '—';
    }
    var right = kvList([
      ['目录', el('span', { 'class': 'mono' }, afs.dir || '—')],
      ['卷 ID', el('span', { 'class': 'mono' }, afs.volume_id || '—')],
      ['文件数', fmtInt(afs.used_files) + ' / ' + (isNum(afs.files_quota) ? fmtInt(afs.files_quota) : '不限')],
      ['状态', afs.state || '—'],
      ['近期增速', growthText],
      ['预计写满', fullText],
      ['数据更新', isNum(src.updated_at) ? fmtAgo(src.updated_at) + '（每 ' + Math.round((S.config ? S.config.afs_poll_seconds : 300) / 60) + ' 分钟一次）' : '—']
    ]);
    host.appendChild(el('div', { 'class': 'afs-grid' }, left, right));
    if (src.ok === false && src.error) {
      host.appendChild(el('div', { 'class': 'alert lv-error' }, stIcon('error', '错误'), el('div', null, '最近一次获取失败，显示的是上次的值：' + src.error)));
    }
    renderAfsTrend();
  }

  function renderAfsTrend() {
    var host = $('afs-trend');
    var h = S.afsHist;
    if (!h) { fill(host, el('div', { 'class': 'loading' }, '正在加载…')); return; }
    var pts = (h.points || []).filter(function (p) { return isNum(p.afs_used); });
    var t1 = nowSec(), t0 = t1 - h.hours * 3600;
    var note = '';
    if (pts.length && pts[0].t > t0 + 86400) {
      // Less than the full window recorded so far: fit the axis to the data.
      t0 = Math.max(t0, pts[0].t - 1800);
      note = '本机从 ' + fmtTime(pts[0].t) + ' 开始记录用量，还不满 7 天。';
    }
    $('afs-note').textContent = note;
    Charts.line(host, {
      times: pts.map(function (p) { return p.t; }),
      domain: [t0, t1],
      height: 200,
      series: [{ label: '已用', color: 'var(--s1)', area: true, values: pts.map(function (p) { return p.afs_used / TB; }) }],
      yFmt: function (v) { return fmtNum(v, 2) + ' TB'; },
      yAxisFmt: function (v) { return fmtNum(v, 1) + ' TB'; },
      emptyTitle: '还没有用量历史',
      emptyText: '面板每隔几分钟记录一次，运行一段时间后会出现曲线。',
      ariaLabel: 'AFS 已用容量趋势（TB）',
      gapSeconds: 3 * 3600
    });
    var step = Math.max(1, Math.ceil(pts.length / 60));
    var rows = [];
    for (var i = pts.length - 1; i >= 0; i -= step) rows.push([fmtTime(pts[i].t), fmtBytes(pts[i].afs_used)]);
    fill($('afs-table'), Charts.dataTable([{ label: '时间' }, { label: '已用', num: true }], rows));
  }


  // ------------------------------------------------------------------ AOSS

  /* Relative times in the AOSS cards are kept current by tick() (refreshAgo), so the cards
   * themselves are only rebuilt when their data changes: an open folder table stays open. */
  function agoSpan(t, suffix) {
    return el('span', { 'data-ago': String(t), 'data-ago-suffix': suffix || null, title: fmtTimeFull(t) },
      fmtAgo(t) + (suffix || ''));
  }

  /* ``text`` as one POSIX shell word (the chmod hint is shown only on macOS and Linux). */
  function shellQuote(text) {
    return "'" + String(text).replace(/'/g, "'\\''") + "'";
  }

  function aossSig(a) {
    // The history counts by its newest point only: refetching the same points rebuilds nothing.
    var h = S.aossHist, hist = h ? {} : null;
    if (h) Object.keys(h.buckets || {}).forEach(function (k) {
      var pts = h.buckets[k] || [];
      hist[k] = [pts.length, pts.length ? pts[pts.length - 1].t : null];
    });
    return JSON.stringify([a, hist, S.aossScanning]);
  }

  function renderAoss() {
    var a = S.snap.aoss;
    var host = $('aoss-status');
    var list = $('aoss-buckets');
    if (!a) { clear(host); clear(list); S.aossSig = null; return; }
    var sig = aossSig(a);
    if (sig === S.aossSig && host.firstChild) { updateAossButton(); return; }
    S.aossSig = sig;
    var focused = document.activeElement && document.activeElement.id === 'btn-aoss-scan';
    clear(host);
    clear(list);
    var head = el('div', { 'class': 'card-head' }, el('h3', null, '扫描'));
    host.appendChild(head);
    var cred = a.credentials || {};
    var keyCmd = cred.key_command || 'python3 -m scpanel aoss-key';
    if (!a.enabled || !a.buckets.length) {
      Charts.empty(host, a.enabled ? '还没有填写要扫描的存储桶' : 'AOSS 对象存储扫描没有打开',
        '在设置里打开“启用 AOSS 扫描”、填写存储桶，再在终端运行 ' + keyCmd + ' 写入 AccessKey' +
        '（输入时不显示）。面板只读地列举桶里的对象，按顶层文件夹统计大小和对象数。');
      host.appendChild(el('div', { style: { 'text-align': 'center' } },
        el('button', { type: 'button', 'class': 'btn', onclick: function () { goTab('settings'); } }, '去设置')));
      return;
    }
    head.appendChild(el('button', { type: 'button', 'class': 'btn', id: 'btn-aoss-scan', 'aria-disabled': 'false', onclick: aossScanNow }, '立即扫描'));
    var lines = [];
    if (a.running || S.aossScanning) {
      lines.push(el('div', { 'class': 'st' }, stIcon('info', '进行中'), '正在扫描…桶里的对象多时需要一两分钟。'));
    }
    var next = isNum(a.next_scan_at) && !a.running
      ? (a.next_scan_at <= nowSec() + 5 ? '下一次马上开始' : '下一次约 ' + fmtClock(a.next_scan_at))
      : null;
    lines.push(el('div', { 'class': 'muted' }, joinSep([next, '每 ' + fmtSec(a.poll_seconds) + ' 扫描一次',
      '每个桶最多 ' + fmtInt(a.max_pages) + ' 页（' + fmtInt(a.max_pages * a.page_keys) + ' 个对象）',
      '本月本机已发出 ' + fmtInt(a.requests_month.requests) + ' 次请求'])));
    host.appendChild(el('div', { 'class': 'aoss-lines' }, lines));
    var credText;
    if (cred.demo) credText = '演示模式，不需要凭据';
    else if (!cred.exists) credText = el('span', null, stIcon('warn', '警告'), '没有找到 ', el('span', { 'class': 'mono' }, cred.path || '—'),
      '。请在终端运行 ', el('span', { 'class': 'code' }, keyCmd), ' 写入 AccessKey。');
    else if (!cred.readable) credText = el('span', null, stIcon('error', '错误'), el('span', { 'class': 'mono' }, cred.path), ' 无法读取（权限不够？）');
    else credText = el('span', null, el('span', { 'class': 'mono' }, cred.path), '（profile ' + cred.profile + '，只读取、不显示内容）');
    host.appendChild(kvList([
      ['地址', el('span', null, el('span', { 'class': 'mono' }, a.endpoint), a.internal ? '（内网地址，只能在平台内使用）' : '',
        a.path_style ? '（路径方式）' : '')],
      ['凭据文件', credText]
    ]));
    if (cred.exists && cred.private === false) {
      host.appendChild(el('div', { 'class': 'alert aoss-bound' }, stIcon('warn', '警告'), el('div', null,
        '同组或其他用户也能读这个凭据文件，建议运行 ', el('span', { 'class': 'code' }, 'chmod 600 ' + shellQuote(cred.path)), ' 收紧权限。')));
    }
    host.appendChild(el('p', { 'class': 'note' }, '每次扫描都要逐页列出桶里的对象（每页 1000 个），请求次数计入租户每月的请求额度，' +
      '所以默认 30 分钟才扫描一次；“立即扫描”至少隔 ' + (a.manual_min_interval || 60) + ' 秒才能再按一次。'));
    a.buckets.forEach(function (b, i) { list.appendChild(aossBucketCard(b, a, i)); });
    updateAossButton();
    if (focused) $('btn-aoss-scan').focus({ preventScroll: true });
  }

  function aossStateTag(b) {
    if (b.state === 'running') return el('span', { 'class': 'tag' }, b.elsewhere ? '另一份面板正在扫描' : '扫描中');
    if (b.state === 'error') return el('span', { 'class': 'tag tag-warn' }, '最近一次失败');
    if (b.state === 'ok' && b.stale) return el('span', { 'class': 'tag tag-warn' }, '数据较旧');
    if (b.state === 'ok' && b.scan && b.scan.truncated) return el('span', { 'class': 'tag tag-warn' }, '没列完（下限）');
    if (b.state === 'ok') return el('span', { 'class': 'tag' }, '正常');
    return el('span', { 'class': 'tag' }, '等待扫描');
  }

  function folderLabel(name) { return name ? name : '（直接放在这一层的文件）'; }

  function aossBucketCard(b, a, i) {
    var card = el('div', { 'class': 'card aoss-bucket', 'data-spec': b.spec });
    card.appendChild(el('div', { 'class': 'card-head' }, el('h3', null, el('span', { 'class': 'mono' }, b.spec)), aossStateTag(b)));
    var s = b.scan;
    if (b.error) {
      var e = b.error;
      card.appendChild(el('div', { 'class': 'alert' + (s ? '' : ' lv-error') }, stIcon(s ? 'warn' : 'error', '错误'),
        el('div', null,
          el('div', { 'class': 'alert-title' }, (s ? '最近一次扫描失败：' : '扫描失败：') + (e.label || e.kind) +
            (e.code ? '（' + e.code + '）' : e.status ? '（HTTP ' + e.status + '）' : ''),
            isNum(e.at) ? el('span', { 'class': 'muted small' }, ' · ', agoSpan(e.at)) : null),
          el('div', { 'class': 'alert-body' }, e.hint || ''),
          s ? el('div', { 'class': 'alert-body muted' }, '下面是 ' + fmtTime(s.finished_at) + ' 那次成功扫描的结果。') : null)));
    }
    if (!s) {
      if (b.state === 'running') card.appendChild(el('div', { 'class': 'loading' }, '正在扫描…'));
      else if (!b.error) card.appendChild(el('div', { 'class': 'muted' }, '还没有扫描过，马上开始。'));
      return card;
    }
    var left = el('div');
    left.appendChild(el('div', { 'class': 'kpi-label' }, s.truncated ? '总量（下限）' : '总量'));
    left.appendChild(el('div', { 'class': 'afs-big' }, (s.truncated ? '至少 ' : '') + fmtBytes(s.total_bytes),
      el('span', { 'class': 'kpi-unit' }, ' · ' + (s.truncated ? '至少 ' : '') + fmtInt(s.objects) + ' 个对象')));
    if (s.truncated) {
      left.appendChild(el('div', { 'class': 'alert aoss-bound' }, stIcon('warn', '提示'), el('div', null,
        '列到每次扫描的上限（' + fmtInt(s.max_pages) + ' 页，' + fmtInt(s.max_pages * a.page_keys) + ' 个对象）还没列完，' +
        '总量和各文件夹的数字都只是下限。可以在设置里调大“AOSS 每次最多页数”，每次扫描的请求次数也会跟着增加。')));
    }
    var growth = s.growth_bytes_per_day;
    var growthText = isNum(growth) ? (growth >= 0 ? '+' : '−') + fmtBytes(Math.abs(growth)) + ' / 天'
      : s.truncated ? '扫描没列完时不估计' : '数据不足（需要 6 小时以上的完整扫描）';
    left.appendChild(kvList([
      b.prefix ? ['扫描范围', el('span', { 'class': 'mono' }, b.prefix)] : null,
      ['上次成功扫描', el('span', null, fmtTime(s.finished_at) + '（', agoSpan(s.finished_at), '）')],
      ['用时', isNum(s.duration_s) ? (s.duration_s < 60 ? fmtNum(s.duration_s, 1) + ' 秒' : fmtSec(s.duration_s)) : '—'],
      ['请求', fmtInt(s.requests) + ' 次（' + fmtInt(s.pages) + ' 页）'],
      ['文件夹', fmtInt(s.folders_total) + ' 个' + (s.folders_total > s.folders.length ? '，下面列出最大的 ' + s.folders.length + ' 个' : '')],
      ['近期增速', growthText]
    ]));
    var right = el('div');
    right.appendChild(el('div', { 'class': 'sub-title' }, '按文件夹'));
    var bars = el('div', { 'class': 'chart' });
    right.appendChild(bars);
    card.appendChild(el('div', { 'class': 'afs-grid' }, left, right));
    var total = s.total_bytes || 0;
    function share(v) {
      if (!(total > 0)) return '—';
      var pct = 100 * v / total;
      return pct > 0 && pct < 0.05 ? '<0.1%' : fmtNum(pct, 1) + '%';
    }
    var rows = s.folders.slice(0, 12).map(function (f) {
      return { label: folderLabel(f.name), values: [f.bytes], tip: [{ label: '对象', value: fmtInt(f.objects) }, { label: '占比', value: share(f.bytes) }] };
    });
    var hidden = s.folders.slice(12).reduce(function (acc, f) { acc.bytes += f.bytes; acc.objects += f.objects; acc.n++; return acc; },
      { bytes: s.other ? s.other.bytes : 0, objects: s.other ? s.other.objects : 0, n: s.other ? s.other.folders : 0 });
    if (hidden.n) rows.push({ label: '其他 ' + fmtInt(hidden.n) + ' 个文件夹', values: [hidden.bytes], tip: [{ label: '对象', value: fmtInt(hidden.objects) }] });
    Charts.hbars(bars, {
      series: [{ label: '大小', color: 'var(--s1)' }], rows: rows, fmt: fmtBytes,
      ariaLabel: b.spec + ' 各文件夹的大小', emptyTitle: '桶是空的', emptyText: '这次扫描没有列出任何对象。'
    });
    var tableRows = s.folders.map(function (f) { return [folderLabel(f.name), fmtBytes(f.bytes), fmtInt(f.objects), share(f.bytes)]; });
    if (s.other) tableRows.push(['其他 ' + fmtInt(s.other.folders) + ' 个文件夹', fmtBytes(s.other.bytes), fmtInt(s.other.objects), share(s.other.bytes)]);
    var det = el('details', { 'class': 'tableview', open: S.aossOpen[b.spec] ? true : null }, el('summary', null, '查看全部文件夹'),
      Charts.dataTable([{ label: '文件夹' }, { label: '大小', num: true }, { label: '对象数', num: true }, { label: '占比', num: true }], tableRows));
    det.addEventListener('toggle', function () { S.aossOpen[b.spec] = det.open; });
    card.appendChild(det);
    var trend = el('div', { 'class': 'chart', id: 'aoss-trend-' + i });
    card.appendChild(el('div', { 'class': 'sub-title' }, '总量趋势（近 7 天）'));
    card.appendChild(trend);
    renderAossTrend(trend, b);
    return card;
  }

  function renderAossTrend(host, b) {
    var h = S.aossHist;
    if (!h) { fill(host, el('div', { 'class': 'loading' }, '正在加载…')); return; }
    var pts = (h.buckets && h.buckets[b.spec]) || [];
    var t1 = nowSec(), t0 = t1 - h.hours * 3600;
    if (pts.length && pts[0].t > t0 + 86400) t0 = Math.max(t0, pts[0].t - 1800);
    var max = Math.max.apply(null, pts.map(function (p) { return p.bytes || 0; }).concat([0]));
    var unit = max >= TB ? [TB, 'TB'] : [Math.pow(1024, 3), 'GB'];
    var capped = pts.some(function (p) { return p.truncated; });
    Charts.line(host, {
      times: pts.map(function (p) { return p.t; }),
      domain: [t0, t1],
      height: 150,
      series: [{ label: capped ? '总量（含下限）' : '总量', color: 'var(--s1)', area: true,
        values: pts.map(function (p) { return p.bytes / unit[0]; }) }],
      yFmt: function (v) { return fmtNum(v, 2) + ' ' + unit[1]; },
      yAxisFmt: function (v) { return fmtNum(v, 1) + ' ' + unit[1]; },
      emptyTitle: '还没有扫描历史',
      emptyText: '每次成功扫描记一个点，运行一段时间后会出现曲线。',
      ariaLabel: b.spec + ' 总量趋势（' + unit[1] + '）',
      gapSeconds: Math.max(3 * 3600, 3 * ((S.snap.aoss && S.snap.aoss.poll_seconds) || 1800))
    });
  }

  function aossWait() {
    var a = S.snap && S.snap.aoss;
    var ready = Math.max(S.aossReadyLocal || 0, a && isNum(a.manual_ready_at) ? a.manual_ready_at : 0);
    return Math.max(0, Math.ceil(ready - nowSec()));
  }

  function aossBlocked() {
    var a = (S.snap && S.snap.aoss) || {};
    return S.aossScanning || !!a.running || aossWait() > 0;
  }

  function updateAossButton() {
    var btn = $('btn-aoss-scan');
    if (!btn) return;
    var a = (S.snap && S.snap.aoss) || {};
    var wait = aossWait();
    var busy = S.aossScanning || !!a.running;
    btn.setAttribute('aria-disabled', busy || wait > 0 ? 'true' : 'false');
    btn.textContent = busy ? '扫描中…' : wait > 0 ? '立即扫描（' + wait + ' 秒后可用）' : '立即扫描';
  }

  function aossScanNow() {
    if (aossBlocked()) return;
    S.aossScanning = true;
    updateAossButton();
    api('/api/aoss/scan', { method: 'POST' }).then(function (d) {
      toast(d.started ? '已开始扫描，桶里的对象多时需要一两分钟' : '已经在扫描了');
      S.aossReadyLocal = nowSec() + ((S.snap.aoss && S.snap.aoss.manual_min_interval) || 60);
    }, function (e) {
      if (e.data && isNum(e.data.retry_after)) S.aossReadyLocal = nowSec() + e.data.retry_after;
      toast('现在不能扫描：' + e.message, true);
    }).then(function () {
      S.aossScanning = false;
      setTimeout(function () { loadSnapshot(true); loadAossHistory(true); }, 1500);
    });
  }

  // ================================================================ events

  /* Merge events by id; returns the ones not seen before. */
  function mergeEvents(list) {
    var added = [];
    (list || []).forEach(function (e) {
      if (!e || !isNum(e.id)) return;
      if (!S.events[e.id]) added.push(e);
      S.events[e.id] = e;
    });
    return added;
  }

  function maxEventId() {
    var ids = Object.keys(S.events).map(Number);
    return ids.length ? Math.max.apply(null, ids) : 0;
  }

  function renderEvents() {
    var list = Object.keys(S.events).map(function (k) { return S.events[k]; });
    list.sort(function (a, b) { return b.id - a.id; });
    var kinds = {};
    list.forEach(function (e) { kinds[e.kind] = 1; });
    var opts = [['', '全部']].concat(Object.keys(kinds).sort().map(function (k) { return [k, KINDS[k] || k]; }));
    S.ui.evKind = syncSelect($('ev-kind'), opts, S.ui.evKind);
    var shown = list.filter(function (e) {
      return (!S.ui.evLevel || e.level === S.ui.evLevel) && (!S.ui.evKind || e.kind === S.ui.evKind);
    });
    var host = $('event-list');
    clear(host);
    if (!shown.length) {
      var li = el('li');
      Charts.empty(li, list.length ? '没有符合条件的事件' : '还没有事件',
        list.length ? null : '你的任务开跑、完成、失败，排队过久、存储将满、标准卡空闲等情况都会记在这里。');
      host.appendChild(li);
      return;
    }
    shown.slice(0, 300).forEach(function (e) {
      var level = e.level === 'error' ? 'error' : e.level === 'warn' ? 'warn' : 'info';
      host.appendChild(el('li', { 'class': 'event lv-' + level },
        stIcon(level),
        el('div', null,
          el('span', { 'class': 'event-title' }, e.title || KINDS[e.kind] || e.kind),
          el('span', { 'class': 'event-level' }, (LEVELS[e.level] || e.level) + ' · ' + (KINDS[e.kind] || e.kind))),
        el('div', { 'class': 'event-time', title: fmtTimeFull(e.t) }, fmtTime(e.t), el('br'), el('span', { 'class': 'small' }, fmtAgo(e.t))),
        e.body ? el('div', { 'class': 'event-body' }, e.body) : null,
        e.job ? el('div', { 'class': 'event-actions' },
          el('button', { type: 'button', 'class': 'btn-link', onclick: function () { openJob(e.job); } }, '查看任务 ' + e.job)) : null));
    });
    if (shown.length > 300) host.appendChild(el('li', { 'class': 'note' }, '只显示最近 300 条。'));
  }

  // ============================================================== settings

  var NAME_RE = /^[A-Za-z0-9._\/-]*$/;
  var UUID_RE = /^[0-9A-Fa-f-]*$/;
  var PROFILE_RE = /^(?:[A-Za-z0-9][A-Za-z0-9._-]*)?$/;
  var AOSS_PROFILE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
  var REGION_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
  var ENDPOINT_RE = /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+(?::\d{1,5})?\/?$/;
  var BUCKET_RE = /^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/;
  var CONTROL_RE = /[\x00-\x1f\x7f-\x9f]/;

  var FIELD_GROUPS = [
    {
      title: '连接', items: [
        { key: 'workspace', label: '工作空间名称', type: 'text', re: NAME_RE, max: 128, required: true, placeholder: '例如 my-workspace',
          help: '大装置控制台里的工作空间名（workspace name），即 sco 的 --workspace-name。' },
        { key: 'user_name', label: '我的账号名', type: 'text', re: NAME_RE, max: 128, placeholder: '你的子账号用户名',
          help: '用来区分“我的”任务、计算标准卡占用和发提醒。留空时只显示全空间数据。' },
        { key: 'sco_path', label: 'sco 路径', type: 'text', max: 1024, placeholder: '留空自动查找',
          help: '留空时依次查找：环境变量 SCO_PATH、~/.sco/bin/sco、PATH 里的 sco。' },
        { key: 'profile', label: 'sco 配置名（profile）', type: 'text', re: PROFILE_RE, max: 64, placeholder: '一般留空',
          help: '使用 sco 的非默认 profile 时才需要填写。' }
      ]
    },
    {
      title: 'AFS 存储', items: [
        { key: 'afs_volume_id', label: 'AFS 卷 ID', type: 'text', re: UUID_RE, max: 64, placeholder: '留空自动识别',
          help: '留空时会从你的任务挂载信息里自动识别。' },
        { key: 'afs_dir', label: 'AFS 目录', type: 'text', re: NAME_RE, max: 128, placeholder: '留空用 /<账号名>',
          help: '要查看配额的目录，留空时用 /<账号名>。' }
      ]
    },
    {
      title: '采集与显示', items: [
        { key: 'poll_seconds', label: '任务轮询间隔', type: 'int', min: 15, max: 600, unit: '秒', help: '每轮调用 sco 拉取活跃任务和新任务，一次约 2 秒。' },
        { key: 'cci_poll_seconds', label: 'CCI 轮询间隔', type: 'int', min: 30, max: 3600, unit: '秒' },
        { key: 'afs_poll_seconds', label: 'AFS 轮询间隔', type: 'int', min: 60, max: 86400, unit: '秒' },
        { key: 'history_hours', label: '历史窗口', type: 'int', min: 1, max: 72, unit: '小时', help: '“近期结束”任务的时间窗口。第一次启动时，后台会回填最近 max(24, 本值) + 24 小时内提交的任务。' },
        { key: 'retention_days', label: '数据保留', type: 'int', min: 1, max: 90, unit: '天', help: '本机数据库保留多久的历史。' },
        { key: 'reserved_quota_gpus', label: '标准卡配额', type: 'int', min: 0, max: 1024, unit: '卡', help: '你账号的标准（RESERVED）卡数，用于“标准卡占用”和空闲提醒；0 表示不关心。' },
        { key: 'ui_refresh_seconds', label: '界面刷新间隔', type: 'int', min: 2, max: 600, unit: '秒', help: '页面多久向本机后端取一次最新快照（不会额外调用 sco）。' },
        { key: 'port', label: '端口', type: 'int', min: 0, max: 65535,
          help: '命令行 serve 的默认端口，下次启动时生效；macOS 应用每次使用随机端口，不受此项影响。' },
        { key: 'show_other_users', label: '显示其他成员', type: 'bool', help: '关闭后“成员”页只显示你自己。' }
      ]
    },
    {
      title: '显卡采样', items: [
        { key: 'gpu.enabled', label: '启用显卡采样', type: 'bool',
          help: '对你自己的在跑节点执行只读 exec（sco acp jobs exec），在容器里运行一条固定的 nvidia-smi 查询，得到每张卡的利用率、显存、温度和功耗。关闭后节点构成照常显示。' },
        { key: 'gpu.interval_seconds', label: '显卡采样间隔', type: 'int', min: 120, max: 86400, unit: '秒', help: '两轮采样开始之间至少隔多久，最少 120 秒；一轮比半个间隔长时，下一轮在它结束半个间隔后才开始。' },
        { key: 'gpu.concurrency', label: '显卡采样并发数', type: 'int', min: 1, max: 6, unit: '个', help: '同时进行的 exec 个数，最多 6 个。' },
        { key: 'gpu.timeout_seconds', label: '显卡采样单次超时', type: 'int', min: 20, max: 300, unit: '秒', help: '一个节点的 exec 超过这个时间就放弃，记为超时。一次正常的采样约 12 秒，其中约 6 秒是登录。' },
        { key: 'gpu.max_nodes', label: '每轮最多采样节点数', type: 'int', min: 1, max: 1000, unit: '个', help: '节点比这个多时，没轮到的留到下一轮，最久没采的先采。每轮调用 get-workers 的次数也不超过它。' },
        { key: 'notify.gpu_idle', label: '显卡可能空闲时发系统通知', type: 'bool', help: '默认关闭：只在总览的告警和“节点与显卡”页里提示。' }
      ]
    },
    {
      title: 'AOSS 对象存储', items: [
        { key: 'aoss.enabled', label: '启用 AOSS 扫描', type: 'bool',
          help: '用 S3 接口（ListObjectsV2）只读地列出下面这些桶里的对象，按顶层文件夹统计大小和对象数。AccessKey 请在终端运行 aoss-key 命令写入（存储页会显示这台电脑上该用的完整命令），面板只读取、不显示。' },
        { key: 'aoss.buckets', label: 'AOSS 存储桶', type: 'list', max: 8, placeholder: '例如 my-bucket, my-bucket/my-project',
          help: '多个用逗号分开，最多 8 个。写成“桶名/文件夹”时只扫描这个文件夹，并按它下面的子文件夹统计；文件夹名里可以有空格。' },
        { key: 'aoss.endpoint', label: 'AOSS 地址', type: 'text', re: ENDPOINT_RE, max: 300, required: true, placeholder: 'https://aoss.cn-sh-01b.sensecoreapi-oss.cn',
          help: '公网地址是 https://aoss.cn-sh-01b.sensecoreapi-oss.cn；aoss-internal 开头的内网地址只能在平台内使用。这里只接受 sensecoreapi-oss.cn 下的 https 地址。' },
        { key: 'aoss.region', label: 'AOSS 区域', type: 'text', re: REGION_RE, max: 32, required: true, placeholder: 'cn-sh-01b',
          help: '签名里用的区域名。AOSS 接受任意值，一般填 cn-sh-01b。' },
        { key: 'aoss.path_style', label: '用路径方式访问桶', type: 'bool',
          help: '默认用 https://<桶名>.<地址> 访问；打开后改用 https://<地址>/<桶名>。桶名里有点（.）时总是用路径方式。' },
        { key: 'aoss.credentials_file', label: 'AOSS 凭据文件', type: 'text', max: 1024, placeholder: '留空用数据目录里的 aoss_credentials',
          help: 'AWS 凭据文件格式。留空时用数据目录里的 aoss_credentials，aoss-key 命令默认写到这里。' },
        { key: 'aoss.profile', label: 'AOSS profile 名', type: 'text', re: AOSS_PROFILE_RE, max: 64, required: true, placeholder: 'default',
          help: '用凭据文件里的哪一节，默认 default。' },
        { key: 'aoss.poll_seconds', label: 'AOSS 扫描间隔', type: 'int', min: 300, max: 86400, unit: '秒',
          help: '每次扫描都要逐页列出桶里的对象，请求次数计入租户每月的请求额度，所以默认 1800 秒（30 分钟），最少 300 秒。' },
        { key: 'aoss.max_pages', label: 'AOSS 每次最多页数', type: 'int', min: 1, max: 1000, unit: '页',
          help: '每页 1000 个对象，也就是一次请求。列到上限还没列完时，总量显示为“至少”。' }
      ]
    },
    {
      title: '通知', items: [
        { key: 'notify.enabled', label: '启用系统通知', type: 'bool', help: '只针对你自己的任务和资源。事件页始终会记录。' },
        { key: 'notify.job_running', label: '任务开始运行时通知', type: 'bool' },
        { key: 'notify.job_finished', label: '任务完成或停止时通知', type: 'bool' },
        { key: 'notify.job_failed', label: '任务失败时通知', type: 'bool' },
        { key: 'notify.queue_long_minutes', label: '排队过久阈值', type: 'int', min: 0, max: 10080, unit: '分钟', help: '我的任务排队超过这个时间时提醒；0 表示不提醒。' },
        { key: 'notify.afs_warn_pct', label: 'AFS 告警阈值', type: 'int', min: 1, max: 100, unit: '%', help: '用量达到这个比例时提醒一次，回落 5 个百分点后复位。' },
        { key: 'notify.reserved_idle_minutes', label: '标准卡空闲阈值', type: 'int', min: 0, max: 1440, unit: '分钟', help: '标准卡空着超过这个时间时提醒一次。' },
        { key: 'notify.source_error_cycles', label: '数据源失败轮数', type: 'int', min: 1, max: 100, unit: '轮', help: '某个数据源连续失败这么多轮才提醒。' }
      ]
    }
  ];

  var ALL_FIELDS = [];
  FIELD_GROUPS.forEach(function (g) { g.items.forEach(function (f) { ALL_FIELDS.push(f); }); });
  function fieldDef(key) { return ALL_FIELDS.filter(function (f) { return f.key === key; })[0]; }

  function cfgGet(cfg, key) {
    if (!cfg) return undefined;
    var parts = key.split('.');
    return parts.length === 2 ? (cfg[parts[0]] || {})[parts[1]] : cfg[key];
  }

  /* "bucket" or "bucket/folder/": the folder part always ends with one slash, as the backend
   * stores it, so an unchanged list compares equal. Returns null when the name is not valid. */
  function normalizeBucketSpec(text) {
    var i = text.indexOf('/');
    var bucket = i < 0 ? text : text.slice(0, i);
    var rest = i < 0 ? '' : text.slice(i + 1);
    if (!BUCKET_RE.test(bucket) || /\.\.|\.-|-\./.test(bucket)) return null;
    if (rest.length > 512 || CONTROL_RE.test(rest) || rest.indexOf('\\') >= 0) return null;
    var parts = rest.split('/').filter(function (p) { return p; });
    if (parts.some(function (p) { return p === '.' || p === '..'; })) return null;
    return bucket + (parts.length ? '/' + parts.join('/') + '/' : '');
  }

  /* Items of a list field: separated by commas (also full-width ones) or line breaks, never
   * by spaces, which a folder name may contain. */
  function listItems(raw) {
    if (Array.isArray(raw)) return raw.slice();
    return String(raw || '').split(/[,，\r\n]+/).map(function (v) { return v.trim(); }).filter(function (v) { return v; });
  }

  /* How a list setting is shown in its text field. */
  function listText(v) {
    return (v || []).join(', ');
  }

  function validateField(f, raw) {
    if (f.type === 'bool') return { value: !!raw };
    if (f.type === 'list') {
      var out = [];
      var items = listItems(raw);
      for (var k = 0; k < items.length; k++) {
        var spec = normalizeBucketSpec(items[k]);
        if (spec === null) {
          return { error: f.label + '“' + items[k].slice(0, 64) + '”不是合法的桶名：3 到 63 个小写字母、数字、点或短横线，以字母或数字开头和结尾' +
            (/\s/.test(items[k].split('/')[0]) ? '；多个桶请用逗号分开' : '') };
        }
        if (out.indexOf(spec) < 0) out.push(spec);
      }
      if (out.length > f.max) return { error: f.label + '最多 ' + f.max + ' 个' };
      return { value: out };
    }
    if (f.type === 'int') {
      var s = String(raw).trim();
      if (!/^-?\d+$/.test(s)) return { error: f.label + '必须是整数' };
      var n = parseInt(s, 10);
      if (n < f.min || n > f.max) return { error: f.label + '必须在 ' + f.min + ' 到 ' + f.max + ' 之间' };
      return { value: n };
    }
    var v = String(raw || '').trim();
    if (f.required && !v) return { error: '请填写' + f.label };
    if (f.max && v.length > f.max) return { error: f.label + '太长了（最多 ' + f.max + ' 个字符）' };
    if (f.re === ENDPOINT_RE && !f.re.test(v)) {
      return { error: f.label + '必须是 https:// 开头、不带路径的地址，例如 https://aoss.cn-sh-01b.sensecoreapi-oss.cn' };
    }
    if (f.re && !f.re.test(v)) {
      var what = f.re === UUID_RE ? '十六进制数字和短横线' : f.re === PROFILE_RE || f.re === AOSS_PROFILE_RE ? '字母、数字和 . _ -（不能以符号开头）'
        : f.re === REGION_RE ? '小写字母、数字和短横线，例如 cn-sh-01b' : '字母、数字和 . _ / -';
      return { error: f.label + '只能包含' + what };
    }
    if (f.key === 'sco_path' && /[\r\n\0]/.test(v)) return { error: 'sco 路径含有非法字符' };
    if (f.key === 'aoss.credentials_file' && CONTROL_RE.test(v)) return { error: 'AOSS 凭据文件含有非法字符' };
    if (f.key === 'aoss.endpoint') v = v.replace(/\/$/, '').toLowerCase();
    return { value: v };
  }

  function buildField(f, prefix) {
    var id = (prefix || 'cfg-') + f.key.replace('.', '-');
    var input;
    if (f.type === 'bool') {
      input = el('input', { type: 'checkbox', id: id, 'data-key': f.key });
      return el('div', { 'class': 'field field-check', 'data-field': f.key },
        input,
        el('div', null,
          el('label', { 'for': id, 'class': 'field-label' }, f.label),
          f.help ? el('div', { 'class': 'field-help' }, f.help) : null,
          el('div', { 'class': 'field-err', id: id + '-err', role: 'alert' })));
    }
    input = el('input', {
      type: f.type === 'int' ? 'number' : 'text', id: id, 'data-key': f.key,
      placeholder: f.placeholder || null, min: f.type === 'int' ? f.min : null, max: f.type === 'int' ? f.max : null,
      step: f.type === 'int' ? 1 : null, inputmode: f.type === 'int' ? 'numeric' : f.re === ENDPOINT_RE ? 'url' : null,
      spellcheck: 'false', autocomplete: 'off', 'aria-describedby': id + '-help ' + id + '-err',
      required: f.required ? true : null
    });
    return el('div', { 'class': 'field', 'data-field': f.key },
      el('label', { 'for': id, 'class': 'field-label' }, f.label, f.required ? el('span', { 'class': 'muted' }, '（必填）') : null),
      el('div', { 'class': 'field-input' }, input, f.unit ? el('span', { 'class': 'field-unit' }, f.unit) : null),
      f.help ? el('div', { 'class': 'field-help', id: id + '-help' }, f.help) : null,
      el('div', { 'class': 'field-err', id: id + '-err', role: 'alert' }));
  }

  function setFieldValue(root, key, v) {
    var input = root.querySelector('[data-key="' + key + '"]');
    if (!input) return;
    if (input.type === 'checkbox') input.checked = !!v;
    else if (Array.isArray(v)) input.value = listText(v);
    else input.value = v === null || v === undefined ? '' : String(v);
  }

  /* Whether two setting values are the same (lists compare item by item). */
  function sameValue(a, b) {
    if (Array.isArray(a) || Array.isArray(b)) return JSON.stringify(a || []) === JSON.stringify(b || []);
    return a === b;
  }

  function readFieldValue(root, key) {
    var input = root.querySelector('[data-key="' + key + '"]');
    if (!input) return undefined;
    return input.type === 'checkbox' ? input.checked : input.value;
  }

  function setFieldError(root, key, msg) {
    var box = root.querySelector('[data-field="' + key + '"]');
    if (!box) return;
    box.classList.toggle('has-err', !!msg);
    var err = box.querySelector('.field-err');
    if (err) err.textContent = msg || '';
    var input = box.querySelector('input');
    if (input) {
      if (msg) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
    }
  }

  /* Validate the given keys in a form; returns {patch, errors, changed}. */
  function collectForm(root, keys, base) {
    var patch = {}, errors = [], changed = 0;
    keys.forEach(function (key) {
      var f = fieldDef(key);
      var raw = readFieldValue(root, key);
      // A list shown as it is stored stays as it is: splitting the text again could change
      // an item the settings page did not write (a folder with a comma in its name).
      if (f.type === 'list' && String(raw) === listText(cfgGet(base, key))) { setFieldError(root, key, ''); return; }
      var r = validateField(f, raw);
      setFieldError(root, key, r.error || '');
      if (r.error) { errors.push({ key: key, msg: r.error }); return; }
      if (sameValue(cfgGet(base, key), r.value)) return;
      changed++;
      var parts = key.split('.');
      if (parts.length === 2) {
        patch[parts[0]] = patch[parts[0]] || {};
        patch[parts[0]][parts[1]] = r.value;
      } else {
        patch[key] = r.value;
      }
    });
    return { patch: patch, errors: errors, changed: changed };
  }

  function mapServerError(root, msg, keys) {
    // Server messages start with the field label or key; point at that field.
    for (var i = 0; i < keys.length; i++) {
      var f = fieldDef(keys[i]);
      var bare = keys[i].split('.').pop();
      if (msg.indexOf(f.label) === 0 || msg.indexOf(bare + ' ') === 0 || msg.indexOf(bare) === 0 ||
          (f.label && msg.indexOf(f.label.replace(/（.*）/, '')) === 0)) {
        setFieldError(root, keys[i], msg);
        return keys[i];
      }
    }
    return null;
  }

  var settingsBuilt = false;
  var FORM_KEYS = ALL_FIELDS.map(function (f) { return f.key; });

  function buildSettings() {
    if (settingsBuilt) return;
    settingsBuilt = true;
    var host = $('cfg-fields');
    FIELD_GROUPS.forEach(function (g) {
      var fs = el('fieldset', null, el('legend', null, g.title));
      var grid = el('div', { 'class': 'fields' });
      g.items.forEach(function (f) { grid.appendChild(buildField(f, 'cfg-')); });
      fs.appendChild(grid);
      host.appendChild(fs);
    });
    var form = $('cfg-form');
    form.addEventListener('input', updateDirty);
    form.addEventListener('change', updateDirty);
    form.addEventListener('submit', function (e) { e.preventDefault(); saveSettings(); });
    $('cfg-revert').addEventListener('click', function () {
      populateSettings();
      showFormMsg('', false);
    });

    var exp = $('export-links');
    var whats = [['active', '活跃任务'], ['recent', '近期结束的任务'], ['users', '成员统计'], ['clusters', '集群统计']];
    whats.forEach(function (w) {
      exp.appendChild(el('span', null, w[1]));
      ['csv', 'json'].forEach(function (fmt) {
        exp.appendChild(el('a', { href: '/api/export?what=' + w[0] + '&fmt=' + fmt, download: '' }, '下载 ' + fmt.toUpperCase()));
      });
    });

    $('btn-doctor').addEventListener('click', runDoctorInSettings);
    $('btn-notify-test').addEventListener('click', notifyTest);
  }

  function populateSettings() {
    if (!S.config) return;
    var form = $('cfg-form');
    FORM_KEYS.forEach(function (k) {
      setFieldValue(form, k, cfgGet(S.config, k));
      setFieldError(form, k, '');
    });
    updateDirty();
  }

  /* Whether a form value shows the same setting as a config value. */
  function sameSetting(f, formValue, cfgValue) {
    if (f.type === 'bool') return !!formValue === !!cfgValue;
    if (f.type === 'list') {
      if (String(formValue) === listText(cfgValue)) return true;
      var r = validateField(f, formValue);
      return r.error ? false : sameValue(r.value, cfgValue || []);
    }
    return String(formValue).trim() === String(cfgValue === null || cfgValue === undefined ? '' : cfgValue);
  }

  function updateDirty() {
    if (!S.config) return 0;
    var form = $('cfg-form');
    var n = 0;
    FORM_KEYS.forEach(function (k) {
      if (!sameSetting(fieldDef(k), readFieldValue(form, k), cfgGet(S.config, k))) n++;
    });
    $('cfg-dirty').textContent = n ? '有 ' + n + ' 项未保存的修改' : '';
    return n;
  }

  /* After S.config changed underneath the form (for example the backend detected the AFS
   * volume), update the fields the user has not edited and keep the ones they have. */
  function refreshSettingsForm(old) {
    var form = $('cfg-form');
    FORM_KEYS.forEach(function (k) {
      var f = fieldDef(k);
      var now = cfgGet(S.config, k);
      if (sameSetting(f, readFieldValue(form, k), cfgGet(old, k)) && !sameSetting(f, readFieldValue(form, k), now)) {
        setFieldValue(form, k, now);
        setFieldError(form, k, '');
      }
    });
    updateDirty();
  }

  function showFormMsg(msg, ok) {
    var box = $('cfg-msg');
    box.hidden = !msg;
    box.className = 'form-msg' + (ok ? ' is-ok' : '');
    box.textContent = msg || '';
  }

  function saveSettings() {
    var form = $('cfg-form');
    if (!S.config) { showFormMsg('还没有读到当前配置，请稍后再试。', false); return; }
    var r = collectForm(form, FORM_KEYS, S.config);
    if (r.errors.length) {
      showFormMsg('有 ' + r.errors.length + ' 项填写不正确：' + r.errors[0].msg, false);
      var first = form.querySelector('[data-key="' + r.errors[0].key + '"]');
      if (first) first.focus();
      return;
    }
    if (!r.changed) { showFormMsg('没有需要保存的修改。', true); return; }
    var btn = $('cfg-save');
    btn.disabled = true;
    var portChanged = r.patch.port !== undefined;
    var wsChanged = r.patch.workspace !== undefined;
    api('/api/config', { method: 'POST', body: r.patch }).then(function (cfg) {
      S.config = cfg;
      populateSettings();
      var msg = '已保存，采集器正在按新设置跑一轮。';
      if (wsChanged) msg += '切换工作空间后会清空本机缓存的任务，重新回填历史。';
      if (portChanged) msg += '端口改动在下次用命令行启动时生效，macOS 应用不受影响。';
      showFormMsg(msg, true);
      toast('设置已保存');
      setTimeout(function () { loadSnapshot(true); }, 1500);
    }, function (e) {
      var key = e.status === 400 ? mapServerError(form, e.message, FORM_KEYS) : null;
      showFormMsg('保存失败：' + e.message, false);
      if (key) {
        var input = form.querySelector('[data-key="' + key + '"]');
        if (input) input.focus();
      }
    }).then(function () { btn.disabled = false; });
  }

  function renderChecks(host, checks) {
    var ul = el('ul', { 'class': 'checks' });
    checks.forEach(function (c) {
      var level = c.ok ? 'good' : c.warn ? 'warn' : 'error';
      ul.appendChild(el('li', null, stIcon(level, c.ok ? '通过' : c.warn ? '提示' : '未通过'),
        el('div', { 'class': 'check-name' }, c.name), el('div', { 'class': 'check-detail' }, c.detail || '')));
    });
    fill(host, ul);
    return checks;
  }

  function runDoctor(host) {
    fill(host, el('div', { 'class': 'loading' }, '正在自检，通常需要几秒…'));
    return api('/api/doctor').then(function (d) {
      return renderChecks(host, d.checks || []);
    }, function (e) {
      fill(host, el('div', { 'class': 'alert lv-error' }, stIcon('error', '错误'), el('div', null, '自检失败：' + e.message)));
      return null;
    });
  }

  function runDoctorInSettings() {
    var btn = $('btn-doctor');
    btn.disabled = true;
    runDoctor($('doctor-result')).then(function () { btn.disabled = false; });
  }

  function notifyTest() {
    var btn = $('btn-notify-test');
    var host = $('notify-result');
    btn.disabled = true;
    api('/api/notify-test', { method: 'POST' }).then(function (d) {
      var text;
      if (d.method === 'native-shell') text = '已交给 macOS 应用发送（它每 15 秒检查一次新事件），稍等片刻。';
      else if (d.method === 'desktop-shell') text = '已交给桌面应用发送，稍等片刻。';
      else if (d.sent) text = '已发送（方式：' + d.method + '）。如果没有弹出，请检查系统的通知设置。';
      else text = '这台电脑上没有可用的通知方式（' + d.method + '），事件页仍会记录。';
      fill(host, el('div', { 'class': 'st' }, stIcon(d.sent || d.method === 'native-shell' || d.method === 'desktop-shell' ? 'good' : 'warn'), text));
      setTimeout(function () { loadSnapshot(true); }, 800);
    }, function (e) {
      fill(host, el('div', { 'class': 'st' }, stIcon('error', '错误'), '发送失败：' + e.message));
    }).then(function () { btn.disabled = false; });
  }

  function renderAbout() {
    var a = S.about || {};
    var snap = S.snap;
    var c = snap ? snap.collector || {} : {};
    var recent = snap && snap.sources.jobs_recent ? snap.sources.jobs_recent : {};
    var bf = recent.backfill || null;
    var bfText = backfillText(bf);
    if (bf && bf.done && isNum(recent.coverage_from)) bfText += '；本机有 ' + fmtTime(recent.coverage_from) + ' 之后提交的任务';
    fill($('about'), kvList([
      ['版本', a.version || '—'],
      ['模式', a.demo ? '演示（模拟数据，不调用 sco）' : '正式'],
      ['数据目录', a.data_dir ? el('span', { 'class': 'mono' }, a.data_dir) : '—'],
      ['Python', a.python || '—'],
      ['采集轮次', isNum(c.cycles) ? c.cycles + ' 轮' + (isNum(c.cycle_ms) ? '，上轮 ' + (c.cycle_ms / 1000).toFixed(1) + ' 秒' : '') : '—'],
      ['历史回填', bfText],
      ['只读保证', '只调用 sco 的 list / describe / get-workers / dir-quota 等查询命令；显卡采样对你自己的在跑节点执行只读 exec，在容器里运行一条固定的 nvidia-smi 查询。不读取 sco 的 AccessKey。打开 AOSS 扫描后，只对设置里的桶发出列举请求（ListObjectsV2），所用的 AccessKey 只从 aoss_credentials 读取，不显示、不写进日志。']
    ]));
  }

  function renderSettings() {
    buildSettings();
    if (S.config && !$('cfg-form').__populated) {
      populateSettings();
      $('cfg-form').__populated = true;
    }
    renderAbout();
  }

  function loadConfig(force) {
    if (S.config && !force) { if (S.tab === 'settings') renderSettings(); return Promise.resolve(S.config); }
    return api('/api/config').then(function (cfg) {
      var old = S.config;
      S.config = cfg;
      applyServerPrefs(cfg ? cfg.ui : null);
      if (old && settingsBuilt && $('cfg-form').__populated) refreshSettingsForm(old);
      if (S.tab === 'settings') renderSettings();
      return cfg;
    }, function (e) {
      if (!prefs.loaded) prefs.loaded = true;
      if (S.tab === 'settings') showFormMsg('读取配置失败：' + e.message, false);
    });
  }

  function loadAbout() {
    if (S.about) { renderAbout(); return; }
    api('/api/about').then(function (a) { S.about = a; renderAbout(); }, function () { /* optional */ });
  }

  // ================================================================ wizard

  var WIZ_BASIC = ['workspace', 'user_name', 'reserved_quota_gpus'];
  var WIZ_ADV = ['sco_path', 'profile', 'afs_volume_id', 'afs_dir'];

  function openWizard(force) {
    if (S.wizard.open) return;
    if (!force && (S.wizard.dismissed || S.wizard.saved)) return;
    closeDrawer();
    toggleStatusPop(false);
    Charts.hideTip();
    S.wizard.open = true;
    S.wizard.returnFocus = document.activeElement;
    $('wizard').hidden = false;
    syncModal();
    wizStep(1);
  }

  function closeWizard(dismiss) {
    if (!S.wizard.open) return;
    S.wizard.open = false;
    $('wizard').hidden = true;
    syncModal();
    if (dismiss) {
      S.wizard.dismissed = true;
      try { window.sessionStorage.setItem('scpanel.wizardDismissed', '1'); } catch (e) { /* ignore */ }
    }
    var back = S.wizard.returnFocus;
    if (back && back.isConnected && back !== document.body && back.focus) back.focus({ preventScroll: true });
  }

  function wizStep(n) {
    S.wizard.step = n;
    document.querySelectorAll('#wiz-steps li').forEach(function (li) {
      var s = +li.getAttribute('data-step');
      li.className = s === n ? 'is-current' : s < n ? 'is-done' : '';
      if (s === n) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
    });
    var body = $('wiz-body'), actions = $('wiz-actions');
    clear(body);
    clear(actions);
    var later = el('button', { type: 'button', 'class': 'btn-link', onclick: function () { closeWizard(true); goTab('settings'); } }, '以后再说');

    if (n === 1) {
      body.appendChild(el('p', null, '这个面板通过本机已经配置好的商汤大装置命令行工具 ', el('span', { 'class': 'code' }, 'sco'),
        '，只读地查看工作空间里的任务、排队、CCI 应用和 AFS 存储。它不会创建、停止或删除任何任务，也不会读取 sco 的 AccessKey。'));
      body.appendChild(el('p', null, '开始前请确认：已经按官方文档安装了 sco，并且在终端里完成了配置（凭据只保存在 sco 自己的配置里）。'));
      var check = el('div', { 'class': 'loading' }, '正在查找 sco…');
      body.appendChild(check);
      api('/api/doctor').then(function (d) {
        if (S.wizard.step !== 1) return;
        var checks = (d.checks || []).filter(function (c) { return c.name === '找到 sco' || c.name === 'sco 版本'; });
        renderChecks(check, checks);
        check.className = '';
        var found = checks.filter(function (c) { return c.name === '找到 sco'; })[0];
        if (found && !found.ok) {
          check.appendChild(el('p', { 'class': 'note' }, '如果 sco 装在其他位置，可以在下一步的“高级”里填写 sco 路径。'));
        }
      }, function (e) {
        fill(check, el('div', { 'class': 'alert lv-error' }, stIcon('error', '错误'), el('div', null, '检查失败：' + e.message)));
        check.className = '';
      });
      actions.appendChild(later);
      var next = el('button', { type: 'button', 'class': 'btn btn-primary', onclick: function () { wizStep(2); } }, '下一步');
      actions.appendChild(next);
      next.focus();
    } else if (n === 2) {
      body.appendChild(el('p', null, '填写工作空间名称和你的账号名。其余都可以以后在“设置”页修改。'));
      var form = el('form', { id: 'wiz-form', novalidate: true });
      var grid = el('div', { 'class': 'fields' });
      WIZ_BASIC.forEach(function (k) { grid.appendChild(buildField(fieldDef(k), 'wiz-')); });
      form.appendChild(grid);
      var adv = el('details', null, el('summary', null, '高级（可选）'));
      var grid2 = el('div', { 'class': 'fields' });
      WIZ_ADV.forEach(function (k) { grid2.appendChild(buildField(fieldDef(k), 'wiz-')); });
      adv.appendChild(grid2);
      form.appendChild(adv);
      var msg = el('div', { 'class': 'form-msg', role: 'alert', hidden: true });
      form.appendChild(msg);
      body.appendChild(form);
      var keys = WIZ_BASIC.concat(WIZ_ADV);
      function fillForm(cfg) { keys.forEach(function (k) { setFieldValue(form, k, cfgGet(cfg, k)); }); }
      if (S.config) fillForm(S.config);
      // Always start from the configuration the backend has now.
      loadConfig(true).then(function (cfg) { if (cfg && S.wizard.step === 2) fillForm(cfg); });
      var save = el('button', { type: 'submit', 'class': 'btn btn-primary', form: 'wiz-form' }, '保存并检查');
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        // The basic fields are always sent; advanced ones only when they differ from the backend.
        var r1 = collectForm(form, WIZ_BASIC, {});
        var r2 = collectForm(form, WIZ_ADV, S.config || {});
        var r = { errors: r1.errors.concat(r2.errors), patch: r1.patch };
        Object.keys(r2.patch).forEach(function (k) { r.patch[k] = r2.patch[k]; });
        if (r.errors.length) {
          var first = form.querySelector('[data-key="' + r.errors[0].key + '"]');
          if (WIZ_ADV.indexOf(r.errors[0].key) >= 0) adv.open = true;
          if (first) first.focus();
          return;
        }
        save.disabled = true;
        api('/api/config', { method: 'POST', body: r.patch }).then(function (cfg) {
          S.config = cfg;
          S.wizard.saved = !!(cfg && cfg.workspace);
          $('cfg-form').__populated = false;
          wizStep(3);
          setTimeout(function () { loadSnapshot(true); }, 1500);
        }, function (e2) {
          var key = e2.status === 400 ? mapServerError(form, e2.message, keys) : null;
          if (key && WIZ_ADV.indexOf(key) >= 0) adv.open = true;
          msg.hidden = false;
          msg.textContent = '保存失败：' + e2.message;
        }).then(function () { save.disabled = false; });
      });
      actions.appendChild(later);
      actions.appendChild(el('button', { type: 'button', 'class': 'btn', onclick: function () { wizStep(1); } }, '上一步'));
      actions.appendChild(save);
      var ws = form.querySelector('[data-key="workspace"]');
      if (ws) setTimeout(function () { ws.focus(); }, 0);
    } else {
      body.appendChild(el('p', null, '已保存。下面是环境自检的结果：'));
      var res = el('div');
      body.appendChild(res);
      var summary = el('p', { 'class': 'note' });
      body.appendChild(summary);
      runDoctor(res).then(function (checks) {
        if (!checks) return;
        var bad = checks.filter(function (c) { return !c.ok && !c.warn; });
        summary.textContent = bad.length
          ? '有 ' + bad.length + ' 项没通过。可以返回修改，或先进入面板，以后在“设置”页重新自检。'
          : '一切正常。首次采集需要十几秒，历史任务会在后台回填。';
      });
      actions.appendChild(el('button', { type: 'button', 'class': 'btn', onclick: function () { wizStep(2); } }, '返回修改'));
      var enter = el('button', {
        type: 'button', 'class': 'btn btn-primary',
        onclick: function () { closeWizard(false); goTab('overview'); loadSnapshot(true); }
      }, '进入面板');
      actions.appendChild(enter);
      enter.focus();
    }
  }

  // ================================================================ loading

  function scheduleSnapshot() {
    clearTimeout(S.snapTimer);
    var sec = S.snap && S.snap.config && S.snap.config.ui_refresh_seconds ? S.snap.config.ui_refresh_seconds : 5;
    if (S.connErr) sec = Math.min(Math.max(sec, 5), 15);
    if (document.hidden) sec = Math.max(sec, 30);
    S.snapTimer = setTimeout(function () { loadSnapshot(false); }, sec * 1000);
  }

  function loadSnapshot(forceRender) {
    return api('/api/snapshot').then(function (snap) {
      var changed = !S.snap || forceRender || S.snap.generated_at !== snap.generated_at ||
        S.snap.setup_required !== snap.setup_required;
      var wasConnErr = !!S.connErr;
      S.snap = snap;
      S.connErr = null;
      var added = mergeEvents(snap.events);
      var detected = added.some(function (e) { return e.kind === 'afs_detected'; });
      if (S.config && (detected || S.config.workspace !== snap.config.workspace || S.config.user_name !== snap.config.user_name)) {
        loadConfig(true);
      }
      // A GPU round started or finished, the sampling settings changed, or the account or
      // workspace changed: what /api/gpu returned before is out of date. Fetch it again on the
      // nodes page; elsewhere drop it, so the nodes page fetches it when it is opened.
      var g = snap.gpu || {};
      var who = snap.config.workspace + '|' + snap.config.user_name;
      if (S.gpuWho !== undefined && who !== S.gpuWho) {
        // Another account or workspace: its nodes are not these. Show "loading" until its own
        // figures come in instead of the previous account's rows and trend.
        S.gpu = null;
        S.gpuHist = null;
        S.gpuError = null;
      }
      S.gpuWho = who;
      var gpuMark = [g.running, g.elsewhere, g.round ? g.round.finished_at : null, g.reason, g.enabled, g.interval_seconds,
        g.concurrency, g.timeout_seconds, g.max_nodes, who].join('|');
      if (gpuMark !== S.gpuMark && S.gpuMark !== undefined) {
        if (S.tab === 'nodes') { loadGpu(true); loadGpuHistory(true); }
        else { S.gpuAt = 0; S.gpuHistAt = 0; }
      }
      S.gpuMark = gpuMark;
      renderHeader();
      if (changed || wasConnErr) {
        backgroundRender = !forceRender;
        try { renderTab(); } finally { backgroundRender = false; }
      }
      if (snap.setup_required) openWizard(false);
    }, function (e) {
      S.connErr = e;
      renderHeader();
    }).then(scheduleSnapshot);
  }

  function histEntry(hours) {
    return S.hist[hours] || (S.hist[hours] = { data: null, at: 0, loading: false, error: null });
  }

  /* History for the trend on the current page (the overview's and the workspace page's
   * charts each have their own time range). */
  function loadHistory(force) {
    if (S.tab === 'overview') loadHist(+S.ui.mineRange || 24, force);
    else if (S.tab === 'workspace') loadHist(+S.ui.trendRange || 24, force);
  }

  function renderTrends() {
    if (!S.snap || S.snap.setup_required) return;
    if (S.tab === 'overview' && S.snap.config.user_name) renderMineTrend();
    else if (S.tab === 'workspace') renderTrend();
  }

  function loadHist(hours, force) {
    var e = histEntry(hours);
    if (e.loading || (!force && e.data && Date.now() - e.at < 55000)) return;
    e.loading = true;
    renderTrends();
    api('/api/history?hours=' + hours).then(function (h) {
      e.data = h;
      e.at = Date.now();
      e.error = null;
    }, function (err) {
      e.error = err.message;
    }).then(function () {
      e.loading = false;
      renderTrends();
    });
  }

  /* Whether an answer asked for while the account and workspace were ``who`` still applies. */
  function sameGpuWho(who) {
    return who === undefined || who === S.gpuWho;
  }

  /* Latest GPU figures of my nodes (the nodes page). Polled every few seconds while a round runs
   * (here or in another copy of the panel). */
  function loadGpu(force) {
    if (S.gpuLoading || (!force && S.gpu && Date.now() - S.gpuAt < 20000)) return;
    S.gpuLoading = true;
    clearTimeout(S.gpuTimer);
    var who = S.gpuWho;
    api('/api/gpu').then(function (d) {
      if (!sameGpuWho(who)) return;  // asked for the previous account or workspace
      S.gpu = d;
      S.gpuAt = Date.now();
      S.gpuError = null;
    }, function (e) {
      S.gpuError = e.message;
    }).then(function () {
      S.gpuLoading = false;
      if (!sameGpuWho(who)) { if (S.tab === 'nodes') loadGpu(true); return; }
      if (S.tab !== 'nodes') return;
      if (S.snap && !S.snap.setup_required && S.snap.config.user_name) {
        renderGpuStatus();
        renderGpuKpis();
        renderGpuTable(true);
      }
      keepScroll('gpu');
      var st = gpuStatus();
      var busy = !!(st && (st.running || st.elsewhere));
      // One node takes about 12 seconds, so the table changes every few seconds at most.
      if (busy) S.gpuTimer = setTimeout(function () { loadGpu(true); }, 5000);
      else if (S.gpuWasRunning) loadGpuHistory(true);
      S.gpuWasRunning = busy;
    });
  }

  function loadGpuHistory(force) {
    var hours = +S.ui.gpuRange || 24;
    var fresh = S.gpuHist && S.gpuHist.hours === hours && Date.now() - S.gpuHistAt < 55000;
    if ((fresh && !force) || S.gpuHistLoading) return;
    S.gpuHistLoading = true;
    var who = S.gpuWho;
    api('/api/gpu/history?hours=' + hours).then(function (h) {
      if (!sameGpuWho(who)) return;
      S.gpuHist = h;
      S.gpuHistAt = Date.now();
    }, function () { /* the chart keeps its last data */ }).then(function () {
      S.gpuHistLoading = false;
      if (+S.ui.gpuRange !== hours || !sameGpuWho(who)) {
        if (S.tab === 'nodes') loadGpuHistory(true);
        return;
      }
      if (S.tab === 'nodes' && S.snap && !S.snap.setup_required && S.snap.config.user_name) renderGpuTrend();
      keepScroll('hist');
    });
  }

  function loadSpark(force) {
    if (!force && S.spark && Date.now() - S.sparkAt < 55000) return;
    api('/api/history?hours=6').then(function (h) {
      S.spark = h;
      S.sparkAt = Date.now();
      if (S.snap && !S.snap.setup_required) {
        if (S.tab === 'overview') renderMineKpis();
        else if (S.tab === 'workspace') renderWsKpis();
      }
    }, function () { /* sparklines are optional */ });
  }

  function loadWaits(force) {
    var hours = +S.ui.qHours || 24;
    var fresh = S.waits && S.waits.hours === hours && Date.now() - S.waitsAt < 55000;
    if (fresh && !force) return;
    if (S.waitsLoading) return;
    S.waitsLoading = true;
    if (S.tab === 'queue' && S.snap) renderQueue();
    api('/api/waits?hours=' + hours).then(function (w) {
      S.waits = w;
      S.waitsAt = Date.now();
      S.waitsError = null;
    }, function (e) {
      S.waitsError = e.message;
    }).then(function () {
      S.waitsLoading = false;
      if (+S.ui.qHours !== hours) { loadWaits(true); return; }
      if (S.tab === 'queue' && S.snap) renderQueue();
    });
  }

  function loadAfsHistory(force) {
    if (!force && S.afsHist && Date.now() - S.afsHistAt < 55000) return;
    api('/api/history?hours=168').then(function (h) {
      S.afsHist = h;
      S.afsHistAt = Date.now();
      if (S.tab === 'storage' && S.snap && S.snap.afs) renderAfsTrend();
    }, function () {
      S.afsHist = { hours: 168, points: [] };
    });
  }

  function loadAossHistory(force) {
    if (!force && S.aossHist && Date.now() - S.aossHistAt < 55000) return;
    api('/api/aoss/history?hours=168').then(function (h) {
      S.aossHist = h;
      S.aossHistAt = Date.now();
      if (S.tab === 'storage' && S.snap) renderAoss();
    }, function () {
      S.aossHist = { hours: 168, buckets: {} };
    });
  }

  function loadEvents() {
    if (S.eventsLoaded) { renderEvents(); return; }
    var after = Math.max(0, maxEventId() - 500);
    api('/api/events?after=' + after + '&limit=500').then(function (d) {
      S.eventsLoaded = true;
      mergeEvents(d.events);
      if (S.tab === 'events') renderEvents();
    }, function () { renderEvents(); });
  }

  function slowLoop() {
    if (document.hidden) return;
    if (S.tab !== 'overview') loadSpark(false);
    loadForTab(true);
  }

  // ================================================================== init

  function bind() {
    bindSeg($('theme-seg'), function (v) { applyTheme(v, true); });
    $('btn-refresh').addEventListener('click', doRefresh);
    $('status').addEventListener('click', function (e) { e.stopPropagation(); toggleStatusPop(); });
    $('alert-chip').addEventListener('click', function () { goTab('overview'); });
    document.addEventListener('click', function (e) {
      var pop = $('status-pop');
      if (!pop.hidden && !pop.contains(e.target)) toggleStatusPop(false);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      if (!$('status-pop').hidden) { toggleStatusPop(false); $('status').focus(); return; }
      if (!$('drawer').hidden) { closeDrawer(); return; }
      if (S.wizard.open) closeWizard(true);
    });
    window.addEventListener('hashchange', function () { showTab(window.location.hash.slice(1)); });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { loadSnapshot(false); slowLoop(); }
    });
    window.addEventListener('scroll', Charts.hideTip, { passive: true });
    // The user's own scrolling (or clicking, or typing) ends keepScroll's hold on a jump target.
    ['wheel', 'touchstart', 'pointerdown', 'keydown'].forEach(function (type) {
      window.addEventListener(type, releaseScroll, { passive: true, capture: true });
    });

    // overview trend controls
    $('trend-scope').addEventListener('change', function () {
      S.ui.trendScope = S.ui.trendScopeWanted = this.value;
      setPref('trend_scope', this.value);
      renderTrend();
    });
    setSeg($('trend-metric'), S.ui.trendMetric);
    bindSeg($('trend-metric'), function (v) { S.ui.trendMetric = v; setPref('trend_metric', v); renderTrend(); });
    setSeg($('trend-range'), S.ui.trendRange);
    bindSeg($('trend-range'), function (v) { S.ui.trendRange = +v; setPref('trend_range', +v); renderTrend(); loadHistory(false); });

    // overview: my own trend
    setSeg($('mine-trend-metric'), S.ui.mineMetric);
    bindSeg($('mine-trend-metric'), function (v) { S.ui.mineMetric = v; setPref('mine_trend_metric', v); renderTrends(); });
    setSeg($('mine-trend-range'), S.ui.mineRange);
    bindSeg($('mine-trend-range'), function (v) { S.ui.mineRange = +v; setPref('mine_trend_range', +v); renderTrends(); loadHistory(false); });

    // nodes and GPUs
    setSeg($('gpu-range'), S.ui.gpuRange);
    bindSeg($('gpu-range'), function (v) { S.ui.gpuRange = +v; setPref('gpu_range', +v); loadGpuHistory(true); });
    $('gf-cluster').addEventListener('change', function () { S.gf.cluster = this.value; gpuTable().page = 0; renderGpuTable(); });
    $('gf-quota').addEventListener('change', function () { S.gf.quota = this.value; gpuTable().page = 0; renderGpuTable(); });
    $('gf-state').addEventListener('change', function () { S.gf.state = this.value; gpuTable().page = 0; renderGpuTable(); });
    var gTimer = null;
    $('gf-q').addEventListener('input', function () {
      var v = this.value;
      clearTimeout(gTimer);
      gTimer = setTimeout(function () { S.gf.q = v; gpuTable().page = 0; renderGpuTable(); }, 150);
    });
    $('gf-clear').addEventListener('click', function () { setGpuFilters({}); renderGpuTable(); });
    $('gpu-table').addEventListener('mouseleave', function () {
      if (S.gpuTablePending && !selectionInside(this)) renderGpuTable();
    });
    // A rebuild held back by a selection in the node table happens once the selection is gone.
    document.addEventListener('selectionchange', function () {
      var host = $('gpu-table');
      if (S.gpuTablePending && S.tab === 'nodes' && !selectionInside(host) && !host.matches(':hover')) renderGpuTable();
    });
    $('ov-gpu-link').addEventListener('click', function (e) {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      goNodeTable();
    });

    // job filters
    $('jf-mine').addEventListener('change', function () { S.jf.mine = this.checked; resetJobPages(); renderJobs(); });
    $('jf-cluster').addEventListener('change', function () { S.jf.cluster = this.value; resetJobPages(); renderJobs(); });
    $('jf-phase').addEventListener('change', function () { S.jf.phase = this.value; resetJobPages(); renderJobs(); });
    $('jf-quota').addEventListener('change', function () { S.jf.quota = this.value; resetJobPages(); renderJobs(); });
    var qTimer = null;
    $('jf-q').addEventListener('input', function () {
      var v = this.value;
      clearTimeout(qTimer);
      qTimer = setTimeout(function () { S.jf.q = v; resetJobPages(); if (S.snap) renderJobs(); }, 150);
    });
    $('jf-clear').addEventListener('click', function () { setJobFilters({}); if (S.snap) renderJobs(); });

    // queue
    setSeg($('q-hours'), S.ui.qHours);
    bindSeg($('q-hours'), function (v) { S.ui.qHours = +v; setPref('queue_hours', +v); loadWaits(true); });
    setSeg($('q-quota'), S.ui.qQuota);
    bindSeg($('q-quota'), function (v) { S.ui.qQuota = v; setPref('queue_quota', v); if (S.snap) renderQueue(); });

    // CCI filters
    $('cf-mine').addEventListener('change', function () { S.cf.mine = this.checked; cciTable().page = 0; renderCci(); });
    $('cf-state').addEventListener('change', function () { S.cf.state = this.value; cciTable().page = 0; renderCci(); });
    $('cf-cluster').addEventListener('change', function () { S.cf.cluster = this.value; cciTable().page = 0; renderCci(); });
    var cTimer = null;
    $('cf-q').addEventListener('input', function () {
      var v = this.value;
      clearTimeout(cTimer);
      cTimer = setTimeout(function () { S.cf.q = v; cciTable().page = 0; if (S.snap) renderCci(); }, 150);
    });

    // events
    setSeg($('ev-level'), S.ui.evLevel);
    bindSeg($('ev-level'), function (v) { S.ui.evLevel = v; renderEvents(); });
    $('ev-kind').addEventListener('change', function () { S.ui.evKind = this.value; renderEvents(); });

    // drawer
    $('drawer-close').addEventListener('click', closeDrawer);
    $('drawer-backdrop').addEventListener('click', closeDrawer);
  }

  function resetJobPages() {
    if (_jobTables) { _jobTables.active.page = 0; _jobTables.recent.page = 0; }
  }

  function init() {
    applyTheme(themePref(), false);
    bind();
    showTab(window.location.hash.slice(1) || 'overview');
    loadSnapshot(true);
    loadConfig(true);
    setInterval(tick, 1000);
    setInterval(slowLoop, 60000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
