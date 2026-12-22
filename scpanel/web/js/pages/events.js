/* 事件: what happened while nobody looked. The night is one picture, a band for every hour (charts/bursts.js), and what is to be said
 * about each of them stands beside it in one line. With few cards there is no picture to be made of it: then every event has a line of its
 * own. Above both stands the balance of the time since the panel was last looked at. */

import { classes, h, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { afterwards, lately } from '../core/cards.js';
import { renew, state, use } from '../core/data.js';
import { clamp, clock, isNum, join, midnight, monthDay, now, num, signed, spanLong, spanSec, stamp, sum, weekday, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { bySlot, clusterShort, inShort, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { range, setRange } from '../core/range.js';
import { go, route, setArgs } from '../core/router.js';
import { isActive, isSlice, present, rowsOf, titleOf } from '../core/runs.js';
import { unit } from '../core/size.js';
import { fetched, kindOf, partial, status } from '../core/status.js';
import { named, wavesOf, waveTip } from '../core/waves.js';
import { arrange, Bursts, cellsOf, COLOR } from '../charts/bursts.js';
import { lastAt, told, tone } from '../charts/core.js';
import { nameOf, outcomeOf } from '../charts/lanes.js';
import { levelIcon, longName, pending, SUBMIT, swatch, TAKEN, waiting, WHERE } from '../parts/bits.js';
import { sockets } from '../parts/sockets.js';
import { button, search, seg } from '../parts/controls.js';
import { openRun, runTip } from '../parts/drawer.js';
import { nobody, whoAmI } from '../parts/first.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';

const HOUR = 3600, RANGES = [[24, '24 小时'], [72, '3 天'], [168, '7 天'], [336, '14 天']];
/* What can become of a card, in the order of all pages: [id, word]. A run that failed before it had started never had one, but is told as well:
 * nothing else on the page would speak of it. */
const KINDS = [['start', '开跑'], ['done', '跑完'], ['taken', '被收回'], ['failed', '失败'], ['stopped', '停掉']], WORD = { ...Object.fromEntries(KINDS), never: '没开跑就失败' };
const sortOf = (x) => x.never ? 'never' : x.kind, isFailed = (what) => what === 'failed' || what === 'never', lookOf = (what) => what === 'never' ? 'failed' : what;
/** What became of a single run. Those that the platform no longer has are counted with the stopped ones, but not called so. */
const wordOf = (x) => x.never || x.kind !== 'stopped' ? WORD[sortOf(x)] : nameOf(x.r);
const SPANS = RANGES.map((r) => r[0]);
/** How many hours the record holds: as many as were chosen, or more when another page leads to something older. What was opened at its
 *  very end may fall behind it for some minutes. */
function hours() {
  const n = range('events_hours', 24, SPANS), from = Number(route.args.from), age = from > 0 ? (state.snap.generated_at - from) / HOUR : 0;
  return SPANS.find((h) => h >= n && h > age - 0.2) || n;
}
/** How long the record is, in words: while another range is loading that is still the old one. */
const spanName = (m) => RANGES.reduce((a, b) => Math.abs(b[0] * HOUR - (m.to - m.from)) < Math.abs(a[0] * HOUR - (m.to - m.from)) ? b : a)[1];

export const tools = () => seg({ label: '看多久', value: hours(), options: RANGES, onChange: (v) => { setRange('events_hours', v); if (Number(route.args.from) < now() - v * HOUR) { back = null; shut(); } } });

/* ------------------------------------------------------------ being there */

/* The panel counts as looked at while the pointer or the keys are used, on whatever page. Twenty minutes without either are an absence.
 * Every page is loaded with the panel, so this runs from the start. */
const AWAY = 1200, KEEP = 300;
let last = 0, kept = 0;

function here() {
  if (!state.snap) return;                        // the saved preferences come with the first snapshot
  const t = Math.round(now()), before = last || pref('events_seen', 0);
  if (before && t - before > AWAY) { setPref('events_left', before); setPref('events_back', t); }
  last = t;
  if (t - kept > KEEP) { kept = t; setPref('events_seen', t); }
}
for (const name of ['pointermove', 'pointerdown', 'keydown', 'wheel']) window.addEventListener(name, here, { passive: true, capture: true });
document.addEventListener('visibilitychange', () => { if (document.hidden && last) setPref('events_seen', last); });

/** The last absence: {from, to}; it ends now while nobody has come back. Null when there was none within the record. */
function absence(m) {
  const seen = last || pref('events_seen', 0), still = seen && now() - seen > AWAY, from = still ? seen : pref('events_left', 0), to = still ? m.to : Math.min(m.to, pref('events_back', 0) || m.to);
  return from > m.since && from < m.to ? { from, to: Math.max(from, to) } : null;
}

/* --------------------------------------------------------------- the data */

/** What the snapshot knows, for when the history cannot be read: the runs of now, and those that ended last. */
function known() {
  const at = present(state.snap, hours()), from = at.to - hours() * HOUR;
  return memo('events.known', [at], () => ({ runs: rowsOf(at), waves: [], from, to: at.to, since: Math.max(from, at.from), ended: at.known }));
}

const joined = new WeakMap(), come = (a) => (a.data !== undefined && !a.old) || !!a.error;
/** The runs of the range. Several days are asked for less often, so the last day comes from the answer that all pages share. `whole`: nothing
 *  is on its way that was not there before. */
function source() {
  const near = lately(), a = hours() > 24 ? use('/api/runs', { hours: hours() }, { every: 300 }) : near, whole = come(near) && come(a);
  if (!a.data) return { a, whole, of: a.error ? known() : null };
  const day = near.data || a.data, old = joined.get(a.data);
  if (old && old.day === day) return { a, whole, of: old.of };
  const src = state.snap.sources && state.snap.sources.jobs_recent, to = Math.max(a.data.to, day.to), from = to - (a.data.to - a.data.from);
  const before = (end) => isNum(end) && end < day.from;
  const of = { runs: [...rowsOf(a.data).filter((r) => before(r.ended)), ...rowsOf(day)], waves: [...a.data.waves.filter((w) => before(w.t_end)), ...day.waves], from, to, since: fetched('jobs_active') ? Math.max(from, Math.min(to, (src && src.coverage_from) || 0)) : to, ended: null };
  joined.set(a.data, { day, of });
  return { a, whole, of };
}

const PAGE = 500, NEWEST = 2 ** 53, own = new WeakMap();
/** The events that are not the course of a job: those are told by the runs themselves, and much further back. */
function said(list) {
  if (!own.has(list)) own.set(list, list.filter((e) => !/^job_/.test(e.kind)));
  return own.get(list);
}
let heard = { key: '', list: [] };
/**
 * What the panel itself had to say since `from`: {list, whole}, in pages from the newest one back, until one begins before the range. The
 * snapshot has the last events at once. The same list as long as it holds the same messages.
 */
function messages(from) {
  const lists = [said(state.snap.events || [])];
  let whole = true;
  for (let before = NEWEST, n = 0; ; n++) {
    const a = use('/api/events', { runs: 0, before, limit: PAGE }, { every: n ? 0 : 60, slot: 'events ' + n });
    if (!come(a)) whole = false;
    if (!a.data || a.old || !a.data.events.length) break;
    const last = a.data.events[a.data.events.length - 1];
    lists.push(a.data.events);
    if (!a.data.more || last.t < from) break;
    before = last.id;
  }
  const by = new Map(lists.flat().filter((e) => e.t >= from).map((e) => [e.id, e])), key = [...by.keys()].sort((a, b) => a - b).join();
  if (key !== heard.key) heard = { key, list: [...by.values()].sort((a, b) => a.t - b.t) };
  return { list: heard.list, whole };
}

/* -------------------------------------------------------------- the model */

/** The bands of the record, the newest first: hours, or three or six of them, counted from midnight, or whole days. `twice`: as wide again. */
function linesOf({ from, to, since }, twice) {
  const span = (to - from) / HOUR, step = (span <= 25 ? 1 : span <= 73 ? 3 : span <= 169 ? 6 : 24) * (twice && span <= 169 ? 2 : 1) * HOUR, out = [];
  for (let day = midnight(from); day < to; day = midnight(day + 26 * HOUR)) {
    const next = midnight(day + 26 * HOUR);
    // A band of a day ends with its day, also one of 25 hours.
    for (let t = day, end; t < next - 1; t = end) {
      end = step < 24 * HOUR ? Math.min(next, t + step) : next;
      if (t < to && end > from) out.push({ t0: t, t1: end, a: Math.max(t, since), b: Math.min(end, to), day, moments: [], strikes: [], messages: [] });
    }
  }
  return out.reverse();
}

const FEW = 60, ALIVE = 12, LONG = 260;      // as few events as this are told one by one, or a longer list of them where few cards ran at a time
const models = new WeakMap();
/** Everything that happened, once per answer: moments {key, run, t, kind, up, n, r, project, name, words, strike, never}, strikes, messages and lines. */
function model(of, texts) {
  const old = models.get(of);
  if (old && old.texts === texts) return old;
  const { to, since, runs } = of, moments = [], byName = new Map();
  for (const r of runs) {
    if (!byName.has(r.name) || byName.get(r.name).created < r.created) byName.set(r.name, r);
    const never = !isNum(r.started);
    if (never && outcomeOf(r) !== 'failed') continue;
    const same = { run: r.key, n: never ? 0 : r.gpus || 0, r, project: project(r.project).id, name: titleOf(r), words: wordsIn(r), strike: null, never };
    if (!never && r.started >= since && r.started <= to) moments.push({ ...same, key: r.key + ' start', t: r.started, kind: 'start', up: true });
    if (isNum(r.ended) && r.ended >= since && r.ended <= to) moments.push({ ...same, key: r.key + ' end', t: r.ended, kind: outcomeOf(r), up: false });
  }
  moments.sort((a, b) => a.t - b.t);
  const waves = wavesOf(of.waves).filter((w) => w.t >= since && w.t <= to), many = new Set(runs.map((r) => r.cluster)).size > 1, strikes = waves.map((w) => strikeOf(w, moments, many));
  const spoken = texts.filter((e) => e.t <= to).map((e) => { const r = byName.get(e.job); return r ? { ...e, r, project: project(r.project).id } : { ...e, body: inShort(e.body) }; });
  const m = banded({ ...of, moments, strikes, marks: new Set([...moments.filter(cellsOf), ...strikes].map((x) => x.key)), texts, spoken, sums: new Map(), levels: new Map(), wider: null });
  const n = moments.length + spoken.length, waits = spoken.filter((e) => e.kind === 'queue_long' && e.r).map((e) => e.t - e.r.created);
  m.few = n <= FEW || (n <= LONG && levelOf(m, '', '').most <= ALIVE);
  // How long a request has waited when the panel speaks of it is a setting: the messages themselves know it.
  m.late = waits.length ? `等过 ${spanSec(Math.min(...waits))}` : '等了很久';
  models.set(of, m);
  return m;
}

/** The same record in its bands. */
function banded(m, twice) {
  const lines = linesOf(m, twice), at = (t) => lines.find((l) => t >= l.t0 && t < l.t1) || lines[0];
  for (const x of m.moments) if (!x.strike) at(x.t).moments.push(x);
  for (const x of m.strikes) at(x.t).strikes.push(x);
  for (const x of m.spoken) at(x.t).messages.push(x);
  for (const l of lines) l.quiet = !l.moments.length && !l.strikes.length && !l.messages.length;
  return { ...m, lines, none: lines.every((l) => l.quiet), wide: lines[0].t1 - lines[0].t0, sheet: null };
}

/** A wave with my runs it took, `moments` being in the order of time. How many cards they had is what the platform's record says, even if some of the
 *  runs are not known. */
function strikeOf(w, moments, many) {
  const list = [];
  for (let i = lastAt(moments, w.t - 91, (x) => x.t) + 1; i < moments.length && moments[i].t <= w.t_end + 90; i++) { const x = moments[i]; if (x.kind === 'taken' && !x.strike && x.r.cluster === w.cluster && x.t >= w.t - 90) list.push(x); }
  const cells = list.flatMap((x) => Array(x.n).fill(x));
  const gpus = Math.max(w.gpus, cells.length), mine = Math.max(w.mine, cells.length), s = named({ ...w, kind: 'taken', gpus, mine, list, cells: cells.concat(Array(mine - cells.length).fill(null)), letter: many ? w.letter : '', n: signed(-mine), all: gpus > mine ? `一共 ${num(gpus)}` : '' });
  for (const x of list) x.strike = s;
  return s;
}

/** How many cards were in use at any time, of all runs or of those of a project or with a word in their names: {at: (t) => number, most}. */
function levelOf(m, id, word) {
  const key = id + ' ' + word;
  if (!m.levels.has(key)) {
    const marks = m.runs.filter((r) => isNum(r.started) && goesWith(r, id, word)).flatMap((r) => [[r.started, r.gpus || 0], ...(isNum(r.ended) ? [[r.ended, -(r.gpus || 0)]] : [])]).sort((a, b) => a[0] - b[0]);
    let n = 0;
    const cards = marks.map((x) => n += x[1]), at = (t) => { const i = lastAt(marks, t, (x) => x[0]); return i < 0 ? 0 : cards[i]; };
    m.levels.set(key, { at, most: marks.reduce((top, x, i) => x[0] >= m.since ? Math.max(top, cards[i]) : top, at(m.since)) });
  }
  return m.levels.get(key);
}

/** The record and its sheet. Where so much happened that it takes columns, these need some height: then there are half as many bands. */
const CROWDED = 20;
function drawn(m, gone, W, H) {
  const s = sheetOf(m, gone, W, H);
  if (!s.step || m.lines.length <= CROWDED) return [m, s];
  m.wider = m.wider || banded(m, true);
  return [m.wider, sheetOf(m.wider, gone, W, H)];
}

/** The same sheet as long as neither the record nor its place has changed. */
function sheetOf(m, gone, W, H) {
  const left = gone ? gone.from : null, id = [W, H, unit(), window.devicePixelRatio, left].join();
  if (!m.sheet || m.sheet.id !== id) m.sheet = Object.assign(arrange(m.lines, W, H, ticksOf(m).map((k) => k[0]), left), { id });
  return m.sheet;
}

/* ------------------------------------------------------------ what is told */

/* What belongs together is one entry. These are all the rules; they look at one band of the record at a time:
 *   1. A wave is one entry with all the cards it took, also those it took after the end of the band. Two and more in one band are one.
 *   2. Messages of one kind are one entry. That a run has been waiting for long is told after what happened to the others.
 *   3. The other runs are joined by what became of them: failed, taken, finished, stopped, or that they started. It is cards that are
 *      counted, so those that take none, or only a slice of one, are an entry of their own.
 * What matters is told: waves, failures, messages and what was taken; the rest only when everything is asked for. The heaviest comes
 * first, so that a band with little room loses the least. */
const WEIGHT = ['wave', 'failed', 'never', 'said', 'taken', 'late', 'start', 'done', 'stopped', 'note', 'bare'], MATTERS = WEIGHT.slice(0, 6), whatOf = (e) => e.kind === 'queue_long' ? 'late' : e.level === 'info' ? 'note' : 'said';
function entriesOf(l, fits, all) {
  const out = [], add = (what, id, list, strikes = []) => { if (list.length || strikes.length) out.push({ what, id: what + id, list, strikes }); };
  const waves = l.strikes.filter((s) => fits(s) || s.list.some(fits)), left = l.moments.filter(fits), spoken = l.messages.filter(fits);
  if (waves.length) add('wave', '', waves.flatMap((s) => s.list.filter(fits)), waves);
  for (const kind of new Set(spoken.map((e) => e.kind))) { const list = spoken.filter((e) => e.kind === kind); add(whatOf(list[0]), kind, list); }
  for (const kind of Object.keys(WORD)) add(kind, '', left.filter((x) => sortOf(x) === kind && cellsOf(x)));
  add('bare', '', left.filter((x) => !cellsOf(x)));
  return out.filter((e) => all || MATTERS.includes(e.what)).sort((a, b) => WEIGHT.indexOf(a.what) - WEIGHT.indexOf(b.what));
}

/* It is cards that start, end and are taken, but runs that fail, wait or are spoken of. */
const cardsOf = (x) => x.n === undefined || x.kind === 'failed' ? 1 : x.n;
/** The cards of some moments by project: [{…project, n}]. */
function shares(list) {
  const by = new Map();
  for (const x of list) by.set(x.project, (by.get(x.project) || 0) + cardsOf(x));
  return [...by.keys()].map(project).sort(bySlot).map((p) => ({ ...p, n: by.get(p.id) })).filter((p) => p.n);
}
/** How many cards a run has, where that is not the usual one: "2 张，", "不用卡，", "MIG，"; and what those without a card are, "6 个不用卡，1 个用 MIG". */
const cardsIn = (x) => x.never ? x.r.gpus > 1 ? `要 ${num(x.r.gpus)} 张，` : '' : x.n > 1 ? `${num(x.n)} 张，` : x.n ? '' : isSlice(x.r) ? 'MIG，' : '不用卡，';
const bareText = ([none, slices]) => [none && `${num(none)} 个不用卡`, slices && `${num(slices)} 个用 MIG`].filter(Boolean).join('，');
const lasting = (word, sec) => join(word, sec < 60 ? '不到 1 分钟' : spanSec(sec)), course = (x) => x.never ? lasting('等了', x.r.ended - x.r.created) : x.kind === 'start' ? lasting('等了', x.r.started - x.r.created) : lasting('跑了', x.r.ended - x.r.started);
const howMany = (what, list) => { const n = sum(list, cardsOf); return isFailed(what) || what === 'late' || !n ? `${num(list.length)} 个` : `${num(n)} 张`; };

/** The runs that are named, each name once, in the order of their projects. */
const namesOf = (list) => [...new Map(list.map((x) => [titleOf(x.r), x])).values()].sort((a, b) => bySlot(project(a.project), project(b.project)));
/** When a wave was, in words. */
const timeOf = (w, m) => when(w.t, m.to) + (w.t_end - w.t < 60 ? '' : ` 至 ${clock(w.t_end)}`);
/**
 * All that can be said of an entry, the longest first: [{word, n, by, runs, more, cut, cost}]. Up to three runs are named, more are divided
 * by their projects. `cost` is when a form is resorted to, as the line gets shorter: 1 gives up the course, the names of several or the
 * projects, 2 cuts the name of a single run, 3 leaves it out; what failed keeps its names until then, and gives them up at 4 and 5; at FOLD
 * whole entries are left out, and after that a wave is told by little more than my part of it, at last by its name. `some`: only a part of
 * the entry is asked for.
 */
function formsOf(e, m, some) {
  const { what, list, strikes } = e, [x] = list, [w, second] = strikes, by = wanted().id ? null : shares(list);      // where one project is asked for they are all its own
  if (w) {
    const mine = sum(strikes, (s) => s.mine), part = some && list.length < sum(strikes, (s) => s.list.length), n = part ? `其中 ${num(sum(list, cardsOf))} 张` : mine === sum(strikes, (s) => s.gpus) ? '全是我的' : `我的 ${num(mine)} 张`;
    const word = strikes.length > 2 ? `${num(strikes.length)} 次回收潮，` : second ? `${clock(w.t)} 和 ${clock(second.t)} 两次回收潮，` : `${clock(w.t)} ${clusterShort(w.cluster)} 收回 ${num(w.gpus)} 张，`;
    // Whose cards they were is only told when all of them are known.
    return [...(list.length < 4 ? [{ word, n, runs: namesOf(list) }] : []), { word, n, by, cost: 1 }, { word, n, cost: 2 }].filter((f) => part || !(f.runs || f.by) || sum(list, cardsOf) === mine).concat({ word: second ? `${num(strikes.length)} 次回收潮，` : `${clock(w.t)} 回收潮，`, n, cost: 7 }, { word: '回收潮，', n, cost: 8 }, { word: second ? `${num(strikes.length)} 次回收潮` : '回收潮', cost: 9 });
  }
  if (what === 'said' || what === 'note') return list.length > 1 ? [{ word: x.title, n: `${num(list.length)} 次` }] : [{ word: x.title, more: x.body }, { word: x.title, cost: 1 }];
  const bare = what === 'bare', word = bare ? '不占整卡的' : what === 'late' ? m.late + '的' : WORD[what], n = bare ? `${num(list.length)} 件` : howMany(what, list), [cuts, drops] = isFailed(what) ? [4, 5] : [2, 3];
  if (list.length === 1 && x.r && !bare) return [{ word, n, runs: list, more: '，' + (what === 'late' ? sinceThen(x) : course(x)) }, { word, n, runs: list, cost: 1 }, { word, n, runs: list, cut: true, cost: cuts }, { word, n, cost: drops }];
  const runs = list.length < 4 && list.every((x) => x.r) ? namesOf(list) : null;
  return runs ? [{ word, n, runs }, { word, n, by, cost: isFailed(what) ? cuts : 1 }, { word, n, cost: drops }] : [{ word, n, by }, { word, n, cost: 1 }];
}

/* ------------------------------------------------------------- the filters */

const MOST = 80;                // runs of one kind that are listed at first

/** What is asked for, each empty when everything is. */
const wanted = () => ({ kind: route.args.kind || '', id: route.args.project || '', word: (route.args.q || '').trim().toLowerCase() });
/** Choose a kind or a project, or let go of it. A figure that speaks of the time since the last visit opens that stretch as well: {from, to}. */
const flip = (name, value, since) => () => { const off = route.args[name] === value; setArgs({ [name]: off ? null : value, ...(since && !off ? { from: Math.round(since.from), to: Math.round(since.to), what: null } : {}) }, !since || off); };
const lower = new WeakMap();
/** The names of a run as the search reads them. */
function wordsIn(r) {
  if (!lower.has(r)) lower.set(r, (titleOf(r) + ' ' + r.name).toLowerCase());
  return lower.get(r);
}
/** Whether the details of a run are open beside the page. */
const isShown = (r) => !!route.args.job && (r.key === route.args.job || r.name === route.args.job);
const goesWith = (r, id, word) => (!id || project(r.project).id === id) && (!word || wordsIn(r).includes(word));

const every = () => true;
/** What the search reads of a moment, a wave or a message; and the messages of a stretch, all of them or those of a project or with a word. */
const heardAs = (x) => x.words || (x.cells ? '回收潮 ' + clusterShort(x.cluster) : `${x.title} ${x.body} ${x.job || ''}`).toLowerCase();
const saidIn = (m, from, to, id, word) => m.spoken.filter((x) => x.t >= from && x.t <= to && (!id || x.project === id) && (!word || heardAs(x).includes(word)));
/** Whether a moment, a wave or a message is asked for. */
function asked() {
  const { kind, id, word } = wanted();
  if (!kind && !id && !word) return every;
  const has = (x) => heardAs(x).includes(word);
  return (x) => (!kind || (kind === 'said' ? !x.key : x.kind === kind)) && (!id || x.project === id) && (!word || has(x) || (!!x.strike && has(x.strike)));
}
const isOpen = () => Number(route.args.from) > 0 && Number(route.args.to) > Number(route.args.from);
/** The stretch that is open, or null: {from, to, what, wave}. `what` is the kind of entry that was opened, `wave` the wave when it is one
 *  and nothing else: that comes with all its runs, which end within a minute and a half around it. */
function pickedOf(m) {
  const { what } = route.args, from = Number(route.args.from), to = Number(route.args.to);
  if (!isOpen() || to <= m.since) return null;
  const list = what === 'wave' ? wavesIn(m, from, to) : [], wave = list.find((w) => Math.floor(w.t) === from) || (list.length === 1 ? list[0] : null);
  return { from: wave ? wave.t - 90 : from, to: wave ? wave.t_end + 90 : to, wave, what: what === 'wave' && !list.length ? null : what };
}
/** The waves of a stretch. Another page may lead to one that took none of my cards, and is not on the record. */
function wavesIn(m, from, to) {
  const some = (list) => list.filter((w) => w.t_end >= from && w.t <= to), mine = some(m.strikes);
  return mine.length ? mine : some(wavesOf(m.waves, true)).map((w) => ({ ...w, list: [] }));
}
const during = ({ from, to }) => (x) => x.t >= from && x.t <= to;
const within = (w, { from, to, wave }) => wave ? w === wave : w.t_end >= from && w.t <= to;

/* The words give their place to a stretch that is opened. The focus goes with it, and back to the entry it came from. */
let back = null;
function open(from, to, what, el) {
  if (!isOpen()) back = (el && el.dataset.id) || null;
  st.set({ hot: null, most: MOST });
  setArgs({ from: Math.round(from), to: Math.round(to), what: what || null }, isOpen());
  after(() => { const box = document.querySelector('.e-open'); if (el && box && !el.isConnected) box.focus({ preventScroll: true }); });
}
function shut() {
  const inside = !!document.activeElement.closest('.e-open');
  setArgs({ from: null, to: null, what: null }, true);
  after(() => {
    const el = (back && [...document.querySelectorAll('.e-sheet [data-id]')].find((x) => x.dataset.id === back)) || (inside && document.querySelector('.e-sheet button[tabindex="0"]'));
    if (el) el.focus({ preventScroll: true });
    back = null;
  });
}

/* ------------------------------------------------------------------ the page */

const st = local('events', { hot: null, over: false, line: null, most: MOST, whole: false, asked: 0 }), room = local('events.room', { w: 0, h: 0 });
const sized = new ResizeObserver((list) => { const b = list[list.length - 1].contentRect; room.set({ w: Math.floor(b.width), h: Math.floor(b.height) }); });
let sheet = null;
const measure = (el) => { if (sheet) sized.unobserve(sheet); sheet = el; if (el) sized.observe(el); };
const over = (on) => () => st.set({ over: on, hot: null, line: null });
/** The band the pointer is on, wherever on its line. Where a stretch is open the words are not those of the bands beside them. */
const point = (s) => (e) => {
  const b = e.currentTarget.getBoundingClientRect(), o = s.lines[Math.floor((e.clientY - b.top - px(AXIS)) / s.band)], line = o && !(isOpen() && e.clientX > b.right - wordsWide()) ? o.l.t0 : null;
  if (line !== st.line) st.set({ line });
};

const STILL = 180;              // so many seconds without a movement, and nobody is reading
let read = null;
/** The record as it is being read: while the pointer is on it or a part of it is open, what is new is only announced. It holds still only
 *  once it was there as a whole, or everything that arrives later would be called new. */
function steady(m, whole, busy) {
  if (!busy || now() - last > STILL || !read || !read.whole || read.m.wide !== m.wide) read = { m, whole };
  return { m: read.m, more: read.m === m ? 0 : memo('events.more', [read.m, m], () => newIn(m, read.m)) };
}
/* Much of it becomes known only some minutes after it happened, so it is not the time that tells what is new. */
function newIn(m, old) {
  const id = (x) => x.key || x.id, seen = new Set([...old.moments, ...old.spoken].map(id));
  return [...m.moments, ...m.spoken].filter((x) => !seen.has(id(x))).length;
}

export function view() {
  const { a, of, whole } = source();
  if (!of) return h('section', { class: 'panel is-lead e-main' }, pending(a, 420, () => renew('/api/runs')));
  // Left from inside the sheet it is not told so; and what was held still while it was read is not held for whoever comes back.
  if (!(sheet && sheet.isConnected)) { read = null; Object.assign(st, { over: false, hot: null, line: null }); }
  const texts = messages(of.from), { m: base, more } = steady(model(of, texts.list), whole && texts.whole, st.over || isOpen());
  if (base.none && fetched('jobs_active') && !isOpen()) return nothing(base);
  const gone = absence(base), [m, s] = room.w && !base.few ? drawn(base, gone, ...placeOf()) : [base, null], picked = pickedOf(m), { kind, id, word } = wanted();
  // What is asked for by its kind or by its name is told in any case.
  const full = pref('events_all', m.moments.length < m.lines.length * 6), all = full || !!kind || !!word;
  for (const [name, on] of [['q', word], ['project', id], ['kind', kind]]) if (on) undoes(() => setArgs({ [name]: null }, true), name);
  if (picked) undoes(shut);
  const fits = memo('events.asked', [route.args.kind, route.args.project, route.args.q], asked);
  return panel({ id: 'events', class: classes('is-lead e-main', a.old && 'is-old'), name: '事件', label: '发生了什么', table: () => tableOf(m, picked, fits), start: lead(m, picked, gone, fits),
    end: m.none || m.few || picked || kind || word || local('panel.events', { table: false }).table ? null : seg({ label: '说多少', value: full, options: [[false, '要紧的'], [true, '全部']], onChange: (v) => setPref('events_all', v) }) },
  bar(m, picked, gone, more),
  m.none ? null : h('div', { key: 'sheet', class: classes('e-sheet', m.few && 'is-few'), ref: measure, onpointerenter: over(true), onpointerleave: over(false), onpointermove: s ? point(s) : null, style: m.few ? null : { 'min-height': 1.7 + m.lines.length * 1.7 + 'rem', '--band': s ? s.band + 'px' : null } },
    !room.w ? null : !m.few ? record(m, s, picked, gone, fits, all) : picked && (picked.wave || ![...m.moments, ...m.spoken].some(during(picked))) ? opened(m, picked, fits) :
      [picked ? h('div', { key: 'open', class: 'e-open', tabindex: '-1' }, heading(m, picked)) : null, memo('events.log', [m, fits, gone && gone.from, room.h, unit(), picked && picked.from, picked && picked.to, route.args.job], () => log(m, gone, fits, picked))]));
}

/** Nothing in the range: whether there was ever anything decides what helps. */
function nothing(m) {
  const span = spanName(m), [most, all] = RANGES[RANGES.length - 1], far = hours() < most ? use('/api/runs', { hours: most }, { every: 300 }) : null, rows = far && far.data && !far.old ? far.data.rows : null;
  return h('section', { class: 'panel is-lead e-main' }, nobody() ? whoAmI() : far && !rows && !far.error ? waiting(420)
    : rows && rows.length ? sockets(`近 ${span}没有动静`, { lanes: true, action: { text: '看近 ' + all, run: () => setRange('events_hours', most) } })
      : sockets(rows ? '还没有事件' : `近 ${span}没有动静`, { lanes: true, note: SUBMIT, action: WHERE }));
}

/* -------------------------------------------------- the balance at the top */

const none = () => Object.fromEntries(KINDS.map(([k]) => [k, 0]));
/** The cards at both ends of a stretch and what lies between, so that the one with the others always gives the other. `runs`: how many runs
 *  those were, `bare`: how many of them have no card, or only a slice of one, `idle`: how many ended without having started, `gone`: how many
 *  of those that were stopped the platform no longer has. */
function balance(m, from, to, id, word) {
  const key = [from, to, id, word].join();
  if (m.sums.has(key)) return m.sums.get(key);
  const n = none(), runs = none(), idle = none(), bare = Object.fromEntries(KINDS.map(([k]) => [k, [0, 0]])), by = new Map(), b = { was: 0, now: 0, n, runs, bare, idle, by, gone: 0 };
  for (const r of m.runs) {
    if (!goesWith(r, id, word)) continue;
    const p = project(r.project).id, ended = isNum(r.ended) ? r.ended : Infinity, over = ended > from && ended <= to;
    if (!isNum(r.started)) { if (over) idle[outcomeOf(r)]++; continue; }
    const add = (kind, d) => { n[kind] += r.gpus; runs[kind]++; if (!r.gpus) bare[kind][isSlice(r) ? 1 : 0]++; by.set(p, (by.get(p) || 0) + d * r.gpus); };
    if (r.started <= from && ended > from) b.was += r.gpus;
    if (r.started <= to && ended > to) b.now += r.gpus;
    if (r.started > from && r.started <= to) add('start', 1);
    if (over) { add(outcomeOf(r), -1); if (r.phase === 'deleted') b.gone++; }
  }
  m.sums.set(key, b);
  return b;
}

/** A stretch in words: "12-20 06:00 至 12:00", "昨天 全天", "05:00 至今". */
function spanText(m, from, to) {
  const start = when(from, m.to), whole = from === midnight(from), end = midnight(to - 1);
  if (to > m.to - 60) return start + ' 至今';
  if (to - from < 60) return start;
  if (end !== midnight(from)) return `${start} ${join('至', when(to, m.to))}`;
  return to > midnight(to) ? `${start} 至 ${clock(to)}` : whole ? `${monthDay(from)} 全天` : `${start} 至 24:00`;
}
/** Which stretch the balance speaks of: the one that is open, else the time since the last visit where that ended a short while ago, else all
 *  there is. `since`: there is such a time, `at`: when it began. */
function spanOf(m, picked, gone, { kind, id, word }) {
  if (picked) { const { from, to, wave: w } = picked, [a, b] = w ? [w.t, w.t_end] : [from, to]; return { from, to, title: `${spanText(m, a, b)}，${spanLong(b - a)}` }; }
  const since = !!gone && !kind && !id && !word && m.to - gone.to <= HOUR && balance(m, gone.from, m.to, id, word).by.size > 0;
  if (since && !st.whole) return { from: gone.from, to: m.to, title: '从上次看到现在', since, at: gone.from };
  return { from: m.since, to: m.to, title: m.since > m.from ? `${when(m.since, m.to)} 以来` : `近 ${spanName(m)}`, since };
}

/** Before the first collection there is nothing that could be counted. */
function unwritten(m) {
  const { state: is, text } = status(), from = state.snap.sources.jobs_active, why = kindOf(from.error_kind, from.error);
  return h('div', { class: 'lead outs' }, h('b', { class: 'big is-word' }, '还没有记录'), h('p', { class: 'lead-cap' }, h('small', null, `近 ${spanName(m)}`), is === 'pending' ? '正在取过去的任务' : why ? `${text}，${why}` : text));
}

/** What a search found that is no run, in words. */
function besides(m, from, to, fits) {
  const some = (x) => fits(x) && x.t >= from && x.t <= to, waves = m.strikes.filter(some).length, said = m.spoken.filter(some).length;
  return [waves && `${num(waves)} 次回收潮`, said && `${num(said)} 条消息`].filter(Boolean);
}

function lead(m, picked, gone, fits) {
  if (!fetched('jobs_active')) return unwritten(m);
  if (nobody()) return h('div', { class: 'lead outs' }, h('b', { class: 'big is-word' }, '没有填账号'), h('p', { class: 'lead-cap' }, h('small', null, '不填就分不出哪些任务是我的'), `这里只有面板自己的消息，近 ${spanName(m)} ${num(m.spoken.length)} 条`));
  const { kind, id, word } = wanted(), { from, to, title, since, at } = spanOf(m, picked, gone, wanted());
  return memo('events.lead', [m, from, to, title, since, fits], () => {
    const b = balance(m, from, to, id, word), { by } = balance(m, from, to, '', word), diff = b.now - b.was, some = KINDS.some(([k]) => b.runs[k]), still = !KINDS.some(([k]) => b.n[k]) && !b.idle.failed && !kind, notes = saidIn(m, from, to, id, word).length;
    const nobody = still && !!word && !m.runs.some((r) => goesWith(r, '', word)), found = nobody ? besides(m, from, to, fits) : [];
    return h('div', { class: classes('lead outs', b.n.start > 999 && 'is-long'), role: 'group', 'aria-label': '只看一种' },
      h('b', { class: classes('big', diff ? 'num' : 'is-word') }, diff ? signed(diff) : !still ? '持平' : !nobody ? b.now || some || besides(m, from, to, fits).length ? '没有变化' : '没有动静' : found[0] || '没有找到'),
      h('p', { class: 'lead-cap' }, h('small', null, since ? h('button', { type: 'button', class: 'e-turn', title: at ? `${join('上次看到是', when(at, m.to))}。点一下看近 ${spanName(m)}的` : '点一下只看从上次看到现在的', onclick: () => st.set({ whole: !st.whole }) }, title) : title, still ? null : '，按张数'), still ? nobody ? found[1] || (found.length ? '任务名里没有这几个字' : '任务和消息里都没有这几个字') : b.now ? `一直在用 ${num(b.now)} 张` : '没有卡在用' : ['在用 ', num(b.was), icon('arrow'), num(b.now), ' 张']),
      still ? null : KINDS.filter(([k]) => k !== 'stopped' || b.n.stopped).map(([k, text]) => h('button', { key: k, type: 'button', class: 'fact', disabled: !b.runs[k] && !(k === 'failed' && b.idle.failed) && kind !== k, 'aria-pressed': String(kind === k), onclick: flip('kind', k, at ? { from, to } : null), ...told(() => kindTip(b, k, text, kind === k)) },
        h('b', { class: classes('num', !b.runs[k] && 'is-nil') }, signed(k === 'start' ? b.n[k] : -b.n[k])), h('span', null, h('i', { class: 'e-key is-' + k }), text, k === 'failed' && b.idle.failed ? `，另有 ${num(b.idle.failed)} 个没开跑` : null))),
      notes || kind === 'said' ? h('button', { key: 'said', type: 'button', class: 'fact', 'aria-pressed': String(kind === 'said'), onclick: flip('kind', 'said', at ? { from, to } : null), ...told(() => ({ title: `消息 ${num(notes)} 条`, note: '面板自己说的话，比如数据源出错、AFS 快满、请求等了很久', foot: kind === 'said' ? '再点一下看全部' : '点一下只看这些' })) },
        h('b', { class: classes('num', !notes && 'is-nil') }, num(notes)), h('span', null, '消息')) : null);
  });
}
/* It is cards that are balanced. How many runs they belong to, and which ones never had a card, is said here. */
const kindTip = (b, k, text, on) => ({ title: `${text} ${num(b.n[k])} 张，${num(b.runs[k])} 个任务`, foot: on ? '再点一下看全部' : b.runs[k] || (k === 'failed' && b.idle.failed) ? '点一下只看这些' : null,
  note: [k === 'taken' && TAKEN, bareText(b.bare[k]) && `其中 ${bareText(b.bare[k])}`, k === 'stopped' && b.gone && `其中 ${num(b.gone)} 个已经从平台上删除`, b.idle[k] && `另有 ${num(b.idle[k])} 个没开跑就${text === '失败' ? '失败了' : '停掉了'}，没用过卡，不算在内`].filter(Boolean).join('。') || null });

/* Below it, as on 任务: the projects with their balances, what is new, what the record lacks, and the search over the words it searches. */
function bar(m, picked, gone, more) {
  const { id, word } = wanted(), { from, to, at } = spanOf(m, picked, gone, wanted()), { by } = balance(m, from, to, '', word), names = [...new Set([...by.keys(), id])].filter(Boolean).map(project).sort(bySlot);
  const why = m.ended !== null ? `历史读不出来，只有最近结束的 ${num(m.ended)} 个` : partial((m.to - m.from) / HOUR);
  if (m.none && !names.length && !why) return null;
  return h('div', { key: 'bar', class: 'e-bar' },
    names.length > 1 || id ? h('div', { class: 'e-names', role: 'group', 'aria-label': '只看一个项目' }, names.map((p) => h('button', { key: p.id, type: 'button', 'aria-pressed': String(id === p.id), onclick: flip('project', p.id, at ? { from, to } : null) },
      swatch(p.color), h('span', null, p.name), h('b', null, signed(by.get(p.id) || 0))))) : null,
    nobody() ? button('去填账号', () => go('settings', { section: 'connection' })) : why ? h('p', { class: 'e-why', title: why }, icon('warning', 'warn'), h('span', null, why)) : null,
    more ? h('button', { type: 'button', class: 'btn e-new', onclick: () => { read = null; st.set({ over: false, asked: st.asked + 1 }); } }, icon('up'), `${num(more)} 件新的`) : null,
    m.none ? null : search({ label: '找任务或消息', value: route.args.q || '', onChange: (q) => setArgs({ q: q || null }, true) }));
}

/* ---------------------------------------------------- the record and its words */

const HOURS = 44, SIDE = 126, BETWEEN = 22, AXIS = 17;          // where the hours stand, where the record begins, what lies between it and the words, and the minutes above it; in pixels of a normal window
const px = (n) => Math.round(n * unit()), wordsWide = () => Math.round(clamp(room.w * 0.37, 320 * unit(), 560 * unit()));          // as the search above them, .e-bar
const placeOf = () => [room.w - px(SIDE) - px(BETWEEN) - wordsWide(), room.h - px(AXIS)];

const dayName = (day, to) => { const n = Math.round((midnight(to) - day) / 86400); return n === 0 ? '今天' : n === 1 ? '昨天' : weekday(day); };
const ends = (l, m) => [Math.round(l.a), Math.round(Math.min(l.b, m.to))];
/** The days of the record with what is known of them and their place: [{day, span, y, h}], the newest first. */
function daysOf(s, m) {
  const out = [];
  for (const { l, y } of s.lines) {
    const d = out[out.length - 1];
    if (d && d.day === l.day) { d.span[0] = Math.round(Math.max(l.t0, m.since)); d.h += s.band; } else out.push({ day: l.day, span: ends(l, m), y, h: s.band });
  }
  return out;
}
const spanWord = (m) => m.wide > 20 * HOUR ? '一天' : m.wide > HOUR ? ` ${Math.round(m.wide / HOUR)} 小时` : '一小时';

function record(m, s, picked, gone, fits, all) {
  const u = unit(), side = px(SIDE), axis = px(AXIS), width = wordsWide(), { id, word } = wanted(), { at: cards } = levelOf(m, id, word), hit = s.lines.find((o) => o.l.t0 === st.line);
  const chosen = ([from, to]) => !!picked && !picked.what && picked.from === from && picked.to === to, pick = (span, el) => chosen(span) ? shut() : open(...span, null, el);
  return [
    hit ? h('i', { key: 'at', class: 'e-at', style: { top: hit.y + axis + 'px' } }) : null,
    h('div', { key: 'axis', class: 'e-axis', 'aria-hidden': 'true' }, h('span', { key: 'had', style: { right: room.w - side + 10 * u + 'px' } }, '整点在用'),
      s.step ? h('span', { key: 'full', title: s.over ? `有 ${num(s.over)} 格更高，画到顶为止` : null, style: { right: room.w - side - s.W + 'px' } }, `满格 ${num(s.full)} 张`) : null,
      ticksOf(m).filter(([f]) => Math.abs(f * s.W - s.pen) > 38 * u && !(s.step && f * s.W > s.W - 92 * u)).map(([f, text]) => h('span', { key: f, class: 'is-tick', style: { left: side + f * s.W + 'px' } }, text)), h('b', { key: 'pen', class: 'is-tick', style: { left: side + clamp(s.pen, 12 * u, s.W - 10 * u) + 'px' } }, '现在')),
    h('div', { key: 'days', class: 'e-days', role: 'group', 'aria-label': '选一天', onkeydown: step }, daysOf(s, m).map(({ day, span, y, h: high }, i) => h('button', { key: day, type: 'button', tabindex: i ? -1 : 0, disabled: span[0] >= span[1], 'aria-pressed': String(chosen(span)), style: { top: y + axis + 'px' }, onclick: (e) => pick(span, e.currentTarget) },
      h('b', null, dayName(day, m.to)), high > 34 * u ? h('span', null, monthDay(day)) : null))),
    h('div', { key: 'hours', class: 'e-hours', role: 'group', 'aria-label': '选一段时间', onkeydown: step, style: { left: px(HOURS) + 'px', width: side - px(HOURS) - px(6) + 'px' } }, s.lines.map((o, i) => h('button', { key: o.l.t0, type: 'button', tabindex: i ? -1 : 0, class: classes(o.l.quiet && 'is-quiet'),
      disabled: o.l.t1 <= m.since, 'aria-pressed': String(chosen(ends(o.l, m))), 'aria-label': `${stamp(o.l.t0)} 至 ${clock(o.l.t1)}` + (o.l.t0 >= m.since ? `，${clock(o.l.t0)} 在用 ${num(cards(o.l.t0))} 张` : ''), style: { top: o.y + axis + 'px' }, onclick: (e) => pick(ends(o.l, m), e.currentTarget) },
      h('span', null, clock(o.l.t0)), o.l.t0 >= m.since ? h('b', { class: cards(o.l.t0) ? null : 'is-nil' }, num(cards(o.l.t0))) : null))),
    h('div', { key: 'trace', class: 'e-trace', style: { left: side + 'px', top: axis + 'px', width: s.W + 'px', height: s.H + 'px' } },
      h(Bursts, { label: memo('events.sentence', [m], () => sentence(m)), sheet: s, words: ['开跑', '结束', '上开跑，下结束'], at: hit ? hit.l.t0 : null, region: !picked || (picked.what === 'wave' && m.strikes.some((w) => within(w, picked))) ? null : [picked.from, picked.to], strength: strengthOf(picked, fits), figure: figureOf(fits), selected: route.args.job ? memo('events.shown', [m, route.args.job], () => (m.runs.find(isShown) || {}).key || null) : null,
        tip: (x) => runTip(x.r, m.to), strikeTip: waveTip, timeTip: (t) => timeTip(m, t, cards), spanTip: (from, to) => spanTip(m, from, to), onOpen: (x, el) => openRun(x.r, el), onLine: (l) => { if (l.t1 > m.since) pick(ends(l, m)); },
        onStrike: (w) => open(...lasted(w), 'wave'), onStretch: (from, to) => open(from, Math.max(to, from + 60)) })),
    h('div', { key: 'words', class: 'e-words', style: { width: width + 'px' }, onkeydown: picked ? null : step },
      picked ? opened(m, picked, fits) : memo('events.words', [m, s, fits, all, gone && gone.from, width, route.args.job], () => story(m, s, gone, fits, all, width))),
  ];
}
/* Where the lines from top to bottom are, and what they say: [part of a band, text]. */
const TICKS = { 1: [1, 2, 3, 4, 5].map((k) => [k / 6, `${k * 10} 分`]), 2: [[1 / 4, '30 分'], [1 / 2, '1 小时'], [3 / 4, '1.5 小时']], 3: [1, 2].map((k) => [k / 3, `${k} 小时`]), 6: [1, 2, 3, 4, 5].map((k) => [k / 6, `${k} 小时`]), 12: [1, 2, 3, 4, 5].map((k) => [k / 6, `${k * 2} 小时`]), 24: [1, 2, 3, 4, 5].map((k) => [k / 6, `${k * 4}:00`]) };
const ticksOf = (m) => TICKS[[1, 2, 3, 6, 12, 24].find((n) => n * HOUR > m.wide - HOUR)] || TICKS[24];

/* What is not asked for, or lies outside the stretch that is open, steps back; what is pointed at in the words stands out. */
const BACK = 0.16, ASIDE = 0.32;
const partly = (w, fits) => fits(w) || w.list.some(fits);
function strengthOf(picked, fits) {
  const { hot } = st, what = picked && picked.what;
  return (x, alone) => {
    const w = x.cells ? x : x.strike;
    if (hot && !alone && hot.has(x.key)) return 1;
    if (x.cells && !alone ? !partly(x, fits) : !fits(x)) return BACK;
    if (picked && !(w ? within(w, picked) : x.t >= picked.from && x.t <= picked.to)) return BACK;
    if (what && (what === 'wave' ? !w : !!w || sortOf(x) !== what)) return BACK;
    return hot && !(w && hot.has(w.key)) ? ASIDE : 1;
  };
}
/* Of what a wave took from me only the part that is asked for is counted beside it. */
const figureOf = (fits) => (w) => { const n = w.list.every(fits) ? 0 : sum(w.list.filter(fits), cardsOf); return n ? signed(-n) : w.n; };

/* The arrow keys go from line to line, and from entry to entry. While a stretch is open they open the next one. */
function step(e) {
  const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key], list = [...e.currentTarget.querySelectorAll('button:not(:disabled)')], next = d && list[list.indexOf(document.activeElement) + d];
  if (!next) return;
  e.preventDefault();
  next.focus();
  if (isOpen() && e.currentTarget.matches('.e-hours')) next.click();
}

/* ----------------------------------------------------------- a line for a band */

const TEXT = 13, SMALL = 12;       // the size of the words, and of the figures of the projects
const measured = new Map();
let gauge = null;
/** How wide a text is, in pixels of a normal window. All figures are as wide as a 0. */
function wideOf(text, weight = 400, size = TEXT) {
  const key = weight + ' ' + size + ' ' + String(text).replace(/\d/g, '0');
  if (!measured.has(key)) {
    if (measured.size > 4000) measured.clear();
    gauge = gauge || document.createElement('canvas').getContext('2d');
    gauge.font = `${weight} ${size}px ${tone('--font')}`;
    measured.set(key, gauge.measureText(key.slice(7)).width);
  }
  return measured.get(key);
}
const APART = 4, SIGN = 19, LEAST = 90;       // between two entries, a sign before its word, and the least a name that is cut in the middle needs
const signOf = (e) => e.what === 'wave' ? icon('flag') : e.what === 'late' ? null : e.list[0].level ? levelIcon(e.list[0].level) : e.what === 'taken' || isFailed(e.what) ? icon(lookOf(e.what)) : null;
const between = (word, n) => word && n && !/，$/.test(word) ? ' ' : '';
/* As wide as .e-entry of css/p-events.css makes it. */
const spaceOf = (e, f, first) => 12 + (first || signOf(e) ? SIGN : 0) + wideOf(f.word + between(f.word, f.n), f.n ? 400 : 500) + (f.n ? wideOf(f.n, 500) : 0) + (f.runs ? sum(f.runs, ({ r }) => 21 + (f.cut ? Math.min(LEAST, wideOf(titleOf(r))) : wideOf(titleOf(r)))) : 0) +
  (f.more ? (f.runs ? 0 : 8) + wideOf(f.more) : 0) + (f.by ? sum(f.by, (p) => 20 + wideOf(num(p.n), 400, SMALL)) : 0);
const restText = (n) => `还有 ${num(n)} 件`, FOLD = 6, LAST = 10;

/**
 * Which form every entry of a line takes so that all of them fit into `width`: [{e, f}], how many single events are left for the last word,
 * `rest`, and whether it succeeded, `fits`. The projects go first, then the names, then the words from the last on; what failed is left out
 * at the very last, and the heaviest entry never. `most`: how much may be given up, see formsOf.
 */
function fitted(list, width, most) {
  const at = list.map(() => 0), gone = new Set(), w = (i) => (list[i].w[at[i]] = list[i].w[at[i]] || spaceOf(list[i].e, list[i].forms[at[i]], !i));
  const rest = () => sum([...gone], (i) => list[i].e.list.length), need = () => list.reduce((n, x, i) => gone.has(i) ? n : n + w(i) + APART, gone.size ? 12 + wideOf(restText(rest())) : -APART);
  for (let cost = 1; cost <= most; cost++) {
    for (let i = list.length - 1; i >= 0 && need() > width; i--) {
      if (cost === FOLD) { if (!['wave', 'failed', 'never', 'said'].includes(list[i].e.what) && gone.size < list.length - 1) gone.add(i); continue; }
      if (cost === LAST) { if (i && gone.size < list.length - 1) gone.add(i); continue; }
      const k = list[i].forms.findIndex((f, j) => j > at[i] && f.cost === cost);
      if (k > 0) at[i] = k;
    }
  }
  // What is left goes back to them, the first one first.
  for (let i = 0; i < list.length; i++) if (!gone.has(i)) for (let k = 0, was = at[i]; k < was; k++) { at[i] = k; if (need() <= width) break; at[i] = was; }
  return { line: list.map((x, i) => gone.has(i) ? null : { e: x.e, f: x.forms[at[i]], full: at[i] === 0 }).filter(Boolean), rest: rest(), fits: need() <= width };
}

/** The words beside the record: one line for every band in which something happened, and one word for all in which nothing did. */
function story(m, s, gone, fits, all, width) {
  const u = s.u, axis = px(AXIS), out = [], some = fits !== every, left = gone && s.lines.find(({ l }) => gone.from >= l.t0 && gone.from < l.t1), y = (o) => o.y + axis;
  // The moment of the last visit has its name at the end of the line that is drawn there, and the words of that hour keep clear of it. Where
  // there is no room for both it gets shorter: [name, what it keeps clear, how much the words may give up for it].
  const at = left ? when(gone.from, m.to) : '', names = [8, 9].flatMap((most) => [`上次看到这里，${at}`, join('上次看到', at)].slice(width < 400 * u ? 1 : 0).flatMap((text) => [[text, 34, most], [text, 18, most]])).concat([[at, 18, LAST]]);
  let name = names[0][0];
  for (const o of s.lines) {
    const { l } = o, list = entriesOf(l, fits, all).map((e) => ({ e, forms: formsOf(e, m, some), w: [] }));
    if (!list.length) continue;
    let place = 0, laid = null;
    for (const [text, clear, most] of o === left ? names : [['', 0, LAST]]) {
      place = width - (text ? wideOf(text, 500, SMALL) + clear : 0) * u;
      laid = fitted(list, place / u + 6, most);
      if (text) name = text;
      if (laid.fits) break;
    }
    const { line, rest } = laid, first = !out.length;
    out.push(h('ul', { key: l.t0, style: { top: y(o) + 'px', width: place + 6 * u + 'px' } }, line.map(({ e, f, full }, i) => h('li', { key: e.id, class: f.cut || e.what === 'said' ? 'is-cut' : null }, entry(m, l, e, f, full, first && !i))),
      rest ? h('li', { key: 'rest' }, h('button', { type: 'button', class: 'e-entry is-rest', tabindex: -1, 'data-id': l.t0 + 'rest', onclick: (ev) => open(...ends(l, m), null, ev.currentTarget) }, restText(rest))) : null));
  }
  if (!out.length) out.push(h('p', { key: 'nothing', class: 'e-quiet', style: { top: y(s.lines[0]) + 'px' } }, all ? '没有符合的' : '没有要紧的'));
  for (let i = 0; i < s.lines.length; i++) {
    const a = s.lines[i], n = s.lines.slice(i).findIndex((o) => !o.l.quiet || o.l.t1 <= m.since), k = n < 0 ? s.lines.length : i + n;
    if (k - i > 1) { const b = s.lines[k - 1]; out.push(h('p', { key: 'quiet' + a.l.t0, class: 'e-quiet', style: { top: (y(a) + y(b)) / 2 + 'px' } }, `${spanLong(ends(a.l, m)[1] - ends(b.l, m)[0])}没有动静`)); }
    i = Math.max(i, k - 1);
  }
  const before = s.lines.find((o) => o.l.t1 <= m.since);
  if (before) out.push(h('p', { key: 'before', class: 'e-quiet', style: { top: y(before) + 'px' } }, `${when(m.since, m.to)} 以前没有记录`));
  if (left) out.push(h('i', { key: 'line', class: 'e-line', style: { top: y(left) + s.band - 1 + 'px' } }), h('button', { key: 'left', type: 'button', class: 'e-left', 'data-id': 'left', title: name.startsWith('上次看到这里') ? null : `上次看到这里，${at}`, style: { top: y(left) + 'px' }, onclick: (e) => open(gone.from, gone.to, null, e.currentTarget) }, name));
  return out;
}

/** One entry in one of its forms. A single run or a message about one opens that run, everything else its stretch. */
function entry(m, l, e, f, full, first) {
  const [wave, second] = e.strikes, alone = !wave && e.list.length === 1 ? e.list[0] : null, hot = keysOf(m, [...e.list, ...e.strikes]);
  const lead = (ev) => alone && alone.r ? openRun(alone.r, ev.currentTarget) : open(...(wave && !second ? lasted(wave) : ends(l, m)), e.what === 'bare' ? null : e.what, ev.currentTarget);
  return h('button', { type: 'button', class: classes('e-entry', 'is-' + lookOf(e.what)), tabindex: first ? 0 : -1, 'data-id': l.t0 + e.id, 'aria-current': alone && alone.r && isShown(alone.r) ? 'true' : null, title: full ? null : textOf(formsOf(e, m)[0]), onclick: lead,
    onpointerenter: () => st.set({ hot }), onpointerleave: () => st.set({ hot: null }), onfocus: (ev) => { if (ev.currentTarget.matches(':focus-visible')) st.set({ hot }); }, onblur: () => st.set({ hot: null }) },
    signOf(e), f.n ? h('span', null, f.word + between(f.word, f.n), h('b', null, f.n)) : h('b', null, f.word), f.runs ? f.runs.map(({ r }) => h('span', { class: 'e-name' }, swatch(project(r.project).color), f.cut ? longName(titleOf(r)) : titleOf(r))) : null,
    f.more ? h('span', { class: 'e-more' }, f.more) : null, f.by ? h('span', { class: 'e-by' }, splits(f.by)) : null);
}
const splits = (by) => by.map((p) => [swatch(p.color), h('span', null, num(p.n))]);
const textOf = (f) => f.word + between(f.word, f.n) + (f.n || '') + (f.runs ? ' ' + f.runs.map(({ r }) => titleOf(r)).join('，') : '') + (f.more ? (f.runs ? '' : '，') + f.more : '') + (f.by ? '：' + f.by.map((p) => `${p.name} ${num(p.n)}`).join('，') : '');
/** The marks on the record that are spoken of: moments and waves themselves, or those of the run that a message is about. Null when there are none. */
function keysOf(m, list) {
  const keys = list.flatMap((x) => x.key ? [x.key] : x.r ? [x.r.key + ' start', x.r.key + ' end'] : []).filter((k) => m.marks.has(k));
  return keys.length ? new Set(keys) : null;
}
/* The stretch of a wave, the same as other pages lead to. */
const lasted = (w) => [Math.floor(w.t), Math.ceil(Math.max(w.t_end, w.t + 60))];

/* ---------------------------------------------------------- few events: a list */

const LANE = 7, BAR = 5, LANES = 24;        // a card in the lines beside the list, in pixels of a normal window, and how many of them are drawn at most
/**
 * The runs as lines beside their events, one cell wide for every card: a line begins at the row in which the run started and ends at the
 * one in which it ended, or goes on to the top. {width, bars: [{r, x, w, y, h, end}]}, null where they would be too many.
 */
function lanesOf(m, rows, high) {
  const at = new Map(rows.map((x, i) => [x.key, i])), until = [], bars = [];
  for (const r of m.runs.filter((r) => r.gpus > 0 && isNum(r.started) && r.started <= m.to && !(isNum(r.ended) && r.ended <= m.since)).sort((a, b) => a.started - b.started)) {
    const n = r.gpus, top = at.get(r.key + ' end'), foot = at.get(r.key + ' start');
    let c = 0;
    while (until.slice(c, c + n).some((t) => t > r.started)) c++;
    for (let k = c; k < c + n; k++) until[k] = isNum(r.ended) ? r.ended : Infinity;
    const y = top === undefined ? 0 : (top + 0.5) * high, end = foot === undefined ? rows.length * high : (foot + 0.5) * high;
    bars.push({ r, x: px(c * LANE), w: px(n * LANE) - px(LANE - BAR), y, h: Math.max(px(3), end - y), end: top === undefined ? '' : outcomeOf(r) });
  }
  return until.length > LANES ? null : { width: px(until.length * LANE), bars };
}

let shown = '';
/** With few cards every event has a line of its own: when, what, which run, and what is to be said about it. What is not asked for, or lies
 *  outside the stretch that is open, steps back, and the list goes once to what is left. */
function log(m, gone, fits, picked) {
  const rows = [...m.moments, ...m.spoken, ...(gone ? [{ key: 'left', t: gone.from, gone }] : [])].sort((a, b) => b.t - a.t), high = Math.floor(clamp((room.h - px(AXIS)) / rows.length, 25 * unit(), 32 * unit())), lanes = lanesOf(m, rows, high);
  const inside = picked ? during(picked) : every, off = (x) => !fits(x) || !inside(x), lit = new Set(rows.filter((x) => x.r && !off(x)).map((x) => x.r.key)), first = rows.find((x) => x.r), days = [], said = new Set();
  for (const x of rows) { const day = midnight(x.t), d = days[days.length - 1]; if (d && d.day === day) d.list.push(x); else days.push({ day, list: [x] }); }
  const asked = [picked && picked.from, picked && picked.to, ...Object.values(wanted())].join();
  if (asked !== shown && (picked || fits !== every)) after(() => goThere(!!picked));
  shown = asked;
  // Pointing at an event lights the line of its run, and the other end of it.
  const light = (e) => { const box = e.currentTarget, el = e.type === 'pointerleave' ? null : e.target.closest('[data-run]'), key = el ? el.dataset.run : ''; if ((box.dataset.on || '') === key) return; box.dataset.on = key; for (const x of box.querySelectorAll('[data-run]')) x.toggleAttribute('data-hot', !!key && x.dataset.run === key); };
  return [h('div', { key: 'axis', class: 'e-axis', 'aria-hidden': 'true' }, lanes ? h('span', { style: { left: '13.8rem' } }, '在用') : null), h('div', { key: 'log', class: 'e-log', 'data-scroll': true, 'data-fade': true, style: { '--row': high + 'px', '--lanes': (lanes ? lanes.width : 0) + 'px', '--kind': m.spoken.length ? '11.6rem' : null }, onpointerover: light, onpointerleave: light },
    h('div', { class: 'e-rows', onkeydown: step },
      lanes ? h('div', { key: 'lanes', class: 'e-lanes', style: { height: rows.length * high + 'px' } }, lanes.bars.map((b) => h('i', { key: b.r.key, 'data-run': b.r.key, class: classes(b.end && 'is-over is-' + b.end, !lit.has(b.r.key) && (picked || fits !== every) && 'is-off'), style: { left: b.x + 'px', top: b.y + 'px', width: b.w + 'px', height: b.h + 'px', '--c': project(b.r.project).color }, onclick: (e) => openRun(b.r, e.currentTarget), ...told(() => runTip(b.r, m.to)) }))) : null,
      days.map(({ day, list }) => h('section', { key: day }, h('p', { class: 'e-day' }, h('b', null, dayName(day, m.to)), monthDay(day)),
        h('div', null, list.map((x) => x.gone ? h('p', { key: 'left', class: 'e-since' }, `上次看到这里，${when(x.t, m.to)}`) : event(m, x, off(x), x === first, afterThat(m, x, said))))))))];
}
/** Moves the list to what is asked for: a stretch into the middle, or its beginning to the top where it is longer than the place. */
function goThere(whole) {
  const box = document.querySelector('.e-log'), list = box ? box.querySelectorAll('.e-event:not(.is-off)') : [];
  if (!list.length) return;
  const o = box.getBoundingClientRect(), a = list[0].getBoundingClientRect(), b = list[list.length - 1].getBoundingClientRect();
  if (a.top < o.top || (whole ? Math.min(b.bottom, a.top + o.height) : a.bottom) > o.bottom) box.scrollTop = Math.round((box.scrollTop + Math.min(a.top - o.top, (a.top + b.bottom - o.top - o.bottom) / 2)) / a.height) * a.height;
}
/** What came after an event, in words. That a run was started again is told once, beside the last end before it: there can be many under one name. */
function afterThat(m, x, said) {
  if (x.kind === 'start') return isActive(x.r) ? '还在跑' : '';
  if (x.kind !== 'taken' && x.kind !== 'failed') return '';
  const { run, text } = afterwards(x.r, m.runs);
  if (run && said.has(run)) return '';
  said.add(run);
  return text;
}
const SIGNS = { start: 'fresh', done: 'done', taken: 'taken', failed: 'failed', stopped: 'stopped' };
/** A message about a run without the name it begins with: that stands before it. */
function bodyOf({ body, r }) {
  let text = body || '';
  for (const name of [titleOf(r), `（${r.name}）`, r.name]) if (text.startsWith(name)) text = text.slice(name.length);
  return text.replace(/^[\s，：:]+/, '') || body;
}
/** One event: a run opens as everywhere, a message that is about none says all it has to say here. */
function event(m, x, off, tab, then) {
  const { r } = x, kind = x.kind in WORD ? x.kind : whatOf(x), message = !x.key, start = [h('time', null, clock(x.t)), h('i', null)];
  if (!r) return h('div', { key: x.id, class: classes('e-event', 'is-' + kind, off && 'is-off') }, h('div', null, start, h('span', { class: 'e-said', title: x.body }, h('span', { class: 'e-kind' }, levelIcon(x.level), x.title), h('span', null, x.body))));
  const note = message && kind !== 'late', text = note ? bodyOf(x) : message ? sinceThen(x) : cardsIn(x) + course(x);
  return h('div', { key: x.key || x.id, class: classes('e-event', 'is-' + kind, off && 'is-off'), 'data-run': r.key },
    h('button', { type: 'button', tabindex: tab ? 0 : -1, 'data-id': x.key || x.id, 'aria-current': isShown(r) ? 'true' : null, onclick: (e) => openRun(r, e.currentTarget) }, start,
      h('span', { class: 'e-kind' }, message ? kind === 'late' ? icon('queued') : levelIcon(x.level) : icon(SIGNS[kind]), note ? x.title : kind === 'late' ? m.late : wordOf(x)),
      h('span', { class: 'e-name' }, swatch(project(r.project).color), longName(titleOf(r))), note ? h('span', { class: 'e-note', title: x.body }, text) : [h('span', null, text), h('span', null, then)]));
}

/* ------------------------------------------------------- a stretch that is open */

/** The name of the stretch, what leads on from it, and the way back. */
const heading = (m, { from, to, wave: w }) => h('header', { key: 'head' }, h('h3', null, w ? [icon('flag'), `${clusterShort(w.cluster)} 收回 ${num(w.gpus)} 张`] : spanText(m, from, to)),
  h('button', { type: 'button', class: 'btn is-quiet', title: '回放', onclick: () => go('replay', { at: Math.round(w ? w.t : from) }) }, icon('replay'), h('span', null, '回放')),
  h('button', { type: 'button', class: 'btn is-quiet', title: '时间线', onclick: () => go('timeline', { from, to }) }, icon('timeline'), h('span', null, '时间线')),
  h('button', { type: 'button', class: 'icon-btn', 'aria-label': '关闭', onclick: shut }, icon('close')));

/** The single events of a stretch, joined as in the words beside the record: a wave, messages, and what became of the runs. */
function opened(m, picked, fits) {
  const { from, to, what, wave: w } = picked, inside = (x) => during(picked)(x) && fits(x), loose = m.moments.filter((x) => !x.strike && inside(x)).reverse(), spoken = m.spoken.filter(inside).reverse();
  const groups = [...m.strikes.filter((w) => within(w, picked) && partly(w, fits)).reverse().map((w) => ({ what: 'wave', w, list: w.list.filter(fits).reverse() })), ...WEIGHT.slice(1).map((k) => ({ what: k, list: [...spoken.filter((x) => whatOf(x) === k), ...loose.filter((x) => sortOf(x) === k)] }))].filter((g) => g.w || g.list.length);
  const days = midnight(from) !== midnight(Math.min(to, m.to) - 1);
  const shown = groups.filter((g) => !what || g.what === what), rest = sum(groups, (g) => g.list.length) - sum(shown, (g) => g.list.length);
  return h('div', { key: 'open', class: 'e-open', tabindex: '-1' }, heading(m, picked),
    h('div', { key: 'list', class: 'e-list', 'data-scroll': true, 'data-fade': true },
      shown.length ? shown.map((g) => group(m, g, days, w)) : h('p', { class: 'e-none' }, w && !w.mine ? `${timeOf(w, m)}，没有我的` : fits === every ? '这段时间没有动静' : '没有符合的'),
      rest ? h('button', { type: 'button', class: 'e-all', onclick: () => setArgs({ from: Math.round(from), to: Math.round(to), what: null }, true) }, `这段时间还有 ${num(rest)} 件`) : null));
}

/* Where midnight lies in the stretch, the day stands above its events, as it does beside the record; a wave says it in its title. */
function group(m, { what, w, list }, days, alone) {
  const then = what === 'wave' || what === 'taken' || isFailed(what) ? new Map(list.map((x) => [x, afterwards(x.r, m.runs)])) : null, came = then && !isFailed(what) ? [...then.values()] : [];
  const cardsNow = (some) => Math.min(sum(list, cardsOf), sum([...new Set(came.filter((n) => n.run && some(n)).map((n) => n.run))], (r) => r.gpus || 0)), again = cardsNow((n) => n.runs), waits = cardsNow((n) => !n.runs && isActive(n.run));
  const title = w ? `${alone ? timeOf(w, m) : `${days ? when(w.t, m.to) : clock(w.t)} ${clusterShort(w.cluster)} 收回 ${num(w.gpus)} 张`}，${w.gpus === w.mine ? '全是我的' : `我的 ${num(w.mine)} 张`}` : what === 'said' || what === 'note' ? `消息 ${num(list.length)} 条` : what === 'late' ? `${m.late}的 ${num(list.length)} 个` : `${WORD[what]} ${howMany(what, list)}`;
  const one = (x) => !x.r || what === 'said' || what === 'note' ? message(x) : what === 'late' ? row(m, x, waited(m, x), { short: sinceThen(x) }) : row(m, x, (x.kind === 'stopped' && wordOf(x) !== WORD.stopped ? wordOf(x) + '，' : '') + cardsIn(x) + course(x), then ? then.get(x) : undefined);
  const day = (x) => h('li', { key: 'before ' + (x.key || x.id), class: 'e-when' }, h('p', null, h('b', null, dayName(midnight(x.t), m.to)), monthDay(x.t)));
  const bare = [0, 1].map((k) => list.filter((x) => x.r && x.key && !x.n && isSlice(x.r) === !!k).length), others = !isFailed(what) && sum(list, cardsOf) ? bareText(bare) : '';
  const sign = alone ? null : what === 'wave' ? icon('flag') : what === 'late' ? icon('queued') : what === 'taken' || isFailed(what) ? icon(lookOf(what)) : null;
  return h('section', { key: w ? w.key : what, class: 'is-' + lookOf(what) }, h('h4', null, sign, h('b', null, title), h('span', null, [again && `${num(again)} 张又开跑`, waits && `${num(waits)} 张又在排队`, others && `另有 ${others}`].filter(Boolean).join('，'))),
    h('ul', { class: then || what === 'late' ? 'has-then' : null }, list.slice(0, st.most).flatMap((x, i) => days && !w && (!i || midnight(list[i - 1].t) !== midnight(x.t)) ? [day(x), one(x)] : [one(x)])),
    list.length > st.most ? h('button', { type: 'button', class: 'e-all', onclick: () => st.set({ most: st.most + 4 * MOST }) }, `还有 ${num(list.length - st.most)} 个`) : null);
}
/** How long a request has waited in all, and what became of it. */
const waited = (m, { t, r }) => lasting('等了', (r.started ?? (isActive(r) ? m.to : r.ended ?? t)) - r.created);
const sinceThen = ({ t, r }) => isNum(r.started) ? `${r.started - t < 86400 ? clock(r.started) : monthDay(r.started)} 开跑` : isActive(r) ? '还在等' : '没有开跑';
/* Its words are text and nothing else, whatever is in them. */
const message = (x) => h('li', { key: x.id, class: 'e-text' }, h('div', null, h('time', null, clock(x.t)), levelIcon(x.level), h('b', null, x.title), x.body ? h('p', null, x.body) : null));
/** One run with what is to be said about it, and what came afterwards. */
function row(m, x, text, then) {
  const hot = keysOf(m, [x]);
  return h('li', { key: x.key || x.id, class: 'e-run' }, h('button', { type: 'button', 'aria-current': isShown(x.r) ? 'true' : null, onclick: (e) => openRun(x.r, e.currentTarget), onpointerenter: () => st.set({ hot }), onpointerleave: () => st.set({ hot: null }) },
    h('time', null, clock(x.t)), swatch(project(x.r.project).color), h('b', null, longName(titleOf(x.r))), h('span', null, text), !then ? null : h('span', { title: then.text === then.short ? null : then.text }, then.short)));
}

/* ------------------------------------------------------- tooltips and the table */

const timeTip = (m, t, cards) => ({ title: `${when(t, m.to)} 在用 ${num(cards(t))} 张`, at: t, foot: `点开看这${spanWord(m)}` });
function spanTip(m, from, to) {
  const { was, now: is, n } = balance(m, from, to, '', '');
  return { title: spanText(m, from, to), note: spanLong(to - from), at: from, rows: [{ name: '在用', value: `${num(was)} → ${num(is)} 张` }, ...KINDS.filter(([k]) => n[k]).map(([k, word]) => ({ color: `var(${COLOR[k]})`, shape: k, name: word, value: num(n[k]) + ' 张' }))] };
}

function sentence(m) {
  const { n } = balance(m, m.since, m.to, '', ''), top = m.strikes.reduce((x, w) => !x || w.gpus > x.gpus ? w : x, null);
  return `近 ${spanName(m)}${KINDS.filter(([k]) => n[k]).map(([k, word]) => `${word} ${num(n[k])} 张`).join('，') || '没有动静'}` + (top ? `，${num(m.strikes.length)} 次回收潮，${join('最大的一次在', when(top.t, m.to))}，${clusterShort(top.cluster)} 收回 ${num(top.gpus)} 张` : '');
}

/** The single events as a table: of the stretch that is open, and only what is asked for. */
function tableOf(m, picked, fits) {
  const some = (x) => fits(x) && (!picked || (x.t >= picked.from && x.t <= picked.to));
  return { head: ['时间', '事情', '任务', '任务名', '项目', '集群', { text: '卡', num: true }, '回收潮'],
    rows: [...m.moments.filter(some).map((x) => [x.t, wordOf(x), x.name, x.r.name, project(x.project).name, x.r.cluster, x.n || (isSlice(x.r) ? 'MIG' : 0), x.strike ? stamp(x.strike.t) : '']), ...m.spoken.filter(some).map((x) => [x.t, x.title, x.body, x.job || '', '', '', '', ''])]
      .sort((a, b) => b[0] - a[0]).map(([t, ...rest]) => [stamp(t), ...rest]) };
}
