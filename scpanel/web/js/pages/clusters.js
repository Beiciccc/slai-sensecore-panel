/* 集群: how long one waits for a card of each cluster now and how safe it is there, who holds them and who stands in line, how it came to
 * that and how often the platform takes cards back, and what tells the clusters apart. */

import { el, h, classes, memo } from '../core/dom.js';
import { ENOUGH, THAN, waitOf } from '../core/advice.js';
import { local } from '../core/app.js';
import { average, byWork, cards, isIdle, SIGNS, STATES, stillFor, takenLately } from '../core/cards.js';
import { state, use } from '../core/data.js';
import { ago, isNum, join, now, num, spanMin, spanSec, sum, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { bySlot, clusterShort, project } from '../core/names.js';
import { forecast } from '../core/queue.js';
import { range, setRange } from '../core/range.js';
import { go, hashFor, route, setArgs } from '../core/router.js';
import { isQueued, isRunning, keyOf, tailOf, titleOf } from '../core/runs.js';
import { fetched, partial, saidAbove } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { lastAt, ramp, told } from '../charts/core.js';
import { Hall } from '../charts/field.js';
import { TimeChart } from '../charts/time.js';
import { empty, legend, pending, rampKey, swatch, TAKEN, waiting } from '../parts/bits.js';
import { cardTip, requestTip, tipFigures, tipHead } from '../parts/cards.js';
import { seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { mood } from '../parts/mood.js';
import { panel } from '../parts/panel.js';
import { sockets } from '../parts/sockets.js';

const HOUR = 3600, RANGES = [[24, '24 小时'], [72, '3 天'], [168, '7 天']], SIZES = [1, 2, 4, 8];
/* A holder is one of my projects ("p:agent"), another member ("u:L900000010"), or all those whose names are not known. */
const MINE = 'mine', OTHERS = 'others', BOXES = 'boxes', MY_BOXES = 'my boxes';
/* who: the holders that are pointed at. front: the clusters that stand large where there are more than two. */
const st = local('clusters', { who: null, front: [] });
const light = (who) => st.set({ who });

const hoursOf = () => range('clusters_hours', 72, RANGES.map((r) => r[0]));

/* ------------------------------------------------------------- who has what */

/** Every cluster with its holders and its line, worked out once per snapshot and reading of the cards. */
const standing = (c) => memo('clusters.standing', [state.snap, c.list, c.blind], () => state.snap.clusters.map((x) => standingOf(state.snap, x, c)));

function standingOf(s, x, c) {
  const jobs = (s.jobs || []).filter((j) => j.cluster === x.name && unitsOf(j)), l = ledger(s.config.show_other_users !== false);
  // The list of jobs may leave out other members, the cluster's own figures count them all the same.
  const missing = (n, which) => Math.max(0, n - sum(jobs, (j) => which(j) ? j.gpus || 0 : 0));
  seat(l, x, jobs, c, missing(x.running_gpus, isRunning));
  const box = boxed(l, s, x), line = lineOf(l, jobs), unseen = missing(x.queued_gpus, isQueued);
  if (unseen) l.unnamed().waits += unseen;
  const all = [...l.holders.values()], mine = all.filter((g) => g.side === MINE && g.n).sort(bySlot), others = all.filter((g) => g.side === OTHERS && g.n).sort((a, b) => b.n - a.n || (a.name < b.name ? -1 : 1));
  const my = sum(mine, (g) => g.n), their = sum(others, (g) => g.n), first = line.find((q) => q.color), since = (q) => (now() - l.things.get(q.key).job.created) / 60, single = line.find((q) => q.gpus === 1 && l.things.get(q.key).job.quota !== 'RESERVED');
  return { name: x.name, debug: x.kind === 'debug', mig: /mig/i.test(x.name), of: x, things: l.things,
    all, mine, others, people: others.filter((g) => g.id !== OTHERS).length, box, my, their, running: my + their,
    line, unseen, queued: sum(line, (q) => q.gpus) + unseen, asked: sum(line, (q) => q.color ? q.gpus : 0), first: first && first.key,
    oldest: Math.max(x.oldest_queue_min || 0, line.length ? since(line[0]) : 0), single: single ? since(single) : null };
}

const unitsOf = (j) => j.gpus || j.mig || 0;

/** What is written down about a cluster: its holders, and what is behind each cell and each request (`things`, by key). */
function ledger(named) {
  const holders = new Map(), things = new Map();
  const add = (id, o) => { if (!holders.has(id)) holders.set(id, Object.assign({ id, n: 0, waits: 0, cells: [] }, o)); return holders.get(id); };
  const unnamed = () => add(OTHERS, { side: OTHERS, name: '别人' });
  const holderOf = (j) => {
    const p = j.mine ? project(j.project) : null;
    return p ? add('p:' + p.id, { side: MINE, name: p.name, color: p.color, slot: p.slot }) : named && j.user ? add('u:' + j.user, { side: OTHERS, name: j.user }) : unnamed();
  };
  const hold = (g, cell, thing) => { g.n++; g.cells.push(Object.assign({ who: g.id }, cell)); things.set(cell.key, Object.assign({ of: g }, thing)); };
  return { holders, things, add, unnamed, holderOf, hold };
}

/** The cards of the jobs: mine with what they do, those of the others, and `more` of which nobody says whose they are. */
function seat({ holderOf, unnamed, hold }, x, jobs, c, more) {
  for (const k of c.list.filter((y) => y.cluster === x.name).sort(c.blind ? (a, b) => b.age - a.age : byWork)) hold(holderOf(k.of), cellOf(k, c), { card: k });
  for (const j of jobs.filter((y) => isRunning(y) && !(y.mine && y.gpus)).sort((a, b) => unitsOf(b) - unitsOf(a) || a.started - b.started)) {
    const g = holderOf(j);
    for (let i = 0; i < unitsOf(j); i++) hold(g, plain(keyOf(j), i, j.mine, j.mine ? titleOf(j) : g.name, '跑了 ' + spanSec(now() - j.started), `${g.name} 的一张卡`), { job: j });
  }
  for (let i = 0; i < more; i++) hold(unnamed(), plain('other', i, false, '别人', '', '别人的一张卡'), {});
}

/** The cards of the containers, counted apart from those of the jobs as in all other figures. */
function boxed({ add, holderOf, things }, s, x) {
  const box = { id: BOXES, side: OTHERS, name: '容器', n: 0, waits: 0, cells: [] };
  for (const a of (s.cci_apps || []).filter((y) => y.cluster === x.name && y.state === 'RUNNING')) for (let i = 0; i < a.gpus * a.ready; i++) {
    const g = a.mine ? add(MY_BOXES, { side: MINE, name: '我的容器', color: 'var(--px)', slot: null }) : holderOf(a);
    const cell = plain('box ' + a.name, i, a.mine, a.mine ? a.display_name || a.name : g.name, '在容器里', `${g.name}，一张卡在容器里`);
    box.n++;
    box.cells.push(Object.assign({ who: g.id }, cell));
    things.set(cell.key, { of: g, box: a });
  }
  return box;
}

/** The requests in the order they were made. */
function lineOf({ holderOf, things }, jobs) {
  let ahead = 0;
  return jobs.filter(isQueued).sort((a, b) => a.created - b.created).map((j, i) => {
    const g = holderOf(j), n = unitsOf(j), key = keyOf(j), title = titleOf(j);
    things.set(key, { of: g, job: j, place: i + 1, ahead, gpus: n });
    ahead += n;
    g.waits += n;
    return { key, run: key, who: g.id, color: g.color || null, gpus: n, name: title, tail: tailOf(title), label: `${j.mine ? title : g.name}，要 ${num(n)} 张，排在第 ${num(i + 1)} 位` };
  });
}

/** A card of which only the holder is known, as a cell. */
const plain = (run, i, mine, name, word, label) => ({ key: run + '#' + i, run, v: null, state: mine ? 'none' : 'other', name, tail: '', text: '', word, label });

/** One of my cards as a cell: lit by what it does, or by how long it has run where nothing can be read. */
function cellOf(k, c) {
  const v = c.shade(k), said = c.blind ? { v, state: 'ok', text: spanMin(k.age * 60), word: '已跑' }
    : { v, state: v === null && !isIdle(k) && k.state !== 'new' ? 'none' : k.state, text: isNum(k.util) ? num(k.util) + '%' : '', word: isIdle(k) ? stillFor(k) + '没在算' : k.state === 'new' ? STATES.new : isNum(k.mem) ? `显存 ${num(k.mem)}%` : STATES.none };
  return Object.assign(said, { key: k.key, run: k.run, name: k.title, tail: tailOf(k.title), level: k.state === 'stall' && isNum(k.mem) ? k.mem / 100 : 0,
    hist: k.hist.util.map((x) => isNum(x) ? x / 100 : null), label: `${k.title}，${c.blind ? '已跑 ' + said.text : isNum(k.util) ? '利用率 ' + said.text : STATES.none}` });
}

/** The basins of a cluster: my projects, the largest of the others by name (`most` places for them), single ones together, and
 *  the containers. */
function basinsOf(m, c, most) {
  const basin = (g, note) => Object.assign({ cards: g.cells, note, label: `${g.name}，${num(g.n)} ${unit(m)}${note ? `，${measure(c)} ${note}` : ''}` }, g);
  const people = m.others.filter((g) => g.id !== OTHERS), unnamed = m.others.filter((g) => g.id === OTHERS);
  let named = people.length <= 2 ? people : people.filter((g, i) => i < most - 1 && g.n > 1), rest = people.filter((g) => !named.includes(g));
  if (rest.length === 1) { named = people; rest = []; }
  const mine = m.mine.map((g) => basin(g, usual(m, g.cells, c))), theirs = [...named, ...(rest.length ? [gathered(rest)] : []), ...unnamed].map((g) => basin(g)), boxes = m.box.n ? [basin(m.box)] : [];
  if (theirs.length) theirs[0].apart = mine.length > 0;
  if (boxes.length) boxes[0].apart = mine.length + theirs.length > 0;
  return [...mine, ...theirs, ...boxes];
}

const gathered = (rest) => ({ id: 'rest', name: `另外 ${num(rest.length)} 人`, n: sum(rest, (g) => g.n), cells: rest.flatMap((g) => g.cells), rest });

/** How hard cards of mine work on the average, or how long they have run where nothing can be read. */
function usual(m, cells, c) {
  const v = average(cells.map((y) => m.things.get(y.key).card).filter(Boolean), (k) => c.blind ? k.age : k.util);
  return !isNum(v) ? '' : c.blind ? spanMin(v * 60) : num(v) + '%';
}

const measure = (c) => c.blind ? '平均已跑' : '平均利用率';

/* ---------------------------------------------------------------- the page */

/** The clusters that stand large: the one that was asked for, or the computing ones. Of more than two it is the two with most
 *  of my cards and requests, and they keep their places as long as the window is open. */
function inFront(list) {
  const asked = list.find((m) => m.name === route.args.cluster), main = list.filter((m) => !m.debug), some = main.length ? main : list;
  if (asked || some.length <= 2) return asked ? [asked] : some;
  const mine = (m) => m.my + m.asked;
  if (some.filter((m) => st.front.includes(m.name)).length < 2) st.front = some.slice().sort((a, b) => mine(b) - mine(a) || b.running - a.running).slice(0, 2).map((m) => m.name);
  return some.filter((m) => st.front.includes(m.name));
}

export function view() {
  // What was lit when the page was left stays lit in no other visit: an element that is taken away is never told that the pointer has gone.
  if (st.who && !document.querySelector('.p-clusters')) st.who = null;
  const c = cards(), list = standing(c);
  if (!list.length) return h('section', { class: 'panel' }, empty('还没有集群的记录', { icon: 'clusters' }));
  const big = inFront(list), small = list.filter((m) => !big.includes(m)), d = answers(big, c), short = partial(d.hours);
  d.asked = list.length > 1 && big.length === 1 && big[0].name === route.args.cluster;
  d.alone = list.length === 1;
  if (d.asked) undoes(() => setArgs({ cluster: null }));
  // Waits are lengths on one scale, wherever they stand.
  d.longest = Math.max(1, ...list.flatMap((m) => [0, ...SIZES].map((n) => waitFor(m, n, d)).map((v) => v ? v.p80 || v.p50 || 0 : 0)));
  const apart = compared(list, d);
  return [h('div', { key: 'big', class: classes('cl-big', big.length === 1 && 'is-one', lost(d) && 'is-bare') }, big.map((m) => one(m, d))),
    apart || small.length ? h('div', { key: 'foot', class: classes('cl-foot', apart && small.length > 0 && small.length < 4 && 'is-two') }, apart,
      small.length ? others(small, d) : null) : null,
    short ? h('p', { key: 'short', class: 'cl-short' }, short) : null];
}

/** What the page needs beyond the snapshot, and what the large clusters share: the basins, the size of a place in the line. */
function answers(big, c) {
  const hours = hoursOf(), series = (scope) => use('/api/series', { hours, by: 'cluster', scope }, { slot: 'clusters.' + scope, every: 60 }), names = big.map((m) => m.name).join();
  const halls = memo('clusters.halls', [state.snap, c.list, c.blind, names], () => {
    const groups = big.map((m) => basinsOf(m, c, big.length > 1 ? 3 : 7));
    return new Map(big.map((m, i) => [m.name, { groups: groups[i], beside: groups.filter((_, k) => k !== i) }]));
  });
  // What a cluster is like goes by the last three days whatever the charts show, the waves by what they show. An answer that does not
  // tell how long the larger requests wait leaves it to the runs that have started.
  const spot = use('/api/spot', { hours: 72 }, { every: 60 }), untold = spot.data && !spot.data.clusters.some((x) => x.waits);
  return {
    hours, c, names, halls, spot, lit: meant(big), slots: Math.max(...big.map((m) => m.queued)),
    waves: use('/api/spot', { hours }, { every: 60, slot: 'clusters.waves' }), waits: untold ? use('/api/waits', { hours: 72 }, { every: 300 }) : spot,
    eta: forecast().eta, all: series('all'), own: series('mine'), past: use('/api/history', { hours }, { every: 120 }),
  };
}

/** Whose cards are pointed at. Nothing steps back for somebody who has nothing on the large clusters. */
const meant = (big) => st.who && big.some((m) => m.all.some((g) => st.who.includes(g.id))) ? memo('clusters.lit', [st.who], () => new Set(st.who)) : null;

const unit = (m) => m.mig ? '份' : '张';

/** Why the course of a cluster cannot be drawn, if that is so. */
const lost = (d) => [d.all, d.own].map((a) => a.data === undefined && a.error).find(Boolean);

function one(m, d) {
  const error = lost(d);
  return panel({ key: m.name, id: 'cl-' + m.name, class: 'is-lead cl', name: m.name, label: clusterShort(m.name), title: d.alone ? h('b', { class: 'cl-name' }, called(m)) : nameOf(m, d.asked), table: () => figuresOf(m), above: judgement(m, d) },
    counts(m, d), signs(m, d),
    // Without a course the hall takes its room.
    h('div', { class: 'cl-hall' }, hallOf(m, d, error ? 34 : d.halls.size > 1 ? 19 : 17)), place(m),
    !error ? course(m, d) : saidAbove(error.message) ? null : h('p', { class: 'cl-gone' }, `${lately(d.hours)}的曲线没有取到：${error.message}`));
}

const spotOf = (m, d) => (d.spot.data && d.spot.data.clusters.find((x) => x.name === m.name)) || null;

function hallOf(m, d, high) {
  const { groups, beside } = d.halls.get(m.name), u = unit(m), basin = (id) => groups.find((g) => g.id === id);
  return h(Hall, {
    label: `${clusterShort(m.name)} 所有人在用 ${num(m.running)} ${u}，我的 ${num(m.my)} ${u}，在排队 ${num(m.queued)} ${u}`, groups, beside, high, ramp: d.c.ramp, none: '现在没有人在用卡',
    line: m.line, more: m.unseen, slots: d.slots, first: m.first, lit: d.lit, onLight: light,
    tip: (key, all) => all ? basinTip(m, basin(key)) : tipOf(m, key, d), onPick: (key, from) => pick(m, key, from), onGroup: (id) => enter(m, basin(id)),
  });
}

/** Who holds and who waits, as a table. */
const figuresOf = (m) => ({ head: ['谁', { text: '在用', num: true }, { text: '在排队', num: true }, { text: '最久的等了（分钟）', num: true }],
  rows: m.all.filter((g) => g.n || g.waits).map((g) => {
    const q = m.line.find((x) => x.who === g.id);
    return [g.name, g.n, g.waits, q ? Math.round((now() - m.things.get(q.key).job.created) / 60) : null];
  }) });

/** The short name that stands on all other pages, then the one a request is sent to: this is the page that brings them together. */
const called = (m) => { const short = clusterShort(m.name); return short === m.name ? short : [short, h('small', null, m.name)]; };
/** The name brings the cluster forward, or the others back. */
const nameOf = (m, asked) => h('button', { type: 'button', class: 'cl-name', title: asked ? '看全部集群' : '只看这个集群', onclick: () => setArgs({ cluster: asked ? null : m.name }) },
  called(m), h('span', { 'data-nopicture': true }, icon(asked ? 'close' : 'full')));

/* ----------------------------------------------------------- the judgement */

/** The words that lead: how hard it is to get a card here and how long one waits now, beside it what is usual; and under it how safe the
 *  card is then. What has no room any more goes from the end: `parts` are said in the order of their weight. What to send here is what 抢卡
 *  tells, for the clusters that compute. */
function judgement(m, d) {
  if (d.spot.pending && !d.spot.data) return h('div', { class: 'cl-lead' }, waiting(48));
  const c = spotOf(m, d), { say, aside, parts, tip } = judged(m, d, c), sign = c && c.mood && c.mood !== 'unknown';
  const words = m.debug || !c ? say : h('a', { class: 'cl-to', href: hashFor('spot', { cluster: m.name }), title: join('抢卡：多长的活交到', clusterShort(m.name)) }, say);
  return h('div', { class: 'cl-lead' },
    h('div', { class: 'cl-say' }, h('p', null, sign ? [h('span', { tabindex: '0', ...told(() => yardstick(m, d, c)) }, mood(c)), h('i', null, '，')] : null, words), aside ? h('small', null, aside) : null),
    h('p', Object.assign({ class: 'cl-risk' }, tip && { tabindex: '0', ...told(tip) }), inParts(parts)));
}

const inParts = (parts) => parts.filter(Boolean).map((x, i) => h('span', { key: i }, i ? '，' : null, x));

/** What the word means where nobody can say how long it takes now. */
const NOBODY = '近 3 小时没人开跑';

/** {say: the sentence behind the word, aside: a remark on it, parts: the line under it, tip: the figures of that line}. */
function judged(m, d, c) {
  const { now: at, usual: often } = waitOf(c), usually = isNum(often) ? `平时${spanMin(at) === spanMin(often) ? '也是' : `等 ${spanMin(often)}`}` : null, recent = m.of.wait_recent, risk = safety(m, d, c), all = [risk.habit, risk.left, risk.lost, risk.mine].filter(Boolean);
  const none = c && c.last_3h && !c.last_3h.starts;
  const tip = all.length && c.survival ? () => survivors(m, d, c) : null;
  if (c && c.mood === 'reclaiming') {
    const w = wavesOf(d.spot.data.waves.filter((x) => x.cluster === c.name), true).pop();
    return { say: isNum(at) ? `现在要等 ${spanMin(at)}` : '要等多久说不准', aside: isNum(at) && usually, tip, parts: [...(w ? [[`${when(w.t)} 起收回 `, B(w.gpus), ' 张'], w.mine ? ['其中我的 ', B(w.mine), ' 张'] : '没有我的', risk.left] : all), !isNum(at) && usually] };
  }
  if (isNum(at)) return { say: `现在要等 ${spanMin(at)}`, aside: usually, parts: all, tip };
  if (c && THAN[c.mood] && none) return { ...(c.mood === 'hard' || !usually ? { say: NOBODY, aside: usually } : { say: usually, aside: NOBODY }), parts: all, tip };
  // Half of those in the line have waited longer than anybody has been seen to wait: then only the least is known.
  if (c && THAN[c.mood]) return { say: c.mood === 'hard' && m.single ? `要等 ${spanMin(m.single)}以上` : THAN[c.mood], aside: usually, parts: all, tip };
  const some = !isNum(often) && recent && isNum(recent.p50);
  return { say: '现在要等多久说不准', aside: none ? NOBODY : null, tip, parts: some ? [`一般等 ${spanMin(recent.p50)}`, `按近 ${num(recent.hours)} 小时的 ${num(recent.n)} 个请求算`]
    : usually ? [usually, ...all] : all.length ? all : [d.spot.data ? '还没有请求开跑过' : saidAbove(d.spot.error.message) ? null : `没有取到：${d.spot.error.message}`] };
}

const B = (n) => h('b', null, num(n)), share = (v) => num(v * 100) + '%';
/* How long a card must have run to be asked whether it is still there; where nobody ran for four hours yet, for less. */
const AFTER = [['4 小时后', 's240'], ['1 小时后', 's60'], ['5 分钟后', 's5']];

/** What becomes of the cards here: the habit of the cluster, how many are left to run, how many it took lately, and how many of them were mine. */
function safety(m, d, c) {
  if (!c) return {};
  const l = c.last_3h, s = c.survival, seen = s && s.n >= ENOUGH && AFTER.find(([, key]) => isNum(s[key])), mine = l && l.reclaimed ? Math.min(l.reclaimed, takenLately(3 * HOUR).filter((x) => x.cluster === m.name).length) : 0;
  return { habit: often(m, d, c) ? '常回收' : null, left: seen ? [`开跑 ${seen[0]} `, h('b', null, share(s[seen[1]])), ' 没被收回'] : s && s.n ? `${lately(72)}只开跑过 ${num(s.n)} 个任务，多久会被收回说不准` : null,
    lost: !l ? null : l.reclaimed ? ['近 3 小时收回 ', B(l.reclaimed), ' 张'] : s && s.n ? '近 3 小时没有收回' : null, mine: mine ? ['其中我的 ', B(mine), ' 张'] : null };
}

/** Does it take cards back several times a day? By the last two weeks, or as long as there are records. */
function often(m, d, c) {
  if (c.rhythm) return isNum(c.rhythm.every_h) && c.rhythm.every_h <= 8;
  return wavesOf(d.spot.data.waves.filter((w) => w.cluster === m.name), true).length >= 3 * reach(72) / 24;
}

function survivors(m, d, c) {
  const l = c.last_3h || {}, s = c.survival;
  return { title: `${clusterShort(m.name)}，开跑以后没被收回的`, rows: [...AFTER].reverse().filter(([, key]) => isNum(s[key])).map(([name, key]) => ({ name, value: share(s[key]) })),
    note: isNum(l.starts) ? `所有人近 3 小时开跑 ${num(l.starts)} 张，收回 ${num(l.reclaimed)} 张` : null, foot: `按${lately(72)}开跑的 ${num(s.n)} 个任务算，自己跑完的不算` };
}

/** What the word is measured by: this very cluster in the days before, so that an easy one can still ask for a longer wait than a hard one.
 *  With less than three starts to go by, the backend takes the request that has waited longest. */
function yardstick(m, d, c) {
  const { now: at, usual: often } = waitOf(c), w = c.wait_now || {}, few = isNum(w.n) && w.n < 3, rows = [['现在要等，按近 3 小时', at], [`平时等，按${lately(72)}`, often]].filter((r) => isNum(r[1])).map(([name, v]) => ({ name, value: spanMin(v) }));
  return c.mood === 'reclaiming' ? { title: '正在回收', note: '最近一次回收潮过去还不到 20 分钟', rows }
    : { title: join('和' + clusterShort(m.name), '自己的平时比'), rows, foot: few ? '近 3 小时开跑的不到 3 个，按等得最久的请求算' : '10 分钟以内，或不到平时的六成，算好抢。到平时的 1.7 倍算难抢' };
}

/** Hours that the records reach back, `hours` at the most. */
function reach(hours) {
  const src = state.snap.sources.jobs_recent;
  return Math.max(1, Math.min(hours, src && src.coverage_from ? (now() - src.coverage_from) / HOUR : hours));
}
/** "近 3 天", or less when the records do not reach back that far. */
function lately(hours) { const n = reach(hours); return n >= 36 ? `近 ${num(n / 24)} 天` : `近 ${num(n)} 小时`; }

/* ------------------------------------------------- what the hall counts, and its signs */

const KINDS = [['SPOT', '闲时'], ['RESERVED', '标准']];
/** Behind everybody's number, `which` being running or queued: what kind of card it is, and how many have one that does not compute yet or not just now. */
function kinds(m, which) {
  const runs = which === 'running', of = m.of.by_quota || {}, u = ' ' + unit(m), here = (state.snap.jobs || []).filter((j) => j.cluster === m.name && j.phase === 'recovering');
  const rows = [...KINDS.map(([k, name]) => [name, (of[k] || {})[`${which}_${m.mig ? 'jobs' : 'gpus'}`]]), runs ? ['其中正在恢复', sum(here, unitsOf)] : ['其中正在启动', m.mig ? m.of.starting_jobs : m.of.starting_gpus]].filter((x) => x[1]);
  return { title: `${clusterShort(m.name)}，所有人${runs ? '在用' : '在排队'}`, rows: rows.map(([name, n]) => ({ name, value: num(n) + u })), foot: runs && !m.debug && rows.some((x) => x[0] === '标准') ? '标准卡不会被收回' : null };
}

/** Whose cards these are, everybody's first; mine and those of the others light up in the hall. What theirs look like there stands with their number. */
function counts(m, d) {
  const u = unit(m), c = spotOf(m, d), peak = (c && c.peak) || m.of.peak, all = `${u}在用`;
  const part = (name, n, rest, list, key) => h('div', list ? { onpointerenter: () => light(list.map((g) => g.id)), onpointerleave: () => light(null) } : null, key, name, h('b', { class: classes('num', !n && 'is-nil') }, num(n)), rest);
  return h('div', { class: 'cl-counts' }, h('div', m.running ? { tabindex: '0', ...told(() => kinds(m, 'running')) } : null, '所有人', h('b', { class: classes('num', !m.running && 'is-nil') }, num(m.running)), all + (m.running && !m.their ? '，都是我的' : '')),
    m.their ? [m.my ? part('我的', m.my, u, m.mine) : null, part(m.my ? '别人的' : '都是别人的', m.their, u + (m.people ? `，${num(m.people)} 人` : ''), m.others, swatch('var(--strip)'))] : null,
    m.box.n ? h('p', null, `另有 ${num(m.box.n)} ${u}在容器里`) : null,
    peak && !m.debug ? h('p', { title: when(peak.t) }, `近 14 天最多 ${num(peak.gpus)} ${u}`) : null);
}

/** What the look of a cell says: only the signs that occur, the odd ones with their number. */
function signs(m, d) {
  const { blind, ramp: look } = d.c, cells = m.mine.flatMap((g) => g.cells), hard = usual(m, cells, d.c), shut = m.box.cells.filter((x) => x.state === 'none');
  const odd = ['idle', 'stall', 'new', 'none'].map((k) => [k, cells.filter((x) => x.state === k).length]).filter((x) => x[1]);
  if (!cells.length && !shut.length) return null;
  return h('ul', { class: 'legend cl-signs' }, !m.mig && cells.length ? h('li', { key: 'ramp' }, rampKey('0', blind ? '1 天' : '100%', ...look), blind ? '已跑' : '利用率', hard && cells.length > 1 ? ['，平均', h('b', null, hard)] : null) : null,
    odd.map(([k, n]) => h('li', { key: k, class: k === 'new' ? 'is-fresh' : null }, k === 'none' ? h('i', { class: 'dash-key' }) : icon(SIGNS[k]), k === 'none' && m.mig ? '不读利用率' : STATES[k], h('b', null, num(n)))),
    // Nothing is ever read from inside a container.
    shut.length ? h('li', { key: 'shut' }, h('i', { class: 'dash-key' }), '在容器里，不采样', h('b', null, num(shut.length))) : null);
}

/* ------------------------------------------------- pointing at the hall and the line */

function pick(m, key, from) {
  const t = m.things.get(key);
  if (!t) go('members');
  else if (t.box) go('cci', t.box.mine ? { mine: true } : {});
  else if (t.of.side === MINE) openRun(t.card ? t.card.of : t.job, from);
  else enter(m, t.of);
}

const toBoxes = (g) => go('cci', g.id === MY_BOXES ? { mine: true } : {});

function enter(m, g) {
  if (g.id === BOXES || g.id === MY_BOXES) toBoxes(g);
  else if (g.side === MINE) go('jobs', { project: g.id.slice(2), cluster: m.name, state: 'running' });
  else go('members', g.id.startsWith('u:') ? { user: g.name } : {});
}

function tipOf(m, key, d) {
  const t = m.things.get(key), u = ' ' + unit(m);
  if (!t) return { title: `另外 ${num(m.unseen)}${u}在排队`, foot: '不知道是谁的，也不知道排在哪' };
  if (t.card) return cardTip(t.card);
  if (t.box) return boxTip(t, u);
  if (t.place && t.of.side === MINE) return turnTip(t, d.eta.get(key));
  if (t.place) return el('div', { class: 'tip-in' }, tipHead(t.of.name), tipFigures([['排在', `第 ${num(t.place)} 位`], ['要', num(t.gpus) + u], ['已经等了', spanSec(now() - t.job.created)]]));
  return holderTip(m, t.of, t.job ? `这个任务${t.job.gpus > 1 ? '用 ' + num(t.job.gpus) + ' 张，' : ''}跑了 ${spanSec(now() - t.job.started)}` : null);
}

/** One of my requests, and how many that came later went before it. */
function turnTip(t, eta) {
  const tip = requestTip({ of: t.job, title: titleOf(t.job), project: t.job.project, cluster: t.job.cluster, gpus: t.gpus }, eta), past = eta && eta.overtaken;
  if (past && past.n) tip.appendChild(el('div', { class: 'tip-foot' }, `晚交的 ${num(past.n)} 个先开跑了` + (past.same ? `，其中 ${num(past.same)} 个不比它小` : '')));
  return tip;
}

const boxTip = (t, u) => ({ title: t.of.id === OTHERS ? '别人的容器' : t.box.display_name || t.box.name,
  rows: [t.of.id.startsWith('u:') && { name: '成员', value: t.of.name }, { name: '占着', value: num(t.box.gpus * t.box.ready) + u }, { name: '创建', value: ago(t.box.created) }].filter(Boolean) });

const basinTip = (m, g) => g.rest ? { title: g.name, rows: g.rest.slice(0, 8).map((x) => ({ name: x.name, value: num(x.n) + ' ' + unit(m) })), foot: g.rest.length > 8 ? `还有 ${num(g.rest.length - 8)} 人` : null }
  : g.id === BOXES ? { title: `容器占着 ${num(g.n)} ${unit(m)}`, foot: '容器不算在任务用的卡里' } : holderTip(m, g);

function holderTip(m, g, foot) {
  const c = cards(), u = ' ' + unit(m), hard = usual(m, g.cells, c), away = sum(standing(c), (x) => x !== m && !x.mig ? sum(x.all, (y) => y.id === g.id ? y.n : 0) : 0);
  const said = [['这里在用', num(g.n) + u], ['在排队', num(g.waits) + u], g.id !== OTHERS && ['别的集群', num(away) + ' 张'], hard && [measure(c), hard]];
  return el('div', { class: 'tip-in' }, tipHead(g.name, null, g.color), tipFigures(said.filter(Boolean)), foot ? el('div', { class: 'tip-foot' }, foot) : null);
}

/* ---------------------------------------------------------------- the line */

/** What the line says: how long it is, where I stand in it, who has waited longest. */
const place = (m) => h('div', { class: 'cl-place' }, m.queued ? [h('div', { tabindex: '0', ...told(() => kinds(m, 'queued')) }, '所有人', h('b', { class: 'num' }, num(m.queued)), `${unit(m)}在排队`), h('p', null, myPlace(m)),
  m.oldest ? h('p', null, '最久的等了 ', h('b', null, spanMin(m.oldest))) : null] : h('div', null, '没有人在排队'));

/** Where requests are missing in the list, those before mine can only be counted, not named. */
function myPlace(m) {
  const f = m.first && m.things.get(m.first), n = (v) => h('b', null, num(v)), u = ' ' + unit(m), mine = m.asked;
  if (!f) return '里面没有我的';
  if (m.unseen) return ['我的 ', n(mine), `${u}，前面最多还有 `, n(f.ahead + m.unseen), u];
  if (mine === m.queued) return '都是我的';
  const of = mine > f.gpus ? ['我的 ', n(mine), `${u}里，`] : '我的 ';
  if (f.ahead) return [of, mine > f.gpus ? '最靠前的 ' : '', n(f.gpus), `${u}前面还有 `, n(f.ahead), u];
  // All of mine that nobody else stands before.
  const front = m.things.get(m.line.find((q) => !q.color).key).ahead;
  return front === mine ? ['我的 ', n(mine), `${u}排在最前面`] : [of, n(front), `${u}排在最前面`];
}

/* --------------------------------------------------------------- the course */

const KEYS = [{ id: MINE, name: '我的', color: 'var(--ink)', shape: 'stack' }, { id: OTHERS, name: '别人的', color: 'var(--strip)', shape: 'stack' }, { id: 'queue', name: '在排队', color: 'var(--ink-3)', shape: 'hollow' }];
/** What a flag says, as far as there is room for it. */
const flagKey = () => h('p', null, h('span', null, h('i', { class: 'key is-mark', style: { '--c': 'var(--crit)' } }), '回收潮'), h('span', null, '，收回所有人的张数'), h('span', { class: 'is-mine' }, '，我的在后面'));

/** The choice of the span stands with the two charts it rules, and moves them together. */
function course(m, d) {
  const wait = pending(d.all, 120) || pending(d.own, 120), c = wait ? null : memo('clusters.course.' + m.name, [d.all.data, d.own.data, d.past.data, d.waves.data, d.names], () => courseOf(m, d));
  const bare = c && ![...c.areas, c.below].some((a) => a.values.some(Boolean)), old = d.all.old || d.own.old || d.waves.old;
  return h('section', { class: 'cl-course' },
    h('header', null, seg({ label: '看多久', value: d.hours, options: RANGES, onChange: (v) => setRange('clusters_hours', v) }), c && !old && d.waves.data ? rhythm(m, c.marks, d) : null),
    h('div', { class: 'cl-keys' }, c && !bare ? [legend(KEYS), c.marks.length ? flagKey() : null] : null),
    wait || (bare ? sockets('没有用卡的记录', { lanes: true })
      : h('div', { class: classes('fill', old && 'is-old') }, h(TimeChart, Object.assign({
        class: 'is-fill', label: `${clusterShort(m.name)} ${lately(d.hours)}在用和在排队的卡数`, height: 'fill', columns: true, now: true, total: '在用', format: (v) => num(v) + (m.mig ? ' 个任务' : ' 张'),
        // Only the depth of the queue is not a whole number: see courseOf.
        flagKey: false, flagMine: true, markTip: waveTip, onMark: openWave }, c)))));
}

/** How often the platform takes cards back here, when it did last, and the largest time: by the flags of the chart. Which cluster will do
 *  it next is what one comes here for. */
function rhythm(m, marks, d) {
  const n = marks.length, c = spotOf(m, d), before = c && c.rhythm && c.rhythm.last;
  if (!n) return m.debug || (c && c.mood === 'reclaiming') ? null : h('p', { class: 'cl-waves' }, inParts(['没有回收潮', before && before.t_end < now() - d.hours * HOUR && `上一次 ${ago(before.t_end)}`]));
  const last = marks[n - 1], most = marks.reduce((a, b) => b.n > a.n ? b : a), going = c && c.mood === 'reclaiming', mine = (w) => w.mine ? ` ${num(w.mine)} 张` : '';
  const every = n > 2 ? `平均 ${pace(reach(d.hours) / n)}一次` : null, latest = [`上一次 ${ago(last.t_end)}`, last.mine ? `收回我的${mine(last)}` : '没有我的'], largest = n > 1 ? [`最大一次收回 ${num(most.n)} 张`, most.mine ? `其中我的${mine(most)}` : null] : [];
  const tip = () => ({ title: `${clusterShort(m.name)}，${lately(d.hours)}`, rows: [['回收潮', `${num(n)} 次`], n > 2 && ['平均', `${pace(reach(d.hours) / n)}一次`], ['上一次', `${when(last.t)}，${num(last.n)} 张${last.mine ? `，我的${mine(last)}` : ''}`], n > 1 && ['最大一次', `${when(most.t)}，${num(most.n)} 张${most.mine ? `，我的${mine(most)}` : ''}`]].filter(Boolean).map(([name, value]) => ({ name, value })) });
  return h('p', { class: 'cl-waves', tabindex: '0', ...told(tip) }, inParts([`${num(n)} 次回收潮`, every, ...(going ? [] : latest), ...largest]));
}
const pace = (hours) => hours < 36 ? `${num(Math.max(1, Math.round(hours)))} 小时` : `${num(hours / 24, 1)} 天`;

/** Mine and everybody's from the series, the queue from the kept samples. Of slices of a card only the samples know, and they
 *  count the jobs. */
function courseOf(m, d) {
  const all = d.all.data, own = d.own.data, valuesOf = (a) => (a.groups.find((g) => g.id === m.name) || { values: [] }).values, total = valuesOf(all), mine = valuesOf(own);
  const points = ((d.past.data && d.past.data.points) || []).filter((p) => p.c), times = points.map((p) => p.t);
  // Further from the next sample than this, nothing is known. A cluster that a sample does not name had nothing going on.
  const far = 2.5 * Math.max(all.step, times.length > 1 ? (times[times.length - 1] - times[0]) / times.length : 0);
  const sampled = (key) => all.t.map((t) => { const i = lastAt(times, t + all.step / 2); return i >= 0 && t - times[i] < far ? Math.round((points[i].c[m.name] || {})[key] || 0) : null; });
  const my = all.t.map((t) => { const i = lastAt(own.t, t + all.step / 2); return i < 0 ? 0 : mine[i] || 0; });
  // The courses that stand side by side are drawn to one scale.
  const highest = (list) => m.mig ? 0 : Math.max(0, ...list), beside = [...d.halls.keys()], waits = sampled(m.mig ? 'qj' : 'qg'), deep = Math.max(...waits, highest(points.flatMap((p) => beside.map((n) => p.c[n] ? p.c[n].qg : 0))));
  return {
    t0: all.from, t1: all.to, t: all.t, marks: wavesOf(((d.waves.data || {}).waves || []).filter((w) => w.cluster === m.name && w.t >= all.from), true),
    max: highest([all, own].flatMap((a) => a.groups.filter((g) => d.halls.has(g.id)).flatMap((g) => g.values))),
    below: { name: '在排队', values: waits, max: deep, share: 0.5, axis: (v) => `排队 ${num(v)}` },
    areas: [Object.assign({ values: my }, KEYS[0]), Object.assign({ values: m.mig ? sampled('rj') : my.map((v, i) => Math.max(0, (total[i] || 0) - v)) }, KEYS[1])],
  };
}

/* ------------------------------------------------------ what tells them apart */

/** The computing clusters under each other, on one scale: how long requests of each size wait and how many of the cards are left to run,
 *  over the last three days, and beside it what came and went in the last three hours. */
function compared(list, d) {
  const rows = list.filter((m) => !m.debug).map((m) => traitsOf(m, d)).filter(Boolean);
  if (!rows.length) return null;
  const most = Math.max(1, ...rows.flatMap((r) => r.l ? [r.l.starts, r.l.reclaimed] : [])), head = (name, n) => h('th', { key: name, scope: 'colgroup', colspan: n }, name);
  return panel({ key: 'traits', id: 'traits', class: 'cl-traits', name: '集群对照', label: '集群对照', table: () => traitTable(rows) }, h('table', { class: 'cl-table' }, columns(['name', ...SIZES.map(() => 'wait'), 'kept', 'flow', 'flow']),
    h('thead', null, h('tr', null, h('th', { rowspan: 2, scope: 'col' }, lately(72)), head('等多久开跑', SIZES.length), head('开跑 4 小时后', 1), head('近 3 小时', 2)),
      h('tr', null, [...SIZES.map((n) => `${n} 张`), '没被收回', '开跑', h('span', { tabindex: '0', ...told(() => ({ title: '被收回', note: TAKEN })) }, '被收回')].map((x, i) => h('th', { key: i, scope: 'col' }, x)))),
    h('tbody', null, rows.map((r) => h('tr', { key: r.m.name }, h('th', { scope: 'row' }, opener(r.m, d)), r.waits.map((v, i) => waitCell(SIZES[i], `${r.name}，要 ${SIZES[i]} 张卡的请求`, v, d, SIZES[i] === 1 && r.c ? r.c.standard : null)), keptCell(r, d), flowCell(r, 'starts', most, d), flowCell(r, 'reclaimed', most, d))))));
}

/** The head of a row, in both tables: it brings its cluster forward. */
const opener = (m, d) => { const name = clusterShort(m.name); return d.alone ? name : h('button', { type: 'button', title: `${m.name}，${d.asked && route.args.cluster === m.name ? '看全部集群' : '只看这个集群'}`, onclick: () => setArgs({ cluster: d.asked && route.args.cluster === m.name ? null : m.name }) }, name, icon('full')); };

/** How long the requests for so many cards wait, those for a slice of one under 0: {n, p50, p80} in minutes or null. Those that still wait
 *  count as well; where the answer knows nothing of the larger ones it goes by the runs that have started. */
function waitFor(m, gpus, d) {
  const c = spotOf(m, d), row = c && c.waits ? c.waits.find((x) => x.gpus === gpus) : null, late = (d.waits !== d.spot && d.waits.data && d.waits.data.clusters[m.name]) || {}, kind = late.SPOT && late.SPOT.n ? late.SPOT : late.ALL || {};
  const v = row || (c && c.wait && gpus === (m.mig ? 0 : 1) && c.wait.n ? c.wait : (kind.by_gpus || {})[gpus]);
  return v && v.n ? { n: v.n, p50: isNum(v.p50) ? v.p50 : null, p80: isNum(v.p80) ? v.p80 : null } : null;
}

/** Null for a cluster of which nothing is known. While the answers are on their way it has its line, so that nothing moves. */
function traitsOf(m, d) {
  const c = spotOf(m, d), waits = SIZES.map((n) => waitFor(m, n, d)), l = c && c.last_3h;
  const seen = c && c.survival && c.survival.n ? c.survival : null, kept = seen && seen.n >= ENOUGH && isNum(seen.s240) ? seen : null;
  return waits.some(Boolean) || seen || (l && (l.starts || l.reclaimed)) || !nothing(d.waits) || !nothing(d.spot) ? { m, c, name: clusterShort(m.name), waits, l, kept, few: !!seen && !kept } : null;
}

/** What stands in the place of a figure that an answer does not hold; nothing as long as it may still come. */
const nothing = (a) => a.data ? '没有记录' : a.error ? '没有取到' : '';

const long = (x) => ({ width: (Math.min(1, x) * 100).toFixed(1) + '%' });
/** A figure of a cluster, and under it the same as a length. */
const columns = (kinds) => h('colgroup', null, kinds.map((k, i) => h('col', { key: i, class: 'is-' + k })));
const trait = (key, text, tip, ...marks) => h('td', Object.assign({ key }, told(tip)), h('b', null, text), h('div', { class: 'cl-bar' }, marks));
const blank = (key, text, tip) => h('td', Object.assign({ key, class: 'is-nil' }, tip && told(tip)), text);

/** Of a handful of requests nothing can be said, and a few more are only a hint. `standard`: what those for the standard card wait. */
const FEW = 5;
function waitCell(key, title, v, d, standard) {
  if (!v) return blank(key, nothing(d.waits));
  const within = (name, x) => isNum(x) && { name, value: spanMin(x) + '以内' }, count = `${lately(72)}${v.n < ENOUGH ? '只有 ' : ' '}${num(v.n)} 个请求`;
  const tip = () => ({ title, rows: [within('一半等', v.p50), within('八成等', v.p80), isNum(v.max) && v.n >= FEW && { name: '最久的等了', value: spanMin(v.max) }, standard && standard.n >= FEW && within('标准卡，一半等', standard.p50)].filter(Boolean), note: isNum(v.p50) ? null : '大半还没开跑', foot: count + (v.n < FEW ? '，说不准' : v.n < ENOUGH ? '，先当参考' : '') });
  return !isNum(v.p50) || v.n < FEW ? blank(key, '说不准', tip) : trait(key, spanMin(v.p50), tip,
    isNum(v.p80) ? h('u', { style: long(v.p80 / d.longest) }) : null, h('i', { class: 'is-wait', style: long(v.p50 / d.longest) }));
}

function flowCell({ name, l }, key, top, d) {
  const n = l ? l[key] : null, out = key === 'reclaimed';
  if (!n) return blank(key, !l ? nothing(d.spot) : '没有');
  return trait(key, `${num(n)} 张`, () => ({ title: `${name}，近 3 小时${out ? '被收回' : '开跑'} ${num(n)} 张`, rows: !out && l.short ? [{ name: '不到 5 分钟就停了', value: num(l.short) + ' 张' }] : [] }), h('i', { class: out ? 'is-lost' : '', style: long(n / top) }));
}

function keptCell({ m, c, kept, few }, d) {
  return !kept ? blank('kept', few ? '说不准' : nothing(d.spot)) : trait('kept', share(kept.s240), () => survivors(m, d, c), h('i', { style: long(kept.s240) }), h('s'));
}

const traitTable = (rows) => ({ head: ['集群', ...SIZES.flatMap((n) => [{ text: `${n} 张卡一半等（分钟）`, num: true }, { text: `${n} 张卡八成等（分钟）`, num: true }]), { text: '4 小时后没被收回 %', num: true, digits: 1 }, { text: '近 3 小时开跑', num: true }, { text: '近 3 小时被收回', num: true }],
  rows: rows.map((r) => [r.m.name, ...r.waits.flatMap((v) => [v && v.p50, v && v.p80]), r.kept && r.kept.s240 * 100, r.l && r.l.starts, r.l && r.l.reclaimed]) });

/* ------------------------------------------------------------ small clusters */

const MARKS = 8;                                // more cards than this are one length, not a mark each

/** The clusters that are not in front, a line each: how long one waits there, who is on it and who stands in line. */
function others(small, d) {
  const most = Math.max(...small.flatMap((m) => [m.running, m.box.n])), heads = [['等多久开跑', lately(72)], ['在排队', '现在'], ['在用', '跑任务', '开容器']];
  return h('section', { key: 'small', class: classes('panel cl-small', small.length === 1 && 'is-one'), 'aria-label': '其他集群' }, h('table', { class: 'cl-table' }, columns(['name', 'wait', 'queue', 'held', 'held']),
    h('thead', null, h('tr', null, h('td', { rowspan: 2 }), heads.map(([name, ...parts]) => h('th', { key: name, scope: 'colgroup', colspan: parts.length }, name))),
      h('tr', null, heads.flatMap(([, ...parts]) => parts).map((x) => h('th', { key: x, scope: 'col' }, x)))),
    h('tbody', null, small.map((m) => little(m, d, most)))));
}

function little(m, d, most) {
  const c = spotOf(m, d), wait = waitFor(m, m.mig ? 0 : 1, d), name = clusterShort(m.name), u = ' ' + unit(m), f = !m.unseen && m.first && m.things.get(m.first), box = state.snap.sources.cci || {};
  const said = (what, n, ...rows) => told(() => ({ title: `${name} ${what} ${num(n)}${u}`, rows: rows.filter(Boolean).map(([key, value]) => ({ name: key, value })) }));
  const cell = (key, n, tip, under) => h('td', Object.assign({ key, class: n ? null : 'is-nil' }, n ? tip : null), n ? [h('b', null, num(n) + u), under] : '没有');
  const held = (key, what, n, groups) => {
    const my = sum(groups, (g) => g.side === MINE ? g.n : 0);
    return n > MARKS ? cell(key, n, said(what, n, ['我的', num(my) + u], ['别人的', num(n - my) + u]), h('div', { class: 'cl-bar' }, h('i', { style: long(n / most) }), h('i', { class: 'is-mine', style: long(my / most) })))
      : cell(key, n, null, h('ul', { class: classes('cl-who', groups.length <= 2 && 'is-few') }, groups.map((g) => holder(m, g))));
  };
  return h('tr', { key: m.name }, h('th', { scope: 'row' }, opener(m, d), c && c.mood ? mood(c) : null),
    waitCell('wait', `${name}，要${m.mig ? '一份' : '一张卡'}的请求`, wait, d),
    cell('queue', m.queued, said('在排队', m.queued, ['我的', num(m.asked) + u], f && ['我最靠前的', `第 ${num(f.place)} 位`], m.oldest && ['最久的等了', spanMin(m.oldest)])),
    held('jobs', '在用', m.running, [...m.mine, ...m.others]), fetched('cci') ? held('boxes', '容器占着', m.box.n, boxesOf(m)) : blank('boxes', box.error ? '没有取到' : '', box.error && (() => ({ title: '容器', note: box.error }))));
}

/** The containers by the people they belong to. */
const boxesOf = (m) => [...new Set(m.box.cells.map((x) => x.who))].map((id) => { const cells = m.box.cells.filter((x) => x.who === id), g = m.things.get(cells[0].key).of; return Object.assign({}, g, { n: cells.length, cells, boxed: true }); });

/** A holder with a mark per card. */
function holder(m, g) {
  const tip = told(() => g.boxed ? { title: g.name, rows: [{ name: '在容器里', value: `${num(g.n)} ${unit(m)}` }] } : holderTip(m, g)), paint = ramp(...cards().ramp);
  const bit = (x) => h('i', { key: x.key, class: classes('tile', x.state === 'other' ? 'is-other' : x.v === null && 'is-none', ['idle', 'stall', 'new'].includes(x.state) && 'is-off'), style: { '--b': x.v === null ? null : paint(x.v) } });
  return h('li', { key: g.id, class: classes(st.who && !st.who.includes(g.id) && 'is-back') },
    h('button', { type: 'button', 'aria-label': `${g.name}，${num(g.n)} ${unit(m)}`, ...tip, onclick: () => g.boxed ? toBoxes(g) : enter(m, g), onpointerenter: () => light([g.id]),
      onpointerleave: (e) => { light(null); tip.onpointerleave(e); } }, h('span', { class: 'cl-bits' }, g.cells.map(bit)), h('span', { class: 'cl-whose' }, g.name)));
}
