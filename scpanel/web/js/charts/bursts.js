/* The record: what started and what ended, one band for every hour (or three, or six), the newest on top and all of one height. Time runs
 * through a band from left to right. A cell is a card: those that started stand in the upper half, those that ended hang in the lower one,
 * two rows deep and no more, every cell as near to its minute as there is room. A run without a card has none, only its cross if it failed.
 * What happened in an hour stays in its band, a wave too: from its minute on lie the cards it took from me, and beside them how many that
 * were and how many it took from everybody. Where not even the narrowest cells have room for all of it, columns say how much it was: above
 * the line what started within some minutes, below it what ended, and nearest to the line what was taken.
 *
 * The words for a band stand beside it, so the page asks first where everything is, and hands the same sheet to the chart:
 *
 * arrange(lines, W, H, ticks, left) → {W, H, band, pen, lines: [{l, i, y, base}], …}
 *   lines, the newest first: {t0, t1, a, b, day, moments, strikes}. t0 and t1 are its ends, a and b those of what is known of it;
 *     moments: [{key, run, t, up, n, kind}], kind being start, done, taken, failed or stopped;
 *     strikes: [{key, t, cells: [moment or null], letter, n: '−19', all: '一共 63' or ''}]
 *   ticks: the lines from top to bottom, as parts of a band: [0…1]
 *   left: the moment of the last visit, or nothing
 *   y: where the band begins, base: its middle, pen: where the newest one ends; step: the seconds of a column, if it has columns, full: how many cards fill
 *   one, over: how many columns hold more than that
 * h(Bursts, {label, sheet, words: [above, below, both in one line], at: the t0 of the band pointed at or null, region: [from, to] or null,
 *            strength: (moment or strike, alone) => 0…1, how much of its colour it has; `alone`: the cells of a strike that are no moments,
 *            figure: (strike) => how many of its cards are asked for, selected: the run whose details are open, or null,
 *            tip: (moment) => content, strikeTip: (strike) => content, timeTip: (t) => content, spanTip: (from, to) => content,
 *            onOpen(moment, element), onStrike(strike), onLine(line), onStretch(from, to)})
 */

import { island } from '../core/dom.js';
import { clamp, num } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, canvas, hideTip, pointer, showTip, tone, wide } from './core.js';
import { basin, corner, tile } from './tile.js';

/* ---------------------------------------------------------------- the plan */

const DEEP = 2;                 // rows of cells on either side of the middle
const ASIDE = 0.3;              // what a cell pays for standing one column beside its minute; standing behind another one costs 1
const FULL = 0.7;               // as much of a half may be taken before all cells become narrower
const PART = 0.16;              // of a band: the most the cells of one wave take before they become narrower,
const ALLOF = 0.75;             // and those of all of them
const PUSHED = 6;               // ends of other runs that may have to make room for the text beside a wave
const FRESH = 0.25;             // an hour that has only just begun does not make them narrower
const NAME = 12, ALL = 11;      // the size of the text beside a wave
const SLOTS = [5, 10, 15, 20, 30, 60, 120, 240].map((m) => m * 60), SLOT = 8;       // the seconds a column stands for, and how wide it is at least
const USUAL = 0.985, OUT = 1.5;                         // so many of the columns have to fit in where the highest is that much higher

const shareOf = (l, t) => clamp((t - l.t0) / (l.t1 - l.t0), 0, 1);
/** Where a moment stands in its band, in pixels from the left. */
const xOf = (s, l, t) => shareOf(l, t) * s.W;
export const cellsOf = (m) => m.n || (m.kind === 'failed' ? 1 : 0);
const cards = (list) => list.reduce((n, m) => n + cellsOf(m), 0);

/** The cells of one half of a band. taken: how many each column holds already. Those without a place are counted in `rest`. */
function lay(list, { first, last, at, taken }) {
  const cells = [];
  let rest = 0;
  for (const m of list) {
    const k = clamp(at(m.t), first, last);
    for (let i = 0; i < cellsOf(m); i++) {
      let col = -1, least = Infinity;
      const look = (j, way) => { if (taken[j] < DEEP && taken[j] + way < least) { col = j; least = taken[j] + way; } };
      look(k, 0);
      for (const d of [-1, 1]) for (let j = k + d, way = ASIDE; j >= first && j <= last && way < least; j += d, way += ASIDE) look(j, way);
      if (col < 0) rest++; else cells.push({ m, col, level: taken[col]++ });
    }
  }
  return { cells, rest };
}

/** The waves of a band, each from its minute on or as near to it as there is room, and beside it the text for which the fewest ends of other
 *  runs have to go away. How many cards it took from everybody is left out where it would have to push too many, and the whole text where it
 *  would lie on another wave. `now` and `visit`: the
 *  columns of the present and of the last visit, whose lines should not go through a text. */
function hang(l, { cols, c, r, u, W, least, down }, at, loose, now, visit) {
  const held = [], free = (a, b) => a >= 0 && b <= cols && !held.some(([x, z]) => a <= z && b >= x);
  return l.strikes.map((s) => {
    // Cells of its own width: as large as there is room for them, narrower only where it was very large, all the more so at the end of an hour.
    const long = Math.ceil(s.cells.length / DEEP), most = clamp(down(W * Math.min(PART, ALLOF / l.strikes.length) / long), least, r), own = clamp(down((W - at(s.t) * c + 48 * u) / long), Math.min(most, Math.max(least, down(most / 2))), most), w = Math.ceil(long * own / c), k = clamp(at(s.t), 0, cols - w);
    const name = Math.ceil((wide((s.letter ? s.letter + '\u2002' : '') + s.n, NAME * u) + 8 * u) / c), all = s.all ? Math.ceil((wide(s.all, ALL * u) + 5 * u) / c) : 0;
    let col = -1;
    for (let q = 0; q < cols && col < 0; q++) col = [k + q, k - q].find((j) => j >= 0 && j + w <= cols && (free(j, j + w + name) || free(j - name, j + w))) ?? -1;
    for (let q = 0; q < cols && col < 0; q++) col = [k + q, k - q].find((j) => j >= 0 && j + w <= cols && free(j, j + w)) ?? -1;
    if (col < 0) col = k;
    const ways = [];
    for (const told of all ? [true, false] : [false]) for (const left of [false, true]) {
      const n = name + (told ? all : 0), a = left ? col - n : col, b = left ? col + w : col + w + n;
      if (free(a, b)) ways.push({ left, told, box: [a, b], pushed: loose.filter((m) => { const j = at(m.t); return j >= a && j <= b; }).length + (a <= now && b > now ? 100 : 0) + (visit >= (left ? a : col + w) && visit <= (left ? col : b) ? 100 : 0) });
    }
    const best = (told) => ways.filter((x) => x.told === told && (!told || x.pushed <= PUSHED)).sort((x, y) => x.pushed - y.pushed)[0];
    const way = best(true) || best(false) || { left: false, told: false, mute: true, box: [col, col + w] };
    held.push(way.box);
    return { s, x: col * c, w: long * own, c: own, box: way.box, left: way.left, told: way.told, mute: !!way.mute };
  });
}

/** Where everything stands on a sheet of W × H. */
export function arrange(lines, W, H, ticks, left) {
  const u = unit(), dpr = Math.min(3, window.devicePixelRatio || 1), hair = 1 / dpr, snap = (v) => Math.round(v * dpr) / dpr, down = (v) => Math.floor(v * dpr + 1e-6) / dpr;
  const band = down(H / lines.length), half = down(band / 2), off = Math.max(hair, snap(u)), r = Math.max(2 * hair, down((half - off) / DEEP)), least = Math.max(2 * hair, snap(2 * u));
  // The cells are square as long as they all have room, then they become narrower, and on every band alike.
  const parts = lines.map((l) => { const up = l.moments.filter((m) => m.up), loose = l.moments.filter((m) => !m.up); return { l, up, loose, lost: l.strikes.reduce((n, s) => n + s.cells.length, 0) }; });
  const waves = (l) => l.strikes.reduce((n, s) => n + Math.min(PART * W, Math.ceil(s.cells.length / DEEP) * r) + 44 * u, 0);
  const full = (c) => Math.max(...parts.map(({ l, up, loose }) => Math.max(cards(up) * c / DEEP, cards(loose) * c / DEEP + waves(l)) / (Math.max(FRESH, (l.b - l.a) / (l.t1 - l.t0)) * W)));
  let c = r;
  while (c - hair >= least && full(c) > FULL) c -= hair;
  if (full(c) > FULL) return crowded(parts, { W, H: band * lines.length, u, band, half, off, ticks, left });
  const cols = Math.floor(W / c), gap = (v) => Math.max(hair, snap(v * 0.14)), s = { W: cols * c, H: band * lines.length, u, band, c, r, w: c - gap(c), h: r - gap(r), off, cols, least, down, ticks, left, find: new Map() };
  s.lines = parts.map(({ l, up, loose, lost }, i) => {
    const at = (t) => clamp(Math.floor(shareOf(l, t) * cols), 0, cols - 1), y = i * band, o = { l, i, y, base: y + half, strikes: hang(l, s, at, loose, i ? cols : at(l.b), visited(l, left) ? at(left) : -1), cells: [], more: [null, null] };
    // Nothing stands right of the present: where a new hour has more to show than room, the pen goes on with it.
    const first = at(l.a), last = Math.min(cols - 1, Math.max(at(l.b), first + Math.ceil(Math.max(cards(up), cards(loose) + lost) / DEEP) + 1));
    [up, loose].forEach((list, below) => {
      const boxes = below ? o.strikes.map((q) => q.box).sort((a, b) => b[0] - a[0]) : [];
      let taken;
      const fill = (from, held) => { taken = new Uint8Array(cols); for (const [a, b] of boxes) taken.fill(DEEP, Math.max(0, a - 1), Math.min(cols, b + 1)); if (held) taken.fill(DEEP, ...held); return lay(list, { first: from, last, at, taken }); };
      let laid = fill(first);
      // The record may begin in the middle of its last band, and right behind that a wave: then the place before it is used as well.
      if (laid.rest && first) laid = fill(0);
      if (laid.rest) {
        // What has no place is told by its number, at the end of the band or before the wave that stands there.
        const n = Math.ceil(30 * u / c), end = boxes.reduce((e, [a, b]) => a < e && b > e - n && a >= n ? a : e, last + 1);
        laid = fill(0, [Math.max(0, end - n), end]);
        o.more[below] = laid.rest ? { n: laid.rest, x: Math.min(s.W, end * c) } : null;
      }
      for (const q of laid.cells) {
        const cell = { ...q, line: o, x: q.col * c, y: below ? o.base + off + q.level * r : o.base - off - q.level * r - s.h };
        o.cells.push(cell);
        s.find.set(place(i, below, q.col, q.level), cell);
      }
      o[below ? 'lower' : 'upper'] = taken;
    });
    return o;
  });
  const top = s.lines[0], edge = Math.max(0, ...top.cells.map((q) => q.x + c), ...top.strikes.map((q) => q.x + q.w), ...top.more.map((q) => q ? q.x : 0));
  s.pen = Math.min(s.W, Math.max(xOf(s, top.l, top.l.b), edge));
  s.say = roomFor(s, top);
  return s;
}

/** The same sheet in columns: {step, full, over, lines: [{l, i, y, base, slots: [{t0, t1, x, w, up, down}]}]}, up and down being [{m, n}], a moment and its
 *  cards; what a wave took without anything being known of the run has no moment. */
function crowded(parts, { W, H, u, band, half, off, ticks, left }) {
  // The 25th hour of a day goes into the last column: the axis has 24.
  const wide = Math.min(86400, Math.max(...parts.map(({ l }) => l.t1 - l.t0))), step = SLOTS.find((x) => W * x / wide >= SLOT * u) || wide, n = Math.ceil(wide / step), c = W / n, s = { W, H, u, band, c, w: c, h: half - off, off, step, ticks, left, full: 1, over: 0, find: new Map() }, heights = [];
  s.lines = parts.map(({ l, up, loose }, i) => {
    const slots = Array.from({ length: n }, (_, k) => ({ t0: l.t0 + k * step, t1: k === n - 1 ? l.t1 : Math.min(l.t1, l.t0 + (k + 1) * step), x: k * c, w: c, up: [], down: [] })), at = (t) => slots[clamp(Math.floor((t - l.t0) / step), 0, n - 1)];
    for (const m of up) at(m.t).up.push({ m, n: cellsOf(m) });
    for (const m of loose) at(m.t).down.push({ m, n: cellsOf(m) });
    for (const q of l.strikes) for (const m of q.cells) at(m ? m.t : q.t).down.push({ m, n: 1, strike: q });
    for (const q of slots) for (const list of [q.up, q.down]) if (list.length) heights.push(list.reduce((sum, x) => sum + x.n, 0));
    return { l, i, y: i * band, base: i * band + half, slots, cells: [], strikes: [], more: [null, null], upper: slots.map((q) => q.up.length), lower: slots.map((q) => q.down.length) };
  });
  // One hour in which everything was started anew would press all others flat: what is that much higher ends at the edge.
  heights.sort((a, b) => a - b);
  const most = heights[heights.length - 1] || 1, usual = heights[Math.floor(USUAL * (heights.length - 1))] || 1;
  s.full = most > OUT * usual ? usual : most;
  s.over = heights.filter((v) => v > s.full).length;
  s.pen = Math.min(W, xOf(s, s.lines[0].l, s.lines[0].l.b));
  s.say = roomFor(s, s.lines[0]);
  return s;
}
const place = (line, below, col, level) => ((line * 2 + below) * 4096 + col) * 4 + level;
const visited = (l, t) => t >= l.t0 && t < l.t1;

const LOW = 30;                 // in a band lower than this there is only one line for words
/** Where the newest band says which half is which: {x, w}, or null. Behind the pen, else in a gap before it, and there as far from the cells and
 *  from the lines of the minutes as it can be. */
function roomFor(s, { l, upper, lower }) {
  const { u, c } = s, w = (s.band < LOW * u ? 84 : 23) * u, marks = visited(l, s.left) ? [...s.ticks, shareOf(l, s.left)] : s.ticks;
  if (s.W - s.pen > w + 18 * u) return { x: s.W - 7 * u - w, w };
  let best = null;
  for (let a = 0, b = 0; b * c < s.pen; a = b + 1) {
    for (b = a; (b + 1) * c < s.pen && !upper[b] && !lower[b]; b++);
    for (let x = a * c + 4 * u; x + w + 4 * u <= b * c; x += c) {
      const lines = Math.min(...marks.map((f) => Math.max(f * s.W - x - w, x - f * s.W))), good = Math.min(lines, 14 * u) + Math.min(x - a * c, b * c - x - w, 8 * u);
      if (!best || good >= best.good) best = { x, w, good };
    }
  }
  return best;
}

/* ------------------------------------------------------------- the drawing */

const ENDED = ['taken', 'failed', 'done', 'stopped'];          // from the line outwards
export const COLOR = { start: '--ink-2', done: '--ink-4', stopped: '--strip', taken: '--crit', failed: '--ink' };      // of what became of a card

function build(host, first) {
  let p = first, over = null, drag = null, grown = 1, fresh = null, stop = null;
  host.classList.add('record');
  const cv = canvas(host, draw);
  cv.node.setAttribute('role', 'img');
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('aria-label', p.label);

  function draw(ctx, w, h, dpr) {
    const s = p.sheet, crisp = (v) => Math.round(v * dpr) / dpr, region = drag && drag.to !== null ? [Math.min(drag.from, drag.to), Math.max(drag.from, drag.to)] : p.region;
    basin(ctx, 0, 0, s.W, s.H);
    ground(ctx, s);
    ctx.fillStyle = tone('--line');
    for (const f of s.ticks) ctx.fillRect(crisp(f * s.W), 0, 1, s.H);
    if (region) shade(ctx, s, region);
    if (over && over.slot) { ctx.fillStyle = tone('--hover'); ctx.fillRect(over.slot.x, over.line.y, over.slot.w, s.band); }
    if (s.step) for (const o of s.lines) for (const q of o.slots) for (const below of [0, 1]) column(ctx, s, o, q, below, crisp);
    for (const o of s.lines) for (const q of o.cells) cell(ctx, s, q);
    for (const o of s.lines) for (const q of o.strikes) strike(ctx, s, o, q);
    ctx.globalAlpha = 1;
    for (const o of s.lines) more(ctx, s, o);
    halves(ctx, s);
    leaving(ctx, s, crisp);
    ctx.fillStyle = tone('--ink');
    ctx.fillRect(clamp(crisp(s.pen), 0, s.W - 2 * s.u), 0, 2 * s.u, s.band);
    ring(ctx, s);
  }

  /* Every other hour lies on a ground that is a little lighter, and keeps it when the next one begins. A day begins with a line. */
  function ground(ctx, s) {
    ctx.fillStyle = tone('--hover');
    ctx.globalAlpha = 0.5;
    for (const { l, y } of s.lines) if (Math.round((l.t0 - l.day) / (l.t1 - l.t0)) % 2) ctx.fillRect(0, y, s.W, s.band);
    ctx.globalAlpha = 1;
    for (const { l, y } of s.lines) if (l.t0 === p.at) ctx.fillRect(0, y, s.W, s.band);
    ctx.fillStyle = tone('--line-2');
    for (const { l, y, i } of s.lines) if (i && s.lines[i - 1].l.day !== l.day) ctx.fillRect(0, y, s.W, 1);
  }

  /* The stretch that is picked: along the bands, as text is picked. */
  function shade(ctx, s, [from, to]) {
    ctx.fillStyle = tone('--pick-soft');
    for (const { l, y } of s.lines) if (from < l.t1 && to > l.t0) { const x = xOf(s, l, Math.max(from, l.t0)); ctx.fillRect(x, y, xOf(s, l, Math.min(to, l.t1)) - x, s.band); }
  }

  /* What is asked for stands on the line, and behind it, as a shadow, the rest. */
  function column(ctx, s, o, q, below, crisp) {
    const list = below ? q.down : q.up, x = crisp(q.x), w = Math.max(1, crisp(q.x + q.w) - x - Math.max(1, Math.round(q.w * 0.14))), n = new Map();
    if (!list.length) return;
    for (const { m, n: cards, strike } of list) { const kind = m ? m.kind : 'taken', a = m ? p.strength(m) : p.strength(strike, true), key = (a < 1 ? 1 : 0) + kind; n.set(key, [(n.get(key) || [0])[0] + cards, a, kind]); }
    let done = 0;
    for (const shadow of [0, 1]) for (const kind of below ? ENDED : ['start']) {
      const [cards, a] = n.get(shadow + kind) || [0, 0];
      if (!cards) continue;
      const from = crisp(Math.min(1, done / s.full) * s.h), to = Math.max(from + (done < s.full ? 1 / (window.devicePixelRatio || 1) : 0), crisp(Math.min(1, (done + cards) / s.full) * s.h));
      ctx.globalAlpha = a;
      ctx.fillStyle = tone(COLOR[kind]);
      ctx.fillRect(x, below ? o.base + s.off + from : o.base - s.off - to, w, to - from);
      done += cards;
    }
    ctx.globalAlpha = 1;
    // A slit says that it would go on.
    if (done > s.full) { ctx.fillStyle = tone('--well'); ctx.fillRect(x, below ? o.base + s.off + s.h - 4 * s.u : o.base - s.off - s.h + 2.5 * s.u, w, 1.5 * s.u); }
    const run = p.selected;
    if (run && list.some(({ m }) => m && m.run === run)) { const high = Math.max(2, Math.min(1, done / s.full) * s.h); ctx.strokeStyle = tone('--pick'); ctx.lineWidth = 1.5; ctx.strokeRect(x - 1, (below ? o.base + s.off : o.base - s.off - high) - 1, w + 2, high + 2); }
  }

  const born = (key) => fresh && !fresh.has(key) ? grown : 1;

  function cell(ctx, s, { m, x, y, line: o }) {
    const k = born(m.key), from = m.up ? o.base - s.off - s.h : o.base + s.off;
    ctx.globalAlpha = p.strength(m) * k;
    one(ctx, m.kind, x, from + (y - from) * k, s.w, s.h);
  }

  /* A card that was taken is the red triangle and one that failed the cross they are everywhere; one that somebody stopped is cut short. */
  function one(ctx, kind, x, y, w, h) {
    if (kind === 'taken') gone(ctx, x, y, w, h); else if (kind === 'failed') cross(ctx, x, y, w, h); else tile(ctx, x, y, w, kind === 'stopped' ? Math.max(1, h / 2) : h, tone(COLOR[kind]));
  }
  function cross(ctx, x, y, w, h) {
    const a = Math.min(w, h), l = x + (w - a) / 2, t = y + (h - a) / 2, d = Math.max(1.2, a * 0.26), e = d * 0.36;
    ctx.strokeStyle = tone('--ink');
    ctx.lineWidth = d;
    ctx.beginPath(); ctx.moveTo(l + e, t + e); ctx.lineTo(l + a - e, t + a - e); ctx.moveTo(l + a - e, t + e); ctx.lineTo(l + e, t + a - e); ctx.stroke();
  }
  function gone(ctx, x, y, w, h) {
    const tall = Math.min(h, w * 0.86), top = y + (h - tall) / 2;
    ctx.fillStyle = tone('--crit');
    ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x + w, top); ctx.lineTo(x + w / 2, top + tall); ctx.fill();
  }

  const font = (ctx, weight, size) => { ctx.font = `${weight} ${size}px ${tone('--font')}`; ctx.textBaseline = 'alphabetic'; };
  /* The line of a text in the middle of a half. */
  const lineIn = (s, base, below, size) => base + (below ? 1 : -1) * (s.off + (s.band / 2 - s.off) / 2) + size * 0.36;

  function strike(ctx, s, o, q) {
    const k = born(q.s.key), w = q.c - (s.c - s.w), n = Math.max(DEEP, Math.ceil(q.s.cells.length * k)), size = s.band < LOW * s.u ? ALL : NAME, y = Math.min(lineIn(s, o.base, true, size * s.u), o.y + s.band - 2 * s.u);
    q.s.cells.forEach((m, i) => {
      if (i >= n) return;
      ctx.globalAlpha = m ? p.strength(m) : p.strength(q.s, true);
      gone(ctx, q.x + Math.floor(i / DEEP) * q.c, o.base + s.off + i % DEEP * s.r, w, s.h);
    });
    if (q.mute) return;
    ctx.globalAlpha = p.strength(q.s) * k;
    ctx.textAlign = 'left';
    let x = q.left ? q.box[0] * s.c + 3 * s.u : q.x + q.w + 4 * s.u;
    const say = (text, color, weight, size) => { font(ctx, weight, size * s.u); ctx.fillStyle = tone(color); ctx.fillText(text, x, y); x += ctx.measureText(text).width; };
    if (q.s.letter) say(q.s.letter + '\u2002', '--ink-3', 640, size);
    say(p.figure(q.s), '--ink', 640, size);
    if (q.told) { x += 6 * s.u; say(q.s.all, '--ink-3', 400, ALL); }
  }

  /* What found no place in a half, as a number. */
  function more(ctx, s, { base, more: rest }) {
    font(ctx, 640, ALL * s.u);
    ctx.textAlign = 'right';
    ctx.fillStyle = tone('--ink-2');
    rest.forEach((q, below) => { if (q) ctx.fillText('+' + num(q.n), q.x - 4 * s.u, lineIn(s, base, below, ALL * s.u)); });
  }

  /* The newest band says once which half is which, if the line of the last visit does not go through the words. */
  function halves(ctx, s) {
    const { l } = s.lines[0], at = visited(l, s.left) ? xOf(s, l, s.left) : -Infinity;
    if (!s.say || (at > s.say.x - 3 * s.u && at < s.say.x + s.say.w + 3 * s.u)) return;
    font(ctx, 400, ALL * s.u);
    ctx.textAlign = 'left';
    ctx.fillStyle = tone('--ink-3');
    if (s.band < LOW * s.u) ctx.fillText(p.words[2], s.say.x, s.lines[0].base + ALL * s.u * 0.36);
    else for (const below of [0, 1]) ctx.fillText(p.words[below], s.say.x, lineIn(s, s.lines[0].base, below, ALL * s.u));
  }

  /* The moment of the last visit goes through the sheet as a step: what is above it and to its right is new. */
  function leaving(ctx, s, crisp) {
    const o = s.lines.find(({ l }) => visited(l, s.left));
    if (!o) return;
    const x = crisp(xOf(s, o.l, s.left)), foot = o.y + s.band - 1, through = o.strikes.some(({ box: [a, b] }) => a * s.c <= x && b * s.c > x);
    ctx.fillStyle = tone('--ink');
    ctx.fillRect(0, o.y, x, 1);
    ctx.fillRect(x, o.y, 1, through ? s.band / 2 : s.band);
    ctx.fillRect(x, foot, s.W - x, 1);
  }

  /* All cells of the run that is pointed at, or whose details are open: where it started, and where it ended. */
  function ring(ctx, s) {
    const run = over && over.cell ? over.cell.m.run : over && over.strike ? null : p.selected;
    ctx.strokeStyle = tone('--pick');
    ctx.lineWidth = 1.5;
    const box = (x, y, w, h) => { ctx.beginPath(); ctx.roundRect(x - 1.75, y - 1.75, w + 3.5, h + 3.5, corner(s.w) + 1.5); ctx.stroke(); };
    if (over && over.strike) box(over.strike.x, over.line.base + s.off, over.strike.w - (s.c - s.w), DEEP * s.r - (s.r - s.h));
    if (!run) return;
    for (const o of s.lines) {
      for (const q of o.cells) if (q.m.run === run) box(q.x, q.y, s.w, s.h);
      for (const q of o.strikes) q.s.cells.forEach((m, i) => { if (m && m.run === run) box(q.x + Math.floor(i / DEEP) * q.c, o.base + s.off + i % DEEP * s.r, q.c - (s.c - s.w), s.h); });
    }
  }

  /* ------------------------------------------------------------ the pointer */

  /* What is at a point: {line, t, strike or cell, or the slot of a column}. A cell is found from beside it as well. */
  function find(x, y) {
    const s = p.sheet, o = s.lines[clamp(Math.floor(y / s.band), 0, s.lines.length - 1)], below = y >= o.base ? 1 : 0, t = clamp(o.l.t0 + clamp(x / s.W, 0, 1) * (o.l.t1 - o.l.t0), o.l.a, o.l.b);
    if (s.step) { const slot = o.slots[clamp(Math.floor(x / s.c), 0, o.slots.length - 1)]; return { line: o, t, strike: null, cell: null, slot: slot.t1 > o.l.a && slot.t0 < o.l.b ? slot : null }; }
    const strike = (below && o.strikes.find((q) => x >= Math.min(q.x, q.box[0] * s.c) - 1 && x <= q.box[1] * s.c)) || null;
    let cell = null;
    if (!strike) {
      const col = Math.floor(x / s.c), level = clamp(Math.floor((Math.abs(y - o.base) - s.off) / s.r), 0, DEEP - 1);
      for (const v of [level, 0]) for (const k of [col, col - 1, col + 1]) cell = cell || s.find.get(place(o.i, below, k, v)) || null;
    }
    return { line: o, t, strike, cell };
  }

  const endsOf = ({ line: { l }, slot }) => [Math.max(slot.t0, l.a), Math.min(slot.t1, l.b)];

  function point(next) {
    const same = (a, b) => (a && a.cell) === (b && b.cell) && (a && a.strike) === (b && b.strike) && (a && a.slot) === (b && b.slot);
    if (!same(over, next)) cv.repaint();
    over = next;
    cv.node.style.cursor = next && (next.cell || next.strike || next.slot) ? 'pointer' : '';
  }
  pointer(cv.node, {
    move(x, y, e) {
      const hit = find(x, y);
      if (drag && (drag.to !== null || Math.hypot(x - drag.x, y - drag.y) > 5)) {
        drag.to = hit.t;
        point(null);
        cv.repaint();
        showTip(host, e.clientX, e.clientY, p.spanTip(Math.min(drag.from, drag.to), Math.max(drag.from, drag.to)));
        return;
      }
      point(hit);
      showTip(host, e.clientX, e.clientY, hit.strike ? p.strikeTip(hit.strike.s) : hit.cell ? p.tip(hit.cell.m) : hit.slot ? p.spanTip(...endsOf(hit)) : p.timeTip(hit.t));
    },
    leave() { if (!drag) { point(null); hideTip(host); } },
  });
  cv.node.addEventListener('mousedown', (e) => e.preventDefault());      // dragging selects no text, and the focus stays where it is
  cv.node.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    const b = cv.node.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
    drag = { x, y, from: find(x, y).t, to: null };
    cv.node.setPointerCapture(e.pointerId);
  });
  cv.node.addEventListener('pointerup', (e) => {
    if (!drag) return;
    const b = cv.node.getBoundingClientRect(), hit = find(e.clientX - b.left, e.clientY - b.top), { from, to } = drag;
    drag = null;
    hideTip(host);
    if (to !== null) p.onStretch(Math.min(from, to), Math.max(from, to));
    else if (hit.strike) p.onStrike(hit.strike.s);
    else if (hit.cell) p.onOpen(hit.cell.m, cv.node);
    else if (hit.slot) p.onStretch(...endsOf(hit));
    else p.onLine(hit.line.l);
    cv.repaint();
  });
  cv.node.addEventListener('pointercancel', () => { drag = null; cv.repaint(); });

  /* What was not on the sheet before grows out of the middle of its band. */
  function grow(old) {
    const keys = (sheet) => sheet.lines.flatMap((o) => [...o.cells.map((q) => q.m.key), ...o.strikes.map((q) => q.s.key)]), had = new Set(old ? keys(old) : []);
    if (keys(p.sheet).every((k) => had.has(k))) return;
    fresh = had;
    if (stop) stop();
    stop = animate(420, (k) => { grown = k; cv.repaint(); }, () => { fresh = null; stop = null; });
  }
  grow(null);

  return {
    update(next) {
      const old = p.sheet, wideOf = (s) => s.lines[0].l.t1 - s.lines[0].l.t0;
      p = next;
      cv.node.setAttribute('aria-label', p.label);
      if (p.sheet !== old) { over = null; grow(wideOf(old) === wideOf(p.sheet) ? old : null); }
      cv.repaint();
    },
    destroy() { if (stop) stop(); cv.destroy(); hideTip(host); },
  };
}

export const Bursts = island({ create: build });
