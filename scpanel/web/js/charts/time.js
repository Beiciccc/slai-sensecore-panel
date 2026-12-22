/* The chart over time that most pages use: stacked areas above the baseline, something that waits below it, lines, marks
 * and one value axis.
 *
 * h(TimeChart, {
 *   label, height (or 'fill': what the panel leaves), t0, t1,
 *   t: [times],                                   the moments of all values
 *   areas: [{id, name, color, values}],           stacked upwards in this order
 *   columns: true,                                the stack as thin columns, for counts: each is the state at its right edge
 *   below: {name, values, max, axis, share},      hangs from the baseline, hollow, for it waits; max: the scale reaches at least this deep; axis: how its depth is written;
 *                                                 share: it takes no more than this part of the height, on a scale of its own if need be
 *   lines: [{id, name, color, values, thin}],
 *   refs: [{y, name}],                            a limit or an average, dashed
 *   marks: [{t, n, name}],                        waves (core/waves.js), as flags above the chart (flags.js); tip: markTip(mark)
 *   flagKey: false                                the page says itself what the flags are
 *   flagMine: true                                where the flags count everybody's cards, mine stand behind them, small; the host says data-mine
 *                                                 when there was room for that, so that the key of the page can speak of it
 *   focus: id,                                    one series is meant, the others step back
 *   format: v => text, axis: v => text, max, whole, total: name of the sum in the tooltip (null: none)
 *   now: true                                     the right edge is the present
 *   heat: {name, at: (t) => 0..1 or null, ramp: ['--u', 4]},   a row of cells above the hours: how hard the cards worked
 *   names: {onPick(id)}                           every row has its name at the left: the parts of the stack beside their bands, then what
 *                                                 waits, then the row of cells. Pointing at a part brings it forward
 *   ahead: {hours, cards: all that wait now, steps: core/queue.js, say: [[lines of a text], …] the longest first, tip: (seconds) => content}
 *          what is expected: after the present the queue below the baseline gets shorter, hatched and on the same scale. Above the
 *          line nothing is drawn, because nobody knows how many of the cards in use will stay
 *   onRange(t0, t1), onPick(t), onMark(mark)
 * })
 * The values stand at the right, beside the newest ones, so without `names` the plot starts exactly under the title of its panel.
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, clock, isNum, monthDay, num, when } from '../core/format.js';
import { unit } from '../core/size.js';
import {
  animate, bandPath, cursor, heightOf, hasTip, hideTip, lastAt, linePath, linear, nearest, onCursor, onWidth, pointer, ramp, setCursor, showTip, timeTicks, valueTicks, wide,
} from './core.js';
import { flagAt, flagsOf, HEAD, numbersIn, svgFlags } from './flags.js';

let ids = 0;
const STRIDES = [60, 120, 300, 600, 900, 1200, 1800, 3600, 7200, 10800, 14400, 21600, 43200, 86400];

/* The names stand in a column of their own: as wide as the longest one, but not wider than a sixth of a usual plate. */
function marginOf(p, u) {
  const all = [...(p.areas || []).map((a) => wide(a.name, 11 * u) + 13 * u), ...[p.below, p.heat].filter(Boolean).map((r) => wide(r.name, 11 * u))];
  return clamp(Math.max(0, ...all), 48 * u, 92 * u) + 11 * u;
}

/* The state at the right edge of every column, counted back from the end so that the last one is the newest. */
function sampled(p, most) {
  const span = p.t1 - p.t0, stride = STRIDES.find((s) => span / s <= most) || 86400, n = Math.max(1, Math.floor(span / stride));
  const at = Array.from({ length: n }, (_, k) => p.t1 - (n - 1 - k) * stride), idx = at.map((T) => lastAt(p.t, T));
  const take = (v) => idx.map((i) => i < 0 ? null : v[i]);
  return Object.assign({}, p, { t: at, stride, areas: (p.areas || []).map((a) => Object.assign({}, a, { values: take(a.values) })),
    lines: (p.lines || []).map((l) => Object.assign({}, l, { values: take(l.values) })), below: p.below ? Object.assign({}, p.below, { values: take(p.below.values) }) : null });
}

function build(host, first) {
  const id = 'tc' + (++ids);
  let p = first, width = 0, room = 0, at = -1, drag = null, shown = false;
  let geo = null;                        // what the pointer needs to know about the drawing on screen
  let meant = null;                      // the part whose name is pointed at

  const svg = svgEl('svg', { class: 'plot', role: 'img' });
  host.appendChild(svg);
  // Before the size is observed, or the first drawing would change it once more.
  if (first.height === 'fill') host.classList.add('is-fill');

  /* ------------------------------------------------------------ drawing */

  function draw() {
    const W = width, H = heightOf(host, p, room, 200), u = unit();
    svg.setAttribute('width', W);
    svg.setAttribute('height', H);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('aria-label', p.label || '');
    svg.setAttribute('role', p.names ? 'group' : 'img');
    const had = p.names && svg.contains(document.activeElement) ? document.activeElement.dataset.name : null;
    svg.textContent = '';
    const side = p.names && !p.bare ? marginOf(p, u) : 0;
    const q = p.columns && (p.t || []).length ? sampled(p, (W - side - 40 * u) * (p.ahead ? (p.t1 - p.t0) / (p.t1 - p.t0 + p.ahead.hours * 3600) : 1) / (5.2 * u)) : p;
    const focus = meant || p.focus || null, t = q.t || [], fmt = p.axis || ((v) => num(v));
    const areas = q.areas || [], lines = q.lines || [], refs = (p.refs || []).filter((r) => isNum(r.y));

    // The stack, from the bottom up.
    const n = t.length;
    let low = new Array(n).fill(0);
    const bands = areas.map((a) => {
      const high = low.map((v, i) => v + (a.values[i] || 0));
      const band = { a, low, high };
      low = high;
      return band;
    });
    const sum = low;
    let top = p.max || 0;
    if (!p.max) {
      for (const v of sum) if (v > top) top = v;
      for (const l of lines) for (const v of l.values) if (v > top) top = v;
      for (const r of refs) if (r.y > top) top = r.y;
    }
    let deep = (q.below && q.below.max) || 0;
    if (q.below) for (const v of q.below.values) if (v > deep) deep = v;
    if (p.ahead) deep = Math.max(deep, p.ahead.cards);

    const ticks = valueTicks(top, H < 130 * u ? 2 : H < 240 * u ? 3 : 4, p.whole !== false);
    const depth = (q.below && q.below.axis) || fmt, label = Math.max(...ticks.values.map((v) => fmt(v).length), deep ? depth(deep).length : 0);
    const end = p.ahead ? p.t1 + p.ahead.hours * 3600 : p.t1, ml = side, rim = p.bare ? 0 : (10 + label * 6.8) * u, mt = p.bare ? 4 : (p.marks || []).length ? HEAD * u : 10 * u, mb = p.bare ? 4 : (p.heat ? 31 : 21) * u;
    // What lies ahead stands at the right of the present; everything else ends at the present.
    const x = linear(p.t0, end, ml, W - rim), mr = W - x(p.t1);
    // The name of what waits needs a line, however few those are.
    const line = 14 * u, most = (q.below && q.below.share) || 1, less = deep && most < 1 ? Math.min(1, ticks.max * most / (1 - most) / (deep * 1.04)) : 1;
    const lowest = !deep ? 0 : side ? -Math.max(deep * 1.04, line * ticks.max / Math.max(line, H - mb - mt - line)) : -Math.max(deep * 1.04 * less, ticks.step * 0.6);
    const y = linear(lowest, ticks.max, H - mb, mt), down = (v) => y(-v * less);
    const y0 = y(0);

    const defs = svgEl('defs');
    const clip = svgEl('clipPath', { id: id + 'c' });
    const clipRect = svgEl('rect', { x: ml, y: 0, width: Math.max(0, W - ml - mr), height: H });
    clip.appendChild(clipRect);
    defs.appendChild(clip);
    svg.appendChild(defs);

    const grid = svgEl('g', { class: 'grid' });
    if (!p.bare) {
      let last = Infinity;
      for (const v of ticks.values) {
        if (v > 0) grid.appendChild(svgEl('line', { x1: ml, x2: W - rim, y1: Math.round(y(v)) + 0.5, y2: Math.round(y(v)) + 0.5 }));
        if (last - y(v) < 11 * u) continue;
        last = y(v);
        const text = svgEl('text', { class: 'tick', x: W, y: y(v), 'text-anchor': 'end', 'dominant-baseline': 'central' });
        text.textContent = fmt(v);
        grid.appendChild(text);
      }
      if (deep && down(deep) - y0 > 22 * u) {
        const text = svgEl('text', { class: 'tick', x: W, y: down(deep) - 2, 'text-anchor': 'end', 'dominant-baseline': 'central' });
        text.textContent = depth(deep);
        grid.appendChild(text);
      }
      const word = p.now ? 40 * u : 0, foot = H - 5 * u;
      for (const k of timeTicks(p.t0, end, W - ml - rim, 62 * u)) {
        const X = x(k.t), edge = X < ml + 2 || X > W - rim - 2, half = k.text.length * 3.4 * u;
        if (p.ahead ? Math.abs(X - x(p.t1)) < half + 20 * u || X + half > W : X + half > W - mr - word) continue;
        if (k.day && !edge) grid.appendChild(svgEl('line', { class: 'day', x1: X, x2: X, y1: mt, y2: H - mb }));
        const text = svgEl('text', { class: k.day ? 'tick is-day' : 'tick', x: Math.max(X, ml), y: foot, 'text-anchor': X < ml + half ? 'start' : 'middle' });
        text.textContent = k.text;
        grid.appendChild(text);
      }
      if (p.now) {
        const text = svgEl('text', { class: 'tick is-now', x: W - mr, y: foot, 'text-anchor': p.ahead ? 'middle' : 'end' });
        text.textContent = '现在';
        grid.appendChild(text);
      }
    }
    svg.appendChild(grid);

    const strip = p.heat ? { y: H - mb + 4 * u, h: 6 * u } : null;
    const lit = svgEl('rect', { class: 'band', y: mt, height: Math.max(0, (strip ? strip.y + strip.h + u : H - mb) - mt), rx: 2, visibility: 'hidden' });
    if (p.columns) svg.appendChild(lit);

    const body = svgEl('g', { 'clip-path': `url(#${id}c)`, class: 'tc-body' + (focus ? ' has-focus' : '') });
    const xs = t.map(x);
    const pitch = p.columns && n ? x(p.t0 + q.stride) - x(p.t0) : 0, thick = pitch - Math.max(0.9, pitch * 0.2), cut = Math.min(1, thick / 4);
    if (p.columns) {
      bands.forEach((b) => {
        let d = '';
        for (let i = 0; i < n; i++) {
          if (!(b.a.values[i] > 0)) continue;
          const X = xs[i] - pitch + (pitch - thick) / 2, Y = y(b.high[i]), h = Math.max(0.6, y(b.low[i]) - Y - (b.low[i] > 0 ? cut : 0));
          const v = (z) => Math.round(z * 100) / 100;
          d += `M${v(X)} ${v(Y)}h${v(thick)}v${v(h)}h${v(-thick)}z`;
        }
        body.appendChild(svgEl('path', { class: 'area is-columns' + (focus === b.a.id ? ' is-focus' : ''), 'data-id': b.a.id, d, style: { '--c': b.a.color } }));
        // The upper edge of every part in full colour: the level is what one reads.
        let e = '';
        for (let i = 0; i < n; i++) {
          if (!(b.a.values[i] > 0)) continue;
          const Y = y(b.high[i]), h = Math.min(1.8 * u, Math.max(0.6, y(b.low[i]) - Y - (b.low[i] > 0 ? cut : 0)));
          e += `M${Math.round((xs[i] - pitch + (pitch - thick) / 2) * 100) / 100} ${Math.round(Y * 100) / 100}h${Math.round(thick * 100) / 100}v${Math.round(h * 100) / 100}h${-Math.round(thick * 100) / 100}z`;
        }
        body.appendChild(svgEl('path', { class: 'area is-edge' + (focus === b.a.id ? ' is-focus' : ''), 'data-id': b.a.id, d: e, style: { '--c': b.a.color } }));
      });
    } else for (const b of bands) {
      body.appendChild(svgEl('path', { class: 'area' + (focus === b.a.id ? ' is-focus' : ''), 'data-id': b.a.id,
        d: bandPath(xs, b.high.map(y), b.low.map(y)), style: { '--c': b.a.color } }));
    }
    if (q.below && p.columns) {
      let d = '';
      q.below.values.forEach((v, i) => { if (v > 0) d += `M${xs[i] - pitch + (pitch - thick) / 2} ${y0 + 2}h${thick}v${Math.max(1, down(v) - y0 - 2)}h${-thick}z`; });
      body.appendChild(svgEl('path', { class: 'queue is-columns', d }));
    } else if (q.below) body.appendChild(svgEl('path', { class: 'queue-edge', d: linePath(xs.map((X, i) => [X, down(q.below.values[i] || 0)])) }));
    for (const l of lines) {
      body.appendChild(svgEl('path', { class: 'line' + (l.thin ? ' is-thin' : '') + (focus === l.id ? ' is-focus' : ''), 'data-id': l.id,
        d: linePath(xs.map((X, i) => [X, isNum(l.values[i]) ? y(l.values[i]) : null])), style: { '--c': l.color } }));
    }
    svg.appendChild(body);

    if (p.heat && n) {
      const f = ramp(...(p.heat.ramp || ['--u', 4])), wide = pitch || (W - ml - mr) / n;
      for (let i = 0; i < n; i++) {
        const v = p.heat.at(t[i]);
        body.appendChild(svgEl('rect', { class: isNum(v) ? 'heat' : 'heat is-none', x: xs[i] - wide + (wide - thick) / 2, y: strip.y, width: pitch ? thick : wide, height: strip.h, fill: isNum(v) ? f(v) : null }));
      }
    }
    if (!p.bare) svg.appendChild(svgEl('line', { class: 'base', x1: ml, x2: W - rim, y1: Math.round(y0) + 0.5, y2: Math.round(y0) + 0.5 }));
    for (const r of refs) {
      const Y = Math.round(y(r.y)) + 0.5;
      svg.appendChild(svgEl('line', { class: 'ref', x1: ml, x2: W - mr, y1: Y, y2: Y }));
      const text = svgEl('text', { class: 'ref-name', x: ml + 2, y: Y - mt < 16 * u ? Y + 14 * u : Y - 5 * u });
      text.textContent = r.name + ' ' + fmt(r.y);
      svg.appendChild(text);
    }
    if (p.ahead) {
      // The queue goes on below the line and gets shorter: hatched what probably still waits then, and lighter what may.
      const g = svgEl('g', { class: 'ahead' }), X0 = x(p.t1), X1 = W - rim, rest = (v) => y(-Math.max(0, p.ahead.cards - v)), likely = p.ahead.steps.find((s) => !s.dense), sure = p.ahead.steps.find((s) => s.dense);
      const edge = (s) => {
        let d = `M${X0} ${rest(0)}`, py = rest(0), px = X0;
        for (const [sec, v] of s ? s.points : []) { const X = Math.min(X1, x(p.t1 + sec)); d += (s.line ? '' : `L${X} ${py}`) + `L${X} ${rest(v)}`; py = rest(v); px = X; if (X >= X1) break; }
        return px < X1 ? `${d}L${X1} ${py}` : d;
      }, area = (d) => `M${X0} ${y0}L${d.slice(1)}L${X1} ${y0}Z`;
      for (const [k, gap] of [['a', 3.5], ['b', 6]]) {
        const kind = svgEl('pattern', { id: id + k, width: gap, height: gap, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' });
        kind.appendChild(svgEl('line', { class: 'hatch', x1: 0, x2: 0, y1: 0, y2: gap }));
        defs.appendChild(kind);
      }
      if (likely) {
        g.appendChild(svgEl('path', { class: 'ahead-may', d: area(edge(sure)) + area(edge(likely)), 'fill-rule': 'evenodd', fill: `url(#${id}b)` }));
        g.appendChild(svgEl('path', { class: 'ahead-fill', d: area(edge(likely)), fill: `url(#${id}a)` }));
        g.appendChild(svgEl('path', { class: 'ahead-edge', d: edge(likely) }));
      }
      const say = (p.ahead.say || []).find((lines) => lines.every((l) => wide(l, 12 * u) <= X1 - X0 - 2 * u)) || [];
      say.forEach((l, i) => { const text = svgEl('text', { class: 'ahead-say', x: X0 + 7 * u, y: y0 - 8 * u - (say.length - 1 - i) * 15.5 * u }); text.textContent = l; g.appendChild(text); });
      g.appendChild(svgEl('line', { class: 'nowline', x1: Math.round(X0) + 0.5, x2: Math.round(X0) + 0.5, y1: mt - 10 * u, y2: H - mb }));
      svg.appendChild(g);
    }
    const names = side ? rowNames({ side, y, y0, mt, strip, foot: H - mb, bands, u, wait: deep ? q.below.name : null }) : [];
    // The flag's pole stands on what was running then.
    const marks = (p.marks || []).filter((m) => m.t >= p.t0 && m.t <= p.t1), flags = flagsOf(marks, { x, from: ml, to: p.ahead ? x(p.t1) - 4 * u : W - rim + 6 * u, most: numbersIn((p.t1 - p.t0) / 3600), letters: new Set(marks.map((m) => m.cluster)).size > 1, mine: p.flagMine });
    if (p.flagMine) host.toggleAttribute('data-mine', flags.some((f) => f.sub));
    svg.append(...svgFlags(flags, { top: mt, foot({ w }) { const k = n ? clamp(nearest(t, w.t), 0, n - 1) : -1; return k < 0 ? y0 : Math.max(mt, y(Math.max(sum[k], k ? sum[k - 1] : 0)) - 3 * u); } }));
    // The row of the flags has its name at the right, over the numbers of the scale, unless a flag is there.
    const named = wide('回收潮', 12 * u) + 13 * u;
    if (flags.length && !p.bare && p.flagKey !== false && flags.every((k) => Math.max(k.X, k.text ? k.at + k.wide : 0) < W - named - 6 * u)) {
      const say = svgEl('text', { class: 'mark-k', x: W, y: mt - 6.5 * u, 'text-anchor': 'end' });
      say.textContent = '回收潮';
      svg.append(svgEl('path', { class: 'mark-s', d: `M${W - named} ${mt - 14.5 * u}h${8.4 * u}l${-4.2 * u} ${6.4 * u}z` }), say);
    }
    if (n && !p.bare && areas.length + lines.length === 1 && p.now && !p.columns) {
      const one = areas.length ? sum : lines[0].values;
      if (isNum(one[n - 1])) {
        svg.appendChild(svgEl('circle', { class: 'end', cx: x(t[n - 1]), cy: y(one[n - 1]), r: 4 * u, style: { '--c': (areas[0] || lines[0]).color } }));
      }
    }

    // The layer that follows the pointer.
    const hover = svgEl('g', { class: 'hover', visibility: 'hidden' });
    const hair = svgEl('line', { class: 'hair', y1: mt, y2: H - mb });
    if (!p.columns) hover.appendChild(hair);
    const dots = [...(p.columns ? [] : bands.map((b) => ({ color: b.a.color, y: (i) => y(b.high[i]), on: (i) => b.a.values[i] > 0 }))),
      ...lines.map((l) => ({ color: l.color, y: (i) => y(l.values[i]), on: (i) => isNum(l.values[i]) }))].map((d) => {
      const c = svgEl('circle', { class: 'dot', r: 4 * u, style: { '--c': d.color } });
      hover.appendChild(c);
      return Object.assign(d, { c });
    });
    const range = svgEl('rect', { class: 'range', y: mt, height: Math.max(0, H - mb - mt), visibility: 'hidden' });
    const soon = svgEl('line', { class: 'hair', y1: y0, y2: H - mb, visibility: 'hidden' });
    svg.append(range, hover, soon);

    // A column belongs to the time up to its right edge, so the pointer looks for the middle of one.
    geo = { x, y, ml, mr, W, H, mt, mb, t, mid: p.columns ? t.map((v) => v - q.stride / 2) : t, pitch, lit, below: q.below, bands, sum, lines, marks, flags, hover, hair, dots, range, clipRect, soon, names, right: W - rim };
    const back = had && svg.querySelector(`[data-name="${CSS.escape(had)}"]`);
    if (back) back.focus({ preventScroll: true });
    if (!shown && n && !p.bare) {
      shown = true;
      const full = Math.max(0, W - ml - mr);
      animate(520, (k) => clipRect.setAttribute('width', full * k));
    }
    if (at >= n) at = -1;
    if (cursor.t !== null) follow(cursor.t, cursor.from);
  }

  /** The names at the left of the rows. The parts of the stack stand beside their bands, moved apart where these are thin; when not all have
   *  room, the largest ones have it. → [{id, name, y, half, to}] of those that can be pointed at. */
  function rowNames({ side, y, y0, mt, strip, foot, bands, u, wait }) {
    const g = svgEl('g', { class: 'tc-names' }), high = 13.5 * u, room = side - 10 * u, out = [], amount = (b) => b.a.values.reduce((n, v) => n + (v || 0), 0);
    const plain = (text, Y) => { const node = svgEl('text', { class: 'tick', x: 0, y: Y + 4 * u }); node.textContent = text; g.appendChild(node); };
    const list = bands.map((b) => { const i = Math.max(0, b.high.findIndex((v, k) => v > 0 && b.a.values[k] > 0)); return { b, y: (y(b.low[i]) + y(b.high[i])) / 2 }; })
      .sort((m, n) => amount(n.b) - amount(m.b)).slice(0, Math.max(1, Math.floor((y0 - mt) / high))).sort((m, n) => bands.indexOf(n.b) - bands.indexOf(m.b));
    list.forEach((k, i) => { k.y = Math.max(k.y, i ? list[i - 1].y + high : mt + high / 2); });
    for (let i = list.length - 1; i >= 0; i--) list[i].y = Math.min(list[i].y, i < list.length - 1 ? list[i + 1].y - high : y0 - high / 2);
    for (const { b, y: Y } of list) {
      let text = b.a.name;
      while (text.length > 2 && wide(text, 11 * u) > room - 13 * u) text = text.replace(/.…?$/u, '…');
      const node = svgEl('g', { class: 'tc-name', 'data-name': b.a.id, tabindex: p.names.onPick ? '0' : null, role: p.names.onPick ? 'button' : null, 'aria-label': b.a.name, style: { '--c': b.a.color } }), say = svgEl('text', { class: 'tick', x: 13 * u, y: Y + 4 * u });
      say.textContent = text;
      node.append(svgEl('rect', { class: 'hit', x: -4 * u, y: Y - high / 2, width: side - 2 * u, height: high }), svgEl('rect', { class: 'key', x: 0, y: Y - 4 * u, width: 8 * u, height: 8 * u }), say);
      g.appendChild(node);
      out.push({ id: b.a.id, a: b.a, y: Y, half: high / 2, to: 15 * u + wide(text, 11 * u) });
    }
    if (wait && foot - y0 > 11 * u) plain(wait, (y0 + foot) / 2);
    if (strip) plain(p.heat.name, strip.y + strip.h / 2);
    svg.appendChild(g);
    return out;
  }

  /** One part comes forward; nothing has to be drawn anew for it. */
  function bring(id) {
    if (meant === id) return;
    meant = id;
    const on = id || p.focus || null;
    for (const g of svg.querySelectorAll('.tc-body')) g.classList.toggle('has-focus', !!on);
    for (const g of svg.querySelectorAll('[data-id]')) g.classList.toggle('is-focus', g.dataset.id === on);
  }
  function tellName(k, cx, cy) {
    const v = k.a.values.filter(isNum), fmt = p.format || num;
    showTip(host, cx, cy, { title: k.a.name, rows: v.length ? [{ shape: 'none', name: '现在', value: fmt(v[v.length - 1]) }, { shape: 'none', name: '平均', value: fmt(v.reduce((a, b) => a + b, 0) / v.length) }, { shape: 'none', name: '最多', value: fmt(Math.max(...v)) }] : null });
  }

  /* ----------------------------------------------------------- pointing */

  /** What is expected so many seconds after the present. */
  function expect(sec, cx, cy) {
    const X = Math.round(geo.x(p.t1 + sec)) + 0.5;
    point(-1);
    setCursor(null, null);
    geo.soon.setAttribute('x1', X);
    geo.soon.setAttribute('x2', X);
    geo.soon.setAttribute('visibility', 'visible');
    showTip(host, cx, cy, p.ahead.tip(sec));
  }

  function point(i) {
    at = i;
    const g = geo;
    if (!g) return;
    g.soon.setAttribute('visibility', 'hidden');
    if (i < 0) { g.hover.setAttribute('visibility', 'hidden'); g.lit.setAttribute('visibility', 'hidden'); return; }
    const X = g.x(g.t[i]);
    if (g.pitch) { g.lit.setAttribute('x', X - g.pitch); g.lit.setAttribute('width', g.pitch); g.lit.setAttribute('visibility', 'visible'); }
    g.hover.setAttribute('visibility', 'visible');
    g.hair.setAttribute('x1', X);
    g.hair.setAttribute('x2', X);
    for (const d of g.dots) {
      const on = d.on(i);
      d.c.setAttribute('visibility', on ? 'inherit' : 'hidden');
      if (on) { d.c.setAttribute('cx', X); d.c.setAttribute('cy', d.y(i)); }
    }
  }

  let asked = null;                // where the tooltip was asked for
  function tell(i, cx, cy) {
    asked = [cx, cy];
    const g = geo, fmt = p.format || ((v) => num(v)), time = g.t[i];
    const rows = [];
    if (p.areas && p.areas.length > 1 && p.total !== null) rows.push({ name: p.total || '合计', value: g.bands.some((b) => b.a.values[i] === null) ? '没有记录' : fmt(g.sum[i]) });
    for (const b of g.bands.slice().reverse()) {
      const v = b.a.values[i];
      if (v || v === null || g.bands.length === 1) rows.push({ color: b.a.color, shape: b.a.shape, name: b.a.name, value: v === null ? '没有记录' : fmt(v || 0), dim: p.focus && p.focus !== b.a.id });
    }
    for (const l of g.lines) if (isNum(l.values[i])) rows.push({ color: l.color, shape: 'line', name: l.name, value: fmt(l.values[i]) });
    if (g.below) rows.push({ shape: 'hollow', color: 'currentColor', name: g.below.name, value: isNum(g.below.values[i]) ? fmt(g.below.values[i]) : '没有记录' });
    if (p.heat && isNum(p.heat.at(time))) rows.push({ shape: 'none', name: p.heat.name, value: num(p.heat.at(time) * 100) + '%' });
    for (const r of p.refs || []) if (isNum(r.y)) rows.push({ shape: 'line', color: 'currentColor', name: r.name, value: fmt(r.y), dim: true });
    const near = g.marks.filter((m) => Math.abs(g.x(m.t) - g.x(time)) < Math.max(6, g.pitch * 1.5));
    showTip(host, cx, cy, { title: when(time), at: time, rows, foot: near.length ? near.map((m) => clock(m.t) + ' ' + m.name).join('，') : null });
  }

  function follow(time, from) {
    if (!geo) return;
    if (time === null || time < p.t0 || time > p.t1 || !geo.t.length) { if (from !== host) point(-1); return; }
    if (from !== host) point(nearest(geo.t, time));
  }

  pointer(svg, {
    move(X, Y, e) {
      const g = geo;
      if (!g || !g.t.length) return;
      if (drag) {
        const a = clamp(Math.min(drag.x, X), g.ml, g.W - g.mr), b = clamp(Math.max(drag.x, X), g.ml, g.W - g.mr);
        drag.a = g.x.invert(a);
        drag.b = g.x.invert(b);
        drag.moved = drag.moved || b - a > 6;
        g.range.setAttribute('x', a);
        g.range.setAttribute('width', b - a);
        g.range.setAttribute('visibility', drag.moved ? 'visible' : 'hidden');
      }
      const name = drag ? null : nameAt(X, Y);
      bring(name ? name.id : null);
      if (name) { point(-1); setCursor(null, null); svg.style.cursor = p.names.onPick ? 'pointer' : ''; tellName(name, e.clientX, e.clientY); return; }
      if (p.ahead && !drag && X > g.W - g.mr + 2 && X <= g.right + 4) { svg.style.cursor = ''; expect(Math.max(0, g.x.invert(X) - p.t1), e.clientX, e.clientY); return; }
      if (X < g.ml - 4 || X > g.W - g.mr + 4) { leave(); return; }
      const flag = p.onMark && !drag && Y < g.mt ? flagAt(g.flags, X) : null, i = nearest(g.mid, g.x.invert(X));
      svg.style.cursor = flag ? 'pointer' : '';
      point(flag ? -1 : i);
      setCursor(flag ? flag.w.t : g.t[i], host);
      if (flag && p.markTip) { showTip(host, e.clientX, e.clientY, p.markTip(flag.w)); return; }
      if (drag && drag.moved) showTip(host, e.clientX, e.clientY, { title: when(drag.a) + ' 到 ' + (monthDay(drag.a) === monthDay(drag.b) ? clock : when)(drag.b), foot: '松开后只看这一段' });
      else tell(i, e.clientX, e.clientY);
    },
    leave() { if (!drag) leave(); },
    click(X, Y) {
      if (!geo || (drag && drag.moved)) return;
      const name = nameAt(X, Y);
      if (name) { if (p.names.onPick) { leave(); p.names.onPick(name.id); } return; }
      const flag = p.onMark && Y < geo.mt ? flagAt(geo.flags, X) : null;
      if (flag) p.onMark(flag.w);
      else if (p.onPick) p.onPick(geo.x.invert(X));
    },
  });

  const nameAt = (X, Y) => X < geo.ml - 4 && geo.names.find((k) => Math.abs(k.y - Y) <= k.half && X <= k.to) || null;

  function leave() {
    point(-1);
    bring(null);
    hideTip(host);
    if (cursor.from === host) setCursor(null, null);
  }

  svg.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !p.onRange || !geo) return;
    const X = e.clientX - svg.getBoundingClientRect().left;
    if (X < geo.ml || X > geo.W - geo.mr) return;
    drag = { x: X, a: 0, b: 0, moved: false };
    svg.setPointerCapture(e.pointerId);
    e.preventDefault();
    svg.focus({ preventScroll: true });
  });
  svg.addEventListener('pointerup', () => {
    if (!drag) return;
    const d = drag;
    geo.range.setAttribute('visibility', 'hidden');
    // The click that follows still has to see that this was a drag.
    setTimeout(() => { drag = null; }, 0);
    if (d.moved && d.b - d.a >= 120) { leave(); p.onRange(Math.round(d.a), Math.round(d.b)); }
  });
  svg.addEventListener('pointercancel', () => { drag = null; geo.range.setAttribute('visibility', 'hidden'); });

  // The same readout without a pointer.
  svg.setAttribute('tabindex', '0');
  svg.addEventListener('focusin', (e) => {
    const k = geo && geo.names.find((x) => x.id === e.target.dataset.name);
    if (!k || !e.target.matches(':focus-visible')) return;
    const b = svg.getBoundingClientRect();
    bring(k.id);
    tellName(k, b.left + k.to, b.top + k.y);
  });
  svg.addEventListener('focusout', (e) => { if (e.target.dataset.name) leave(); });
  svg.addEventListener('keydown', (e) => {
    const g = geo;
    if (!g || !g.t.length) return;
    if (e.target.dataset.name) { if ((e.key === 'Enter' || e.key === ' ') && p.names.onPick) { e.preventDefault(); const id = e.target.dataset.name; leave(); p.names.onPick(id); } return; }
    // After the newest column the arrows go on in half hours, as far as something is expected.
    const n = g.t.length, more = p.ahead ? p.ahead.hours * 2 : 0, flags = p.onMark ? g.flags || [] : [], flag = flags[at - n - more], big = Math.max(1, Math.round(n / 12));
    const to = { ArrowLeft: at < 0 ? n - 1 : at - (e.shiftKey ? big : 1), ArrowRight: at < 0 ? 0 : at + (e.shiftKey && at < n - 1 ? big : 1), Home: 0, End: n - 1 }[e.key];
    if (e.key === 'Escape' && at >= 0) { e.stopPropagation(); leave(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && flag) { e.preventDefault(); leave(); p.onMark(flag.w); return; }
    if (to === undefined) return;
    e.preventDefault();
    const i = clamp(to, 0, n - 1 + more + flags.length), b = svg.getBoundingClientRect();
    // And after these through the flags, each of which opens its list.
    if (i >= n + more) { const f = flags[i - n - more]; point(-1); at = i; setCursor(f.w.t, host); if (p.markTip) showTip(host, b.left + f.X, b.top + g.mt, p.markTip(f.w)); return; }
    if (i >= n) { const sec = (i - n + 1) * 1800; expect(sec, b.left + g.x(p.t1 + sec), b.top + g.y(0)); at = i; return; }
    point(i);
    setCursor(g.t[i], host);
    tell(i, b.left + g.x(g.t[i]), b.top + g.mt);
  });
  svg.addEventListener('blur', leave);

  const off = onCursor(follow);
  const size = onWidth(host, (w, h) => { width = w; room = h; draw(); });

  return {
    update(next) {
      if (next === p) return;
      p = next;
      if (width) draw();
      // What was pointed at stays lit, with the figures of the new answer.
      if (!geo || at < 0 || at >= geo.t.length || cursor.from !== host) return;
      const i = at;
      point(i);
      if (asked && hasTip(host) && !drag) tell(i, ...asked);
    },
    destroy() { off(); size.destroy(); leave(); },
  };
}

export const TimeChart = island({ create: build });
