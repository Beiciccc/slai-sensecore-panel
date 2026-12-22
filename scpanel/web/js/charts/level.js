/* What is written into a store: the store as a column of cells with its past and its future (Level), and what every day added (Added).
 *
 * h(Level, {
 *   label, height (or 'fill'), class,
 *   data: {                       one object, a new one when anything in it is new
 *     now, days,                  the present, and how many days of the past are told
 *     quota, row, cells,          bytes; bytes of a row of the column, and into how many cells it is divided
 *     level,                      what is written now, as exactly as it can be known
 *     course: [[t, bytes]],       the readings in steps, the last one is the present; null: not known
 *     rate, since,                bytes a day at which it goes on (null: nobody can tell), and since when that is measured
 *     due: {t, from, to},         when it is full at this rate: the most likely moment, the earliest, the latest; null: never, or unknown
 *     jumps: [{t, to, by}],       sudden changes: when, to which level, by how much
 *     size: (bytes) => text,      how an amount is written
 *     names: {limit: [the longest, …], calendar, fresh, due, range, past}      the words in the picture
 *     freeing: [{by, words: [text, text], note: [the longest, …]}]       what it brings to free so many bytes, from the least amount on
 *   },
 *   tip: (what is pointed at) => content of the tooltip; see told()
 *   onPick: (t) => …              a moment of the past; reach: how many seconds back one can be picked
 * })
 *
 * The readings lie at the left as layers, one for each row of the column, from the day they were written on. Through them goes the
 * line of the last days, and as steeply as it came it goes on at the right, dashed, up to the limit. The bright cells are what it
 * has climbed, the free ones carry the calendar of what is to come. Below that line it stands at the height of every amount how long
 * it would last without so much of it; pointing at a row empties the column down to it and tells it for that one.
 *
 * h(Added, {
 *   label, height (or 'fill'),
 *   data: {days: [{key, up, down, missing}], one, name: (day, i) => text or null, text: (bytes) => text}      `one`: bytes of a cell
 *   tip: (day) => content of the tooltip
 * })
 * A pile of cells for every day, and hollow below the line what was taken away.
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, clock, midnight, monthDay } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, hasTip, heightOf, hideTip, lastAt, onWidth, pointer, showTip, wide } from './core.js';
import { corner } from './tile.js';

const DAY = 86400;
let ids = 0;

/* Edges lie on the pixels of the screen, or the gaps between the cells would differ. */
const dots = () => Math.min(3, window.devicePixelRatio || 1);
const near = (v) => Math.round(v * dots()) / dots(), under = (v) => Math.floor(v * dots() + 1e-6) / dots();
const f1 = (v) => Math.round(v * 100) / 100;
const plate = (x, y, w, h, r) => `M${f1(x + r)} ${f1(y)}h${f1(w - 2 * r)}a${r} ${r} 0 0 1 ${r} ${r}v${f1(h - 2 * r)}a${r} ${r} 0 0 1 ${-r} ${r}h${f1(2 * r - w)}a${r} ${r} 0 0 1 ${-r} ${-r}v${f1(2 * r - h)}a${r} ${r} 0 0 1 ${r} ${-r}z`;

/** Puts elements into an SVG: put(name, attributes), path(class, d), text(class, x, y, words, anchor). */
function pen(svg) {
  const put = (name, attrs, into = svg) => { const node = svgEl(name, attrs); into.appendChild(node); return node; };
  return {
    put,
    path: (cls, d, into) => d && put('path', { class: cls, d }, into),
    text: (cls, x, y, words, anchor = 'middle', into) => { const node = put('text', { class: cls, x: f1(x), y: f1(y), 'text-anchor': anchor }, into); node.textContent = words; return node; },
  };
}
function sized(svg, W, H, label) {
  for (const [k, v] of [['width', W], ['height', H], ['viewBox', `0 0 ${W} ${H}`], ['aria-label', label || '']]) svg.setAttribute(k, v);
  svg.textContent = '';
}

/* ------------------------------------------------------------- the calendar */

const dateOf = (t) => new Date(t * 1000);
const plusDays = (t, n) => { const d = dateOf(midnight(t)); d.setDate(d.getDate() + n); return d.getTime() / 1000; };
const nextMonth = (t) => { const d = dateOf(midnight(t)); d.setDate(1); d.setMonth(d.getMonth() + 1); return d.getTime() / 1000; };

/* The steps in which the free cells are dated, the finest first: how long one is, when the next one after t begins, and its names,
 * the one to be preferred first, set tight, since a cell is small. The first day of a month bears the name of the month, the first
 * month that of the year. */
const dayName = (t) => dateOf(t).getDate() === 1 ? `${dateOf(t).getMonth() + 1}月` : String(dateOf(t).getDate());
const hours = (n) => ({ span: n * 3600, next: (t) => { let x = midnight(t); while (x <= t) x += n * 3600; return Math.min(x, plusDays(t, 1)); }, text: (t) => t === midnight(t) ? [dayName(t)] : [clock(t), `${dateOf(t).getHours()}点`] });
const days = (n) => ({ span: n * DAY, next: (t) => { let x = plusDays(t, 1); while ((dateOf(x).getDate() - 1) % n || (n > 1 && dateOf(x).getDate() > 29)) x = plusDays(x, 1); return x; }, text: (t) => [dayName(t)] });
const months = (n) => ({ span: n * 30 * DAY, next: (t) => { let x = nextMonth(t); while (dateOf(x).getMonth() % n) x = nextMonth(x); return x; }, text: (t) => { const m = dateOf(t).getMonth(), y = dateOf(t).getFullYear(); return m ? [`${m + 1}月`, String(m + 1)] : [String(y), `${y % 100}年`, '1月']; } });
const CALENDAR = [hours(1), hours(3), hours(6), hours(12), days(1), days(2), days(5), days(10), months(1), months(3), months(12)];

/** What is written into the free cells: [{i, text: [names]}]. `at` tells into which of them the store has come at a moment, `pace` is
 *  the seconds one cell takes. The finest step that leaves two cells between its names and has no more than 18 of them; hours only
 *  when days would say little. */
function calendar(now, pace, n, at) {
  const all = n * pace, step = CALENDAR.find((s) => s.span >= 2.5 * pace && s.span * 18 >= all && (s.span >= DAY || all < 3 * DAY)), out = [];
  if (!step || !n) return out;
  let t = step.next(now);
  if (at(t) > 0) out.push({ i: 0, text: ['今天'] });
  for (let i; (i = Math.max(0, at(t))) < n; t = step.next(t)) out.push({ i, text: step.text(t) });
  return out;
}

/* ------------------------------------------------------------ the geometry */

/** When the level last rose to `b` bytes; null when it was there from the beginning. */
function writtenAt(course, b) {
  for (let i = course.length - 1; i >= 0; i--) if (course[i][1] < b) return i + 1 < course.length ? course[i + 1][0] : null;
  return null;
}
/** What the line of the last days has climbed. */
const climbed = (d) => d.rate > 0 ? Math.min(d.level, d.rate * (d.now - d.since) / DAY) : 0;

/** The column stands a little left of the middle: the words are at its right. It hangs from the top, so that the words above it always
 *  stand at the same height; what is left of the room by whole pixels stays below. Both sides have one scale of time, so the line goes
 *  on as steeply as it came. As long as nothing can be told of what is to come, the column stands at the right end. */
function arrange(d, W, H, u) {
  const pad = near(5 * u), head = 27 * u, foot = 25 * u, rows = Math.ceil(d.quota / d.row - 1e-6);
  const pitch = clamp(under((H - head - foot - 2 * pad) / rows), 5, 46 * u), gap = near(Math.max(1, pitch * 0.08));
  const cell = under(clamp(W * 0.36 / d.cells - gap, Math.max(26 * u, pitch - gap), 1.6 * pitch + 8 * u)), wideOf = d.cells * (cell + gap) - gap + 2 * pad;
  const left = near((W - wideOf) * (d.rate === null && !d.freeing.length ? 1 : 0.46)), right = left + wideOf, y0 = near(head + pad + rows * pitch), span = d.days * DAY;
  return {
    pad, pitch, gap, cell, left, right, wide: wideOf, y0, rows, top: near(y0 - d.quota / d.row * pitch),
    y: (b) => y0 - b / d.row * pitch,
    x: (t) => t <= d.now ? left * (1 - (d.now - t) / span) : right + (t - d.now) / span * left,
    when: (X) => X < left ? d.now - (1 - X / left) * span : d.now + (X - right) / left * span,
    box: (i) => [left + pad + (i % d.cells) * (cell + gap), y0 - (Math.floor(i / d.cells) + 1) * pitch + gap / 2, cell, pitch - gap],
  };
}

/** The days named below the picture, as many as have room: those that were and those that come. */
function dates(d, g, W, u) {
  const step = [1, 2, 3, 5, 7, 10, 15].find((n) => g.left / d.days * n >= 42 * u) || 15, out = [];
  for (let k = step; k <= d.days; k += step) for (const n of [-k, k]) { const t = plusDays(d.now, n), X = g.x(t); if (X >= 0 && X < W - 16 * u) out.push([t, X]); }
  return out;
}

/* ------------------------------------------------------------------ drawing */

function buildLevel(host, first) {
  let p = first, W = 0, room = 0, g = null, at = null, shown = false;
  const id = 'layers' + (++ids), svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' }), mark = svgEl('g', { class: 'at' });
  host.appendChild(svg);

  function draw() {
    const d = p.data, u = unit(), H = heightOf(host, p, room, 480), to = pen(svg);
    g = arrange(d, W, H, u);
    sized(svg, W, H, p.label);
    const clip = to.put('rect', { x: -2, y: 0, width: W + 4, height: H }, to.put('clipPath', { id }, to.put('defs'))), grown = to.put('g', { 'clip-path': `url(#${id})` });
    if (d.course) ground(d, to, grown);
    axis(d, u, to);
    column(d, u, to);
    pace(d, to, to.put('g', { 'clip-path': `url(#${id})` }));
    names(d, u, to);
    freeing(d, u, to);
    svg.appendChild(mark);
    if (at) point(at);
    if (!shown) { shown = true; animate(700, (k) => { clip.setAttribute('y', H * (1 - k)); }); }
  }

  /* the readings: solid ground up to each of them, cut into the rows of the column */
  function ground(d, to, into) {
    const from = d.now - d.days * DAY, told = d.course.slice(Math.max(0, lastAt(d.course, from, (q) => q[0]))).map(([t, b]) => [f1(Math.max(0, g.x(Math.max(from, t)))), f1(g.y(Math.min(b, d.quota)))]), x0 = told[0][0];
    to.path('ground', `M${x0} ${g.y0}${told.map(([x, y]) => `H${x}V${y}`).join('')}H${g.left}V${g.y0}z`, into);
    let cuts = '';
    for (let k = 1, high = Math.min(...told.map((q) => q[1])); g.y0 - k * g.pitch > high - 1; k++) cuts += `M${x0} ${f1(g.y0 - k * g.pitch)}H${g.left}`;
    if (cuts) to.path('cuts', cuts, into).setAttribute('stroke-width', g.gap);
  }

  /* the days, the limit and the floor */
  function axis(d, u, to) {
    const grid = to.put('g', { class: 'grid' }), names = g.y0 + g.pad + 19 * u;
    for (const [t, at] of dates(d, g, W, u)) {
      const X = Math.round(at) + 0.5;
      to.put('line', { x1: X, x2: X, y1: t < d.now ? g.top : g.y0 + 4 * u, y2: g.y0 }, grid);
      if (X > 14 * u) to.text('tick', X, names, monthDay(t));
    }
    for (const y of [g.top, g.y0]) to.put('line', { class: 'edge', x1: 0, x2: W, y1: Math.round(y) + 0.5, y2: Math.round(y) + 0.5 }, grid);
    to.text('tick is-day', (g.left + g.right) / 2, names, '现在');
  }

  /* the column: what is written, bright what the last days brought, and the free cells with the day on which their turn comes */
  function column(d, u, to) {
    const one = d.row / d.cells, all = Math.round(d.quota / one), used = Math.min(all, Math.round(d.level / one)), old = used - Math.min(used, Math.round(climbed(d) / one)), r = f1(corner(Math.min(g.cell, g.pitch - g.gap)));
    const dated = d.names.calendar && g.pitch >= 13 * u ? calendar(d.now, one / d.rate * DAY, all - used, (t) => Math.floor((d.level + d.rate * (t - d.now) / DAY) / one + 1e-6) - used) : [], shape = { old: '', fresh: '', free: '', odd: '' };
    to.put('rect', { class: 'well', x: g.left + 0.5, y: g.y0 - g.rows * g.pitch - g.pad + 0.5, width: g.wide - 1, height: g.rows * g.pitch + 2 * g.pad - 1, rx: 2 * u });
    for (let i = 0, n = 0; i < all; i++) {
      const [x, y, w, h] = g.box(i);
      if (i < used) { shape[i < old ? 'old' : 'fresh'] += plate(x, y, w, h, r); continue; }
      while (n < dated.length && dated[n].i <= i - used) n++;
      shape[n % 2 ? 'odd' : 'free'] += plate(x + 0.5, y + 0.5, w - 1, h - 1, r);
    }
    to.path('cells', shape.old);
    to.path('cells is-new', shape.fresh);
    to.path('slots', shape.free);
    to.path('slots is-odd', shape.odd);
    const words = to.put('g', { class: 'dated' });
    for (const c of dated) {
      const [x, y, w, h] = g.box(used + c.i), name = c.text.find((s) => wide(s, 11 * u) + 2.5 * u <= w);
      if (name) to.text('', x + w / 2, y + h / 2 + 4 * u, name, 'middle', words);
    }
  }

  /* the line of the last days, and how it goes on */
  function pace(d, to, into) {
    if (d.rate === null) return;
    const from = Math.max(d.since, d.now - d.days * DAY), end = Math.min(g.when(W), d.rate ? d.now + (d.rate > 0 ? d.quota - d.level : -d.level) / d.rate * DAY : Infinity);
    to.path('trend', `M${f1(g.x(from))} ${f1(along(d, from))}L${g.left} ${f1(g.y(d.level))}`, into);
    if (end > d.now) to.path('ahead', `M${g.right} ${f1(g.y(d.level))}L${f1(g.x(end))} ${f1(along(d, end))}`, into);
  }
  /** Where the line stands at a moment. */
  const along = (d, t) => g.y(clamp(d.level + d.rate * (t - d.now) / DAY, 0, d.quota));

  /* what is written at its place: the limit, the calendar, the day it is full, what the last days brought, the sudden changes */
  function names(d, u, to) {
    const line = g.top - g.pad - 8 * u, n = d.names, middle = (g.left + g.right) / 2, room = middle - wide(n.calendar || '', 12 * u) / 2 - 14 * u, limit = n.limit.find((s) => wide(s, 12 * u) <= room);
    to.text('ref-name', 0, line, limit || n.limit[0], 'start');
    if (n.calendar && limit) to.text('ref-name', middle, line, n.calendar);
    if (d.due && n.due) due(d.due, n, line, u, to);
    past(d, u, to);
  }

  /* what it brings to free some of it: each amount as far below the level as it is large */
  function freeing(d, u, to) {
    const x = g.right + 14 * u, list = d.freeing.map((f) => ({ ...f, y: Math.round(g.y(d.level - f.by)) + 0.5 })).filter((f) => f.y < g.y0 - 4 * u);
    const into = to.put('g', { class: 'freeing' }), tab = Math.max(0, ...list.filter((f) => !f.note).map((f) => wide(f.words[0], 12 * u))) + 9 * u;
    for (const f of list) {
      const note = f.note && f.note.find((s) => x + wide(s, 12 * u) <= W);
      to.put('line', { class: 'edge', x1: g.right, x2: W, y1: f.y, y2: f.y }, into);
      to.text(f.note ? 'cap is-first' : 'ref-name', x, f.y - 7 * u, f.note ? f.words.join('，') : f.words[0], 'start', into);
      if (note) to.text('ref-name', x, f.y + 17 * u, note, 'start', into);
      if (!f.note && x + tab + wide(f.words[1], 12 * u) <= W) to.text('cap', x + tab, f.y - 7 * u, f.words[1], 'start', into);
    }
  }

  /* the day it is full, and between which days that can be */
  function due({ t, from, to: until }, n, line, u, to) {
    const X = g.x(t), size = wide(n.due, 12 * u);
    if (X > W) { to.text('cap', W, g.y(p.data.level + p.data.rate * (g.when(W) - p.data.now) / DAY) - 10 * u, n.due, 'end'); return; }
    const a = Math.max(g.right + 2, g.x(from)), b = Math.min(W, g.x(until)), Y = Math.round(g.top) + 0.5, low = g.right + 2 * u, middle = clamp(X - size / 2, low, W - size);
    // The last day may lie beyond the picture: then the line runs out of it without an end.
    if (b - a > 6 * u) to.path('spread', `M${f1(a)} ${Y - 4 * u}v${8 * u}M${f1(a)} ${Y}H${f1(b)}` + (g.x(until) <= W ? `M${f1(b)} ${Y - 4 * u}v${8 * u}` : ''));
    to.put('circle', { class: 'end', cx: f1(X), cy: Y, r: 3.5 * u });
    // The days between which it can be stand after it, or before it, or both move until they have room and the first is still at its mark.
    const w = n.range ? wide(n.range, 12 * u) : 0, moved = W - w - 10 * u - size;
    const [start, beside] = (w && [[middle, middle + size + 10 * u], [middle, middle - 10 * u - w], [moved, W - w]].find(([p, q]) => Math.min(p, q) >= low && q + w <= W + 1 && Math.abs(p + size / 2 - X) <= size / 2 + 2 * u)) || [middle];
    to.text('cap', start, line, n.due, 'start');
    if (beside) to.text('ref-name', beside, line, n.range, 'start');
  }

  /* what the last days brought, where the past begins, and what went up or down at once, each at the first place where it touches
   * nothing, the line least of all */
  function past(d, u, to) {
    const from = d.now - d.days * DAY, held = [], n = d.names, up = climbed(d), surface = (t) => g.y(d.course[Math.max(0, lastAt(d.course, t, (q) => q[0]))][1]);
    const crossed = ([x0, y0, x1, y1]) => { if (d.rate === null || g.when(x1) < d.since) return false; const a = along(d, Math.max(d.since, g.when(x0))), b = along(d, g.when(x1)); return Math.min(a, b) < y1 + 2 * u && Math.max(a, b) > y0 - 2 * u; };
    const free = (o) => o[0] >= 0 && o[2] <= g.left - 4 * u && o[1] > g.top + 2 * u && !crossed(o) && !held.some((q) => q[0] < o[2] && q[2] > o[0] && q[1] < o[3] && q[3] > o[1]);
    const put = (cls, words, spots, key = 0) => {
      const w = wide(words, 12 * u) + key, spot = spots.map(([x, y]) => [x, y - 11 * u, x + w, y + 3 * u]).find(free);
      if (!spot) return;
      held.push(spot);
      if (key) to.path('cells is-new', plate(spot[0], spot[3] - 12 * u, 9 * u, 9 * u, 2 * u));
      to.text(cls, spot[0] + key, spot[3] - 3 * u, words, 'start');
    };
    // The words about the last days stand above their line, as near to its upper end as they have room.
    if (n.fresh && up > 0) {
      const key = Math.round(up / d.row * d.cells) > 0 ? 15 * u : 0, w = wide(n.fresh, 12 * u) + key, begin = Math.max(d.since, from);
      put('ref-name is-ink', n.fresh, [1, 0.8, 0.6, 0.4].map((k) => { const t = begin + (d.now - begin) * k; return [g.x(t) - 9 * u - w, along(d, t) - 5 * u]; }), key);
    }
    if (!d.course) return;
    // Where the record begins the ground before it is empty: the words stand there, or above what is known.
    if (n.past) { const t0 = Math.max(from, d.course[0][0]), X = g.x(t0), Y = surface(t0), w = wide(n.past, 12 * u), last = g.left - 6 * u - w; put('ref-name', n.past, [[X - 9 * u - w, Y + 13 * u], [X, Y - 9 * u], [last, Y - 9 * u], [X, Y - 26 * u], [last, Y - 26 * u], [last, Y - 48 * u]]); }
    for (const j of [...d.jumps].sort((a, b) => Math.abs(b.by) - Math.abs(a.by)).slice(0, 6)) {
      const X = g.x(j.t), words = (j.by < 0 ? '−' : '+') + d.size(Math.abs(j.by)), w = wide(words, 12 * u), Y = Math.min(surface(j.t), surface(j.t - 1));
      if (X >= 0) put('cap', words, [[X - w / 2, Y - 8 * u], [X - w - 2 * u, Y - 8 * u], [X - w / 2, Y - 24 * u]]);
    }
  }

  /* ------------------------------------------------------------- pointing */

  /** What a tooltip is about: a moment and its level; a row that is written, since when, how much it and all above it hold, and until
   *  when the store would last without them; or a free cell and when its turn comes. */
  function told(d, a) {
    if (a.row === undefined) {
      const i = d.course ? lastAt(d.course, a.t, (q) => q[0]) : -1;
      return { t: a.t, level: a.t <= d.now ? i < 0 ? null : d.course[i][1] : d.rate === null ? null : clamp(d.level + d.rate * (a.t - d.now) / DAY, 0, d.quota) };
    }
    const from = a.row * d.row, to = Math.min(d.quota, from + d.row), one = d.row / d.cells, b = from + a.cell * one;
    if (b < d.level - one / 2) return { from, to: Math.min(to, d.level), at: d.course ? writtenAt(d.course, Math.min(to, d.level) - d.row * 0.51) : null, freed: d.level - from, until: d.rate > 0 ? d.now + (d.quota - from) / d.rate * DAY : null };
    return { from: b, to: b + one, free: true, at: d.rate > 0 ? d.now + (b + one - d.level) / d.rate * DAY : null };      // when it is full, as the calendar has it
  }

  /* the column emptied down to a row, and the line from there */
  function emptied(d, about, to) {
    const used = Math.round(d.level / d.row * d.cells), top = Math.ceil(used / d.cells), last = used - (top - 1) * d.cells, x = g.left + g.pad, low = f1(g.y(about.from));
    const rows = (a, b, n) => a < b ? `M${x - 1} ${f1(g.y0 - a * g.pitch)}h${f1(n * (g.cell + g.gap) - g.gap + 2)}V${f1(g.y0 - b * g.pitch)}H${x - 1}z` : '';
    to.path('emptied', rows(at.row, top - 1, d.cells) + rows(top - 1, top, last));
    const end = about.until ? Math.min(about.until, g.when(W)) : 0;
    to.path('ahead is-if', `M${x} ${low}H${g.right}${end ? `L${f1(g.x(end))} ${f1(g.y(about.from + d.rate * (end - d.now) / DAY))}` : ''}`);
  }

  function point(next, x, y) {
    const d = p.data, u = unit(), about = told(d, next), to = pen(mark);
    at = next;
    mark.textContent = '';
    if (at.row === undefined) {
      const X = f1(g.x(at.t));
      to.put('line', { class: 'hair', x1: X, x2: X, y1: g.top, y2: g.y0 });
      if (about.level !== null) to.put('circle', { class: 'end', cx: X, cy: f1(g.y(about.level)), r: 4 * u });
    } else if (about.free) {
      const [bx, by, w, h] = g.box(at.row * d.cells + at.cell);
      to.put('rect', { class: 'ring', x: bx - 1, y: by - 1, width: w + 2, height: h + 2, rx: 2 * u });
    } else emptied(d, about, to);
    host.classList.toggle('is-asked', at.row !== undefined && !about.free);
    if (x !== undefined) showTip(host, x, y, p.tip(about));
  }
  function leave() { at = null; mark.textContent = ''; host.classList.remove('is-asked'); hideTip(host); }

  const cellAt = (X, Y) => ({ row: clamp(Math.floor((g.y0 - Y) / g.pitch), 0, g.rows - 1), cell: clamp(Math.floor((X - g.left - g.pad) / (g.cell + g.gap)), 0, p.data.cells - 1) });
  const picks = (t) => p.onPick && t < p.data.now && t > p.data.now - (p.reach || Infinity);
  pointer(svg, {
    move(X, Y, e) {
      if (!g) return;
      const next = X >= g.left && X <= g.right ? cellAt(X, Y) : { t: g.when(X) };
      svg.style.cursor = picks(next.t) ? 'pointer' : '';
      point(next, e.clientX, e.clientY);
    },
    leave,
    click(X) { if (g && X < g.left && picks(g.when(X))) p.onPick(g.when(X)); },
  });
  svg.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && at) { e.stopPropagation(); leave(); return; }
    if (e.key === 'Enter' && at && picks(at.t)) { p.onPick(at.t); return; }
    const d = p.data, up = { ArrowUp: 1, ArrowDown: -1 }[e.key], on = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!g || (!up && !on)) return;
    e.preventDefault();
    const box = svg.getBoundingClientRect(), top = Math.ceil(d.level / d.row - 1e-6) - 1;
    const next = up ? { row: clamp(at && at.row !== undefined ? at.row + up : top, 0, g.rows - 1), cell: 0 } : { t: clamp((at && at.t ? at.t : d.now) + on * d.days / 14 * DAY, d.now - d.days * DAY, g.when(W)) };
    if (up) point(next, box.left + g.right, box.top + g.y0 - (next.row + 0.5) * g.pitch); else point(next, box.left + g.x(next.t), box.top + g.top);
  });
  svg.addEventListener('blur', leave);

  heightOf(host, p, 0, 480);             // before it is measured: a chart that fills its place must not give it a size of its own
  const size = onWidth(host, (w, h) => { W = w; room = h; draw(); });
  return {
    update(next) { const same = next.data === p.data && next.label === p.label; p = next; if (!same && W) draw(); },
    destroy() { size.destroy(); hideTip(host); },
  };
}
export const Level = island({ create: buildLevel });

/* ----------------------------------------------------- what every day added */

function buildAdded(host, first) {
  let p = first, W = 0, room = 0, g = null, at = -1, shown = false, asked = null;
  const svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' }), lit = svgEl('rect', { class: 'band' });
  host.appendChild(svg);

  /* As few cells side by side as leave the squares nearly as large as they can be: a high pile shows better how much it is. */
  function plan(H, u) {
    const list = p.data.days, count = (b) => Math.round((b || 0) / p.data.one), most = (k) => Math.max(0, ...list.map((d) => count(d[k]))), band = W / list.length, up = most('up'), down = most('down'), high = H - 37 * u;
    const sizes = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => under(Math.min(band * 0.74 / n, high / Math.max(1, Math.ceil(up / n) + Math.ceil(down / n)), 22 * u))), i = sizes.findIndex((s) => s >= 0.66 * Math.max(...sizes)), size = sizes[i], across = i + 1;
    return { band, size, across, count, gap: near(size >= 7 ? 1.5 : 0.75), base: near(H - 19 * u - Math.ceil(down / across) * size), rows: Math.max(1, Math.ceil(up / across)) };
  }

  function draw(grow = 1) {
    const { days: list, text } = p.data, u = unit(), H = heightOf(host, p, room, 130), to = pen(svg);
    sized(svg, W, H, p.label);
    g = plan(H, u);
    svg.appendChild(lit);
    lit.setAttribute('height', H - 18 * u);
    const r = f1(corner(g.size)), one = g.size - g.gap;
    let up = '', down = '';
    list.forEach((d, i) => {
      const n = Math.round(g.count(d.up) * grow), out = g.count(d.down), x = (k, all) => near(g.band * (i + 0.5) - Math.min(g.across, Math.max(1, all)) * g.size / 2 + g.gap / 2) + (k % g.across) * g.size;
      for (let k = 0; k < n; k++) up += plate(x(k, g.count(d.up)), g.base - (Math.floor(k / g.across) + 1) * g.size, one, one, r);
      for (let k = 0; k < out; k++) down += plate(x(k, out) + 0.5, g.base + g.gap + Math.floor(k / g.across) * g.size + 1.5, one - 1, one - 1, r);
      if (!g.count(d.up) && d.up > 0) up += `M${f1(x(0, 1))} ${f1(g.base - 3 * u)}h${f1(one)}v${2 * u}h${f1(-one)}z`;       // less than half a cell, but not nothing
    });
    to.path('cells', up);
    to.path('slots is-gone', down);
    to.put('line', { class: 'edge', x1: 0, x2: W, y1: Math.round(g.base) + 0.5, y2: Math.round(g.base) + 0.5 });
    axis(H, u, to);
    const most = list.reduce((m, d, i) => (d.up || 0) > (list[m].up || 0) ? i : m, 0);
    if (grow === 1 && list[most].up > 0) {
      const words = text(list[most].up), half = wide(words, 12 * u) / 2 + 2;
      to.text('cap', clamp(g.band * (most + 0.5), half, W - half), g.base - g.rows * g.size - 6 * u, words);
    }
    light(at);
  }

  /* the names of the days, as many as have room; the last one is today and always there */
  function axis(H, u, to) {
    const words = p.data.days.map(p.data.name), size = (w) => w ? wide(w, 11 * u) : 0, step = Math.max(1, Math.ceil((Math.max(...words.map(size)) + 9 * u) / g.band)), last = words.length - 1;
    for (let i = last; i >= 0; i -= step) if (words[i]) to.text(i === last ? 'tick is-day' : 'tick', clamp(g.band * (i + 0.5), size(words[i]) / 2, W - size(words[i]) / 2), H - 4 * u, words[i]);
  }

  const light = (i) => { at = i; lit.setAttribute('x', f1(g.band * i)); lit.setAttribute('width', i < 0 ? 0 : f1(g.band)); };
  const tell = (i, x, y) => { asked = [x, y]; if (i !== at) light(i); showTip(host, x, y, p.tip(p.data.days[i])); };
  const leave = () => { if (g) light(-1); hideTip(host); };
  pointer(svg, { move: (x, y, e) => { if (g) tell(clamp(Math.floor(x / g.band), 0, p.data.days.length - 1), e.clientX, e.clientY); }, leave });
  svg.addEventListener('keydown', (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key], last = p.data.days.length - 1;
    if (e.key === 'Escape' && at >= 0) { e.stopPropagation(); leave(); return; }
    if (!step || !g) return;
    e.preventDefault();
    const i = clamp(at < 0 ? last : at + step, 0, last), box = svg.getBoundingClientRect();
    tell(i, box.left + g.band * (i + 0.5), box.top + 10);
  });
  svg.addEventListener('blur', leave);

  heightOf(host, p, 0, 130);
  const size = onWidth(host, (w, h) => { W = w; room = h; if (shown) draw(); else { shown = true; animate(420, draw); } });
  return {
    update(next) { const same = next.data === p.data && next.label === p.label; p = next; if (!same && W) { at = Math.min(at, p.data.days.length - 1); draw(); if (at >= 0 && asked && hasTip(host)) tell(at, ...asked); } },
    destroy() { size.destroy(); hideTip(host); },
  };
}
export const Added = island({ create: buildAdded });
