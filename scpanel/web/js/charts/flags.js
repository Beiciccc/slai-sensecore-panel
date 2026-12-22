/* The reclaim waves over a chart of time. One sign on every page, so that a red flag always means the same: a triangle with the number
 * of cards that were taken.
 *
 * The numbers go by size, and the latest wave gets one as well where there is room. A larger wave never stands without a number beside a
 * smaller one that has one: it would read as if the number were its own. A number stands right of its flag, and left of it only where the
 * chart ends or a larger flag stands close by; with more than one cluster it always names its own. The rest are strokes that hang from the
 * upper edge, the longer the more cards they took; they take no room from anybody.
 *
 *   const list = flagsOf(waves, {x: (t) => px, from, to, most, letters, mine})
 *     waves: [{t, n, letter, mine}], from, to: the edges in px, most: so many numbers and no more, letters: say the cluster
 *     mine: where n counts everybody's cards, mine stand behind it, small: −63 我 −19. A flag without them took none of mine. Where they
 *     would cost a number, fewer waves speak: the largest, and the newest if it has room
 *     → [{w, X, text, sub, at, wide, tall}] from left to right; text, at (where it begins) and wide only for those with a flag
 *   svgFlags(list, {top, foot: (flag) => px}) → nodes, inkFlags(ctx, list, {top, foot, on: the wave that is pointed at})
 *     top: the upper edge of the drawing, the flags stand in the 16 units above it
 *   flagAt(list, X)          the flag or stroke under the pointer, or null
 */

import { svgEl } from '../core/dom.js';
import { num } from '../core/format.js';
import { unit } from '../core/size.js';
import { tone, wide } from './core.js';

export const HEAD = 25;                         // units a chart leaves free above its upper edge for them

/** How many numbers a range should have: all that fit within a day; over several days the largest ones say enough. */
export const numbersIn = (hours) => hours <= 30 ? 7 : 4;

export function flagsOf(waves, o) {
  const plain = placed(waves, o, false);
  if (!o.mine || !plain.some((f) => f.text && f.w.mine)) return plain;
  const count = (list) => list.filter((f) => f.text).length;
  // Some of the waves with mine behind them, or null where that costs one of them its number.
  const full = (some, most) => { const how = Object.assign({}, o, { most }), list = placed(some, how, true); return count(list) < count(placed(some, how, false)) ? null : list; };
  const all = full(waves, o.most), order = waves.slice().sort((a, b) => b.n - a.n || b.t - a.t), last = plain[plain.length - 1].w;
  if (all) return all;
  for (let k = Math.min(o.most || Infinity, order.length); k; k--) for (const some of [[...new Set([...order.slice(0, k), last])], order.slice(0, k)]) {
    const few = full(some, k);
    if (few && few.some((f) => f.text && f.sub)) return plain.map((f) => few.find((x) => x.w === f.w) || Object.assign(f, { text: null, sub: null }));
  }
  return plain;
}

function placed(waves, { x, from, to, most = Infinity, letters = false }, mine) {
  const u = unit(), all = waves.map((w) => ({ w, X: x(w.t), text: null, sub: null, at: 0, tall: 0 })).filter((f) => f.X >= from - 1 && f.X <= to + 1).sort((a, b) => a.X - b.X);
  if (!all.length) return all;
  const order = all.slice().sort((a, b) => b.w.n - a.w.n || b.X - a.X), taken = [], free = (a, b) => !taken.some(([l, r]) => l < b && r > a);
  for (const f of all) f.tall = (3 + 9 * Math.sqrt(f.w.n / Math.max(1, order[0].w.n))) * u;
  const say = (f) => {
    if (f.text || !f.w.n || !free(f.X - 12 * u, f.X + 6 * u)) return;
    const text = (letters && f.w.letter ? f.w.letter + '\u2002' : '') + '−' + num(f.w.n), sub = mine && f.w.mine ? `我 −${num(f.w.mine)}` : null, w = wide(text, 12 * u) + (sub ? wide(sub, 11 * u) + 5 * u : 0);
    const right = f.X + 7 * u, left = f.X - 7 * u - w, at = right + w <= to + 1 && free(right - 5 * u, right + w + 11 * u) ? right : left >= from && free(left - 11 * u, f.X + 16 * u) ? left : undefined;
    if (at === undefined) return;
    Object.assign(f, { text, sub, at, wide: w });
    taken.push([Math.min(at, f.X - 5 * u), Math.max(at + w, f.X + 5 * u)]);
  };
  for (const f of order) if (taken.length < most) say(f);
  const last = all[all.length - 1], bare = Math.max(0, ...all.filter((f) => !f.text).map((f) => f.w.n));
  for (const f of all) if (f.w.n < bare) f.text = null;
  if (!last.text) { taken.length = 0; for (const f of all) if (f.text) taken.push([Math.min(f.at, f.X - 5 * u), Math.max(f.at + f.wide, f.X + 5 * u)]); say(last); }
  return all;
}

const half = (v) => Math.round(v) + 0.5;

export function svgFlags(list, { top, foot }) {
  const u = unit();
  return list.map((f) => {
    const g = svgEl('g', { class: f.text ? 'mark' : 'mark is-small' }), X = half(f.X);
    if (!f.text) { g.appendChild(svgEl('line', { x1: X, x2: X, y1: top - 4 * u, y2: top - 4 * u + f.tall })); return g; }
    const say = svgEl('text', { class: 'mark-n', x: f.at, y: top - 6.5 * u });
    const cut = f.text.indexOf('−'), letter = svgEl('tspan', { class: 'mark-l' });
    letter.textContent = f.text.slice(0, cut);
    say.append(letter, f.text.slice(cut));
    if (f.sub) { const own = svgEl('tspan', { class: 'mark-sub', dx: 5 * u }); own.textContent = f.sub; say.append(own); }
    g.append(svgEl('line', { x1: X, x2: X, y1: top - 9 * u, y2: foot(f) }), svgEl('path', { d: `M${f.X - 4.2 * u} ${top - 14.5 * u}h${8.4 * u}l${-4.2 * u} ${6.4 * u}z` }), say);
    return g;
  });
}

export function inkFlags(ctx, list, { top, foot, on = null }) {
  const u = unit(), family = getComputedStyle(document.body).fontFamily;
  ctx.save();
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  for (const f of list) {
    const X = half(f.X), lit = on === f.w;
    ctx.strokeStyle = ctx.fillStyle = tone('--crit');
    ctx.lineWidth = lit ? 2 : 1;
    ctx.beginPath();
    ctx.moveTo(X, f.text ? top - 9 * u : top - 4 * u);
    ctx.lineTo(X, f.text || lit ? foot(f) : top - 4 * u + f.tall);
    ctx.stroke();
    if (!f.text) continue;
    ctx.beginPath();
    ctx.moveTo(f.X - 4.2 * u, top - 14.5 * u); ctx.lineTo(f.X + 4.2 * u, top - 14.5 * u); ctx.lineTo(f.X, top - 8.1 * u);
    ctx.fill();
    ctx.font = `650 ${12 * u}px ${family}`;
    const cut = f.text.indexOf('−'), letter = f.text.slice(0, cut);
    ctx.fillStyle = tone('--ink-3');
    ctx.fillText(letter, f.at, top - 6.5 * u);
    ctx.fillStyle = tone('--ink');
    const past = f.at + ctx.measureText(letter).width, main = f.text.slice(cut);
    ctx.fillText(main, past, top - 6.5 * u);
    if (!f.sub) continue;
    const end = past + ctx.measureText(main).width + 5 * u;
    ctx.font = `500 ${11 * u}px ${family}`;
    ctx.fillStyle = tone('--ink-2');
    ctx.fillText(f.sub, end, top - 6.5 * u);
  }
  ctx.restore();
}

/** The nearest pole answers, also one that hangs below the figure of its neighbour; then the figures. */
export function flagAt(list, X) {
  const u = unit(), off = (f) => Math.abs(f.X - X), near = list.reduce((a, b) => !a || off(b) < off(a) ? b : a, null);
  if (near && off(near) <= 5 * u) return near;
  return list.find((f) => f.text && X >= Math.min(f.at, f.X) && X <= Math.max(f.at + f.wide, f.X)) || (near && off(near) <= 10 * u ? near : null);
}
