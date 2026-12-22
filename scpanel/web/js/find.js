/* What the search finds. With nothing typed: the cards that do nothing and the request that has waited longest, the runs looked at last, some
 * commands, and all pages. Else my runs of a week by their names, first those with which something is wrong, the states a run can be in, the last
 * times cards were taken, pages, projects, members, clusters, settings, commands, and the words and marks of the panel with what they mean. */

import { memo } from './core/dom.js';
import { after } from './core/app.js';
import { afterwards, cards, isIdle, lately, SIGNS, stillFor, takenLately } from './core/cards.js';
import { state, use } from './core/data.js';
import { ago, isNum, now, num, spanSec, when } from './core/format.js';
import { keyText } from './core/keys.js';
import { clusterShort, projects } from './core/names.js';
import { forecast, isLate, waiting } from './core/queue.js';
import { refresh } from './core/refresh.js';
import { go, route } from './core/router.js';
import { endOf, isQueued, isRunning, keyOf, rowsOf, runByKey, titleOf } from './core/runs.js';
import { isDark, setTheme } from './core/theme.js';
import { openWave, wavesOf } from './core/waves.js';
import { nameOf, outcomeOf } from './charts/lanes.js';
import { PAGES, shown } from './frame.js';
import { phase, stateOf } from './parts/bits.js';
import { looked, openRun } from './parts/drawer.js';
import { findable } from './parts/form.js';
import { marks, toggleHelp, WORDS } from './parts/help.js';
import { icon } from './parts/icons.js';
import { printPage } from './parts/share.js';

const DAY = 86400, FAR = 336;          // the search looks as far back as 任务 and 事件 can

/* How the pages are typed without an input method. */
const SOUNDS = { overview: 'zonglan zl', wall: 'xianka xk gpu', timeline: 'shijianxian sjx', usage: 'yongliang yl', jobs: 'renwu rw', pool: 'kachi kc', clusters: 'jiqun jq', spot: 'qiangka qk', replay: 'huifang hf', members: 'chengyuan cy', cci: 'rongqi rq', storage: 'cunchu cc afs aoss', events: 'shijian sj', settings: 'shezhi sz' };
const STATES = [['running', '在跑的任务', 'zaipao zp'], ['queued', '在排队的任务', 'zaipaidui paidui pd'], ['done', '跑完的任务', 'paowan pw'], ['taken', '被收回的任务', 'beishouhui shouhui sh'], ['failed', '失败的任务', 'shibai sb'], ['stopped', '停掉的任务', 'tingdiao td']];

/** For the search: {entries, rest(group, typed, n): the last line of a group with more than it shows, none: the line below an empty result}. */
export function find(typed) {
  const known = state.snap && !state.setup && !state.snap.setup_required;
  return { entries: typed ? [...(known ? [...mine(typed), ...urgent(), ...waves(), ...states(), ...places()] : []), ...pages(typed), ...(known ? sections() : []), ...commands(true), ...words()] : [...(known ? [...urgent(), ...seen()] : []), ...commands(), ...pages()],
    rest: (group, q, n) => group === '任务' && !ID.test(q) ? { id: 'all-runs', group, icon: 'jobs', title: '在任务里看全部', note: `${num(n)} 个`, run: () => go('jobs', { q, hours: FAR }) } : null,
    busy: known && typed && mine.busy ? '还在读近 7 天的任务' : null,
    none: { id: 'none', icon: 'help', title: '不懂的词，看记号和名词', run: () => toggleHelp(true, 'words') } };
}

const pages = (typed) => PAGES.filter((p) => shown(p.id) && (typed || p.id !== route.page)).map((p) => ({ id: 'page-' + p.id, group: '页面', title: p.name, words: `${p.id} ${SOUNDS[p.id] || ''}`, icon: p.id, weight: 60, keys: ['G', p.key.toUpperCase()], run: () => go(p.id) }));

function commands(all) {
  const act = (id, title, name, run, words, ...keys) => ({ id, group: '命令', title, words, icon: name, weight: 30, keys, run });
  const dark = isDark(), look = (to) => Object.assign(act('look-' + to, to === 'dark' ? '换成深色' : '换成浅色', to === 'dark' ? 'moon' : 'sun', () => setTheme(to), `${to} theme waiguan 外观 主题 ${to === 'dark' ? 'shense 黑' : 'qianse 白'}`), (to === 'dark') === dark ? { note: '现在就是' } : { keys: ['T'] });
  const list = [act('refresh', '立即刷新', 'refresh', refresh, 'refresh shuaxin sx', 'R'), look(dark ? 'light' : 'dark'), act('board', '打开大屏', 'board', () => go('board'), 'board tv daping dp', 'F')];
  return all ? [...list, look(dark ? 'dark' : 'light'), act('auto', '外观跟随系统', 'auto', () => setTheme('auto'), 'auto system theme gensuixitong'), act('report', '打开周报', 'report', report, 'zhoubao zb report markdown 报告 月报'), act('print', '打印这一页，存为 PDF', 'print', () => after(printPage), 'print pdf dayin dy 保存 导出', keyText('mod+p')), act('help', '记号、名词和快捷键', 'keys', () => toggleHelp(true), 'keys help legend kuaijiejian jihao tuli bangzhu 图例 帮助', '?')] : list;
}

/* The report opens at its button on 用量, which is there when that page is: the one before it can stay a moment longer. */
function report() {
  const begun = Date.now(), look = () => {
    const b = document.getElementById('report-button');
    if (b) { if (b.getAttribute('aria-expanded') !== 'true') b.click(); } else if (route.page === 'usage' && Date.now() - begun < 5000) setTimeout(look, 60);
  };
  go('usage');
  after(look);
}

/* ---------------------------------------------------------------- my runs */

const ID = /^pt-/i;
const howLong = (r) => { const end = endOf(r); return isRunning(r) ? '在跑 ' + spanSec(now() - r.started) : isQueued(r) ? '等了 ' + spanSec(now() - r.created) : [isNum(end) ? when(end) : '', nameOf(Object.assign({}, r, { ended: end ?? 0, reclaimed: stateOf(r) === 'taken' }))].filter(Boolean).join(' '); };
const entry = (r, o) => Object.assign({ id: 'run-' + keyOf(r), group: '任务', title: titleOf(r), mark: phase(r), note: howLong(r), run: () => openRun(r) }, o);

/* With which names something is wrong, in the words of the list before anything is typed: cards that do nothing, the longest first; a request that
 * waits longer than such requests do; a run that was taken within the hour and has nobody in its place. Whoever types the name of such a run means that. */
const worries = () => memo('find.worries', [state.snap, cards().list, lately().data, Math.floor(now() / 60)], () => {
  const by = new Map(), put = (r, rank, mark, note) => by.set(titleOf(r), { r, rank, mark, note });
  for (const x of takenLately().reverse()) if (afterwards(x.of).kind === 'none') put(x.of, 3e4, phase(x.of), ago(x.ended) + '被收回');
  for (const q of waiting().sort((a, b) => b.of.created - a.of.created)) if (isLate(q.of)) put(q.of, 4e4, phase(q.of), '等了 ' + spanSec(now() - q.of.created));
  for (const c of cards().list.filter(isIdle).sort((a, b) => a.idleMin - b.idleMin)) put(c.of, 5e4 + Math.min(9e3, c.idleMin), icon(SIGNS[c.state], 'warn'), stillFor(c) + '没在算');
  return by;
});

/* Several runs have the same name, so there is one line for each name, with what stands best for it: the one with which something is wrong, else the
 * one that has run longest, else the one that has waited longest, else the last one. Whoever types the number of a job gets that run itself. */
function mine(typed) {
  const a = use('/api/runs', { hours: FAR }, { every: 600, slot: 'find' }), s = state.snap, me = s.config.user_name, t = now();
  mine.busy = a.pending && !a.data;
  const all = memo('find.runs', [a.data, s], () => { const out = new Map(); for (const r of [...(s.jobs || []), ...(s.recent || [])].filter((j) => !me || j.mine)) out.set(keyOf(r), r); for (const r of rowsOf(a.data)) if (!out.has(keyOf(r))) out.set(keyOf(r), r); return [...out.values()]; });
  if (ID.test(typed)) return all.filter((r) => r.name.toLowerCase().includes(typed.toLowerCase())).slice(0, 40).map((r) => entry(r, { words: r.name, also: r.name }));
  const wrong = worries();
  return memo('find.names', [all], () => {
    const by = new Map(), last = (r) => endOf(r) ?? r.created;
    for (const r of all) { const own = by.get(titleOf(r)); if (own) own.push(r); else by.set(titleOf(r), [r]); }
    return [...by.values()].map((list) => {
      const run = list.filter(isRunning), wait = list.filter(isQueued), one = run.length ? run.reduce((x, y) => x.started <= y.started ? x : y) : wait.length ? wait.reduce((x, y) => x.created <= y.created ? x : y) : list.reduce((x, y) => last(x) >= last(y) ? x : y);
      return { one, n: list.length, busy: run.length > 1 ? `${num(run.length)} 个在跑` : !run.length && wait.length > 1 ? `${num(wait.length)} 个在排队` : null, weight: run.length ? 90 : wait.length ? 80 : Math.max(0, 30 - (t - last(one)) / DAY * 4), rank: run.length ? 2e4 : wait.length ? 1e4 : 0 };
    });
  }).map(({ one, n, busy, weight, rank }) => { const w = wrong.get(titleOf(one)); return entry(w ? w.r : one, Object.assign({ id: 'name-' + titleOf(one), also: n > 1 ? `${num(n)} 次` : null, note: busy || howLong(one), weight, rank, strict: true }, w && { mark: w.mark, note: w.note, rank: w.rank })); });
}

/* The last times cards of mine were taken in numbers. They are found by what they are, not by the cluster in their line. */
function waves() {
  const s = state.snap, a = s.config.user_name ? use('/api/runs', { hours: FAR }, { every: 600, slot: 'find' }) : {};
  return wavesOf(a.data && a.data.waves).slice(-5).reverse().map((w) => ({ id: 'wave-' + w.key, group: '回收潮', title: `${when(w.t)} ${w.name}`, about: '回收潮 收回 被收回 正在回收 huishouchao hsc shouhui', icon: 'flag', weight: 50, run: () => openWave(w) }));
}

/* The states, as filters of 任务. What is over counts for a day, as it does there. */
function states() {
  const s = state.snap;
  if (!s.config.user_name) return [];
  const a = use('/api/runs', { hours: FAR }, { every: 600, slot: 'find' }), idle = cards().list.filter(isIdle).length;
  const n = memo('find.states', [s, a.data], () => { const out = {}, add = (k) => { out[k] = (out[k] || 0) + 1; }; for (const j of s.jobs || []) if (!s.config.user_name || j.mine) add(isRunning(j) ? 'running' : 'queued'); for (const r of rowsOf(a.data)) if (isNum(r.ended) && r.ended > now() - DAY) add(outcomeOf(r)); return out; });
  return [...STATES.map(([id, title, sounds]) => ({ id: 'state-' + id, group: '按状态看', title, words: sounds, icon: 'jobs', weight: 20, note: `${id === 'running' || id === 'queued' ? '' : '近 24 小时 '}${num(n[id] || 0)} 个`, run: () => go('jobs', { state: id }) })),
    idle ? { id: 'state-idle', group: '按状态看', title: '没在算的卡', words: 'meizaisuan kongzhe 空着 占着显存 闲着 idle', icon: 'wall', weight: 20, note: `${num(idle)} 张`, run: () => go('wall') } : null].filter(Boolean);
}

/* --------------------------------------------------- places, settings, words */

function places() {
  const s = state.snap;
  return [...projects().map((p) => ({ id: 'project-' + p.id, group: '项目', title: p.name, words: p.id, color: p.color, note: `${num(p.running_gpus)} 张在用`, weight: 45, run: () => go('jobs', { project: p.id }) })),
    ...(s.users || []).map((u) => ({ id: 'user-' + u.user, group: '成员', title: u.user, icon: 'members', note: `${num(u.running_gpus)} 张在用`, run: () => go('members', { user: u.user }) })),
    ...(s.clusters || []).map((c) => ({ id: 'cluster-' + c.name, group: '集群', title: clusterShort(c.name), words: `${c.name} ${c.display_name || ''}`, icon: 'clusters', note: c.name, run: () => go('clusters', { cluster: c.name }) }))];
}
/** Every row of 设置, with the section it stands in. What is asked for by the same word is rather a job or a page than its switch. */
const sections = () => findable().map((x) => ({ id: `setting-${x.section}-${x.at || ''}`, group: '设置', title: x.label, words: x.words, icon: 'settings', note: x.at ? x.title : null, weight: x.at ? -450 : 10, run: () => go('settings', { section: x.section, at: x.at }) }));
const words = () => [...WORDS.map(([title, text, more]) => ({ id: 'word-' + title, group: '名词', title, words: `${text} ${more || ''}`, text, icon: 'help', run: () => toggleHelp(true, 'words', title) })),
  ...marks().map(([id, title, text]) => ({ id: 'mark-' + id, group: '记号', title, words: text, text, icon: 'help', run: () => toggleHelp(true, 'marks', id) }))];

/* ------------------------------------------------------- before anything is typed */

function urgent() {
  const idle = cards().list.filter(isIdle).sort((a, b) => b.idleMin - a.idleMin), wait = waiting().sort((a, b) => a.of.created - b.of.created)[0], due = wait ? forecast().eta.get(wait.key) : null;
  return [...idle.slice(0, 3).map((x) => ({ id: 'idle-' + x.key, group: '现在', title: x.title, mark: icon(SIGNS[x.state], 'warn'), note: stillFor(x) + '没在算', about: '没在算 空着 占着显存 闲着 现在 meizaisuan idle', run: () => go('wall', { card: x.key }) })),
    wait ? { id: 'wait', about: '等得最久 等得太久 排队太久 现在 zuijiu', group: '现在', title: wait.title, mark: phase(wait.of), note: `等得最久，${spanSec(now() - wait.of.created)}${due && isNum(due.p50) ? `，约 ${when(now() + due.p50 * 60)} 开跑` : ''}`, run: () => openRun(wait.of) } : null].filter(Boolean);
}
const seen = () => looked().filter((r) => keyOf(r) !== route.args.job).slice(0, 3).map((r) => entry(runByKey(keyOf(r)) || r, { group: '刚看过' }));
