/* What is likely to become of a card: how long the spot cards of its cluster are kept, and how long the runs of its name lasted. Every page
 * that says something about it asks here, so that they all reckon and speak in the same way.
 *
 * livesOn(cluster, quota)          how the spot cards of a cluster lived in the last three days: {name, n, curve: [[seconds, share, watched]], end,
 *                                  half: seconds or null, wave}, null when too little is known or the card is no spot card.
 *                                  share: of the cards that are so old, how many were not taken back; watched: how many came as far.
 *                                  The curve ends with the last moment that ten cards have reached: what one single card did is no record.
 *                                  Runs that ended by themselves leave the count when they end. So a share is a chance, and never
 *                                  "so many of those that started".
 * chanceOf(lives, age, more)       how likely a card of that age is not taken back within `more` seconds, null when too few came so far
 * chanceText(chance)               约 94%
 * outlook(lives, age)              the same as a row of facts(): [name, value, what it rests on], or null
 * halfText(lives)                  一半跑满 8.3 小时
 * stayText(lives, age)             the same for one card, in a sentence: 近 3 天在集群 A 跑到 7 小时的闲时卡，再过 6 小时约 69% 没被收回
 * fate(lives, {age, height})       the curve from now on, for the cards that got as far as this one: now it is all of them, and six hours
 *                                  from now the chance that the words name. Null when hardly any card has got so far, and then six hours more
 * usualRun(siblings, to)           how long the runs of a name usually go on, however they end: {s, least}, or null for fewer than four
 * earlier(run, siblings, {slot, to, color, most, tip, open, more})
 *                                  the runs of one name as rows, the latest first: when it began, how long it waited and ran, how it ended.
 *                                  Returns {head: the line that sums them up, rows}, or null when there is no other. `slot`: who asks.
 */

import { h, memo } from '../core/dom.js';
import { use } from '../core/data.js';
import { isNum, join, num, pctText, spanSec, when } from '../core/format.js';
import { clusterShort } from '../core/names.js';
import { keyOf } from '../core/runs.js';
import { lastAt, told } from '../charts/core.js';
import { CurveChart } from '../charts/curve.js';
import { lifeOf } from '../charts/lanes.js';
import { halfLife, hoursAlong, lifeBar, lifeScale } from '../charts/lives.js';
import { icon } from './icons.js';

const HOUR = 3600;
export const MORE = 6 * HOUR;             // the time ahead for which a chance is given
const SOME = 10;                          // cards that have to have come so far before one is given

const known = new WeakMap();
export function livesOn(cluster, quota = 'SPOT') {
  if (!/spot/i.test(quota || '')) return null;
  const a = use('/api/spot', { hours: 72 }, { every: 60 }).data;
  if (!a) return null;
  if (!known.has(a)) known.set(a, new Map(a.clusters.map(({ name, mood, survival: s }) => {
    const all = ((s && s.curve) || []).map(([minutes, share, watched]) => [minutes * 60, share, watched]), curve = all.filter(([, share, watched]) => (isNum(watched) ? watched : s.n * share) >= SOME);
    if (curve.length < 4) return [name, null];
    const end = curve[curve.length - 1][0], half = isNum(s.median_min) && s.median_min * 60 <= end ? s.median_min * 60 : null;
    return [name, { name: clusterShort(name), n: s.n, curve, end, half, tail: isNum(s.tail_min) ? s.tail_min * 60 : null, wave: mood === 'reclaiming' }];
  })));
  return known.get(a).get(cluster) || null;
}

const point = (l, age) => l.curve[Math.max(0, lastAt(l.curve, age, (q) => q[0]))];
/** The share that was not taken back by that age: the record goes in steps, one for every card that was. */
export const leftAt = (l, age) => point(l, age)[1];
/* Very long runs are rare: from `tail` on the record is that of two weeks. */
const record = (l, age) => `近 ${l.tail && age >= l.tail ? 14 : 3} 天`;
/** How many came so far. A record without these numbers only knows how many would have, had none of them ended by itself. */
const watched = (l, age) => { const [, share, n] = point(l, age); return age > l.end ? 0 : isNum(n) ? n : Math.floor(l.n * share); };

export function chanceOf(l, age, more = MORE) {
  if (!l || !isNum(age) || watched(l, age) < SOME || age + more > l.end) return null;
  const now = leftAt(l, age);
  return now > 0 ? leftAt(l, age + more) / now : null;
}
/* The records never prove that a card stays, or that it goes. */
export const chanceText = (v) => v >= 0.95 ? '95% 以上' : v < 0.05 ? '不到 5%' : `约 ${num(v * 100)}%`;
/** The same, taken apart for a large figure: ['约', '69', '%']. */
export const chanceFigure = (v) => /^(\D*)([\d.]+)(.*)$/.exec(chanceText(v)).slice(1).map((x) => x.trim());

/** While its cluster takes cards back the record only says what is usual. */
export function outlook(l, age) {
  if (!l) return null;
  const v = chanceOf(l, age);
  return ['6 小时内不被收回', v === null ? '说不准' : l.wave ? ['现在说不准', h('span', { class: 'also' }, '，' + join('平时', chanceText(v)))] : chanceText(v), basis(l, age)];
}
const basis = (l, age) => { const n = watched(l, age); return `${n < SOME ? `${record(l, age)} ${l.name} 的闲时任务，跑到这么久的不到 ${SOME} 个` : `按${record(l, age)} ${join(l.name, '里')}跑到这么久的 ${num(n)} 个闲时任务算`}${l.wave ? '。它正在回收，现在说不准' : ''}`; };

export const halfText = (l) => l.half ? `一半跑满 ${spanSec(l.half)}` : `一半以上跑满 ${spanSec(l.end)}`;

export function stayText(l, age) {
  const v = chanceOf(l, age), so = join(record(l, age) + '在', l.name, `跑到 ${spanSec(age)}的闲时卡`);
  if (v !== null) return [so + '，' + join('再过 6 小时', chanceText(v)).slice(0, -chanceText(v).length), h('b', null, chanceText(v)), ' 没被收回'];
  return watched(l, age) < SOME ? `${so}不到 ${SOME} 张，还能留多久说不准` : `${so}，再过 6 小时怎样还没有记录`;
}

/** From now on, in hours: of the cards that got as far as this one, how many are not taken back. What lies behind it is only hinted at. */
export function fate(l, { age, height = 126 }) {
  const v = chanceOf(l, age);
  if (v === null) return null;
  const ahead = Math.min(24 * HOUR, l.end - age), now = leftAt(l, age), to = ahead / HOUR, from = -Math.min(age / HOUR, to * 0.22), pct = (x) => pctText(x * 100, 0), said = join(l.wave ? '平时' : '6 小时后', chanceText(v));
  const points = [[0, 1], ...l.curve.filter((q) => q[0] > age && q[0] <= age + ahead).map((q) => [(q[0] - age) / HOUR, q[1] / now])];
  return h(CurveChart, { label: `和它跑得一样久的卡，从现在起还没被收回的比例，${said}`, height, x0: from, x1: to, ticks: [[0, '现在'], ...hoursAlong(ahead, 0.2).map((n) => [n, `${num(n)} 小时后`])], max: 1, coarse: true, axis: pct, format: pct,
    at: (x) => x < 0 ? '它已经跑过这里' : `再过 ${spanSec(x * HOUR)}`,
    series: [{ id: 'been', name: '', color: 'var(--ink-4)', fill: true, quiet: true, muted: true, points: [[from, 1], [0, 1]] }, { id: 'left', name: '还没被收回', color: 'var(--ink-2)', step: true, fill: true, points }],
    marks: [{ x: 0, name: '', y: 1 }, { x: MORE / HOUR, name: said, y: v }] });
}
export const FATE_NOTE = (l, age = 0) => `只看被收回的，自己跑完的不算。${l.tail && age >= l.tail ? '跑了这么久的不多，看的是近 14 天的任务' : `近 3 天的 ${num(l.n)} 个闲时任务`}`;

export const usualRun = (siblings, to) => memo('fate.usual', [siblings, Math.floor(to / 600)], () => { const list = siblings.filter((r) => isNum(r.started)).map((r) => lifeOf(r, to)); return list.length > 3 ? halfLife(list) : null; });

const END = { taken: ['taken', 'crit', '被收回'], failed: ['failed', '', '失败'], done: ['done', '', '跑完'], stopped: ['stopped', '', '停掉'], running: ['running', '', '还在跑'] };
export function earlier(run, siblings, { slot, to, color, most = 8, tip, open, more }) {
  const key = keyOf(run), { all, shown, taken, usual, scale } = memo('fate.' + slot, [siblings, key, run.ended, to, most], () => {
    const list = [run, ...siblings.filter((r) => keyOf(r) !== key)].filter((r) => isNum(r.started)).map((r) => Object.assign(lifeOf(r, to), { key: keyOf(r), of: r })).sort((a, b) => b.of.started - a.of.started);
    // This one always has its row, also when it is older than the last ones.
    const at = list.findIndex((r) => r.key === key), some = at < most ? list.slice(0, most) : [...list.slice(0, most - 1), list[at]];
    return { all: list, shown: some, taken: list.filter((r) => r.state === 'taken').length, usual: list.length > 3 ? halfLife(list) : null, scale: some.length ? lifeScale('fate.' + slot, some) : null };
  });
  if (!all.some((r) => r.key !== key)) return null;
  const rest = all.length - shown.length;
  return { n: all.length, head: `最近 ${num(all.length)} 次${taken ? `，${num(taken)} 次被收回` : ''}${usual ? `，一般跑 ${spanSec(usual.s)}${usual.least ? '以上' : ''}` : ''}`,
    rows: h('div', { class: 'past' }, h('ol', { style: scale.lines }, shown.map((r) => { const [sign, tone, word] = END[r.state] || END.stopped;
      return h('li', { key: r.key }, h('button', Object.assign({ type: 'button', 'aria-current': r.key === key ? 'true' : null, 'aria-label': `${when(r.of.started, to)} 开跑，跑了 ${spanSec(r.ran)}，${word}`, onclick: (e) => open(r.of, e.currentTarget) }, tip ? told(() => tip(r.of)) : null),
        h('span', null, when(r.of.started, to)), lifeBar(r, scale, color), h('span', { class: 'past-end' }, icon(sign, tone), spanSec(r.ran)))); })),
    rest && more ? h('button', { type: 'button', class: 'past-more', onclick: more }, `另外 ${num(rest)} 次`) : null) };
}
