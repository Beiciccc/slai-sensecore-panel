/* 回放: how the platform looked at any moment of the last days, and what came before and after it. */

import { classes, el, h, island } from '../core/dom.js';
import { after, invalidate, local } from '../core/app.js';
import { afterwards } from '../core/cards.js';
import { renew, state, use } from '../core/data.js';
import { ago, beijing, clamp, clock, isNum, join, monthDay, now, num, signed, spanMin, spanSec, stamp, sum, weekday } from '../core/format.js';
import { bind, keyText, undoes } from '../core/keys.js';
import { bySlot, clusterShort, isDebug, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { range, setRange } from '../core/range.js';
import { route, setArgs } from '../core/router.js';
import { endOf, isMine, present, rowsOf, tailsOf, titleOf, upToDate } from '../core/runs.js';
import { unit } from '../core/size.js';
import { partial } from '../core/status.js';
import { named, wavesOf, waveTip } from '../core/waves.js';
import { canvas, hideTip, lastAt, pointer, showTip, timeTicks, told as tipped, tone } from '../charts/core.js';
import { outcomeOf } from '../charts/lanes.js';
import { levels } from '../charts/levels.js';
import { AFTER, nameIn, near, paint, player, Scrubber, sign, SPEEDS, Stage, stateAt } from '../charts/stage.js';
import { outline, tile } from '../charts/tile.js';
import { empty, longName, pending, swatch, TAKEN, waiting, WHERE } from '../parts/bits.js';
import { tipFigures, tipHead } from '../parts/cards.js';
import { button, seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { sockets } from '../parts/sockets.js';

const HOUR = 3600, WAITS = 1, RUNS = 2, RANGES = [[24, '24 小时'], [72, '3 天'], [168, '7 天']], SPANS = RANGES.map((r) => r[0]);
const WENT = { done: '跑完', taken: '被收回', failed: '失败', stopped: '停掉' };
// focus: the project that is pointed at, lit: the run a row speaks of, step: the event one has gone to last, shut: the wave whose list was closed
const st = local('replay', { focus: null, lit: null, step: null, shut: null });
const time = player();
let shown = null, said, missed = null;       // the model on the stage; the moment the address was last read or written with; one it asked for that is not known any more

/** How far back the page looks: as chosen, or as far as the moments in the address need it. The one the page wrote there itself asks for nothing, and a
 *  mark that is some minutes older than the range is not worth a longer one. */
function hoursNow() {
  const { at, mark } = route.args, back = (t) => (now() - Number(t)) / HOUR || 0, chosen = range('replay_hours', 24, SPANS), far = Math.max(at && at !== said ? back(at) : 0, mark ? back(mark) - 0.2 : 0);
  return far > chosen ? SPANS.find((x) => x >= far) || SPANS[SPANS.length - 1] : chosen;
}
export function tools() {
  return seg({ label: '能回看多久', value: hoursNow(), options: RANGES, onChange: choose });
}
function choose(hours) {
  const from = time.to - hours * HOUR, args = {};
  setRange('replay_hours', hours);
  // What lies before the new range would bring the longer one back.
  if (time.t < from) args.at = null;
  if (Number(route.args.mark) < from) args.mark = null;
  if (Object.keys(args).length) setArgs(args, true);
}
/** The moment on the screen, for the title bar; null when that is the present. */
export const past = () => shown && !time.live ? time.t : null;

/* --------------------------------------------------------------- the places */

const APART = 90;                           // seconds a place stays empty between two runs
const FEW = 30;                             // so many cards at once, over all fields, stand in one basin per field
const books = new Map();                    // by the range of the answer: the places that have been given

/**
 * Give every run of a list the lowest places that are free from its start to its end, next to each other when it has several cards. One that still shows
 * the sign of a loss comes last, so that a wave can be counted for as long as there is room elsewhere; where that would take more places, it does
 * not matter. A place once given is kept, so the next answer, which begins a minute later and knows a few runs more, moves nothing. Returns how
 * many places there are.
 */
function seat(book, id, list) {
  const given = book.get(id) || { of: new Map(), size: 0 }, keys = new Set(list.map((r) => r.key));
  // What the record no longer holds gives its place back, and a stage that was once much fuller becomes smaller again.
  for (const k of [...given.of.keys()]) if (!keys.has(k)) given.of.delete(k);
  const fresh = list.filter((r) => !given.of.has(r.key)).sort((a, b) => a.from - b.from), end = (r) => r.until ?? Infinity;
  /* `spare`: so many places there are anyway. */
  const fill = (spare) => {
    const rows = [], at = new Map(), all = (i, f) => (rows[i] || []).every(f);
    const put = (r, i) => { at.set(r, i); for (let k = i; k < i + r.gpus; k++) (rows[k] || (rows[k] = [])).push(r); };
    const lowest = (r, fits) => { let i = 0; for (let k = 0; k < r.gpus; k++) if (!fits(i + k)) { i += k + 1; k = -1; } return i; };
    for (const r of list) if (given.of.has(r.key)) put(r, given.of.get(r.key));
    for (const r of fresh) {
      const free = (i) => all(i, (x) => end(x) + APART <= r.from || end(r) + APART <= x.from), clean = (i) => free(i) && all(i, (x) => x.end !== 'taken' || end(x) > r.from || r.from - x.until >= AFTER), i = spare ? lowest(r, clean) : 0;
      put(r, spare && i + r.gpus <= spare ? i : lowest(r, free));
    }
    return { at, size: rows.length };
  };
  const plain = fill(0), most = plain.size < given.size * 0.8 ? plain.size : Math.max(given.size, plain.size), apart = fill(most), { at } = apart.size > most ? plain : apart;
  for (const [r, i] of at) { given.of.set(r.key, i); r.seats = Array.from({ length: r.gpus }, (_, k) => i + k); }
  book.set(id, given);
  return given.size = most;
}

const holds = [(r) => r.from, (r) => r.until], asks = [(r) => r.asked, (r) => r.left];
/** How many cards a list of runs held, or asked for, change by change: [{t, was, is, taken}]. */
function steps(list, [begin, end]) {
  const on = list.filter((r) => begin(r) !== null), all = [...on.map((r) => [begin(r), r.gpus, false]), ...on.filter((r) => end(r) !== null).map((r) => [end(r), -r.gpus, r.end === 'taken'])].sort((a, b) => a[0] - b[0]);
  let n = 0;
  return all.map(([t, d, taken]) => { const was = n; n += d; return { t, was, is: n, taken }; });
}
const most = (list, from) => Math.max(0, ...list.filter((e, i) => i === list.length - 1 || list[i + 1].t >= from).map((e) => e.is));

/**
 * The fields of the stage, and a place for every run of mine: by project, or by field alone where there are few cards. The others
 * need no places; they are only counted.
 */
function places(own, rest, ids, names, from, id) {
  const book = books.get(id) || new Map(), few = sum(names, (n) => most(steps(own.filter((r) => r.cluster === n), holds), from)) <= FEW;
  books.set(id, book);
  return names.map((name, i) => {
    const mine = own.filter((r) => r.cluster === name), others = rest.filter((r) => r.cluster === name), flow = steps(others, holds);
    for (const r of mine) { r.field = i; r.tray = few ? 'mine' : r.group; }
    for (const r of others) r.field = i;
    const line = [...mine, ...others].filter((r) => r.left === null || r.left > r.asked).sort((x, y) => x.asked - y.asked);
    const trays = (few ? ['mine'] : ids.map((p) => p.id)).map((tray) => ({ id: tray, seats: seat(book, name + '/' + tray, mine.filter((r) => r.from !== null && r.tray === tray)) }));
    return { id: name, name: clusterShort(name), small: isDebug(name), trays: trays.filter((g) => g.seats), others: most(flow, from), waits: most(steps(line, asks), from), rest: flow, line };
  });
}

/* ----------------------------------------------------------------- the runs */

const made = new WeakMap();
const OTHERS = { id: 'others', name: '别人', color: 'var(--strip)', token: '--strip' };

/** The answer as what the stage, the figures and the hour need; worked out once per answer. `last`: up to when the history knew the ends. */
function model(a, last, id) {
  if (made.has(a)) return made.get(a);
  const rows = rowsOf(a), to = a.to, from = Math.min(to, Math.max(a.from, state.snap.sources.jobs_recent.coverage_from || 0, a.truncated ? Math.min(...rows.map((r) => r.created)) : 0));
  const runs = rows.map((r) => runOf(r, to, last)).filter((r) => r.gpus > 0 && (r.until === null || r.until >= from));
  const ids = [...new Set(runs.filter((r) => r.mine).map((r) => r.group))].map(project).sort(bySlot), place = new Map(ids.map((p, i) => [p.id, i]));
  const own = runs.filter((r) => r.mine).sort((x, y) => place.get(x.group) - place.get(y.group) || x.asked - y.asked), rest = runs.filter((r) => !r.mine);
  const names = [...new Set(runs.map((r) => r.cluster))].sort((x, y) => isDebug(x) - isDebug(y) || (x < y ? -1 : 1));
  const count = (list, [begin, end], part, parts) => levels(list.filter((r) => begin(r) !== null).map((r) => ({ from: begin(r), until: end(r), gpus: r.gpus, part: part(r) })), parts);
  const fields = places(own, rest, ids, names, from, id), group = (r) => r.group, cluster = (r) => r.cluster, parts = ids.map((p) => p.id);
  const here = { mine: count(own, holds, cluster, names), others: count(rest, holds, cluster, names), waits: count(own, asks, cluster, names), theirs: count(rest, asks, cluster, names) };
  fields.forEach((f, i) => { f.count = (t) => ({ mine: here.mine.at(t)[i], others: here.others.at(t)[i], waits: here.waits.at(t)[i], theirs: here.theirs.at(t)[i] }); });
  const m = { id, from, to, cut: a.truncated, known: a.known, runs, own, rest, ids, fields, others: rest.length > 0, mine: own.map((r) => r.of),
    load: count(own, holds, group, parts), queue: count(own, asks, group, parts), theirs: here.others, theirQueue: here.theirs };
  // The runs of a project are told apart by the ends of their names.
  for (const { id: p } of ids) { const list = own.filter((r) => r.group === p); tailsOf(list.map((r) => r.name)).forEach((x, i) => Object.assign(list[i], x)); }
  // The story is told of my cards. Who has none sees what the others did.
  const told = own.length ? own : rest;
  Object.assign(m, { sides: own.length ? ids : [OTHERS], course: own.length ? m.load : count(rest, holds, group, [OTHERS.id]), moves: moves(told, from, to) });
  m.waves = waves(a.waves, told, runs, names);
  m.every = wavesOf(a.waves, true).filter((w) => names.includes(w.cluster) && (w.t_end ?? w.t) >= from).length;
  m.taken = own.some((r) => r.end === 'taken' && r.until !== null);
  m.slow = m.waves.map((w) => ({ from: w.t - 20, to: w.t_end + 160 }));
  m.events = events(m);
  // Where little happens one is told of more hours than one, and what the runs were called.
  const rate = m.moves.length / ((to - from) / HOUR);
  Object.assign(m, { after: rate > 3 ? 1 : rate > 1 ? 3 : 12, sparse: rate < 12 });
  m.most = Math.max(1, ...m.load.rows.map((r) => Math.max(...r)));
  m.all = m.load.most + m.theirs.most;
  made.set(a, m);
  return m;
}
function runOf(r, to, last) {
  const mine = isMine(r), p = mine ? project(r.project) : null, end = outcomeOf(r);
  // What ends with the history is still there in its last picture.
  const until = isNum(r.ended) && r.ended < last - 1 ? r.ended : null, left = r.started ?? until;
  return { key: r.key, of: r, name: titleOf(r), mine, who: r.user, group: mine ? p.id : 'others', color: mine ? p.token : OTHERS.token, cluster: r.cluster, gpus: r.gpus, seats: [], asked: Math.min(r.created, left ?? to), left, from: r.started ?? null, until, end, went: WENT[end] };
}

/**
 * The waves that took cards of the ones the story is told of, with the runs they ended. How many is counted on the runs, so that
 * what is announced is what falls. `from` is when the first of them was gone.
 */
function waves(list, told, runs, names) {
  const gone = runs.filter((r) => r.end === 'taken' && r.until !== null).sort((x, y) => x.until - y.until), ours = new Set(told);
  return wavesOf(list, !told.some((r) => r.mine)).filter((w) => names.includes(w.cluster)).map((w) => {
    const fell = gone.filter((r) => r.cluster === w.cluster && r.until >= w.t - 90 && r.until <= w.t_end + 90), hit = fell.filter((r) => ours.has(r)), at = hit.flatMap((r) => Array(r.gpus).fill(r.until)), projects = {};
    for (const r of hit) if (r.mine) projects[r.group] = (projects[r.group] || 0) + r.gpus;
    return named(Object.assign(w, { field: names.indexOf(w.cluster), from: at[0], n: at.length, gpus: Math.max(w.gpus, sum(fell, (r) => r.gpus)), mine: sum(Object.values(projects)), projects, hit, lost: (t) => lastAt(at, t) + 1 }));
  }).filter((w) => w.n);
}

/** Every start and end, in the order of time. */
function moves(runs, from, to) {
  const list = runs.filter((r) => r.from !== null), inside = (e) => e.t >= from && e.t <= to;
  return [...list.map((r) => ({ t: r.from, kind: 'start', r })), ...list.filter((r) => r.until !== null).map((r) => ({ t: r.until, kind: r.end, r }))].filter(inside).sort((x, y) => x.t - y.t);
}
/** The same for stepping: a wave is one event, however many cards it took. */
function events(m) {
  const hit = new Set(m.waves.flatMap((w) => w.hit));
  return [...m.moves.filter((e) => e.kind !== 'taken' || !hit.has(e.r)), ...m.waves.map((w) => ({ t: w.t, kind: 'wave', w }))].sort((x, y) => x.t - y.t);
}

/* ----------------------------------------------------------- moving through it */

/** Take the range of a new answer and the moment the address asks for. The beginning of a wave means the wave: the time runs through it and ends behind
 *  it. Without a moment the page opens an hour ago, so that there is something to play. */
function arrive(m) {
  const { at, play } = route.args, asked = at ? Number(at) : NaN, first = !shown;
  if (shown !== m) { shown = m; time.slow = m.slow; time.range(m.from, m.to, isNum(asked) ? asked : m.to - HOUR); }
  if (at !== said) {
    const w = isNum(asked) && !route.args.mark ? m.waves.find((x) => Math.abs(x.t - asked) < 2) : null;
    said = at;
    missed = isNum(asked) && asked < m.from - 60 ? asked : null;
    if (w) after(() => toWave(w)); else if (!first && isNum(asked)) time.jump(asked);
  }
  if (play) after(() => { setArgs({ play: null }, true); time.play(); });
}

const toggle = () => { if (time.playing) time.pause(); else time.play(); };
const toNow = () => time.jump(time.to);
/* To compare is a step of its own: Back leads out of it, as Escape does. */
const mark = () => setArgs({ mark: route.args.mark ? null : Math.round(time.t) });

/** To an event: the time runs into it, so that it is seen happening; when it is far, only the last of the way. Its run keeps a ring, on the stage and on
 *  the track. */
/* Where the time stands after a step to an event: a little behind it, but before the next later one. */
function stopOf(e) {
  if (e.w) return e.w.t_end + 150;
  const next = shown.events[lastAt(shown.events, e.t, (x) => x.t) + 1];
  return Math.min(e.t + 30, next ? Math.max(e.t, next.t - 1) : Infinity);
}
function toEvent(e) {
  if (e.w) { toWave(e.w); return; }
  const to = stopOf(e);
  st.set({ step: { key: e.r.key, kind: e.kind, at: to } });
  if (Math.abs(to - time.t) > 900) time.jump(e.t - 40);
  time.run(to, 0.25);
}
/** A wave is seen from a minute before it until its last card has fallen. */
function toWave(w) {
  st.set({ step: null, shut: null });
  if (time.t < w.t - 900 || time.t > w.t - 30) time.jump(w.t - 60);
  time.run(w.t_end + 150, 2.6);
}
/* What comes next and what was before, seen from where the time is going. */
const nextEvent = () => shown.events[lastAt(shown.events, time.aim(), (e) => e.t) + 1];
function lastEvent() {
  let i = lastAt(shown.events, time.aim(), (e) => e.t);
  while (i >= 0 && stopOf(shown.events[i]) > time.aim() - 0.6) i--;
  return shown.events[i];
}
const nextWave = () => shown.waves.find((w) => w.t > time.aim());
const lastWave = () => shown.waves.filter((w) => w.t_end + 150 < time.aim() - 5).pop();
const step = (find, go) => () => { const x = find(); if (x) go(x); };
const forth = step(nextEvent, toEvent), back = step(lastEvent, toEvent), waveForth = step(nextWave, toWave), waveBack = step(lastWave, toWave);

const key = (keys, f, text) => bind(keys, f, { group: '回放', text, when: () => route.page === 'replay' && !!shown });
/* The space bar belongs to a control only when that was reached with the keyboard. */
key(' ', (e) => { if (e.target instanceof Element && e.target.matches('main button:focus-visible, main a:focus-visible, header :focus-visible')) return false; toggle(); return true; }, '播放或停下');
key('ArrowRight', forth, '下一件事');
key('ArrowLeft', back, '上一件事');
key('shift+ArrowRight', waveForth, '下一次回收潮');
key('shift+ArrowLeft', waveBack, '上一次回收潮');
key('m', mark, '和这一刻对比');
key('n', toNow, '回到现在');

/* The stage draws every frame by itself; the figures beside it follow ten times a second, and the address when the time stands. */
let drawnAt = 0, rests = 0;
time.on(() => {
  const t = performance.now(), still = time.still();
  if (route.page !== 'replay' || (!still && t - drawnAt < 100)) return;
  drawnAt = t;
  clearTimeout(rests);
  if (still && !time.playing) {
    if (time.t > time.from + 300) missed = null;
    // Where nothing moves by itself every step of a drag is a rest, and a browser takes only so many addresses.
    rests = setTimeout(() => { if (route.page !== 'replay' || time.playing || !time.still()) return; said = time.live ? undefined : String(Math.round(time.t)); setArgs({ at: said ?? null }, true); }, 200);
  }
  invalidate();
});
document.addEventListener('visibilitychange', () => { if (document.hidden && time.playing) time.pause(); });

/* ------------------------------------------------------------------ the page */

const alone = (content) => h('section', { class: 'panel is-lead r-alone' }, content);
/* While the answer is on its way the plates lie in their places. */
const blank = () => [h('section', { key: 'stage', class: 'panel is-lead r-stage' }, waiting()), ['projects', 'story', 'transport'].map((name) => h('section', { key: name, class: 'panel r-' + name }))];

export function view() {
  const hours = hoursNow(), a = use('/api/runs', { hours, scope: 'all' }, { every: hours > 24 ? 300 : 60, follow: hours <= 24, slot: 'replay' }), s = state.snap;
  // A range that was needed for a moment stays while one looks around there.
  if (hours !== range('replay_hours', 24, SPANS)) after(() => setArgs({ hours }, true));
  const data = a.data ? upToDate(a.data, s) : a.error && s.recent.length ? present(s, hours, true) : null;
  if (!data) return a.error ? alone(pending(a, 0, () => renew('/api/runs'))) : blank();
  // The ends that came with the snapshot are known as well.
  const m = model(data, data.to, a.data ? hours : 'now');
  if (m.to - m.from < 300) return alone(empty('才开始记录', { icon: 'replay', note: '记满 5 分钟就能回放' }));
  if (!m.runs.length) return alone(sockets(`近 ${RANGES.find((r) => r[0] === hours)[1]}没有任务`, { note: '交了任务以后，这里能回看每张卡的来去' }));
  if (!a.old) arrive(m);
  time.speed = pref('replay_speed', 300, SPEEDS);
  const t = time.t, against = route.args.mark ? compare(m, clamp(Number(route.args.mark) || 0, m.from, m.to), t) : null, hit = m.waves.filter((w) => t >= w.from && t < w.t_end + AFTER).pop() || null, list = !against && hit && m.own.length && st.shut !== hit.key;
  if (route.args.project) undoes(() => setArgs({ project: null }, true));
  if (against) undoes(() => setArgs({ mark: null }, true));
  if (list) undoes(() => st.set({ shut: hit.key }));
  return [scene(m, t, against, hit, a.old), m.own.length ? projects(m, t, against) : members(m, t), against ? difference(m, against) : list ? losses(m, t, hit) : story(m, t), transport(m, against)];
}
/* The project one looks at: the one that is pointed at, or the one that was chosen. */
const focus = () => st.focus || route.args.project || null;
/* The event that was gone to, as long as the time stands there. */
const stepped = (t) => st.step && Math.abs(st.step.at - t) < 60 ? st.step : null;
/* The runs with a ring: the one whose details are open, the one a row speaks of, and the one of that event. */
const ringed = (t) => [route.args.job, st.lit, stepped(t)?.key].filter(Boolean);

function scene(m, t, against, hit, old) {
  const why = missed !== null ? `${m.to - m.from > 167 * HOUR ? '回放只到 7 天前' : `本机的记录从 ${stamp(m.from)} 开始`}，${stamp(missed)} 看不到了`
    : m.known !== undefined ? `历史读不出来，这里是现在的任务和最近结束的 ${num(m.known)} 个` : m.cut ? '只取到最新的 20,000 次' : partial(hoursNow());
  const day = [monthDay(t), h('span', { class: 'r-day' }, ' ' + weekday(t))], small = h('small', null, against ? other(against, t) : time.live ? '现在' : [icon('replay'), h('span', null, ago(t, m.to))]);
  return panel({ id: 'stage', name: '回放', label: '这一刻的每张卡', class: classes('is-lead r-stage', old && 'is-old'),
    start: h('div', { class: classes('lead', against && 'is-against') }, h(Clock, { time }),
      // Read in the order of time: 12-21 到 12-22 10:10, and 从 12-21 15:39 起 12-22.
      h('div', { class: 'lead-cap', title: beijing(t) || null }, against && t < against.b ? [day, small] : [small, day]), against ? changed(m, against) : figures(m, t, hit)),
    table: () => cardTable(m, t),
  }, why ? h('p', { class: 'r-why' }, icon('info'), why) : null, h(Stage, { label: spoken(m, t), time, range: m.id, fields: m.fields, runs: m.own, waves: m.waves, mark: against && against.mark, focus: focus(), lit: ringed(t), tip: stageTip(m, against), onPick: (r) => openRun(r.of) }));
}
/* The other moment of a comparison: the clock shows the one that is looked at, and what is counted goes from the earlier to the later one. */
const other = ({ a, b }, t) => t < b ? `到 ${near(b, t)}` : `从 ${near(a, t)} 起`;
const spoken = (m, t) => stamp(t) + m.fields.map((f) => { const c = f.count(t); return `，${f.name} 我在用 ${num(c.mine)} 张，别人 ${num(c.others)} 张，在排队 ${num(c.waits + c.theirs)} 张`; }).join('');

/* A figure has room for the largest one of the range, so that nothing beside it moves while the time runs. */
const fact = (id, n, text, top, more, tip) => h('div', { key: id, class: classes('fact', more), ...tip }, h('b', { class: n ? 'num' : 'num is-nil', style: { 'min-width': num(top ?? n).length + 'ch' } }, num(n)), h('span', null, text));
/* What waits, as it stands in the lane. */
const queued = () => h('i', { class: 'r-lane' }, [0, 1, 2].map((i) => h('i', { key: i })));
/* What a figure counts, for its tooltip. */
const counts = (title, note) => tipped(() => ({ title, note }));

/** The moment in figures, and beside them the wave one asks about. */
function figures(m, t, hit) {
  const mine = m.load.total(t), others = m.theirs.total(t);
  return [...(m.own.length ? [fact('mine', mine, '我在用', m.load.most), fact('waits', m.queue.total(t), [queued(), '我在排队'], m.queue.most), m.others ? fact('all', mine + others, '所有人在用', m.all, 'is-third') : null]
    : [fact('all', others, '所有人在用', m.all), fact('waits', m.theirQueue.total(t), [queued(), '在排队'], m.theirQueue.most)]), wave(m, t, hit)];
}
/** While a wave is on what it has taken so far, for an hour after it what it took; else when the next one was, or the last. */
function wave(m, t, hit) {
  const w = hit || m.waves.find((x) => x.from > t) || m.waves[m.waves.length - 1], on = !!hit && t <= hit.t_end;
  if (!w) return null;
  // Others lose their cards before I lose mine. What comes next has not begun yet, also when the first of theirs are gone.
  const begins = w.t > t ? w.t : w.from > t ? w.from : w.t;
  const at = clusterShort(w.cluster), own = m.own.length ? '我的 ' : '', press = hit ? () => st.set({ shut: st.shut === w.key ? null : w.key }) : () => toWave(w), extra = (text) => h('i', { class: 'is-extra' }, text);
  // A press changes what the button is for, so that its tooltip goes, also when it was the keyboard's.
  return h('button', { key: 'wave', type: 'button', class: 'fact r-wave', 'aria-pressed': hit && m.own.length ? String(st.shut !== w.key) : null, onclick: () => { hideTip(); press(); }, ...tipped(() => waveTip(w, hit ? '' : '点一下，从这里放')) },
    h('b', { class: 'num tab' }, icon(on ? 'wave' : 'flag'), hit ? signed(-w.lost(t)) : [monthDay(begins) === monthDay(t) ? null : h('i', { class: 'r-date' }, monthDay(begins)), clock(begins)]),
    h('span', null, h('span', null, hit ? on ? [`${at} 正在回收`, extra(`，一共 ${num(w.n)} 张`)] : `${near(w.t, t)} ${at} 收回` : [w.from > t ? '下一次' : '上一次', h('i', { class: 'is-name' }, '回收潮'), h('i', { class: 'is-rest' }, `，${at} 收回`, extra('了'), `${own}${num(w.n)} 张`)])));
}
/** What is different between two moments. The signs are those on the cards; the others' cards, which are only counted, have none. */
function changed(m, { more, less, taken, same }) {
  const mark = (kind) => m.own.length ? h('i', { class: 'r-sign is-' + kind }, kind === 'taken' ? icon('taken') : null) : null, both = m.own.length ? '。有两个符号的位子，走了一个又来了一个，两边都算' : '';
  return [fact('more', more, [mark('more'), '多了'], null, null, counts('多了', '后一刻在跑，前一刻还没有' + both)), fact('less', less, [mark('less'), '少了'], null, null, counts('少了', '前一刻在跑，后一刻已经没有' + both)),
    fact('taken', taken, [mark('taken'), h('span', null, h('i', { class: 'is-among' }, '其中'), '被收回')], null, null, counts('其中被收回', TAKEN)), fact('same', same, [mark('same'), '没变'], null, 'is-third')];
}

/** The moment itself, in the largest figures of the page. */
const Clock = island({
  create(host, { time: c }) {
    host.className = 'big num';
    // While it runs the figures have equal widths and nothing trembles; standing still they close up.
    let still = 0;
    const show = () => { const text = clock(c.t); if (host.textContent !== text) { host.textContent = text; host.classList.add('tab'); } clearTimeout(still); still = setTimeout(() => host.classList.toggle('tab', c.playing), 400); };
    const off = c.on(show);
    show();
    return { update: show, destroy() { off(); clearTimeout(still); if (c.playing) c.pause(); } };
  },
});

function cardTable(m, t) {
  return { head: ['任务', '任务名', '成员', '项目', '集群', { text: '卡', num: true }, '开跑', { text: '已跑（小时）', num: true }, '后来'],
    rows: m.runs.filter((r) => stateAt(r, t) === RUNS).map((r) => [r.name, r.of.name, r.who || state.snap.config.user_name, r.mine ? project(r.group).name : '', r.cluster, r.gpus, stamp(r.from), +((t - r.from) / HOUR).toFixed(2), r.until === null ? '还在跑' : `${stamp(r.until)} ${WENT[r.end]}`]) };
}

/* -------------------------------------------------- the projects at this moment */

/** How many cards each of them has. In a comparison that is a sum to be read from the left: what it had, what came, what went, what it has. */
function projects(m, t, d) {
  const cards = m.load.at(t), waits = m.queue.at(t), tab = (text, tag = 'span', more) => h(tag, { class: classes('tab', more) }, text), diff = (was, [more, less], is) => [tab(num(was), 'span', 'is-was'), tab(more ? signed(more) : ''), tab(less ? signed(-less) : ''), tab(num(is), 'b')];
  const line = (p, was, is, i) => part(p, d ? diff(was, d.by.get(p.id), is) : [i === undefined ? h('span') : bar(is / m.most, p.color), tab(num(is), 'b'), tab((i === undefined ? m.theirQueue.total(t) : waits[i]) || '')]);
  const was = d && m.load.at(d.a), is = d ? m.load.at(d.b) : cards;
  return h('section', { key: 'projects', class: 'panel r-projects', 'aria-label': '各项目' },
    h('div', { class: classes('r-parts', d && 'has-diff') },
      h('p', null, (d ? [clock(d.a), '多了', '少了', clock(d.b)] : ['在用', '在排队']).map((text, i) => h('span', { key: i, class: d && !i && 'is-was' }, text))),
      m.ids.map((p, i) => line(p, d && was[i], is[i], i)),
      m.others ? line(OTHERS, d && m.theirs.total(d.a), m.theirs.total(d ? d.b : t)) : null,
      // In a comparison the head has other figures, so the sums stand here.
      d ? h('div', { key: 'sum', class: 'r-sum' }, h('span', { class: 'r-name' }, '我一共'), diff(m.load.total(d.a), [d.more, d.less], m.load.total(d.b))) : null),
    d ? null : h('p', { class: 'r-tones' }, '刚开跑', [1, 0.66, 0.33, 0].map((k) => h('i', { style: { background: paint(m.ids[0].token, k) } })), '6 小时以上', m.taken ? h('span', null, h('i', { class: 'r-key is-taken' }, icon('taken')), '1 小时内被收回') : null));
}
const bar = (share, color) => h('i', { class: 'r-share' }, share ? h('i', { style: { width: (share * 100).toFixed(1) + '%', '--c': color } }) : null);

/** Pointing at a project lets the others step back, choosing it keeps it so. */
function part({ id, name, color }, figures) {
  const on = () => st.set({ focus: id }), off = () => st.set({ focus: null }), at = focus(), chosen = route.args.project === id;
  return h('button', { key: id, type: 'button', class: classes(at && at !== id && 'is-back'), 'aria-pressed': String(chosen), onclick: () => setArgs({ project: chosen ? null : id }), onpointerenter: on, onpointerleave: off, onfocus: on, onblur: off },
    swatch(color), h('span', { class: 'r-name' }, name), figures);
}

/** Who has the cards, for somebody who had none in the range. */
function members(m, t) {
  const all = held(m, t), top = all.slice(0, 5), left = sum(all.slice(5), (x) => x[1]), most = all.length ? all[0][1] : 1;
  const line = (id, name, n) => h('div', { key: id }, h('span', { class: 'r-name' }, name), bar(n / most, OTHERS.color), h('b', { class: 'tab' }, num(n)));
  return h('section', { key: 'projects', class: 'panel r-projects', 'aria-label': '各成员' }, h('div', { class: 'r-parts is-people' }, h('p', null, h('span', null, '在用')), top.map(([who, n]) => line(who, who, n)), left ? line('', `另外 ${num(all.length - 5)} 人`, left) : null));
}
/** The others at a moment by what they hold: [[who, cards]], the most first. */
function held(m, t, cluster) {
  const by = new Map();
  for (const r of m.rest) if ((!cluster || r.cluster === cluster) && stateAt(r, t) === RUNS) by.set(r.who, (by.get(r.who) || 0) + r.gpus);
  return [...by].sort((a, b) => b[1] - a[1]);
}

/* ------------------------------------------------------------- the hour after */

const KINDS = [['done', '跑完'], ['taken', '被收回'], ['failed', '失败'], ['stopped', '停掉'], ['start', '开跑']];
/* The signs of the track without the colours of the projects. */
const keyFor = (kind) => h('i', { class: 'r-key is-' + kind }, kind === 'taken' || kind === 'failed' ? icon(kind) : null);

/** The hour after the moment; the hour before it at the end of the range, or when nothing comes any more. */
function story(m, t) {
  const span = m.after * HOUR, last = m.moves[m.moves.length - 1], back = m.to - t < 300 || !last || last.t <= t, a = back ? Math.max(m.from, t - span) : t, b = back ? t : Math.min(m.to, t + span);
  const at = (x) => lastAt(m.moves, x, (e) => e.t) + 1, list = m.moves.slice(at(a), at(b)), n = Object.fromEntries(KINDS.map(([kind]) => [kind, sum(list, (e) => e.kind === kind ? e.r.gpus : 0)]));
  const cards = (x) => h('b', { class: classes('num', !m.course.total(x) && 'is-nil') }, num(m.course.total(x)));
  return h('section', { key: 'story', class: 'panel r-story' },
    h('header', { class: 'panel-head' }, h('h3', null, (back ? '之前 ' : '之后 ') + spanMin((b - a) / 60)), h('div', { class: 'panel-end' }, h('span', { class: 'fromto', title: m.own.length ? '我在用的卡' : '在用的卡' }, cards(a), icon('arrow'), cards(b), h('i', null, '张')))),
    h('dl', { class: 'r-outs' }, KINDS.map(([kind, name]) => h('div', { key: kind, ...(kind === 'taken' ? counts(name, TAKEN) : null) }, h('dt', null, keyFor(kind), name), h('dd', { class: n[kind] ? 'num' : 'num is-nil' }, num(n[kind]))))),
    h(Track, { label: `${stamp(a)} 到 ${clock(b)}：` + KINDS.map(([kind, name]) => `${name} ${num(n[kind])} 张`).join('，'), time, moves: m.moves, span, names: m.sparse, past: back, focus: focus(), step: stepped(t), tip: (e) => runTip(m, e.r, e.kind === 'start' ? e.t - 1 : e.t), onPick: toEvent }));
}

/* The hour as a track that runs towards the moment: a cell is a card, on the left those that ended, on the right, below the count of the starts, those
 * that began. What has happened lies above the hand and is dim. A cell tells of its run at that event, not at the moment that is shown. */
const BEFORE = 0.2;                         // so much of the span is seen above the hand
const Track = island({
  create(host, first) {
    let p = first, G = null, at = null;
    host.className = 'track';
    const cv = canvas(host, draw);
    cv.node.setAttribute('role', 'img');
    cv.node.removeAttribute('aria-hidden');

    function fit(W, H) {
      const u = unit(), pitch = 13 * u, cell = pitch - Math.max(1, Math.round(pitch * 0.15)), apart = pitch / 2 + cell / 2 + 3 * u, c = p.time, span = p.span * (1 + BEFORE), v = (H - 2 * apart) / span, axis = Math.round(W * 0.8);
      const begin = clamp(c.t - p.span * BEFORE, c.from, Math.max(c.from, c.to - span));
      return G = { u, pitch, cell, v, axis, hand: apart + (c.t - begin) * v, H, fine: pitch / v, apart, room: [axis - 47 * u, W - axis - 5 * u] };
    }
    /* The time stands still around the hand, so that it crosses no cell: what is a row away from it keeps its distance. */
    const yOf = (x) => { const d = (x - p.time.t) * G.v; return G.hand + d + clamp(d / G.pitch, -1, 1) * G.apart; };
    const midOf = (k, passed) => G.hand + ((k + 0.5) * G.fine - p.time.t) * G.v + (passed ? -G.apart : G.apart);

    /** The cards that come and go, in rows as high as a cell: [{y, side, passed, cells: [move]}]. */
    function rows() {
      const { t } = p.time, { fine, H, cell } = G, reach = (H + G.pitch) / G.v, out = new Map();
      for (let i = lastAt(p.moves, t - reach, (e) => e.t) + 1; i < p.moves.length && p.moves[i].t < t + reach; i++) {
        const e = p.moves[i], k = Math.floor(e.t / fine), side = e.kind === 'start' ? 1 : 0, passed = e.t <= t, id = [k, side, passed].join();
        if (!out.has(id)) out.set(id, { y: midOf(k, passed), side, passed, cells: [] });
        for (let n = 0; n < e.r.gpus; n++) out.get(id).cells.push(e);
      }
      // Rows that would be cut at an edge are left out.
      return [...out.values()].filter((r) => r.y >= cell / 2 && r.y <= H - cell / 2);
    }
    /* The left edge of the i-th cell of a row. Where there are more than have room they lie over each other like cards in a hand. */
    const xOf = ({ side, cells }, i) => { const { axis, u, cell, pitch, room } = G, d = 5 * u + i * Math.min(pitch, (room[side] - cell) / Math.max(1, cells.length - 1)); return side ? axis + d : axis - d - cell; };

    function draw(ctx, W, H) {
      const { u, axis, hand } = fit(W, H), { t, from, to } = p.time, font = (size, weight) => `${weight} ${size * u}px ${tone('--font')}`, all = rows();
      ctx.textBaseline = 'middle';
      ctx.font = font(12, 400);
      const names = p.names ? namesOf(ctx, all) : [];
      ctx.textAlign = 'left';
      for (const k of timeTicks(from, to, (to - from) * G.v, 58 * u)) {
        const y = Math.round(yOf(k.t));
        if (y < 7 * u || y > H - 7 * u || Math.abs(y - hand) < 19 * u) continue;
        // Its line leaves out a name, with the cell that has it.
        const [a, b] = [0, 1].map((side) => names.find((n) => n.side === side && Math.abs(n.y - y) < 7 * u)?.end ?? axis);
        ctx.fillStyle = tone('--line');
        ctx.fillRect(42 * u, y, a - 42 * u, 1);
        ctx.fillRect(b, y, W - b, 1);
        ctx.font = font(11, k.day ? 640 : 400);
        ctx.fillStyle = tone(k.day ? '--ink' : '--ink-3');
        ctx.fillText(k.text, 0, y);
      }
      ctx.fillStyle = tone('--line-2');
      ctx.fillRect(axis, Math.max(0, yOf(from)), 1, Math.min(H, yOf(to)) - Math.max(0, yOf(from)));
      for (const r of all) row(ctx, r);
      ctx.font = font(12, 400);
      ctx.fillStyle = tone('--ink-2');
      for (const { text, side, x, y, a } of names) { ctx.globalAlpha = a; ctx.textAlign = side ? 'left' : 'right'; ctx.fillText(text, x, y); }
      ctx.globalAlpha = 1;
      ctx.fillStyle = tone('--ink');
      ctx.fillRect(39 * u, Math.round(hand - u), W - 39 * u, 2 * u);
      ctx.beginPath();
      ctx.roundRect(0, hand - 8.5 * u, 38 * u, 17 * u, 2 * u);
      ctx.fill();
      ctx.fillStyle = tone('--surface');
      ctx.textAlign = 'center';
      ctx.font = font(12, 640);
      ctx.fillText(clock(t), 19 * u, hand + 0.5 * u);
    }
    /* Told is what follows; at the end of the range what was before. */
    const dim = (e, passed) => (passed && !p.past ? 0.35 : 1) * (p.focus && p.focus !== e.r.group ? 0.2 : 1);
    function row(ctx, r) {
      const { cell } = G, y = Math.round(r.y - cell / 2), tight = r.cells.length > 1 && Math.abs(xOf(r, 1) - xOf(r, 0)) < cell + 1;
      // The one next to the axis lies on top.
      for (let i = r.cells.length - 1; i >= 0; i--) {
        const e = r.cells[i], x = xOf(r, i), a = dim(e, r.passed);
        if (tight || a < 1) { ctx.globalAlpha = 1; ctx.fillStyle = tone('--surface'); ctx.fillRect(x - 1, y, cell + 2, cell); }
        ctx.globalAlpha = a;
        put(ctx, e, x, y);
        if ((at && at.r.key === e.r.key && at.kind === e.kind) || (p.step && p.step.key === e.r.key && p.step.kind === e.kind)) { ctx.globalAlpha = 1; ctx.strokeStyle = tone('--pick'); ctx.lineWidth = 1.5; ctx.strokeRect(x - 1.5, y - 1.5, cell + 3, cell + 3); }
      }
    }
    /* A card that begins is bright, one that is done has settled and one that was stopped is low; one that was taken leaves its place, as on the stage. */
    function put(ctx, { kind, r }, x, y) {
      const { u, cell } = G, low = Math.round(cell * 0.3);
      if (kind === 'stopped') { ctx.fillStyle = paint(r.color, 0); ctx.fillRect(x, y + low, cell, cell - 2 * low); return; }
      if (kind === 'start' || kind === 'done') { tile(ctx, x, y, cell, cell, paint(r.color, kind === 'start' ? 1 : 0)); return; }
      if (kind === 'taken') outline(ctx, x, y, cell, cell, tone(r.color), u);
      sign(ctx, kind, x + cell / 2, y + cell / 2, (kind === 'taken' ? 6 : 8) * u, tone(kind === 'taken' ? '--crit' : '--ink'));
    }
    /* A run that comes or goes alone has its name beside it, where no other name is in the way: [{text, side, x, y, a: how strong, end: where
     * its line of the picture ends}]. */
    function namesOf(ctx, all) {
      const { u, cell, room } = G, last = [-Infinity, -Infinity], out = [];
      for (const r of all.sort((a, b) => a.y - b.y)) {
        const { side, cells } = r, n = cells.length, [e] = cells;
        if (cells[n - 1] !== e || r.y - last[side] < 14 * u) continue;
        const text = nameIn(ctx, e.r.name, room[side] - n * G.pitch - 7 * u), x = xOf(r, n - 1) + (side ? cell + 6 * u : -6 * u);
        if (!text) continue;
        last[side] = r.y;
        out.push({ text, side, x, y: r.y + 0.5 * u, a: Math.min(1, dim(e, r.passed) * 1.4), end: x + (side ? 1 : -1) * (ctx.measureText(text).width + 4 * u) });
      }
      return out;
    }

    function find(X, Y) {
      if (!G) return null;
      for (const r of rows()) if (Math.abs(Y - r.y) <= G.cell / 2 + 1) for (let i = 0; i < r.cells.length; i++) { const x = xOf(r, i); if (X >= x - 1 && X <= x + G.cell + 1) return r.cells[i]; }
      return null;
    }
    const light = (e, x, y) => { if (e !== at) { at = e; cv.repaint(); cv.node.style.setProperty('cursor', e ? 'pointer' : 'default'); } if (e) showTip(host, x, y, p.tip(e)); else hideTip(host); };
    pointer(cv.node, { move(X, Y, e) { light(find(X, Y), e.clientX, e.clientY); }, leave() { light(null); }, click() { if (at) p.onPick(at); } });
    const off = p.time.on(() => { if (at) light(null); cv.repaint(); }), say = () => cv.node.setAttribute('aria-label', p.label);
    say();
    return { update(next) { const same = ['moves', 'focus', 'past', 'span', 'step'].every((k) => next[k] === p[k]); p = next; say(); if (!same) cv.repaint(); }, destroy() { off(); cv.destroy(); hideTip(host); } };
  },
});

/* ----------------------- what a wave took, and in what two moments differ */

/* Either takes the place of the hour while it is what one asks about, and says how one gets rid of it. */
const sheet = (title, close, ...content) => h('section', { key: 'story', class: 'panel r-story' },
  h('header', { class: 'panel-head' }, h('h3', null, title), h('div', { class: 'panel-end' }, h('button', { type: 'button', class: 'icon-btn', 'aria-label': '关闭', title: '关闭（esc）', onclick: close }, icon('close')))), content);
/* A sentence that needs two lines has the second begin after a comma. */
const inParts = (text) => text.match(/[^，：]+[，：]?/g).map((part, i) => h('span', { key: i }, part));
/** Runs under the word they have in common: [{name, heads: [of a column], list: [{r, cells: [text], tip}], foot}]; the columns go through all of them, and
 *  where there is only one the names have the room of the other. */
const lists = (groups) => h('div', { class: classes('r-lists', !groups[0].heads && 'is-loose'), 'data-scroll': true, 'data-fade': true }, groups.filter((g) => g.list.length).map(({ name, heads = [], list, foot }) =>
  h('section', { key: name, class: heads.length === 1 && 'is-short' }, h('h4', null, name, h('span', null, ` ${num(list.length)} 个`)), heads.map((text, i) => h('span', { key: i, class: 'r-of' }, text)), h('ul', null, list.map(entry)), foot || null)));
/* A row lights the run it speaks of: its card, or the place where it stood, gets a ring. */
function entry({ r, cells, tip }) {
  const { onpointermove, onpointerleave, onfocus, onblur } = tipped(tip), on = () => st.set({ lit: r.key }), off = () => st.set({ lit: null });
  return h('li', { key: r.key }, h('button', { type: 'button', onclick: (e) => openRun(r.of, e.currentTarget), onpointermove, onpointerenter: on, onpointerleave: (e) => { onpointerleave(e); off(); }, onfocus: (e) => { onfocus(e); on(); }, onblur: (e) => { onblur(e); off(); } },
    swatch(r.mine ? project(r.group).color : OTHERS.color), h('b', null, longName(r.name), r.gpus > 1 ? h('span', null, `${num(r.gpus)} 张`) : null), cells.map((text) => h('span', { class: 'tab' }, text))));
}

/* What became of them up to now, and what the time beside it is the time of. One that waits may have had a card again in the meantime. */
const THEN = [['没有再排队', 'none', '开跑过'], ['又在排队', 'waits', '开跑过'], ['又开跑', 'runs', '开跑'], ['后来跑完', 'done', '跑完']], whenOf = (then) => then.kind === 'done' ? endOf(then.run) : then.again;
const lostFor = () => h('p', { class: 'r-foot' }, h('span', null, inParts('平台不会自己再交，要接着跑得再交一次')), h('button', { type: 'button', class: 'link', onclick: WHERE.run }, WHERE.text));
/** The runs a wave takes from me: those it has taken by what became of them, and those it has not come to yet. */
function losses(m, t, w) {
  const at = (x) => near(x, t), ran = (r, x) => spanSec(x - r.from), on = t < w.t_end && w.lost(t) < w.n, tip = (r) => () => runTip(m, r, Math.max(t, r.until));
  const all = w.hit.map((r) => ({ r, then: afterwards(r.of, m.mine) })).sort((x, y) => (y.r.until - y.r.from) - (x.r.until - x.r.from)), gone = all.filter(({ r }) => r.until <= t), next = all.filter(({ r }) => r.until > t);
  const groups = THEN.map(([name, kind, word]) => {
    const of = gone.filter((x) => x.then.kind === kind), timed = of.some((x) => whenOf(x.then));
    return { name, heads: timed ? ['跑了', word] : ['跑了'], list: of.map(({ r, then }) => ({ r, cells: [ran(r, r.until), ...(timed ? [whenOf(then) ? at(whenOf(then)) : ''] : [])], tip: tip(r) })), foot: kind === 'none' && !on ? lostFor() : null };
  });
  const whole = `${at(w.t)} 至 ${near(w.t_end, w.t)}，${clusterShort(w.cluster)} `;
  return sheet(on ? `这次一共收回我 ${num(w.n)} 张` : `收回我的 ${num(w.n)} 张`, () => st.set({ shut: w.key }),
    h('p', { class: 'r-note' }, inParts(on ? `到 ${clock(t)} 是 ${num(w.lost(t))} 张` : whole + (w.gpus > w.n ? `一共收回 ${num(w.gpus)} 张` : '收回的全是我的'))),
    lists([...groups, { name: '还没轮到', heads: ['已跑', '被收回'], list: next.map(({ r }) => ({ r, cells: [ran(r, t), at(r.until)], tip: tip(r) })) }]));
}

/** What came and what went between two moments: {mark, a: the earlier one, b: the later one, by: project -> [more, less], more, less, taken, same: in cards, came, went: the runs}. */
function compare(m, mark, t) {
  const a = Math.min(mark, t), b = Math.max(mark, t), d = { mark, a, b, by: new Map([...m.ids, OTHERS].map((p) => [p.id, [0, 0]])), more: 0, less: 0, taken: 0, same: 0, came: [], went: [] };
  for (const r of m.runs) {
    const was = stateAt(r, a) === RUNS, is = stateAt(r, b) === RUNS, meant = r.mine || !m.own.length;
    if (was && is && meant) d.same += r.gpus;
    if (was === is) continue;
    d.by.get(r.group)[is ? 0 : 1] += r.gpus;
    if (!meant) continue;
    d[is ? 'more' : 'less'] += r.gpus;
    d[is ? 'came' : 'went'].push(r);
    if (was && r.end === 'taken') d.taken += r.gpus;
  }
  return d;
}
/** The difference in words, and the runs that make it, the last one first. */
function difference(m, d) {
  // Where the two are not of one day every time says which day it is of.
  const { a, b } = d, one = monthDay(a) === monthDay(b), at = one ? clock : stamp, still = b - a < 30;
  const rows = (list, when, word) => list.slice().sort((x, y) => when(y) - when(x)).map((r) => ({ r, cells: [`${at(when(r))} ${word(r)}`], tip: () => runTip(m, r, b) }));
  return sheet(still ? `从 ${at(a)} 起` : [h('span', null, `${at(a)} 到`), ' ', h('span', null, at(b))], () => setArgs({ mark: null }, true), h('ul', { class: 'r-words' }, (still ? ['拖到另一刻，这里写出两刻之间变了什么'] : inWords(m, d)).map((text) => h('li', { key: text }, inParts(text)))),
    lists([{ name: '少了', list: rows(d.went, (r) => r.until, (r) => r.went) }, { name: '多了', list: rows(d.came, (r) => r.from, () => '开跑') }]));
}
/** Whose cards a change of n is made of, so that it adds up: g is [[project, change]]. */
function whose(n, g) {
  const parts = g.filter(([, v]) => v).sort((x, y) => (y[1] * n > 0) - (x[1] * n > 0) || Math.abs(y[1]) - Math.abs(x[1])), name = (id) => project(id).name;
  if (parts.length === 1) return join(`，${Math.abs(n) > 1 ? '都' : ''}是`, name(parts[0][0])) + (/\w$/.test(name(parts[0][0])) ? ' 的' : '的');
  const rest = sum(parts.slice(4), (x) => x[1]);
  return '：' + parts.slice(0, 4).map(([id, v]) => `${name(id)} ${signed(v)}`).join('，') + (parts.length > 4 ? `，其余 ${signed(rest)}` : '');
}
function inWords(m, d) {
  const { a, b } = d, out = [], by = new Map(), from = (what, x, y) => { if (x !== y) out.push(`${what}从 ${num(x)} 张到 ${num(y)} 张`); };
  for (const [list, sign] of [[d.came, 1], [d.went, -1]]) for (const r of list) { if (!by.has(r.field)) by.set(r.field, new Map()); const g = by.get(r.field); g.set(r.group, (g.get(r.group) || 0) + sign * r.gpus); }
  // The cluster with the largest change first. One where cards only went from one project to another says so.
  const change = [...by].map(([field, g]) => ({ field, n: sum([...g.values()]), g: [...g], moved: [...g.values()].some(Boolean) })).filter((x) => x.moved && (x.n || m.own.length)).sort((x, y) => Math.abs(y.n) - Math.abs(x.n));
  for (const { field, n, g } of change) out.push(`${m.fields[field].name} ${n ? `${n > 0 ? '多' : '少'}了 ${num(Math.abs(n))} 张` : '张数没变'}${m.own.length ? whose(n, g) : ''}`);
  if (!change.length && by.size) out.push(`张数没变，换了 ${num(d.came.length)} 个任务`);
  if (m.own.length) from('我在排队的', m.queue.total(a), m.queue.total(b));
  if (m.others && m.own.length) from('别人在用的', m.theirs.total(a), m.theirs.total(b));
  return out.length ? out : ['没有差别'];
}

/* ------------------------------------------------------------- the transport */

/* What passes in a second. */
const PACES = [[60, '1 分钟'], [300, '5 分钟'], [900, '15 分钟'], [3600, '1 小时']];

function transport(m, against) {
  const jump = (label, keys, run, on, ...inside) => h('button', { type: 'button', class: classes('btn', inside.length > 1 ? 'r-far' : 'r-step'), 'aria-label': label, title: `${label}（${keyText(keys)}）`, disabled: !on, onclick: run }, inside), { playing } = time;
  const large = Math.max(0, ...m.waves.map((w) => w.n)), whom = m.own.length ? '我' : '';
  return h('section', { key: 'transport', class: 'panel r-transport', 'aria-label': '播放' },
    h('div', { class: 'r-ctl' },
      h('button', { type: 'button', class: 'r-play', 'data-playing': playing, 'aria-label': playing ? '停下' : '播放', title: `${playing ? '停下' : '播放'}（空格）`, onclick: toggle }, icon(playing ? 'pause' : 'play')),
      jump('上一件事', 'ArrowLeft', back, lastEvent(), icon('left')), jump('下一件事', 'ArrowRight', forth, nextEvent(), icon('right')),
      m.waves.length ? [jump('上一次回收潮', 'shift+ArrowLeft', waveBack, lastWave(), icon('left', 'r-way'), icon('flag'), h('span', null, '上一次')), jump('下一次回收潮', 'shift+ArrowRight', waveForth, nextWave(), icon('flag'), h('span', null, '下一次'), icon('right', 'r-way'))] : null,
      h('span', { class: 'r-pace' }, '每秒走'), seg({ label: '每秒走多久', value: time.speed, options: PACES, onChange: (v) => setPref('replay_speed', v) }),
      h('p', { class: classes('r-count', against && 'is-tight') }, m.waves.length ? [icon('flag'), `${num(Math.max(m.every, m.waves.length))} 次回收潮`, h('span', null, `${whom && m.every > m.waves.length ? `，${num(m.waves.length)} 次有我的` : ''}，最多一次收回${whom} ${num(large)} 张`)] : m.every ? [icon('flag'), `${num(m.every)} 次回收潮`, whom ? h('span', null, '，没有我的') : null] : m.known === undefined ? '没有回收潮' : null),
      button(against ? '结束对比' : '对比', mark, { icon: against ? 'close' : 'pin', hint: against ? '回到平常的样子（M）' : '记下这一刻，再拖到另一刻，看两刻之间变了什么（M）' }), button('现在', toNow, { icon: 'last', disabled: time.live, hint: '回到现在（N）' })),
    h(Scrubber, { label: '回放到哪一刻', time, load: m.course, parts: m.sides.map((p) => ({ color: p.token })), waves: m.waves, mark: against && against.mark, text: stamp, tip: (x) => loadTip(m, x), waveTip: (w) => waveTip(w, '点一下，从这里放'), onWave: toWave }));
}

/* ------------------------------------------------------------------ tooltips */

const stageTip = (m, d) => (what, t) => what.run ? runTip(m, what.run, t, what.was && stoodHere(what.was, d)) : 'field' in what ? othersTip(m, what, t, d) : placeTip(what, t, d);
const stoodHere = (r, { a, b }) => `${near(a, b)} 在这里的是 ${r.name}` + (r.until !== null && r.until <= b ? `，${near(r.until, b)} ${r.went}` : '');
/** A run as it stood at t, how it ended, and of one that was taken what became of it; or `foot`. */
function runTip(m, r, t, foot) {
  const o = r.of, p = r.mine ? project(r.group) : null, on = stateAt(r, t), over = r.until !== null && t >= r.until, at = (x) => near(x, t);
  const end = r.until === null ? ['后来', '还在跑'] : [at(r.until), WENT[r.end]], start = r.left === null ? ['后来', '还在排队'] : [at(r.left), r.from !== null ? '开跑' : r.end === 'failed' ? '没开跑就失败' : '没开跑就停掉'];
  return el('div', { class: 'tip-in' }, tipHead(r.name, o.name, p ? p.color : OTHERS.color, on !== RUNS), el('div', { class: 'tip-note' }, [p ? p.name : r.who, clusterShort(o.cluster), num(r.gpus) + ' 张'].join(' · ')),
    tipFigures(on === RUNS ? [['开跑', at(r.from)], ['已跑', spanSec(t - r.from)], end] : over && r.from !== null ? [['开跑', at(r.from)], ['跑了', spanSec(r.until - r.from)], end] : [['提交', at(r.asked)], on ? ['已经等了', spanSec(t - r.asked)] : ['等了', spanSec((r.left ?? t) - r.asked)], start]),
    foot || (over && r.mine && r.end === 'taken') ? el('div', { class: 'tip-foot' }, foot || afterwards(o, m.mine).text) : null);
}
/** Who left an empty place, and who comes next. */
function placeTip({ before, after: next }, t, d) {
  const line = (r, at, word) => ({ color: project(r.group).color, name: r.name, value: `${near(at, t)} ${word}` });
  return { title: d ? '两刻都没有任务' : '这时没有任务', rows: [before ? line(before, before.until, before.went) : null, next ? line(next, next.from, '开跑') : null] };
}
/** The others are one mass; pointing at it says who they are. */
function othersTip(m, { field }, t, d) {
  const f = m.fields[field], all = held(m, t, f.id), top = all.slice(0, 6), left = sum(all.slice(6), (x) => x[1]);
  return { title: `${d ? clock(t) + ' ' : ''}${f.name}，别人在用 ${num(sum(all, (x) => x[1]))} 张`, rows: [...top.map(([who, n]) => ({ color: OTHERS.color, name: who, value: num(n) })), left ? { name: `另外 ${num(all.length - 6)} 人`, value: num(left) } : null] };
}
function loadTip(m, t) {
  const row = m.load.at(t), waits = { color: 'var(--ink-3)', shape: 'hollow', name: '在排队', value: num((m.own.length ? m.queue : m.theirQueue).total(t)) };
  if (!m.own.length) return { title: `${stamp(t)}，所有人在用 ${num(m.theirs.total(t))} 张`, at: t, rows: [waits] };
  return { title: `${stamp(t)}，我在用 ${num(m.load.total(t))} 张`, at: t, rows: [...m.ids.map((p, i) => ({ color: p.color, name: p.name, value: num(row[i]), dim: !row[i] })), waits] };
}
