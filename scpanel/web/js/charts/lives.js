/* How long runs lived: one run in a bar of a table, the runs of several names side by side, and one run closely.
 *
 * lifeScale(name, lives), lifeAxis(scale), lifeBar(life, scale, color, props)
 *   One run in a bar of a table: what it waited to the left of its start, what it ran to the right.
 * halfLife(lives), dated(lives)
 *   How long half of the runs lived, as {s, least: true when it may be longer}, and the runs of one name as bars for Pipes. A life is
 *   what lifeOf() of lanes.js returns, with {key, of: the run}.
 * h(Pipes, {label, height, groups: [{key, color, half: seconds or null, bars: [{key, s: seconds or null, end, of, color, under: a text below it,
 *           first: true where that is to stand even when there is no room for all}]}],
 *           selected: key, timed: true, word: what the dashed line is called, 一半 by itself, tip: (bar) => content, onPick(bar, element)})
 *   One basin per group and in it one pipe per run, as high as the run lived long, with the caps of the lanes, and hollow while
 *   it waits or when it never started; the dashed line is the time half of them outlived. All groups share the axis at the right.
 *   A few pipes carry how long each lived. With `timed` they stand in the order of time, a few in the middle of the basin.
 * h(Life, {label, color, gpus, end, waited, ran: seconds or null, ahead: {p20, p50, p80} in seconds from now or null,
 *          moments: [{at: seconds from the start, text, word}], tip: (what, seconds) => content})
 *   One run as a strip: what it waited, hollow, and what it ran. For one that waits: when it is likely to start. `what` is pointed at:
 *   'wait', 'run' or 'ahead'.
 * hoursAlong(seconds, apart)
 *   Which hours get a line on a scale of so many seconds. Lengths of time are drawn as they are, twice as long is twice as much.
 */

import { el, h, island, memo, svgEl } from '../core/dom.js';
import { clamp, clock, midnight, monthDay, spanSec } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, canvas, heightOf, hideTip, linear, onWidth, pointer, showTip, tone, wide } from './core.js';
import { OVER } from './lanes.js';
import { basin, corner, outline } from './tile.js';

const HOUR = 3600, STEPS = [1, 2, 3, 6, 12, 24, 48, 72, 168, 336];
const hoursText = (n) => n < 48 ? n + ' 小时' : n / 24 + ' 天';

/** Every hour, every second, every sixth …: the closest lines that still leave `apart` of the scale between two of them. */
export function hoursAlong(s, apart = 0.16) {
  const step = STEPS.find((n) => n * HOUR >= s * apart) || STEPS[STEPS.length - 1];
  return Array.from({ length: Math.floor(s / HOUR / step + 1e-9) }, (_, i) => (i + 1) * step);
}

/** The scale of a list of lives and the lines that stand behind it as styles: {x: (seconds) => percent, zero, ticks, lines}. */
export function lifeScale(name, lives) {
  return memo('life.' + name, [lives], () => {
    const most = (f) => lives.reduce((a, r) => Math.max(a, f(r)), 0), left = most((r) => r.waited), right = Math.max(most((r) => r.ran || 0), HOUR / 4), all = (left + right) * 1.02, zero = Math.max(3, left * 1.01 / all * 100);
    const x = (s) => +(zero + (s < 0 ? s / left * (zero - 1) : s / right * (98 - zero))).toFixed(2), ticks = [{ x: x(0), text: '开跑', zero: true }], hours = hoursAlong(all);
    for (const side of [-1, 1]) for (const n of hours) { const p = x(side * n * HOUR); if (p > 4 && p < 96 && n * HOUR <= (side < 0 ? left : right)) ticks.push({ x: p, text: hoursText(n) }); }
    // The lines and, below them, the basin of the row, as one background.
    const flat = (color) => `linear-gradient(${color}, ${color})`, layers = [...ticks.map((k) => [flat(k.zero ? 'var(--line-2)' : 'var(--line)'), k.x + '% 0', '1px 100%']), [flat('var(--well)'), '0 50%', '100% calc(100% - .4rem)']];
    return { x, zero: x(0), ticks, lines: { '--marks': layers.map((l) => l[0]).join(', '), '--places': layers.map((l) => l[1]).join(', '), '--sizes': layers.map((l) => l[2]).join(', ') } };
  });
}
/* The names of the lines, the start first and of the others those that do not touch one that stands there. */
function buildLifeAxis(host, first) {
  let p = first, width = 0;
  host.classList.add('life', 'is-axis');
  function draw() {
    const taken = [];
    host.textContent = '';
    for (const k of p.scale.ticks) {
      const X = k.x / 100 * width, half = wide(k.text, 11.5 * unit()) / 2 + 1.5 * unit();
      if (taken.some((t) => Math.abs(t.X - X) < t.half + half)) continue;
      taken.push({ X, half });
      host.appendChild(el('span', { class: k.zero ? 'is-zero' : '', style: { left: k.x + '%' } }, k.text));
    }
  }
  const size = onWidth(host, (w) => { width = w; draw(); });
  return { update(next) { const same = next.scale === p.scale; p = next; if (!same && width) draw(); }, destroy: size.destroy };
}
const LifeAxis = island({ create: buildLifeAxis });
export const lifeAxis = (scale) => h(LifeAxis, { scale });
/* What is too short to be seen is as wide as its edge (css): the figure beside it says how long it was. */
export function lifeBar(r, s, color, props) {
  return h('span', Object.assign({ class: 'life', style: { '--c': color } }, props), r.waited >= 60 ? h('i', { class: 'life-waited', style: { right: (100 - s.zero).toFixed(2) + '%', width: (s.zero - s.x(-r.waited)).toFixed(2) + '%' } }) : null,
    r.ran === null ? null : h('i', { class: 'life-ran is-' + r.state, style: { left: s.zero + '%', width: (s.x(r.ran) - s.zero).toFixed(2) + '%' } }));
}

/** How long half of the runs lived, in seconds; those that still run count with "at least so long" (Kaplan–Meier). Where exactly half are
 * left it is the middle to the next that ended, so that without running ones it is the median. */
export function halfLife(lives) {
  const list = lives.filter((r) => r.ran !== null).sort((a, b) => a.ran - b.ran || (a.state === 'running') - (b.state === 'running'));
  let left = 1;
  for (let i = 0; i < list.length; i++) {
    if (list[i].state === 'running') continue;
    left *= 1 - 1 / (list.length - i);
    if (left > 0.5 + 1e-9) continue;
    const next = left > 0.5 - 1e-9 ? list.slice(i + 1).find((r) => r.state !== 'running') : null;
    return { s: next ? (list[i].ran + next.ran) / 2 : list[i].ran, least: false };
  }
  return list.length ? { s: list[list.length - 1].ran, least: true } : null;
}

/** The pipes of one name in the order of time, below each when it began, the first of a day with the date. */
export function dated(lives) {
  const at = (r) => r.of.started ?? r.of.created, list = lives.slice().sort((a, b) => at(a) - at(b));
  let day = null;
  return list.map((r) => {
    const t = at(r), first = midnight(t) !== day;
    day = midnight(t);
    return { key: r.key, s: r.ran, end: r.state, of: r.of, under: first ? monthDay(t) : clock(t), first };
  });
}

/* ------------------------------------------------------- the runs side by side */

function buildPipes(host, first) {
  let p = first, at = null;
  host.classList.add('pipes');
  const cv = canvas(host, draw);
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  cv.node.setAttribute('tabindex', '0');
  const name = () => { cv.node.setAttribute('aria-label', p.label || ''); heightOf(host, p, 0, 90); if (p.height !== 'fill') host.style.setProperty('height', p.height * unit() + 'px'); };
  name();

  /* The basins next to each other, and in each its pipes from the left. */
  function layout(W, H) {
    const u = unit(), gutter = 46 * u, gap = 3 * u, n = p.groups.length, wide = (W - gutter - (n - 1) * gap) / n, pad = 7 * u, high = H - (all().some((b) => b.under) ? 18 * u : 0), foot = high - 5 * u;
    // As wide in one basin as in the others, so that the number of runs can be compared, too. A few have room for what they say.
    const pitch = Math.min((p.timed ? 220 : 64) * u, (wide - 2 * pad) / Math.max(1, ...p.groups.map((g) => g.bars.length))), said = pitch >= 46 * u, bar = Math.max(1, Math.min(pitch - clamp(pitch * 0.28, 0.6, 6 * u), clamp(pitch * 0.24, 24 * u, 40 * u)));
    const boxes = p.groups.map((g, i) => {
      const x = i * (wide + gap);
      return { g, x, w: wide, from: p.timed ? x + (wide - g.bars.length * pitch + pitch - bar) / 2 : x + pad + (said ? (pitch - bar) / 2 : 0), pitch, bar };
    });
    const most = Math.max(HOUR / 4, ...all().map((b) => b.s || 0)), top = (said ? 21 : 7) * u;
    return { u, W, high, foot, most, said, y: linear(0, most, foot, top), hours: hoursAlong(most, 24 * u / Math.max(1, foot - top)), boxes };
  }

  function draw(ctx, W, H) {
    const L = layout(W, H), { u, boxes, y, high, hours: ticks } = L;
    for (const b of boxes) basin(ctx, b.x, 0, b.w, high);
    ctx.font = `450 ${11 * u}px ${tone('--font')}`;
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'right';
    for (const k of ticks) {
      const Y = Math.round(y(k * HOUR));
      ctx.fillStyle = tone('--line');
      for (const b of boxes) ctx.fillRect(b.x, Y, b.w, 1);
      ctx.fillStyle = tone('--ink-3');
      ctx.fillText(hoursText(k), W, clamp(Y, 7 * u, high - 7 * u));
    }
    for (const b of boxes) {
      const color = tone(b.g.color);
      b.g.bars.forEach((r, i) => pipe(ctx, L, b, r, i, color));
      if (b.g.half === null || b.g.half === undefined) continue;
      ctx.strokeStyle = tone('--ink-2');
      ctx.lineWidth = 1;
      ctx.setLineDash([3 * u, 3 * u]);
      const Y = Math.round(y(b.g.half)) + 0.5;
      ctx.beginPath(); ctx.moveTo(b.x, Y); ctx.lineTo(b.x + b.w, Y); ctx.stroke();
      ctx.setLineDash([]);
      halved(ctx, L, b, Y, ticks);
    }
    for (const b of boxes) { b.g.bars.forEach((r, i) => { if (r.key === p.selected || (at && r.key === at.key)) ring(ctx, L, b, r, i); }); dates(ctx, L, b); if (L.said) lengths(ctx, L, b); }
  }

  /* What the dashed line is: on the axis when there is one basin, else in it, right of the pipes; where there is no room it goes without. */
  function halved(ctx, L, b, Y, ticks) {
    const { u, W, high } = L, inside = !p.timed;
    if (inside ? b.x + b.w - b.from - b.g.bars.length * b.pitch < 34 * u : ticks.some((k) => Math.abs(L.y(k * HOUR) - Y) < 14 * u)) return;
    ctx.fillStyle = tone('--ink-2');
    ctx.textAlign = 'right';
    ctx.fillText(p.word || '一半', inside ? b.x + b.w - 7 * u : W, inside ? Y - 8 * u : clamp(Y, 7 * u, high - 7 * u));
  }

  /* Below the pipes when they began: the days, and the times between them when every pipe has room for its own, or when the days
   * alone would leave next to nothing to read. Of two that would touch the later one stays, more runs are likely to follow it than
   * there are before it. Under narrow pipes nobody could tell whose time it is. */
  function dates(ctx, L, b) {
    const { u, high } = L, bars = b.g.bars, put = [];
    ctx.textAlign = 'center';
    ctx.fillStyle = tone('--ink-3');
    const place = (first) => {
      for (let i = bars.length - 1; i >= 0; i--) {
        const r = bars[i];
        if (!r.under || r.first !== first) continue;
        const half = ctx.measureText(r.under).width / 2, x = clamp(b.from + i * b.pitch + b.bar / 2, b.x + half, b.x + b.w - half), from = x - half - 6 * u, to = x + half + 6 * u;
        if (!put.some((q) => from < q.to && to > q.from)) put.push({ from: x - half, to: x + half, x, text: r.under });
      }
    };
    place(true);
    const days = put.length;
    if (b.pitch >= 18 * u) place(false);
    if (days > 2 && put.length < bars.filter((r) => r.under).length) put.length = days;
    for (const q of put) ctx.fillText(q.text, q.x, high + 11 * u);
  }

  /* Above a few pipes how long each lived, on a piece of the basin, so that no line runs through the words. */
  function lengths(ctx, L, b) {
    const { u } = L;
    ctx.textAlign = 'center';
    b.g.bars.forEach((r, i) => {
      if (r.s === null) return;
      const x = b.from + i * b.pitch + b.bar / 2, said = spanSec(r.s), w = ctx.measureText(said).width + 6 * u, Y = topOf(L, r) - (r.key === p.selected ? 12 : 9) * u;
      ctx.fillStyle = tone('--well');
      ctx.fillRect(x - w / 2, Y - 7 * u, w, 14 * u);
      ctx.fillStyle = tone(r.key === p.selected ? '--ink' : '--ink-2');
      ctx.fillText(said, x, Y + 0.5);
    });
  }

  const topOf = (L, r) => r.s === null ? L.foot - 9 * L.u : Math.min(L.foot - 3 * L.u, L.y(r.s));
  function pipe(ctx, L, b, r, i, color) {
    const { u, foot } = L, X = b.from + i * b.pitch, Y = topOf(L, r), alive = r.end === 'running';
    if (r.s === null || r.end === 'queued') { outline(ctx, X, Y, b.bar, foot - Y, r.color ? tone(r.color) : color, Math.min(u, b.bar / 3)); return; }
    ctx.globalAlpha = alive || r.key === p.selected ? 1 : OVER;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(X, Y, b.bar, foot - Y, alive ? 0 : Math.min(corner(b.bar), 1.5 * u));
    ctx.fill();
    ctx.globalAlpha = 1;
    if (r.end !== 'taken' && r.end !== 'failed') return;
    ctx.fillStyle = tone(r.end === 'taken' ? '--crit' : '--ink');
    ctx.fillRect(X, Y, b.bar, Math.min(2.5 * u, foot - Y));
  }

  function ring(ctx, L, b, r, i) {
    const X = b.from + i * b.pitch, Y = topOf(L, r);
    ctx.strokeStyle = tone('--pick');
    ctx.lineWidth = 1.5 * L.u;
    ctx.beginPath();
    ctx.roundRect(X - 2.5, Y - 2.5, b.bar + 5, L.foot - Y + 5, 2 * L.u);
    ctx.stroke();
  }

  const all = () => p.groups.flatMap((g) => g.bars);
  function find(X) {
    const L = layout(cv.width, cv.height), b = L.boxes.find((q) => X >= q.x && X <= q.x + q.w);
    if (!b || !b.g.bars.length) return null;
    return b.g.bars[clamp(Math.floor((X - b.from + (b.pitch - b.bar) / 2) / b.pitch), 0, b.g.bars.length - 1)];
  }
  function light(b, cx, cy) {
    if (at !== b) { at = b; cv.repaint(); }
    cv.node.style.setProperty('cursor', b && p.onPick ? 'pointer' : 'default');
    if (b && p.tip) showTip(host, cx, cy, p.tip(b));
    else hideTip(host);
  }
  const leave = () => light(null);
  pointer(cv.node, { move: (X, Y, e) => light(find(X), e.clientX, e.clientY), leave, hits: (X) => !!p.onPick && !!find(X), click: (X) => { const b = find(X); if (b && p.onPick) p.onPick(b, cv.node); } });
  cv.node.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key], list = all();
    if (e.key === 'Escape' && at) { e.stopPropagation(); leave(); return; }
    if (e.key === 'Enter' && at && p.onPick) { p.onPick(at, cv.node); return; }
    if (!step || !list.length) return;
    e.preventDefault();
    const now = at ? list.findIndex((b) => b.key === at.key) + step : step > 0 ? 0 : list.length - 1, b = list[clamp(now, 0, list.length - 1)], L = layout(cv.width, cv.height), box = cv.node.getBoundingClientRect();
    const slot = L.boxes.find((q) => q.g.bars.includes(b));
    light(b, box.left + slot.from + (slot.g.bars.indexOf(b) + 0.5) * slot.pitch, box.top + topOf(L, b));
  });
  cv.node.addEventListener('blur', leave);

  return {
    update(next) {
      const same = next.groups === p.groups && next.selected === p.selected && next.height === p.height;
      if (at && next.groups !== p.groups) at = next.groups.flatMap((g) => g.bars).find((b) => b.key === at.key) || null;
      p = next;
      name();
      if (!same) cv.repaint();
    },
    destroy() { hideTip(host); cv.destroy(); },
  };
}
export const Pipes = island({ create: buildPipes });

/* ----------------------------------------------------------- a life, closely */

const r1 = (v) => Math.round(v * 10) / 10;

function buildLife(host, first) {
  let p = first, width = 0, g = null, at = null, shown = false;
  const svg = svgEl('svg', { class: 'plot life-plot', role: 'img', tabindex: '0' });
  host.appendChild(svg);
  const put = (to, tag, attrs, text) => { const n = svgEl(tag, attrs); if (text) n.textContent = text; to.appendChild(n); return n; };

  /* While a run waits its axis is the clock, from the request to when it is likely to start. Once it runs the axis begins at its start,
   * with the wait to the left of nought. A part that would be too thin to be seen keeps 3 px. */
  function measure() {
    const u = unit(), waits = p.ran === null, pad = 5 * u, room = Math.max(1, width - 2 * pad), left = waits ? 0 : p.waited, far = waits ? Math.max(HOUR / 4, p.waited + (p.ahead ? p.ahead.p80 : 0)) : Math.max(1, p.ran);
    const zero = left < 60 ? pad : clamp(pad + room * left / (left + far), pad + 3 * u, width - pad - 3 * u), before = (zero - pad) / Math.max(1, left), after = (width - pad - zero) / far;
    const n = clamp(p.gpus || 1, 1, 8), thread = [0, 14, 8, 6, 5, 5, 4, 4, 4][n] * u, gap = 1.5 * u, thick = n * thread + (n - 1) * gap, high = thick + 2 * pad;
    return { u, waits, pad, zero, n, thread, gap, thick, high, right: width, tall: high + 22 * u, x: (s) => zero + s * (s < 0 ? before : after), seconds: (X) => X < zero ? (X - zero) / Math.max(before, 1e-9) : (X - zero) / after };
  }

  function draw() {
    g = measure();
    svg.setAttribute('width', width);
    svg.setAttribute('height', g.tall);
    svg.setAttribute('viewBox', `0 0 ${width} ${g.tall}`);
    svg.setAttribute('aria-label', p.label || '');
    svg.textContent = '';
    const own = svgEl('g', { class: 'life-own', style: { '--c': p.color } });
    put(svg, 'rect', { class: 'life-well', x: 0, y: 0, width: g.right, height: g.high, rx: 2 * g.u });
    svg.appendChild(own);
    if (g.waits) asked(own); else lived(own);
    names();
    if (!shown) { shown = true; animate(420, (k) => own.setAttribute('transform', `translate(${r1(g.zero * (1 - k))} 0) scale(${k} 1)`)); }
  }

  const threads = (to, cls, X, w, inset) => { for (let i = 0; i < g.n; i++) put(to, 'rect', { class: cls, x: X + inset, y: g.pad + i * (g.thread + g.gap) + inset, width: Math.max(1, w - 2 * inset), height: g.thread - 2 * inset }); };

  /* It waited, and then it ran: a hollow thread and a solid one for each of its cards, with the cap of its end. */
  function lived(to) {
    const { u, x, zero, pad, thick } = g, from = pad, X = Math.max(zero + 2 * u, x(p.ran));
    if (zero - from > 2) put(to, 'rect', { class: 'is-waited', x: from + 0.75, y: pad + 0.75, width: Math.max(0.5, zero - from - 1.5), height: thick - 1.5 });
    threads(to, 'is-ran', zero, X - zero, 0);
    if (p.end === 'taken' || p.end === 'failed') put(to, 'rect', { class: 'is-' + p.end, x: X - 3 * u, y: pad - 2 * u, width: 3 * u, height: thick + 4 * u });
  }

  /* It waits: hollow up to the present, then hatched over the time in which such requests start, with an empty card at the half. */
  function asked(to) {
    const { u, x, pad, thick } = g, now = x(p.waited);
    put(to, 'rect', { class: 'is-waited', x: pad + 0.75, y: pad + 0.75, width: Math.max(1, now - pad - 1.5), height: thick - 1.5 });
    if (!p.ahead) return;
    const from = x(p.waited + p.ahead.p20), end = x(p.waited + p.ahead.p80), half = x(p.waited + p.ahead.p50);
    for (let X = from; X < end; X += 5 * u) put(to, 'line', { class: 'is-ahead', x1: X, x2: Math.min(end, X + 4 * u), y1: pad + thick, y2: pad + thick - thick * Math.min(1, (end - X) / (4 * u)) });
    put(to, 'rect', { class: 'is-due', x: half - thick / 2, y: pad + 0.75, width: thick, height: thick - 1.5 });
  }

  /* The moments under the strip. The start stands where it belongs, the others give way to it. */
  function names() {
    const { u } = g, list = p.moments.map((m) => { const w = wide(m.text, 11.5 * u) + (m.word ? wide(m.word, 11.5 * u) + 5 * u : 0), X = g.x(m.at); return { m, w, x: m.at > 0 ? X - w / 2 : X - g.pad }; }), k = Math.max(0, list.findIndex((l) => l.m.at === 0)), gap = 16 * u;
    for (let i = k + 1; i < list.length; i++) list[i].x = Math.max(list[i].x, list[i - 1].x + list[i - 1].w + gap);
    for (let i = k - 1; i >= 0; i--) list[i].x = Math.min(list[i].x, list[i + 1].x - gap - list[i].w);
    for (let i = list.length - 1, most = g.right; i >= 0; i--) { list[i].x = Math.min(list[i].x, most - list[i].w); most = list[i].x - gap; }
    for (let i = 0, least = 0; i < list.length; i++) { list[i].x = Math.max(list[i].x, least); least = list[i].x + list[i].w + gap; }
    for (const l of list) {
      const text = put(svg, 'text', { class: 'life-when', x: l.x, y: g.high + 16 * u }, l.m.text);
      if (l.m.word) put(text, 'tspan', { class: 'life-word', dx: 5 * u }, l.m.word);
    }
  }

  function point(X, cx, cy) {
    const s = g.seconds(clamp(X, g.pad, g.right));
    at = X;
    const what = g.waits ? s <= p.waited ? 'wait' : p.ahead ? 'ahead' : null : s < 0 ? 'wait' : 'run';
    if (what) showTip(host, cx, cy, p.tip(what, s));
    else hideTip(host);
  }
  const leave = () => { at = null; hideTip(host); };
  pointer(svg, { move(X, Y, e) { if (g) point(X, e.clientX, e.clientY); }, leave });
  svg.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (e.key === 'Escape' && at !== null) { e.stopPropagation(); leave(); return; }
    if (!step || !g) return;
    e.preventDefault();
    const X = clamp((at === null ? g.zero : at) + step * 12 * g.u, g.pad, g.right), box = svg.getBoundingClientRect();
    point(X, box.left + X, box.top + g.high / 2);
  });
  svg.addEventListener('blur', leave);

  // The height does not wait for the width: what stands below keeps its place when the drawing comes.
  svg.setAttribute('height', measure().tall);
  const size = onWidth(host, (w) => { width = w; draw(); });
  return {
    update(next) { if (next !== p) { p = next; if (width) draw(); } },
    destroy() { size.destroy(); hideTip(host); },
  };
}
export const Life = island({ create: buildLife });
