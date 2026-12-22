/* The plate at the foot of 时间线: how many cards were in use over all that is loaded, lying in the order of the lanes above it, and
 * below the line what waited, hollow and on the same scale. Right of the present the queue gets shorter by what is likely to start.
 * On it lies the window that the lanes show; it can be moved and stretched, and as long as it is the whole, pulling takes out a piece.
 *
 * h(Strip, {
 *   label, load: levels(...), parts: [{id, color}] as in its rows, the first one lies on top, part: the id that alone is lit, or null,
 *   queue: levels(...) of all that waits, waves: [{t, n}], from, to: what is loaded, far: as in the lanes (gantt.js), t0, t1: the window,
 *   ahead: {cards: all that wait now, steps: core/queue.js, say: [[lines of a text], …] the longest first}, or null,
 *   tip: (t) => content, also for moments still to come, spanTip: (t0, t1) => content, text: (t0, t1) => string, onWindow(t0, t1, smooth)
 * })
 */

import { el, h, island, render } from '../core/dom.js';
import { clamp, clock, monthDay, num, when } from '../core/format.js';
import { rem, unit } from '../core/size.js';
import { canvas, cursor, hideTip, linear, onCursor, pointer, setCursor, showTip, tone, valueTicks, wide } from './core.js';
import { atLeast, axisOf, inkHours, placeTime, SHORTEST } from './gantt.js';

const HOURS = 2.2, PAD = 0.3;               // rem for the hours below the plot, and what the basin reaches beyond it

/* Thin lines rising to the right over a part of the drawing. */
function hatch(ctx, path, rule, { x0, x1, y0, y1 }, step) {
  ctx.save();
  ctx.clip(path, rule);
  ctx.beginPath();
  for (let X = x0 - (y1 - y0); X < x1; X += step) { ctx.moveTo(X, y1); ctx.lineTo(X + y1 - y0, y0); }
  ctx.stroke();
  ctx.restore();
}

function buildStrip(host, first) {
  let p = first, G = null, W = 0, drag = null, picked = null, covered = null, due = 0;
  host.classList.add('ft');
  const cv = canvas(host, draw), row = el('div', { class: 'ft-hours' }), hours = canvas(row, drawHours), says = el('div', { class: 'ft-says' }), box = el('div', { class: 'ft-box' }), dims = [el('i'), el('i')], win = el('div', { class: 'ft-win', tabindex: '0', role: 'group' }), said = el('b'), hair = el('i', { class: 'ft-hair', hidden: true }, said);
  const edges = [['is-from', '开始时间'], ['is-to', '结束时间']].map(([cls, name]) => el('button', { type: 'button', class: 'ft-edge ' + cls, 'aria-label': name }));
  win.append(...edges);
  box.append(...dims, win);
  host.append(row, says, box, hair);

  const live = () => p.t1 >= p.to - 30, whole = () => p.t0 <= p.from + 30 && live(), scale = () => axisOf({ to: p.to, t0: p.from, t1: p.to, far: p.far }, W);

  /* ------------------------------------------------------------- drawing */

  function draw(ctx, w, H) {
    W = Math.round(w);                       // a new width comes here first
    const u = rem(1), ax = scale(), top = 0.8 * u, foot = H - HOURS * u, room = foot - top, deep = Math.max(p.queue.most, p.ahead ? p.ahead.cards : 0);
    // The word for what waits needs a line, however few those are.
    const ticks = valueTicks(p.load.most, room > 11 * u ? 3 : 2), line = 1.8 * u, low = deep ? -Math.max(deep * 1.04, line * ticks.max / Math.max(line, room - line)) : 0, y = linear(low, ticks.max, foot, top);
    G = { ax, y, base: Math.round(y(0)), foot, deep };
    ctx.fillStyle = tone('--well');
    ctx.beginPath();
    ctx.roundRect(ax.x0 - PAD * u, 0, ax.now - ax.x0 + 2 * PAD * u, foot, 0.2 * u);
    ctx.fill();
    grid(ctx, ticks, u);
    stack(ctx);
    if (deep) queue(ctx);
    if (p.ahead && ax.x1 > ax.now + 2) ahead(ctx, u);
    ctx.fillStyle = tone('--line-2');
    ctx.fillRect(ax.x0, G.base, ax.x1 - ax.x0, 1);
    if (ax.x1 > ax.now + 2) { ctx.fillStyle = tone('--ink-2'); ctx.fillRect(Math.round(ax.now), 0, 1, foot); }
    const most = p.waves.reduce((n, v) => Math.max(n, v.n), 1);
    ctx.fillStyle = tone('--crit');
    for (const v of p.waves) ctx.fillRect(Math.round(ax.x(v.t)), 0, 1.25, (3 + 9 * Math.sqrt(v.n / most)) * unit());
    speak();
  }
  /* The hours have a sheet of their own, because they make room for the time that is pointed at. */
  function drawHours(ctx, w, H) {
    const ax = scale();
    inkHours(ctx, ax, H - 0.6 * rem(1), { own: whole() ? [] : ends(ax, rem(1)), covered });
  }

  /* When the window begins and ends, in the row of the hours; close together as one text. */
  function ends(ax, u) {
    const [a, b] = picked || [p.t0, p.t1], now = b >= p.to - 30;
    if (!now && ax.x(b) - ax.x(a) < 9 * u) return [[(a + b) / 2, `${when(a)}–${monthDay(a) === monthDay(b) ? clock(b) : when(b)}`]];
    return now ? [[a, when(a)]] : [[a, when(a)], [b, when(b)]];
  }

  function grid(ctx, ticks, u) {
    const { ax, y, base, foot, deep } = G;
    for (const k of ax.ticks) if (Math.abs(ax.x(k.t) - ax.now) > 2 && k.t > p.from) { ctx.fillStyle = tone(k.day ? '--line-2' : '--line'); ctx.fillRect(Math.round(ax.x(k.t)), 0, 1, foot); }
    ctx.font = `400 ${1.1 * u}px ${tone('--font')}`;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    const say = (text, Y) => { ctx.fillStyle = tone('--ink-3'); ctx.fillText(text, ax.x0 - 0.9 * u, Y); };
    for (const v of ticks.values) {
      const Y = Math.round(y(v));
      ctx.fillStyle = tone('--line');
      if (v) ctx.fillRect(ax.x0, Y, ax.x1 - ax.x0, 1);
      say(num(v), Y + 0.5);
    }
    if (deep && y(-deep) - base > 1.5 * u) say(num(deep), y(-deep) - 0.2 * u);
    ctx.textBaseline = 'alphabetic';
  }

  /* The levels as steps: changes closer together than half a pixel are drawn as one. */
  function steps(level) {
    const { ax } = G, xs = [ax.x0], rows = [level.at(p.from)];
    level.times.forEach((t, i) => {
      const X = ax.x(t);
      if (t <= p.from || X > ax.now) return;
      if (X - xs[xs.length - 1] < 0.5) rows[rows.length - 1] = level.rows[i];
      else { xs.push(X); rows.push(level.rows[i]); }
    });
    return { xs: [...xs, ax.now], rows };
  }

  function stack(ctx) {
    const { y } = G, { xs, rows } = steps(p.load), under = rows.map(() => 0);
    for (let k = p.parts.length - 1; k >= 0; k--) {
      const q = p.parts[k], off = p.part && p.part !== q.id, up = new Path2D(), area = new Path2D();
      rows.forEach((row, j) => {
        const Y = y(under[j] + row[k]);
        area.lineTo(xs[j], Y);
        area.lineTo(xs[j + 1], Y);
        if (!row[k]) return;
        if (j && rows[j - 1][k]) up.lineTo(xs[j], Y); else up.moveTo(xs[j], Y);
        up.lineTo(xs[j + 1], Y);
      });
      for (let j = rows.length - 1; j >= 0; j--) { area.lineTo(xs[j + 1], y(under[j])); area.lineTo(xs[j], y(under[j])); }
      ctx.fillStyle = ctx.strokeStyle = tone(q.color);
      ctx.globalAlpha = off ? 0.12 : 0.42;
      ctx.fill(area);
      ctx.globalAlpha = off ? 0.3 : 1;
      ctx.lineWidth = 1.5;
      ctx.stroke(up);
      rows.forEach((row, j) => { under[j] += row[k]; });
    }
    ctx.globalAlpha = 1;
  }

  /* Hollow: a place cut out of the basin, with an outline. */
  function queue(ctx) {
    const { y, base } = G, { xs, rows } = steps(p.queue), edge = new Path2D();
    edge.moveTo(xs[0], base);
    rows.forEach(([n], j) => { const Y = n ? y(-n) : base; edge.lineTo(xs[j], Y); edge.lineTo(xs[j + 1], Y); });
    edge.lineTo(xs[xs.length - 1], base);
    ctx.fillStyle = tone('--surface');
    ctx.fill(edge);
    ctx.strokeStyle = tone('--ink-3');
    ctx.lineWidth = 1.25;
    ctx.stroke(edge);
  }

  /* The queue goes on below the line and gets shorter: hatched what probably still waits then, and lighter what may. */
  function ahead(ctx, u) {
    const { ax, y, base } = G, { cards, steps: said2, say } = p.ahead, X0 = ax.now, X1 = ax.x1, rest = (v) => y(-Math.max(0, cards - v)), deepest = rest(0);
    const edge = (s, path = new Path2D()) => {
      let Y = deepest;
      path.lineTo(X0, Y);
      for (const [sec, v] of s ? s.points : []) {
        const X = Math.min(X1, ax.x(p.to + sec));
        if (!s.line) path.lineTo(X, Y);
        path.lineTo(X, Y = rest(v));
        if (X >= X1) break;
      }
      path.lineTo(X1, Y);
      return path;
    }, area = (s, path = new Path2D()) => { path.moveTo(X0, base); edge(s, path); path.lineTo(X1, base); path.closePath(); return path; };
    const likely = said2.find((s) => !s.dense), sure = said2.find((s) => s.dense), frame = { x0: X0, x1: X1, y0: base, y1: deepest };
    ctx.strokeStyle = tone('--ink-3');
    ctx.lineWidth = 1;
    ctx.globalAlpha = 0.5;
    if (cards) hatch(ctx, area(likely, area(sure)), 'evenodd', frame, 0.7 * u);
    ctx.globalAlpha = 1;
    if (cards) hatch(ctx, area(likely), 'nonzero', frame, 0.42 * u);
    ctx.lineWidth = 1.25;
    ctx.stroke(edge(likely));
    const lines = say.find((l) => l.every((text) => wide(text, 1.2 * u) <= X1 - X0 - 0.8 * u));
    if (!lines) return;
    ctx.font = `500 ${1.2 * u}px ${tone('--font')}`;
    ctx.textAlign = 'left';
    ctx.fillStyle = tone('--ink-2');
    lines.forEach((text, i) => ctx.fillText(text, X0 + 0.8 * u, base - 0.8 * u - (lines.length - 1 - i) * 1.6 * u));
  }

  /* How many cards were in use and waited at the moment that is pointed at, else at the end of the window, as beside the lanes. */
  const speak = () => { if (!due) due = requestAnimationFrame(readout); };
  function readout() {
    due = 0;
    if (!G) return;
    const past = cursor.t !== null && cursor.t <= p.to ? cursor.t : live() ? null : p.t1, t = past ?? p.to, say = (key, name, n, top) => h('p', { key, class: 'ft-' + key, style: { top: Math.round(top) + 'px' } }, h('span', null, name), h('b', null, num(n)), h('span', null, '张'));
    render(says, [say('used', '在用', p.load.total(t), 0), past === null ? null : h('small', { key: 'at' }, when(past)), G.deep ? say('asked', '在排队', p.queue.total(t), (G.base + G.foot) / 2) : null]);
  }

  function follow(t) {
    const on = t !== null && t >= p.from && G && !picked;
    hair.hidden = !on;
    covered = on ? placeTime(hair, said, t, G.ax.x(t), G.ax, W) : null;
    hours.repaint();
    speak();
  }

  /* ----------------------------------------------------------- the window */

  function lay() {
    const ax = scale(), [a, b] = picked || [p.t0, p.t1], part = (t) => clamp((t - p.from) / (p.to - p.from) * 100, 0, 100);
    box.style.setProperty('left', ax.x0 + 'px');
    box.style.setProperty('width', ax.now - ax.x0 + 'px');
    win.style.setProperty('left', part(a) + '%');
    win.style.setProperty('right', 100 - part(b) + '%');
    dims[0].style.setProperty('right', 100 - part(a) + '%');
    dims[1].style.setProperty('left', part(b) + '%');
    win.setAttribute('aria-label', `${p.label}，${p.text(a, b)}`);
    host.classList.toggle('is-whole', whole() && !picked);
  }
  /* The window as it can be: not shorter than the least, and within what is loaded. */
  function set(a, b, edge, smooth) {
    if (edge === 'from') a = clamp(a, p.from, b - SHORTEST);
    else if (edge === 'to') b = clamp(b, a + SHORTEST, p.to);
    else { const span = clamp(b - a, SHORTEST, p.to - p.from); a = clamp(a, p.from, p.to - span); b = a + span; }
    p.onWindow(a, b, !!smooth);
    return [a, b];
  }
  const timeAt = (e) => { const X = e.clientX - host.getBoundingClientRect().left, ax = scale(); return X < ax.x0 - 6 || X > ax.x1 + 4 ? null : ax.t(clamp(X, ax.x0, ax.x1)); };
  const tell = (e, content) => { if (content) showTip(host, e.clientX, e.clientY, content); else hideTip(host); };
  const clear = () => { hideTip(host); if (cursor.from === host) setCursor(null, null); follow(cursor.t); };

  host.addEventListener('pointerdown', (e) => {
    const t = timeAt(e), edge = [null, 'from', 'to'][edges.indexOf(e.target) + 1];
    if (e.button !== 0 || t === null || (t > p.to && !edge)) return;
    let at = [p.t0, p.t1];
    if (!edge && !whole() && (t < p.t0 || t > p.t1)) at = set(t - (p.t1 - p.t0) / 2, t + (p.t1 - p.t0) / 2);      // outside of the window: it jumps there
    drag = { edge, t, x: e.clientX, at, pick: !edge && whole(), moved: false };
    host.setPointerCapture(e.pointerId);
    e.preventDefault();
    (edge ? e.target : win).focus({ preventScroll: true });
  });
  function pull(e) {
    const ax = scale(), t = drag.t + (e.clientX - drag.x) * (ax.t(1) - ax.t(0)), d = t - drag.t, [a, b] = drag.at;
    if (!drag.moved && Math.abs(e.clientX - drag.x) <= 3) return;
    if (!drag.moved) { drag.moved = true; clear(); }
    if (drag.pick) {
      picked = [drag.t, t].map((v) => clamp(v, p.from, p.to)).sort((x, y) => x - y);
      lay();
      hours.repaint();
      tell(e, p.spanTip(...picked));
    } else set(a + (drag.edge === 'to' ? 0 : d), b + (drag.edge === 'from' ? 0 : d), drag.edge);
  }
  function drop() {
    const s = picked;
    drag = picked = null;
    if (!s) return;
    hideTip(host);
    lay();
    set(...atLeast(...s), null, true);
  }
  host.addEventListener('pointerup', () => { if (drag) drop(); });
  host.addEventListener('pointercancel', () => { drag = picked = null; clear(); lay(); });
  box.addEventListener('dblclick', () => set(p.from, p.to, null, true));
  pointer(host, {
    move(X, Y, e) {
      if (drag) { pull(e); return; }
      const t = timeAt(e);
      if (t === null) { clear(); return; }
      setCursor(t, host);
      tell(e, p.tip(t));
    },
    leave() { if (!drag) clear(); },
  });
  win.addEventListener('keydown', (e) => {
    const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key], stops = e.key === 'Escape' && drag;
    if (!way && !stops) return;
    e.preventDefault();
    e.stopPropagation();
    if (stops) { const { at } = drag, pulled = !drag.pick && drag.moved; drag = picked = null; clear(); lay(); if (pulled) set(...at); return; }
    const step = (p.t1 - p.t0) * (e.shiftKey ? 0.5 : 0.1) * way, edge = [null, 'from', 'to'][edges.indexOf(e.target) + 1];
    set(p.t0 + (edge === 'to' ? 0 : step), p.t1 + (edge === 'from' ? 0 : step), edge);
  });

  const off = onCursor(follow), ro = new ResizeObserver(() => { W = host.clientWidth; lay(); follow(cursor.t); });
  W = host.clientWidth;
  lay();
  ro.observe(host);
  return {
    update(next) { p = next; lay(); cv.repaint(); hours.repaint(); speak(); },
    destroy() { off(); ro.disconnect(); if (due) cancelAnimationFrame(due); cv.destroy(); hours.destroy(); hideTip(host); if (cursor.from === host) setCursor(null, null); },
  };
}

export const Strip = island({ create: buildStrip });
