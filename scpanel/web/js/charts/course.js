/* The course of one figure that a log prints again and again, such as the loss, over the lines that print it.
 *
 * h(CourseChart, {
 *   label, name, height (or 'fill'),
 *   points: [{n, v, step}],                 the number of the line, the value, and what the line says of the step
 *   format: v => text,
 *   seen: [n0, n1],                         the lines that are in the window of the log
 *   onPick(point)
 * })
 * There may be more values than pixels: then the line is the mean of a column, and the pale band behind it reaches from its lowest
 * value to its highest. The scale does not begin at zero: what matters here is the way it goes.
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, num, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { bandPath, heightOf, hideTip, lastAt, linear, linePath, niceStep, onWidth, pointer, showTip, wide } from './core.js';

const ROOM = 3;                        // pixels of a column

/** Values put together to at most `most` columns: [{i, v, low, high}], i being the place in the row, not always whole. */
export function columnsOf(points, most) {
  const n = points.length, each = Math.max(1, Math.ceil(n / Math.max(1, most))), out = [];
  for (let i = 0; i < n; i += each) {
    const v = points.slice(i, i + each).map((p) => p.v);
    out.push({ i: i + (v.length - 1) / 2, v: sum(v, (x) => x) / v.length, low: Math.min(...v), high: Math.max(...v) });
  }
  return out;
}

function build(host, first) {
  let p = first, width = 0, room = 0, geo = null, at = -1;
  const svg = svgEl('svg', { class: 'plot course', role: 'img', tabindex: '0' });
  host.appendChild(svg);

  function draw() {
    const u = unit(), W = width, H = heightOf(host, p, room, 160), list = p.points, n = list.length;
    svg.setAttribute('width', W);
    svg.setAttribute('height', H);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('aria-label', p.label || p.name);
    svg.textContent = '';
    let low = Infinity, high = -Infinity;
    for (const { v } of list) { if (v < low) low = v; if (v > high) high = v; }
    // Values that differ only in the last digits a number has are one value.
    if (high - low <= Math.abs(high) * 1e-12) { high += Math.abs(high) / 10 || 1; low -= Math.abs(low) / 10; }
    const step = niceStep(high - low, H < 200 * u ? 3 : 5, false), marks = [];
    for (let v = Math.ceil(low / step - 1e-9) * step; v <= high + step * 1e-6; v += step) marks.push(+v.toPrecision(10));
    // As many decimals as the step has: 0.065 above 0.060.
    const digits = (String(+step.toPrecision(2)).split('.')[1] || '').length, plain = high < 1e4 && low > -1e4 && step >= 1e-4;
    const texts = marks.map((v) => plain ? v.toFixed(digits).replace('-', '−') : p.format(v)), mr = Math.max(...texts.map((t) => wide(t, 11 * u))) + 12 * u, mt = 8 * u, mb = 22 * u;
    const x = linear(0, Math.max(1, n - 1), 1, W - mr - 4 * u), y = linear(low, high, H - mb, mt), cols = columnsOf(list, (W - mr) / (ROOM * u));

    const grid = svgEl('g', { class: 'grid' });
    marks.forEach((v, i) => {
      const Y = Math.round(y(v)) + 0.5, text = svgEl('text', { class: 'tick', x: W, y: Y, 'text-anchor': 'end', 'dominant-baseline': 'central' });
      text.textContent = texts[i];
      grid.append(svgEl('line', { x1: 1, x2: W - mr, y1: Y, y2: Y }), text);
    });
    // The step at both ends, and between them as many as have room.
    const long = Math.max(...[0, n >> 1, n - 1].map((i) => wide(stepOf(list[i]), 11 * u))), gap = 24 * u, between = Math.max(0, Math.min(n - 2, Math.floor((x(n - 1) - 2 * long - gap) / (long + gap))));
    const put = (i, X, anchor) => { const text = svgEl('text', { class: 'tick', x: X, y: H - 5 * u, 'text-anchor': anchor }); text.textContent = stepOf(list[i]); grid.appendChild(text); };
    put(0, 1, 'start');
    if (x(n - 1) > 2 * long + gap) put(n - 1, x(n - 1), 'end');
    for (let k = 1; k <= between; k++) {
      const X = 1 + long + gap / 2 + (k - 0.5) / between * (x(n - 1) - 2 * long - gap), i = Math.round(x.invert(X));
      put(i, x(i), 'middle');
    }
    const seen = svgEl('rect', { class: 'course-seen', y: mt - 4 * u, height: H - mb - mt + 8 * u, rx: 2 });
    svg.append(seen, grid);
    if (cols.length < n) svg.appendChild(svgEl('path', { class: 'course-band', d: bandPath(cols.map((c) => x(c.i)), cols.map((c) => y(c.high)), cols.map((c) => y(c.low))) }));
    svg.appendChild(svgEl('path', { class: 'course-line', d: linePath(cols.map((c) => [x(c.i), y(c.v)])) }));
    const hover = svgEl('g', { visibility: 'hidden' }), hair = svgEl('line', { class: 'hair', y1: mt, y2: H - mb }), dot = svgEl('circle', { class: 'dot course-dot', r: 4 });
    hover.append(hair, dot);
    svg.appendChild(hover);
    geo = { x, y, W, mr, mt, seen, hover, hair, dot };
    looked();
    if (at >= 0) mark(Math.min(at, n - 1));
  }
  const stepOf = (q) => q.step || `第 ${num(Math.floor(q.n) + 1)} 行`;

  /* The part of the course that is on the screen as text. */
  function looked() {
    const list = p.points, [a, b] = p.seen || [1, 0], from = lastAt(list, a - 1, (q) => q.n) + 1, to = lastAt(list, b, (q) => q.n);
    const any = to >= from, X = geo.x(from), w = Math.max(3, geo.x(to) - X);
    geo.seen.setAttribute('visibility', any ? 'visible' : 'hidden');
    if (any) { geo.seen.setAttribute('x', Math.min(X, geo.W - geo.mr - w)); geo.seen.setAttribute('width', w); }
  }

  function mark(i) {
    const q = p.points[i], X = geo.x(i);
    at = i;
    geo.hover.setAttribute('visibility', 'visible');
    geo.hair.setAttribute('x1', X);
    geo.hair.setAttribute('x2', X);
    geo.dot.setAttribute('cx', X);
    geo.dot.setAttribute('cy', geo.y(q.v));
    return q;
  }
  function tell(i, cx, cy) {
    const q = mark(i);
    showTip(host, cx, cy, { title: stepOf(q), rows: [{ name: p.name, value: p.format(q.v) }], foot: '点一下，日志翻到这一行' });
  }
  const leave = () => { at = -1; if (geo) geo.hover.setAttribute('visibility', 'hidden'); hideTip(host); };
  const under = (X) => clamp(Math.round(geo.x.invert(X)), 0, p.points.length - 1);
  pointer(svg, {
    move(X, Y, e) { if (!geo || X > geo.W - geo.mr + 8) leave(); else tell(under(X), e.clientX, e.clientY); },
    leave,
    click(X) { if (geo && X <= geo.W - geo.mr + 8) p.onPick(p.points[under(X)]); },
  });
  svg.addEventListener('keydown', (e) => {
    if (!geo) return;
    if (e.key === 'Escape' && at >= 0) { e.stopPropagation(); leave(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && at >= 0) { e.preventDefault(); p.onPick(p.points[at]); return; }
    const way = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!way) return;
    e.preventDefault();
    const n = p.points.length, i = at < 0 ? n - 1 : clamp(at + way * Math.max(1, Math.round(n / 100)), 0, n - 1), b = svg.getBoundingClientRect();
    tell(i, b.left + geo.x(i), b.top + geo.mt);
  });
  svg.addEventListener('blur', leave);

  const size = onWidth(host, (w, h) => { width = w; room = h; draw(); });
  return {
    update(next) {
      const old = p;
      p = next;
      if (!width) return;
      if (next.name !== old.name) at = -1;
      if (next.points !== old.points || next.points.length !== geo.x.domain[1] + 1 || next.name !== old.name) draw(); else looked();
    },
    destroy() { size.destroy(); hideTip(host); },
  };
}

export const CourseChart = island({ create: build });
