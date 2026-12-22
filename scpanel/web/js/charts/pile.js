/* Runs that are too many side by side to be told apart, as when all jobs of somebody have the same name: how many cards they had and
 * asked for over time. From below stand the cards of the runs that still go on, those of the runs that are over, and as an outline
 * those that were waited for; what a filter does not mean stands pale above them. Where cards were taken away the falling edge is red, as
 * high as the cards were many.
 *
 * pile(runs, x, width, lit): what stands in every column of pixels, for runs as laid() makes them and x(seconds) → pixels; `held` is
 *   the most cards that were in use at once, `most` with those that were asked for.
 * drawPile(ctx, made, {base, room, color, over, u}): `base` is the lower edge, `room` the height of the highest column.
 * pileAt(runs, t, level, most, lit): {run, held, asked}: who stands so high, from 0 to 1 of `most`, at the moment t, and the cards of all.
 */

import { clamp } from '../core/format.js';
import { tone } from './core.js';

const ON = 0, OVER = 1, WAIT = 2, PALE = 3;

export function pile(runs, x, width, lit) {
  const n = Math.max(1, Math.round(width)), tops = [ON, OVER, WAIT, PALE].map(() => new Float64Array(n + 1)), falls = new Map(), turns = [];
  /* From one moment to another, at least one column; the column in which it ends. */
  const add = (kind, a, e, cards) => {
    const i = clamp(Math.round(a), 0, n), j = clamp(Math.round(e), Math.min(i + 1, n), n);
    if (e > 0 && a < n) { tops[kind][i] += cards; tops[kind][j] -= cards; }
    return j;
  };
  for (const b of runs) {
    const pale = lit && !lit(b), from = x(b.from), end = b.until === null ? n : x(b.until), start = b.start === null ? end : x(b.start);
    if (start - from >= 0.5) add(pale ? PALE : WAIT, from, start, b.gpus);
    if (b.start === null) continue;
    if (!pale && b.of.gpus > 0 && end > 0 && start < n) turns.push([Math.max(0, start), b.of.gpus], [end, -b.of.gpus]);
    const j = add(pale ? PALE : b.until === null ? ON : OVER, start, end, b.gpus);
    if (pale || end <= 0 || (b.end !== 'taken' && b.end !== 'failed')) continue;
    const f = falls.get(j) || { taken: 0, failed: 0 };
    f[b.end] += b.gpus;
    falls.set(j, f);
  }
  // From what comes and goes to what stands there, then each kind upon the one before it.
  for (const list of tops) for (let i = 1; i <= n; i++) list[i] += list[i - 1];
  for (let kind = OVER; kind <= PALE; kind++) for (let i = 0; i <= n; i++) tops[kind][i] += tops[kind - 1][i];
  // From the times and not from the columns: what follows each other within one was not in use at once.
  let held = 0, on = 0;
  for (const [, cards] of turns.sort((a, b) => a[0] - b[0] || a[1] - b[1])) held = Math.max(held, on += cards);
  return { n, tops, falls, held, most: Math.max(1, ...tops[PALE]) };
}

export function drawPile(ctx, { n, tops, falls, most }, { base, room, color, over, u }) {
  const y = (cards) => base - cards / most * room, ground = new Float64Array(n + 1);
  const area = (low, high) => {
    ctx.beginPath();
    for (let i = 0; i < n; i++) { ctx.lineTo(i, y(high[i])); ctx.lineTo(i + 1, y(high[i])); }
    for (let i = n - 1; i >= 0; i--) { ctx.lineTo(i + 1, y(low[i])); ctx.lineTo(i, y(low[i])); }
  };
  ctx.fillStyle = ctx.strokeStyle = color;
  for (const [kind, strength] of [[ON, 1], [OVER, over], [PALE, 0.16]]) { ctx.globalAlpha = strength; area(kind ? tops[kind - 1] : ground, tops[kind]); ctx.fill(); }
  ctx.save();
  area(tops[OVER], tops[WAIT]);
  ctx.clip();
  ctx.globalAlpha = 0.8;
  ctx.lineWidth = 2 * u;
  ctx.stroke();
  ctx.restore();
  ctx.globalAlpha = 1;
  for (const [j, f] of falls) {
    let top = tops[OVER][j - 1];
    for (const end of ['taken', 'failed']) {
      if (!f[end]) continue;
      ctx.fillStyle = tone(end === 'taken' ? '--crit' : '--ink');
      ctx.fillRect(j - 2.5 * u, y(top), 2.5 * u, Math.max(3 * u, y(top - f[end]) - y(top)));
      top -= f[end];
    }
  }
}

/* What ends next stands on top of its kind, so that a falling edge is made of those that fell. */
export function pileAt(runs, t, level, most, lit) {
  const kinds = [[], [], [], []], sum = (list) => list.reduce((n, b) => n + (b.of.gpus || 0), 0), last = (b) => b.until ?? Infinity;
  for (const b of runs) {
    if (b.from > t || last(b) <= t) continue;
    kinds[lit && !lit(b) ? PALE : b.start === null || b.start > t ? WAIT : b.until === null ? ON : OVER].push(b);
  }
  kinds[OVER].sort((a, b) => b.until - a.until);
  const all = kinds.flat(), on = [...kinds[ON], ...kinds[OVER]];
  let below = 0;
  return { run: all.find((b) => (below += b.gpus) > level * most) || null, held: sum(on), asked: sum(kinds[WAIT]) };
}
