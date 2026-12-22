/* Upright bars, one per day or hour: stacked by part above the baseline, and what was lost hanging below it.
 *
 * h(BarChart, {
 *   label, height (or 'fill'),
 *   items: [{key, name, parts: [{id, name, color, value}], below: [{id, name, color, value}], inner: {name, color, value}, note, muted, missing}],
 *      inner: a part of the sum, drawn inside the bar (what of the hours was useful); a part with `least` is drawn at least that
 *      many pixels high, also when its value is 0
 *      missing: nothing is known of it, which is a short dash and not a 0; its note says why
 *      A function (n) => items gets the number of bars that have room, when every one takes `pitch` pixels; the axis must have `ticks` then
 *   tick: (item, i) => text or null,       the names under the axis
 *   format, axis, whole, max, deep, total, as in TimeChart; `deep` is the end of the scale below the baseline;
 *      ticks: the values of the axis, when they are given; the last one is its end
 *   values: false                          no axis with values and no grid, for small charts that carry their figures beside them
 *   refs: [{y, name}], mark: 'max' | 'last' | null, the one bar whose sum is written on it
 *   now: true, the last bar is the present; since: {key, text}: from this bar on there is something, with a line and its text (or {at, text}: from the bar
 *      whose `to` is later than this)
 *   current: key, onPick(item)
 * })
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, num } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, barPath, heightOf, hasTip, hideTip, linear, onWidth, pointer, showTip, valueTicks } from './core.js';

const GAP = 2, THICK = 24, ROUND = 4, FINE = 12, EVEN = 6;       // below FINE pixels a bar has whole pixels and square corners, below EVEN its gap as well

const total = (list) => (list || []).reduce((s, x) => s + (x.value || 0), 0);

/* A bar that hangs down, rounded at its lower end. */
function hangPath(x, y, w, h, r) {
  const q = Math.max(0, Math.min(r, w / 2, h));
  return `M${x} ${y}V${y + h - q}Q${x} ${y + h} ${x + q} ${y + h}H${x + w - q}Q${x + w} ${y + h} ${x + w} ${y + h - q}V${y}Z`;
}

function build(host, first) {
  let p = first, width = 0, room = 0, at = -1, geo = null, shown = false;
  const svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' });
  host.appendChild(svg);

  function draw(grow = 1) {
    const W = width, H = heightOf(host, p, room, 180), u = unit(), fmt = p.axis || ((v) => num(v)), full = p.format || fmt, plain = p.bare || p.values === false;
    const edge = (list) => (10 + Math.max(0, ...list.map((v) => fmt(v).length)) * 6.8) * u, items = typeof p.items === 'function' ? p.items(Math.max(1, Math.floor((W - (plain ? 0 : edge(p.ticks))) / Math.round(p.pitch * u)))) : p.items || [], n = items.length;
    svg.setAttribute('width', W);
    svg.setAttribute('height', H);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('aria-label', p.label || '');
    svg.textContent = '';
    const ups = items.map((i) => total(i.parts)), downs = items.map((i) => total(i.below));
    const refs = p.refs || [];
    const top = p.ticks ? p.ticks[p.ticks.length - 1] : p.max || Math.max(0, ...ups, ...refs.map((r) => r.y || 0)), deep = p.deep || Math.max(0, ...downs);
    const ticks = plain ? { max: top || 1, values: [] } : p.ticks ? { max: top, values: p.ticks } : valueTicks(top, H < 130 * u ? 2 : 3, p.whole !== false);
    const mr = plain ? 0 : edge(deep ? [...ticks.values, deep] : ticks.values), mt = p.mark || p.since ? 20 * u : plain ? 2 : 8 * u, mb = p.bare ? 2 : (plain ? 18 : 21) * u;
    const y = linear(deep ? -deep * (plain ? 1 : 1.06) : 0, ticks.max, H - mb, mt), y0 = y(0);
    // Many thin bars get whole pixels, all of them the same. A gap may be a pixel wider than the next one, which only shows between
    // very thin bars: there the gaps are the same too, and what is left over stands before the first bar.
    const own = n ? (W - mr) / n : 0, fine = own < FINE * u && own > 2, even = fine && own < EVEN, band = even ? Math.floor(own) : own, ml = even ? Math.floor(W - mr) - band * n : 0;
    const thick = fine ? Math.floor(band) - (band > 7 ? 2 : 1) : Math.max(1, Math.min(THICK * u, band > 8 ? band * 0.74 : band)), r = fine ? 0 : Math.min(thick > 14 ? ROUND * u : 2.4 * u, thick / 2);

    const grid = svgEl('g', { class: 'grid' });
    if (!p.bare) {
      for (const v of ticks.values) {
        const Y = Math.round(y(v)) + 0.5;
        if (v > 0) grid.appendChild(svgEl('line', { x1: 0, x2: W - mr, y1: Y, y2: Y }));
        const text = svgEl('text', { class: 'tick', x: W, y: y(v), 'text-anchor': 'end', 'dominant-baseline': 'central' });
        text.textContent = fmt(v);
        grid.appendChild(text);
      }
      if (deep && !plain && y(-deep) - y0 > 22 * u) {
        const text = svgEl('text', { class: 'tick', x: W, y: y(-deep) - 2, 'text-anchor': 'end', 'dominant-baseline': 'central' });
        text.textContent = fmt(deep);
        grid.appendChild(text);
      }
      let last = -Infinity;
      const line = H - (plain ? 3 : 5) * u, stop = W - mr - (p.now ? 40 * u : 0);
      items.forEach((it, i) => {
        const name = p.tick ? p.tick(it, i) : it.name;
        if (!name) return;
        const half = String(name).length * 3.4 * u, mid = ml + band * (i + 0.5), start = mid - half < ml;
        const from = start ? ml : mid - half, to = from + 2 * half;
        if (from < last + 8 * u || to > stop + (p.now ? 0 : 8 * u)) return;
        last = to;
        const text = svgEl('text', { class: 'tick', x: start ? ml : mid, y: line, 'text-anchor': start ? 'start' : 'middle' });
        text.textContent = name;
        grid.appendChild(text);
      });
      if (p.now && n) {
        const text = svgEl('text', { class: 'tick is-now', x: W - mr - (band - thick) / 2, y: line, 'text-anchor': 'end' });
        text.textContent = p.now === true ? '现在' : p.now;
        grid.appendChild(text);
      }
    }
    svg.appendChild(grid);

    const lit = svgEl('rect', { class: 'band', y: Math.max(0, mt - 4), width: band, height: Math.max(0, H - mb - mt + 4), rx: 3 * u, visibility: 'hidden' });
    svg.appendChild(lit);

    const body = svgEl('g', { class: 'bars' });
    items.forEach((it, i) => {
      const x = fine ? ml + Math.round(band * i) : band * i + (band - thick) / 2;
      const g = svgEl('g', { class: 'bar' + (it.muted ? ' is-muted' : '') + (p.current !== undefined && p.current === it.key ? ' is-current' : '') });
      if (it.missing) {
        const half = fine ? thick / 2 : 3, Y = fine ? y0 - 2.5 : y0 - 5;
        g.appendChild(svgEl('line', { class: 'gap', x1: x + thick / 2 - half, x2: x + thick / 2 + half, y1: Y, y2: Y }));
        body.appendChild(g);
        return;
      }
      for (const [list, dir] of [[it.parts, 1], [it.below, -1]]) {
        const parts = (list || []).filter((q) => q.value > 0 || q.least);
        let sum = 0;
        parts.forEach((q, j) => {
          const a = y(dir * sum * grow), b = y(dir * (sum + q.value) * grow);
          sum += q.value;
          const over = j === parts.length - 1;
          // Neighbours in a stack are kept apart by a gap in the colour of the surface.
          const cut = j ? (thick > 12 ? GAP : 1) : 0;
          const size = Math.max(Math.abs(a - b) - cut, q.least || 0.75);
          const d = dir > 0 ? (over ? barPath(x, a - cut - size, thick, size, r, 'top') : `M${x} ${a - cut - size}h${thick}v${size}h${-thick}z`)
            : (over ? hangPath(x, a + cut + 1.5, thick, size, r) : `M${x} ${a + cut + 1.5}h${thick}v${size}h${-thick}z`);
          g.appendChild(svgEl('path', { class: dir > 0 ? 'part' : 'part is-below', d, style: { '--c': q.color } }));
        });
      }
      if (it.inner && it.inner.value > 0) {
        const b = y(it.inner.value * grow);
        g.appendChild(svgEl('path', { class: 'part is-inner', d: barPath(x, b, thick, Math.max(1, y0 - b), r, 'top'), style: { '--c': it.inner.color } }));
      }
      body.appendChild(g);
    });
    svg.appendChild(body);
    const born = p.since ? items.findIndex((it) => p.since.at === undefined ? it.key === p.since.key : it.to > p.since.at) : -1;
    if (born > 0) {
      const X = Math.round(ml + band * born) + 0.5, left = X > (W - mr) * 0.4;
      svg.appendChild(svgEl('line', { class: 'since', x1: X, x2: X, y1: 3 * u, y2: y0 }));
      const text = svgEl('text', { class: 'tick', x: X + (left ? -7 : 7) * u, y: 12 * u, 'text-anchor': left ? 'end' : 'start' });
      text.textContent = p.since.text;
      svg.appendChild(text);
    }
    if (!p.bare) svg.appendChild(svgEl('line', { class: 'base', x1: 0, x2: W - mr, y1: Math.round(y0) + 0.5, y2: Math.round(y0) + 0.5 }));
    for (const ref of refs) {
      if (!ref.y) continue;
      const Y = Math.round(y(ref.y)) + 0.5;
      svg.appendChild(svgEl('line', { class: 'ref', x1: 0, x2: W - mr, y1: Y, y2: Y }));
      const text = svgEl('text', { class: 'ref-name', x: ml + 2, y: Y - 5 * u });
      text.textContent = ref.name + ' ' + full(ref.y);
      svg.appendChild(text);
    }
    if (p.mark && n && grow === 1) {
      const i = p.mark === 'last' ? n - 1 : ups.indexOf(Math.max(...ups));
      if (ups[i] > 0) {
        const text = svgEl('text', { class: 'cap', x: clamp(ml + band * (i + 0.5), ml + 14 * u, W - mr - 14 * u), y: y(ups[i]) - 6 * u, 'text-anchor': 'middle' });
        text.textContent = full(ups[i]);
        svg.appendChild(text);
      }
    }
    geo = { ml, mr, band, n, W, lit, y, ups, mt, items };
    if (at >= n) at = -1;
    if (at >= 0) light(at);
  }

  function light(i) {
    at = i;
    if (!geo) return;
    if (i < 0) { geo.lit.setAttribute('visibility', 'hidden'); return; }
    geo.lit.setAttribute('x', geo.ml + geo.band * i);
    geo.lit.setAttribute('visibility', 'visible');
  }

  let asked = null;                // where the tooltip was asked for
  function tell(i, x, y) {
    asked = [x, y];
    const it = geo.items[i], fmt = p.format || ((v) => num(v)), rows = [];
    if (it.missing) { showTip(host, x, y, { title: it.title || it.name, at: it.at, note: it.note || '没有记录' }); return; }
    const parts = (it.parts || []).filter((q) => q.value > 0 || it.parts.length === 1);
    if (it.parts && it.parts.length > 1 && p.total !== null) rows.push({ name: p.total || '合计', value: fmt(geo.ups[i]) });
    for (const q of parts.slice().reverse()) rows.push({ color: q.color, name: q.name, value: fmt(q.value || 0) });
    if (it.inner) rows.push({ color: it.inner.color, name: it.inner.name, value: fmt(it.inner.value) });
    for (const q of it.below || []) if (q.value > 0 || p.values === false) rows.push({ color: q.color, name: q.name, value: fmt(q.value) });
    showTip(host, x, y, { title: it.title || it.name, at: it.at, rows, foot: it.note });
  }

  const find = (X) => geo && X >= geo.ml && X <= geo.W - geo.mr && geo.band ? clamp(Math.floor((X - geo.ml) / geo.band), 0, geo.n - 1) : -1;
  const leave = () => { light(-1); hideTip(host); };
  pointer(svg, {
    move(X, Y, e) {
      const i = find(X);
      if (i < 0) { leave(); return; }
      light(i);
      tell(i, e.clientX, e.clientY);
    },
    leave,
    hits: (X) => !!p.onPick && find(X) >= 0,
    click(X) { const i = find(X); if (i >= 0 && p.onPick) p.onPick(geo.items[i]); },
  });
  svg.addEventListener('keydown', (e) => {
    if (!geo || !geo.n) return;
    if (e.key === 'Escape' && at >= 0) { e.stopPropagation(); leave(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && at >= 0 && p.onPick) { e.preventDefault(); p.onPick(geo.items[at]); return; }
    const to = { ArrowLeft: at < 0 ? geo.n - 1 : at - 1, ArrowRight: at + 1, Home: 0, End: geo.n - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const i = clamp(to, 0, geo.n - 1), b = svg.getBoundingClientRect();
    light(i);
    tell(i, b.left + geo.ml + geo.band * (i + 0.5), b.top + geo.mt);
  });
  svg.addEventListener('blur', leave);

  const size = onWidth(host, (w, h) => {
    width = w;
    room = h;
    if (!shown && p.items && (p.items.length || typeof p.items === 'function')) { shown = true; animate(420, (k) => draw(k)); }
    else draw();
  });
  return {
    update(next) {
      if (next === p) return;
      const same = next.items === p.items && next.current === p.current && next.height === p.height;
      p = next;
      if (!width || same) return;
      shown = shown || !!(p.items && p.items.length);
      draw();
      if (geo && at >= 0 && asked && hasTip(host)) tell(at, ...asked);
    },
    destroy() { size.destroy(); hideTip(host); },
  };
}

export const BarChart = island({ create: build });
