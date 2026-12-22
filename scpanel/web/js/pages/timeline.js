/* 时间线: what every card of mine did. A lane for every project (or cluster) and in it one line for every card, from the start of a run to
 * its end, with what waits as outlines; at the foot how many cards were in use and waited over the whole time, and on it the window that
 * the lanes show. What is shown is in the address (hours, from, to, by, project, cluster, state, run), so that other pages can link to
 * any part of it. */

import { h, classes, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { renew, state, use } from '../core/data.js';
import { clamp, clock, isNum, median, monthDay, now, num, spanLong, spanMin, spanSec, stamp, sum, when } from '../core/format.js';
import { bySlot, clusterShort, isDebug, project } from '../core/names.js';
import { undoes } from '../core/keys.js';
import { pref, setPref } from '../core/prefs.js';
import { beyond, range, setRange } from '../core/range.js';
import { ahead, forecast } from '../core/queue.js';
import { route, setArgs } from '../core/router.js';
import { isSlice, rowsOf, tailOf, titleOf, upToDate } from '../core/runs.js';
import { rem } from '../core/size.js';
import { partial } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { animate, hideTip, told, tone } from '../charts/core.js';
import { Gantt, SHORTEST, WORDS } from '../charts/gantt.js';
import { ENDS, endName, lifeOf, nameOf, outcomeOf } from '../charts/lanes.js';
import { levels } from '../charts/levels.js';
import { Strip } from '../charts/strip.js';
import { pending, SUBMIT, swatch, TAKEN, WHERE } from '../parts/bits.js';
import { sockets } from '../parts/sockets.js';
import { requestTip } from '../parts/cards.js';
import { seg } from '../parts/controls.js';
import { openRun, runTip } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';

const HOUR = 3600, LOADS = [24, 72, 168], RANGES = [[2, '2 小时'], [6, '6 小时'], [24, '24 小时'], [72, '3 天'], [168, '7 天']];
const NAMED = 5;                 // so many runs and fewer are told by how long each lasted, more by the half of them
/* The window: t0 null from the first moment that is loaded, t1 null up to the present. While t1 is null t0 is a length, so that the window goes
 * along with the time. `goal` is where the address wants it to go, `back` how far that is in hours, `over` what is lit while `by`, a figure or a head, is
 * pointed at. */
const st = local('timeline', { t0: null, t1: null, goal: null, asked: '', back: 0, over: null, by: null });
let stop = null;

/* How far back the runs are read: the range that was chosen, or as far as the window that a link asks for. */
const loaded = () => Math.max(st.back, range('timeline_hours', 24, LOADS));
const rangeName = (seconds) => (RANGES.find(([n]) => Math.abs(seconds / HOUR - n) < 0.02 * n) || [])[1];
const grouping = () => ['project', 'cluster'].includes(route.args.by) ? route.args.by : pref('timeline_by', 'project', ['project', 'cluster']);
function answer() {
  const hours = loaded(), a = use('/api/runs', { hours }, { every: hours > 24 ? 300 : 60, follow: hours <= 24 });
  return a.data ? { ...a, data: upToDate(a.data, state.snap) } : a;
}

export function tools() {
  // The range that is on screen; while another one loads, the one that was asked for.
  const a = answer(), m = a.data && !a.old ? model(a.data) : null, [t0, t1] = m ? windowOf(m) : [];
  const value = !m ? (st.t0 === null ? loaded() : st.t0 / HOUR) : t1 < m.to - 30 ? null : (RANGES.find((r) => r[1] === rangeName(t1 - t0)) || [null])[0];
  return seg({ label: '看多久', value, options: RANGES, onChange: (v) => {
    const load = Math.max(24, v), here = m && load === loaded();
    leave();
    setRange('timeline_hours', load);
    if (here) glide(m, m.to - v * HOUR, m.to); else st.set({ t0: v < load ? v * HOUR : null, t1: null, back: 0 });
  } });
}

/* ------------------------------------------------------------------ the runs */

const home = (cluster) => isDebug(cluster) ? 'debug' : cluster;
const isStarting = (r) => r.of.phase === 'starting';

const made = new WeakMap();
/** The answer as bands of trays, once per answer: the charts keep what they worked out as long as they get the same objects. */
function model(a) {
  let m = made.get(a);
  if (m) return m;
  const runs = [], waits = [], to = a.to || a.now, from = a.from;
  for (const r of rowsOf(a)) {
    const p = project(r.project), name = titleOf(r), over = isNum(r.ended), ran = isNum(r.started);
    (ran ? runs : waits).push({ key: r.key, part: p.id, home: home(r.cluster), gpus: Math.max(1, r.gpus || 0), n: r.gpus || 0, asked: r.created, from: ran ? r.started : r.created, until: over ? r.ended : null,
      end: !over ? null : r.reclaimed ? 'taken' : r.phase === 'failed' ? 'failed' : null, color: p.color, name, tail: tailOf(name), of: r });
  }
  const all = [...runs, ...waits], parts = [...new Set(all.map((r) => r.part))].map(project).sort(bySlot), ids = parts.map((p) => p.id), homes = [...new Set(all.map((r) => r.home))].sort((x, y) => (x === 'debug') - (y === 'debug') || (x < y ? -1 : 1));
  const band = (id, name, color, own, split) => {
    const mine = runs.filter(own), tray = (list, queue) => ({ queue, runs: list }), slices = mine.filter((r) => isSlice(r.of));
    // The words beside a band: its name, the losses, and what else there is room for (headOf).
    const hit = mine.some((r) => r.end === 'taken') ? 1 : 0, lines = 1 + hit + (split ? ids.filter((p) => all.some((r) => r.part === p && own(r))).length : 2);
    return { id, name, color, least: 0.2 + 1.75 * (1 + hit), wish: 0.2 + 1.75 * lines, load: levels(mine, ids), asked: waited(mine, waits.filter(own)), slices: slices.length ? levels(slices.map((r) => ({ ...r, n: 1 })), ids) : null,
      trays: [...(split ? ids.map((p) => tray(mine.filter((r) => r.part === p))) : [tray(mine)]), tray(waits.filter(own), true)].filter((t) => t.runs.length) };
  };
  const waves = wavesOf(a.waves).map((w) => Object.assign({}, w, { hit: new Set(runs.filter((r) => r.end === 'taken' && r.of.cluster === w.cluster && r.until > w.t - 60 && r.until < w.t_end + 60).map((r) => r.key)) }));
  m = { from, to, runs, waits, parts, cut: !!a.truncated, load: levels(runs, ids), queue: waited(runs, waits), letters: new Set(waves.map((w) => w.cluster)).size > 1,
    project: { bands: parts.map((p) => band(p.id, p.name, p.color, (r) => r.part === p.id)), waves: waves.map((w) => ({ ...w, band: null })) },
    cluster: { bands: homes.map((c) => band(c, c === 'debug' ? '调试分区' : clusterShort(c), null, (r) => r.home === c, true)), waves: waves.map((w) => ({ ...w, band: home(w.cluster) })) } };
  made.set(a, m);
  return m;
}
/* The cards that were waited for: from the request to the start, or to the moment it was given up. */
const waited = (runs, waits) => levels([...runs.filter((r) => r.asked < r.from).map((r) => ({ ...r, from: r.asked, until: r.from })), ...waits].map((r) => ({ from: r.from, until: r.until, gpus: r.gpus, n: r.n, part: 'all' })), ['all']);

/* What the queue is likely to bring, as on 总览, with the hours to come drawn as narrow as the time shown before them; the moments of the drawing are times of the clock. */
function aheadOf(m) {
  const { data, pending: wait } = forecast();
  return memo('timeline.ahead', [m, data, wait], () => {
    const a = ahead(m.waits.filter((r) => r.until === null && r.n).map((r) => ({ key: r.key, cards: r.n, starting: isStarting(r) })), (hours) => FAR[hours](m.to - m.from));
    return a && { ...a, tip: (t) => a.tip(t - m.to, m.to) };
  });
}
/* How much of the hours to come stands beside a window of so many seconds: as many as 总览 has beside a day, and in a shorter or longer
 * window a part of it that can still be read. */
const FAR = Object.fromEntries([6, 7, 8].map((n) => [n, (span) => Math.max(Math.min(n * HOUR, span / 3), span / 9)])), NOTHING = () => 0;

/* ---------------------------------------------------------------- the window */

function windowOf(m) {
  const t1 = st.t1 === null ? m.to : clamp(st.t1, m.from + SHORTEST, m.to), t0 = st.t0 === null ? m.from : st.t1 === null ? m.to - st.t0 : st.t0;
  return [clamp(t0, m.from, t1 - SHORTEST), t1];
}
function show(m, a, b) {
  const live = b >= m.to - 30;
  st.set({ t0: live ? (a <= m.from + 30 ? null : b - a) : a, t1: live ? null : b });
}
function glide(m, a, b) {
  const [a0, b0] = windowOf(m), span = clamp(b - a, SHORTEST, m.to - m.from), t0 = clamp(a, m.from, m.to - span);
  if (stop) stop();
  stop = animate(300, (k) => show(m, a0 + (t0 - a0) * k, b0 + (t0 + span - b0) * k), () => { stop = null; });
}
const move = (m) => (a, b, smooth) => { leave(); if (smooth) { glide(m, a, b); return; } if (stop) stop(); stop = null; show(m, a, b); };

/** The address asks for a window (?from=…&to=…): read as far back as it needs, then go there. Or for the last few hours of a day (?hours=6). */
function asked() {
  const { from, to, hours } = route.args, few = !from && hours > 0 && hours < 24, key = from ? `${from}|${to || ''}` : few ? hours + ' h' : '';
  if (st.asked === key) return;
  st.asked = key;
  if (few) Object.assign(st, { back: 0, goal: null, t0: RANGES.find(([n]) => n >= hours)[0] * HOUR, t1: null });
  if (!from) return;
  const need = (now() - from) / HOUR;
  Object.assign(st, { back: LOADS.find((n) => need <= n) || 168, goal: [Number(from), Number(to) || Number(from) + 2 * HOUR], t0: null, t1: null });
}
/** Another window than the one the address asked for: it asks for nothing any more. */
function leave() { if (route.args.from !== undefined) setArgs({ from: null, to: null }, true); }

/* ---------------------------------------------------------------- the choices */

const ALSO = { succeeded: 'done', finished: 'done', reclaimed: 'taken', starting: 'queued', recovering: 'running', stopping: 'running' };
/** What the address has chosen: {project, cluster, state}, each null when nothing. */
function chosen(m) {
  const a = route.args, end = ALSO[a.state] || a.state, has = (bands, id) => bands.some((b) => b.id === id) ? id : null;
  return { project: has(m.project.bands, a.project), cluster: a.cluster ? has(m.cluster.bands, home(a.cluster)) : null, state: ENDS.some((e) => e[0] === end) ? end : null };
}
/** The runs that are meant. What is pointed at stands in for the choice of its kind, so that one sees what a click would leave. */
const litBy = (w, t) => !w.project && !w.cluster && !w.state ? null : (r) => (!w.project || r.part === w.project) && (!w.cluster || r.home === w.cluster) && (!w.state || t.of.get(r.key) === w.state);
/* Pointing at a figure or a head lights its runs, pressing it keeps them lit. */
const lights = (what, tip) => { const { onpointermove, onfocus, onblur } = told(tip); return { onpointermove, onfocus, onblur, onpointerenter: (e) => st.set({ over: what, by: e.currentTarget }), onpointerleave: (e) => { hideTip(e.currentTarget); st.set({ over: null, by: null }); } }; };

/* ---------------------------------------------------------------- the figures */

/** How the runs of the window stand at its end: by state, and for every band what is written below its name. `ran` are those that ran at some
 *  time in it, also when they began before. What was given up before it ran counts as well, or the head would not be that of 任务. */
function tally(m, t0, t1, by) {
  const live = t1 >= m.to - 30, lists = new Map(ENDS.map(([k]) => [k, []])), of = new Map(), bands = new Map(m[by].bands.map((b) => [b.id, { ran: 0, before: 0, hours: 0, never: 0, ends: new Map(ENDS.map(([k]) => [k, 0])) }]));
  const put = (r, k) => { lists.get(k).push(r); of.set(r.key, k); return bands.get(by === 'cluster' ? r.home : r.part); };
  for (const r of m.runs) {
    const end = r.until ?? m.to;
    if (r.from > t1 || end < t0) continue;
    const k = r.until === null || r.until > t1 ? 'running' : outcomeOf(r.of), b = put(r, k);
    b.ran++;
    if (r.from < t0) b.before++;
    b.hours += Math.max(0, Math.min(end, t1) - Math.max(r.from, t0)) / HOUR * r.n;
    b.ends.set(k, b.ends.get(k) + 1);
  }
  for (const r of m.waits) {
    if (r.until === null ? !live : r.until < t0 || r.until > t1) continue;
    const b = put(r, outcomeOf(r.of));
    if (r.until === null) b.ends.set('queued', b.ends.get('queued') + 1); else b.never++;
  }
  return { t0, t1, live, lists, of, bands, all: sum([...lists.values()], (l) => l.length) };
}

/* "43 个跑完，一半用了不到 1.6 小时", "3 个失败，跑了 4 分钟到 1.6 小时，1 个没开跑", in the words of 任务. */
function typical(list, k, word, m, t) {
  const lives = list.map((r) => lifeOf(r.of, m.to)), said = `${num(list.length)} 个${word}`;
  if (k === 'queued') return `${said}，${list.length > 1 ? '最久的' : ''}等了 ${spanSec(Math.max(...lives.map((l) => l.waited)))}`;
  // In a window of the past: for how long they had been running at its end.
  const ran = k === 'running' ? list.map((r) => t.t1 - r.from) : lives.filter((l) => l.ran !== null).map((l) => l.ran), never = list.length - ran.length;
  return [said, ran.length ? lengths(ran, k) : '', never ? (ran.length ? `${num(never)} 个没开跑` : '都没开跑') : ''].filter(Boolean).join('，');
}
function lengths(ran, k) {
  const how = k === 'running' ? '已经跑了' : k === 'done' ? '用了' : '跑了', s = ran.map((v) => Math.max(60, v)).sort((x, y) => x - y), a = spanSec(s[0]), b = spanSec(s[s.length - 1]);
  if (s.length > NAMED) return k === 'running' ? `一半${how} ${spanSec(median(s))}以上` : `一半${how}不到 ${spanSec(median(s))}`;
  return a === b ? `${s.length > 1 ? '都' : ''}${how} ${a}` : `${how} ${a.split(' ')[1] === b.split(' ')[1] ? a.split(' ')[0] + ' ' : a}${s.length > 2 ? '到' : '和'} ${b}`;
}
function endTip(m, t, k, word, on) {
  const list = t.lists.get(k);
  const inUse = sum(list, (r) => r.n), inWave = k === 'taken' ? list.filter((r) => m.cluster.waves.some((w) => w.hit.has(r.key))).length : 0;
  return { title: list.length ? typical(list, k, word, m, t) : `没有${word}的`, note: k === 'taken' ? TAKEN : null,
    rows: !list.length ? null : k === 'taken' ? [{ name: '在回收潮里', value: num(inWave) + ' 个' }, { name: '不在', value: num(list.length - inWave) + ' 个' }] : (k === 'running' || k === 'queued') && inUse ? [{ name: k === 'running' ? '用着' : '要', value: num(inUse) + ' 张' }] : null,
    foot: on ? '再点一下看全部' : list.length ? '点一下只看这些' : null };
}

/* The head: all runs, then how they stand, each a button that leaves only those in colour. */
function lead(m, t, want) {
  const ran = sum([...t.bands.values()], (b) => b.ran), waiting = t.lists.get('queued').length, name = !t.live ? between(t.t0, t.t1) : t.t1 - t.t0 > 6.9 * 24 * HOUR ? when(t.t0) + ' 起' : '近 ' + (rangeName(t.t1 - t.t0) || spanLong(t.t1 - t.t0));
  const total = () => ({ title: `${name}，${num(t.all)} 个任务`, rows: [{ name: '跑过', value: num(ran) + ' 个' }, t.live ? { name: '在排队', value: num(waiting) + ' 个' } : null, { name: '没开跑就结束', value: num(t.all - ran - waiting) + ' 个', dim: t.all === ran + waiting }], foot: `下面每一栏的“跑过”加起来是 ${num(ran)} 个` });
  return h('div', { class: classes('lead outs', t.all > 9999 && 'is-long'), role: 'group', 'aria-label': '只看一种结果' }, h('b', { class: classes('big num', !t.all && 'is-nil'), ...told(total) }, num(t.all)),
    h('div', { class: 'lead-cap' }, h('small', null, name), '个任务'),
    ENDS.filter(([k]) => t.lists.get(k).length || want.state === k || (k !== 'stopped' && (t.live || k !== 'queued'))).map(([k, own]) => {
      const list = t.lists.get(k), on = want.state === k, word = k === 'running' && !t.live ? '当时在跑' : own;
      return h('button', { key: k, type: 'button', class: 'fact', disabled: !list.length && !on, 'aria-pressed': String(on), onclick: () => setArgs({ state: on ? null : k }), ...lights({ state: k }, () => endTip(m, t, k, word, on)) }, h('b', { class: 'num' }, num(list.length)), h('span', null, h('i', { class: 'end-mark is-' + k }), word));
    }));
}
const between = (a, b) => `${when(a)} 到 ${monthDay(a) === monthDay(b) ? clock(b) : when(b)}`;

/* ------------------------------------------------------- the words at a lane */

/* What is said below the name, in the order in which it stands; what comes last here is left out first. */
function wordsOf(c, room) {
  const asks = c.ends.get('queued');
  if (!c.ran) return room > 0 ? h('span', null, asks ? `${num(asks)} 个在排队` : '这段时间没跑过') : null;
  const taken = c.ends.get('taken'), all = [taken ? 'taken' : null, 'ran', 'hours'].filter(Boolean).slice(0, room);
  return [all.includes('ran') ? h('span', { key: 'ran' }, `跑过 ${num(c.ran)} 个`) : null, all.includes('taken') ? h('span', { key: 'taken' }, icon('taken'), `${num(taken)} 个被收回`) : null, all.includes('hours') ? h('span', { key: 'hours' }, `${num(c.hours, c.hours < 10 ? 1 : 0)} 卡时`) : null];
}
/* How many pixels a text takes in a letter of `size` rem. Figures all have the width of a 0 there. */
let pen = null;
function wide(text, size, weight = 400) {
  if (!pen) pen = document.createElement('canvas').getContext('2d');
  pen.font = `${weight} ${rem(size)}px ${tone('--font')}`;
  return pen.measureText(text.replace(/\d/g, '0')).width;
}
/* How many cards a band had at a moment; a slice of a card is no card. */
function held(level, slices, t) {
  const n = level.total(t);
  return cards(n || (slices ? slices.total(t) : 0), !n && slices && slices.total(t) ? '份 MIG' : '张');
}
const cards = (n, unit = '张') => h('span', { class: classes('tl-n', !n && 'is-none') }, h('b', null, num(n)), unit);
/* What a band lost, where there is no line for the words: it is never left out. */
const losses = (n) => n ? h('span', { key: 'lost', class: 'tl-lost' }, icon('taken'), num(n), h('span', { class: 'sr' }, ' 个被收回，')) : null;
/* A name before such a figure, with `aside` rem for the signs beside it and perhaps the losses between them. Where it has no room its middle
 * gives way, for the end tells names of one series apart. */
function named(name, size, figure, aside, gone = 0) {
  const width = (text) => wide(text, size, size > 1.2 ? 640 : 400), room = rem(WORDS - aside - (gone ? 2.8 : 1)) - wide(figure.kids[0].kids[0], 1.3, 640) - wide(figure.kids[1], 1.2) - (gone ? wide(num(gone), 1.2) : 0), at = Math.max(name.lastIndexOf('-'), name.lastIndexOf('_'));
  if (width(name) <= room) return name;
  let head = '', tail = at > 0 && width(name.slice(at)) <= 0.55 * room ? name.slice(at) : '';
  if (!tail) for (const c of [...name].reverse()) { if (width(c + tail) > 0.4 * room) break; tail = c + tail; }
  for (const c of name) { if (width(head + c + '…' + tail) > room) break; head += c; }
  return head.replace(/[\s_-]+$/, '') + '…' + tail;
}
const headOf = (m, t, by, want) => (band, { lines, at }) => {
  const c = t.bands.get(band.id), time = at ?? t.t1, on = want[by] === band.id, many = m[by].bands.length > 1, n = held(band.load, band.slices, time), gone = lines > 1 ? 0 : c.ends.get('taken');
  const inside = [h('span', { class: 'tl-id' }, band.color ? swatch(band.color) : null, h('b', null, named(band.name, 1.3, n, band.color ? 1.6 : 0, gone)), losses(gone), n)], taken = by === 'cluster' && c.ends.get('taken') && lines > 1 ? 1 : 0, tip = () => bandTip(m, t, band, c, time, on, many);
  inside.push(wordsOf(c, by === 'project' ? lines - 1 : taken));
  const tag = h(many ? 'button' : 'div', { type: many ? 'button' : null, class: 'tl-head', 'aria-pressed': many ? String(on) : null, onclick: many ? () => setArgs({ [by]: on ? null : band.id }) : null, ...lights({ [by]: band.id }, tip) }, inside);
  if (by === 'project') return h('div', null, tag);
  // The projects in a cluster: here their names are also the key of the colours.
  const row = band.load.at(time), parts = m.parts.filter((p) => band.trays.some((q) => q.runs.some((r) => r.part === p.id))).slice(0, Math.max(0, lines - 1 - taken));
  return h('div', null, tag, parts.map((p) => {
    const n = row[m.parts.indexOf(p)], own = want.project === p.id, figure = cards(n);
    return h('button', { key: p.id, type: 'button', class: 'tl-part', 'aria-pressed': String(own), onclick: () => setArgs({ project: own ? null : p.id }), ...lights({ cluster: band.id, project: p.id }, () => ({ title: p.name, note: band.name, rows: [{ color: p.color, name: '在用', value: num(n) + ' 张' }], foot: own ? '再点一下看全部' : '点一下只看这个项目' })) },
      swatch(p.color), h('span', null, named(p.name, 1.2, figure, 1.6)), figure);
  }));
};
/* The same in one line for a band that is scrolled out of sight. */
const briefOf = (m, t) => (band, { at, way, go }) => {
  const c = t.bands.get(band.id), time = at ?? t.t1, n = held(band.load, band.slices, time), gone = c.ends.get('taken');
  return h('button', { key: band.id, type: 'button', onclick: go, ...told(() => ({ ...bandTip(m, t, band, c, time), foot: `在${way === 'down' ? '下' : '上'}面，点一下滚过去` })) },
    band.color ? swatch(band.color) : null, h('span', null, named(band.name, 1.2, n, band.color ? 3.4 : 1.8, gone)), losses(gone), n, icon(way));
};
/* A time of today begins with a figure, and that wants a space before it. */
const spaced = (text) => (/^\d/.test(text) ? ' ' : '') + text;
/* The rows below the title add up to what has started. */
function bandTip(m, t, band, c, time, on, many) {
  const word = (k) => k === 'running' && !t.live ? '当时在跑' : endName(k), used = band.load.total(time), asks = band.asked.total(time);
  return { title: `${band.name}，${time === t.t1 && t.live ? '现在' : when(time)}在用 ${num(used)} 张${asks ? `，在排队 ${num(asks)} 张` : ''}`, at: time === t.t1 && t.live ? null : time,
    note: c.ran ? `跑过 ${num(c.ran)} 个${c.before ? `，其中 ${num(c.before)} 个${spaced(when(t.t0))} 前就在跑` : ''}` : '这段时间没跑过',
    rows: [...ENDS.filter(([k]) => k !== 'queued' && c.ends.get(k)).map(([k]) => ({ shape: 'none', name: word(k), value: num(c.ends.get(k)) + ' 个' })), c.never ? { shape: 'none', name: '没开跑就结束', value: num(c.never) + ' 个' } : null, c.ran ? { shape: 'none', name: '用了', value: `${num(c.hours, c.hours < 10 ? 1 : 0)} 卡时` } : null],
    foot: !many ? null : on ? '再点一下看全部' : '点一下只看这些' };
}

/* ------------------------------------------------------------------ tooltips */

/* What became of a run, in as many words as its line has room for. */
const HOW = { running: ['已经跑了', ''], taken: ['跑了', '被收回'], failed: ['跑了', '失败'], done: ['用', '跑完'], stopped: ['跑了', '停掉'] };
const inWords = (m) => (r) => {
  const l = lifeOf(r.of, m.to);
  if (l.ran === null) return r.until !== null ? [`等了 ${spanSec(l.waited)}，没开跑就${endName(l.state)}`, endName(l.state)] : [`已经等了 ${spanSec(l.waited)}`, spanSec(l.waited)];
  const [how, end] = HOW[l.state], ran = `${how} ${spanSec(l.ran)}${end}`;
  return [l.waited > 90 ? `等了 ${spanSec(l.waited)}，${ran}` : ran, ran, spanSec(l.ran)];
};
const soon = (m, eta) => (r) => { const f = eta.get(r.key); return isStarting(r) ? '启动中' : f && isNum(f.p50) ? `约 ${when(m.to + f.p50 * 60)} 开跑` : '说不准'; };
const tipOf = (r, m) => r.until === null && !isNum(r.of.started) ? requestTip({ project: r.of.project, of: r.of, title: r.name, cluster: r.of.cluster, gpus: r.n }, forecast().eta.get(r.key) || null) : runTip(r.of, m.to);
function momentTip(m, f, t) {
  if (t > m.to) return f ? f.tip(t) : null;
  const row = m.load.at(t), near = m.project.waves.filter((w) => Math.abs(w.t - t) < (m.to - m.from) / 160);
  return { title: when(t), at: t, rows: [{ shape: 'none', name: '在用', value: num(m.load.total(t)) + ' 张' }, ...m.parts.map((p, i) => row[i] ? { color: p.color, name: p.name, value: num(row[i]) + ' 张' } : null), { color: 'currentColor', shape: 'hollow', name: '在排队', value: num(m.queue.total(t)) + ' 张' }],
    foot: near.length ? near.map((w) => clock(w.t) + ' ' + w.name).join('，') : null };
}
function spanTip(m, a, b) {
  const began = m.runs.filter((r) => r.from >= a && r.from < b).length, taken = m.runs.filter((r) => r.end === 'taken' && r.until >= a && r.until < b).length;
  return { title: between(a, b), note: spanMin((b - a) / 60), rows: [{ shape: 'none', name: '在用', value: `${num(m.load.total(a))} → ${num(m.load.total(b))} 张` }, { shape: 'none', name: '开跑', value: num(began) + ' 个' }, { shape: 'none', name: '被收回', value: num(taken) + ' 个', dim: !taken }], foot: '松开后只看这一段' };
}

/* ------------------------------------------------------------------ the page */

let kept = null;
const tallied = (m, t0, t1, by) => kept && kept.m === m && kept.by === by && kept.t.t0 === t0 && kept.t.t1 === t1 ? kept.t : (kept = { m, by, t: tally(m, t0, t1, by) }).t;

export function view() {
  asked();
  const a = answer();
  if (!a.data) return h('section', { class: 'panel is-lead t-main is-alone' }, pending(a, 420, () => renew('/api/runs')));
  const m = model(a.data);
  if (!m.runs.length && !m.waits.length) return h('section', { class: 'panel is-lead t-main is-alone' }, nothing());
  const [t0, t1] = windowOf(m), by = grouping(), t = tallied(m, t0, t1, by), want = chosen(m), meant = st.by && st.by.isConnected ? { ...want, ...st.over } : want, f = aheadOf(m), far = f ? FAR[f.hours] : NOTHING;
  if (st.t1 !== null || (st.t0 !== null && !rangeName(st.t0))) undoes(() => { leave(); glide(m, m.from, m.to); });
  for (const k of ['project', 'cluster', 'state', 'run']) if (route.args[k]) undoes(() => setArgs({ [k]: null }), k);
  if (st.goal && !a.old) { const [x, y] = st.goal; st.goal = null; after(() => glide(m, x, y)); }
  const lit = memo('timeline.lit', [t, meant.project, meant.cluster, meant.state], () => litBy(meant, t)), old = a.old && 'is-old', onWindow = move(m), span = (x, y) => spanTip(m, x, y);
  return [
    panel({ id: 'runs', class: 'is-lead t-main', name: '时间线', label: '每张卡上的任务，从开跑到结束', start: lead(m, t, want), table: () => tableOf(m, t, litBy(want, t)),
      end: seg({ label: '怎么分组', value: by, options: [['project', '按项目'], ['cluster', '按集群']], onChange: (v) => { setPref('timeline_by', v); if (route.args.by) setArgs({ by: null }, true); } }) },
    why(m, !a.old), h(Gantt, { class: classes(old), label: `${num(t.all)} 个任务，一条线是一张卡。左右键移动，加减号缩放，上下键选任务，回车打开`, bands: m[by].bands, waves: m[by].waves, letters: m.letters, head: headOf(m, t, by, want), brief: briefOf(m, t), note: (at) => at === null && t.live ? '现在在用' : `${when(at ?? t1)} 在用`,
      from: m.from, to: m.to, t0, t1, far, eta: forecast().eta, sooner: isStarting, lit, open: route.args.job || null, mark: route.args.run || null, say: inWords(m), soon: soon(m, forecast().eta), tip: (r) => tipOf(r, m), waveTip, spanTip: span,
      onPick: (k) => openRun((m.runs.find((r) => r.key === k) || m.waits.find((r) => r.key === k)).of), onWave: openWave, onWindow })),
    h('section', { key: 'foot', class: 'panel t-foot', 'aria-label': '这段时间在用和在排队的卡' },
      h(Strip, { class: classes(old), label: '显示的时间', load: m.load, parts: m.parts, part: meant.project, queue: m.queue, waves: m.project.waves, from: m.from, to: m.to, far, t0, t1, ahead: f, tip: (x) => momentTip(m, f, x), spanTip: span, text: between, onWindow })),
  ];
}

/* What the figures leave out, and the run a link asks for when it is not here. */
function why(m, fresh) {
  const { run } = route.args, lost = run && fresh && ![...m.runs, ...m.waits].some((r) => r.key === run);
  const text = lost ? '要看的任务不在这里：时间线只有自己的任务，最多到 7 天前' : m.cut ? '只取到最新的 20,000 个' : partial((m.to - m.from) / HOUR) || (beyond(LOADS) ? '时间线最多看近 7 天' : '');
  return text ? h('p', { key: 'why', class: 't-why' }, text) : null;
}
function nothing() {
  const hours = loaded(), week = hours < 168 ? use('/api/runs', { hours: 168 }, { every: 300, slot: 'timeline week' }).data : null, n = week ? rowsOf(week).length : 0;
  return n ? sockets(`近 ${rangeName(hours * HOUR)}没有任务`, { lanes: true, note: `近 7 天里有 ${num(n)} 个`, action: { text: '看近 7 天', run: () => setRange('timeline_hours', 168) } })
    : sockets(hours < 168 ? '还没有任务' : '近 7 天没有任务', { lanes: true, note: SUBMIT, action: WHERE });
}

/* The same runs as rows, only those that are chosen. */
function tableOf(m, t, lit) {
  const rows = [...t.lists.values()].flat().filter((r) => !lit || lit(r)).sort((x, y) => y.of.created - x.of.created);
  return { head: ['任务', '任务名', '项目', '集群', { text: '卡', num: true }, '提交', '开跑', '结束', '结果', { text: '等了（分钟）', num: true }, { text: '跑了（小时）', num: true }],
    rows: rows.map((r) => { const o = r.of, l = lifeOf(o, m.to), end = o.ended ?? null; return [r.name, o.name, project(r.part).name, o.cluster, o.gpus, stamp(o.created), isNum(o.started) ? stamp(o.started) : '', end === null ? '' : stamp(end), nameOf(o), Math.round(l.waited / 60), l.ran === null ? null : +(l.ran / HOUR).toFixed(2)]; }) };
}
