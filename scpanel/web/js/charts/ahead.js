/* What lies ahead of the requests in the queue, what the last days were like, and the hours of the day.
 *
 * h(AheadChart, {
 *   label, height (or 'fill'), past, future: minutes on either side of now, ticks: [minutes], the lines that go through,
 *   left: rem at the left end for the names of the projects, or 0, right: rem at the right end for the times, or 0,
 *   named: whether rows with room for it have the name of their request,
 *   rows: [{key, name, cards, waited, p20, p50, p80 (minutes), starting, late, color, project}], tip: (row) => content, onPick(row)
 * })
 *   Every request on a line of its own: left of now how long it has waited, in the outline that waiting has everywhere, right
 *   of it a place for each of its cards at the time by which half of such requests start, on a line from the time by which two in
 *   ten start to the one by which eight in ten do. The outline of a request that is older than the axis fades out at its end.
 *   With names of the projects at the left the rows of one project have to stand together.
 *
 * h(DueChart, {label, height, past, future, left, right, marks: [minutes], points: [[minutes, cards]], most, tip: (minutes) => content})
 *   How many cards will have started, on the same axis, with the figure at every mark. Left of now there is nothing.
 *
 * h(BeatChart, {
 *   label, height, rows: [[t, mine started, others started, mine taken, others taken]] by the hour, up, down: the highest hours
 *   of all clusters, flags: whether any of them has waves, waves: [{t, n: my cards}], axis: with the times, below the chart,
 *   aside: the texts for which there has to be room at the value axis, tip: (row) => content, waveTip: (wave) => content, onPick(t), onWave(wave)
 * })
 *   When cards were given out and taken back: above the line and below it, my own next to the line. The words for both stand before it.
 *
 * h(HoursChart, {label, height, max, marks: [[value, text]], unit, axis, aside, rows: [{hour, value or null, few, best}], ref: [value, text] or null, tip: (row) => content})
 *   How long requests waited that were made at each hour of the day, from the present hour on. `best`: the hours to choose, `ref` the
 *   wait to compare with, a line through all of them, `marks` and `unit` the value axis. `few`: the value rests on a handful of requests.
 *
 * Charts that stand below each other share the axis under the last one: with the same `aside` their plots end together.
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, clock, isNum, monthDay, now, num } from '../core/format.js';
import { rem, unit } from '../core/size.js';
import { heightOf, hideTip, linear, niceStep, onWidth, pointer, showTip, wide } from './core.js';
import { flagAt, flagsOf, numbersIn, svgFlags } from './flags.js';
import { corner } from './tile.js';

const r1 = (v) => Math.round(v * 10) / 10;
/** Whole pixels of the screen, or most of the thin bars would have blurred edges. */
const snap = (v) => { const dpr = window.devicePixelRatio || 1; return Math.round(v * dpr) / dpr; };
let ids = 0;

/** What they have in common: the drawing surface, and drawing again when the size, the theme or the content changes. */
function chart(name, make) {
  return island({ create(host, first) {
    const svg = svgEl('svg', { class: 'plot ' + name, role: 'img', tabindex: '0' }), c = { host, svg, p: first, W: 0, H: 0 };
    let room = 0;
    host.appendChild(svg);
    heightOf(host, first, 0, 90);        // before it is measured: a chart that fills its place must not give it a size of its own
    const draw = make(c), again = () => {
      c.H = heightOf(host, c.p, room, 90);
      svg.setAttribute('width', c.W);
      svg.setAttribute('height', c.H);
      svg.setAttribute('viewBox', `0 0 ${c.W} ${c.H}`);
      svg.setAttribute('aria-label', c.p.label || '');
      svg.textContent = '';
      draw(unit());
    };
    const size = onWidth(host, (w, h) => { c.W = w; room = h; again(); });
    return {
      update(next) { if (next !== c.p) { c.p = next; if (c.W) again(); } },
      destroy() { size.destroy(); hideTip(host); },
    };
  } });
}

/** Arrow keys through `count()` things: at() is the present one or -1, go(i) goes to one, leave() lets go, pick() opens it. */
/* `newest`: the last one of the hours, where more than these can be reached. */
function keys(svg, { count, at, go, leave, pick, newest = () => count() - 1, next = 'ArrowRight', back = 'ArrowLeft' }) {
  svg.addEventListener('keydown', (e) => {
    const n = count(), i = at();
    if (e.key === 'Escape' && i >= 0) { e.stopPropagation(); leave(); return; }
    if ((e.key === 'Enter' || e.key === ' ') && i >= 0 && pick) { e.preventDefault(); pick(i); return; }
    const to = { [back]: i < 0 ? newest() : i - 1, [next]: i + 1, Home: 0, End: newest() }[e.key];
    if (to === undefined || !n) return;
    e.preventDefault();
    go(clamp(to, 0, n - 1));
  });
  svg.addEventListener('blur', leave);
}

const BELOW = 14;                        // from the lower edge of a chart to the times that stand under it, so that all plots are equally high

const line = (cls, x1, y1, x2, y2) => svgEl('line', { class: cls, x1: r1(x1), y1: r1(y1), x2: r1(x2), y2: r1(y2) });
const box = (cls, x, y, w, h) => svgEl('rect', { class: cls, x, y, width: Math.max(0, w), height: Math.max(0, h) });
function words(cls, x, y, text, anchor = 'start') {
  const node = svgEl('text', { class: cls, x: r1(x), y: r1(y), 'text-anchor': anchor });
  node.textContent = text;
  return node;
}

/** The value axis at the right as in all charts here: a line and a figure at every mark, the highest one with the unit, which is not the
 *  zero. `other`: something else that is written there, [value, text]; the figures in its way are left out. `from`: where the plot begins.
 *  Returns where it ends. */
function valueAxis(svg, W, u, y, marks, unitName, aside, other, from = 0) {
  const seen = marks.filter(([v]) => !other || Math.abs(y(v) - y(other[0])) >= 13 * u), top = seen.reduce((a, b) => b[0] && (!a || y(b[0]) < y(a[0])) ? b : a, null);
  const end = snap(W - 10 * u - Math.max(...aside.map((text) => wide(text, 11 * u)))), grid = svgEl('g', { class: 'grid' });
  for (const [v] of marks) if (v) grid.appendChild(line('', from, Math.round(y(v)) + 0.5, end, Math.round(y(v)) + 0.5));
  for (const m of seen) grid.appendChild(words('tick', W, y(m[0]) + 4 * u, m === top ? `${m[1]} ${unitName}` : m[1], 'end'));
  if (other) grid.appendChild(words('tick is-ref', W, y(other[0]) + 4 * u, other[1], 'end'));
  svg.appendChild(grid);
  return end;
}

/** The largest whole number with one digit, or 15, that is not above `v`, with zeros behind it. */
const roundBelow = (v) => { const p = 10 ** Math.floor(Math.log10(Math.max(1, v))), first = Math.floor(v / p); return first === 1 && p > 1 && v >= 1.5 * p ? 1.5 * p : Math.max(1, first) * p; };

/** A name that is too long loses its middle: those of one project begin alike and differ at the end. */
function shorten(node, room) {
  const all = node.textContent;
  for (let n = all.length - 1; n > 1 && node.getComputedTextLength() > room; n--) node.textContent = all.slice(0, Math.ceil(n / 2)) + '…' + all.slice(all.length - Math.floor(n / 2));
}

/* -------------------------------------------------------------- the requests */

const NAME = 1.2;
/** The height of a row in rows of one card: every further card adds less than a whole one, a name above it a little more. */
export const heightIn = (cards, named) => 1 + (cards - 1) * 0.45 + (named ? NAME : 0);

/** The time in the column at the right; after a day the clock says nothing any more. */
const startText = (p50) => !isNum(p50) ? '说不准' : p50 < 1440 ? clock(now() + p50 * 60) : monthDay(now() + p50 * 60);

const LATE = 'M0 -4.6c.5 0 .8.2 1 .6l4.2 7.6c.4.7 0 1.5-.8 1.5h-8.8c-.8 0-1.2-.8-.8-1.5l4.2-7.6c.2-.4.5-.6 1-.6z';
const LINE = 13;                         // units: two texts below each other

export const AheadChart = chart('ahead', (c) => {
  const id = 'ahead' + (++ids);
  let spots = [], over = null, x = null, from = 0, end = 0;

  function draw(u) {
    const { p, W, H, svg } = c, parts = p.left ? p.rows.filter((r, i) => i && r.project !== p.rows[i - 1].project).length : 0, rift = 3 * u;
    const each = (H - parts * rift) / p.rows.reduce((s, r) => s + heightIn(r.cards, p.named), 0), head = p.named && each * NAME >= 12 * u ? Math.min(each * NAME, 18 * u) : 0, lit = over && over.row.key;
    from = rem(p.left || 0);
    end = W - rem(p.right || 0);
    x = linear(-p.past, p.future, from, end);
    const grid = svgEl('g', { class: 'grid' }), body = svgEl('g'), defs = svgEl('defs'), fade = svgEl('linearGradient', { id });
    fade.append(svgEl('stop', { class: 'ahead-far', offset: 0.2 }), svgEl('stop', { class: 'ahead-far', offset: 1, 'stop-opacity': 0 }));
    defs.appendChild(fade);
    for (const m of p.ticks) { const X = Math.round(x(m)) + 0.5; grid.appendChild(line('', X, 0, X, H)); }
    const names = [];
    let y = 0, told = -Infinity;
    spots = p.rows.map((row, i) => {
      if (parts && i && row.project !== p.rows[i - 1].project) y += rift;
      const h = heightIn(row.cards, p.named) * each, pitch = Math.min((h - head - 2 * u) / row.cards, 12 * u), mid = Math.round(y + (h + head) / 2), g = svgEl('g', { class: 'ahead-row', style: { '--c': row.color } });
      waited(g, row, mid, pitch, u);
      if (isNum(row.p50)) starts(g, row, mid, pitch, u);
      // The times stand under each other at the right end, as many as there is room for.
      if (p.right && mid - told >= LINE * u) { g.appendChild(words('ahead-at', W, mid + 4 * u, row.starting ? '启动中' : startText(row.p50), 'end')); told = mid; }
      body.appendChild(g);
      if (head) names.push([words('ahead-name', x(0) - 5 * u, mid - row.cards * pitch / 2 - 3 * u, row.name, 'end'), g, x(0) - 5 * u]);
      const spot = { row, g, y, h, X: isNum(row.p50) ? Math.min(end, x(row.p50)) : x(0) };
      y += h;
      return spot;
    });
    svg.append(defs, grid, body, line('ahead-now', x(0), 0, x(0), H));
    if (p.left) names.push(...projects(svg, u, H));
    for (const [node, g, room] of names) { g.appendChild(node); shorten(node, room); }
    over = null;
    light(spots.find((s) => s.row.key === lit) || null);
  }

  /** The names of the projects at the left, each beside its first row, and moved where two would lie on top of each other. */
  function projects(svg, u, H) {
    const all = spots.filter((s, i) => !i || s.row.project !== spots[i - 1].row.project).map((s) => ({ s, y: s.y + s.h / 2 })), g = svgEl('g');
    all.forEach((l, i) => { l.y = Math.max(l.y, i ? all[i - 1].y + LINE * u : 6 * u); });
    for (let i = all.length - 1, low = H - 6 * u; i >= 0; i--, low -= LINE * u) all[i].y = Math.min(all[i].y, low);
    svg.appendChild(g);
    return all.map(({ s, y }) => {
      const mark = svgEl('rect', { class: 'ahead-card', x: 0.75 * u, y: r1(y - 4 * u), width: 8 * u, height: 8 * u, rx: u, 'stroke-width': 1.5 * u, style: { '--c': s.row.color } });
      g.appendChild(mark);
      return [words('ahead-name', 14 * u, y + 4 * u, s.row.project.name), g, from - 20 * u];
    });
  }

  /** An outline per card from the time it was asked for until now, one for all of them where the rows are too low to tell them apart.
   *  It is open towards now, because the waiting goes on. */
  function waited(g, row, mid, pitch, u) {
    const far = x(-row.waited), high = pitch * row.cards, X = Math.min(x(0) - 3 * u, Math.max(from, far)), places = pitch < 5 * u ? 1 : row.cards, step = high / places;
    const h = places < row.cards ? Math.max(2, Math.round(step - 3 * u)) : Math.max(2, Math.round(Math.min(step * 0.5, 7 * u)));
    let d = '';
    for (let k = 0; k < places; k++) {
      const top = Math.round(mid + (k + 0.5 - places / 2) * step - h / 2) + 0.5;
      d += `M${r1(x(0) - 1)} ${top}H${Math.round(X) + 0.5}v${h}H${r1(x(0) - 1)}`;
    }
    g.appendChild(svgEl('path', { class: 'ahead-past', d }));
    if (far < from) g.appendChild(svgEl('rect', { x: r1(from), y: r1(mid - high / 2 - u), width: r1(36 * u), height: r1(high + 2 * u), fill: `url(#${id})` }));
    if (row.late) g.appendChild(svgEl('path', { class: 'ahead-late', d: LATE, transform: `translate(${r1(Math.max(from + 6 * u, far - 8 * u))} ${r1(mid)}) scale(${r1(u * Math.min(1, pitch / (9 * u)))})` }));
  }

  /** A place for every card at the time by which half of such requests start, one for all of them where the rows are too low to
   *  tell them apart. What starts after the end of the axis stands at the end, before an arrow. */
  function starts(g, row, mid, pitch, u) {
    const { future } = c.p, later = row.p50 > future, w = Math.min(10 * u, Math.max(6 * u, pitch - u)), X = later ? end - w / 2 - 7 * u : x(row.p50), to = isNum(row.p80) ? Math.min(end, x(row.p80)) : end;
    g.appendChild(line('ahead-range', later ? x(0) : x(isNum(row.p20) ? row.p20 : row.p50), mid, later ? X : to, mid));
    if (later) g.appendChild(svgEl('path', { class: 'ahead-later', d: `M${r1(end - 4 * u)} ${r1(mid - 3 * u)}l${r1(3 * u)} ${r1(3 * u)}l${r1(-3 * u)} ${r1(3 * u)}` }));
    else if (to < end) g.appendChild(line('ahead-range', to, mid - 2.5 * u, to, mid + 2.5 * u));
    const places = pitch < 5 * u ? 1 : row.cards, step = pitch * row.cards / places, h = places > 1 || row.cards === 1 ? Math.min(w, step - u) : step - u;
    for (let k = 0; k < places; k++) g.appendChild(svgEl('rect', { class: 'ahead-card', x: r1(X - w / 2), y: r1(mid + (k + 0.5 - places / 2) * step - h / 2), width: r1(w), height: r1(h), rx: r1(corner(Math.min(w, h))), 'stroke-width': r1(clamp(h * 0.2, 1, 1.5 * u)) }));
  }

  function light(s) {
    if (over && over !== s) over.g.classList.remove('is-lit');
    if (s) s.g.classList.add('is-lit');
    c.svg.classList.toggle('has-focus', !!s);
    over = s;
  }
  const leave = () => { light(null); hideTip(c.host); };
  const tell = (s, X, Y) => { light(s); showTip(c.host, X, Y, c.p.tip(s.row)); };
  const find = (Y) => spots.find((s) => Y < s.y + s.h) || spots[spots.length - 1];
  const pick = (s) => { leave(); c.p.onPick(s.row); };
  pointer(c.svg, { move(X, Y, e) { if (spots.length) tell(find(Y), e.clientX, e.clientY); }, leave, hits: () => spots.length > 0, click(X, Y) { if (spots.length) pick(find(Y)); } });
  keys(c.svg, { count: () => spots.length, at: () => spots.indexOf(over), leave, next: 'ArrowDown', back: 'ArrowUp', pick: (i) => pick(spots[i]),
    go(i) { const b = c.svg.getBoundingClientRect(), s = spots[i]; tell(s, b.left + s.X, b.top + s.y + s.h); } });
  return draw;
});

/* ------------------------------------------------- how many will have started */

export const DueChart = chart('due', (c) => {
  let x = null, y = null, at = null, hair = null, dot = null;
  const value = (m) => { let i = c.p.points.length - 1; while (i > 0 && c.p.points[i][0] > m) i--; const [a, v] = c.p.points[i], [b, w] = c.p.points[i + 1] || [a + 1, v]; return v + (w - v) * (m - a) / (b - a); };

  function draw(u) {
    const { p, W, H, svg } = c, base = Math.round(H - 18 * u), end = W - rem(p.right || 0);
    x = linear(-p.past, p.future, rem(p.left || 0), end);
    y = linear(0, p.most, base, 22 * u);
    const path = p.points.map(([m, v]) => `${r1(x(m))} ${r1(y(v))}`).join('L');
    svg.append(svgEl('path', { class: 'wash', d: `M${path}V${base}H${r1(x(0))}Z` }), svgEl('path', { class: 'line', d: 'M' + path }), line('base', x(0), base + 0.5, end, base + 0.5));
    let free = Infinity;
    p.marks.slice().reverse().forEach((m, i) => {
      const X = x(m), Y = y(value(m)), text = num(value(m)), before = p.marks[p.marks.length - 2 - i];
      svg.append(svgEl('circle', { class: 'dot', cx: r1(X), cy: r1(Y), r: r1(3.4 * u) }));
      // The figure stands to the left above its point, where a rising line leaves room; once all have started it is not repeated.
      if (X > free || (before !== undefined && text === num(value(before)))) return;
      svg.appendChild(words('due-n', X + (i ? 3 : 0) * u, Y - 8 * u, text, 'end'));
      free = X - text.length * 12 * u;
    });
    times(svg, u, H - 4 * u);
    hair = line('hair', 0, y(p.most), 0, base);
    dot = svgEl('circle', { class: 'dot', r: r1(4.4 * u) });
    svg.append(hair, dot);
    light(at);
  }

  /** "15 | 30 分 | 1 | 2 | 4 小时": every figure stands under its point, and the last one of its kind has the unit after it. */
  function times(svg, u, Y) {
    const { marks } = c.p;
    svg.appendChild(words('tick', x(0) - 2 * u, Y, '再过', 'end'));
    marks.forEach((m, i) => {
      const short = m < 60, text = short ? num(m) : num(m / 60, 1), next = marks[i + 1];
      svg.appendChild(words('tick', x(m), Y, text, 'middle'));
      if (next === undefined || short !== next < 60) svg.appendChild(words('tick', x(m) + wide(text, 11 * u) / 2 + 3 * u, Y, short ? '分' : '小时'));
    });
  }

  function light(m) {
    at = m;
    for (const node of [hair, dot]) node.setAttribute('visibility', m === null ? 'hidden' : 'visible');
    if (m === null) return;
    hair.setAttribute('x1', r1(x(m))); hair.setAttribute('x2', r1(x(m)));
    dot.setAttribute('cx', r1(x(m))); dot.setAttribute('cy', r1(y(value(m))));
  }
  const leave = () => { if (hair) light(null); hideTip(c.host); };
  const tell = (m, X, Y) => { light(m); showTip(c.host, X, Y, c.p.tip(m)); };
  pointer(c.svg, { move(X, Y, e) { const m = x.invert(X); if (m < 0) leave(); else tell(Math.min(m, c.p.future), e.clientX, e.clientY); }, leave });
  keys(c.svg, { count: () => c.p.marks.length, at: () => at === null ? -1 : c.p.marks.filter((m) => m <= at + 1e-6).length - 1, leave,
    go(i) { const b = c.svg.getBoundingClientRect(), m = c.p.marks[i]; tell(m, b.left + x(m), b.top + y(value(m))); } });
  return draw;
});

/* ---------------------------------------------------- given out and taken back */

/** The room for the flags of the waves above the bars. */
const headOf = (p, u) => (p.flags ? 19 : 4) * u;
const SAID = 50;                         // units: the words before the line, which say what is above it and what below

export const BeatChart = chart('beat', (c) => {
  let at = -1, each = 0, start = 0, band = null, flags = [], lit = null;

  function draw(u) {
    start = snap(SAID * u);
    const { p, W, H, svg } = c, top = Math.round(headOf(p, u)), bottom = Math.max(top + 9 * u, H - 1), high = bottom - top, most = p.up + p.down, k = high / most, base = Math.round(top + p.up * k), from = p.rows[0][0];
    // Low bars have room for one mark on either side, and it has to be one that they reach.
    const nice = niceStep(most, Math.min(8, high / (16 * u)), true), far = Math.max(p.up, p.down), step = nice <= far ? nice : roundBelow(far), marks = [];
    for (let v = -Math.floor(p.down / step) * step; v <= p.up; v += step) marks.push([v, num(Math.abs(v))]);
    const end = valueAxis(svg, W, u, (v) => base - v * k, marks, '张', p.aside, null, start), said = start - 6 * u;
    svg.append(words('beat-said', said, base - 5 * u, '开跑', 'end'), words('beat-said', said, base + 14 * u, '被收回', 'end'), svgEl('path', { class: 'beat-sign', d: `M${r1(said - 43.5 * u)} ${r1(base + 7.4 * u)}h${r1(7.4 * u)}l${r1(-3.7 * u)} ${r1(5.4 * u)}z` }));
    // The axis ends with the present hour, also when the rows do not reach it yet.
    each = (end - start) / Math.max(p.rows.length, Math.ceil((now() - from) / 3600));
    const gap = Math.max(1, each * 0.24), x = (t) => start + (t - from) / 3600 * each;
    band = svgEl('rect', { class: 'band', y: top, width: each, height: high, visibility: 'hidden' });
    svg.appendChild(band);
    p.rows.forEach(([t], i) => {
      const day = new Date(t * 1000), hour = day.getHours(), X = start + i * each;
      if (hour === 0) svg.appendChild(line('grid-day', Math.round(X) + 0.5, top, Math.round(X) + 0.5, bottom));
      if (p.axis && hour % 12 === 0 && X > start + 16 * u && X < end - 50 * u) svg.appendChild(words(hour ? 'tick' : 'tick is-day', X, H + BELOW * u, hour ? '12:00' : monthDay(t), 'middle'));
    });
    if (p.axis) svg.appendChild(words('tick is-now', end, H + BELOW * u, '现在', 'end'));
    p.rows.forEach(([, mine, rest, gone, others], i) => {
      const X = snap(start + i * each + gap / 2), w = snap(start + (i + 1) * each - gap / 2) - X, lost = gone + others;
      const bar = (cls, y0, y1) => { const y = snap(y0), tall = snap(y1) - y; if (tall > 0) svg.appendChild(box(cls, X, y, w, tall)); };
      bar('beat-mine', base - mine * k, base);
      bar('beat-rest', base - (mine + rest) * k, base - mine * k - (mine ? 1 : 0));
      bar('beat-mine', base + 1, base + 1 + gone * k);
      bar('beat-rest', base + 1 + gone * k + (gone ? 1 : 0), base + 1 + lost * k);
    });
    svg.appendChild(line('base', start, base + 0.5, end, base + 0.5));
    // The flags say how many of mine; their poles stop above the bars.
    flags = flagsOf(c.p.waves, { x, from: start, to: end, most: numbersIn(p.rows.length) });
    svg.append(...svgFlags(flags, { top, foot: () => top + u }));
    light(at);
  }

  function light(i) {
    at = i;
    if (!band) return;
    if (i >= 0) band.setAttribute('x', r1(start + i * each));
    band.setAttribute('visibility', i >= 0 ? 'visible' : 'hidden');
  }
  const leave = () => { lit = null; light(-1); hideTip(c.host); };
  const tell = (row, X, Y) => { light(c.p.rows.indexOf(row)); showTip(c.host, X, Y, c.p.tip(row)); };
  const rowAt = (X) => c.p.rows[Math.floor((X - start) / each)];
  pointer(c.svg, { leave, hits: (X) => X >= start,
    move(X, Y, e) {
      lit = Y < headOf(c.p, unit()) ? flagAt(flags, X) : null;
      const row = rowAt(X);
      if (lit) { light(-1); showTip(c.host, e.clientX, e.clientY, c.p.waveTip(lit.w)); } else if (row) tell(row, e.clientX, e.clientY); else leave();
    },
    click(X) { const w = lit && lit.w, t = (rowAt(X) || [now()])[0] + 1800; leave(); if (w) c.p.onWave(w); else if (X >= start) c.p.onPick(t); } });
  // After the last hour the keys go on to the flags.
  const n = () => c.p.rows.length;
  keys(c.svg, { count: () => n() + flags.length, newest: () => n() - 1, at: () => lit ? n() + flags.indexOf(lit) : at, leave,
    pick(i) { if (i < n()) { c.p.onPick(c.p.rows[i][0] + 1800); return; } const { w } = flags[i - n()]; leave(); c.p.onWave(w); },
    go(i) {
      const b = c.svg.getBoundingClientRect();
      lit = flags[i - n()] || null;
      if (lit) { light(-1); showTip(c.host, b.left + lit.X, b.top + 12, c.p.waveTip(lit.w)); } else tell(c.p.rows[i], b.left + start + (i + 0.5) * each, b.top + b.height / 2);
    } });
  return draw;
});

/* --------------------------------------------------------- the hours of the day */

export const HoursChart = chart('hours', (c) => {
  let at = -1, each = 0, end = 0, band = null;

  function draw(u) {
    const { p, W, H, svg } = c, base = Math.round(Math.max(9 * u, H - 1)), y = linear(0, p.max, base, 6 * u), gap = Math.max(1, 1.6 * u);
    end = valueAxis(svg, W, u, y, p.marks, p.unit, p.aside, p.ref);
    each = end / p.rows.length;
    band = svgEl('rect', { class: 'band', y: 0, width: each, height: base, visibility: 'hidden' });
    svg.appendChild(band);
    p.rows.forEach((r, i) => {
      const X = snap(i * each + gap / 2), w = snap((i + 1) * each - gap / 2) - X;
      if (!isNum(r.value)) { svg.appendChild(line('gap', X + w / 2 - 2 * u, base - 5 * u, X + w / 2 + 2 * u, base - 5 * u)); return; }
      const Y = Math.min(base - 1, snap(y(r.value)));
      svg.appendChild(box('hours-one' + (r.best ? ' is-best' : '') + (r.few ? ' is-few' : ''), X, Y, w, base - Y));
    });
    svg.appendChild(line('base', 0, base + 0.5, end, base + 0.5));
    if (p.ref) svg.appendChild(line('ref', 0, Math.round(y(p.ref[0])) + 0.5, end, Math.round(y(p.ref[0])) + 0.5));
    if (p.axis) names(u);
    light(at);
  }

  /** The names of the present hour and of every sixth where there is room. */
  function names(u) {
    const { p, H, svg } = c, half = 16 * u, taken = [];
    const put = (i, cls) => {
      const mid = clamp((i + 0.5) * each, i ? half : 12 * u, end - half);
      if (taken.some((x) => Math.abs(x - mid) < 2 * half + 8 * u)) return;
      taken.push(mid);
      svg.appendChild(words(cls, mid, H + BELOW * u, p.rows[i].hour + ' 点', 'middle'));
    };
    put(0, 'tick is-now');
    p.rows.forEach((r, i) => { if (r.hour % 6 === 0) put(i, 'tick'); });
  }

  function light(i) {
    at = i;
    if (!band) return;
    if (i >= 0) band.setAttribute('x', r1(i * each));
    band.setAttribute('visibility', i >= 0 ? 'visible' : 'hidden');
  }
  const leave = () => { light(-1); hideTip(c.host); };
  const tell = (i, X, Y) => { light(i); showTip(c.host, X, Y, c.p.tip(c.p.rows[i])); };
  pointer(c.svg, { move(X, Y, e) { tell(clamp(Math.floor(X / each), 0, c.p.rows.length - 1), e.clientX, e.clientY); }, leave });
  keys(c.svg, { count: () => c.p.rows.length, at: () => at, leave, go(i) { const b = c.svg.getBoundingClientRect(); tell(i, b.left + (i + 0.5) * each, b.top); } });
  return draw;
});
