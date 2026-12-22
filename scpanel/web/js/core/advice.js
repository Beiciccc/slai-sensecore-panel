/* Where the next request should go.
 *
 * How long a card takes to come and how long it then stays are on record for every cluster (/api/spot). From these two it is worked
 * out how jobs of every length end there, and so which cluster is the better one for a length. 总览, 抢卡 and 大屏 all ask here, so
 * they cannot give different answers.
 *
 *   const lanes = lanesOf(spot, forecast, 1)          the computing clusters, those with a record first
 *   const a = advise(known, columns, mode)            for a job of so many half hours; mode: 'over' it starts all over when its card
 *                                                     is taken back, 'on' it goes on from its last checkpoint
 *   const parts = byLength(known, mode, now)          the same for all lengths
 *   whereTo(spot, forecast), belongs(parts, name)     the same in a few words, for both kinds of job
 *
 * The better cluster is the one where such a job is done sooner on average, counted from the request: that is the one figure which
 * holds the wait and the risk. Lengths are counted in columns of half an hour, times are minutes.
 */

import { memo } from './dom.js';
import { isNum, now, num, pctText } from './format.js';
import { clusterShort } from './names.js';

export const SPAN = 48;                  // half hours after the start: the longest job that is asked about is a day
export const LEAST = 3;                  // requests; with fewer there are no figures
export const ENOUGH = 31;                // with fewer, 30 among them, the figures come with a word of warning
const STEP = 10, HALF = 30 / STEP;       // the reckoning goes in steps of ten minutes, three to a column
const WEEK = 7 * 24 * 60;                // what takes longer is no answer
const LONGEST = WEEK / STEP;
export const NEAR = 1.1;                        // averages closer than this are the same for somebody who has to choose

/* ---------------------------------------------------------------- the reckoning */

/**
 * The share of requests that still wait after t minutes. `known`: [[minutes, share], …] with falling shares. In between it
 * falls evenly, after the last point as fast as just before it.
 */
export function waits(known) {
  const p = [[0, 1]];
  for (const [t, share] of known) if (isNum(t) && t >= p[p.length - 1][0]) p.push([t, share]);
  const [t1, s1] = p[p.length - 1], [t0, s0] = p[p.length - 2], rate = Math.log(s0 / s1) / Math.max(1, t1 - t0);
  return (t) => {
    if (t >= t1) return s1 * Math.exp(-rate * (t - t1));
    let i = p.length - 1;
    while (p[i][0] > t) i--;
    const [a, x] = p[i], [b, y] = p[i + 1];
    return x + (y - x) * (t - a) / (b - a);
  };
}

/**
 * How jobs end on a cluster. wait: {p20, p50, p80, p90} in minutes, curve: [[minutes, share still there, how many came so far]] from the start of a
 * run, the last one where that is known.
 *
 * Counted in steps, with S(n) the share of cards that are still there n steps after they started, f(u) = S(u) - S(u+1) those
 * that go in the step after u, g(w) the chance that a request waits w steps and W the average wait:
 *   A job of n steps gets through in one go with the chance S(n).
 *   Else it was taken back after u < n steps, half a step later on average, and asks again; every new request waits and lives like
 *   the first. When it starts all over, every attempt costs the wait and the run of one of them, and S(n) is the chance that it is
 *   the last:                                M(n) = ( W + S(n)·n + sum over u < n of f(u)·(u + ½) ) / S(n)
 *   When it goes on where it stopped, the u steps are done:
 *                                            M(n) = W + S(n)·n + sum over u < n of f(u)·(u + ½ + M(n - u))
 * After the end of the curve S stays as it is: the chances are then the highest, the times the shortest that are possible.
 *
 * Returns {once, mean: {over, on}, day, known, seen, late(mode, columns)}. once and mean are lists for every number of columns from 0 to
 * SPAN: the chance to get through in one go, and the minutes from the request to the end on average, null where that is more than a
 * week. day: the hours a card runs within a day of the request. known: the columns the curve covers. seen: a list too, how many runs
 * came so far. late: the minutes within which eight of ten jobs have ended, worked out when it is asked for.
 */
export function course({ wait, curve }) {
  if (!isNum(wait.p50) || !curve || curve.length < 2) return null;
  const N = SPAN * HALF, still = waits([[wait.p20, 0.8], [wait.p50, 0.5], [wait.p80, 0.2], [wait.p90, 0.1]]), g = [], S = new Float64Array(N + 1), f = new Float64Array(N), came = [];
  for (let left = 1; left > 5e-4 && g.length < LONGEST;) { const next = still((g.length + 0.5) * STEP); g.push(left - next); left = next; }
  for (let u = 0, k = 0; u <= N; u++) { while (k + 1 < curve.length && curve[k + 1][0] <= u * STEP) k++; S[u] = curve[k][1]; came[u] = curve[k][2]; }
  for (let u = 0; u < N; u++) f[u] = S[u] - S[u + 1];
  const ran = running(S), W = g.reduce((sum, share, w) => sum + share * w, 0), on = new Float64Array(N + 1), late = new Map();
  for (let n = 1; n <= N; n++) {
    let after = 0;
    for (let u = 1; u < n; u++) after += f[u] * on[n - u];
    on[n] = f[0] < 1 ? (W + ran[n] + after) / (1 - f[0]) : Infinity;
  }
  const pick = (a) => Array.from({ length: SPAN + 1 }, (_, c) => a[c * HALF]), minutes = (steps) => steps * STEP < WEEK ? steps * STEP : null;
  return {
    once: pick(S), mean: { over: pick(Array.from(S, (share, n) => share > 0 ? (W + ran[n]) / share : Infinity)).map(minutes), on: pick(on).map(minutes) },
    day: firstDay(ran, g), known: Math.floor(curve[curve.length - 1][0] / 30), seen: pick(came),
    late(mode, c) { const key = mode + c; if (!late.has(key)) late.set(key, ending(c * HALF, S, f, g, mode)); return late.get(key); },
  };
}

/**
 * The minutes within which eight of ten jobs of n steps have ended. The chance x(z) that z steps pass until the end besides the n
 * steps of the job is, when it goes on where it stopped,
 *   x_n(z) = sum over w of g(w) · ( S(n)·[z = w] + sum over u < n of f(u) · x_(n-u)(z - w) )
 * and when it starts all over and the u steps are lost,
 *   x_n(z) = sum over w of g(w) · ( S(n)·[z = w] + sum over u < n of f(u) · x_n(z - w - u) )
 * A wait and a life of no step at all refer to the same z: y is what is left after the wait, and x(z) is solved for.
 */
function ending(n, S, f, g, mode) {
  const own = 1 - g[0] * f[0], keeps = mode === 'on', from = keeps ? 1 : n, x = [], y = [], sums = new Float64Array(n + 1);
  for (let z = 0; z + n < LONGEST; z++) {
    x.push(new Float64Array(n + 1)); y.push(new Float64Array(n + 1));
    for (let m = from; m <= n; m++) {
      let waited = 0, ran = z ? 0 : S[m];
      for (let w = Math.min(z, g.length - 1); w > 0; w--) waited += g[w] * y[z - w][m];
      if (keeps) for (let u = 1; u < m; u++) ran += f[u] * x[z][m - u];
      else for (let u = Math.min(m - 1, z); u > 0; u--) ran += f[u] * x[z - u][m];
      x[z][m] = (waited + g[0] * ran) / own;
      y[z][m] = ran + f[0] * x[z][m];
      sums[m] += x[z][m];
    }
    if (sums[n] >= 0.8) return (n + z - (sums[n] - 0.8) / x[z][n] + 0.5) * STEP;
  }
  return null;
}

/** How many steps a card runs on average within the first u after its start, for every u. */
function running(S) {
  const ran = new Float64Array(S.length);
  for (let u = 1; u < S.length; u++) ran[u] = ran[u - 1] + (S[u - 1] + S[u]) / 2;
  return ran;
}

/** The hours within a day of the request: for every wait what a card then runs in the rest of the day. */
const firstDay = (ran, g) => g.reduce((sum, share, w) => sum + (w < ran.length ? share * ran[ran.length - 1 - w] : 0), 0) * STEP / 60;

/* ------------------------------------------------------------------ the clusters */

const byName = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
export const computing = (d) => d.clusters.filter((c) => c.kind !== 'debug').sort(byName);
export const isStorming = (l) => l.c.mood === 'reclaiming';

/** For how many cards one request can be. */
export const SIZES = [1, 2, 4, 8];

/**
 * The waits of the requests for `size` cards on a cluster in the last three days, as they were: {p20, p50, p80, p90, n: how many requests,
 * null where that is not known}. Where a size is not on record there, those of the forecast have to do, which go by the pace of the last
 * hours and leave out what was hardly asked for.
 */
function waitsOf(c, guess, size) {
  const one = c.wait || {}, own = (c.waits || []).find((x) => x.gpus === size) || (size === 1 && isNum(one.p20) && isNum(one.p80) ? one : null), q = own || guess || (size === 1 ? one : {});
  return { p20: q.p20, p50: q.p50, p80: q.p80, p90: own ? own.p90 : null, n: q.n ?? null };
}

/**
 * Every computing cluster with the waits of a request for `size` cards, and how jobs end that run there: [{c, name, short, size, wait, n, runs,
 * few, soon, course, day}], those with a course first. n: requests, runs: those that were watched after their start, few: too few of either.
 * soon: the minutes that half of the requests made now wait, by the pace of the last hours.
 */
export function lanesOf(d, f, size) {
  return computing(d).map((c) => {
    const guess = ((f && f.whatif) || []).find((x) => x.cluster === c.name && x.gpus === size), wait = waitsOf(c, guess, size), seen = c.survival || { n: 0 }, k = course({ wait, curve: seen.curve });
    return { c, name: c.name, short: clusterShort(c.name), size, wait, n: wait.n, runs: seen.n, few: Math.min(wait.n, seen.n) < ENOUGH, soon: guess && isNum(guess.p50) ? guess.p50 : wait.p50,
      course: k, day: k && (size === 1 && isNum(c.first_day_h) ? c.first_day_h : k.day) };
  }).sort((x, y) => !x.course - !y.course);
}

/* -------------------------------------------------------------------- the advice */

/** The minutes until a job of `n` columns is done there on average; without end where that is more than a week. */
export const takes = (l, n, mode) => l.course.mean[mode][n] ?? Infinity;

/** `live`: with the waves of the moment. A card that starts into one is lost, so a cluster that takes cards back counts with one more
 *  wait, which is a lot for a short job and little for a long one. Where all of them do, going elsewhere is of no use. */
const counted = (n, mode, live) => (l) => takes(l, n, mode) + (live && isStorming(l) ? l.wait.p50 : 0);
/** The one with the shortest time. Where no cluster gets it done within a week, the likelier one. */
function bestFor(lanes, n, mode, live) {
  const time = counted(n, mode, live);
  return lanes.reduce((a, b) => time(b) < time(a) || (time(a) === time(b) && b.course.once[n] > a.course.once[n]) ? b : a);
}

/** The one that is clearly better for a length, or null where another one is about as good. */
function clearly(lanes, n, mode) {
  const best = bestFor(lanes, n, mode), time = takes(best, n, mode) * NEAR;
  return lanes.some((l) => l !== best && takes(l, n, mode) <= time) ? null : best;
}

/* Whether two clusters are the same for somebody who has to choose. Close to the border the answer would change with every run that comes in, and
 * these pages are looked at for hours: what was said last stays until the figures are clearly on the other side. */
const told = new Map(), SLACK = 0.04;
function alike(a, b, n, mode) {
  const x = takes(a, n, mode), y = takes(b, n, mode), key = [a.size, mode, n, ...[a.name, b.name].sort()].join('|'), was = told.get(key);
  const same = x === y || Math.max(x, y) <= Math.min(x, y) * (NEAR + (was === undefined ? 0 : was ? SLACK : -SLACK));
  told.set(key, same);
  return same;
}

/**
 * Where a job of `n` columns should go: {best, near, turn}. best: with the waves of the moment, near: another one that is as good, else null.
 * turn: {lane, to | from}: the nearest length up to which, or from which on, another cluster is clearly the better one; where there is none, the
 * nearest one with nothing to choose, then lane is null. Null where the answer is the same for all lengths, or a wave decides.
 */
export function advise(lanes, n, mode) {
  const of = (parts) => parts.find((p) => n >= p.from && n <= p.to).lane, best = of(byLength(lanes, mode, true));
  const near = lanes.find((l) => l !== best && (!isStorming(l) || isStorming(best)) && alike(l, best, n, mode)) || null;
  return { best, near, turn: near || best !== of(byLength(lanes, mode)) ? null : turned(lanes, n, mode, best) };
}
function turned(lanes, n, mode, best) {
  const all = Array.from({ length: SPAN + 1 }, (_, c) => c ? clearly(lanes, c, mode) : null);
  // For less than two hours it would not be worth a word.
  const stays = (c, way) => c > 0 && c <= SPAN && all[c] !== best && [1, 2, 3].every((i) => c + i * way < 1 || c + i * way > SPAN || all[c + i * way] === all[c]);
  let tie = null;
  for (let d = 1; d < SPAN; d++) for (const [c, way, end] of [[n - d, -1, 'to'], [n + d, 1, 'from']]) if (stays(c, way)) {
    if (all[c]) return { lane: all[c], [end]: c };
    tie = tie || { lane: null, [end]: c };
  }
  return tie;
}

/** The better cluster for every length: [{lane, from, to}] in columns, `now` with the waves of the moment. Two clusters that are about
 *  as good would take turns from one length to the next. So one of them is taken as the usual one, and another is named only where it is
 *  clearly better (NEAR); the usual one is the one that leaves the fewest changes. A change that lasts less than two hours is none. */
export function byLength(lanes, mode, now) {
  const live = now && !lanes.every(isStorming);
  let found = null;
  for (const home of lanes) {
    const parts = [];
    let loss = 0;
    for (let c = 1; c <= SPAN; c++) {
      const time = counted(c, mode, live), top = bestFor(lanes, c, mode, live), least = time(top), lane = least < Infinity && time(home) <= least * NEAR ? home : top, last = parts[parts.length - 1];
      if (least < Infinity) loss += Math.log(time(lane) / least);
      if (last && last.lane === lane) last.to = c; else parts.push({ lane, from: c, to: c });
    }
    for (let i = parts.length - 1; i > 0; i--) if (parts[i].to - parts[i].from < 3) { parts[i - 1].to = parts[i].to; parts.splice(i, 1); }
    for (let i = parts.length - 1; i > 0; i--) if (parts[i].lane === parts[i - 1].lane) { parts[i - 1].to = parts[i].to; parts.splice(i, 1); }
    if (!found || parts.length < found.parts.length || (parts.length === found.parts.length && loss < found.loss)) found = { parts, loss };
  }
  return found ? found.parts : [];
}

/* It is asked for these lengths only, and a turn is named at one of them: an answer that moved by half an hour with every new run would
 * not be one. */
const LENGTHS = [2, 4, 6, 8, 12, 24];

/** [{name: the cluster or null where it makes no difference, from, to: hours, both included, same: the shortest from which the only answer is no better}] for one kind of job. */
function turns(lanes, mode) {
  const at = LENGTHS.map((hours) => { const a = advise(lanes, Math.min(SPAN, hours * 2), mode); return { hours, name: a.near ? null : a.best.name, also: a.near ? [a.best.name, a.near.name] : [a.best.name] }; });
  // One that is never clearly worse is the answer for all of them.
  const always = at[0].also.concat(at[at.length - 1].also).find((name) => at.every((x) => x.also.includes(name)));
  if (at.every((x) => !x.name)) return [{ name: null, from: 0, to: Infinity }];
  if (always) { const last = at.map((x) => !!x.name).lastIndexOf(true); return [{ name: always, from: 0, to: Infinity, same: last < at.length - 1 ? at[last + 1].hours : null }]; }
  const out = [];
  for (const x of at) { const last = out[out.length - 1]; if (last && last.name === x.name) last.to = x.hours; else out.push({ name: x.name, from: x.hours, to: x.hours }); }
  return out;
}

/**
 * Where the next request for one card should go, by how long the job is and by what a loss means to it: {over, on: the turns of a job that
 * starts all over and of one that goes on, few: hardly any record}, or null while fewer than two clusters are known. The same waits, and so
 * the same answer, on 总览, 大屏 and 小窗. `d`: /api/spot of 72 hours, `f`: the answer of forecast().
 */
export const whereTo = (d, f) => memo('advice.where', [d, f], () => {
  const known = lanesOf(d, f, 1).filter((l) => l.course);
  return known.length > 1 ? { few: known.some((l) => l.few), over: turns(known, 'over'), on: turns(known, 'on') } : null;
});

/* --------------------------------------------------------------------- the words */

/* Which jobs of one kind belong on a cluster: '' for all of them, null for none. */
function part(list, name) {
  const i = list.findIndex((x) => x.name === name);
  return i < 0 ? null : list.length === 1 ? '' : i === 0 ? `${num(list[i].to)} 小时以内的` : i === list.length - 1 ? `${num(list[i].from)} 小时以上的` : list[i].from === list[i].to ? `${num(list[i].from)} 小时左右的` : `${num(list[i].from)} 到 ${num(list[i].to)} 小时的`;
}
/**
 * What belongs on this cluster, for a place that has to say it in one line: {say, brief: for a smaller one}, or null when nothing does more
 * than elsewhere. It always names the kind of job, unless both kinds have the same answer: whoever goes on from a checkpoint would
 * otherwise be sent where only those belong who have to start all over.
 */
export function belongs(parts, name) {
  if (!parts) return null;
  const over = part(parts.over, name), on = part(parts.on, name), whole = (kind, p) => p ? `${kind}、${p}` : `${kind}的`;
  const list = over === on ? over === null ? [] : [over] : [on === null ? null : whole('能续跑', on), over === null ? null : on === '' ? over : whole('从头再跑', over)].filter(Boolean);
  return !list.length ? null : list[0] === '' ? { say: '下一个交到这里', brief: '交到这里' } : { say: `${list.join('，和 ')}活${list.length > 1 ? '，' : ''}交到这里`, brief: list.map((x) => x.replace(/的$/, '')).join('和') };
}

/** A length as it was chosen: a span in words would make 12 hours of eleven and a half. */
export const lengthOf = (n) => n < 2 ? '30 分钟' : `${num(n / 2, n % 2)} 小时`;
/** The chance to get through in one go; after the end of the record it is the highest one possible. */
export const chance = (l, n) => `${n > l.course.known ? '最多 ' : ''}${pctText(l.course.once[n] * 100)} 一次跑完`;

/** What the word for a cluster compares it with. */
export const THAN = { easy: '比平时等得短', normal: '和平时差不多', hard: '比平时等得久' };
/** How the wait of now compares with the usual one, or null: where nobody waits for long it is easy also when it takes longer than usual. */
export const thanOf = (c) => { const { now, usual } = waitOf(c); return c.mood === 'easy' && isNum(now) && isNum(usual) && now >= usual ? null : THAN[c.mood] || null; };

/** How long one card takes to come, the same two figures on every page: {now, usual} in minutes or null, of a cluster as /api/spot?hours=72
 *  gives it. now: as the queue moved in the last three hours (近 3 小时); usual: half of the requests of the last three days waited less (近 3 天). */
export const waitOf = (c) => ({ now: c && c.wait_now ? c.wait_now.p50 ?? null : null, usual: c && c.wait ? c.wait.p50 ?? null : null });
