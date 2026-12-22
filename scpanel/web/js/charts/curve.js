/* Curves over something that is not the time of day: how long cards are kept, how long requests wait.
 *
 * h(CurveChart, {
 *   label, height (or 'fill'),
 *   scale: 'linear' | 'sqrt' | 'log', x0, x1, ticks: [[value, text]],
 *   max: 1, axis: v => text, format: v => text, at: v => text       (how the value on the x axis is written)
 *   series: [{id, name, color, points: [[x, y], ...], step, fill, muted, quiet: not in the tooltip}],
 *   marks: [{x, name, y: a square on the curve}], coarse: lines at none, half and all only, focus
 * })
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, isNum, num } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, hasTip, heightOf, hideTip, lastAt, linear, onWidth, pointer, showTip, valueTicks, wide } from './core.js';

const WARP = {
  linear: [(v) => v, (v) => v],
  sqrt: [(v) => Math.sqrt(Math.max(0, v)), (v) => v * v],
  log: [(v) => Math.log10(Math.max(0, v) + 1), (v) => 10 ** v - 1],
};
const r1 = (v) => Math.round(v * 10) / 10;

/** The y of a series at x: the last step, or a straight line between two points. */
export function valueAt(s, x) {
  const i = lastAt(s.points, x, (q) => q[0]);
  if (i < 0) return null;
  const a = s.points[i], b = s.points[i + 1];
  if (a[1] === null || (b && b[1] === null && !s.step)) return null;
  if (!b) return x - a[0] <= 1e-9 || s.step ? a[1] : null;
  return s.step || b[0] === a[0] ? a[1] : a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]);
}

/* Where the names of the marks stand: right of the square, over it or left of it, and always above the curve. Of all ways that one is
 * taken in which no two names touch, and then the one nearest to the squares. `lists` has the possible places of every mark. */
function settle(lists, u) {
  let best = null;
  const touch = (a, b) => a.from < b.to + 6 * u && b.from < a.to + 6 * u && Math.abs(a.y - b.y) < 14 * u;
  const next = (i, cost, put) => {
    if (best && cost >= best.cost) return;
    if (i === lists.length) { best = { cost, put }; return; }
    for (const s of lists[i]) next(i + 1, cost + s.cost + 99 * put.filter((q) => touch(q, s)).length, [...put, s]);
  };
  next(0, 0, []);
  return best.put;
}

let ids = 0;

function build(host, first) {
  const id = 'cc' + (++ids);
  let p = first, width = 0, room = 0, geo = null, shown = false, at = null, asked = null;
  const svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' });
  host.appendChild(svg);

  function draw() {
    const u = unit(), W = width, H = heightOf(host, p, room, 180), series = p.series || [];
    svg.setAttribute('width', W);
    svg.setAttribute('height', H);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('aria-label', p.label || '');
    svg.textContent = '';
    const [warp, back] = WARP[p.scale || 'linear'];
    const fmt = p.axis || ((v) => num(v));
    const x0 = p.x0 || 0, x1 = p.x1 || Math.max(1, ...series.flatMap((s) => s.points.length ? [s.points[s.points.length - 1][0]] : []));
    const top = p.max || Math.max(0, ...series.flatMap((s) => s.points.map((q) => q[1])));
    const ticks = p.max === 1 ? { max: 1, values: p.coarse || H < 130 * u ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1] } : valueTicks(top, H < 130 * u ? 2 : 3, p.whole);
    const label = Math.max(...ticks.values.map((v) => fmt(v).length));
    // As in all charts here, the values stand at the right and the plot begins at the panel's edge.
    const ml = 1, mr = (10 + label * 7) * u, mt = ((p.marks || []).some((m) => isNum(m.y)) ? 22 : 8) * u, mb = 22 * u;
    const at0 = linear(warp(x0), warp(x1), ml, W - mr);
    const x = (v) => at0(warp(v));
    x.invert = (q) => back(at0.invert(q));
    const y = linear(0, ticks.max, H - mb, mt);

    const clip = svgEl('clipPath', { id }), clipRect = svgEl('rect', { x: ml, y: 0, width: Math.max(0, W - ml - mr + 5), height: H });
    clip.appendChild(clipRect);
    svg.appendChild(clip);
    const grid = svgEl('g', { class: 'grid' });
    for (const v of ticks.values) {
      const Y = Math.round(y(v)) + 0.5;
      if (v > 0) grid.appendChild(svgEl('line', { x1: ml, x2: W - mr, y1: Y, y2: Y }));
      const text = svgEl('text', { class: 'tick', x: W, y: y(v), 'text-anchor': 'end', 'dominant-baseline': 'central' });
      text.textContent = fmt(v);
      grid.appendChild(text);
    }
    let last = -Infinity;
    for (const [v, name] of p.ticks || []) {
      if (v < x0 || v > x1) continue;
      const X = x(v);
      grid.appendChild(svgEl('line', { class: 'notch', x1: X, x2: X, y1: H - mb, y2: H - mb + 4 }));
      if (X - last < (name.length * 8 + 12) * u) continue;
      last = X;
      const text = svgEl('text', { class: 'tick', x: X, y: H - 5 * u, 'text-anchor': X < ml + 8 ? 'start' : 'middle' });
      text.textContent = name;
      grid.appendChild(text);
    }
    svg.appendChild(grid);

    const body = svgEl('g', { 'clip-path': `url(#${id})`, class: p.focus ? 'has-focus' : '' });
    for (const s of series) {
      // Where nothing was measured (null) the line breaks off.
      const pieces = [];
      let d = '', py = null;
      for (const [vx, vy] of s.points) {
        if (vy === null) { if (d) pieces.push(d); d = ''; py = null; continue; }
        const X = r1(x(Math.min(vx, x1))), Y = r1(y(vy));
        if (py === null) d = `M${X} ${Y}`;
        else d += s.step ? `L${X} ${py}L${X} ${Y}` : `L${X} ${Y}`;
        py = Y;
        if (vx >= x1) break;
      }
      if (d) pieces.push(d);
      const cls = (s.muted ? ' is-muted' : '') + (p.focus === s.id ? ' is-focus' : '');
      if (s.fill) for (const q of pieces) {
        const end = q.slice(q.lastIndexOf('L') + 1).split(' ')[0], start = q.slice(1).split(' ')[0];
        if (q.includes('L')) body.appendChild(svgEl('path', { class: 'wash' + cls, d: `${q}L${end} ${y(0)}L${start} ${y(0)}Z`, style: { '--c': s.color } }));
      }
      body.appendChild(svgEl('path', { class: 'line' + cls, d: pieces.join(''), style: { '--c': s.color } }));
    }
    svg.appendChild(body);
    svg.appendChild(svgEl('line', { class: 'base', x1: ml, x2: W - mr, y1: Math.round(y(0)) + 0.5, y2: Math.round(y(0)) + 0.5 }));
    // The highest place of the curves between two places of the axis.
    const roof = (a, b) => y(Math.max(0, ...series.flatMap((s) => [valueAt(s, x.invert(a)) || 0, valueAt(s, x.invert(b)) || 0, ...s.points.filter((q) => x(q[0]) > a && x(q[0]) < b).map((q) => q[1])])));
    const marks = (p.marks || []).map((m) => ({ ...m, X: Math.round(x(m.x)) + 0.5, on: isNum(m.y) }));
    const names = settle(marks.map(({ X, y: v, on, name }) => {
      const w = wide(name, 12 * u);
      return [X + 5 * u, X - w / 2, X - 5 * u - w].filter((a, k) => on || k !== 1).map((a, k) => {
        const from = clamp(a, ml, Math.max(ml, W - mr - w)), high = on ? Math.min(y(v), roof(from, from + w)) - 7 * u : mt + 9 * u;
        return { from, to: from + w, y: high, cost: 2 * k + Math.abs(from - a) / (4 * u) + (on ? (y(v) - 7 * u - high) / (4 * u) : 0) };
      });
    }), u);
    marks.forEach(({ X, y: v, on, name }, i) => {
      svg.appendChild(svgEl('line', { class: on ? 'ref is-on' : 'ref', x1: X, x2: X, y1: on ? y(v) : mt, y2: y(0) }));
      if (on) svg.appendChild(svgEl('rect', { class: 'ref-dot', x: X - 3 * u, y: y(v) - 3 * u, width: 6 * u, height: 6 * u }));
      const text = svgEl('text', { class: on ? 'ref-name is-on' : 'ref-name', x: names[i].from, y: names[i].y });
      text.textContent = name;
      svg.appendChild(text);
    });
    const hover = svgEl('g', { class: 'hover', visibility: 'hidden' });
    const hair = svgEl('line', { class: 'hair', y1: mt, y2: H - mb });
    hover.appendChild(hair);
    const dots = series.map((s) => { const c = svgEl('circle', { class: 'dot', r: 4, style: { '--c': s.color } }); hover.appendChild(c); return c; });
    svg.appendChild(hover);
    geo = { x, y, x0, x1, ml, mr, mt, W, hover, hair, dots };
    if (!shown && series.some((s) => s.points.length)) {
      shown = true;
      const full = Math.max(0, W - ml - mr + 5);
      animate(480, (k) => clipRect.setAttribute('width', full * k));
    }
  }

  function point(v, cx, cy) {
    at = v;
    const g = geo, X = g.x(v), rows = [];
    asked = [cx, cy];
    g.hover.setAttribute('visibility', 'visible');
    g.hair.setAttribute('x1', X);
    g.hair.setAttribute('x2', X);
    (p.series || []).forEach((s, i) => {
      const w = s.quiet ? null : valueAt(s, v);
      g.dots[i].setAttribute('visibility', w === null ? 'hidden' : 'inherit');
      if (w === null) return;
      g.dots[i].setAttribute('cx', X);
      g.dots[i].setAttribute('cy', g.y(w));
      rows.push({ color: s.color, shape: 'line', name: s.name, value: (p.format || num)(w) });
    });
    showTip(host, cx, cy, { title: (p.at || num)(v), rows });
  }
  const leave = () => { at = null; if (geo) geo.hover.setAttribute('visibility', 'hidden'); hideTip(host); };
  pointer(svg, {
    move(X, Y, e) {
      if (!geo || X < geo.ml - 4 || X > geo.W - geo.mr + 4) { leave(); return; }
      point(clamp(geo.x.invert(X), geo.x0, geo.x1), e.clientX, e.clientY);
    },
    leave,
  });
  svg.addEventListener('keydown', (e) => {
    if (!geo) return;
    if (e.key === 'Escape' && at !== null) { e.stopPropagation(); leave(); return; }
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const X = clamp((at === null ? geo.ml : geo.x(at)) + step * 12, geo.ml, geo.W - geo.mr), b = svg.getBoundingClientRect();
    point(clamp(geo.x.invert(X), geo.x0, geo.x1), b.left + X, b.top + geo.mt);
  });
  svg.addEventListener('blur', leave);

  const size = onWidth(host, (w, h) => { width = w; room = h; draw(); });
  return {
    update(next) {
      if (next === p) return;
      p = next;
      if (!width) return;
      draw();
      // What was pointed at keeps its line, with the figures of the new answer.
      if (at !== null && asked && hasTip(host)) point(clamp(at, geo.x0, geo.x1), ...asked);
    },
    destroy() { size.destroy(); hideTip(host); },
  };
}

export const CurveChart = island({ create: build });
