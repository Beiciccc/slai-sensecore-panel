/* The members on one time axis, a row for each. Left of the present stands what they held, as a band that is as thick as the number
 * of cards; right of it are the cards of the moment one by one, and what waits as outlines.
 *
 * people({
 *   label, old: true while the data belongs to an earlier range,
 *   from, to; past: false when there is only the present,
 *   rows: [{key, name, mine, rest: everybody else together, not to be picked, running, queued, cards: [...], queue: [{slice}],     one entry per card
 *           ran: half of the cards are held so many seconds at least, course: levels(...), peak: {n, t} or null, most, hours, share: percent,
 *           moved: what stands in its column, lost: Map(wave → cards), said}], in their order
 *   whole: {name, running, ran, queued, hours, moved, course: levels(...), peak, parts: [{id, name, color, now}]} or null: all of them
 *   before: {text, note}: what `moved` is compared with, as the head of its column, or null,
 *   waves: [{key, t, t_end, n, letter}], onWave(wave),
 *   by: a column, onSort(by), current: key, onPick(key),
 *   tip: ({row, whole, t, wave, card, request}) => content of the tooltip; without a row it is about all of them
 * })
 *   returns the tree, as table() does. One card is equally thick in every row, and a row is as high as the most cards its member
 *   had: equal areas are equal card hours. Where there is room every card is a strand of the band, or ten of them are. The rows
 *   fill the height that the panel leaves; when even the least heights are too much, they scroll between the head and the foot,
 *   and my own row stays in sight.
 *
 * h(Alone, {label, row, from, to, tip: (t) => content})      the course of one member, on a scale of its own
 */

import { classes, h, island, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { brief, clamp, isNum, num, pctText, spanSec, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { longName } from '../parts/bits.js';
import { alpha, animate, canvas, cursor, hideTip, linear, mix, onCursor, setCursor, showTip, timeTicks, told, tone, valueTicks } from './core.js';
import { flagAt, flagsOf, inkFlags, numbersIn } from './flags.js';
import { outline, tile } from './tile.js';

// In pixels of a normal window. A row: its least height and the air in it. One card: the least and the most as a strand of the band and as
// a cell, with few members and with many, and the smallest cell. The lines above and under the rows. Below TIGHT the card
// hours are left out, below SLIM also how long the cards ran.
const LEAST = 20, AIR = 8, THIN = 0.27, HUGE = 56, LARGE = 26, SMALL = 5, HEAD = 28, GAP = 7, AXIS = 20, KEYS = 24, TIGHT = 780, SLIM = 740;

const st = local('people', { w: 0, h: 0 });
let live = null, geo = null, box = null, sizes = null, lit = null;

/* ---------------------------------------------------------------- the room */

const font = (size, weight) => `${weight} ${size * unit() * 10}px ${tone('--font')}`;
const ruler = document.createElement('canvas').getContext('2d');
const wide = (text, size, weight) => { ruler.font = font(size, weight); return ruler.measureText(text).width; };

/** The least height of every row; mine gets more, it is the one that is looked for. */
function least(rows, high) {
  const u = unit(), low = clamp(high / rows.length / 2.2, LEAST * u, 46 * u);
  return rows.map((r) => r.mine && rows.length > 1 ? Math.min(2.2 * low, 60 * u) : low);
}
/** What is left when every row has its height goes to all of them alike. */
const spread = (list, high) => list.map((v) => Math.floor(v + Math.max(0, high - sum(list)) / list.length));
const mostOf = (r) => Math.max(r.most || 0, r.running, 1);
/** How many cards a strand stands for: one, or ten where a line for each would be a hatching, or fifty where even ten are too thin. */
const strandOf = (per, most) => per >= (most > 12 ? 9 : 5) * unit() ? 1 : per >= 0.55 * unit() ? 10 : 50;
/**
 * Rows that scroll: those in sight get a little higher, so that the edge cuts through the text of the last one, or nobody would know that
 * there are more. My row is in sight in any case, over the others when its place is further down.
 */
function halved(rows, list, high) {
  const me = rows.findIndex((r) => r.mine), CUT = 0.55;
  let k = 0, left = me < 0 || sum(list.slice(0, me + 1)) <= high ? high : high - list[me];
  while (left >= list[k]) left -= list[k++];
  const past = left - CUT * list[k], n = past >= 0 ? k : k - 1, more = past >= 0 ? past : left + (1 - CUT) * list[n];
  return n < 1 ? list : list.map((v, i) => i < n ? v + Math.round((i + 1) * more / n) - Math.round(i * more / n) : v);
}
/**
 * How thick one card is: as thick as the rows have room for, and nobody takes more than half of it. Rows that have to scroll anyway
 * may be a little higher than the least, so that a few cards can be told from one.
 */
function thickness(rows, low, high, large) {
  const u = unit(), all = rows.map(mostOf), most = Math.max(...all), of = (per) => all.map((v, i) => Math.max(low[i], 2 * reach(v, 0, { per, strand: strandOf(per, most) }) + AIR * u));
  let lo = THIN * u, hi = clamp(high / (rows.length > 2 ? 2 : 1) / most, lo, large);
  const room = sum(of(lo)) > high ? 1.2 * sum(low) : high;
  if (sum(of(hi)) <= room) lo = hi;
  else for (let i = 0; i < 20; i++) { const mid = (lo + hi) / 2; if (sum(of(mid)) > room) hi = mid; else lo = mid; }
  return { per: lo, list: spread(of(lo), high) };
}

/**
 * How far a band of v cards reaches from the line in its middle, up (0) and down (1). Where every card is a strand the strands keep
 * their places: the first lies on the line, the second above it, the third below it, and so on.
 */
function reach(v, down, g) {
  if (!v) return 0;
  return g.strand > 1 ? Math.max(unit(), v * g.per / 2) : ((down ? Math.floor : Math.ceil)((v - 1) / 2) + 0.5) * g.per;
}

/** The cards of a row stand in columns of `lines` cells, the waiting ones behind the others; as few lines as the width allows. */
function block(r, pitch, room, from, most) {
  const gap = r.cards.length && r.queue.length ? 0.6 : 0;
  for (let lines = from; lines <= most; lines++) {
    const a = Math.ceil(r.cards.length / lines), w = (a + gap + Math.ceil(r.queue.length / lines)) * pitch;
    if (w <= room) return { lines, shift: a + gap, w, pitch };
  }
  return null;
}
/** Pitches from the largest down, in whole pixels of the screen: a field of cells on parts of them has light lines that flicker. */
function* pitches(large, small) { const px = Math.max(1, window.devicePixelRatio || 1); for (let n = Math.floor(large * px); n / px >= small; n--) yield n / px; }
/** The largest cells with which every row has room; if possible a block is as high as the band that runs into it. */
function cells(rows, list, per, room, large) {
  const u = unit(), at = (pitch, stretch, width) => rows.map((r, i) => {
    const most = Math.floor((list[i] - 4 * u) / pitch), want = clamp(Math.round(r.cards.length * per / pitch), 1, most);
    return most < 1 ? null : block(r, pitch, width, want, stretch || want < 3 ? most : want);
  });
  for (const stretch of [false, true]) for (const p of pitches(large, (stretch ? SMALL : 8) * u)) { const all = at(p, stretch, room); if (all.every(Boolean)) return all; }
  return at(SMALL * u, true, Infinity);
}
/** Without a past the cards have the whole width: the largest cells with which the rows fit; rows that have to scroll anyway may take some more. */
function abacus(rows, low, high, room) {
  const u = unit(), most = sum(low) > high ? sum(low) + 200 * u : high;
  let out = null;
  for (const p of pitches(HUGE * u, SMALL * u)) {
    const blocks = rows.map((r) => block(r, p, room, 1, 400)), list = blocks.map((b, i) => Math.max(low[i], b.lines * b.pitch + AIR * u));
    out = { per: 0, list: spread(list, high), blocks };
    if (sum(list) <= most) break;
  }
  return out;
}

/** Which columns there are and how wide each is; what they leave is the room for the course and the cards. */
function columns(o, everyone) {
  const u = unit(), r = 10 * u, digits = (key) => String(Math.max(...everyone.map((x) => x[key]))).length, known = (key) => o.rows.some((x) => isNum(x[key])), broad = st.w >= TIGHT * u;
  const shown = { share: known('share'), hours: known('hours') && (broad || o.by === 'hours'), moved: broad && !!o.before, running: true, ran: known('ran') && (st.w >= SLIM * u || o.by === 'ran'), queued: everyone.some((x) => x.queued) };
  const name = clamp(Math.ceil(Math.max(...everyone.map((x) => wide(x.name, 1.3, 640)))), 6 * r, (broad ? 15 : 11) * r);
  const left = [name, shown.share ? 4.8 * r : 0, shown.hours ? 5 * r : 0, shown.moved ? Math.max(5.2 * r, wide(o.before.text, 1.2, 400)) + r : 0, 1.4 * r];
  const right = [Math.max(4.4, 0.6 + digits('running') * 1.5) * r, shown.ran ? 5.8 * r : 0, shown.queued ? 5.6 * r : 0.9 * r];
  return { shown, left, right, side: sum(left), room: st.w - sum(left) - sum(right) };
}
/** Behind the present of all of them stands who is who: a piece of the layer, the name and the figure. */
const whoOf = (whole) => Math.min(170 * unit(), Math.max(...whole.parts.map((q) => 34 * unit() + wide(q.name, 1.2, 400) + wide(num(q.now), 1.2, 640))));

/** Everything that depends on the size of the sheet: the columns, the heights of the rows, the places of the cells, the axis. */
function layout(o) {
  const u = unit(), rows = o.rows, { shown, left, right, side, room } = columns(o, [...rows, o.whole].filter(Boolean));
  const last = o.whole ? Math.round(clamp(st.h * (rows.length > 4 ? 0.15 : 0.2), 76 * u, 150 * u)) : 0, top = HEAD * u, foot = (last ? GAP * u + last : 0) + (o.past ? AXIS * u : 0) + KEYS * u;
  const high = Math.max(80 * u, st.h - top - foot), low = least(rows, high), large = clamp(high / rows.length / 5, LARGE * u, HUGE * u);
  let plot = 0, sized;
  if (o.past) {
    sized = thickness(rows, low, high, large);
    // Strands that are thick enough run straight into the cells, one into each.
    const joined = sized.per >= 12 * u;
    sized.blocks = cells(rows, sized.list, sized.per, clamp(room * (rows.length > 4 ? 0.2 : 0.3), 100 * u, 200 * u), joined ? sized.per : large);
    if (joined) sized.per = Math.min(sized.per, sized.blocks[0].pitch);
    plot = Math.max(0, Math.floor(room - Math.max(o.whole ? whoOf(o.whole) : 40 * u, ...sized.blocks.map((b) => b.w)) - 14 * u));
  } else sized = abacus(rows, low, high, room - 14 * u);
  sized.strand = strandOf(sized.per, Math.max(...rows.map(mostOf)));
  const long = sum(sized.list) > high + 1;
  if (long) sized.list = halved(rows, sized.list, high);
  const x = linear(o.from, o.to, 0, plot), letters = new Set(o.waves.map((w) => w.letter)).size > 1;
  return Object.assign(sized, { from: o.from, to: o.to, waves: o.waves, flags: plot ? flagsOf(o.waves, { x, from: 0, to: Math.floor(room) - 6 * u, most: numbersIn((o.to - o.from) / 3600), letters, mine: true }) : [], whole: o.whole, shown, top, foot, last, side, plot,
    start: plot + 10 * u, end: Math.floor(room) - 6 * u, lean: Math.round(5 * u), x, ticks: timeTicks(o.from, o.to, plot, 60 * u), most: rows.reduce((a, b) => (b.most || 0) > (a.most || 0) ? b : a), long, cols: [...left, plot, Math.floor(room - plot), ...right].map((c) => c.toFixed(1) + 'px').join(' ') });
}

/* ------------------------------------------------------------------ drawing */

const crisp = (v) => Math.round(v) + 0.5;
const upright = (ctx, x, y0, y1) => { ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y1); ctx.stroke(); };
const level = (ctx, y, x0, x1) => { ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x1, y); ctx.stroke(); };
const inkOf = (r) => r.mine ? '--ink' : '--px';
const tint = (color, k) => mix(tone('--well'), tone(color), k);
const pointed = (g) => cursor.t !== null && cursor.t >= g.from && cursor.t <= g.to;

function hours(ctx, high, g) {
  ctx.lineWidth = 1;
  for (const k of g.ticks) { ctx.strokeStyle = tone(k.day ? '--line-2' : '--line'); upright(ctx, crisp(g.x(k.t)), 0, high); }
}
/** The words of a time axis, on the line y; the last one is the present. */
function clocks(ctx, y, g) {
  const u = unit();
  ctx.textAlign = 'center';
  for (const k of g.ticks) {
    ctx.font = font(1.1, k.day ? 640 : 500);
    const half = ctx.measureText(k.text).width / 2, X = g.x(k.t);
    if (X < half || X + half > g.plot - 34 * u) continue;
    ctx.fillStyle = tone(k.day ? '--ink-2' : '--ink-3');
    ctx.fillText(k.text, X, y);
  }
  ctx.textAlign = 'right';
  ctx.font = font(1.2, 500);
  ctx.fillStyle = tone('--ink-2');
  ctx.fillText('现在', g.plot, y);
}
/** The waves with a number, and the one that is pointed at, run through all rows in front of the bands: a line where one begins, and a
 *  breath of red for as long as it lasts. */
function flood(ctx, high, g) {
  for (const { w: v, text } of g.flags) {
    if (!text && lit !== v) continue;
    const x = g.x(v.t), w = g.x(v.t_end) - x, k = lit === v ? 2.2 : lit ? 0.5 : 1;
    ctx.fillStyle = alpha(tone('--crit'), 0.27 * k);
    ctx.fillRect(x, 0, 1.25, high);
    if (w < 2.5) continue;
    ctx.fillStyle = alpha(tone('--crit'), 0.1 * k);
    ctx.fillRect(x + 1.25, 0, w - 1.25, high);
  }
}

/** Text on a drawing; `behind` keeps it apart from what it stands on. */
function written(ctx, text, x, y, color, behind) {
  if (behind) { ctx.lineJoin = 'round'; ctx.lineWidth = 6 * unit(); ctx.strokeStyle = behind; ctx.strokeText(text, x, y); }
  ctx.fillStyle = tone(color);
  ctx.fillText(text, x, y);
}
/** Text beside an upright line, on the side where it has room, or none. */
function beside(ctx, text, X, y, g, color, behind) {
  const u = unit(), w = ctx.measureText(text).width + 9 * u, left = X + w > g.plot;
  if (left && w > X) return;
  ctx.textAlign = left ? 'right' : 'left';
  written(ctx, text, X + (left ? -7 : 7) * u, y, color, behind);
}
/**
 * The place for a text of width w beside an upright line, between two of the `lines` that lie above each other: the uppermost with enough
 * room, else the one with the most.
 */
function nook(lines, X, w, g) {
  const u = unit(), all = [...lines, lines[0].map(() => 0)], spots = [];
  for (const x of [X + 7 * u, X - 7 * u - w]) for (let k = all.length - 2; k >= 0 && x >= 4 * u && x + w <= g.plot - 4 * u; k--) {
    const part = (line) => line.slice(Math.floor(x), Math.ceil(x + w)), low = Math.min(...part(all[k])), top = Math.max(...part(all[k + 1]));
    spots.push({ x, k, y: (low + top) / 2, room: low - top });
  }
  return spots.find((s) => s.room >= 18 * u) || spots.sort((a, b) => b.room - a.room)[0];
}
/** The moment that is pointed at, with the number of cards at it. */
function moment(ctx, high, y, n, g, color, behind) {
  if (!pointed(g)) return;
  ctx.strokeStyle = tone('--ink-2');
  ctx.lineWidth = 1;
  upright(ctx, crisp(g.x(cursor.t)), 0, high);
  ctx.font = font(1.2, 640);
  if (n) beside(ctx, num(n), g.x(cursor.t), y + 4.2 * unit(), g, color, behind);
}
/** A dimension line where there were the most; returns its place. */
function dimension(ctx, peak, y0, y1, g) {
  const u = unit(), X = crisp(clamp(g.x(peak.t), 5 * u, g.plot - 5 * u));
  ctx.strokeStyle = tone('--ink-2');
  ctx.lineWidth = 1;
  upright(ctx, X, y0, y1);
  for (const y of [y0, y1]) level(ctx, y, X - 3.5 * u, X + 3.5 * u);
  ctx.font = font(1.2, 640);
  return X;
}

/** How many cards lie between two lines of this band; in a thin one, or one that never had so many, the lines would only be specks. */
const ruled = (r, g) => r.peak && (g.strand === 1 || (r.peak.n > g.strand && r.peak.n * g.per >= 24 * unit())) ? g.strand : Infinity;
/** How a band is filled: a thin one is solid, so that a single card can be seen, a thick one is calm between its bright edges. */
const depth = (r, g) => 0.3 + 0.7 * clamp((16 - r.peak.n * g.per / unit()) / 10, 0, 1);
/** The band of one member, parted into strands that run on for as long as the cards are there. */
function band(ctx, r, high, g) {
  const u = unit(), n = r.course.over(g.from, g.to, g.plot), mid = high / 2, gap = ruled(r, g) * g.per, area = new Path2D(), edges = [new Path2D(), new Path2D()], strands = new Path2D();
  let before = 0;
  for (let i = 0, k = 0; i < n.length; i = k) {
    const v = n[i];
    while (k < n.length && n[k] === v) k++;
    const y = [mid - reach(v, 0, g), mid + reach(v, 1, g)];
    if (v) area.rect(i, y[0], k - i, y[1] - y[0]);
    edges.forEach((path, s) => {
      if (!before && v) path.moveTo(i, i ? mid : y[s]);
      if (before || v) path.lineTo(i, y[s]);
      if (v) path.lineTo(k, y[s]);
    });
    for (let d = gap / 2; d < mid - y[0] - 2 * u; d += gap) for (const line of d < y[1] - mid - 2 * u ? [mid - d, mid + d] : [mid - d]) { strands.moveTo(i, line); strands.lineTo(k, line); }
    before = v;
  }
  ctx.fillStyle = tint(inkOf(r), depth(r, g));
  ctx.fill(area);
  ctx.lineWidth = 1;
  ctx.strokeStyle = alpha(tone('--well'), g.strand > 1 ? 0.6 : 1);
  ctx.stroke(strands);
  ctx.lineWidth = r.mine ? 1.5 : 1;
  ctx.strokeStyle = tone(inkOf(r));
  for (const path of edges) ctx.stroke(path);
}
/** What the waves took from this member: [{wave, had, left: cards before and after, x, w: where and how wide its red mark is}]. Over several days
 *  the marks are hairlines, or a band would be more red than silver. */
const lossesOf = (r, g) => [...(r.lost || [])].map(([v, n]) => { const u = unit(), had = Math.max(n, r.course.total(v.t)), w = clamp(g.x(v.t_end) - g.x(v.t), 1.25 * u, 2.5 * u); return { wave: v, had, left: had - n, x: g.x((v.t + v.t_end) / 2) - w / 2, w }; });
/** Red where the band gets thinner, as much as was lost. */
function losses(ctx, r, high, g) {
  const u = unit(), mid = high / 2;
  for (const { wave, had, left, x, w } of lossesOf(r, g)) {
    ctx.fillStyle = alpha(tone('--crit'), !lit || lit === wave ? 1 : 0.35);
    for (const down of [0, 1]) {
      const from = reach(had, down, g), lost = from - reach(left, down, g), len = lost && Math.max(2.5 * u, lost);
      ctx.fillRect(x, down ? mid + from - len : mid - from, w, len);
    }
  }
}
/** The most cards anybody had, written into the thickest band beside its dimension line; on the side where no wave runs through it, if there is one. */
function size(ctx, r, mid, g, ground) {
  const u = unit(), X = dimension(ctx, r.peak, mid - reach(r.peak.n, 0, g), mid + reach(r.peak.n, 1, g), g), text = num(r.peak.n) + ' 张', w = 7 * u + ctx.measureText(text).width;
  const free = [1, -1].filter((s) => { const [a, b] = [X, X + s * w].sort((p, q) => p - q); return a >= 4 * u && b <= g.plot - 4 * u; }), clean = (s) => !g.flags.some((f) => f.text && g.x(f.w.t) < Math.max(X, X + s * w) + 3 * u && g.x(f.w.t_end) > Math.min(X, X + s * w) - 3 * u);
  const s = free.find(clean) || free[0];
  if (!s) return;
  ctx.textAlign = s > 0 ? 'left' : 'right';
  written(ctx, text, X + s * 7 * u, mid + 4.2 * u, '--ink', ground);
}

/** Where a card stands, or a request behind the cards: on the line on which the band ends, so that its strands run into the cards. */
function place(r, b, high, g, i, later) {
  const n = later ? r.queue.length : r.cards.length, lines = Math.min(b.lines, n), k = Math.floor(i / lines), axis = high / 2 - (reach(r.running, 0, g) - reach(r.running, 1, g)) / 2;
  return [Math.round(g.start) + (k + (later ? b.shift : 0)) * b.pitch, Math.round(axis - lines / 2 * b.pitch) + (i % lines) * b.pitch];
}
function present(ctx, high, { row: r, g, block: b }, dpr) {
  const gap = Math.max(1, Math.round(b.pitch * 0.16 * dpr) / dpr), side = b.pitch - gap;
  r.cards.forEach((c, i) => { const [x, y] = place(r, b, high, g, i); tile(ctx, x, y, side, side, tone(inkOf(r))); });
  // A slice of a card is clearly less than one.
  r.queue.forEach((c, i) => {
    const [x, y] = place(r, b, high, g, i, true), size = c.slice ? Math.round(side * 0.55 * dpr) / dpr : side;
    outline(ctx, x, y + side - size, size, size, tone(r.mine ? '--ink-2' : '--ink-4'), 1.1);
  });
}

/** A line of the sheet: what was, up to the present, and what is, behind it. Drawn again when another moment is pointed at. */
const painted = (was, is) => island({
  tag: 'span',
  create(host, first) {
    let p = first;
    const cv = canvas(host, (ctx, w, high, dpr) => {
      const g = p.g;
      if (g.plot) {
        ctx.save();
        ctx.beginPath(); ctx.rect(0, 0, g.plot, high); ctx.clip();
        hours(ctx, high, g);
        was(ctx, high, p);
        ctx.restore();
        ctx.strokeStyle = tone('--ink-3');
        ctx.lineWidth = 1;
        upright(ctx, crisp(g.plot), 0, high);
      }
      if (is) is(ctx, high, p, dpr);
    }), off = onCursor(() => cv.repaint());
    return { update(next) { const same = next.g === p.g; p = next; if (!same) cv.repaint(); }, destroy() { off(); cv.destroy(); } };
  },
});

const Course = painted((ctx, high, { row: r, g }) => {
  const u = unit(), mid = high / 2, half = r.peak ? r.peak.n * g.per / 2 : 0, ground = half > 9 * u ? tint(inkOf(r), depth(r, g)) : tone('--well');
  ctx.strokeStyle = tone('--line-2');
  level(ctx, crisp(mid), 0, g.plot);
  if (r.peak) band(ctx, r, high, g);
  flood(ctx, high, g);
  losses(ctx, r, high, g);
  if (r === g.most && half > 9 * u && !pointed(g)) size(ctx, r, mid, g, ground);
  moment(ctx, high, mid, r.course.total(cursor.t), g, r.mine ? '--ink' : '--ink-2', ground);
}, present);

/** A line of the sheet without a ground: the flags of the waves above the rows, the hours under them. */
const plain = (draw) => island({
  tag: 'span',
  create(host, first) {
    let p = first;
    const cv = canvas(host, (ctx, w, high) => { if (p.g.plot) draw(ctx, high, p.g); }), off = onCursor(() => { if (draw === flags) cv.repaint(); });
    return { update(next) { if (next.g !== p.g) { p = next; cv.repaint(); } }, destroy() { off(); cv.destroy(); } };
  },
});
// Their canvas begins half a flag before the course, so that one at the very edge is whole.
const flags = (ctx, high, g) => { ctx.translate(g.lean, 0); inkFlags(ctx, g.flags, { top: high - 8 * unit(), foot: () => high, on: lit }); };
const Flags = plain(flags), Clocks = plain((ctx, high, g) => clocks(ctx, high - 5 * unit(), g));

/** The ground between two lines of one value per pixel, and the upper one as an edge where there is something. */
function layer(top, under) {
  const area = new Path2D(), edge = new Path2D();
  let on = false;
  top.forEach((y, i) => {
    area.lineTo(i, y); area.lineTo(i + 1, y);
    if (y < under[i]) { if (on) edge.lineTo(i, y); else edge.moveTo(i, y); edge.lineTo(i + 1, y); }
    on = y < under[i];
  });
  for (let i = under.length - 1; i >= 0; i--) { area.lineTo(i + 1, under[i]); area.lineTo(i, under[i]); }
  return { area, edge };
}
/** The ground of a layer. Mine is the darkest, its bright edge marks it. */
const wash = (q, k) => tint(q.color, k ? 0.42 : 0.34);
/** Everybody together: mine at the bottom, the others above it. */
const Whole = painted((ctx, high, { g }) => {
  const a = g.whole, u = unit(), base = high - 5 * u, y = linear(0, Math.max(1, a.peak.n), base, 9 * u), step = (g.to - g.from) / g.plot, at = Array.from({ length: g.plot }, (_, i) => a.course.at(g.from + (i + 0.5) * step));
  const lines = [at.map(() => base)];
  a.parts.forEach((q, k) => {
    const under = lines[k], top = at.map((row, i) => under[i] - (base - y(row[k]))), { area, edge } = layer(top, under);
    ctx.fillStyle = wash(q, k);
    ctx.fill(area);
    ctx.strokeStyle = tone(q.color);
    ctx.lineWidth = k ? 1 : 1.5;
    ctx.stroke(edge);
    lines.push(top);
  });
  flood(ctx, high, g);
  ctx.strokeStyle = tone('--line-2');
  ctx.lineWidth = 1;
  level(ctx, crisp(base), 0, g.plot);
  if (a.peak.n && !pointed(g)) {
    const X = dimension(ctx, a.peak, y(a.peak.n), base, g), text = num(a.peak.n) + ' 张', at = nook(lines, X, ctx.measureText(text).width, g);
    ctx.textAlign = 'left';
    if (at) written(ctx, text, at.x, at.y + 4.2 * u, '--ink', a.parts[at.k] ? wash(a.parts[at.k], at.k) : tone('--well'));
  }
  moment(ctx, high, y(a.course.total(cursor.t)) + 9 * u, a.course.total(cursor.t), g, '--ink', tone('--well'));
});

/* ------------------------------------------------------------------ the tree */

function measure(el) {
  if (sizes) sizes.disconnect();
  box = el;
  sizes = new ResizeObserver((list) => { const r = list[list.length - 1].contentRect; if (r.width) st.set({ w: Math.floor(r.width), h: Math.floor(r.height) }); });
  sizes.observe(el);
}

export function people(o) {
  live = o;
  return memo('people', [o.rows, o.by, o.current, o.waves, o.whole, o.before, o.old, st.w, st.h, unit(), window.devicePixelRatio], () => h('div', { class: classes('people', o.old && 'is-old'), role: 'group', 'aria-label': o.label, ref: measure, 'data-scroll': true,
    onpointermove: move, onpointerleave: leave, onkeydown: key }, st.w ? sheet(o) : null));
}

const line = (high) => ({ height: high + 'px' });
/** The figures of a member, or of all of them: left of the course what was, right of it what is. */
const past = (r, g) => [
  h('span', { class: 'end is-share' }, g.shown.share && isNum(r.share) ? pctText(r.share) : null),
  h('span', { class: 'end' }, g.shown.hours && isNum(r.hours) ? r.hours < 10 ? brief(r.hours) : num(r.hours) : null),
  h('span', { class: 'end' }, g.shown.moved ? r.moved : null)];
const now = (r, g) => [h('span', { class: classes('end is-running num', !r.running && 'is-none') }, num(r.running)), h('span', { class: 'end is-ran' }, g.shown.ran && isNum(r.ran) ? spanSec(r.ran) : null), h('span', { class: 'end is-queued' }, r.queued ? num(r.queued) : null)];

function sheet(o) {
  const u = unit(), was = geo && geo.order, g = geo = layout(o);
  g.order = o.rows.map((r) => r.key).join('\n');
  if (was && was !== g.order) after(travel(places()));
  const head = (key, text, note) => h('span', { key, class: 'end is-' + key }, g.shown[key] ? h('button', Object.assign({ type: 'button', class: classes('sort', o.by === key && 'is-on'), 'aria-pressed': String(o.by === key), onclick: () => { if (live.by !== key) live.onSort(key); } }, note ? told(() => ({ title: text, note })) : null), text) : null);
  return h('div', { class: classes('people-sheet', g.long && 'is-long'), style: { '--cols': g.cols, '--side': g.side + 'px', '--lean': -g.lean + 'px', '--top': g.top + 'px', '--foot': g.foot + 'px' } },
    h('i', { key: 'basin', class: 'people-basin', style: { top: g.top + 'px', height: sum(g.list) + 'px' } }),
    h('div', { key: 'top', class: 'people-line people-top', style: line(g.top) }, h('span', null, '成员'), head('share', '占比'), head('hours', '卡时'), g.shown.moved ? h('span', Object.assign({ class: 'end' }, told(() => ({ title: live.before.text, note: live.before.note }))), o.before.text) : h('span'),
      g.flags.length ? h('button', { key: 'flags', type: 'button', class: 'course people-flags', 'aria-label': `${num(o.waves.length)} 次回收潮，左右键一次一次看，回车打开名单`, onpointermove: overFlags, onpointerleave: leave, onblur: leave, onkeydown: alongFlags, onclick: openFlag }, h(Flags, { g })) : null,
      head('running', '在用'), head('ran', '跑了', '一半的卡跑了这么久以上'), head('queued', '在排队')),
    o.rows.map((r, i) => h(r.rest ? 'div' : 'button', Object.assign({ key: r.key, 'data-row': r.key, class: classes('people-line member', r.mine && 'is-mine'), style: line(g.list[i]) },
      r.rest ? null : { type: 'button', 'aria-pressed': String(r.key === o.current), 'aria-label': r.said, tabindex: r.key === o.current ? 0 : -1, onclick: () => live.onPick(r.key), onblur: leave }),
    h('span', { class: 'member-name' }, longName(r.name)), past(r, g), h(Course, { class: 'course', row: r, g, block: g.blocks[i] }), now(r, g))),
    h('div', { key: 'foot', class: 'people-foot' },
      o.whole ? h('div', { key: 'whole', 'data-whole': true, class: 'people-line people-whole', style: line(g.last) }, h('span', { class: 'member-name' }, o.whole.name), past(o.whole, g), h(Whole, { class: 'course', g }), who(o.whole, g), now(o.whole, g)) : null,
      g.plot ? h('div', { key: 'axis', class: 'people-line', style: line(AXIS * u) }, h(Clocks, { class: 'course', g })) : null,
      captions(o, g, u)));
}

/** The layers of all of them by their names, in the order they lie in. */
const who = (whole, g) => h('ul', { class: 'people-who', style: { left: g.side + g.start + 'px', width: g.end - g.start + 'px' } },
  whole.parts.slice().reverse().map((q) => h('li', { key: q.id }, h('i', { class: 'key is-stack', style: { '--c': `var(${q.color})` } }), h('span', null, longName(q.name)), h('b', null, num(q.now)))));

/** What one sees, under the axis: a piece of every kind of mark with its words. */
function captions(o, g, u) {
  const strand = o.rows.some((r) => ruled(r, g) < Infinity) ? g.strand : 0, said = ([key, color, text]) => h('li', null, h('i', { class: key, style: { '--c': `var(${color})` } }), text);
  const was = [['band-key', '--px', `越粗用得越多${strand ? `，一格 ${strand} 张` : ''}`], g.flags.length ? ['key is-mark', '--crit', '回收潮，收回所有人的张数' + (g.flags.some((f) => f.sub) ? '，我的在后面' : '')] : null].filter(Boolean);
  return h('div', { key: 'captions', class: 'people-line people-captions', style: line(KEYS * u) },
    // Under a short axis they begin at the left edge of the sheet, or there would be room for one of them only.
    g.plot ? h('ul', { class: sum(was, (k) => wide(k[2], 1.2, 400) + 43 * u) > g.plot ? 'is-early' : null }, was.map(said)) : null,
    h('ul', { class: 'is-now' }, said(['key', '--px', '现在在跑的卡' + (o.rows.some((r) => r.queue.length) ? '，空心的在排队' : '')])));
}

const rowEls = () => [...box.querySelectorAll('[data-row]')];
const places = () => new Map(rowEls().map((el) => [el.dataset.row, el.offsetTop]));
/** Rows go to their new places when the order changes. */
const travel = (was) => () => {
  const all = rowEls().map((el) => [el, (was.get(el.dataset.row) ?? el.offsetTop) - el.offsetTop]).filter(([, d]) => d);
  const put = (k) => { for (const [el, d] of all) el.style.setProperty('translate', k < 1 ? `0 ${(d * (1 - k)).toFixed(1)}px` : 'none'); };
  // They stand at their old places before the first frame, or they would flash up at the new ones.
  put(0);
  animate(380, put);
};

/* ----------------------------------------------------------------- pointing */

function move(e) {
  const el = e.target.closest('[data-row], [data-whole]');
  if (!el) { if (!e.target.closest('.people-flags')) leave(); return; }
  const area = el.querySelector('.course').getBoundingClientRect(), row = live.rows.find((r) => r.key === el.dataset.row) || null, X = e.clientX - area.left;
  if (X < 0 || X > geo.plot) {
    look(null, null);
    // The names and figures on the left are said already; a tooltip would only lie on top of the next ones. Where columns are left out it has them.
    if (X > 0 || !geo.shown.hours) showTip(box, e.clientX, e.clientY, live.tip((X > 0 && row && cellAt(row, X, e.clientY - area.top, area.height)) || { row })); else hideTip(box);
    return;
  }
  const near = geo.waves.map((v) => [Math.max(0, geo.x(v.t) - X, X - geo.x(v.t_end)), v]).sort((a, b) => a[0] - b[0])[0], wave = near && near[0] < 4 ? near[1] : null;
  tell(row, wave ? wave.t : geo.x.invert(X), wave, e.clientX, e.clientY);
}
/** The card or the request of a row at a point. */
function cellAt(row, X, Y, high) {
  const b = geo.blocks[live.rows.indexOf(row)], hit = (list, later) => list.find((_, i) => { const [x, y] = place(row, b, high, geo, i, later); return X >= x && X < x + b.pitch && Y >= y && Y < y + b.pitch; });
  const card = hit(row.cards), request = card ? null : hit(row.queue, true);
  return card ? { row, card } : request ? { row, request } : null;
}
function look(t, wave) {
  const other = lit !== wave;
  lit = wave;
  // Another wave is drawn even when the moment is the same.
  if (other && cursor.t === t) setCursor(null, box);
  if (t !== null || cursor.from === box) setCursor(t, t === null ? null : box);
}
function tell(row, t, wave, x, y) {
  look(t, wave);
  showTip(box, x, y, live.tip({ row, whole: !row, t, wave }));
}
function leave() { look(null, null); hideTip(box); }

/* The flags are one button: the pointer or the arrows choose a wave, a click or Enter opens its list. */
function overFlags(e) {
  const f = flagAt(geo.flags, e.clientX - e.currentTarget.getBoundingClientRect().left);
  e.currentTarget.style.setProperty('cursor', f ? 'pointer' : 'default');
  if (f) tell(null, f.w.t, f.w, e.clientX, e.clientY); else leave();
}
function alongFlags(e) {
  const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key], list = geo.flags, i = list.findIndex((f) => f.w === lit), area = e.currentTarget.getBoundingClientRect();
  if (e.key === 'Escape' && i >= 0) { e.stopPropagation(); leave(); }
  if (!way) return;
  e.preventDefault();
  const f = list[i < 0 ? (way < 0 ? list.length - 1 : 0) : clamp(i + way, 0, list.length - 1)];
  tell(null, f.w.t, f.w, area.left + f.X, area.bottom);
}
/** A click opens the wave under the pointer, Enter the one the arrows chose, or else the largest. */
function openFlag(e) {
  const list = geo.flags, f = e.detail ? flagAt(list, e.clientX - e.currentTarget.getBoundingClientRect().left) : list.find((x) => x.w === lit) || list.reduce((a, b) => b.w.n > a.w.n ? b : a);
  if (!f) return;
  leave();
  live.onWave(f.w);
}

/* Up and down go from member to member, left and right through the time. */
function key(e) {
  const el = e.target.closest('button[data-row]');
  if (!el) return;
  const all = rowEls().filter((x) => x.type), i = all.indexOf(el), to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[e.key], way = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (to !== undefined) { e.preventDefault(); if (all[to]) all[to].focus(); return; }
  if (way && geo.plot) {
    e.preventDefault();
    const step = (geo.to - geo.from) / 48, t = clamp((isNum(cursor.t) ? cursor.t : geo.to) + way * step, geo.from, geo.to), area = el.querySelector('.course').getBoundingClientRect();
    tell(live.rows.find((r) => r.key === el.dataset.row), t, null, area.left + geo.x(t), area.top + area.height / 2);
  } else if (e.key === 'Escape' && cursor.from === box) { e.stopPropagation(); leave(); }
}

/* ------------------------------------------------------- one member closely */

export const Alone = island({
  create(host, first) {
    let p = first, g = null;
    host.classList.add('alone');
    host.setAttribute('role', 'img');
    host.tabIndex = 0;
    const cv = canvas(host, draw), off = onCursor(() => cv.repaint()), name = () => host.setAttribute('aria-label', p.label);
    function draw(ctx, w, high) {
      const u = unit(), r = p.row, most = r.peak.n, steps = valueTicks(most, 2).values.filter((v) => v <= most), label = Math.max(...steps.map((v) => wide(num(v), 1.1, 500))), plot = Math.floor(w - label - 9 * u), base = Math.round(high - 21 * u), y = linear(0, most, base, 7 * u);
      g = { from: p.from, to: p.to, plot, base, x: linear(p.from, p.to, 0, plot), ticks: timeTicks(p.from, p.to, plot, 60 * u) };
      ctx.fillStyle = tone('--well');
      ctx.fillRect(0, 0, plot, base);
      for (const v of steps) {
        ctx.strokeStyle = tone(v ? '--line' : '--line-2');
        ctx.lineWidth = 1;
        level(ctx, crisp(y(v)), 0, plot);
        ctx.font = font(1.1, 500);
        ctx.textAlign = 'right';
        ctx.fillStyle = tone('--ink-3');
        ctx.fillText(num(v), w, y(v) + 3.9 * u);
      }
      hours(ctx, base, g);
      const top = r.course.over(p.from, p.to, plot).map(y), { area, edge } = layer(top, top.map(() => base));
      ctx.fillStyle = tint(inkOf(r), 0.34);
      ctx.fill(area);
      ctx.strokeStyle = tone(inkOf(r));
      ctx.lineWidth = 1.5;
      ctx.stroke(edge);
      ctx.fillStyle = tone('--crit');
      for (const l of lossesOf(r, g)) ctx.fillRect(l.x, y(l.had), l.w, Math.max(2.5 * u, y(l.left) - y(l.had)));
      clocks(ctx, high - 5 * u, g);
      moment(ctx, base, Math.max(y(r.course.total(cursor.t)), 9 * u), r.course.total(cursor.t), g, '--ink', tone('--well'));
    }
    const say = (t, X, Y) => { setCursor(t, host); showTip(host, X, Y, p.tip(t)); }, quiet = () => { hideTip(host); if (cursor.from === host) setCursor(null, null); };
    host.onpointermove = (e) => { if (g) say(clamp(g.x.invert(e.clientX - host.getBoundingClientRect().left), p.from, p.to), e.clientX, e.clientY); };
    host.onpointerleave = host.onblur = quiet;
    host.onkeydown = (e) => {
      const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key], area = host.getBoundingClientRect();
      if (e.key === 'Escape' && cursor.from === host) { e.stopPropagation(); quiet(); }
      if (!way || !g) return;
      e.preventDefault();
      const t = clamp((isNum(cursor.t) ? cursor.t : p.to) + way * (p.to - p.from) / 48, p.from, p.to);
      say(t, area.left + g.x(t), area.top + g.base);
    };
    name();
    return { update(next) { const same = next.row === p.row && next.to === p.to; p = next; name(); if (!same) cv.repaint(); }, destroy() { quiet(); off(); cv.destroy(); } };
  },
});
