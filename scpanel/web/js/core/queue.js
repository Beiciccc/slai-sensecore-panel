/* My requests that wait: which they are, when each is likely to start, and how many cards they will have brought after a time.
 *
 * waiting()              [{key, run, gpus, cards, slices, project, cluster, title, of}], as the snapshot has them. gpus: the places a
 *                        request takes in a picture, at least one; cards: what it counts, none for a slice of a card
 * asked(list)            what they ask for, in cards and in words
 * forecast()             {eta: Map(key → {p20, p50, p80, n}) in minutes from now, data, pending, error}
 * usualOf(run)           how long requests for as many spot cards waited there in the last three days, or in two weeks where that were too few:
 *                        {n, p50, p80, days} in minutes, or null when fewer than ten are known; isLate(run): it has waited longer than eight in
 *                        ten of them, and for half an hour at least
 * supply(list, eta)      what they bring together: {cards, known, upTo(minutes) → [likely, sure], after(share)}, or null
 * stepsOf(supply, seconds)   the same as the charts draw it
 * ahead(asks, span)      what they bring in the next hours as 总览 and 时间线 draw and say it: {hours, cards, steps, say: [[lines of a text], …] the
 *                        longest first, tip(seconds, from) → content}, or null when nothing is known. A request: {key, cards, starting};
 *                        span(hours): the seconds a drawing covers for so many hours
 * first(list, eta)       the next one to start: {p50: minutes, share: [[project, 0..1], …]}, or null
 *
 * What several requests bring together must not be told by adding up when each of them starts: that all of them are quicker than
 * their median is far less likely than half. So the chances are put together, and every page asks here.
 */

import { state, use } from './data.js';
import { clamp, isNum, now, num, sum, when } from './format.js';
import { isQueued, isSlice, keyOf, titleOf } from './runs.js';
import { waits } from './advice.js';

export function waiting() {
  const s = state.snap;
  return (s.jobs || []).filter((j) => j.mine && isQueued(j)).map((j) => ({ key: keyOf(j), run: keyOf(j), gpus: Math.max(1, j.gpus || 0), cards: j.gpus || 0, slices: isSlice(j) ? Math.max(1, j.mig || 0) : 0,
    project: j.project, cluster: j.cluster, title: titleOf(j), of: j }));
}

/** {cards, slices, text: "24 张", "24 张和 1 份 MIG", "1 份 MIG"}: a slice of a card is no card, wherever cards are counted. */
export function asked(list) {
  const cards = sum(list, (q) => q.cards), slices = sum(list, (q) => q.slices);
  return { cards, slices, text: cards || !slices ? `${num(cards)} 张${slices ? `和 ${num(slices)} 份 MIG` : ''}` : `${num(slices)} 份 MIG` };
}

const NONE = new Map(), byKey = new WeakMap();
export function forecast() {
  const a = use('/api/forecast', null, { every: 60 });
  if (a.data && !byKey.has(a.data)) byKey.set(a.data, new Map(a.data.jobs.map((j) => [j.key, j])));
  return { eta: a.data ? byKey.get(a.data) : NONE, data: a.data, pending: a.pending, error: a.error };
}

/* The backend finds them for every request that waits. The notice 等得太久 goes by the same figures, so it counts what the pages mark. */
export function usualOf(r) {
  if (r.quota !== 'SPOT' || !(r.gpus > 0)) return null;
  const own = forecast().eta.get(keyOf(r)), u = own && own.usual;
  return u && u.n >= 10 && isNum(u.p50) && isNum(u.p80) ? { n: u.n, p50: u.p50, p80: u.p80, days: u.days || 3 } : null;
}
export const isLate = (r) => { const u = isQueued(r) ? usualOf(r) : null; return !!u && now() - r.created > Math.max(30, u.p80) * 60; };

/** The share of such requests that still wait after so many minutes, or null where that is not known. */
const stillOf = (f) => f && isNum(f.p50) ? waits([[f.p20, 0.8], [f.p50, 0.5], [f.p80, 0.2]]) : null;
const LONGEST = 14 * 1440;

/**
 * The cards of these requests, each with its own chance to have started. likely: how many there are on average. sure: how many there
 * are at least, in eight of ten cases. cards: what all of them ask for, known: the part of it that has a forecast. after(share): the
 * minutes until so much of the known part is likely to be there. The chances are taken as independent of each other, which they are
 * not quite: cards become free in bursts, so `sure` is a little too good.
 */
export function supply(list, eta) {
  const own = list.map((q) => ({ n: q.cards ?? q.gpus, still: stillOf(eta.get(q.key)) })).filter((x) => x.n > 0 && x.still);
  if (!own.length) return null;
  const known = sum(own, (x) => x.n), likely = (minutes) => sum(own, (x) => x.n * (1 - x.still(minutes)));
  return {
    cards: sum(list, (q) => q.cards ?? q.gpus), known,
    upTo(minutes) {
      let p = new Float64Array(1).fill(1), top = 0;             // p[n]: the chance that just n cards are there
      for (const { n, still } of own) {
        const c = 1 - still(minutes), next = new Float64Array(top + n + 1);
        for (let i = 0; i <= top; i++) { next[i] += p[i] * (1 - c); next[i + n] += p[i] * c; }
        p = next;
        top += n;
      }
      let left = 1, sure = 0;                                   // left: the chance that n cards or more are there
      for (let n = 0; n <= top && left >= 0.8; n++) { sure = n; left -= p[n]; }
      return [likely(minutes), sure];
    },
    after(share) {
      let lo = 0, hi = LONGEST;
      if (likely(hi) < known * share) return null;
      while (hi - lo > 1) { const m = (lo + hi) / 2; if (likely(m) < known * share) lo = m; else hi = m; }
      return hi;
    },
  };
}

/** Both figures over the next `seconds`: [{name, line, dense, points: [[seconds from now, cards]], at(seconds)}]. The likely one is a curve,
 *  the sure one goes up card by card. */
export function stepsOf(s, seconds, n = 48) {
  const at = Array.from({ length: n + 1 }, (_, i) => { const sec = seconds * i / n; return [sec, ...s.upTo(sec / 60)]; }), sure = [];
  for (const [sec, , v] of at) if (!sure.length ? v : v !== sure[sure.length - 1][1]) sure.push([sec, v]);
  const steps = [{ name: '大约再开跑', line: true, points: at.map((q) => [q[0], q[1]]), at: (sec) => s.upTo(sec / 60)[0] }];
  if (sure.length) steps.push({ name: '八成可能至少', dense: true, points: sure, at: (sec) => s.upTo(sec / 60)[1] });
  return steps;
}

export function ahead(asks, span = (hours) => hours * 3600) {
  const { eta, pending } = forecast(), at = new Map(eta);
  if (pending) return asks.length ? { hours: 6, cards: 0, steps: [], say: [], tip: () => ({ title: '正在读取' }) } : null;
  // What is starting runs within minutes; the forecast has no figures for it.
  for (const q of asks) if (q.starting) at.set(q.key, { p20: 1, p50: 2, p80: 5 });
  const s = supply(asks, at), known = asks.filter((q) => isNum((at.get(q.key) || {}).p50)).length;
  if (!s) return null;
  const hours = clamp(Math.ceil((s.after(0.85) || 0) / 60), 6, 8), start = when(now() + (s.after(0.5) || 0) * 60), dark = s.cards - s.known, count = num(s.upTo(hours * 60)[0]) + ' 张';
  return { hours, cards: s.cards, steps: stepsOf(s, span(hours)),
    say: known === 1 ? [[`${num(s.known)} 张约 ${start} 开跑`], [`${num(s.known)} 张`, `约 ${start} 开跑`], [`约 ${start}`, '开跑']] : [[`${num(hours)} 小时内再开跑约 ${count}`], [`${num(hours)} 小时内`, `再开跑约 ${count}`], ['再开跑', `约 ${count}`]],
    tip(seconds, from = now()) {
      const t = from + seconds, [likely, sure] = s.upTo(seconds / 60);
      return { title: '到 ' + when(t), at: t, rows: [{ shape: 'none', name: '一半可能再开跑', value: num(likely) + ' 张' }, { shape: 'none', name: '八成可能至少', value: num(sure) + ' 张' }, { shape: 'hatch', color: 'currentColor', name: '还在排队', value: `约 ${num(s.cards - likely)} 张` }],
        foot: dark ? `其中 ${num(dark)} 张什么时候开跑说不准` : null };
    } };
}

/**
 * The first of these requests to start. p50: the minutes within which one of them has started in half of the cases. share: how likely it is
 * one of each project, the likeliest first. The request with the earliest time of its own is not the answer: several of them race, so
 * the first start comes sooner than any single one is expected, and it is seldom certain whose it is.
 */
export function first(list, eta) {
  const own = list.map((q) => ({ project: q.project, still: stillOf(eta.get(q.key)) })).filter((x) => x.still), none = (minutes) => own.reduce((p, x) => p * x.still(minutes), 1);
  if (!own.length || none(LONGEST) > 0.5) return null;
  const until = (share) => { let lo = 0, hi = LONGEST; while (hi - lo > 0.1) { const m = (lo + hi) / 2; if (none(m) > share) lo = m; else hi = m; } return hi; };
  const end = until(0.02), by = new Map(), N = 200;
  let all = 0;
  for (let k = 0; k < N; k++) {
    // In every short step: none has started before, and this one starts in it.
    const a = end * k / N, b = end * (k + 1) / N, before = none(a);
    for (const x of own) { const s = x.still(a), p = s > 0 ? before / s * (s - x.still(b)) : 0; by.set(x.project, (by.get(x.project) || 0) + p); all += p; }
  }
  return { p50: until(0.5), share: [...by].map(([id, p]) => [id, p / all]).sort((x, y) => y[1] - x[1]) };
}
