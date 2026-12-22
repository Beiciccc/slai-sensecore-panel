/* What stands around every page: the sidebar, the title bar with the state of the data, and the strips above the page. */

import { h, classes, memo } from './core/dom.js';
import { isDemo } from './core/api.js';
import { ago, bytes, clock, isNum, now, num, spanSec, stamp, stampFull } from './core/format.js';
import { state } from './core/data.js';
import { keyText } from './core/keys.js';
import { inShort, insights } from './core/names.js';
import { SIGNS } from './core/cards.js';
import { pref, setPref } from './core/prefs.js';
import { refresh, refreshing } from './core/refresh.js';
import { go, hashFor, route } from './core/router.js';
import { isRunning, keyOf, runByKey, titleOf } from './core/runs.js';
import { backfill, banner, kindOf, SOURCES, status } from './core/status.js';
import { isSeen, see } from './core/seen.js';
import { isDark, nextTheme, setTheme, theme } from './core/theme.js';
import { empty, facts, levelIcon, longName, since } from './parts/bits.js';
import { openRun } from './parts/drawer.js';
import { icon } from './parts/icons.js';
import { openPalette } from './parts/palette.js';
import { closePop, openMenu, popOpen, togglePop } from './parts/pop.js';
import { hello, toggleHelp } from './parts/help.js';

/** Every page with its place in the sidebar: [group, [[id, name, key]]]. */
export const NAV = [
  ['我的', [['overview', '总览', 'o'], ['wall', '显卡', 'w'], ['timeline', '时间线', 't'], ['usage', '用量', 'u'], ['jobs', '任务', 'j'], ['pool', '卡池', 'p']]],
  ['工作空间', [['clusters', '集群', 'c'], ['spot', '抢卡', 's'], ['replay', '回放', 'r'], ['members', '成员', 'm'], ['cci', 'CCI', 'i']]],
  ['资源', [['storage', '存储', 'a'], ['events', '事件', 'e'], ['settings', '设置', 'x']]],
];
export const PAGES = NAV.flatMap((g) => g[1].map(([id, name, key]) => ({ id, name, key, group: g[0] })));
/* The shared pool is there only for people whose schedulers lend each other their cards. */
export const shown = (id) => id !== 'pool' || !!(state.snap && state.snap.pool) || route.page === 'pool';
export const pageName = (id) => (PAGES.find((p) => p.id === id) || {}).name || (id === 'board' ? '大屏' : '');

/* What the figure of a notice means, in the few characters that fit beside the name of a page. */
const SHORT = { wave: (m) => `收回 ${m.replace(/^\D/, '')} 张`, idle_cards: (m) => m + '没在算', afs: (m) => m === '今天' ? m + '写满' : m.startsWith('约') ? m + ' 写满' : m.includes('天') ? m + '后写满' : m, standard_idle: () => '标准卡空着', quick_fail: (m) => m + '秒退', left: (m) => m + '没再排队', overdue: (m) => '等了 ' + m, hard: (m, x) => (x.body.includes('等了 ' + m) ? '等了 ' : '要等 ') + m, stale: () => '取不到' };
export const brief = (x) => { const text = SHORT[x.kind] ? SHORT[x.kind](x.metric, x) : x.metric; return text.length < 11 ? text : x.metric; };

/* The small figure beside a page's name. Where something needs attention, that takes its place: {text, level, title, args}. */
function counts() {
  const s = state.snap;
  if (!s || s.setup_required || !s.summary) return {};
  // Of the people those are counted who have a card now, as 成员 does.
  const me = s.config.user_name, m = s.summary.mine, c = s.summary.cci, some = isNum(s.sources.jobs_active.updated_at), using = s.config.show_other_users === false ? 0 : (s.users || []).filter((u) => u.running_gpus > 0).length, full = notices().find((n) => n.kind === 'afs'), lent = s.pool ? s.jobs.reduce((n, j) => n + (j.mine && isRunning(j) && j.serving && j.serving !== j.project ? j.gpus || 0 : 0), 0) : 0;
  const worry = {};
  for (const x of pressing()) if (x.page && x.metric && x.metric.length < 8 && (!worry[x.page] || (x.level === 'critical' && worry[x.page].level !== 'critical'))) worry[x.page] = { text: brief(x), level: x.level, title: x.title, args: x.args };
  return Object.assign({
    wall: me && some && m ? num(m.running_gpus) + ' 张' : '', jobs: me && some ? num((s.jobs || []).filter((j) => j.mine).length) + ' 个' : '',
    members: using ? num(using) + ' 人' : '', cci: c && c.apps ? num(s.config.show_other_users === false ? c.mine_running : c.running) + ' 个开着' : '',
    pool: lent ? num(lent) + ' 张借出' : '',
    // What I have taken note of goes on being true.
    storage: full && full.metric ? brief(full) : s.afs && isNum(s.afs.used_pct) ? Math.round(s.afs.used_pct) + '%' : s.afs && isNum(s.afs.used_bytes) ? bytes(s.afs.used_bytes) : '',
  }, worry);
}

/** The sidebar can be folded to its icons; a narrow window folds it by itself. */
export const folded = () => pref('side_folded', false);
export const foldSide = () => setPref('side_folded', !folded());

/* Before anything is set up there is one way, and the pages are only shown to be there, until the first round has come. */
const arrived = () => { const s = state.snap; return !!s && !s.setup_required && isNum(s.sources.jobs_active.updated_at); };
const waits = (id, name) => h('div', { key: id, class: 'nav-row is-off' }, h('a', { 'aria-disabled': 'true', title: '填好工作空间以后才有内容' }, icon(id), h('span', null, name)));

export function sidebar() {
  const n = counts(), cfg = (state.snap && state.snap.config) || {}, first = !!state.setup, who = [cfg.workspace || (first ? '还没有设置' : '—'), cfg.user_name || (cfg.workspace ? '没有填账号' : '工作空间')];
  return h('aside', { class: 'side', 'data-drag': true },
    h('a', { class: 'brand', href: '#overview', 'aria-label': 'SLAI 算力面板，回到总览' }, h('img', { src: '/favicon.svg', alt: '', width: 29, height: 29, draggable: 'false' }), h('span', null, 'SLAI 算力面板')),
    h('button', { type: 'button', class: 'find', onclick: openPalette, disabled: first, 'aria-label': '搜索和命令', title: first ? null : '搜索和命令' }, icon('search'), h('span', null, '搜索'), h('kbd', null, keyText('mod+k'))),
    h('nav', { 'aria-label': '页面', 'data-fade': true }, first ? h('div', { key: 'first', class: 'nav-group' }, h('div', { class: 'nav-row' }, h('a', { href: hashFor('overview'), 'aria-current': route.page === 'settings' ? null : 'page', 'aria-label': '开始使用' }, icon('arrow'), h('span', null, '开始使用')))) : null,
      NAV.map(([group, list]) => h('div', { key: group, class: 'nav-group' }, h('h2', null, group),
      list.filter(([id]) => shown(id)).map(([id, name, key]) => first && id !== 'settings' && !arrived() ? waits(id, name) : h('div', { key: id, class: 'nav-row' }, h('a', { href: hashFor(id), 'aria-current': route.page === id && (!first || id === 'settings') ? 'page' : null, 'aria-label': n[id] ? `${name}，${n[id].text || n[id]}` : name, title: `${name}（G ${key.toUpperCase()}）` },
        icon(id), h('span', null, name), n[id] && !n[id].text ? h('i', null, n[id]) : null),
      // What needs attention leads to what it is about, the name of the page to all of it.
      n[id] && n[id].text ? h('a', { class: 'nav-worry is-' + n[id].level, href: hashFor(id, n[id].args), title: n[id].title, tabindex: '-1' }, levelIcon(n[id].level), n[id].text) : null))))),
    h('button', { type: 'button', class: 'acct', title: who.join('，'), 'aria-label': `账号和外观，${who.join('，')}`, 'aria-haspopup': 'menu', 'aria-expanded': String(popOpen('acct')), onclick: (e) => openMenu('acct', e.currentTarget, account, { label: '账号和外观' }) },
      h('b', null, who[0]), h('span', null, who[1]), icon('chevron')));
}

function account() {
  const t = theme(), pick = (v, text, i) => ({ text, icon: i, checked: t === v, run: () => setTheme(v) }), cfg = (state.snap && state.snap.config) || {};
  // Two copies of the panel can stand side by side; a folded sidebar does not say which is which.
  return [cfg.workspace ? { title: [cfg.workspace, cfg.user_name].filter(Boolean).join('，') } : null, { title: '外观' }, pick('auto', '跟随系统', 'auto'), pick('light', '浅色', 'sun'), pick('dark', '深色', 'moon'), 'line',
    { text: folded() ? '展开侧栏' : '收起侧栏', icon: 'side', note: '[', run: foldSide }, { text: '大屏', icon: 'board', note: 'F', run: () => go('board') },
    { text: '记号和快捷键', icon: 'keys', note: '?', run: () => toggleHelp(true) }, 'line', { text: '设置', icon: 'settings', run: () => go('settings') }];
}

/* -------------------------------------------------------------- title bar */

/** o: {title, tools, past}: `tools` are the page's own controls; `past` is the moment the page shows when that is not now: the title bar must not
 * call it 实时. */
export function bar(o) {
  const s = state.snap, st = status(), past = isNum(o.past) && st.state === 'ok' ? o.past : null, at = s && s.sources && s.sources.jobs_active ? s.sources.jobs_active.updated_at : null, list = pressing(), others = !list.length && notices(true).length > 0;
  const worst = list.find((x) => x.level === 'critical') ? 'critical' : list.length ? 'warning' : null;
  return h('header', { class: 'bar', 'data-drag': true },
    h('h1', { 'data-at': s ? stamp(past ?? s.generated_at) : null }, o.title),
    isDemo() || (s && s.demo) ? h('span', { class: 'demo-mark', title: '演示模式：全部数据都是生成的' }, '演示数据') : null,
    h('button', { type: 'button', class: 'live', 'data-state': past === null ? st.state : 'past', 'aria-haspopup': 'dialog', 'aria-expanded': String(popOpen('status')), title: isNum(at) ? '活跃任务最近一次取到：' + stampFull(at) : null,
      onclick: (e) => togglePop('status', e.currentTarget, sources, { label: '数据源', class: 'is-wide' }) },
    h('i', { class: 'dot' }), h('b', null, past === null ? st.text : '回放'), past !== null ? since(past) : isNum(at) && st.state !== 'setup' ? since(at) : null),
    h('div', { class: 'grow' }), o.tools ? h('div', { class: 'tools' }, o.tools) : null,
    h('div', { class: 'bar-end' },
      list.length || others ? h('button', { type: 'button', class: classes('tb', worst && 'is-' + worst), 'aria-label': list.length ? `${list.length} 条需要留意` : '没有新的需要留意的', title: '需要留意', 'aria-haspopup': 'dialog', 'aria-expanded': String(popOpen('notices')),
        onclick: (e) => openNotices(e.currentTarget) }, icon('bell'), list.length ? num(list.length) : null) : null,
      h('button', { type: 'button', class: classes('tb', refreshing.on && 'is-busy'), 'aria-label': '立即刷新', title: '立即刷新（R）', 'aria-disabled': refreshing.on ? 'true' : null, onclick: refresh }, icon('refresh')),
      h('button', { type: 'button', class: 'tb', 'aria-label': '记号和快捷键', title: '记号、名词和快捷键（?）', onclick: () => toggleHelp(true) }, icon('help')),
      h('button', { type: 'button', class: 'tb', 'aria-label': isDark() ? '换成浅色' : '换成深色', title: (isDark() ? '换成浅色' : '换成深色') + '（T）', onclick: nextTheme }, icon(isDark() ? 'sun' : 'moon'))));
}

/* An alert of the collector that no insight speaks of, and where it leads. `at` is a page with its arguments, or what opens on this one. */
const TWIN = { gpu_idle: 'idle_cards', reserved_idle: 'standard_idle', afs_high: 'afs', source_error: 'stale' };
const LEADS = { afs_high: ['storage'], reserved_idle: ['jobs', { state: 'queued' }], store_error: ['settings', { section: 'check' }], config_error: ['settings', { section: 'check' }] };
const alertOf = (a) => ({ id: 'alert-' + a.kind + (a.job || a.source || ''), kind: a.kind, level: a.level === 'error' ? 'critical' : 'warning', title: a.title, body: inShort(a.body), job: a.job, page: (LEADS[a.kind] || [])[0], args: (LEADS[a.kind] || [])[1], open: a.kind === 'source_error' || a.kind === 'collect_error' ? 'sources' : null });

/* The requests that wait longer than I have set, as one entry: twenty of them would hide everything else. `due` is what the backend finds late by
 * the measure of similar requests; it goes first and the others are only counted there. */
function late(list, due) {
  const runs = list.map((a) => runByKey(a.job)).filter(Boolean).sort((a, b) => a.created - b.created), n = runs.length, one = runs[0];
  if (due) { const m = due.args && due.args.job ? 1 : Number((/\d+/.exec(due.title) || [1])[0]); return n > m ? [Object.assign({}, due, { body: `${due.body}一共 ${num(n)} 个等得比我设的提醒线久。` })] : [due]; }
  return n ? [{ id: 'alert-queue_long', kind: 'queue_long', level: 'warning', title: n === 1 ? '有个请求等得太久' : `${num(n)} 个请求等得太久`, metric: spanSec(now() - one.created), body: `${n === 1 ? '' : '最久的 '}${titleOf(one)} 等了 ${spanSec(now() - one.created)}，超过了我设的提醒线。`, page: 'jobs', args: Object.assign({ state: 'queued' }, n === 1 ? { job: keyOf(one) } : null) }] : [];
}

/* What asks for something to be done: insights, and alerts of the collector that no insight speaks of, the worst first. `all` adds the good news. */
const RANK = { critical: 0, warning: 1 }, rank = (n) => RANK[n.level] ?? 2;
export function notices(all = false) {
  const s = state.snap;
  if (!s || s.setup_required) return [];
  return memo('frame.notices', [s, all, Math.floor(now() / 60)], () => {
    const told = insights(), alerts = s.alerts || [], waits = alerts.filter((a) => a.kind === 'queue_long'), about = (a) => told.some((i) => i.kind === TWIN[a.kind] && (a.kind !== 'source_error' || !a.source || i.id.endsWith(':' + a.source)));
    return [...told.filter((i) => i.kind !== 'overdue' && (all || isBad(i))), ...late(waits, told.find((i) => i.kind === 'overdue')), ...alerts.filter((a) => a.kind !== 'queue_long' && !about(a)).map(alertOf)].sort((a, b) => rank(a) - rank(b));
  });
}

const isBad = (n) => n.level === 'critical' || n.level === 'warning';
/** What the bell counts: all of them that I have not taken note of. */
export const pressing = () => notices().filter((n) => !isSeen(n));

export const openNotices = (anchor) => togglePop('notices', anchor, noticeList, { align: 'end', label: '需要留意', class: 'is-wide' });
function noticeList() {
  const all = notices(true), open = all.filter((n) => !isSeen(n)), bad = open.filter(isBad), good = open.filter((n) => !isBad(n)), seen = all.filter(isSeen);
  return h('div', { class: 'notices' }, h('h3', null, '需要留意', bad.length ? h('b', null, num(bad.length)) : null), bad.length ? h('ul', { key: 'bad' }, bad.map(noticeRow)) : h('p', { key: 'none', class: 'none' }, seen.length ? '没有新的' : '没有要处理的事'),
    good.length ? [h('h4', { key: 'g' }, '好消息'), h('ul', { key: 'good' }, good.map(noticeRow))] : null, seen.length ? [h('h4', { key: 's' }, '知道了的'), h('ul', { key: 'seen', class: 'is-seen' }, seen.map(noticeRow))] : null);
}

const RUN_SIGNS = { queued: 'queued', running: 'running', taken: 'taken', failed: 'failed' };
/* What a card has to do to be told of, for who points at the notice. */
const rule = (n) => { const l = Object.assign({ low_util_pct: 5, idle_streak: 2, settle_seconds: 900 }, (state.snap.gpu || {}).thresholds); return n.kind === 'idle_cards' || n.kind === 'gpu_idle' ? `连续 ${num(l.idle_streak)} 次采样利用率都低于 ${num(l.low_util_pct)}%，刚开跑的 ${num(l.settle_seconds / 60)} 分钟不算` : null; };
/* The line below never says again what the title says; at the right stands since when it is so. Below it the runs it is about, when they are few. */
function noticeRow(n) {
  const known = isSeen(n);
  return h('li', { key: n.id, class: 'notice' }, h(leads(n) ? 'button' : 'div', { type: leads(n) ? 'button' : null, class: 'notice-go', title: rule(n), onclick: leads(n) ? () => { closePop(); follow(n); } : null }, levelIcon(n.level), h('b', null, n.title), n.body ? h('p', null, n.body) : null),
    !known && n.runs && n.runs.length ? h('ul', { class: 'notice-runs' }, n.runs.map((x) => h('li', { key: x.key }, h('button', { type: 'button', onclick: (e) => { closePop(); openRun(x.key, e.currentTarget); } }, icon(SIGNS[x.state] || RUN_SIGNS[x.state] || 'none', SIGNS[x.state] ? 'warn' : x.state === 'taken' ? 'crit' : ''), h('b', null, longName(x.name)), isNum(x.t) ? x.state === 'taken' || x.state === 'failed' ? h('span', { title: stampFull(x.t) }, ago(x.t)) : h('span', { title: stampFull(x.t) + ' 起' }, spanSec(Math.max(60, now() - x.t))) : null)))) : null,
    h('div', { class: 'notice-end' }, isNum(n.since) ? h('span', { title: stampFull(n.since) + ' 起' }, now() - n.since < 60 ? '刚刚' : spanSec(now() - n.since)) : null,
      h('button', { type: 'button', class: 'notice-ok', title: known ? '重新算进铃铛里' : '先不提醒，变严重了再算进来', onclick: () => see(n, !known) }, known ? '再提醒' : '知道了')));
}

/** Whether an insight or an alert leads anywhere, and there. */
export const leads = (n) => n.open === 'sources' || !!n.page || !!n.job;
export function follow(n) {
  if (n.open === 'sources') { const at = document.querySelector('.bar .live'); if (at) togglePop('status', at, sources, { label: '数据源', class: 'is-wide' }); }
  else if (n.page) go(n.page, n.args || {});
  else if (n.job) go(route.page, Object.assign({}, route.args, { job: n.job }));
}

/* The state of every source, behind the word in the title bar. */
function sources() {
  const s = state.snap;
  if (!s) return empty('还没有拿到数据', { icon: 'warning' });
  if (s.setup_required) return empty('还没有设置工作空间', { action: { text: '去设置', run: () => { closePop(); go('settings'); } } });
  const c = s.collector || {}, b = backfill();
  return h('div', { class: 'sources' }, h('h3', null, '数据源'),
    h('ul', null, Object.keys(SOURCES).map((k) => {
      const x = s.sources[k];
      if (!x) return null;
      const [level, text] = x.enabled === false ? ['none', '没有启用'] : x.ok === true ? (x.stale ? ['warning', '过期'] : ['good', '正常']) : x.ok === false ? ['critical', '失败'] : ['none', '等待中'];
      return h('li', { key: k }, icon(level, 'lv is-' + level, text), h('b', null, SOURCES[k]), h('span', { title: isNum(x.latency_ms) ? `用了 ${num(x.latency_ms)} ms` : null }, x.enabled !== false && isNum(x.updated_at) ? since(x.updated_at) : text), h('span', { class: 'num' }, x.enabled !== false && isNum(x.count) && k !== 'afs' ? `${num(x.count)} 个` : ''),
        x.ok === false && x.error ? h('p', null, `${kindOf(x.error_kind, x.error) || '出错'}${x.fails > 1 ? `，连续 ${x.fails} 轮` : ''}：${x.error}`) : null,
        k === 'jobs_recent' && b && !b.done ? h('p', null, b.error ? `回填失败：${b.error}，5 分钟后再试` : `正在回填历史：已取 ${num(b.pages || 0)} 页、${num(b.jobs || 0)} 个任务`) : null);
    })),
    facts([['上一轮用时', isNum(c.cycle_ms) ? num(c.cycle_ms / 1000, 1) + ' 秒' : null], ['间隔', isNum(s.config.poll_seconds) ? s.config.poll_seconds + ' 秒' : null], ['显卡采样', sampling(s.gpu)]]));
}

function sampling(g) {
  if (!g) return null;
  if (g.reason) return g.reason_text || '不可用';
  const r = g.round, next = isNum(g.next_round_at) && g.next_round_at > now() ? `，下一轮约 ${clock(g.next_round_at)}` : '';
  return g.elsewhere ? '另一份面板正在采' : g.running ? '正在采' : r && isNum(r.finished_at) ? `${ago(r.finished_at)}，${num(r.sampled)} 个任务${next}` : '还没开始';
}

/* ---------------------------------------------------------- strips above the page */

export function strips() {
  const b = banner();
  return b ? h('div', { class: classes('strip-note', 'is-' + b.level), role: 'alert' }, levelIcon(b.level), h('b', null, b.title), h('span', null, b.text), b.action ? h('button', { type: 'button', class: 'btn is-small', onclick: b.action.run }, b.action.text) : null)
    : route.page === 'overview' && !state.setup && arrived() ? hello() : null;
}

