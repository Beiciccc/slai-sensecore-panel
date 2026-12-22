/* 小窗: the popover of the menu bar item, opened for three seconds at a time.
 *
 * It is 大屏 in small. On the material of the popover stands how many cards I have and how many wait. Below lie the plates: what has to
 * be known first, if there is anything; my cards by project, a cell for each of them, and how many more wait; the last day, how many cards
 * there were and how much of them computed, with what happened last; and the clusters. Every part is a link to its page, which the
 * app opens in the main window. */

import { classes, h, island, memo } from '../core/dom.js';
import { belongs, computing, lanesOf, waitOf, whereTo } from '../core/advice.js';
import { link } from '../core/api.js';
import { invalidate } from '../core/app.js';
import { average, byProject, byWork, cards, cardsAt, isIdle, lately, SIGNS, slices, STATES } from '../core/cards.js';
import { state, use } from '../core/data.js';
import { clamp, clock, isNum, join, now, num, spanMin, sum, when } from '../core/format.js';
import { bySlot, clusterShort, insights, project } from '../core/names.js';
import { asked, first, forecast, waiting } from '../core/queue.js';
import { hashFor, route } from '../core/router.js';
import { endOf, keyOf, present, rowsOf, titleOf, upToDate } from '../core/runs.js';
import { unit } from '../core/size.js';
import { ERROR_KINDS, fetched, status } from '../core/status.js';
import { wavesOf, waveTip } from '../core/waves.js';
import { alpha, canvas, hideTip, ramp, showTip, themeVersion, timeTicks, tone, wide } from '../charts/core.js';
import { inkOn } from '../charts/wall.js';
import { empty, swatch } from '../parts/bits.js';
import { cardTip, requestTip } from '../parts/cards.js';
import { icon } from '../parts/icons.js';
import { mood } from '../parts/mood.js';

const HOUR = 3600, DAY = 86400;
/** So many cards have a lane of their own each, and so many requests are told one by one. */
export const FEW = 6;

/* ------------------------------------- what the small window and the big screen have in common */

/** What my cards do, in parts that make up all of them: {ok, rest: those that do nothing, fresh: not begun yet, dark: not sampled yet}, and util: the average in %, or null. */
export function working(list) {
  const count = (state) => list.filter((x) => x.state === state).length;
  return { ok: count('ok'), rest: count('idle') + count('stall'), fresh: count('new'), dark: count('none'), util: average(list, (x) => x.util) };
}

/** The reading of a card, for a cell that is large enough to be written on: {text, brief: for a smaller one, word: what it is}. */
export const saidOf = (x, blind) => blind ? { text: spanMin(x.age * 60), word: '已跑' } : isIdle(x) ? { text: spanMin(x.idleMin), word: STATES[x.state] } : x.state === 'new' ? { text: spanMin(x.age * 60), word: STATES.new } : x.util === null ? { text: '', word: STATES.none } : { text: num(x.util) + '%', brief: num(x.util) };

/** My runs of the last day with those of now as the snapshot has them, or what the snapshot alone knows while there is no answer. */
export const runsOf = (answer) => rowsOf(answer ? upToDate(answer, state.snap) : present(state.snap, 24));

/** My requests in the order in which they will probably start: {...request, starting, f: its forecast, at: when it has started in half of all cases, or null}. */
export function due({ eta, data }) {
  return waiting().map((q) => {
    // The forecast has no figures for one that is starting: it runs within minutes.
    const f = eta.get(q.key) || null, starting = q.of.phase === 'starting';
    return Object.assign(q, { starting, f, at: starting ? now() : f && isNum(f.p50) ? data.now + f.p50 * 60 : null });
  }).sort((a, b) => (a.at ?? 9e12) - (b.at ?? 9e12));
}

/** The next start: {at, one: the request, where that is known}, or null. Of a few requests it is the first one at its own time. Of many it is seldom certain which
 *  one it will be: then it is when any of them starts, which is sooner. `queue`: as due() gives it. */
export function nextOf(queue, { eta, data }) {
  const rest = queue.filter((q) => !q.starting), one = rest.find((q) => isNum(q.at));
  return !one ? null : queue.length <= FEW ? { at: one.at, one } : { at: data.now + Math.max(1, first(rest, eta).p50) * 60, one: null };
}

/** "24 张在排队", "24 张和 1 份 MIG 在排队". */
export function queued(list) {
  const { slices, text } = asked(list);
  return text + (slices ? ' ' : '') + '在排队';
}

/** For a figure how many cards wait, and its word: [24, '在排队'], or [1, '份 MIG 在排队'] where only slices of a card do. */
export function waits(list) {
  const { cards: n, slices } = asked(list);
  return n || !slices ? [n, '在排队'] : [slices, '份 MIG 在排队'];
}

/**
 * The clusters for a glance, at most `most` of them, those that are advised and those with my cards first: [{c, name, wait: [the words, the
 * minutes] of how long a card takes to come, or null, usual: '平时等 …' beside a wait of the moment, why: the reason when there is none, best: which
 * requests belong there, {say, brief}, or null}]. Null until something is known.
 */
export function clusters(list, most) {
  const a = use('/api/spot', { hours: 72 }, { every: 60 }), f = forecast();
  if (!a.data && !a.error) return null;
  const own = (c) => a.data ? c.mine_gpus : list.filter((x) => x.cluster === c.name).length, { half, best } = memo('mini.where', [a.data, f.data, f.error], () => where(a.data, f));
  return computing(a.data || state.snap).map(moody)
    .map((c) => ({ c, name: c.display_name || c.name, own: own(c), best: best(c.name), ...waited(c, half.get(c.name)) }))
    .sort((x, y) => !x.best - !y.best || y.own - x.own).slice(0, most).sort((x, y) => (x.c.name < y.c.name ? -1 : 1));
}

/* Where too little is known the word would be 说不准, which says less than the reason and what is usual. Then there is none. */
const moody = (c) => c.mood === 'unknown' ? Object.assign({}, c, { mood: null }) : c;

/* {half: Map(cluster → the minutes that half of the requests wait), best(cluster)}. As long as nobody knows how long cards stay, a request belongs where it starts
 * clearly sooner, by the rule of 抢卡. */
function where(spot, { data, error }) {
  if (!spot || !(data || error)) return { half: new Map(), best: () => null };
  const parts = whereTo(spot, data), lanes = lanesOf(spot, data, 1).filter((l) => isNum(l.wait.p50)).sort((a, b) => a.wait.p50 - b.wait.p50), [first, next] = lanes.map((l) => l.wait.p50), sooner = next - first >= Math.max(5, next * 0.1) ? lanes[0].name : null;
  return { half: new Map(lanes.map((l) => [l.name, l.wait.p50])), best: (name) => parts ? belongs(parts, name) : name === sooner ? { say: '交到这里，开跑更快', brief: '开跑更快' } : null };
}

/* As the queue moves now, and beside it what is usual; that alone where nobody started in these hours. The snapshot knows the last six of them. */
function waited(c, half) {
  const { now: here, usual } = waitOf(c), long = usual ?? half ?? (c.wait_recent || {}).p50;
  if (isNum(here)) return { wait: ['现在要等', here], usual: !isNum(long) ? null : spanMin(long) === spanMin(here) ? '平时也是' : '平时等 ' + spanMin(long), why: null };
  return { wait: isNum(long) ? ['一般等', long] : null, usual: null, why: !c.last_3h ? null : c.last_3h.starts === 0 ? '近 3 小时没人开跑' : isNum(long) ? null : '要等多久说不准' };
}

/** kind → [the word, the drawing]. */
const EVENT = { start: ['开跑', 'running'], done: ['跑完', 'done'], wave: ['回收潮', 'flag'], taken: ['被收回', 'taken'], failed: ['失败', 'failed'], stopped: ['停掉', 'stopped'] };
const ending = (r) => r.reclaimed ? 'taken' : r.phase === 'succeeded' ? 'done' : r.phase === 'failed' ? 'failed' : 'stopped';

/**
 * The last `n` things that happened to these runs, newest first: [{key, t, since, kind, runs, gpus, colors, wave}]. A wave is the one of
 * all other pages, with its time and its number of my cards; what it took is not told a second time. Of the rest, runs of one kind that
 * lie less than four minutes apart are one event. A loss in the last hour is not pushed out by the starts after it.
 */
export function happened(runs, waves, n) {
  const all = [], open = {}, inWave = (r) => waves.some((w) => w.cluster === r.cluster && endOf(r) >= w.t - 60 && endOf(r) <= w.t_end + 60);
  const out = waves.map((w) => ({ key: w.key, t: w.t, since: w.t, kind: 'wave', runs: [], gpus: w.n, colors: Object.keys(w.projects).filter((id) => w.projects[id]).map(project).sort(bySlot).map((p) => p.color), wave: w }));
  for (const r of runs) {
    if (isNum(r.started)) all.push([r.started, 'start', r]);
    if (isNum(endOf(r)) && !(r.reclaimed && inWave(r))) all.push([endOf(r), ending(r), r]);
  }
  for (const [t, kind, r] of all.sort((a, b) => b[0] - a[0])) {
    let e = open[kind];
    if (!e || e.since - t > 240) out.push(e = open[kind] = { key: kind + keyOf(r), t: Math.min(t, now()), kind, runs: [], gpus: 0, colors: [] });
    const { color } = project(r.project);
    if (!e.colors.includes(color)) e.colors.push(color);
    e.since = t;
    e.runs.push(r);
    e.gpus += r.gpus || 0;
  }
  const last = out.sort((a, b) => b.t - a.t).slice(0, n), loss = out.filter((e) => now() - e.t < HOUR && ['wave', 'taken', 'failed'].includes(e.kind)).sort((a, b) => b.gpus - a.gpus || b.runs.length - a.runs.length)[0];
  return n < 1 || !loss || last.includes(loss) ? last : [...last.slice(0, n - 1), loss];
}

/* The name of a run, its middle left out where there is no room for all of it: the end tells the runs of one series apart. It is
 * cut to the letter: a cut made by the stylesheet leaves a gap beside it. */
const RunName = island({ tag: 'b', create(host, first) {
  let name = first.name;
  function fit() {
    const at = Math.max(name.lastIndexOf('-'), name.lastIndexOf('_')), tail = name.slice(at > 0 && name.length - at <= 12 ? at : -6);
    let n = name.length - tail.length;
    host.textContent = name;
    while (n > 1 && host.scrollWidth > host.clientWidth) host.textContent = name.slice(0, --n).replace(/[-_]$/, '') + '…' + tail;
    host.title = host.textContent === name ? '' : name;
  }
  host.textContent = name;
  host.style.textOverflow = 'clip';                                      // half a pixel too much is no reason for a second sign
  const size = new ResizeObserver(fit);
  size.observe(host);
  return { update(next) { if (next.name !== name) { name = next.name; fit(); } }, destroy() { size.disconnect(); } };
} });

/** The line of an event: its sign, when, what, and how many cards of which projects; of a single run its name, where `named` allows. */
export function told(e, named = true) {
  const [word, name] = EVENT[e.kind];
  return [h('span', { class: 'row-mark' }, icon(name)), h('time', null, when(e.t)), h('span', null, word),
    h('span', { class: 'row-own' }, named && e.runs.length === 1 ? h(RunName, { name: titleOf(e.runs[0]) }) : h('b', null, e.gpus ? num(e.gpus) + ' 张' : num(e.runs.length) + ' 个'), e.colors.slice(0, 4).map((c) => swatch(c)))];
}

/** Why what is shown is not the present, and of when it is; null when all is well. */
export function trouble() {
  const { state: is } = status(), src = state.snap.sources.jobs_active, kind = ERROR_KINDS[src.error_kind];
  const why = is === 'auth' ? '会话过期，要重新打开' : is === 'down' ? (link.down.network ? '后端没有回应' : '后端出错') : src.ok === false || src.stale ? '取不到平台的数据' + (kind ? '，' + kind : '') : null;
  return why && { why, at: isNum(src.updated_at) ? clock(src.updated_at) : null };
}

/* ------------------------------------------------------------------ the window around it */

const shell = () => window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.shell;
const tell = (what) => { const s = shell(); if (s) s.postMessage(what); return !!s; };

/* The popover is as high as what it shows. */
const size = new ResizeObserver((list) => { const high = list[list.length - 1].target.offsetHeight; if (high) tell({ height: Math.min(640, high) }); });
/* What it shows is laid out for the width there is, and in a browser for the height as well. */
window.addEventListener('resize', () => { if (route.page === 'mini') invalidate(); });

const follow = (hash, e) => { if (tell({ open: hash })) e.preventDefault(); };
/** The attributes of a link to a page. In a browser, without the app around it, the link itself goes there. */
const to = (page, args) => ({ href: hashFor(page, args), onclick: (e) => follow(e.currentTarget.getAttribute('href'), e) });

/* ------------------------------------------------------------------ the page */

export function view() {
  const s = state.snap, late = state.setup ? null : trouble();
  return h('div', { class: classes('mn', late && 'is-late'), ref: (node) => size.observe(node) },
    state.setup ? ask('还没有设置工作空间', 'overview') : !s.config.user_name ? ask('没有填账号', 'settings', { section: 'connection' }) : parts(s, late));
}

const ask = (text, page, args) => h('div', { class: 'mn-ask' }, empty(text, { icon: 'settings' }), h('a', Object.assign({ class: 'btn' }, to(page, args)), '去设置'));

/* How high the parts are, in rem, as in the styles, each with the gap below it. The cards get what is left. */
const HIGH = 63.8, TALL = { top: 8.8, notice: 3.9, head: 3, foot: 1.3, strip: 5.2, line: 2.5, pair: 4.2, single: 2.6, end: 1 };
const inRem = (px) => px / unit() / 10, across = () => Math.min(44, inRem(innerWidth)) - 3.6;             // between the edges of the plates

function parts(s, late) {
  const c = cards(), runs = lately(), f = forecast(), g = use('/api/gpu/history', { hours: 26 }, { every: 120 }), sky = clusters(c.list, 4) || [], t = Math.floor(now() / 60) * 60, full = late ? null : filling(s);
  const d = memo('mini', [s, c.list, c.pending, c.blind, runs.data, f.data, g.data, sky.length, !!late, t, themeVersion(), innerWidth, innerHeight], () => {
    const known = runsOf(runs.data), rows = runs.data ? known : [], queue = due(f), layers = layersOf(c, queue), points = (g.data && g.data.points) || [];
    const strip = runs.data ? rows.some((r) => isNum(r.started)) : !runs.error, hours = strip || (!!runs.error && fetched('jobs_active'));
    const free = (shell() ? HIGH : clamp(inRem(innerHeight), 48, HIGH)) - TALL.top - (late || full ? TALL.notice : 0) - TALL.head - TALL.foot - hours * TALL.head - strip * TALL.strip - TALL.foot - (sky.length ? highOf(sky) + TALL.foot : 0) - TALL.end;
    // With many projects their cards come first: what happened gets the lines that are left.
    const room = Math.max(0, Math.floor((free - layers.length * (LEAST + PAD)) / TALL.line));
    const waves = runs.data ? wavesOf(runs.data.waves).filter((w) => w.t > t - DAY) : [], news = happened(known, waves, Math.min(layers.length ? 3 : 5, room));
    return { queue, next: nextOf(queue, f), was: cardsAt(runs.data, now() - HOUR), strip, hours, rows, points, share: averageOf(rows, points, t), waves, news, wall: layers.length ? wall(layers, c, free - news.length * TALL.line) : null };
  });
  const quiet = !d.wall && !d.hours;
  return [top(s, d, late, quiet), late ? notice('why', 'warning', late.why, to('settings', { section: 'check' })) : null, full ? notice('afs', full.level, full.title, to('storage')) : null, d.wall, d.hours || d.news.length ? day(s, d, t) : null, weather(sky)];
}

const live = (text, cls) => h('a', Object.assign({ class: classes('live', cls), 'data-state': status().state }, to('settings', { section: 'check' })), h('i', { class: 'dot' }), h('b', null, text));

/* My cards on the left, and what waits on the right. */
function top(s, d, late, quiet) {
  // Nothing has been read yet, which is not the same as 0.
  if (!fetched('jobs_active')) return h('div', { key: 'top', class: 'mn-top' }, live(status().text, 'is-word'));
  const m = s.summary.mine, was = !late && (d.was || m.running_gpus) ? d.was : null, [n, word] = waits(d.queue), begins = waits(d.queue.filter((q) => q.starting));
  const first = !n || late ? null : begins[0] ? `${num(begins[0])} ${begins[1].startsWith('份') ? '份' : '张'}正在启动` : d.next ? join('第一张约', when(d.next.at)) : '开跑时间说不准';
  return h('div', { key: 'top', class: 'mn-top' },
    h('a', Object.assign({ class: 'mn-lead' }, to('overview')), h('b', { class: classes('num', !m.running_gpus && 'is-nil'), style: { '--digits': String(m.running_gpus).length } }, num(m.running_gpus)),
      h('span', null, !m.running_gpus && slices().length ? h('small', null, `有 ${num(sum(slices(), (x) => x.parts))} 份 MIG 在跑`) : quiet && !late ? h('small', null, '过去一天没有跑过任务') : isNum(was) ? h('small', null, was === m.running_gpus ? '和 1 小时前一样' : `1 小时前 ${num(was)} 张`) : null, '张卡在用')),
    live(late && late.at ? `停在 ${late.at}` : status().text),
    h('a', Object.assign({ class: 'mn-next' }, to('spot')), first ? h('small', null, first) : null, n ? [h('b', { class: 'num' }, num(n)), word] : h('small', null, '没有在排队的')));
}

/* What has to be known before anything else. */
const notice = (key, sign, text, where) => h('a', Object.assign({ key, class: classes('panel mn-notice', sign === 'critical' && 'is-critical') }, where), icon(sign), h('b', null, text));

/* When AFS is full every run fails. It is said a week before, with the date and the sign that the bell has. */
function filling(s) {
  const x = insights().find((i) => i.kind === 'afs'), days = s.afs ? s.afs.days_to_full : null;
  return x && (x.level === 'critical' || (isNum(days) && days <= 7)) ? x : null;
}

/* ------------------------------------------------------------------ the cards */

/* In rem: the largest cell with its gap and the smallest without it, the least height of a layer, with one line and with two, and what a layer adds
 * to the height of its cells. */
const LARGEST = 3.2, SMALLEST = 0.7, LEAST = 1.7, TWO = 2.8, PAD = 1.1;
/* The cells have whole pixels, or their edges would not be equally sharp and the gaps between them not equal: those of the page,
 * or, where these are drawn with one and a half of the screen, those of the screen. */
const crisp = (v, round = Math.floor) => { const dpr = window.devicePixelRatio || 1, k = 10 * unit() * (dpr % 1 ? dpr : 1); return round(v * k + 0.01) / k; };

/* The brightest first: where nothing is measured, those that have run the longest. What waits is a number, so that the height of a project says how many cards it has. */
const layersOf = (c, queue) => byProject(c.list.slice().sort(c.blind ? (a, b) => b.age - a.age : byWork), queue).map((l) => { const { cards: n, slices } = asked(l.queue); return Object.assign(l, { waits: n ? num(n) : slices ? num(slices) + ' 份' : '', util: average(l.cards, (x) => x.util) }); });

/** Squares in `cols` columns that fill a width: {cols, size, gap}. */
function squares(cols, width) {
  const gap = crisp(clamp(width / cols * 0.1, 0.1, 0.25), Math.round);
  return { cols, gap, size: crisp((width + gap) / cols) - gap };
}
const heightOf = (n, { cols, size, gap }) => { const rows = Math.ceil(n / cols); return rows * size + Math.max(0, rows - 1) * gap; };

/** The largest cells with which all layers fit into the height: {...squares, width: of the cells, high: of those of each layer}. */
function fit(layers, width, least, free) {
  for (let cols = Math.ceil(width / LARGEST); ; cols++) {
    const q = squares(cols, width), high = layers.map((l) => l.cards.length ? Math.max(least, heightOf(l.cards.length, q)) : LEAST);
    if (sum(high) <= free || squares(cols + 1, width).size < SMALLEST) return Object.assign(q, { width: cols * (q.size + q.gap) - q.gap, high });
  }
}

/** The same for a handful of cards, `most` high at the most: {lane: the height of one with its gap, width, high}. */
function fitLanes(layers, width, least, free, most) {
  const lane = crisp(clamp((free - LEAST * layers.filter((l) => !l.cards.length).length) / sum(layers, (l) => l.cards.length), 2.4, most));
  return { lane, width, high: layers.map((l) => l.cards.length ? Math.max(least, l.cards.length * lane - 0.3) : LEAST) };
}

/* From the left the cards of a project counted, its name with how hard they work, the cards themselves, and how many more wait. The left column makes up the
 * large figure above it, and the right one the other. */
function wall(layers, c, room) {
  const none = !c.list.length, digits = String(Math.max(...layers.map((l) => l.cards.length))).length, count = 0.3 + 1.25 * digits, most = Math.max(...layers.map((l) => wide(l.waits, 12.5))), wait = most ? most / 10 + 1.7 : 0;
  const long = (l) => wide(l.name, 12) / 10, name = 1.4 + clamp(Math.max(...layers.map(long)), 4.8, 8.6), width = across() - count - name - 2 - (wait && wait + 0.6);
  const few = c.list.length <= FEW, free = (few ? room : Math.min(room, 13 + 2.4 * layers.length)) - layers.length * PAD, least = layers.length * TWO < free * 0.75 ? TWO : LEAST;
  const g = none ? { width: 0, high: layers.map(() => LEAST) } : few ? fitLanes(layers, width, least, free, c.blind ? 2.8 : c.list.length > 3 ? 4.2 : 5) : fit(layers, width, least, free);
  const card = new Map(c.list.map((x) => [x.key, x])), layer = new Map(layers.map((l) => [l.id, l])), at = (e) => { const n = e.target.closest('[data-card], [data-waits]'); return n ? n.dataset : {}; };
  const point = (e) => {
    const k = at(e), box = e.currentTarget, tip = card.has(k.card) ? cardTip(card.get(k.card), c.step) : layer.has(k.waits) ? waitTip(layer.get(k.waits)) : null;
    if (tip) showTip(box, e.clientX, e.clientY, tip); else hideTip(box);
  };
  return h('section', { key: 'wall', class: classes('panel mn-wall', none && 'is-none', few && 'is-few', least === TWO && 'is-two'), style: { '--wide': g.width.toFixed(3) + 'rem', '--count': count + 'rem', '--wait': wait.toFixed(2) + 'rem' }, onpointermove: point, onpointerleave: (e) => hideTip(e.currentTarget) }, none ? null : work(c),
    layers.map((l, i) => h('a', { key: l.id, class: classes('mn-layer', !l.cards.length && 'is-nil'), style: { '--c': l.color, '--high': g.high[i].toFixed(3) + 'rem' }, href: hashFor('jobs', { project: l.id }), 'aria-label': `${l.name}：${num(l.cards.length)} 张在用，${queued(l.queue)}`,
      // A cell leads to its card, and the number of what waits to the requests.
      onclick: (e) => { const k = at(e); follow(k.card ? hashFor('wall', { card: k.card }) : k.waits ? hashFor('spot', l.queue.length === 1 ? { job: l.queue[0].key } : {}) : hashFor('jobs', { project: l.id }), e); } },
    none ? null : h('b', { class: 'num' }, num(l.cards.length)), h('span', { class: 'mn-name', title: l.name }, h('span', null, l.name), isNum(l.util) && !few && long(l) <= name - 1.4 + 1e-6 ? h('small', null, num(l.util) + '%') : null),
    none ? h('span', { class: 'mn-when' }, begin(l.queue[0])) : few ? lanes(l, c, g) : cells(l, c, g),
    l.waits ? h('span', { class: 'mn-wait', 'data-waits': l.id }, swatch(l.color, true), h('b', null, l.waits)) : null)));
}

/* When a request starts, in the words of 任务. */
const begin = (q) => q.starting ? '启动中' : isNum(q.at) ? join('约', when(q.at)) + ' 开跑' : '说不准';

/** What waits in a project: the first of it, and when each will probably start. */
function waitTip({ queue }) {
  if (queue.length === 1) return requestTip(queue[0], queue[0].f);
  const more = queue.length - 5;
  return { title: queued(queue), rows: queue.slice(0, 5).map((q) => ({ name: q.cards > 1 ? `${q.title} · ${num(q.cards)} 张` : q.title, value: q.starting ? '启动中' : isNum(q.at) ? join('约', when(q.at)) : '说不准' })), foot: more > 0 ? `还有 ${num(more)} 个` : null };
}

/* A card in its colour, or dark: with its sign when it does nothing, and with a dash when nobody has looked yet. */
const rests = (x) => isIdle(x) || x.state === 'new';
function cell(x, c, cls, ...said) {
  const v = rests(x) ? null : c.shade(x), lit = v === null ? null : ramp(...c.ramp)(v);
  return h('i', { key: x.key, 'data-card': x.key, class: classes('tile', lit === null && (rests(x) || c.pending ? 'is-off' : 'is-none'), x.state === 'new' && 'is-new', cls), style: { '--b': lit, '--on': lit && inkOn(lit) } }, said);
}

const cells = (l, c, g) => h('span', { class: 'mn-cells', style: { '--n': g.cols, '--size': g.size.toFixed(3) + 'rem', '--gap': g.gap.toFixed(3) + 'rem' } },
  l.cards.map((x) => cell(x, c, null, rests(x) ? icon(SIGNS[x.state]) : g.width / g.cols >= 2.1 && isNum(x.util) ? num(x.util) : null)));

/* The last hours of a card run into its cell, which says what it does and which one it is. Where nothing was measured there is nothing to run into it. */
function lanes(l, c, { lane }) {
  return h('span', { class: classes('mn-lanes', c.blind ? 'is-blind' : lane < 3.9 && 'is-flat'), style: { '--lane': lane.toFixed(3) + 'rem' } }, l.cards.map((x) => {
    const { text, word } = saidOf(x, c.blind);
    return [c.blind ? null : h(Past, { key: 'past' + x.key, card: x, span: c, color: l.color }), cell(x, c, 'is-said', h('span', null, rests(x) ? icon(SIGNS[x.state]) : null, text ? h('b', { class: c.blind || rests(x) ? null : 'num' }, text) : h('small', null, word)), h(RunName, { name: x.title }))];
  }));
}

/* What the cards do, in parts that make up the large figure, the trouble first. Where nothing was measured, for how long they have run. */
function work(c) {
  const w = working(c.list), part = (n, word, sign) => n ? h('span', { class: sign ? 'is-idle' : null }, sign ? icon(sign) : null, h('b', null, num(n)), word) : null, share = (name, v) => h('span', { class: 'mn-share' }, name, h('b', null, v));
  return h('a', Object.assign({ class: 'mn-head' }, to('wall')), c.blind ? c.pending ? null : share('平均已跑', spanMin(average(c.list, (x) => x.age) * 60)) : [
    part(w.rest, '没在算', 'warning'), part(w.ok, STATES.ok), part(w.fresh, STATES.new), part(w.dark, STATES.none), isNum(w.util) ? share('利用率', num(w.util) + '%') : null]);
}

/* ------------------------------------------------------------------ the last day */

/** What my cards did in the `n` steps of a day that ends now, at `t`, or at `end`: [{n: how many there were, on average, v: how hard they worked, 0…1 or null}]. */
function lastDay(rows, points, t, n, end = t) {
  const step = DAY / n, t0 = end - DAY, out = Array.from({ length: n }, () => ({ n: 0, all: 0, k: 0 }));
  for (const r of rows) {
    const a = Math.max(t0, r.started ?? Infinity), b = Math.min(t, endOf(r) ?? t);
    for (let i = Math.floor((a - t0) / step); i < n && t0 + i * step < b; i++) out[i].n += r.gpus * (Math.min(b, t0 + (i + 1) * step) - Math.max(a, t0 + i * step)) / step;
  }
  for (const p of points) { const x = out[Math.floor((p.t - t0) / step)]; if (x && isNum(p.util)) { x.all += p.util / 100; x.k++; } }
  return out.map((x) => ({ n: x.n, v: x.k ? x.all / x.k : null }));
}

/** How hard the cards worked in the day, in whole hours as 总览 counts it, 0…1, or null where nothing was measured. */
function averageOf(rows, points, t) {
  const known = lastDay(rows, points, t, 24, HOUR * (Math.floor(t / HOUR) + 1)).filter((x) => x.v !== null), all = sum(known, (x) => x.n);
  return all ? sum(known, (x) => x.n * x.v) / all : null;
}

function day(s, d, t) {
  const from = s.sources.jobs_recent.coverage_from, whole = !isNum(from) || from < t - DAY + 600;
  return h('section', { key: 'day', class: 'panel mn-day' },
    d.hours ? h('a', Object.assign({ key: 'head', class: 'mn-head' }, to('usage')), h('span', null, whole ? '近 24 小时' : when(from) + ' 以来', h('b', null, num(s.summary.mine.gpu_hours_24h)), '卡时'),
      !d.strip ? h('span', { class: 'mn-share is-idle' }, icon('warning'), '读不到历史') : isNum(d.share) ? h('span', { class: 'mn-share' }, '利用率', h('b', null, num(d.share * 100) + '%')) : null) : null,
    d.strip ? h('a', Object.assign({ key: 'strip', class: 'mn-strip', 'aria-label': '近 24 小时的卡' }, to('timeline')), h(Day, { rows: d.rows, points: d.points, waves: d.waves, t })) : null,
    d.news.length ? h('div', { key: 'lines', class: 'mn-lines' }, d.news.map(event)) : null);
}

const event = (e) => h('a', Object.assign({ key: e.key, class: 'mn-line is-' + e.kind }, e.runs.length === 1 ? to('timeline', { job: keyOf(e.runs[0]) }) : to('events', { from: Math.floor(e.since), to: Math.ceil(Math.max(e.wave ? e.wave.t_end : e.t, e.since + 60)), what: e.kind })), told(e));

/* ------------------------------------------------------------------ the clusters */

/* How it is there, how long a card takes to come, and in a second line which jobs belong there, or else what is usual or why nothing is known. Of more than two
 * clusters only the first line: a condition that has no room is no advice. */
function saidIn(list) {
  const fits = (text) => wide(text, 12.5) / 10 < across() - 2.8;
  return list.length > 2 ? list.map(() => []) : list.map(({ best, why, usual }) => {
    const advice = best && [best.say, '适合' + best.brief].find(fits);
    return [advice ? h('b', null, advice) : null, why || (advice ? null : usual)].filter(Boolean);
  });
}
/* The word for a cluster compares it with its own past, so what is usual stands with the wait: behind it, where the second line has the advice. */
const beside = ({ c, name, wait, usual }, says) => wait && usual && says.length && !says.includes(usual) && wide(`${clusterShort(name)} ${wait[0]} ${spanMin(wait[1])}，${usual}`, 12.5) / 10 + (c.mood ? 7.4 : 0) < across() ? '，' + usual : null;
const highOf = (list) => sum(saidIn(list), (say) => say.length ? TALL.pair : TALL.single);

function weather(list) {
  const says = saidIn(list);
  return list.length ? h('section', { key: 'sky', class: classes('panel mn-sky', !list.some((x) => x.c.mood) && 'is-plain') }, list.map(({ c, name, wait }, i) =>
    h('a', Object.assign({ key: c.name, class: classes('mn-cluster', !says[i].length && 'is-line'), title: name }, to('spot', { cluster: c.name })),
      h('span', null, c.mood ? mood(c) : null, h('span', { class: classes('mn-where', !c.mood && 'is-first') }, clusterShort(name)), wait ? h('span', { class: 'mn-long' }, wait[0] + ' ', h('b', null, spanMin(wait[1])), beside(list[i], says[i])) : null),
      says[i].length ? h('span', { class: 'mn-say' }, says[i]) : null))) : null;
}

/* ------------------------------------------------------------------ what is drawn */

/** Columns that all begin on a pixel of the screen and end at the right edge: [[x, width, from, to]], from and to in 0…1. */
function columns(w, dpr, about) {
  const px = Math.max(2, Math.round(about * dpr)), n = Math.floor(w * dpr / px), left = Math.round(w * dpr) - n * px;
  return Array.from({ length: n }, (_, i) => [(left + i * px) / dpr, (px - Math.max(1, Math.round(px * 0.28))) / dpr, i / n, (i + 1) / n]);
}

const drawn = (tag, draw, on = () => {}) => island({
  tag,
  create(host, first) {
    let p = first;
    const cv = canvas(host, (...a) => draw(p, ...a));
    on(host, () => p);
    return { update(q) { const same = Object.keys(q).every((k) => q[k] === p[k]); p = q; if (!same) cv.repaint(); }, destroy() { cv.destroy(); hideTip(host); } };
  },
});

/* The last hours of a card: a calm band of its project from its start to now, and in it how hard the card worked. */
const Past = drawn('span', ({ card, span, color }, ctx, w, ht, dpr) => {
  const all = Math.max(1, span.n * span.step), x0 = Math.round(clamp((card.started - span.from) / all, 0, 1) * w * dpr) / dpr, c = tone(color), f = ramp('--u', 4), v = card.hist.util;
  ctx.fillStyle = alpha(c, 0.16);
  ctx.fillRect(x0, 0, w - x0, ht);
  for (const [x, wide, a, b] of span.blind ? [] : columns(w, dpr, 3.5 * unit())) {
    const got = v.slice(Math.floor(a * v.length), Math.ceil(b * v.length)).filter(isNum);
    if (!got.length || x < x0 - 1) continue;
    const k = sum(got) / got.length / 100, high = Math.max(1.5, Math.round(k * (ht - 3 * unit()) * dpr) / dpr);
    ctx.fillStyle = k > 0.05 ? f(k) : tone('--warn');
    ctx.fillRect(x, ht - high, wide, high);
  }
  ctx.fillStyle = c;
  ctx.fillRect(x0, 0, w - x0, 1);
});

/* The last day: how many cards there were, in silver, and in rose how much of them computed. A red line is a reclaim wave. */
const Day = drawn('div', ({ rows, points, waves, t }, ctx, w, ht, dpr) => {
  const u = unit(), foot = 16 * u, head = 7 * u, room = ht - foot - head, cols = columns(w, dpr, 3.4 * u), list = lastDay(rows, points, t, cols.length), most = Math.max(1, ...list.map((x) => x.n)), high = (v) => Math.round(v / most * room * dpr) / dpr;
  ctx.fillStyle = tone('--m1');
  cols.forEach(([x, wide], i) => ctx.fillRect(x, ht - foot - high(list[i].n), wide, high(list[i].n)));
  ctx.fillStyle = tone('--u3');
  cols.forEach(([x, wide], i) => { const y = high(list[i].n * (list[i].v ?? 0)); ctx.fillRect(x, ht - foot - y, wide, y); });
  for (const v of waves) {
    const x = Math.round((1 - (t - v.t) / DAY) * w * dpr) / dpr;
    if (x < 4 * u) continue;
    ctx.fillStyle = alpha(tone('--crit'), 0.75);
    ctx.fillRect(x - 0.5, 3 * u, 1, ht - foot - 3 * u);
    ctx.fillStyle = tone('--crit');
    ctx.beginPath();
    ctx.moveTo(x - 3.5 * u, 0); ctx.lineTo(x + 3.5 * u, 0); ctx.lineTo(x, 5.5 * u);
    ctx.fill();
  }
  ctx.font = `450 ${10.5 * u}px ${getComputedStyle(ctx.canvas).fontFamily}`;
  ctx.fillStyle = tone('--ink-2');
  for (const k of timeTicks(t - DAY, t - 2 * HOUR, w, 72 * u)) { const x = (1 - (t - k.t) / DAY) * w, half = ctx.measureText(k.text).width / 2; if (x >= half && x + half < w - ctx.measureText('现在').width - 10 * u) ctx.fillText(k.text, x - half, ht - 3 * u); }
  ctx.font = `600 ${10.5 * u}px ${getComputedStyle(ctx.canvas).fontFamily}`;
  ctx.fillStyle = tone('--ink');
  ctx.fillText('现在', w - ctx.measureText('现在').width, ht - 3 * u);
}, (host, props) => {
  host.addEventListener('pointermove', (e) => {
    const { rows, points, waves, t } = props(), b = host.getBoundingClientRect(), at = t - (1 - (e.clientX - b.left) / b.width) * DAY, x = lastDay(rows, points, t, 96)[clamp(Math.floor((at - t + DAY) / 900), 0, 95)], wave = waves.find((q) => Math.abs(q.t - at) < 900);
    showTip(host, e.clientX, e.clientY, wave ? waveTip(wave, '') : { title: clock(at), at, rows: [{ color: 'var(--m1)', name: '在用', value: num(x.n) + ' 张' }, x.v === null ? null : { color: 'var(--u3)', name: '利用率', value: num(x.v * 100) + '%' }] });
  });
  host.addEventListener('pointerleave', () => hideTip(host));
});
