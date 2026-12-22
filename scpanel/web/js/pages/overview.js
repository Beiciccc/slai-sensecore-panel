/* 总览: my account at a glance, drawn as a chip. Its two halves are the two clusters, its rows the projects, its cells the
 * cards: the harder one works, the brighter it is. Requests that wait stand at the edge as pins, in the order in which they
 * will start; cards that were taken within the last hour leave a mark where they stood. Below each half stands how that
 * cluster treats a new request and between them where the next one should go, and below the chip the last day with what the
 * queue will bring, what needs attention, and what has happened since somebody looked last. */

import { waitOf, whereTo } from '../core/advice.js';
import { h, classes, el, island, memo, svgEl } from '../core/dom.js';
import { local } from '../core/app.js';
import { state, use } from '../core/data.js';
import { afterwards, average, byProject, byWork, cards, cardsAt, isIdle, lately, shadeOfAge, SIGNS, slices, STATES, stillFor, takenLately } from '../core/cards.js';
import { ago, clamp, clock, isNum, join, listed, num, now, spanMin, spanParts, spanSec, sum, when } from '../core/format.js';
import { bySlot, clusterShort, isDebug, project, projects } from '../core/names.js';
import { pref } from '../core/prefs.js';
import { ahead, asked, forecast, waiting } from '../core/queue.js';
import { range, setRange } from '../core/range.js';
import { go, hashFor } from '../core/router.js';
import { endOf, isRunning, isSlice, rowsOf, tailOf, titleOf, upToDate } from '../core/runs.js';
import { isSeen } from '../core/seen.js';
import { unit } from '../core/size.js';
import { partial, whyUnread } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { hideTip, lastAt, linear, onWidth, pointer, ramp, showTip, told, wide } from '../charts/core.js';
import { outcomeOf } from '../charts/lanes.js';
import { Pins } from '../charts/pins.js';
import { TimeChart } from '../charts/time.js';
import { Wall } from '../charts/wall.js';
import { empty, legend, levelIcon, longName, pending, since, SUBMIT, WHERE } from '../parts/bits.js';
import { cardTip, lostTip, requestTip, roomOf } from '../parts/cards.js';
import { seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { halfText, leftAt, livesOn } from '../parts/fate.js';
import { toggleHelp } from '../parts/help.js';
import { icon } from '../parts/icons.js';
import { mood } from '../parts/mood.js';
import { panel } from '../parts/panel.js';
import { closePop, popOpen, togglePop } from '../parts/pop.js';
import { follow, leads, notices, openNotices, pressing } from '../frame.js';
import { sockets } from '../parts/sockets.js';

const HOUR = 3600, DAY = 86400;
/* part: the part of the cards that is pointed at; notice: the entry whose text is read. */
const st = local('overview', { part: null, notice: null }), RANGES = [[24, '24 小时'], [168, '7 天']], span = () => range('overview_hours', 24, RANGES.map((x) => x[0]));

export function view() {
  const s = state.snap, m = s.summary.mine, c = cards(6), queue = waiting();
  return [chip(s, m, c, queue), day(queue), attention(), sinceThen()];
}

/* -------------------------------------------------------------- the chip */

/** The one or two clusters the chip is made of: those with most of my cards and requests, left to right by name. */
function halves(s, c, queue) {
  const n = new Map();
  for (const x of s.clusters || []) if (x.kind !== 'debug' && !isDebug(x.name)) n.set(x.name, 0);
  for (const x of c.list) if (n.has(x.cluster)) n.set(x.cluster, n.get(x.cluster) + 1);
  for (const x of queue) if (n.has(x.cluster)) n.set(x.cluster, n.get(x.cluster) + x.cards);
  return [...n].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).slice(0, 2).map((x) => x[0]).sort();
}

/** What was taken within the last hour, by project and half. */
function lostOn(sides) {
  const out = new Map();
  for (const x of takenLately()) {
    const side = sides.indexOf(x.cluster), id = project(x.project).id;
    if (side < 0) continue;
    if (!out.has(id)) out.set(id, []);
    out.get(id).push(Object.assign({ side, label: x.title, name: x.title, tail: tailOf(x.title), word: [ago(x.ended) + '被收回', afterwards(x.of).text] }, x));
  }
  return out;
}

/* What the cards in use are made of: parts that add up to their number. Where nothing can be measured, by how long they have run. */
const AGES = [[0, 1, '不到 1 小时'], [1, 6, '1–6 小时'], [6, 24, '6–24 小时'], [24, Infinity, '一天以上']];
const partsOf = (c) => c.blind ? AGES.map(([from, to, name]) => ({ id: 'age' + from, name, cards: c.list.filter((x) => (x.age || 0) >= from && (x.age || 0) < to) }))
  : [['ok', '在算', (x) => x.state === 'ok'], ['rest', '没在算', isIdle], ['new', STATES.new, (x) => x.state === 'new'], ['none', STATES.none, (x) => x.state === 'none']].map(([id, name, is]) => ({ id, name, cards: c.list.filter(is) }));

function chip(s, m, c, queue) {
  // `still`: the first readings are on their way. The places are kept for them, and nothing is said about the cards.
  const was = cardsAt(lately().data, now() - HOUR), { eta } = forecast(), still = c.pending && !c.old && !c.blind, parts = partsOf(c), lit = parts.find((p) => popOpen('part-' + p.id)) || parts.find((p) => p.id === st.part);
  const names = halves(s, c, queue), lost = lostOn(names), list = byProject(c.list.slice().sort(c.blind ? (a, b) => b.age - a.age : byWork));
  for (const id of lost.keys()) if (!list.some((g) => g.id === id)) list.push(Object.assign({}, project(id), { cards: [], queue: [] }));
  list.sort(bySlot);
  // Two clusters make the halves; a card anywhere else stands beside the name of its project. With many of those there are plain trays.
  const others = c.list.filter((x) => !names.includes(x.cluster)).length, die = names.length > 0 && others <= Math.max(4, list.length * 2), few = c.list.length <= 18;
  const said = (l) => { const v = average(l, (x) => c.blind ? x.age : x.util); return !isNum(v) ? '' : c.blind ? spanMin(v * 60) : num(v) + '%'; };
  const groups = list.map((g) => ({
    id: g.id, name: g.name, color: g.color, tray: g.tray, value: num(g.cards.length), note: said(g.cards),
    cards: g.cards.map((x) => ({ key: x.key, mark: x.serving && x.serving !== x.project ? project(x.serving).color : null, side: names.indexOf(x.cluster), v: c.shade(x), state: c.blind ? 'ok' : x.state, name: x.title, tail: tailOf(x.title), text: c.blind ? spanMin(x.age * 60) : x.util === null ? '' : num(x.util) + '%', hist: few ? x.hist.util.map((v) => isNum(v) ? v / 100 : null) : null, word: few ? c.blind ? '已跑' : isIdle(x) ? '没在算 ' + spanMin(x.idleMin) : isNum(x.mem) ? [x.state === 'new' ? STATES.new : null, `显存 ${num(x.mem)}%`, isNum(x.temp) ? num(x.temp) + ' °C' : null, isNum(x.power) ? num(x.power) + ' W' : null].filter(Boolean) : still ? '' : '还没采样' : null, label: x.util !== null ? `${x.title}，利用率 ${num(x.util)}%` : still ? x.title : x.title + '，还没采样' })),
    lost: lost.get(g.id) || [],
  }));
  const by = new Map(c.list.map((x) => [x.key, x])), gone = new Map([...lost.values()].flat().map((x) => ['lost:' + x.key, x]));
  const spot = use('/api/spot', { hours: 72 }, { every: 60 }), hours = axisOf(queue, eta), gauges = names.length ? cores(names, spot, c) : null;
  // Nothing in use, nothing asked for and no run in all that is known, which are two weeks: somebody who is here for the first time.
  const none = !c.list.length && !lost.size && !queue.length && !!lately().data && !rowsOf(lately().data).length, far = none ? use('/api/runs', { hours: 336 }, { every: 600, slot: 'overview far' }).data : null, fresh = !!far && !rowsOf(far).length;
  return h('section', { key: 'chip', class: classes('chip', (names.length < 2 || fresh) && 'is-single', (!names.length || fresh) && 'is-alone'), 'aria-label': '我的卡' },
    names.length && !fresh ? dock(names[0], 'left', queue, eta, hours) : null,
    h('div', { class: 'panel is-lead die' },
      h('div', { class: classes('lead', 'ov-lead', (m.running_gpus > 99 || c.blind) && 'is-long') },
        h('b', Object.assign({ class: classes('big num', !m.running_gpus && 'is-nil') }, m.running_gpus ? told(() => madeOf(s, m)) : null), num(m.running_gpus)),
        h('div', { class: 'lead-cap' }, isNum(was) && !fresh ? h('small', null, was === m.running_gpus ? '和 1 小时前一样' : `1 小时前 ${num(was)} 张`) : null, '张卡在用'),
        c.list.length ? makeup(c, parts, lit, still) : null,
        fresh ? null : h('div', { class: 'ov-ends' }, worthOf(), c.list.length ? spreadOf(c, still) : null)),
      fresh ? null : also(s, m, c, queue, names),
      fresh ? firstDay()
        : !c.list.length && !lost.size ? slices().length ? sliceSaid(slices()) : sockets('现在没有卡在用', { note: queue.length ? '排队的请求开跑以后，每张卡会在这里显示成一格' : '交了任务以后，每张卡会在这里显示成一格' })
        : h(Wall, { label: c.blind ? '每张卡一格，颜色是跑了多久' : '每张卡一格，颜色是利用率', groups, sides: die ? names : null, apart: '调试', ramp: c.ramp, focus: lit && lit.cards.length ? new Set(lit.cards.map((x) => x.key)) : null, numbers: few,
          tip: (k) => by.has(k) ? cardTip(by.get(k), c.step) : gone.has(k) ? lostTip(gone.get(k)) : null,
          onPick: (k) => { const x = by.get(k) || gone.get(k); if (x) openRun(x.of); },
          onGroup: (id) => go('wall', { project: id }) }),
      gauges),
    names.length > 1 && !fresh ? dock(names[1], 'right', queue, eta, hours) : null);
}

/** The cards by the size of the machines they are in, and what they are. */
function madeOf(s, m) {
  const mix = s.node_mix || {}, kinds = (((s.gpu || {}).summary || {}).models || []).map((x) => x.name), sizes = mix.me ? ((mix.running || {}).by_gpus || []).filter((x) => x.gpus > 0 && x.nodes > 0) : [];
  return { title: `${num(m.running_gpus)} 张卡在用`, note: kinds.length ? `型号是 ${listed(kinds)}` : null, rows: sizes.map((x) => ({ shape: 'none', name: `${num(x.gpus)} 张卡的节点`, value: `${num(x.nodes)} 个` })) };
}

/** What no cell and no pin tells: the standard card, jobs that take no whole card, requests for other clusters than the two beside the chip, and why nothing is measured. */
function also(s, m, c, queue, names) {
  const own = (s.jobs || []).filter((j) => j.mine && isRunning(j)), quota = m.reserved_quota_gpus, used = sum(own.filter((j) => j.quota === 'RESERVED' && !isDebug(j.cluster)), (j) => j.gpus || 0);
  const small = own.filter((j) => !(j.gpus > 0)), slices = sum(small.filter(isSlice), (j) => Math.max(1, j.mig || 0)), plain = small.filter((j) => !isSlice(j)).length, g = s.gpu || {}, out = [];
  const item = (key, args, ...text) => out.push(h('a', { key, href: hashFor(...args) }, text));
  if (quota > 0) item('standard', ['jobs', { quota: 'RESERVED' }], used >= quota ? '标准卡在用' : used ? `标准卡用了 ${num(used)} 张，还空着 ${num(quota - used)} 张` : quota > 1 ? `${num(quota)} 张标准卡空着` : '标准卡空着');
  if (small.length) item('small', ['jobs', Object.assign({ state: 'running' }, slices && plain ? {} : { size: slices ? 'mig' : '0' })], join('另有', ...[slices ? `${num(slices)} 份 MIG` : '', plain ? `${num(plain)} 个不用卡的任务` : ''].filter(Boolean).flatMap((x, i) => i ? ['和', x] : [x]), '在跑'));
  const else_ = new Map();
  for (const q of queue) if (!names.includes(q.cluster)) { if (!else_.has(q.cluster)) else_.set(q.cluster, []); else_.get(q.cluster).push(q); }
  for (const [name, list] of else_) item('q' + name, ['jobs', { state: 'queued', cluster: name }], join('另有', asked(list).text, '在', clusterShort(name), '排队'));
  if (c.blind && c.list.length) { const why = `没有利用率：${g.reason_text || '没有显卡采样'}`; if (g.reason === 'disabled') item('blind', ['settings', { section: 'cards' }], why); else out.push(h('span', { key: 'blind' }, why)); }
  return out.length ? h('p', { key: 'also', class: 'ov-also' }, out) : null;
}

/** Nothing was ever submitted: where that is done, and the two things worth knowing before. */
/** No whole card is in use, but a slice of one is. */
function sliceSaid(list) {
  const n = sum(list, (x) => x.parts), [x] = list, room = list.length === 1 && roomOf(x);
  return sockets('没有整卡在用', { note: `有 ${num(n)} 份 MIG 在跑${list.length === 1 ? `：${x.title}` : ''}${room ? `，显存用了 ${room.used} GiB，还剩 ${room.left} GiB` : ''}`, action: { text: '看它', run: () => list.length === 1 ? openRun(x.of) : go('wall') } });
}
const firstDay = () => sockets('还没有交过任务', { note: SUBMIT, action: [WHERE, { text: '看看名词', run: () => toggleHelp(true, 'words') }] });

/** A thin bar with a slice for every card, in the colour of its cell, and below it the parts in words. Pointing at a part leaves only its cells lit, pressing it lists them. */
function makeup(c, parts, lit, still) {
  const f = ramp(...c.ramp), order = c.blind ? (a, b) => a.age - b.age : byWork, set = (id) => () => st.set({ part: id });
  return h('div', { class: classes('make', c.blind && 'is-blind', lit && lit.cards.length && 'has-lit', c.list.length > 60 && 'is-many') },
    h('div', { class: 'make-bar', role: 'img', 'aria-label': still ? '正在读取' : parts.map((p) => `${p.name} ${num(p.cards.length)} 张`).join('，') }, parts.map((p) => p.cards.length ? h('span', { key: p.id, class: classes('is-' + p.id, p === lit && 'is-lit'), style: { 'flex-grow': String(p.cards.length) } },
      p.cards.slice().sort(order).map((x) => h('i', { key: x.key, style: p.id === 'ok' || c.blind ? { background: f(c.shade(x)) } : null }))) : null)),
    h('ul', { class: 'make-words' }, parts.map((p) => {
      const tip = told(() => partTip(p, c)), n = still ? 0 : p.cards.length;
      return h('li', { key: p.id }, h('button', { type: 'button', id: 'part-' + p.id, disabled: !n, 'aria-haspopup': 'dialog', 'aria-expanded': String(popOpen('part-' + p.id)),
        onpointerenter: set(p.id), onpointermove: tip.onpointermove, onpointerleave: (e) => { tip.onpointerleave(e); st.set({ part: null }); }, onfocus: (e) => { tip.onfocus(e); st.set({ part: p.id }); }, onblur: (e) => { tip.onblur(e); st.set({ part: null }); },
        onclick: () => { hideTip(); togglePop('part-' + p.id, 'part-' + p.id, () => partList(p.id), { label: p.name }); } }, h('span', null, p.name), h('b', null, still ? '–' : num(n))));
    })));
}

const counted = (list, f) => { const n = new Map(); for (const x of list) n.set(f(x), (n.get(f(x)) || 0) + 1); return [...n].sort((a, b) => b[1] - a[1]); };
function partTip(p, c) {
  const n = p.cards.length, title = `${p.name} ${num(n)} 张`, count = (word, list) => list.length ? { shape: 'none', name: word, value: num(list.length) + ' 张' } : null;
  if (p.id === 'rest') return { title, rows: ['idle', 'stall'].map((k) => count(STATES[k], p.cards.filter((x) => x.state === k))).filter(Boolean) };
  if (p.id === 'new') return { title, note: '开跑不到一刻钟，还在加载，不算没在算' };
  if (p.id === 'none') return { title, note: '在用，但没有利用率的读数', rows: counted(p.cards, (x) => x.missed ? '没读到：' + whyUnread(x.missed.kind) : isNum(x.was) ? '读数旧了' : '还没轮到').map(([word, n]) => ({ shape: 'none', name: word, value: num(n) + ' 张' })) };
  if (c.blind) return { title };
  return { title, rows: [['80% 以上', 80, 101], ['40% 到 80%', 40, 80], ['不到 40%', 0, 40]].map(([word, lo, hi]) => count('利用率 ' + word, p.cards.filter((x) => x.util >= lo && x.util < hi))).filter(Boolean) };
}

/** The cards of one part by name, those first that are worth a look: the longest without work, the least busy, the youngest. */
function partList(id) {
  const c = cards(6), p = partsOf(c).find((x) => x.id === id), f = ramp(...c.ramp), n = p.cards.length, most = 12;
  const rows = p.cards.slice().sort(id === 'rest' ? (a, b) => b.idleMin - a.idleMin : id === 'ok' ? (a, b) => a.util - b.util : (a, b) => a.age - b.age);
  return h('div', { class: 'part-list' }, h('h3', null, `${p.name} ${num(n)} 张`, n > 1 ? h('small', null, id === 'rest' ? '最久的在前' : id === 'ok' ? '最闲的在前' : '刚开跑的在前') : null),
    h('ul', null, rows.slice(0, most).map((x) => h('li', { key: x.key }, h('button', { type: 'button', onclick: () => { closePop(); openRun(x.of); } },
      x.state === 'ok' || c.blind ? h('i', { class: 'sw', style: { '--c': f(c.shade(x)) } }) : icon(SIGNS[x.state], isIdle(x) ? 'warn' : ''), h('b', null, longName(x.title)),
      h('span', null, c.blind ? clusterShort(x.cluster) : isIdle(x) ? STATES[x.state] : x.state === 'ok' ? `利用率 ${num(x.util)}%` : clusterShort(x.cluster)), h('span', { class: 'tab' }, isIdle(x) ? stillFor(x) : isNum(x.age) ? '已跑 ' + spanMin(x.age * 60) : ''))))),
    n > most ? h('a', { class: 'part-all', href: hashFor('wall'), onclick: () => closePop() }, `其余 ${num(n - most)} 张在显卡页看`) : null);
}

/** Card hours of the last day and the change against the day before; the share of them that did work is in the tooltip. */
function worthOf() {
  const s = state.snap, m = s.summary.mine, a = use('/api/usage', { days: 2 }, { every: 120 }), g = use('/api/gpu/history', { hours: 26 }, { every: 120 }), prev = s.deltas && s.deltas.gpu_hours_24h_prev, all = m.gpu_hours_24h;
  if (!isNum(all)) return null;
  let known = 0, eff = 0;
  if (a.data && g.data) {
    const hr = a.data.hours, n = hr.groups.length ? hr.groups[0].values.length : 0, util = utilByHour(g.data);
    for (let i = Math.max(0, n - 24); i < n; i++) { const v = hr.groups.reduce((t, x) => t + (x.values[i] || 0), 0), u = util.get(hr.t0 + i * hr.step); if (isNum(u)) { known += v; eff += v * u / 100; } }
  }
  const more = isNum(prev) && prev > 0 ? all / prev - 1 : null, row = (name, v, after = '') => ({ shape: 'none', name, value: num(v) + ' 卡时' + after });
  return h('a', Object.assign({ class: 'fact is-worth', href: '#usage' }, told(() => ({ title: '1 张卡用 1 小时是 1 卡时', rows: [row('近 24 小时', all), isNum(prev) ? row('前 24 小时', prev) : null, known ? row('按利用率折算', all * eff / known, `，${num(eff / known * 100)}%`) : null].filter(Boolean), foot: partial(24) }))),
    h('b', { class: classes('num', !all && 'is-nil') }, num(all), isNum(more) ? h('span', { class: 'than' }, Math.abs(more) < 0.05 ? '和前 24 小时差不多' : ['比前 24 小时' + (more > 0 ? '多 ' : '少 '), h('b', null, num(Math.abs(more) * 100) + '%')]) : null), h('span', null, '近 24 小时卡时'));
}

/** hour → the average utilization of my cards in it. */
function utilByHour(d) {
  const got = new Map();
  for (const r of (d && d.points) || []) if (isNum(r.util)) { const t = Math.floor(r.t / HOUR) * HOUR, x = got.get(t) || [0, 0]; x[0] += r.util; x[1]++; got.set(t, x); }
  return new Map([...got].map(([t, x]) => [t, x[0] / x[1]]));
}

/** The average, and how the cards spread around it, coloured like the cells: a column per five percent, or without readings one per hour they have run. */
function spreadOf(c, still) {
  const middle = average(c.list, (x) => c.blind ? x.age : x.util);
  if (!isNum(middle) && !still) return null;
  const n = c.blind ? 24 : 20, H = 26, W = 110 / n, bins = new Array(n).fill(0), f = ramp(...c.ramp), at = (x) => c.blind ? x.age / 24 : isIdle(x) || x.util === null ? null : x.util / 100;
  const fill = (i) => f(c.blind ? shadeOfAge((i + 0.5) / n * 24) : (i + 0.5) / n);
  for (const x of c.list) if (isNum(at(x))) bins[Math.min(n - 1, Math.floor(at(x) * n))]++;
  const idle = c.blind ? 0 : c.list.filter(isIdle).length, most = Math.max(1, bins[0] + idle, ...bins), tall = (v) => Math.max(2, Math.min(1, v / most) * H), here = Math.min(1, c.blind ? middle / 24 : middle / 100) * 110;
  const [figure, small] = still ? ['–', ''] : c.blind ? spanParts(middle * 60) : [num(middle), '%'];
  return h('a', { class: classes('fact is-spread'), href: '#wall', 'aria-label': `${c.blind ? '平均已跑' : '平均利用率'} ${figure}${small}` },
    h('span', { class: 'spread-fig' }, h('b', { class: 'num' }, figure, h('i', null, small)), h('span', null, c.blind ? '平均已跑' : '平均利用率')),
    c.list.length > 2 ? h('svg', { class: 'spread', viewBox: '0 0 110 43', 'aria-hidden': 'true' },
      idle ? h('rect', { key: 'idle', class: 'is-idle', x: 0.6, y: H - tall(idle) + 0.6, width: W - 2.6, height: Math.max(2, tall(idle) - 1.2) }) : null,
      // Cards that do not compute, and on top of them those that hardly do: they have just started.
      bins.map((v, i) => { const foot = !i && idle ? tall(idle) + 1 : 0; return v ? h('rect', { key: i, x: i * W, y: H - foot - tall(v), width: W - 1.2, height: tall(v), fill: fill(i) }) : null; }),
      Array.from({ length: n }, (_, i) => h('rect', { key: 's' + i, x: i * W, y: H + 2, width: W - 1.2, height: 2, fill: fill(i) })),
      isNum(middle) ? h('path', { class: 'at', d: `M${here.toFixed(1)} 0V${H + 4}` }) : null, h('text', { x: 0, y: 42 }, '0'), h('text', { x: 109, y: 42, 'text-anchor': 'end' }, c.blind ? '一天以上' : '100%')) : null);
}

/* ------------------------------------------------- the requests, outside the chip */

const isStarting = (q) => q.of.phase === 'starting';

/** How many hours the axis of the pins shows: all of them, but never more than twelve. */
function axisOf(queue, eta) {
  const all = queue.filter((q) => !isStarting(q)).map((q) => (eta.get(q.key) || {}).p50).filter(isNum);
  return all.length ? Math.min(12, Math.max(2, Math.ceil(Math.max(...all) / 60))) : 4;
}

function dock(name, edge, queue, eta, hours) {
  const own = queue.filter((q) => q.cluster === name).sort((x, y) => bySlot(project(x.project), project(y.project))), { cards, slices } = asked(own);
  const items = own.map((q) => ({ key: q.key, gpus: q.gpus, color: project(q.project).color, name: q.title, starting: isStarting(q), p50: (eta.get(q.key) || {}).p50, p80: (eta.get(q.key) || {}).p80, q }));
  return h('div', { class: 'dock is-' + edge },
    h('a', { class: 'dock-head', href: hashFor('jobs', { state: 'queued', cluster: name }), title: name }, h('span', null, clusterShort(name)), h('b', { class: classes('num', !cards && !slices && 'is-nil') }, num(cards || !slices ? cards : slices)), h('i', null, cards || !slices ? '张在排队' : '份 MIG 在排队')),
    items.length ? h(Pins, { label: `${clusterShort(name)} 排队的请求，先开跑的在上面`, title: '大约几点开跑', edge, now: now(), hours, items, pending: forecast().pending, tip: (x) => requestTip(x.q, eta.get(x.key) || null), onPick: (k, el) => { const q = queue.find((x) => x.key === k); if (q) openRun(q.of, el); } }) : null);
}

/* ----------------------------------------------- how each cluster treats a new request */

function cores(names, a, c) {
  const wait = pending(a, 131 * unit()), list = a.data ? names.map((n) => a.data.clusters.find((x) => x.name === n)).filter(Boolean) : [];
  if (wait || !list.length) return h('div', { class: 'cores is-single' }, h('div', { class: 'core' }, wait || null));
  if (!list.some((x) => x.survival || (x.wait && isNum(x.wait.p50)))) return h('div', { class: 'cores is-single' }, h('p', { class: 'none' }, '还没有开跑的记录。有了以后，这里会比较两个集群哪边等得短、哪边留得久'));
  // Both plates say the same: where one has no present wait both would be measured by the usual one, if no other had it either.
  const present = list.some((x) => isNum(waitOf(x).now));
  return h('div', { class: classes('cores', list.length < 2 && 'is-single') }, core(list[0], c, present, list.length < 2), list.length > 1 ? h('div', { class: 'core-say' }, h('h4', null, '下一个任务交到'), h('div', null, advice(a.data, names)), h('small', null, `按${record(72)}算`)) : null, list.length > 1 ? core(list[1], c, present) : null);
}

/** "近 3 天", or less while the records do not reach back that far. */
function record(hours) {
  const src = state.snap.sources.jobs_recent, n = Math.min(hours, src && src.coverage_from ? (now() - src.coverage_from) / HOUR : hours);
  return n >= 36 ? `近 ${num(n / 24)} 天` : `近 ${num(Math.max(1, n))} 小时`;
}

/** A figure with what it is above it and a remark below. */
const reading = (cls, name, [value, small], foot, tip) => h('div', Object.assign({ class: 'read ' + cls }, tip ? told(tip) : null), h('span', null, name), isNum(+value) || /\d/.test(value) ? h('b', { class: 'num' }, value, h('i', null, small)) : h('b', { class: 'is-word' }, value), foot ? h('small', null, foot) : null);

function core(x, c, present, alone) {
  const { now: soon, usual } = waitOf(x), l = x.last_3h || {}, lives = livesOn(x.name), mine = c.list.filter((k) => k.cluster === x.name).length, short = clusterShort(x.name), inside = join('在', short) + (/\w$/.test(short) ? ' ' : ''), said = isNum(usual) ? '平时等 ' + spanMin(usual) : null;
  const waitTip = () => ({ title: `${inside}交一张闲时卡的请求`, note: '要等多久，说的是一半的请求在这之内开跑', rows: [isNum(soon) ? { shape: 'none', name: '现在要等，按近 3 小时', value: spanMin(soon) } : null, isNum(usual) ? { shape: 'none', name: `${isNum(soon) ? '平时等' : '一般等'}，按${record(72)}`, value: spanMin(usual) } : null, x.wait && isNum(x.wait.p80) ? { shape: 'none', name: '八成在这之内开跑', value: spanMin(x.wait.p80) } : null].filter(Boolean) });
  return h('div', { key: x.name, class: 'core' },
    h('div', { class: 'core-top' }, h('a', { class: 'core-name', title: x.display_name || x.name, href: hashFor('clusters', { cluster: x.name }) }, short), mood(x), h('span', { class: 'core-n' }, '我的 ', h('b', { class: classes('num', !mine && 'is-nil') }, num(mine)), ' 张在用')),
    h('p', null, isNum(l.starts) ? `所有人近 3 小时开跑 ${num(l.starts)} 张，收回 ${num(l.reclaimed || 0)} 张` : '近 3 小时没有记录'),
    h('div', { class: 'core-plot' },
      present ? reading('is-wait', '现在要等', isNum(soon) ? spanParts(soon) : ['说不准', ''], said, waitTip) : reading('is-wait', '一般等', isNum(usual) ? spanParts(usual) : ['说不准', ''], null, waitTip),
      lives ? h(Life, { label: `${short}：开跑的卡过了几小时还没被收回的比例。${halfIn(lives, 24)}`, lives, hours: 24 }) : h('p', { class: 'life-none' }, '开跑的还太少，看不出能留多久'),
      lives ? reading('is-half', halfIn(lives, 24).split(' ')[0], halfIn(lives, 24).split(' ').slice(1)) : null,
      isNum(x.first_day_h) ? reading('is-day', '24 小时里能跑', [num(x.first_day_h, 1), '小时'], alone ? `按${record(72)}算` : null, () => ({ title: `现在${inside}交一张闲时卡的请求`, note: `之后的 24 小时里平均能跑 ${num(x.first_day_h, 1)} 小时：扣掉排队，也扣掉被收回以后的时间` })) : null));
}

/** The same words as everywhere, but of the hours that are shown. */
const halfIn = (l, hours) => halfText(l.half && l.half <= hours * HOUR ? l : { ...l, half: null, end: Math.min(l.end, hours * HOUR) });

/** The share of the cards that is still there, over the first day after the start: the line that half of them reach, or the end of what is known. */
function buildLife(host, first) {
  let p = first, W = 0, H = 0, geo = null;
  const svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' });
  host.classList.add('is-fill');
  host.appendChild(svg);
  const put = (cls, x, y, text, anchor = 'start') => { const n = svgEl('text', { class: cls, x, y, 'text-anchor': anchor }); n.textContent = text; svg.appendChild(n); return n; };
  function draw() {
    const u = unit(), l = p.lives, span = p.hours * HOUR, end = Math.min(span, l.end), ml = 31 * u, mt = 24 * u, mb = 16 * u;
    svg.setAttribute('width', W); svg.setAttribute('height', H); svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('aria-label', p.label);
    svg.textContent = '';
    const x = linear(0, span, ml, W), y = linear(0, 1, H - mb, mt), y0 = y(0), half = l.half && l.half <= span ? l.half : null;
    let d = `M${x(0)} ${y(1)}`, last = 1;
    for (const [s, share] of l.curve) { if (s > end) break; d += `L${x(s).toFixed(1)} ${y(last).toFixed(1)}L${x(s).toFixed(1)} ${y(share).toFixed(1)}`; last = share; }
    d += `L${x(end)} ${y(last)}`;
    const line = (cls, x1, y1, x2, y2) => svg.appendChild(svgEl('line', { class: cls, x1, x2, y1: Math.round(y1) + 0.5, y2: Math.round(y2) + 0.5 }));
    svg.appendChild(svgEl('path', { class: 'kept', d: `${d}L${x(end)} ${y0}L${x(0)} ${y0}Z` }));
    line('base', x(0), y0, W, y0);
    line('life-half', x(0), y(0.5), half ? x(half) : x(end), y(0.5));
    svg.appendChild(svgEl('path', { class: 'kept-edge', d }));
    const at = half ?? end;
    svg.appendChild(svgEl('circle', { class: 'life-dot', cx: x(at), cy: half ? y(0.5) : y(last), r: 3 * u }));
    for (const v of [1, 0.5]) { const n = put('tick', ml - 5 * u, y(v), num(v * 100) + '%', 'end'); n.setAttribute('dominant-baseline', 'central'); }
    put('tick', x(0), H - 2 * u, '开跑');
    if (W - ml > 128 * u) put('tick', x(span / 2), H - 2 * u, `${num(p.hours / 2)} 小时`, 'middle');
    put('tick', W, H - 2 * u, `${num(p.hours)} 小时`, 'end');
    const said = halfIn(l, p.hours), word = '还没被收回的', high = y0 - y(leftAt(l, Math.min(end, x.invert(ml + wide(word, 11 * u) + 8 * u))));
    put('life-say', 0, 10.5 * u, said);
    // What the area is stands in it, or where it is too low for that on its end, or in the line above.
    const roof = y(leftAt(l, Math.min(end, x.invert(W - wide(word, 11 * u) - 4 * u)))) - 5 * u;
    if (high > 14 * u) put('life-in', ml + 5 * u, y0 - 4 * u, word); else if (roof - 12 * u > mt) put('life-in', W, roof, word, 'end'); else if (wide(said + word, 12 * u) < W - 14 * u) put('life-in', W, 10.5 * u, word, 'end');
    const hair = svg.appendChild(svgEl('line', { class: 'hair', y1: mt, y2: y0, visibility: 'hidden' })), dot = svg.appendChild(svgEl('circle', { class: 'life-dot', r: 3 * u, visibility: 'hidden' }));
    geo = { x, y, end, ml, hair, dot };
  }
  let sec = null;
  function show(s, cx, cy) {
    const { x, y, end, hair, dot } = geo, v = leftAt(p.lives, s);
    sec = clamp(s, 0, end);
    for (const [k, to] of [['x1', x(sec)], ['x2', x(sec)]]) hair.setAttribute(k, to);
    dot.setAttribute('cx', x(sec)); dot.setAttribute('cy', y(v));
    for (const n of [hair, dot]) n.setAttribute('visibility', 'visible');
    showTip(host, cx, cy, { title: `开跑后 ${spanSec(sec)}`, rows: [{ shape: 'none', name: '还没被收回', value: num(v * 100) + '%' }], foot: `${record(72)}的 ${num(p.lives.n)} 个闲时任务，自己跑完的不算` });
  }
  function leave() { sec = null; if (geo) for (const n of [geo.hair, geo.dot]) n.setAttribute('visibility', 'hidden'); hideTip(host); }
  pointer(svg, { move(X, Y, e) { if (geo) show(clamp(geo.x.invert(X), 0, geo.end), e.clientX, e.clientY); }, leave });
  svg.addEventListener('keydown', (e) => {
    const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (e.key === 'Escape' && sec !== null) { e.stopPropagation(); leave(); return; }
    if (!way || !geo) return;
    e.preventDefault();
    const s = sec === null ? 0 : clamp(sec + way * HOUR, 0, geo.end), b = svg.getBoundingClientRect();
    show(s, b.left + geo.x(s), b.top + geo.y(0.5));
  });
  svg.addEventListener('blur', leave);
  const size = onWidth(host, (w, ht) => { W = w; H = ht; draw(); });
  return { update(next) { p = next; if (W) draw(); }, destroy() { size.destroy(); leave(); } };
}
const Life = island({ create: buildLife });

/* Where the next request should go, with the same answer as on 抢卡 for a job of the same length. */
function advice(d, names) {
  const f = forecast();
  // With the waits of the forecast missing the answer would be another one for a moment.
  if (!f.data && !f.error) return null;
  const parts = whereTo(d, f.data);
  if (!parts) return null;
  const where = (name) => { const i = names.indexOf(name); return name === null ? h('b', { class: 'is-same' }, '都差不多') : h('b', { class: i === 0 ? 'is-left' : 'is-right' }, i === 0 ? icon('back') : null, clusterShort(name), i === 1 ? icon('arrow') : null); };
  const when = (list, i) => list.length === 1 ? null : i === 0 ? `${num(list[0].to)} 小时以内` : i === list.length - 1 ? '更久' : list[i].from === list[i].to ? `${num(list[i].from)} 小时左右` : `${num(list[i].from)}–${num(list[i].to)} 小时`;
  const plain = (list) => list.map((x) => [x.name, x.to]).join(), same = plain(parts.over) === plain(parts.on), tie = (list) => list[0].same ? `。${num(list[0].same)} 小时以上的，哪边都差不多` : '';
  const tip = (what) => ({ title: what === 'on' ? '能续跑：被收回以后，从上一个检查点接着跑' : what === 'over' ? '从头再跑：被收回以后，跑过的都不算' : '一张闲时卡，从现在交', note: `比的是平均多久跑完，排队和被收回都算进去${what === 'both' ? '' : tie(parts[what])}${parts.few ? '。开跑过的还不多，只能参考' : ''}` });
  // One answer for a kind of job stands in its own line, several below it.
  const kind = (key, word, list) => h('a', Object.assign({ key, class: classes('say', list.length === 1 && !word && 'is-only'), href: hashFor('spot', { size: 1, mode: key === 'on' ? 'on' : 'over' }) }, told(() => tip(key))),
    list.length === 1 ? h('span', { class: 'say-line' }, word ? h('span', null, word) : null, where(list[0].name)) : [word ? h('span', { class: 'say-kind' }, word) : null, list.map((x, i) => h('span', { key: i, class: 'say-line' }, h('span', null, when(list, i)), where(x.name)))]);
  return same ? kind('both', null, parts.over) : [kind('over', '从头再跑的活', parts.over), kind('on', '能续跑的活', parts.on)];
}

/* --------------------------------------------------------------- the last day, and the next hours */

/** What the queue brings in the next hours, as the chart draws it. */
const aheadOf = (queue) => memo('overview.ahead', [state.snap, forecast().data, forecast().pending], () => ahead(queue.filter((q) => q.cards).map((q) => ({ key: q.key, cards: q.cards, starting: isStarting(q) }))));

const CARDS = (v) => num(v) + ' 张';
function day(queue) {
  const hours = span(), long = hours === 168, a = use('/api/series', { hours, by: 'project' }, { every: 60 }), r = lately(), work = worked(long), why = partial(hours);
  const groups = a.data ? a.data.groups.map((g) => Object.assign({}, project(g.id), { values: g.values })).filter((g) => g.values.some((v) => v > 0)) : [];
  const marks = !long && r.data ? wavesOf(r.data.waves).filter((w) => w.t > r.data.from + 600) : [], none = !groups.length && !(a.data && a.data.queued.some((v) => v > 0));
  const read = (t) => { const i = work ? lastAt(work, t + 1, (x) => x.t) : -1; return i < 0 || t - work[i].t > apart(long) ? null : work[i]; };
  return panel({ id: 'day', class: 'day', title: '在用的卡', note: why, name: '用卡数',
    end: [marks.length && !why ? legend([{ name: '回收潮，收回我的张数', shape: 'mark', color: 'var(--crit)' }]) : null,
      seg({ label: '时间范围', value: hours, options: RANGES, onChange: (v) => setRange('overview_hours', v) })],
    table: a.data ? () => ({ head: ['时间', ...groups.map((g) => ({ text: g.name, num: true })), { text: '在排队', num: true }, ...work ? [{ text: '平均利用率（%）', num: true }, { text: '平均显存（%）', num: true }] : []],
      rows: a.data.t.map((t, i) => { const x = read(t); return [long ? when(t) : clock(t), ...groups.map((g) => g.values[i]), a.data.queued[i], ...work ? [x ? num(x.util) : '', x && isNum(x.mem_pct) ? num(x.mem_pct) : ''] : []]; }) }) : null,
  }, pending(a, 150) || (none ? empty(long ? '近 7 天没有用卡' : '近 24 小时没有用卡', { icon: 'chart' }) : null) || h('div', { class: classes('fill', a.old && 'is-old') }, h(TimeChart, { label: '每个项目在用的卡数，下面是在排队的张数和平均利用率，右边是排队的请求接下来大约怎样开跑', height: 'fill', t0: a.data.from, t1: a.data.to, t: a.data.t, columns: true, now: true, ahead: long ? null : aheadOf(queue),
    areas: groups.map((g) => ({ id: g.id, name: g.name, color: g.color, values: g.values })), below: { name: '在排队', values: a.data.queued }, heat: work && { name: '平均利用率', at: (t) => { const x = read(t); return x && x.util / 100; } }, names: { onPick: (id) => go('jobs', { project: id, hours }) }, total: '在用', format: CARDS, axis: (v) => num(v), marks, flagKey: false,
    markTip: waveTip, onMark: openWave, onRange: (x, y) => go('timeline', { from: x, to: y }) })));
}

/** What the sampling found of my cards in that time, or null while that is next to nothing. One reading holds for a while, not for ever. */
const apart = (long) => long ? 3 * HOUR : 0.75 * HOUR;
function worked(long) {
  const g = use('/api/gpu/history', { hours: long ? 168 : 26 }, { every: 120 }), list = ((g.data && g.data.points) || []).filter((x) => isNum(x.util));
  return list.length < 3 ? null : list;
}

/* ------------------------------------------------------------- what needs attention */

const MOST = 5;
/* What the figure of a notice is: a bare "19 分钟" would be taken for the time since when it is so. */
const bare = (m) => m.replace(/^\D/, '');
/* A number and its unit stay on one line. */
const tied = (text) => text.replace(/(\d) (?=[\u4e00-\u9fff%])/g, '$1\u00a0');
const MARKS = { wave: (m) => `收回 ${bare(m)} 张`, wave_over: (m) => `又开跑 ${bare(m)} 张`, easy: (m) => '要等 ' + m, hard: (m, x) => (x.body.includes('等了 ' + m) ? '等了 ' : '要等 ') + m, overdue: (m) => '等了 ' + m, standard_idle: (m) => /张$/.test(m) ? m : '空了 ' + m };
/** What the bell counts, one line each, and the text of the one that is pointed at. Good news fill the rest of the room, and what has been taken note of comes last. */
function attention() {
  const need = pressing(), others = notices(true).filter((x) => !need.some((n) => n.id === x.id)), known = new Set(others.filter(isSeen).map((x) => x.id)), all = [...need, ...others.filter((x) => !known.has(x.id)), ...others.filter((x) => known.has(x.id))];
  const list = all.slice(0, MOST), on = list.find((x) => x.id === st.notice) || list[0], rest = need.length > MOST ? need.length : all.length > MOST ? all.length : 0;
  // Since when it is so. Without that the figure of it, unless the title says it already.
  const at = (x) => isNum(x.since) ? h('span', { class: 'tab', title: when(x.since) + ' 起' }, spanSec(Math.max(60, now() - x.since))) : x.metric && !x.title.includes(bare(x.metric)) ? h('span', { class: 'tab' }, (MARKS[x.kind] || String)(x.metric, x)) : null, mean = (id) => () => st.set({ notice: id });
  return panel({ id: 'attention', class: 'att', title: '需要留意', picture: false, end: rest ? h('button', { type: 'button', class: 'to-all', 'aria-haspopup': 'dialog', onclick: (e) => openNotices(e.currentTarget) }, `全部 ${num(rest)} 条`, icon('chevron')) : null },
    list.length ? [h('ul', { class: 'ins', style: { '--rows': list.indexOf(on) + 1 }, onpointerleave: mean(null) }, list.map((x) => h('li', { key: x.id }, h(leads(x) ? 'button' : 'div', { type: leads(x) ? 'button' : null, class: classes('in', x === on && 'is-on', known.has(x.id) && 'is-seen'), onpointerenter: mean(x.id), onfocus: mean(x.id), onclick: leads(x) ? () => follow(x) : null },
      levelIcon(x.level), h('b', null, x.title), at(x))))), on.body ? h('p', { class: 'ins-text' }, tied(on.body)) : null] : empty('没有要处理的事', { icon: 'good' }));
}

/* ------------------------------------------------------------- since somebody was here last */

/* The same order and the same words as on every page; a run that never started is not counted. */
const KINDS = [['start', '开跑', '+', 'running'], ['done', '跑完', '−', 'done'], ['taken', '被收回', '−', 'taken'], ['failed', '失败', '−', 'failed'], ['stopped', '停掉', '−', 'stopped']];

function happened(runs, from) {
  const out = [];
  for (const r of runs) {
    const end = endOf(r);
    if (!isNum(r.started)) continue;
    if (r.started >= from) out.push({ t: r.started, kind: 'start', r });
    if (isNum(end) && end >= from) out.push({ t: end, kind: outcomeOf({ ...r, ended: end }), r });
  }
  return out.sort((a, b) => b.t - a.t);
}

/* events.js notes when the pointer or the keys were used last, and with the first sign after twenty minutes without either when somebody
 * left and came back. Who comes back after more than an hour sees what has happened in between, for the first hour; then the last
 * hour says more. */
const AWAY = 1200;
function lastSeen() {
  const t = now(), seen = pref('events_seen', 0), left = pref('events_left', 0), back = pref('events_back', 0), from = seen && t - seen > AWAY ? seen : left && back && t - back < HOUR ? left : 0;
  return from && t - from > HOUR ? Math.max(from, t - 7 * DAY) : null;
}

function sinceThen() {
  const seen = lastSeen(), t = now(), from = seen || t - HOUR, long = t - from > DAY, r = lately(), more = long ? use('/api/runs', { hours: t - from > 3 * DAY ? 168 : 72 }, { every: 300 }) : r, a = more.data ? more : r, wait = pending(a, 200);
  const [title, note] = !seen ? ['近 1 小时'] : t - from > 6.9 * DAY ? ['近 7 天'] : ['从上次看到现在', spanSec(t - from)];
  if (wait) return panel({ id: 'hour', class: 'now', title, note, picture: false }, wait);
  const answer = long ? upToDate(a.data, state.snap) : a.data, all = happened(rowsOf(answer), t - 7 * DAY), then = all.filter((e) => e.t >= from), was = cardsAt(answer, from), is = cardsAt(answer, t);
  const sums = KINDS.map(([kind, name, sign]) => { const by = new Map(); for (const e of then) if (e.kind === kind) by.set(e.r.project, (by.get(e.r.project) || 0) + e.r.gpus);
    return { kind, name, sign, n: sum([...by.values()]), groups: projects().filter((p) => by.has(p.id)).map((p) => ({ id: p.id, color: p.color, n: by.get(p.id) })) }; });
  const most = Math.max(1, ...sums.map((x) => x.n)), minute = (x) => Math.round(x / 60) * 60;
  // A wave is one entry; the runs it took are not told one by one.
  const waves = wavesOf(answer.waves || []), inWave = (e) => e.kind === 'taken' && waves.some((w) => w.cluster === e.r.cluster && e.t >= w.t - 120 && e.t <= w.t_end + 120);
  const listed = all.filter((e) => !inWave(e)).concat(waves.map((w) => ({ t: w.t_end, wave: w }))).sort((p, q) => q.t - p.t).slice(0, 14);
  return panel({ id: 'hour', class: 'now', title, note, picture: false, end: isNum(was) && isNum(is) ? h('span', { class: classes('fromto', note && 'is-small'), title: '在用的卡' }, h('b', { class: classes('num', !was && 'is-nil') }, num(was)), icon('arrow'), h('b', { class: classes('num', !is && 'is-nil') }, num(is)), h('i', null, '张')) : null },
    h('ul', { class: 'flow', style: { '--most': most } }, sums.map((x) => h('li', { key: x.kind }, h('a', { class: classes(!x.n && 'is-nil'), href: hashFor('events', { from: minute(from), to: minute(t), kind: x.kind }), 'aria-label': `${x.name} ${num(x.n)} 张` },
      h('span', null, x.name), h('span', { class: classes('flow-bar', most > 40 && 'is-dense') }, x.groups.map((g) => most > 40 ? h('i', { key: g.id, style: { '--c': g.color, '--n': g.n } }) : Array.from({ length: g.n }, (_, i) => h('i', { key: g.id + i, style: { '--c': g.color } })))), h('b', null, x.n ? x.sign + num(x.n) : '0'))))),
    listed.length ? h('ul', { class: 'ev' }, listed.map((e) => e.wave ? h('li', { key: 'w' + e.wave.key }, h('button', { type: 'button', onclick: () => openWave(e.wave) }, icon('flag', 'crit'), h('b', null, clusterShort(e.wave.cluster) + ' 回收潮'), h('span', null, `我的 ${num(e.wave.n)} 张`), since(e.t)))
      : h('li', { key: e.kind + e.r.key }, h('button', { type: 'button', onclick: (x) => openRun(e.r, x.currentTarget) }, h('span', { class: 'ev-mark is-' + e.kind, style: { '--c': project(e.r.project).color } }, icon(KINDS.find((k) => k[0] === e.kind)[3])), h('b', null, longName(titleOf(e.r))), h('span', null, KINDS.find((k) => k[0] === e.kind)[1]), since(e.t))))) : null);
}
