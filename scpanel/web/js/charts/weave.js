/* The course of every card below its tray: one column per card, the oldest at the left, time running down from the present.
 *
 * h(Weave, {
 *   label, lanes: the object the wall told where its trays stand, gutter: room for the names of the hours,
 *   groups: [{id, name, color, cards: [{key, tail, head: the end of its name and what stands before it, written below a column that is wide enough, values: [0…1 or null, oldest first],
 *      rests: [which of them lie in a time without work]}]}],
 *   t0, step, n, ramp: ['--u', 4],
 *   name: what the colours are, written below the word for the present,
 *   selected, over, focus: Set of keys or null, tip: (key, i) => content, onPick(key), onHover(key or null)
 * })
 * With more than one line of trays there is no place below each of them; then the groups share the width by their cards.
 * Where one or two readings are missing the one before them lasts until the next, as a longer piece: a darker one would be read as a card that
 * did less. A longer time without any is a thin line.
 */

import { el, island } from '../core/dom.js';
import { clamp, clock, isNum, monthDay } from '../core/format.js';
import { unit } from '../core/size.js';
import { canvas, endsIn, hasTip, hideTip, pointer, ramp, setCursor, showTip, tone } from './core.js';

const LEAST = 0.1;                     // a reading is never as dark as the ground
export const BRIDGE = 2;                // so many missing readings in a row are bridged

function build(host, first) {
  let p = first, at = null, cols = [], G = null;
  host.classList.add('weave');
  const box = el('div', { class: 'weave-in' });
  host.appendChild(box);
  const cv = canvas(box, draw);
  cv.node.setAttribute('tabindex', '0');
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  cv.node.setAttribute('aria-label', p.label || '');

  /* Where every group stands. Below a tray, the cards of one column of tiles are the columns under it, in the same order. */
  function places(W, u) {
    const known = p.lanes ? p.lanes.get() : new Map(), groups = p.groups.filter((g) => g.cards.length), out = [];
    const all = groups.reduce((s, g) => s + g.cards.length, 0), gap = 10 * u, free = W - p.gutter * u - gap * (groups.length - 1);
    let x = p.gutter * u;
    for (const g of groups) {
      const r = known.size === groups.length && known.get(g.id), w = r ? r.w : free * g.cards.length / all;
      out.push({ g, x: r ? r.x : x, w, tray: r || null });
      x += w + gap;
    }
    return out;
  }

  function draw(ctx, W, H, dpr) {
    const u = unit(), color = ramp(...(p.ramp || ['--u', 4])), nothing = tone('--warn'), well = tone('--well'), snap = (v) => Math.round(v * dpr) / dpr;
    const spots = places(W, u), wide = Math.min(...spots.map((s) => s.tray ? s.tray.each : 0)), all = spots.flatMap((s) => s.g.cards);
    // All columns have their names below them, or none of them has.
    const ends = wide >= 30 * u && all.some((c) => c.tail) ? endsIn(all, wide - 5 * u, 11 * u) : null, said = ends && all.every((c) => !c.tail || ends.get(c.key)) ? ends : null;
    const top = 3 * u, bottom = H - (said ? 16 : 2) * u, high = bottom - top, y = (i) => snap(bottom - i / p.n * high), gapY = high / p.n >= 4 ? 1 / dpr * Math.min(2, dpr) * 0.5 : 0;
    cols = [];
    G = { top, high, u };
    // The hours, at the left.
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    const span = p.n * p.step, t1 = p.t0 + span, every = [1, 2, 3, 6, 12, 24].find((h) => high * h * 3600 / span >= 26 * u) || 24;
    ctx.font = `600 ${11 * u}px ${tone('--font')}`;
    ctx.fillStyle = tone('--ink');
    ctx.fillText('现在', 0, top + 6 * u);
    ctx.font = `450 ${11 * u}px ${tone('--font')}`;
    if (p.name) { ctx.fillStyle = tone('--ink-2'); ctx.fillText(p.name, 0, top + 20 * u); }
    for (let t = Math.floor(t1 / 3600) * 3600; t > p.t0; t -= 3600) {
      const d = new Date(t * 1000);
      if (d.getHours() % every) continue;
      const Y = top + (t1 - t) / span * high;
      if (Y < top + (p.name ? 35 : 20) * u || Y > bottom - 5 * u) continue;
      ctx.fillStyle = tone(d.getHours() ? '--ink-2' : '--ink');
      ctx.fillText(d.getHours() ? clock(t) : monthDay(t), 0, Y);
    }
    for (const { g, x, w, tray } of spots) {
      // Below a tray the columns of one column of tiles have its width, and the same space between them as the tiles have.
      const pad = 3 * u, n = g.cards.length, own = tray ? tray.each : Math.min((w - 2 * pad) / n, 26 * u), gapX = own >= 5 ? 1 : own >= 3 ? 0.5 : 0;
      const at0 = (i) => tray ? tray.x + tray.pad + Math.floor(i / tray.rows) * tray.pitch + (i % tray.rows) * own : x + pad + i * own;
      const lefts = g.cards.map((_, i) => snap(at0(i))), rights = g.cards.map((_, i) => snap(at0(i) + own) - (tray && (i + 1) % tray.rows === 0 ? 0 : gapX));
      // The basin follows the cards: it is as deep as each of them is old.
      const born = g.cards.map((c) => { const i = c.values.findIndex((v) => v !== null && v !== undefined); return i < 0 ? p.n : i; });
      ctx.fillStyle = well;
      g.cards.forEach((c, k) => { if (born[k] >= p.n) return; const y1 = y(born[k]), from = lefts[k] - (k ? 0 : pad); ctx.fillRect(from, top - pad, (k < n - 1 ? lefts[k + 1] : rights[k]) + pad - from, Math.max(pad * 2, y1 - top + 2 * pad)); });
      g.cards.forEach((c, k) => {
        cols.push({ key: c.key, card: c, x: lefts[k], w: rights[k] - lefts[k], end: born[k] >= p.n ? top + 6 * u : y(born[k]) });
        ctx.globalAlpha = p.focus && !p.focus.has(c.key) ? 0.2 : 1;
        const wideK = rights[k] - lefts[k];
        for (let i = born[k]; i < p.n; i++) {
          const v = c.values[i], y1 = y(i);
          if (isNum(v)) {
            ctx.fillStyle = c.rests && c.rests[i] ? nothing : color(Math.max(LEAST, v));
            ctx.fillRect(lefts[k], y(i + 1), wideK, y1 - y(i + 1) - gapY);
            continue;
          }
          let j = i;
          while (j + 1 < p.n && !isNum(c.values[j + 1])) j++;
          const top0 = y(j + 1), before = c.values[i - 1];
          if (j - i < BRIDGE) {
            ctx.fillStyle = c.rests && c.rests[i - 1] ? nothing : color(Math.max(LEAST, before));
            ctx.fillRect(lefts[k], top0, wideK, y1 - top0);
          } else {
            ctx.fillStyle = tone('--ink-4');
            ctx.fillRect(snap(lefts[k] + wideK / 2 - 0.5), top0 + gapY, 1, y1 - top0 - 2 * gapY);
          }
          i = j;
        }
        if (said && said.get(c.key)) {
          ctx.textAlign = 'center';
          ctx.fillStyle = tone('--ink-2');
          ctx.fillText(said.get(c.key), (lefts[k] + rights[k]) / 2, H - 6 * u);
        }
      });
      ctx.globalAlpha = 1;
    }
    for (const c of cols) {
      if (c.key !== p.selected && c.key !== p.over && !(at && at.key === c.key)) continue;
      ctx.strokeStyle = tone('--ink');
      ctx.lineWidth = c.key === p.selected ? 2 : 1.25;
      ctx.strokeRect(c.x - 1.5, top - 1.5, c.w + 3, c.end - top + 3);
    }
  }

  const find = (X, Y) => { if (!G) return null; const c = cols.find((q) => X >= q.x - 1 && X < q.x + q.w + 1.5); return c && Y >= 0 ? { key: c.key, i: clamp(Math.floor((1 - (Y - G.top) / G.high) * p.n), 0, p.n - 1), x: c.x } : null; };
  function point(next, x, y) {
    if ((at && at.key) !== (next && next.key)) { at = next; if (p.onHover) p.onHover(next ? next.key : null); cv.repaint(); }
    at = next;
    if (!next) { hideTip(host); setCursor(null, null); return; }
    setCursor(p.t0 + (next.i + 0.5) * p.step, host);
    const c = p.tip && p.tip(next.key, next.i);
    if (c) showTip(host, x, y, c); else hideTip(host);
  }
  pointer(cv.node, { move(X, Y, e) { point(find(X, Y), e.clientX, e.clientY); }, leave() { point(null); }, hits: (X, Y) => !!p.onPick && !!find(X, Y), click(X, Y) { const c = find(X, Y); if (c && p.onPick) p.onPick(c.key); } });
  cv.node.addEventListener('keydown', (e) => {
    const k = cols.findIndex((c) => c.key === ((at && at.key) || p.selected)), dx = { ArrowLeft: -1, ArrowRight: 1 }[e.key], dy = { ArrowUp: 1, ArrowDown: -1 }[e.key];
    if (e.key === 'Escape' && at && hasTip(host)) { e.stopPropagation(); point(null); return; }
    if (e.key === 'Enter' && at) { if (p.onPick) p.onPick(at.key); return; }
    if (!dx && !dy) return;
    e.preventDefault();
    const c = cols[clamp(k + (dx || 0), 0, cols.length - 1)], i = clamp((at ? at.i : p.n - 1) + (dy || 0), 0, p.n - 1), b = cv.node.getBoundingClientRect();
    point({ key: c.key, i }, b.left + c.x + c.w, b.top + G.top + (1 - i / p.n) * G.high);
  });
  cv.node.addEventListener('blur', () => point(null));
  const off = p.lanes ? p.lanes.on(() => cv.repaint()) : () => {};
  return {
    update(next) { p = next; cv.node.setAttribute('aria-label', p.label || ''); cv.repaint(); },
    destroy() { off(); cv.destroy(); hideTip(host); },
  };
}

export const Weave = island({ create: build });
