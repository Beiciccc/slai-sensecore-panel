/* My cards: what the sampling knows about each of them, joined with the jobs that run now. */

import { state, use } from './data.js';
import { clock, isNum, now, spanMin, when } from './format.js';
import { bySlot, project } from './names.js';
import { endOf, isActive, isRunning, keyOf, rowsOf, titleOf, upToDate } from './runs.js';

/* What a card does, in a word and in a sign. A card that does not compute either has nothing loaded or holds memory all the same; for
 * a quarter of an hour after its start that is no idleness yet: the program loads what it needs. */
export const STATES = { ok: '在算', new: '刚开跑', idle: '空着', stall: '占着显存', none: '还没采样' };
export const SIGNS = { ok: 'running', new: 'fresh', idle: 'ring', stall: 'halt', none: 'none' };
/** For how long a card has not computed. Where the readings begin with it nobody knows how long before that it did not. */
export const stillFor = (c) => (c.longer ? '至少 ' : '') + spanMin(c.idleMin);
/** The same as a sentence, with the moment it began: 昨天 18:54 起，12 小时没在算. */
export const restText = (c) => (c.longer ? '至少 ' : when(c.since) + ' 起，') + spanMin(c.idleMin) + '没在算';
/** Which card of its run it is, "" when it is the only one. With several containers each of them counts its own from one. */
export const nthOf = (c) => { const box = (c.of && c.of.nodes > 1 && /(worker-\d+|master-\d+)$/.exec(c.worker || '')) || null; return c.gpus > 1 ? `${box ? box[1] + ' 的' : ''}第 ${c.gpu + 1} 张，共 ${c.gpus} 张` : ''; };
const NEAR = 6;                               // hours of the answer that says what the cards do now
const cache = new Map();                      // the answers and what was made of them, for every span that is looked at

/* The brightness of a card says how hard it works. Where nothing can be measured at all (no sampling on this computer, or none
 * that can be read) it says how long the card has run: half of the ramp is about four hours, all of it a day. A card that has just
 * started is not as dark as the ground: it is there. */
const BY_WORK = { blind: false, ramp: ['--u', 4], shade: (x) => x.util === null || x.state === 'new' ? null : x.util / 100 };
const BY_AGE = { blind: true, ramp: ['--m', 4], shade: (x) => shadeOfAge(x.age) };
export const shadeOfAge = (hours) => isNum(hours) ? 0.12 + 0.88 * Math.min(1, Math.log2(1 + Math.max(0, hours)) / Math.log2(25)) : null;

/** What the figures of a card say: working, empty, or holding memory without working. */
function judge(util, mem, lim) {
  let last = -1, first = -1, n = 0;
  for (let i = util.length - 1; i >= 0; i--) {
    if (!isNum(util[i])) continue;                // not measured: that says nothing
    if (last < 0) last = i;
    if (util[i] >= lim.low_util_pct) break;
    first = i;
    n++;
  }
  if (last < 0) return ['none', 0];
  if (n < lim.idle_streak) return ['ok', 0];
  return [mem && isNum(mem[last]) && mem[last] < lim.idle_mem_pct ? 'idle' : 'stall', util.length - first, first === util.findIndex(isNum)];
}

export const limits = (s) => Object.assign({ low_util_pct: 5, idle_mem_pct: 10, idle_streak: 2, settle_seconds: 900 }, s.gpu && s.gpu.thresholds);
const EACH = 300;                             // seconds from one reading to the next, as the backend takes them when nobody changed it

/**
 * Which of these readings (in per cent, or null) lie in a time in which the card did not compute, by the rule of the notices: one low
 * reading alone is a pause of the program, and what is low right after the start is the program loading. The first value is that of
 * the time `from`, each stands for `step` seconds; `started` is when the run began, `each` how far the readings of a card lie apart.
 */
export function restsOf(values, from, step, started, each = EACH) {
  const lim = limits(state.snap), fresh = (state.snap.gpu && state.snap.gpu.fresh_seconds) || 900, out = new Array(values.length).fill(false), least = Math.max(1, Math.ceil(lim.idle_streak * Math.min(1, each / Math.max(step, 1)) - 0.01)), settled = isNum(started) ? started + lim.settle_seconds : -Infinity;
  let first = -1, last = -1, n = 0;
  const close = () => { if (n >= least) for (let i = first; i <= last; i++) out[i] = true; first = -1; n = 0; };
  for (let i = 0; i < values.length; i++) {
    if (!isNum(values[i])) continue;
    if (n && i - last > 1 && (i - last) * step > fresh) close();   // what was before a long gap says nothing about now
    if (values[i] >= lim.low_util_pct || from + i * step < settled) { close(); continue; }
    if (first < 0) first = i;
    last = i;
    n++;
  }
  close();
  return out;
}

function lastOf(list, from) {
  for (let i = list.length - 1; i >= Math.max(0, from); i--) if (isNum(list[i])) return list[i];
  return null;
}

/**
 * {list, step, from, n, pending, error, blind, ramp, shade(card)}: one entry per card in use, whether it was sampled or not:
 * {key, run, job, title, project, cluster, quota, worker, gpu, gpus, started, age (hours), util, mem, temp, power, state, idleMin, longer, hist: {util, mem},
 *  rests: which of these readings lie in a time without work, missed: {kind, t, text} when its container could not be read the last time, read: when
 *  it was read last, or null, was: the utilization then, when that is too long ago to be shown as the present, got: what else its container
 *  reported then, {at, used, total: of its memory in GiB, limit: of its power in W, procs: how many programs use it}, or null, of}
 * `ramp` and `shade` give a card its colour; `blind` is true when that is its age, because there are no readings.
 * With `more` the history has the courses of temp and power as well, where the answer brings them.
 */
export function cards(hours = NEAR, more = false) {
  const now = use('/api/gpu/matrix', { hours: NEAR }, { every: 60, slot: 'cards now' }), a = hours <= NEAR && !more ? now : use('/api/gpu/matrix', more ? { hours, more: 1 } : { hours }, { every: 120, slot: 'cards then' }), s = state.snap, id = a === now ? '' : hours + (more ? '+' : '');
  const full = use('/api/gpu', {}, { every: 60, slot: 'cards full' }).data;
  let made = cache.get(id);
  if (!made || made.near !== now.data || made.far !== a.data || made.full !== full || made.snap !== s) cache.set(id, made = { near: now.data, far: a.data, full, snap: s, out: join(now.data, a.data, s, reported(full)) });
  const blind = made.out.list.length > 0 && !!((s.gpu && s.gpu.reason) || a.error) && made.out.list.every((x) => x.state === 'none');
  return Object.assign({ pending: a.pending, error: a.error, old: a.old }, made.out, blind ? BY_AGE : BY_WORK);
}

const read = new WeakMap(), GIB = 1024;
/** What every container reported last, as /api/gpu tells it: {cards: run|container|card → {at, used, total, limit, procs}, failed: run|container → {kind, text, t}}. */
function reported(a) {
  let m = a && read.get(a);
  if (a && !m) {
    m = { cards: new Map(), failed: new Map(), nodes: a.nodes };
    for (const x of a.nodes) {
      const box = x.key;
      if (x.error) m.failed.set(box, { kind: x.error_kind, text: x.error, t: x.t });
      for (const g of x.gpus || []) m.cards.set(`${box}|${g.index}`, { at: x.sampled_at, used: isNum(g.mem_used_mib) ? g.mem_used_mib / GIB : null, total: isNum(g.mem_total_mib) ? g.mem_total_mib / GIB : null, limit: g.power_limit_w ?? null, procs: g.procs ?? null });
    }
    read.set(a, m);
  }
  return m || null;
}

const sliced = { snap: null, full: null, list: [] };
/** My runs on a slice of a card (MIG). These are no cards and are counted nowhere as such: {run, job, title, project, cluster, clusterName, quota,
 *  parts: how many slices, started, util, mem, temp, power, got, missed, of}. Mostly nothing tells how hard a slice works. */
export function slices() {
  const s = state.snap, a = use('/api/gpu', {}, { every: 60, slot: 'cards full' }).data;
  if (sliced.snap === s && sliced.full === a) return sliced.list;
  const full = reported(a), list = (s.jobs || []).filter((j) => j.mine && isRunning(j) && !(j.gpus > 0) && j.mig > 0).map((j) => {
    const run = keyOf(j), box = full && full.nodes.find((x) => x.key.startsWith(run + '|')), g = (box && box.gpus && box.gpus[0]) || {};
    return { run, job: j.name, title: titleOf(j), project: j.project, cluster: j.cluster, clusterName: j.cluster_display, quota: j.quota, parts: j.mig, started: j.started, util: g.util ?? null, mem: g.mem_pct ?? null, temp: g.temp_c ?? null, power: g.power_w ?? null,
      got: (box && full.cards.get(`${run}|${box.worker}|${g.index}`)) || null, missed: box && box.error ? { kind: box.error_kind, text: box.error, t: box.t } : null, of: j };
  });
  return Object.assign(sliced, { snap: s, full: a, list }).list;
}

/** near: the answer for the present; far: the one for the hours that are looked at, or the same one; full: what the containers reported last. */
function join(m, far, s, full) {
  const jobs = new Map(), list = [], seen = new Set(), missed = new Map();
  for (const x of (s.gpu && s.gpu.missed) || []) { missed.set(x.run + '|' + x.worker, x); if (!missed.has(x.run)) missed.set(x.run, x); }
  for (const j of s.jobs || []) if (j.mine && isRunning(j) && j.gpus) jobs.set(keyOf(j), j);
  const lim = limits(s), step = (m && m.step) || 300, n = (m && m.n) || 0;
  const fresh = Math.ceil(((s.gpu && s.gpu.fresh_seconds) || 900) / step) + 1;
  // The snapshot says which containers were not read in the last round, the other answer in which words.
  const failure = (run, worker) => {
    const x = missed.get(worker ? run + '|' + worker : run) || null, own = full && (worker ? full.failed.get(run + '|' + worker) : [...full.failed].filter(([k]) => k.startsWith(run + '|')).map(([, v]) => v)[0]);
    return x ? Object.assign({ text: own && own.kind === x.kind ? own.text : null }, x) : s.gpu && s.gpu.missed ? null : own || null;
  };
  for (const c of (m && m.cards) || []) {
    const run = c.key.slice(0, c.key.indexOf('|')), j = jobs.get(run);
    if (!j) continue;
    const from = n - fresh, util = lastOf(c.util, from), mem = lastOf(c.mem, from);
    // The backend says how a card stands, as it does in its notices. One that does not say it leaves it to the figures: a job
    // loads its environment and its model first, and that is no idleness.
    const young = isNum(j.started) && s.generated_at - j.started < lim.settle_seconds;
    const seen0 = c.util.findIndex(isNum), early = isNum(j.started) && j.started < m.from + (seen0 - 1) * step;       // it ran before the first reading there is
    const [own, long, all] = util === null ? ['none', 0] : young ? ['ok', 0] : judge(c.util, c.mem, lim).map((x, i) => i === 1 ? x * step / 60 : x), told = c.state && isNum(c.low_since);
    // What stands in the cell and what is counted must be the same: a card with a reading was read, one without is not said to work.
    const said = (util === null ? c.state === 'idle' || c.state === 'stall' : c.state && c.state !== 'none') ? c.state : own, st = said === 'ok' && young && util < lim.low_util_pct ? 'new' : said, low = told ? (m.now - c.low_since) / 60 : st === 'ok' || st === 'new' ? 0 : long, whole = told ? c.longer ?? c.low_since < m.from + (seen0 + 1) * step : all;
    let last = c.util.length - 1;
    while (last >= 0 && !isNum(c.util[last])) last--;
    seen.add(run + '|' + c.gpu + '|' + c.worker);
    jobs.get(run).seen = (jobs.get(run).seen || 0) + 1;
    const got = (full && full.cards.get(`${run}|${c.worker}|${c.gpu}`)) || null;
    list.push({ key: c.key, run, job: c.job, title: titleOf(j), project: j.project, cluster: j.cluster, clusterName: j.cluster_display, quota: j.quota, worker: c.worker, gpu: c.gpu, gpus: j.gpus,
      started: j.started, util, mem, temp: c.temp, power: c.power, state: st, idleMin: low, since: told ? c.low_since : m.now - low * 60, longer: told && c.longer !== undefined ? c.longer : !!whole && early, hist: { util: c.util, mem: c.mem }, serving: j.serving, got, missed: failure(run, c.worker),
      read: last < 0 ? null : (got && got.at) ?? c.read_at ?? Math.min(m.now, m.from + (last + 0.5) * step), was: util === null && last >= 0 ? c.util[last] : null, of: j });
  }
  // Cards the sampling has not reached yet stand in the picture too.
  for (const [run, j] of jobs) {
    for (let k = j.seen || 0; k < j.gpus; k++) {
      list.push({ key: run + '#' + k, run, job: j.name, title: titleOf(j), project: j.project, cluster: j.cluster, clusterName: j.cluster_display, quota: j.quota, worker: '', gpu: k, gpus: j.gpus,
        started: j.started, util: null, mem: null, temp: null, power: null, state: 'none', idleMin: 0, longer: false, hist: { util: [], mem: [] }, serving: j.serving, got: null, missed: failure(run), read: null, was: null, of: j });
    }
    delete j.seen;
  }
  if (far && far !== m) {
    const course = new Map(far.cards.map((c) => [c.key, { util: c.util, mem: c.mem, temp: c.temps, power: c.powers }]));
    for (const c of list) c.hist = course.get(c.key) || { util: [], mem: [] };
  }
  const span = far || m;
  for (const c of list) {
    c.age = isNum(c.started) ? Math.max(0, s.generated_at - c.started) / 3600 : null;
    c.rests = span ? restsOf(c.hist.util, span.from, span.step, c.started, m ? m.step : EACH) : [];
    // The step under way repeats the last reading, so that one low reading looks like two: about the end of the course the backend's word counts.
    const { util } = c.hist, lim = limits(s);
    let at = util.length - 1;
    while (at >= 0 && !isNum(util[at])) at--;
    if (isIdle(c)) for (; at >= 0 && isNum(util[at]) && util[at] < lim.low_util_pct && span.from + at * span.step >= (c.started || 0) + lim.settle_seconds; at--) c.rests[at] = true;
    else if (c.state === 'ok') for (; at >= 0 && c.rests[at]; at--) c.rests[at] = false;
  }
  return { list, step: (span && span.step) || 300, from: span ? span.from : 0, n: (span && span.n) || 0 };
}

export const isIdle = (c) => c.state === 'idle' || c.state === 'stall';
const ORDER = { ok: 0, new: 1, none: 2, stall: 3, idle: 4 };
/** Busiest first; the ones without work come last, together. */
export const byWork = (a, b) => ORDER[a.state] - ORDER[b.state] || (b.util ?? -1) - (a.util ?? -1) || (a.title < b.title ? -1 : 1);

/** My runs of the last day, renewed with every collection, so that sums over them agree with the snapshot. */
export const lately = () => use('/api/runs', { hours: 24 }, { every: 60, follow: true });

/** How many cards these runs had at a time, null while they are not known. */
export function cardsAt(answer, t) {
  if (!answer) return null;
  let n = 0;
  for (const r of rowsOf(answer)) { const end = endOf(r); if (isNum(r.started) && r.started <= t && !(isNum(end) && end <= t)) n += r.gpus; }
  return n;
}

/** The cards that were taken from me a short while ago, one entry per card: {key, run, title, project, cluster, ended, of}. */
export function takenLately(seconds = 3600) {
  const a = lately(), since = now() - seconds, out = [];
  if (a.data) for (const r of rowsOf(upToDate(a.data, state.snap))) {
    const end = endOf(r);
    if (r.reclaimed && isNum(end) && end >= since) for (let k = 0; k < (r.gpus || 0); k++) out.push({ key: r.key + '#' + k, run: r.key, title: titleOf(r), project: r.project, cluster: r.cluster, ended: end, of: r });
  }
  return out.sort((a, b) => b.ended - a.ended);
}

const names = new WeakMap(), AT_ONCE = 600;
/**
 * What became of a run that was taken, up to now: {kind: 'runs', 'waits', 'done' or 'none', run: the newest one under its name since then,
 * or null, runs: whether that one has a card now, again: when its name had a card again for the first time, or null, text, short: the end of
 * the text, for places with little room}. How long the name was without a card is what one wants to know, so the text names the first
 * start after the loss; what came after that one is told as well: "22:23 又开跑，后来又被收回 2 次，现在在跑". `answer`: the runs to look
 * through, as /api/runs gives them or as a list; those of the last day when it is left out.
 */
export function afterwards(r, answer = lately().data) {
  const a = Array.isArray(answer) ? answer : answer ? upToDate(answer, state.snap) : null, end = endOf(r) ?? now();
  let by = a && names.get(a);
  if (a && !by) { names.set(a, by = new Map()); for (const x of Array.isArray(a) ? a : rowsOf(a)) { const id = titleOf(x); if (by.has(id)) by.get(id).push(x); else by.set(id, [x]); } }
  const since = ((by && by.get(titleOf(r))) || []).filter((x) => keyOf(x) !== keyOf(r) && (isNum(x.started) ? x.started >= end - 60 : isActive(x))).sort((x, y) => (x.started ?? Infinity) - (y.started ?? Infinity) || x.created - y.created);
  const again = since.filter((x) => isNum(x.started)), first = again[0], told = (kind, run, before, short) => ({ kind, run, runs: kind === 'runs', again: first ? first.started : null, text: before + short, short }), not = (t) => now() - t < AT_ONCE ? '还没再排队' : '没有再排队';
  // One of the same name that was at work already goes on: the loss is not the end of it, though nobody asked for this one again.
  if (!since.length) return Object.assign(told('none', null, '', not(end)), ((by && by.get(titleOf(r))) || []).some((x) => keyOf(x) !== keyOf(r) && isRunning(x)) ? { text: not(end) + '，同名的另一个还在跑' } : null);
  // A loss of some days ago stands among others of its day, and needs no date beside it.
  const at = (t) => t - end < 86400 && now() - end > 172800 ? clock(t) : when(t), last = since[since.length - 1], live = since.filter(isRunning).pop(), waits = since.filter(isActive).pop();
  if (first && isRunning(first)) return told('runs', live, '', `${at(first.started)} 又开跑`);
  // It ran again in the meantime, and that is over as well, perhaps more than once.
  const over = again.filter((x) => !isRunning(x)), newest = over[over.length - 1], taken = (x) => !!(x.reclaimed || x.maybe_preempted), losses = over.filter(taken);
  const word = newest && (taken(newest) ? '又被收回' : { succeeded: '跑完', failed: '又失败' }[newest.phase] || '又停掉'), done = word === '跑完', ended = newest && `${at(endOf(newest) ?? newest.started)} ${word}`;
  const before = !first ? '' : `${at(first.started)} 又开跑，${losses.length > 1 ? `后来又被收回 ${losses.length} 次，` : ''}`, then = before && before + (losses.length > 1 && taken(newest) ? '' : ended + '，');
  if (live) return told('runs', live, then, '现在在跑');
  if (waits) return told('waits', waits, then, '又在排队');
  return done ? told('done', last, before, ended) : told('none', last, then, not(endOf(last) ?? end));
}

/** [{id, name, ...project, cards, queue}] in the order of the projects' colours. */
export function byProject(list, queue = []) {
  const out = new Map();
  const at = (id) => { const p = project(id); if (!out.has(p.id)) out.set(p.id, Object.assign({}, p, { cards: [], queue: [] })); return out.get(p.id); };
  for (const c of list) at(c.project).cards.push(c);
  for (const q of queue) at(q.project).queue.push(q);
  return [...out.values()].sort(bySlot);
}

export const average = (list, f) => { let s = 0, n = 0; for (const c of list) { const v = f(c); if (isNum(v)) { s += v; n++; } } return n ? s / n : null; };
