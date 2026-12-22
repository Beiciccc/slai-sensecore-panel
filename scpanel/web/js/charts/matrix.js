/* The cards of one run as rows in a basin, time from left to right: how hard each of them worked, and the reading of now at
 * the end of its row.
 *
 * h(Matrix, {
 *   label, rows: [{key, values: [0…1 or null], rests: [true where the card was judged to do nothing], text: what stands at its end}], t0, step, n, now: true when the last column is the present,
 *   ramp: ['--u', 4], selected: key, tip: (key, i) => content, onPick(key)
 * })
 * The height follows from the number of rows, the canvas fills the width.
 */

import { island } from '../core/dom.js';
import { clamp } from '../core/format.js';
import { unit } from '../core/size.js';
import { canvas, hideTip, pointer, ramp, showTip, timeTicks, tone } from './core.js';
import { basin } from './tile.js';

const ROOM = 156;                      // pixels all rows share, as long as none gets thicker or thinner than allowed
const pitchOf = (n) => clamp(ROOM / n, 5, 20) * unit();

function build(host, first) {
  let p = first, at = null, G = null;
  const cv = canvas(host, draw);
  cv.node.setAttribute('tabindex', '0');
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  const fit = () => { cv.node.setAttribute('aria-label', p.label || ''); host.style.setProperty('height', p.rows.length * pitchOf(p.rows.length) + 28 * unit() + 'px'); };
  fit();

  function measure(W) {
    const u = unit(), pitch = pitchOf(p.rows.length), named = pitch >= 12 * u, left = named ? 20 * u : 4 * u, right = W - (named && p.rows.some((r) => r.text) ? 40 : 4) * u;
    return { u, W, pitch, named, left, right, top: 4 * u, col: (right - left) / p.n, foot: 8 * u + p.rows.length * pitch };
  }

  function draw(ctx, W, H, dpr) {
    G = measure(W);
    const { u, pitch, named, left, right, top, col, foot } = G, color = ramp(...(p.ramp || ['--u', 4])), snap = (v) => Math.round(v * dpr) / dpr, gap = pitch >= 8 * u ? 2 : 1;
    basin(ctx, 0, 0, W, foot);
    ctx.textBaseline = 'middle';
    p.rows.forEach((r, k) => {
      const y = snap(top + k * pitch), high = snap(top + (k + 1) * pitch) - y - gap, middle = y + high / 2 + 0.5;
      r.values.forEach((v, i) => {
        if (v === null) return;
        const x = snap(left + i * col);
        ctx.fillStyle = r.rests && r.rests[i] ? tone('--warn') : color(v);
        ctx.fillRect(x, y, snap(left + (i + 1) * col) - x, high);
      });
      // Nothing was read: a thin line, which cannot be taken for a card that stood still.
      ctx.fillStyle = tone('--ink-4');
      for (let i = 0, j; i < p.n; i = j + 1) { j = i; if (r.values[i] !== null) continue; while (j + 1 < p.n && r.values[j + 1] === null) j++; const x = snap(left + i * col) + 2, end = snap(left + (j + 1) * col) - 2; if (end > x) ctx.fillRect(x, Math.round(middle), end - x, 1); }
      if (!named) return;
      ctx.fillStyle = tone(r.key === p.selected ? '--ink' : '--ink-3');
      ctx.font = `${r.key === p.selected ? 650 : 450} ${11 * u}px ${tone('--font')}`;
      ctx.textAlign = 'center';
      ctx.fillText(String(k + 1), left / 2, middle);
      ctx.textAlign = 'right';
      ctx.fillStyle = tone('--ink');
      ctx.fillText(r.text || '', W - 5 * u, middle);
    });
    for (const [key, width] of [[p.selected, 1.5], [at && at.key, 1]]) {
      const k = p.rows.findIndex((r) => r.key === key);
      if (k < 0) continue;
      ctx.strokeStyle = tone('--pick');
      ctx.lineWidth = width * u;
      ctx.strokeRect(left - 1.5, top + k * pitch - 1.5, right - left + 2, pitch - gap + 3);
    }
    ctx.font = `450 ${11 * u}px ${tone('--font')}`;
    ctx.fillStyle = tone('--ink-3');
    ctx.textAlign = 'center';
    const span = p.n * p.step;
    for (const k of timeTicks(p.t0, p.t0 + span, right - left, 60 * u)) {
      const x = left + (k.t - p.t0) / span * (right - left);
      if (x > left + 16 * u && x < right - (p.now ? 44 : 16) * u) ctx.fillText(k.text, x, foot + 11 * u);
    }
    if (!p.now) return;
    ctx.textAlign = 'right';
    ctx.font = `600 ${11 * u}px ${tone('--font')}`;
    ctx.fillStyle = tone('--ink');
    ctx.fillText('现在', right, foot + 11 * u);
  }

  const find = (X, Y) => G && Y >= G.top && Y < G.top + p.rows.length * G.pitch ? { key: p.rows[Math.floor((Y - G.top) / G.pitch)].key, i: clamp(Math.floor((X - G.left) / G.col), 0, p.n - 1) } : null;
  function light(next, x, y) {
    const moved = (at && at.key) !== (next && next.key);
    at = next;
    if (moved) cv.repaint();
    cv.node.style.setProperty('cursor', next && p.onPick ? 'pointer' : 'default');
    if (next && p.tip) showTip(host, x, y, p.tip(next.key, next.i));
    else hideTip(host);
  }
  const leave = () => light(null);
  pointer(cv.node, { move(X, Y, e) { light(find(X, Y), e.clientX, e.clientY); }, leave, hits: (X, Y) => !!p.onPick && !!find(X, Y), click(X, Y) { const f = find(X, Y); if (f && p.onPick) p.onPick(f.key); } });
  cv.node.addEventListener('keydown', (e) => {
    const step = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1] }[e.key];
    if (e.key === 'Escape' && at) { e.stopPropagation(); leave(); return; }
    if (e.key === 'Enter' && at && p.onPick) { p.onPick(at.key); return; }
    if (!step || !G) return;
    e.preventDefault();
    const row = p.rows.findIndex((r) => r.key === (at ? at.key : p.selected)), k = clamp(row + step[0], 0, p.rows.length - 1), i = clamp((at ? at.i : p.n - 1) + step[1], 0, p.n - 1), box = cv.node.getBoundingClientRect();
    light({ key: p.rows[k].key, i }, box.left + G.left + (i + 0.5) * G.col, box.top + G.top + (k + 1) * G.pitch);
  });
  cv.node.addEventListener('blur', leave);

  return {
    update(next) { if (next === p) return; p = next; if (at && !p.rows.some((r) => r.key === at.key)) leave(); fit(); cv.repaint(); },
    destroy() { cv.destroy(); hideTip(host); },
  };
}

export const Matrix = island({ create: build });
