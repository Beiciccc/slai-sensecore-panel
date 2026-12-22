/* 显卡: every card of mine as a cell with what it measures now, below each tray what its cards did over the last hours, and
 * one card closely: as a package with its memory stacks, among all the others, and with its own course. A handful of cards has no
 * need of that: every run gets a basin with its cards, what is known about it, and all that they measured, and opens as a whole. The
 * cards of one job stand in one basin, over one time. On a computer that cannot take readings the same picture shows how long every
 * card has run, and what its chances are. What was taken within the last hour is named at the foot, with what there is to do about it.
 *
 * The address: hours, show (the measure that gives the colours, the utilization on every new visit), card, project. */

import { h, classes, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { state, use } from '../core/data.js';
import { afterwards, average, byProject, cards, isIdle, restText, shadeOfAge, SIGNS, slices, STATES, stillFor, takenLately } from '../core/cards.js';
import { ago, clamp, clock, DASH, isNum, join, monthDay, now, num, quotaText, spanMin, spanParts, spanSec, stamp, stampFull, sum, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { bySlot, clusterShort, isDebug, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { asked, first, forecast, waiting } from '../core/queue.js';
import { range, setRange } from '../core/range.js';
import { sampleNow, sampling } from '../core/refresh.js';
import { route, setArgs, go } from '../core/router.js';
import { rowsOf, stopCommand, tailsOf } from '../core/runs.js';
import { saidAbove, whyMissed, whyUnread } from '../core/status.js';
import { BarChart } from '../charts/bars.js';
import { ramp, timeTicks } from '../charts/core.js';
import { Abreast, Scope } from '../charts/scope.js';
import { lanes, Wall } from '../charts/wall.js';
import { BRIDGE, Weave } from '../charts/weave.js';
import { empty, facts, legend, longName, pending, projectTag, SUBMIT, swatch, WHERE } from '../parts/bits.js';
import { cardTip, lostTip, programs, roomOf } from '../parts/cards.js';
import { button, seg } from '../parts/controls.js';
import { openRun, runTip } from '../parts/drawer.js';
import { chanceFigure, chanceOf, chanceText, earlier, fate, livesOn, outlook, stayText } from '../parts/fate.js';
import { icon } from '../parts/icons.js';
import { packageOf, rug } from '../parts/package.js';
import { panel } from '../parts/panel.js';
import { copyText } from '../parts/share.js';
import { sockets } from '../parts/sockets.js';

const HOUR = 3600;
/** What a card measures now: nothing at all where its last reading is missing or too old. */
const latest = (id) => (x) => x.state === 'none' ? null : x[id];
/* What can be measured on a card: its scale, the width of a step in the distribution, and the figure that stands for all cards.
 * Rose is the colour of work, so only the utilization has it. */
const METRICS = {
  util: { name: '利用率', unit: '%', lo: 0, hi: 100, step: 5, at: 1, ramp: ['--u', 4], all: ['平均利用率', (l) => average(l, (x) => x.util), '%'], past: ['平均', (v) => sum(v) / v.length] },
  mem: { name: '显存', unit: '%', lo: 0, hi: 100, step: 5, at: 2, ramp: ['--m', 4], all: ['平均显存', (l) => average(l, (x) => x.mem), '%'], past: ['平均', (v) => sum(v) / v.length] },
  temp: { name: '温度', unit: ' °C', lo: 20, hi: 90, step: 5, at: 3, ramp: ['--m', 4], all: ['最高温度', (l) => most(l, latest('temp')), '°C'], past: ['最高', (v) => v.reduce((a, b) => Math.max(a, b))] },
  power: { name: '功率', unit: ' W', lo: 0, hi: 700, step: 50, at: 4, ramp: ['--m', 4], all: ['合计功率', (l) => { const v = l.map(latest('power')).filter(isNum); return v.length ? sum(v) / 1000 : null; }, 'kW', 1] },
};
/* What is known about a card without a reading. */
const AGE = { name: '已跑', unit: ' 小时', lo: 0, hi: 24, step: 1, ramp: ['--m', 4], shade: shadeOfAge };
const IDS = Object.keys(METRICS), RANGES = [[6, '6 小时'], [24, '24 小时'], [72, '3 天']], LENGTHS = RANGES.map((r) => r[0]);
/** What a group of cards comes to, by the same rule as the figure for all of them. */
const total = (id, list) => {
  if (id === 'age') { const v = average(list, (x) => x.age); return isNum(v) ? spanMin(v * 60) : ''; }
  const [, sum, unit, digits] = METRICS[id].all, v = sum(list);
  return isNum(v) ? num(v, digits || 0) + (unit === '%' ? unit : ' ' + unit) : '';
};
/** What all readings of these cards over the range come to, null where there are none. */
const over = (id, list) => memo('wall.over ' + id, [list], () => { const v = METRICS[id].past ? list.flatMap((x) => (x.hist[id] || []).filter(isNum)) : []; return v.length ? METRICS[id].past[1](v) : null; });
const most = (list, f) => { const v = list.map(f).filter(isNum); return v.length ? Math.max(...v) : null; };
const share = (m, v) => m.shade ? m.shade(v) : clamp((v - m.lo) / (m.hi - m.lo), 0, 1);
const full = (m, v) => !isNum(v) ? DASH : m === AGE ? spanMin(v * 60) : num(v) + m.unit;
const st = local('wall', { over: null, from: null, bin: null, pin: null, show: null });
const below = lanes(), GUTTER = 40;
/** The cards of one job belong together: [[card, …], …]. */
const jobsIn = (list) => [...list.reduce((out, x) => out.set(x.run, [...(out.get(x.run) || []), x]), new Map()).values()];
/* How much of the page a job takes, measured in jobs with one card. More than six of these are a wall. */
const takes = (own) => Math.max(1, 0.1 + 0.3 * own.length);
const isFew = (list) => { const jobs = jobsIn(list); return jobs.every((own) => own.length <= 8) && sum(jobs, takes) <= 6; };
/** Readings are taken on this computer, but there has not been one of these cards yet. */
const early = (c) => !c.blind && c.n > 0 && c.list.every((x) => x.state === 'none' && !x.hist.util.some(isNum));
const rangeName = (hours) => hours === 72 ? '近 3 天' : `近 ${hours} 小时`;

/* The measure stands in the address and not among the settings: whoever looked at the temperature once finds rose cards again tomorrow. */
const painted = () => IDS.includes(route.args.show) ? route.args.show : 'util';
const paint = (id) => { setArgs({ show: id === 'util' ? null : id }, true); st.set({ show: null, pin: null, bin: null }); };

export function tools() {
  const g = state.snap.gpu || {}, r = g.round, at = g.summary && g.summary.newest_at, elsewhere = !!g.elsewhere && !g.running, busy = g.running || sampling.on || elsewhere, c = cards(), { list } = c, few = isFew(list), young = early(c), reach = seg({ label: '看多久', value: range('wall_hours', 6, LENGTHS), options: RANGES, onChange: (v) => setRange('wall_hours', v) });
  // Without readings the page itself says so, and a handful of cards then has nothing to show over the hours.
  if (!list.length) return [];
  if (g.reason || c.blind) return few ? [] : [reach];
  return [h('button', { key: 'now', type: 'button', class: classes('btn', 'is-quiet', busy && 'is-busy'), disabled: busy, title: elsewhere ? '同一个数据目录下的另一份面板正在采，采完这里就有' : [r && r.failed ? `上一轮 ${num(r.failed)} 个任务没读到（${whyMissed(r.errors)}）` : null, nextRound(), '点一下现在就采'].filter(Boolean).join('，'), onclick: sampleNow }, icon('refresh'),
    elsewhere ? '另一份面板在采' : g.running && r && r.planned ? `正在采 ${num(r.sampled || 0)}/${num(r.planned)}` : isNum(at) ? `${ago(at)}采样` : '还没采样'),
  few || young ? null : seg({ label: '格子和下面的条按什么上色', value: painted(), options: IDS.map((k) => [k, METRICS[k].name, `按${METRICS[k].name}上色`]), onChange: paint, class: 'w-paint' }), few && young ? null : reach];
}

export function view() {
  const s = state.snap, hours = range('wall_hours', 6, LENGTHS), show = painted(), some = cards(hours), few = isFew(some.list), c = !few && !some.blind && (show === 'temp' || show === 'power') ? cards(hours, true) : some;
  if (!c.list.length) return takenLately().length ? emptied(takenLately()) : nothing();
  const blind = c.blind || early(c), id = blind ? 'age' : show, m = METRICS[id] || AGE, by = grouping(s), of = blind ? (x) => x.age : latest(id), groups = groupsOf(c.list, by), inOrder = groups.flatMap((q) => q.cards), one = chosen(c.list), still = id === 'util' ? c.list.filter(isIdle) : [], bins = spread(c.list, m, of);
  const lost = takenLately(), marked = signsOf(c.list, lost, by), lit = st.bin === null ? st.pin : st.bin, meant = lit === null ? null : lit === 'still' ? still.map((x) => x.key) : typeof lit === 'string' ? (marked.find((q) => q.id === lit) || {}).keys : bins[lit] && bins[lit].map((x) => x.key);
  const own = lit === null && route.args.project ? [...c.list.map((x) => [x.key, x]), ...lost.map((x) => ['lost:' + x.key, x])].filter(([, x]) => project(x.project).id === route.args.project).map(([k]) => k) : [];
  // The cards of what is pinned have all gone elsewhere: then nothing is pinned any more.
  if (st.pin !== null && lit === st.pin && !(meant && meant.length)) after(() => st.set({ pin: null }));
  const focus = meant && meant.length ? new Set(meant) : own.length ? new Set(own) : null;
  if (id !== 'util' && !blind && !few) undoes(() => paint('util'));
  if (own.length) undoes(() => setArgs({ project: null }, true));
  if (route.args.card) undoes(() => look(null));
  if (st.pin !== null) undoes(() => st.set({ pin: null, bin: null }));
  const on = { groups, inOrder, one, focus, lost, marked, id, m, of, by, hours, c, bins, still, blind };
  return few ? handful(on) : [wall(on), closely(on)];
}

/** Nothing runs, and nothing was taken a short while ago. */
function nothing() {
  if (slices().length) return shared(slices());
  const list = waiting(), next = list.length ? first(list, forecast().eta) : null;
  return h('section', { class: 'panel w-none' }, list.length ? sockets('现在没有卡在用', { note: `${asked(list).text}在排队${next ? `，约 ${clock(now() + next.p50 * 60)} 开跑第一张` : ''}`, action: { text: '看排队', run: () => go('jobs', { state: 'queued' }) } })
    : sockets('现在没有卡在用', { note: SUBMIT, action: WHERE }));
}

/** Only slices of cards are at work. */
function shared(list) {
  const n = sum(list, (x) => x.parts);
  return panel({ id: 'cards', class: 'is-lead w-cards is-few', name: 'MIG', label: '每份 MIG 一行', start: [head([[num(n), '份', 'MIG 在跑', '没有整卡在用']])] }, list.length <= 4 ? h('div', { class: 'w-shares' }, list.map((x) => slice(x, [5, 3, 2, 2][list.length - 1]))) : sliced(list, true),
    h('p', { class: 'w-slice-note' }, 'MIG 是一张卡切成的几份，不算进卡数。读不到一份 MIG 的利用率，忙不忙看日志'));
}
/** One of a few slices, as large as there is room: its memory, a cell for each GiB. */
function slice(x, rows) {
  const { total, used } = gibOf(x), room = roomOf(x);
  return h('article', { key: x.run, class: 'w-share', 'aria-label': x.title, onclick: (e) => { if (!String(getSelection())) openRun(x.of, e.currentTarget.querySelector('.w-more')); } }, h('div', null, h('h3', null, longName(x.title)), h('p', { class: 'cmeta' }, projectTag(x.project), h('span', { title: x.clusterName || x.cluster }, clusterShort(x.clusterName || x.cluster))),
    h('p', { class: 'cmeta' }, isNum(x.started) ? `${when(x.started)} 开跑，已跑 ${spanSec(now() - x.started)}` : null), h('button', { type: 'button', class: 'w-more', onclick: (e) => { e.stopPropagation(); openRun(x.of, e.currentTarget); } }, state.snap.config.logs_enabled === false ? '详情' : '详情和日志', icon('right')),
    room ? h('p', { class: 'fact' }, h('b', { class: 'num' }, room.used, h('i', null, 'GiB')), h('span', null, `显存，一共 ${room.total} GiB，一格 1 GiB`)) : h('p', null, unreadOf(x)),
    h('p', { class: 'cmeta' }, [isNum(x.util) ? `利用率 ${num(x.util)}%` : null, isNum(x.temp) ? `${num(x.temp)} °C` : null, isNum(x.power) ? `${num(x.power)} W` : null, programs(x)].filter(Boolean).join('，'))),
  h('div', { class: 'w-gibs', 'aria-hidden': 'true', style: { '--cols': Math.ceil((total || 40) / rows) } }, Array.from({ length: total || 40 }, (_, i) => h('i', { key: i, class: i < used ? 'is-used' : null }))));
}
const gibOf = (x) => { const g = x.got, total = g && isNum(g.total) ? Math.round(g.total) : 0; return { total, used: total && isNum(g.used) ? Math.round(g.used) : 0 }; };
/** Why a slice has no reading; nothing where no card is sampled at all, that is said once above. */
const unreadOf = (x) => state.snap.gpu.reason ? null : x.missed ? `没读到：${whyUnread(x.missed.kind)}` : '还没采样';
/** A line for every slice: what it has of the memory, a cell for each GiB. Pressed it opens the run. */
const sliced = (list, alone) => list.length ? h('ul', { key: 'slices', class: classes('w-slices', alone && 'is-alone') }, list.map((x) => {
  const { total, used } = gibOf(x), room = roomOf(x);
  return h('li', { key: x.run }, h('button', { type: 'button', class: 'w-slice', onclick: (e) => openRun(x.of, e.currentTarget) }, h('b', null, longName(x.title)), projectTag(x.project), h('span', { class: 'w-slice-at' }, `${num(x.parts)} 份 MIG，${isNum(x.started) ? `已跑 ${spanSec(now() - x.started)}` : clusterShort(x.clusterName || x.cluster)}`),
    total ? h('span', { class: 'w-gib', 'aria-hidden': 'true' }, Array.from({ length: total }, (_, i) => h('i', { key: i, class: i < used ? 'is-used' : null }))) : h('span', { class: 'w-slice-at' }, unreadOf(x)),
    room ? h('span', null, '显存 ', h('b', { class: 'num' }, room.used), ` / ${room.total} GiB`) : null, isNum(x.util) ? h('span', null, '利用率 ', h('b', { class: 'num' }, num(x.util)), '%') : null, isNum(x.temp) ? h('span', null, h('b', { class: 'num' }, num(x.temp)), ' °C') : null, h('span', null, programs(x)), icon('right')));
})) : null;

/* ------------------------------------------------------------ how to group */

const lentOut = (s) => !!s.pool && (s.jobs || []).some((j) => j.mine && j.serving && j.serving !== j.project);
function grouping(s) {
  const by = pref('wall_by', 'project', ['project', 'cluster', 'serving']);
  return by === 'serving' && !lentOut(s) ? 'project' : by;
}

/** In every tray the card that has run longest comes first, so a card keeps its place while its readings change. */
function groupsOf(list, by) {
  const age = (a, b) => (a.started || 0) - (b.started || 0) || (a.key < b.key ? -1 : 1);
  if (by !== 'cluster') return byProject((by === 'serving' ? list.map((x) => Object.assign({}, x, { project: x.serving || x.project, owner: x.project })) : list.slice()).sort(age));
  const out = new Map();
  for (const x of list.slice().sort((a, b) => bySlot(project(a.project), project(b.project)) || age(a, b))) {
    if (!out.has(x.cluster)) out.set(x.cluster, { id: x.cluster, name: clusterShort(x.cluster), full: x.clusterName || x.cluster, color: null, cards: [] });
    out.get(x.cluster).cards.push(x);
  }
  return [...out.values()].sort((a, b) => isDebug(a.id) - isDebug(b.id) || (a.id < b.id ? -1 : 1));
}

/** A small square on the tile says what the tray does not: the project, or whose work a lent card does. */
const markOf = (x, by) => by === 'cluster' ? project(x.project).color : by === 'serving' ? (x.owner !== x.project ? project(x.owner).color : null) : x.serving && x.serving !== x.project ? project(x.serving).color : null;

/** The card looked at closely: the one in the address, else the one that has done nothing for the longest time, else the least busy one. */
function chosen(list) {
  const want = route.args.card, own = want && (list.find((x) => x.key === want) || list.find((x) => x.run === want || x.job === want));
  if (own) return own;
  const idle = list.filter(isIdle).sort((a, b) => b.idleMin - a.idleMin), known = list.filter((x) => x.util !== null && x.state !== 'new').sort((a, b) => a.util - b.util);
  return idle[0] || known[0] || list.slice().sort((a, b) => b.age - a.age)[0];
}
const look = (key) => setArgs({ card: key }, true);
const point = (from) => (key) => { if (st.over !== key || st.from !== from) st.set({ over: key, from: key ? from : null }); };

/* ---------------------------------------------------------------- the wall */

/** Names are told apart by their ends, those of one tray among each other. */
const endsOf = (groups) => memo('wall.ends', [groups.map((g) => g.cards.map((x) => x.key + x.title).join()).join('|')], () => new Map(groups.flatMap((g) => { const t = tailsOf(g.cards.map((x) => x.title)); return g.cards.map((x, i) => [x.key, t[i]]); })));

function wall(on) {
  const { groups, one, focus, lost, id, m, of, by, c, blind } = on, some = c.list.length <= 18, gone = new Map(lost.map((x) => ['lost:' + x.key, x])), home = (x) => by === 'cluster' ? x.cluster : project(x.project).id, ends = endsOf(groups);
  const tile = (x) => ({ key: x.key, v: isNum(of(x)) ? share(m, of(x)) : null, text: isNum(of(x)) ? some ? full(m, of(x)) : num(of(x), m === AGE && of(x) < 10 ? 1 : 0) : '', tail: ends.get(x.key).tail, head: ends.get(x.key).head, name: some ? x.title : null, word: some ? blind ? '已跑' : isIdle(x) ? '没在算 ' + stillFor(x) : x.state === 'none' ? '还没采样' : x.state === 'new' ? '刚开跑' : id === 'util' ? `显存 ${full(METRICS.mem, x.mem)}` : `利用率 ${full(METRICS.util, x.util)}` : null, hist: some ? x.hist[id === 'mem' ? 'mem' : 'util'].map((v) => isNum(v) ? v / 100 : null) : null, level: x.state === 'stall' && isNum(x.mem) ? x.mem / 100 : 0, state: !blind && (id === 'util' || x.state === 'none') ? x.state : 'ok', flag: id !== 'util' && isIdle(x) ? x.state : null, mark: markOf(x, by),
    label: `${x.title}，${isNum(of(x)) ? m.name + ' ' + full(m, of(x)) : '还没采样'}` });
  const at = new Map(c.list.map((x) => [x.key, x])), lent = lentOut(state.snap);
  const group = seg({ label: '怎么分组', value: by, options: lent ? [['project', '按谁的卡'], ['cluster', '按集群'], ['serving', '按在跑谁的任务', '共用卡池里，一张卡可以替别的项目跑任务']] : [['project', '按项目'], ['cluster', '按集群']], onChange: (v) => setPref('wall_by', v) });
  return panel({ id: 'cards', class: classes('is-lead w-cards', some && 'is-some'), name: '显卡', label: '每张卡一格',
    start: [blind ? ages(c.list) : measures(on), distribution(on)],
    table: () => listed(c.list),
  }, blind ? unread(on, '下面每格是一张卡已经跑了几小时') : null, h('div', { class: 'w-bar' }, signs(on), group),
  h(Wall, { label: `每张卡一格，颜色是${m.name}`, numbers: true, ramp: m.ramp, gutter: GUTTER, lanes: below, head: 47, selected: one.key, over: st.from === 'weave' ? st.over : null, focus, max: 84,
    groups: groups.map((g) => ({ id: g.id, name: g.name, color: g.color, value: num(g.cards.length), note: total(id, g.cards), cards: g.cards.map(tile), lost: lost.filter((x) => home(x) === g.id).map((x) => some ? Object.assign({ name: x.title, tail: tailsOf([x.title])[0].tail, word: ago(x.ended) + '被收回' }, x) : x) })),
    tip: (k) => at.has(k) ? cardTip(at.get(k), c.step) : gone.has(k) ? lostTip(gone.get(k)) : null, onPick: (k) => { if (gone.has(k)) openRun(gone.get(k).of); else look(k); }, onHover: point('wall'), onGroup: (g) => go(by === 'cluster' ? 'clusters' : 'jobs', by === 'cluster' ? { cluster: g } : { project: g }) }),
  weave(on, at, ends), sliced(slices()));
}

/** The cards as a table, for the menu of the plate. */
const listed = (list) => ({ head: ['任务', '任务名', '项目', '集群', '资源', '容器', { text: '第几张', num: true }, ...IDS.map((k) => ({ text: METRICS[k].name + ' ' + METRICS[k].unit.trim(), num: true })), { text: '显存用了 GiB', num: true }, { text: '显存一共 GiB', num: true }, { text: '进程', num: true }, '开跑', { text: '几分钟没在算', num: true }, '几点读的'],
  rows: list.map((x) => [x.title, x.job, project(x.project).name, x.clusterName || x.cluster, quotaText(x.quota), (/(worker|master)-\d+$/.exec(x.worker || '') || [''])[0], x.gpu + 1, ...IDS.map((k) => latest(k)(x)), ...['used', 'total', 'procs'].map((k) => x.got ? x.got[k] : null), stamp(x.started), isIdle(x) ? Math.round(x.idleMin) : null, x.got ? stamp(x.got.at) : null]) });

/** The measure that was chosen leads, the others stand beside it: what all cards come to now. Each of them gives the cells its colour. */
function measures({ c, id }) {
  const read = c.list.filter((x) => isNum(x.util)).length, n = c.list.length;
  return h('div', { class: 'lead w-figs', role: 'radiogroup', 'aria-label': '颜色表示什么' }, IDS.map((k) => {
    const [name, all, unit, digits] = METRICS[k].all, v = all(c.list), on = k === id;
    return h('button', { key: k, type: 'button', role: 'radio', class: on ? 'w-lead' : 'fact', 'aria-checked': String(on), title: on ? null : `按${METRICS[k].name}上色`, onclick: () => paint(k) },
      h('b', { class: classes('num', on && 'big') }, isNum(v) ? num(v, digits || 0) : DASH, h('i', null, unit)), on ? h('span', { class: 'lead-cap' }, h('small', null, read < n ? `${num(n)} 张卡，读到 ${num(read)} 张` : `${num(n)} 张卡`), `现在的${name}`) : h('span', null, name));
  }));
}

/** What stands on the cells besides their colour: [{id, name, n, keys}], only what there is. */
function signsOf(list, lost, by) {
  const of = (f) => list.filter(f).map((x) => x.key), is = (id) => ({ id, name: STATES[id], keys: of((x) => x.state === id) }), lent = by === 'cluster' ? [] : of((x) => x.serving && x.serving !== x.project);
  return [is('idle'), is('stall'), is('new'), ...(list.every((x) => x.state === 'none') ? [] : [{ id: 'none', name: STATES.none, keys: of((x) => x.state === 'none' && !x.missed && !isNum(x.was)) }, { id: 'missed', name: '没读到', keys: of((x) => x.state === 'none' && !!x.missed) }, { id: 'aged', name: '读数旧了', keys: of((x) => x.state === 'none' && !x.missed && isNum(x.was)) }]),
    { id: 'lost', more: '近 1 小时', name: '被收回', keys: lost.map((x) => 'lost:' + x.key) }, { id: 'lent', name: by === 'serving' ? '别的项目交的卡' : '替别的项目跑', keys: lent }].filter((q) => q.keys.length);
}
const SIGN = { idle: () => icon('ring', 'warn'), stall: () => icon('halt', 'warn'), new: () => icon('fresh'), none: () => h('i', { class: 'dash-key' }), missed: () => h('i', { class: 'dash-key' }), aged: () => h('i', { class: 'dash-key' }), lost: () => icon('taken', 'crit'), lent: () => h('i', { class: 'corner-key' }) };

/** They in words, with how many there are. Pointing at one lights its cards. */
function signs({ marked, by, c }) {
  const own = by === 'cluster' ? byProject(c.list) : [];
  return h('div', { class: 'w-signs' }, marked.map((q) => h('button', { key: q.id, type: 'button', 'aria-pressed': String(st.pin === q.id), onpointerenter: () => st.set({ bin: q.id }), onpointerleave: () => st.set({ bin: null }),
    onclick: () => st.set({ pin: st.pin === q.id ? null : q.id, bin: null }) }, SIGN[q.id](), h('span', null, q.more ? h('i', null, q.more) : null, q.name), h('b', null, num(q.keys.length)))),
  own.length > 1 ? legend(own.map((p) => ({ id: p.id, name: p.name, color: p.color }))) : null);
}

/** Without readings: how long the cards have run, in figures. */
function ages(list) {
  const own = list.map((x) => x.age).filter(isNum), young = own.filter((v) => v < 1).length, some = own.length > 1;
  return head([[...spanParts(sum(own) / own.length * 60), some ? '平均已跑' : '已跑', `${num(list.length)} 张卡`], some && [...spanParts(Math.max(...own) * 60), '跑得最久'], young > 0 && [num(young), '张', '不到 1 小时']]);
}

/* ----------------------------------------------------- a handful of cards */

/** With a few cards every job has a basin: its cards, what is known about it, and what they measured over the last hours. One card, or two,
 *  have room for the course of every measure. More of them, and the cards of one job, are the rows of one table over the same hours: its
 *  heads are written once, in the first basin, and the hours once, in the last. */
function handful(on) {
  const { inOrder, lost, c, blind } = on, jobs = jobsIn(inOrder), alone = jobs.length === 1, units = sum(jobs, takes), bare = !!blind && forgotten(), rows = !blind && (jobs.length > 2 || jobs.some((own) => own.length > 1));
  const once = !blind && !alone, gaps = (jobs.length - 1) * 0.8 + (once ? rows ? 3.4 : 2 : 0), numbered = jobs.some((own) => own.length > 1);
  return panel({ id: 'cards', class: classes('is-lead w-cards is-few', bare && 'is-bare'), name: '显卡', label: '每个任务一格', start: blind ? ages(c.list) : present(on, jobs), table: () => listed(c.list) },
    blind ? unread(on, `下面是${c.list.length > 1 ? '每张卡' : '它'}跑了多久${bare ? '' : '，还能留多久'}`) : null,
    h('div', { class: classes('w-few', bare ? null : alone ? 'is-alone' : units <= 2.4 && 'is-pair'), style: { '--units': units, '--gaps': gaps + 'rem' }, 'data-fade': true }, jobs.map((own, i) => basin(own, on, { alone, rows, numbered, first: !i, last: i === jobs.length - 1 }))),
    losses(runsOf(lost)), sliced(slices()));
}

/** One job. The whole of it opens what else is known about it. */
function basin(own, on, at) {
  const { c, focus, blind } = on, { alone, rows } = at, [x] = own, many = own.length > 1, open = (e) => openRun(x.of, (e.currentTarget || e).closest('.w-one').querySelector('.w-more'));
  return h('article', { key: x.run, class: classes('w-one', many && 'is-job', !alone && rows && at.first && 'is-first', !alone && !blind && at.last && 'is-last', focus && !own.some((y) => focus.has(y.key)) && 'is-dim', own.some((y) => y.key === route.args.card) && 'is-asked'), style: { '--takes': takes(own) }, 'aria-label': x.title,
    onclick: (e) => { if (!e.target.closest('button, .scope') && !String(getSelection())) open(e); } },
    many ? chips(own, on, alone) : h('div', { class: 'w-chip' }, packageOf(x, blind)), identity(own, on, alone),
    blind ? prospects(x) : !c.n ? h('div', { class: 'scope' }, pending(c, 90)) : !own.some(everRead) ? unseen(x) : rows ? abreast(own, on, at, open) : scope(x, on, at, open));
}

/** The card of this job that is pointed at, as a chip or as a lane. */
const litOf = (own) => own.length > 1 && st.from === 'few' && own.some((y) => y.key === st.over) ? st.over : null;

/** The cards of one job next to each other, as they sit on one board. */
function chips(own, { blind }, alone) {
  const lit = litOf(own), across = !alone ? 2 : own.length <= 4 ? own.length : Math.ceil(own.length / 2);
  return h('div', { class: 'w-chips', style: { '--across': across, '--down': Math.ceil(own.length / across) } }, own.map((y, i) => h('div', { key: y.key, class: lit && lit !== y.key ? 'is-dim' : null, onpointerenter: () => point('few')(y.key), onpointerleave: () => point('few')(null) }, packageOf(y, blind, i + 1))));
}

/** Whose cards these are, since when, and for how much longer. */
function identity(own, { blind, c }, alone) {
  const [x] = own, still = !blind && own.every(isIdle), what = state.snap.config.logs_enabled === false ? '详情' : '详情和日志';
  return h('div', { class: 'w-id' },
    h('div', { class: 'w-name' }, h('h3', null, longName(x.title)), h('button', { type: 'button', class: 'w-more', 'aria-label': `${x.title}：${what}`, onclick: (e) => openRun(x.of, e.currentTarget) }, what, icon('right'))),
    h('div', { class: 'cmeta' }, projectTag(x.project), h('span', { title: x.clusterName || x.cluster }, clusterShort(x.clusterName || x.cluster)), h('span', null, quotaText(x.quota)), own.length > 1 ? h('span', null, `${num(own.length)} 张卡`) : null),
    lentTo(x), blind ? null : doing(own), blind ? null : lagging(own), began(x, alone || blind), still || blind ? null : stay(x, alone), still ? remedies(x) : null,
    alone && own.length === 1 ? before(x, 12) : null);
}

function began(x, known) {
  const waited = isNum(x.started) && isNum(x.of.created) ? x.started - x.of.created : 0;
  return !isNum(x.started) ? null : h('p', { class: 'w-since' }, `${when(x.started)} 开跑`, !known ? `，已跑 ${spanMin(x.age * 60)}` : waited > 60 ? `，等了 ${spanSec(waited)}` : null);
}

const everRead = (x) => x.hist.util.some(isNum);
/** What the cards of a job do, where that is not simply computing. That none of them was read yet is said where their course would be. */
function doing(own) {
  return ['idle', 'stall', 'new', 'ok', own.some(everRead) && 'none'].map((s) => {
    const same = own.filter((x) => x.state === s && (s !== 'ok' || pausing(x))), all = same.length === own.length;
    if (!same.length) return null;
    const who = own.length === 1 ? null : all ? `${num(own.length)} 张${s === 'ok' ? '' : '都'}` : `第 ${same.map((x) => own.indexOf(x) + 1).join('、')} 张`;
    return standing(same.reduce((a, b) => b.idleMin > a.idleMin ? b : a), false, who, same.length > 1 ? all ? '这次都' : '这次' : '');
  });
}
/** One low reading alone is no rest yet, by the rule of the notices. */
function pausing(x, several) {
  const lim = { low_util_pct: 5, idle_streak: 2, ...(state.snap.gpu || {}).thresholds };
  if (x.state !== 'ok' || !isNum(x.util) || x.util >= lim.low_util_pct || lim.idle_streak < 2) return null;
  return [h('b', null, several ? `${several}不到 ${num(lim.low_util_pct)}%` : `这次读到 ${full(METRICS.util, x.util)}`), `，连着 ${num(lim.idle_streak)} 次才算没在算`];
}
function standing(x, always, who = null, several = '') {
  const idle = isIdle(x), sign = icon(SIGNS[x.state], x.state === 'ok' ? 'is-small' : ''), next = nextRound(), pause = pausing(x, several);
  if (x.state === 'ok' && !always && !pause) return null;
  return h('p', { key: x.state, class: classes('cid-state', idle && 'is-warn') }, sign, h('span', null, who, x.state === 'none' ? [h('b', null, lacking(x)), next && ['，', h('span', { class: 'nowrap' }, next)]] : pause || [h('b', null, STATES[x.state]), idle ? '，' + restText(x) : x.state === 'new' ? '，还没开始算' : null]));
}
/** Why there is no reading of now. How far they go is seen in the chart beside it. */
const lacking = (x) => x.missed ? '没读到：' + whyUnread(x.missed.kind) : isNum(x.read) ? `读数停在 ${clock(x.read)}` : '还没采样';
/** When there will be one. */
function nextRound() {
  const g = state.snap.gpu || {};
  return g.reason ? null : g.running || sampling.on ? '正在采这一轮' : isNum(g.next_round_at) && g.next_round_at > now() ? `约 ${clock(g.next_round_at)} 采下一轮` : null;
}
const lentTo = (x) => x.serving && x.serving !== x.project ? h('p', { class: 'lent' }, '在跑 ', projectTag(x.serving), ' 的任务') : null;

/** The cards of one job wait for each other, so the one that does clearly less than the others holds up all of them. */
function lagging(own) {
  const all = own.map((x) => over('util', [x])), known = all.filter(isNum), low = all.indexOf(Math.min(...known)), rest = known.length > 1 ? (sum(known) - all[low]) / (known.length - 1) : null;
  return rest === null || rest - all[low] < 10 || isIdle(own[low]) ? null : h('p', { class: 'w-lag' }, `第 ${low + 1} 张拖后：平均 ${num(all[low])}%，其余 ${num(rest)}%`);
}

/** How likely a card stays for six hours more: {spot, ready, chance, text, why, storm}. While its cluster takes cards back nobody can say, and the
 *  records only tell what is usual: that stands in `storm`. */
function outlookOf(x) {
  const l = livesOn(x.cluster, x.quota), ran = isNum(x.age) ? x.age * HOUR : null, v = l && ran !== null ? chanceOf(l, ran) : null, wave = !!l && l.wave;
  return { spot: /spot/i.test(x.quota || ''), ready: use('/api/spot', { hours: 72 }, { every: 60 }).data !== undefined, chance: wave ? null : v, text: wave ? '现在说不准' : v === null ? '说不准' : chanceText(v), why: l && ran !== null ? outlook(l, ran)[2] : '近 3 天的记录还不够',
    storm: wave ? h('p', { key: 'storm', class: 'w-storm' }, icon('wave', 'crit'), h('span', null, join(l.name, '正在回收'), v === null ? null : join('，平时', chanceText(v)))) : null };
}
/** The same as a line. `known`: the figure stands above, among those for the whole page. */
function stay(x, known) {
  const q = outlookOf(x);
  if (!q.spot) return known ? null : h('p', { class: 'w-stay' }, '标准卡，不会被提前收回');
  return !q.ready ? null : [known ? null : h('p', { key: 'stay', class: 'w-stay', title: q.why }, q.storm ? icon('wave', 'crit') : null, '6 小时内不被收回 · ', h('b', null, q.text)), q.storm];
}

/** What there is to do about a card that does nothing: stop it. The panel only gives the command. */
const remedies = (x) => h('div', { class: 'w-acts' }, button('停掉它：复制命令', () => copyText(stopCommand(x.job), '已复制，粘到终端里执行'), { icon: 'copy', hint: stopCommand(x.job) }));

/** One figure leads, the others stand beside it: [[figure, unit, name, the small line above it or the sign before it, what stands before the figure], …]. */
const head = (list) => h('div', { class: 'lead w-figs' }, list.filter(Boolean).map(([v, unit, name, more, pre], i) => i
  ? h('p', { key: name, class: 'fact' }, h('b', { class: /[\d—]/.test(v) ? 'num' : 'w-word' }, pre ? h('i', null, pre) : null, v, unit ? h('i', null, unit) : null), h('span', null, more, name))
  : h('p', { key: name, class: 'w-lead' }, h('b', { class: classes('big num', v === '0' && 'is-nil') }, v, unit ? h('i', null, unit) : null), h('span', { class: 'lead-cap' }, h('small', null, more), name))));

/** What the cards do now, and did over the range. One job alone also says how long it has run and what to expect; of several, what is not as it should be. */
function present({ c, hours }, jobs) {
  const list = c.list, [x] = list, read = list.filter((y) => isNum(y.util)).length, n = `${num(list.length)} 张卡${read < list.length ? `，读到 ${num(read)} 张` : ''}`, v = average(list, (y) => y.util), mean = over('util', list), young = jobs.length === 1 && x.started > c.from;
  const q = outlookOf(x), count = (s) => { const own = list.filter((y) => y.state === s); return own.length ? [num(own.length), '张', STATES[s], icon(SIGNS[s], isIdle(own[0]) ? 'warn' : '')] : null; };
  return head([v === null ? [num(list.length), '张', '卡在用', '现在没有读数'] : [num(v), '%', list.length > 1 ? '现在的平均利用率' : '现在的利用率', n],
    mean === null ? null : [num(mean), '%', young ? '开跑以来平均' : rangeName(hours) + '平均'],
    ...(jobs.length > 1 ? ['idle', 'stall', 'new'].map(count)
      : [isNum(x.age) ? [...spanParts(x.age * 60), '已跑'] : null, !q.spot ? ['标准卡', '', '不会被提前收回'] : !q.ready ? null : q.chance === null ? ['说不准', '', '6 小时内不被收回'] : ((p) => [p[1], p[2], '6 小时内不被收回', null, p[0]])(chanceFigure(q.chance))])]);
}

/** All that is measured on a card, a value for every step of the range. Temperature and power are only in the history of its run. */
function measured(x, c) {
  const a = use('/api/job/history', { key: x.run }, { every: 120, slot: 'few ' + x.run }), all = (a.data && a.data.cards) || [], own = all.find((y) => y.worker === x.worker && y.gpu === x.gpu) || (all.length === 1 ? all[0] : null);
  return memo('wall.measured ' + x.key, [own, x.hist, c.from, c.step, c.n], () => {
    const course = (at) => { const sums = Array.from({ length: c.n }, () => [0, 0]); for (const p of (own && own.points) || []) { const i = Math.min(c.n - 1, Math.floor((p[0] - c.from) / c.step)); if (i >= 0 && isNum(p[at])) { sums[i][0] += p[at]; sums[i][1]++; } }
      const out = sums.map(([v, n]) => n ? v / n : null);
      // The matrix carries a reading on to the next step when that has none of its own; so do these.
      return out.map((v, i) => v ?? (isNum(x.hist.util[i]) ? out[i - 1] ?? out[i + 1] ?? null : null)); };
    return { util: x.hist.util, mem: x.hist.mem, temp: course(METRICS.temp.at), power: course(METRICS.power.at) };
  });
}

/** What both kinds of instrument need to know about the hours: they begin a little before the first of these cards when that is young. */
function hoursOf(x, on, onPick) {
  const { c, hours } = on, cut = cutOf(c.list, c);
  return { cut, t0: c.from + cut * c.step, step: c.step, n: c.n - cut, asked: x.of.created, started: x.started, since: `${when(x.started)} 开跑`, onPick, label: `${x.title} ${rangeName(hours)}的利用率` };
}
const inGib = (x) => { const room = roomOf(x); return room && `${room.used} / ${room.total} GiB`; };
const valueOf = (k, v, x) => [isNum(v) ? num(v) : null, METRICS[k].unit.trim(), k === 'mem' && x ? inGib(x) : null], HEADS = ['平均利用率', '显存', '温度', '功率'];

function scope(x, on, { alone, last }, open) {
  const got = measured(x, on.c), { cut, ...rest } = hoursOf(x, on, open);
  return h(Scope, { ...rest, axis: last, rows: IDS.map((k) => { const m = METRICS[k], main = k === 'util', [figure, unit, more] = valueOf(k, main ? alone ? null : over('util', [x]) : latest(k)(x), x);
    return { id: k, name: main && !alone ? '平均利用率' : m.name, said: m.name, values: got[k].slice(cut), lo: m.lo, hi: m.hi, format: (v) => full(m, v), figure: main && alone ? undefined : figure, unit, more, ramp: m.ramp, rests: main ? x.rests.slice(cut) : null }; }) });
}

function abreast(own, on, { numbered, first, last }, open) {
  const { cut, ...rest } = hoursOf(own[0], on, open), m = METRICS.util, many = own.length > 1;
  return h(Abreast, { ...rest, axis: last, named: first, numbered, lo: m.lo, hi: m.hi, ramp: m.ramp, format: (v) => full(m, v), heads: HEADS, lit: litOf(own), onLight: many ? point('few') : null,
    rows: own.map((x, i) => ({ id: x.key, nth: many ? String(i + 1) : null, name: many ? `第 ${i + 1} 张` : m.name, values: x.hist.util.slice(cut), rests: x.rests.slice(cut), cells: [valueOf('util', over('util', [x])), ...IDS.slice(1).map((k) => valueOf(k, latest(k)(x), x))] })) });
}

/** Where nothing was measured over these hours: why, and when there will be something to see. */
const unseen = (x) => h('div', { class: 'scope is-empty' }, empty(lacking(x), { note: nextRound(), action: resting() ? { text: '现在就采一轮', run: sampleNow } : null }));
const resting = () => !sampling.on && !(state.snap.gpu || {}).running;
/** The same for all cards, and what is seen instead: the first round is still to come, or this computer cannot take readings, or cannot read them now. */
function unread({ c }, instead) {
  const g = state.snap.gpu || {}, r = g.round, first = !c.blind, why = first ? [r && r.failed && resting() ? `上一轮没读到（${whyMissed(r.errors)}）` : '还没有读数', nextRound()].filter(Boolean).join('，')
    : [g.reason_text || (!c.error ? '没有显卡读数' : saidAbove(c.error.message) ? null : c.error.message), '看不到利用率'].filter(Boolean).join('，');
  return h('div', { class: 'w-why' }, icon('info'), h('p', null, `${why}。${instead}`), g.reason === 'disabled' ? button('去设置里打开', () => go('settings', { section: 'cards' })) : first && resting() ? button('现在就采一轮', sampleNow) : null);
}

/* ------------------------------------------------- cards that were taken */

/** Of a job with several cards all go at once: that is one line, with how many they were. Those that nobody submitted again come first. */
function runsOf(lost) {
  const out = new Map();
  for (const x of lost) { const own = out.get(x.run); if (own) own.n++; else out.set(x.run, Object.assign({}, x, { n: 1 })); }
  const again = (x) => afterwards(x.of).kind !== 'none';
  return [...out.values()].sort((a, b) => again(a) - again(b));
}

/** What was taken within the last hour, and what there is to do about it: said once, for all of them. */
function losses(gone) {
  const seen = gone.length > 4 ? 3 : 4, rest = gone.slice(seen);
  return !gone.length ? null : h('div', { class: 'w-lost' }, h('ul', null, gone.slice(0, seen).map((x) => formerly(x)),
    rest.length ? h('li', { key: 'more' }, h('button', { type: 'button', class: 'w-gone is-more', onclick: () => go('jobs', { state: 'taken', hours: 24 }) }, `另外 ${num(sum(rest, (x) => x.n))} 张也被收回了`, icon('right'))) : null), advice(gone));
}
/** The platform does not start again what it took. Where nobody else did, that is said, beside the page that knows where to. */
const advice = (gone) => gone.some((x) => afterwards(x.of).kind === 'none') ? h('div', { class: 'w-then' }, h('p', null, '平台不会自己再交，要接着跑得再交一次'), button(WHERE.text, WHERE.run)) : null;

/** A run that was taken a short while ago keeps its place. `drawn`: when it ran, as a picture. */
function formerly(x, drawn) {
  const then = afterwards(x.of), ran = isNum(x.of.started) ? `跑了 ${spanSec(x.ended - x.of.started)}` : null;
  return h('li', { key: x.run }, h('button', { type: 'button', class: classes('w-gone', drawn && 'is-drawn'), onclick: (e) => openRun(x.of, e.currentTarget) }, icon('taken', 'crit'), h('b', null, longName(x.title)), projectTag(x.project), h('span', { class: 'w-gone-at' }, clusterShort(x.cluster), x.n > 1 ? `，${num(x.n)} 张` : null),
    drawn || null, h('span', null, `${clock(x.ended)} 被收回`, ran ? '，' + ran : null), h('span', { class: 'w-gone-then' }, then.text)));
}

/** Everything was taken within the hour: when each of them ran, and what has become of it. */
function emptied(lost) {
  const gone = runsOf(lost), of = (kind) => sum(gone.filter((x) => afterwards(x.of).kind === kind), (x) => x.n), at = new Map(lost.map((x) => ['lost:' + x.key, x])), few = gone.length <= 24;
  return panel({ id: 'cards', class: 'is-lead w-cards is-few is-emptied', name: '显卡', label: '近 1 小时被收回的卡', start: [head([['0', '', '张卡在用', `近 1 小时被收回 ${num(lost.length)} 张`], ...[['waits', '又在排队'], ['done', '后来跑完'], ['none', '没有再排队']].map(([kind, name]) => of(kind) ? [num(of(kind)), '张', name] : null)]), advice(gone)] },
  few ? courses(gone) : h(Wall, { label: '近 1 小时被收回的卡，一格一张', numbers: true, ramp: ['--u', 4], head: 47, max: 84, focus: null, selected: null,
    groups: byProject(lost.map((x) => Object.assign({}, x))).map((g) => ({ id: g.id, name: g.name, color: g.color, value: num(g.cards.length), note: '张被收回', cards: [], lost: lost.filter((x) => project(x.project).id === g.id) })),
    tip: (k) => at.has(k) ? lostTip(at.get(k)) : null, onPick: (k) => { if (at.has(k)) openRun(at.get(k).of); } }));
}

/** The runs that were taken over the hours in which they ran: that all of them ended together is what one sees first. */
function courses(gone) {
  const to = now(), first = Math.min(...gone.map((x) => x.of.created ?? x.ended)), from = Math.max(to - 24 * HOUR, to - (to - first) * 1.04), at = (t) => clamp((t - from) / (to - from) * 100, 0, 100), part = (a, b, cls) => h('i', { key: cls, class: cls, style: { left: at(a) + '%', width: at(b) - at(a) + '%' } });
  const ticks = timeTicks(from, to, 560, 80).filter((q) => at(q.t) > 4), lines = () => ticks.map((q) => h('i', { key: q.t, class: 'w-tick', style: { left: at(q.t) + '%' } }));
  return h('div', { class: 'w-courses', 'data-fade': true }, h('ul', { style: { '--rows': gone.length } }, gone.map((x) => formerly(x, h('span', { class: 'w-course', style: { '--c': project(x.project).color } }, lines(), isNum(x.of.started) ? [part(x.of.created, x.of.started, 'is-waited'), part(x.of.started, x.ended, 'is-ran')] : null)))),
    h('div', { class: 'w-gone is-drawn is-axis', 'aria-hidden': 'true' }, h('span', { class: 'w-course' }, ticks.filter((q) => at(q.t) < 84).map((q) => h('span', { key: q.t, class: q.day ? 'is-day' : null, style: { left: at(q.t) + '%' } }, q.text)), h('b', null, '现在'))));
}

/* ------------------------------------------------------- card × time */

function weave({ groups, one, focus, id, hours, c, blind }, at, ends) {
  // Temperature and power are only there where the answer has their courses as well.
  const which = c.list.some((x) => x.hist[id]) ? id : 'util', m = METRICS[which];
  if (blind) return lives({ groups, one, focus, hours }, at, ends);
  if (!c.n) return h('div', { class: 'weave is-off' }, pending({ error: c.error, pending: c.pending }, 160));
  // As far back as the oldest card goes: before that there is nothing to see.
  const course = (x) => x.hist[which] || [], old = Math.max(...c.list.map((x) => { const i = course(x).findIndex(isNum); return i < 0 ? 0 : c.n - i; })), n = clamp(old, Math.min(c.n, 24), c.n), t0 = c.from + (c.n - n) * c.step;
  return [h(Weave, { key: 'weave', class: classes(c.old && 'is-old'), label: `每张卡一列，从上往下是${rangeName(hours)}的${m.name}`, lanes: below, gutter: GUTTER, t0, step: c.step, n, ramp: m.ramp, selected: one.key, over: st.from === 'wall' ? st.over : null, focus,
    groups: groups.map((g) => ({ id: g.id, name: g.name, color: g.color, cards: g.cards.map((x) => ({ key: x.key, tail: ends.get(x.key).tail, head: ends.get(x.key).head, values: Array.from({ length: n }, (_, i) => { const v = course(x)[c.n - n + i]; return isNum(v) ? share(m, v) : null; }), rests: which === 'util' ? x.rests.slice(c.n - n) : null })) })),
    tip: (k, i) => { const x = at.get(k), v = x && course(x)[c.n - n + i], t = t0 + i * c.step; return x ? { title: x.title, note: `${project(x.project).name} · ${clusterShort(x.clusterName || x.cluster)}`, rows: [{ name: `${hours > 24 ? stamp(t) : clock(t)} 到 ${clock(t + c.step)}`, value: isNum(v) ? m.name + ' ' + full(m, v) : t + c.step < x.started ? '还没开跑' : '没有采到' }] } : null; },
    onPick: look, onHover: point('weave') }), foot(m, keysOf(c, course, which, n), hours, over(which, c.list))];
}

/** Below the strips: what all of them come to, how to read them, and what their two signs mean where they occur. */
const foot = (m, keys, hours, past) => h('div', { key: 'foot', class: 'w-foot' }, h('span', null, `${rangeName(hours)}的${m.name}`, isNum(past) ? [`，${m.past[0]} `, h('b', null, full(m, past))] : null), h('span', null, '每列一张卡，往下是更早'), keys.gap ? h('span', { class: 'w-key' }, h('i', { class: 'gap-key' }), '没有读数') : null, keys.rest ? h('span', { class: 'w-key' }, h('i', { class: 'rest-key' }), '没在算') : null);
const keysOf = (c, course, which, n) => memo('wall.keys', [c.list, which, n], () => {
  const gap = c.list.some((x) => { let run = 0, on = false; return course(x).some((v) => { if (isNum(v)) { const long = on && run > BRIDGE; on = true; run = 0; return long; } run++; return false; }) || (on && run > BRIDGE); });
  return { gap, rest: which === 'util' && c.list.some((x) => x.rests.slice(c.n - n).some(Boolean)) };
});

/** Without readings a column is the life of the card: it begins where the card began, and gets brighter with every hour. */
function lives({ groups, one, focus, hours }, at, ends) {
  const n = 72, reach = clamp(Math.ceil(Math.max(...[...at.values()].map((x) => x.age || 0)) + 0.2), 2, hours), step = reach * HOUR / n, from = now() - reach * HOUR, age = (x, i) => (from + (i + 0.5) * step - x.started) / HOUR;
  return [h(Weave, { key: 'weave', label: `每张卡一列，从上往下是${rangeName(hours)}，颜色是当时已经跑了多久`, lanes: below, gutter: GUTTER, t0: from, step, n, ramp: AGE.ramp, selected: one.key, over: st.from === 'wall' ? st.over : null, focus,
    groups: groups.map((g) => ({ id: g.id, name: g.name, color: g.color, cards: g.cards.map((x) => ({ key: x.key, tail: ends.get(x.key).tail, head: ends.get(x.key).head, values: Array.from({ length: n }, (_, i) => isNum(x.started) && age(x, i) >= 0 ? shadeOfAge(age(x, i)) : null) })) })),
    tip: (k, i) => { const x = at.get(k), t = from + (i + 0.5) * step; return x ? { title: x.title, note: `${project(x.project).name} · ${clusterShort(x.clusterName || x.cluster)}`, rows: [{ name: hours > 24 ? stamp(t) : clock(t), value: age(x, i) >= 0 ? '已跑 ' + spanMin(age(x, i) * 60) : '还没开跑' }] } : null; },
    onPick: look, onHover: point('weave') }), h('div', { key: 'foot', class: 'w-foot' }, h('span', null, '每列一张卡，往下是更早，颜色是当时已经跑了多久'))];
}

/* --------------------------------------------------------- the distribution */

/** A card that does nothing, or has only just started, is no part of how well the others work: these have a sign, and a column of their own. */
function spread(list, m, of) {
  const n = Math.round((m.hi - m.lo) / m.step), out = Array.from({ length: n }, () => []);
  for (const x of list) if (isNum(of(x)) && !(m === METRICS.util && x.state !== 'ok')) out[clamp(Math.floor((of(x) - m.lo) / m.step), 0, n - 1)].push(x);
  return out;
}

/** The distribution is the key of the colours as well: a column per step, the scale below it. Pointing at a column lights its cards. The columns
 *  share the room there is, what is written keeps its size. */
function distribution({ m, bins, still }) {
  const f = ramp(...m.ramp), high = Math.max(1, still.length, ...bins.map((b) => b.length)), peak = bins.reduce((best, b, k) => b.length > bins[best].length ? k : best, 0), idle = st.pin === null && st.bin === null;
  const turn = (key) => st.set({ pin: st.pin === key ? null : key, bin: null });
  const bin = (key, list, name, at) => { const some = list.length > 0, own = key === 'still', lit = st.pin === key || st.bin === key;
    return h('div', { key, class: classes('bin', own && 'is-still', lit && 'is-lit'), style: { '--h': some ? list.length / high : 0, '--c': own ? null : f(Math.max(0.06, at)), '--s': own ? null : f(at) }, tabindex: some ? '0' : null, role: some ? 'button' : null, 'aria-pressed': some ? String(st.pin === key) : null, 'aria-label': `${name}，${num(list.length)} 张`,
      onpointerenter: () => { if (some) st.set({ bin: key }); }, onpointerleave: () => st.set({ bin: null }), onclick: () => { if (some) turn(key); },
      onkeydown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && some) { e.preventDefault(); turn(key); } } },
      some ? h('i', null, lit || own || (key === peak && idle) ? h('b', null, num(list.length)) : null) : null, own ? h('small', null, name) : null); };
  return h('div', { class: classes('w-dist', st.pin !== null && 'is-pinned'), style: { flexBasis: bins.length * 1.2 + (still.length ? 11 : 6) + 'rem' }, role: 'group', 'aria-label': `${m.name}的分布` },
    still.length ? bin('still', still, '没在算') : null, h('small', { key: 'lo' }, num(m.lo)),
    h('div', { key: 'bins', class: 'w-bins' }, bins.map((list, k) => bin(k, list, `${num(m.lo + k * m.step)} 到 ${full(m, m.lo + (k + 1) * m.step)}`, share(m, m.lo + (k + 0.5) * m.step)))),
    h('small', { key: 'hi' }, m === AGE ? '一天以上' : full(m, m.hi)));
}

/* ------------------------------------------------------- one card closely */

function closely({ one: x, id, c, hours, inOrder, blind }) {
  const show = st.show || id, m = METRICS[show], mates = x.gpus > 1 ? c.list.filter((y) => y.run === x.run) : [], color = ramp('--u', 4), at = inOrder.findIndex((y) => y.key === x.key), step = (d) => () => look(inOrder[(at + d + inOrder.length) % inOrder.length].key);
  const lazy = c.list.filter(isIdle).sort((a, b) => b.idleMin - a.idleMin), bare = !!blind && forgotten(), fresh = !blind && !everRead(x);
  // Before its first reading there is no course: its earlier runs say more. The two parts are only seen in a narrow window, where they stand side by side.
  return panel({ id: 'card', class: classes('w-card', bare && 'is-bare'), picture: false, label: x.title }, h('div', { class: 'w-who' },
    h('div', { class: 'cid' }, h('h3', null, h('button', { type: 'button', title: '任务详情', onclick: (e) => openRun(x.of, e.currentTarget) }, longName(x.title))),
      h('button', { type: 'button', class: 'btn is-bare', 'aria-label': '上一张', title: '上一张', onclick: step(-1) }, icon('left')), h('button', { type: 'button', class: 'btn is-bare', 'aria-label': '下一张', title: '下一张', onclick: step(1) }, icon('right'))),
    h('div', { class: 'cmeta' }, projectTag(x.project), h('span', { title: x.clusterName || x.cluster }, clusterShort(x.clusterName || x.cluster)), h('span', null, quotaText(x.quota)), h('button', { type: 'button', class: 'w-more', onclick: (e) => openRun(x.of, e.currentTarget) }, state.snap.config.logs_enabled === false ? '详情' : '详情和日志', icon('right'))),
    h('div', { class: 'cmeta' }, h('button', { type: 'button', class: 'copy', title: '复制任务名', onclick: () => copyText(x.job, '已复制任务名') }, h('span', { class: 'mono' }, x.job), icon('copy')),
      lentTo(x),
      mates.length > 1 ? h('span', { class: 'mates', role: 'group', 'aria-label': '同一个任务的卡' }, mates.map((y, i) => h('button', { key: y.key, type: 'button', class: classes(y.key === x.key && 'is-on', isIdle(y) && 'is-off'), title: `第 ${i + 1} 张，利用率 ${full(METRICS.util, y.util)}`,
        style: { '--b': y.util === null || isIdle(y) ? 'var(--none)' : color(y.util / 100) }, onclick: () => look(y.key) }))) : null),
    packageOf(x, blind),
    blind ? null : standing(x, true),
    isIdle(x) ? remedies(x) : null), h('div', { class: 'w-what' },
    bare || fresh ? null : blind ? [h('h4', { key: 'h' }, '还能留多久'), prospects(x)] : [h('h4', { key: 'h' }, spanName(x, c, hours) + m.name), course(x, show, m, c)],
    blind || x.state === 'none' ? null : [h('h4', { key: 'rugs' }, '和我的其他卡比'), h('div', { key: 'ticks', class: 'rugs' }, IDS.filter((k) => k !== show).map((k) => rug(k, x, c.list, () => st.set({ show: k }))))],
    facts(about(x, blind), { class: 'cfacts' }), blind || isIdle(x) ? null : outlookOf(x).storm,
    blind || fresh ? before(x, fresh ? 6 : 12) : null),
    lazy.length > 1 || (lazy.length && lazy[0].key !== x.key) ? h('div', { class: 'lazy' }, h('h4', null, `没在算的 ${num(lazy.length)} 张`), h('ul', { 'data-fade': true }, lazy.map((y) => h('li', { key: y.key }, h('button', { type: 'button', 'aria-current': y.key === x.key ? 'true' : null, onclick: () => look(y.key) }, icon(SIGNS[y.state], 'warn'), h('b', null, longName(y.title)), swatch(project(y.project).color), h('span', null, stillFor(y))))))) : null);
}

/** Since when it runs, what is left of its memory, and for how long it is likely to run on. */
function about(x, blind) {
  const ran = isNum(x.age) ? x.age * HOUR : null, q = outlookOf(x), room = blind ? null : roomOf(x), n = programs(x);
  return [['开跑', ran === null ? null : when(x.started)], blind ? null : ['已跑', ran === null ? null : spanSec(ran)],
    room ? ['显存', `用了 ${room.used} GiB，还剩 ${room.left} GiB`] : null, blind || !n ? null : ['进程', isIdle(x) && x.got.procs === 0 ? '没有了，程序已经退出' : n],
    blind || !x.got ? null : ['读数', x.missed ? [`${ago(x.got.at)}的，刚才没读到：`, h('span', { title: x.missed.text }, whyUnread(x.missed.kind))] : `${ago(x.got.at)}的`, stampFull(x.got.at)],
    blind || isIdle(x) || !q.spot || !q.ready ? null : ['6 小时内不被收回', q.text, q.why]];
}

/** Whether the records of the cards before these cannot be read: that is said above, and nothing can be told from them. */
const forgotten = () => { const a = use('/api/spot', { hours: 72 }, { every: 60 }); return a.data === undefined && !!a.error; };

/** Without readings: where this card stands on the way that the cards of its cluster went. */
function prospects(x) {
  const l = livesOn(x.cluster, x.quota), ran = isNum(x.age) ? x.age * HOUR : null, spot = /spot/i.test(x.quota || '');
  if (spot && forgotten()) return null;
  if (!l || ran === null) return h('div', { class: 'fill' }, empty(spot ? '还没有足够的记录来估' : '标准卡，不会被提前收回', { icon: 'chart' }));
  const drawn = fate(l, { age: ran, height: 'fill' });
  return h('div', { class: 'fill w-fate' }, h('div', null, l.wave ? h('p', { class: 'w-storm' }, icon('wave', 'crit'), h('span', null, join(l.name, '正在回收，现在说不准'))) : null, h('p', null, stayText(l, ran))), drawn ? h('div', { class: 'fill' }, drawn) : null);
}

/** Without readings the runs of the same name say most about what to expect of this one: how long each of them ran, and how it ended. */
function before(x, top) {
  const a = use('/api/job/history', { key: x.run }, { every: 300, slot: 'wall before' }), to = state.snap.generated_at;
  const got = a.data && earlier(x.of, rowsOf(a.data.siblings), { slot: 'wall', to, color: project(x.project).color, most: top, tip: (r) => runTip(r, to), open: openRun });
  return got ? h('div', { class: classes('w-before', a.old && 'is-old'), style: { '--runs': Math.min(got.n, top) } }, h('h4', null, '同名的任务', h('span', null, got.head)), got.rows) : null;
}

/** Where a chart of these cards begins: with the range, or a little before their first reading when that came much later. */
function cutOf(list, c) {
  const n = c.n || 72, born = clamp(Math.floor((Math.min(...list.map((x) => x.started || 0)) - c.from) / c.step), 0, n - 1), read = Math.min(...list.map((x) => { const i = x.hist.util.findIndex(isNum); return i < 0 ? n : i; }));
  const from = read < n ? Math.max(born, read) : born;
  return from > n * 0.25 ? Math.max(0, from - Math.ceil((n - from) * 0.06)) : 0;
}

/** What the chart of one card covers: the range, its whole life, or the part of it that was measured. */
function spanName(x, c, hours) {
  const cut = cutOf([x], c);
  return !cut ? rangeName(hours) + '的' : x.started >= c.from + cut * c.step ? '开跑以来的' : '有读数以来的';
}

/** The values of one card over the range from `cut` on: {values, rests, from, old, wait}. */
function valuesOf(x, id, c, slot, cut) {
  const n = c.n || 72, step = c.step, from = c.from + cut * step;
  let values = x.hist[id], old = false, wait = null;
  if (!values) {
    // Temperature and power are only in the history of the run.
    const a = use('/api/job/history', { key: x.run }, { every: 120, slot }), at = METRICS[id].at;
    wait = pending(a, 100);
    old = a.old;
    const own = a.data && a.data.cards && (a.data.cards.find((y) => y.worker === x.worker && y.gpu === x.gpu) || (a.data.cards.length === 1 ? a.data.cards[0] : null));
    const sums = Array.from({ length: n }, () => [0, 0]);
    for (const p of (own && own.points) || []) { const i = Math.floor((p[0] - c.from) / step); if (i >= 0 && i <= n && isNum(p[at])) { const b = sums[Math.min(i, n - 1)]; b[0] += p[at]; b[1]++; } }
    values = sums.map(([a0, k]) => k ? a0 / k : null);
  }
  return { values: values.slice(cut), rests: id === 'util' ? x.rests.slice(cut) : [], from, old, wait };
}

function course(x, id, m, c, slot = 'card', cut = cutOf([x], c)) {
  const { values, rests, from, old, wait } = valuesOf(x, id, c, slot, cut), color = ramp(...m.ramp), hours = values.length * c.step / HOUR, every = [1, 2, 4, 6, 12].find((k) => hours / k <= 6) || 24;
  if (wait) return h('div', { class: 'fill' }, wait);
  if (!values.some(isNum)) return h('div', { class: 'fill' }, empty('这段时间没有读数', { icon: 'chart' }));
  const mark = (t, span) => { const e = Math.ceil(t / HOUR) * HOUR, d = new Date(e * 1000); return e < t + span && d.getHours() % every === 0 ? (d.getHours() ? clock(e) : monthDay(e)) : null; };
  // As many bars as there is room for, each of them the mean of the same number of readings.
  const items = (room) => { const k = Math.max(1, Math.ceil(values.length / room)), span = k * c.step, out = [];
    for (let i = values.length % k; i < values.length; i += k) { const all = values.slice(i, i + k), got = all.filter(isNum), v = got.length ? sum(got) / got.length : null, t = from + i * c.step;
      out.push({ key: t, at: t, to: t + span, title: `${hours > 24 ? stamp(t) : clock(t)} 到 ${clock(t + span)}`, note: v === null ? (t + span < x.started ? '还没开跑' : '没有采到') : null,
        parts: v === null ? [] : [{ id, name: m.name, color: all.every((q, j) => !isNum(q) || rests[i + j]) ? 'var(--warn)' : color(Math.max(0.1, share(m, v))), value: v, least: 2 }] }); }
    return out; };
  // Where the run began; or, when the readings came much later, where they began.
  const read = values.findIndex(isNum), born = Math.max(0, Math.floor((x.started - from) / c.step)), late = read - born > Math.max(2, values.length * 0.08), text = late ? `${when(x.started)} 开跑，${when(from + read * c.step)} 起有读数` : `${when(x.started)} 开跑`;
  return h('div', { class: classes('fill', old && 'is-old') }, h(BarChart, { label: `这张卡近 ${spanMin(hours * 60)}的${m.name}`, height: 'fill', items, pitch: 6, since: isNum(x.started) && (late || x.started > from) ? { at: from + (late ? read : born) * c.step, text } : null, ticks: [0, m.hi / 2, m.hi], total: null, now: true, format: (v) => full(m, v), axis: (v) => v === m.hi && m.unit === '%' ? '100%' : num(v), tick: (it) => mark(it.key, it.to - it.key) }));
}
