/* The lanes of 时间线: one line is one card. Every project (or cluster) has a basin, and in it lie its runs from their start to their
 * end: bright while they go on, darker when they are over, with a red end where the card was taken. What waits is an outline, and right
 * of the present an open square stands where half of such requests have started, on a line to where eight in ten have.
 *
 * h(Gantt, {
 *   label,
 *   bands: [{id, least: rem its words need, wish: rem they would like to have, trays: [{queue: what waits, not what runs, runs: [{key, part, gpus: lines, from,
 *            until (null: not over), asked: when it was submitted, color, name, tail, end: 'taken' | 'failed' | null}]}]}],
 *   head: (band, {lines: how many have room, at: the moment pointed at or null}) => tree, what stands beside a band,
 *   brief: (band, {at, way: 'up' | 'down', go}) => a button of one line for a band that is scrolled out of sight that way; `go` leads there,
 *   note: (at) => string, what the figures at the right end of these words are,
 *   from, to: what is loaded, t0, t1: what is shown, far: (seconds shown) => seconds of the future beside them,
 *   eta: Map(key → {p50, p80} in minutes from now), sooner: (run) => whether it is starting,
 *   waves: [{t, t_end, n, letter, band (null: through all of them), hit: Set of keys}], letters: their flags name the cluster,
 *   lit: (run) => boolean or null: which runs are meant, open: key of the run whose panel is open, mark: key of a run that is
 *        pointed out: with a ring and its name, and the others of its name in colour,
 *   say: (run) => [a few words on what became of it, fewer, …], for lines that are high enough, soon: (run) => when it is likely to start,
 *   tip: (run) => content, waveTip: (wave) => content, spanTip: (t0, t1) => content,
 *   onPick(key), onWave(wave), onWindow(t0, t1, smooth)
 * })
 * axisOf({from … far}, width), inkHours(ctx, …)     the scale and the row of hours it has in common with the plate at the foot
 * WORDS                                             how much room the words beside the bands have, in rem
 * SHORTEST, atLeast(t0, t1)                         the shortest window, in seconds, and a piece of time as one that is not shorter
 *
 * A run with 4 cards has four lines, so the area of a basin is the GPU time it used. Rows are given out over all that is loaded, not
 * over what is shown, so nothing jumps while the window moves. The lines are as thick as there is room for; when even the thinnest
 * have none, the lanes scroll below their flags and hours.
 */

import { el, h, island, render } from '../core/dom.js';
import { clamp, isNum, when } from '../core/format.js';
import { rem } from '../core/size.js';
import { animate, canvas, cursor, fitText, hideTip, onCursor, pointer, setCursor, showTip, timeTicks, tone } from './core.js';
import { flagAt, flagsOf, inkFlags, numbersIn } from './flags.js';
import { corner } from './tile.js';
import { inkOn } from './wall.js';

export const SHORTEST = 1200;               // seconds the window can be narrowed to
/** A piece of time that is shorter gets as much on both sides of it as it lacks. */
export const atLeast = (a, b) => { const lack = Math.max(0, SHORTEST - (b - a)) / 2; return [a - lack, b + lack]; };
const APART = 90;                           // seconds between two runs in one row
const OVER = 0.46;                          // how bright a run is that is over
const GUTTER = 17, RIM = 0.5;               // rem left of the plot for the words, and right of it
export const WORDS = GUTTER - 1.2;          // rem that the words themselves have
const PAD = 0.3;                            // rem a basin reaches beyond what lies in it
const THICK = 5;                            // rem from one line to the next at most
const KEY = {};                             // the flag that stands before its own explanation

/* -------------------------------------------------------------------- rows */

/** Rows for the runs of one tray: the lowest free ones that are next to each other. Sets run.row, returns the number of rows. */
export function pack(runs, now) {
  const free = [];                          // when each row is free again
  runs.sort((a, b) => a.from - b.from || (b.until ?? now) - (a.until ?? now));
  for (const r of runs) {
    r.row = place(r, (row) => free[row] === undefined || free[row] + APART <= r.from);
    for (let i = 0; i < r.gpus; i++) free[r.row + i] = r.until === null ? Infinity : r.until;
  }
  return free.length;
}
function place(r, fits) {
  for (let row = 0; ; row++) {
    let i = 0;
    while (i < r.gpus && fits(row + i)) i++;
    if (i === r.gpus) return row;
  }
}

/** Requests lie one below the other, the one that should start first on top. What was given up before it ran lies to the left of them,
 *  where a row was still free. */
export function stack(runs, soon) {
  const open = runs.filter((r) => r.until === null).sort((a, b) => soon(a) - soon(b) || a.from - b.from), begins = [], free = [];
  for (const r of open) { r.row = begins.length; for (let i = 0; i < r.gpus; i++) begins.push(r.from); }
  for (const r of runs.filter((q) => q.until !== null).sort((a, b) => a.from - b.from)) {
    r.row = place(r, (row) => (free[row] ?? -Infinity) + APART <= r.from && (begins[row] ?? Infinity) - APART >= r.until);
    for (let i = 0; i < r.gpus; i++) free[r.row + i] = r.until;
  }
  return Math.max(begins.length, free.length);
}

/** Where the lanes lie in a height of H: {bands: [{band, y0, y1, trays}], tall}. All lines stand on whole pixels of the screen, for a pitch
 *  between two of them would make every other line thicker. What is left of the height then makes the basins deeper: what runs hangs from
 *  their upper edge, what waits stands on their floor. When even the thinnest lines have no room, tall is more than H. */
function arrange(bands, H, u, dpr) {
  const px = (v) => Math.floor(v * dpr + 0.01) / dpr, pad = px(PAD * u), gap = px(0.5 * u), least = Math.ceil((dpr >= 2 ? 1.5 : 2) * dpr), between = px(clamp(H * 0.018, 0.6 * u, 1.1 * u));
  const rows = (queue) => bands.reduce((n, b) => n + b.trays.reduce((m, q) => m + (q.queue === queue ? q.rows : 0), 0), 0), runs = rows(false), waits = rows(true);
  // In pixels of the screen: the pitch of what runs, and of what waits, which lies closer together and never takes much more than a quarter.
  const inner = (b, run, wait) => b.trays.reduce((n, q) => n + q.rows * (q.queue ? wait : run) / dpr, 0) + gap * (b.trays.length - 1) + 2 * pad;
  const low = Math.ceil(2 * dpr), closer = (run) => Math.max(low, Math.floor(run * (waits ? clamp(0.4 * runs / waits, 0.36, 0.7) : 1)));
  // All the words that a band would like to have, unless the lanes had to scroll for them.
  let words = (b) => b.band.wish * u;
  const need = (run, wait) => bands.reduce((n, b) => n + Math.max(words(b), inner(b, run, wait)), between * (bands.length - 1));
  if (need(least, closer(least)) > H) words = (b) => b.band.least * u;
  let run = Math.max(least, Math.floor(THICK * u * dpr));
  while (run > least && need(run, closer(run)) > H) run--;
  let wait = closer(run);
  while (wait < 0.7 * run && need(run, wait + 1) <= H) wait++;
  const spare = Math.max(0, H - need(run, wait)), all = bands.reduce((n, b) => n + inner(b, run, wait), 0);
  let y = 0;
  const out = bands.map((b) => {
    const y0 = y, deep = px(Math.max(words(b), inner(b, run, wait)) + spare * inner(b, run, wait) / all);
    let top = y0 + pad;
    y = y0 + deep + between;
    return { band: b.band, y0, y1: y0 + deep, trays: b.trays.map((q) => {
      const pitch = (q.queue ? wait : run) / dpr, h = q.rows * pitch, at = q.queue ? px(y0 + deep - pad - h) : top;
      top = px(top + h + gap);
      return Object.assign(q, { y: at, pitch, h });
    }) };
  });
  return { bands: out, tall: Math.ceil(y - between) };
}

/* -------------------------------------------------------------------- time */

/** The scale of both plates. The future stands right of the present on the same scale, and gives way as the window moves into the past. */
export function axisOf({ to, t0, t1, far }, width) {
  const x0 = rem(GUTTER), x1 = Math.max(x0 + 1, width - rem(RIM)), last = t1 + Math.max(0, far(t1 - t0) - (to - t1)), k = (x1 - x0) / (last - t0);
  return { x0, x1, t0, last, live: last >= to - 1, now: Math.min(x1, x0 + (to - t0) * k), x: (t) => x0 + (t - t0) * k, t: (X) => t0 + (X - x0) / k, ticks: timeTicks(t0, last, x1 - x0, 6.4 * rem(1)) };
}

/** The row of the hours. The present stands in it first, then `own` [[t, text]], and of the others those that touch none of them, nor what
 *  stands at the left of the row, nor the time that is pointed at: covered is [from, to] of its plate, or null. */
export function inkHours(ctx, ax, y, { own = [], covered = null } = {}) {
  const u = rem(1), taken = [[-Infinity, ax.x0 - u], ...(covered ? [covered] : [])];
  const say = (text, X, color, weight, inside) => {
    ctx.font = `${weight} ${1.1 * u}px ${tone('--font')}`;
    const half = ctx.measureText(text).width / 2, at = inside ? clamp(X, ax.x0 + half, ax.x1 - half) : X;
    if (at + half > ax.x1 + 1 || taken.some(([a, b]) => at - half < b + 0.9 * u && at + half > a - 0.9 * u)) return;
    taken.push([at - half, at + half]);
    ctx.fillStyle = tone(color);
    ctx.fillText(text, at, y);
  };
  ctx.textAlign = 'center';
  ctx.textBaseline = 'alphabetic';
  if (ax.live) say('现在', ax.now, '--ink', 600, true);
  for (const [t, text] of own) say(text, ax.x(t), '--ink', 600, true);
  for (const k of ax.ticks) if (k.day) say(k.text, ax.x(k.t), '--ink-2', 600);
  for (const k of ax.ticks) if (!k.day) say(k.text, ax.x(k.t), '--ink-3', 400);
}

/** The time that is pointed at, on a plate in the row of the hours: `line` stands at X, `plate` in it stays inside of the row.
 *  → the pixels that it covers. */
export function placeTime(line, plate, t, X, ax, width) {
  line.style.setProperty('transform', `translateX(${Math.round(X)}px)`);
  plate.textContent = when(t);
  const half = plate.offsetWidth / 2, mid = clamp(X, ax.x0 + half, width - half);
  plate.style.setProperty('transform', `translateX(${Math.round(mid - X - half)}px)`);
  return [mid - half, mid + half];
}

/* ----------------------------------------------------------------- drawing */

const vertical = (ctx, X, y0, y1) => ctx.fillRect(Math.round(X), y0, 1, y1 - y0);
/** Lines of one pixel, whatever the screen makes of a pixel. */
const fine = (dpr) => Math.max(1, Math.floor(dpr)) / dpr;

/** A place without a card: open to the right as long as it still waits. Lower than four pixels only its two edges and the left end are
 *  drawn, and neighbours share an edge. */
function hollow(ctx, { a, e, y, h: high, closed, dpr }) {
  const on = (v) => Math.round(v * dpr) / dpr, w = fine(dpr), x = on(a), top = on(y), foot = on(y + high), wide = Math.max(w, on(e) - x);
  ctx.fillRect(x, top, wide, w);
  ctx.fillRect(x, foot, wide, w);
  ctx.fillRect(x, top, w, foot - top);
  if (closed && wide > 2 * w) ctx.fillRect(x + wide - w, top, w, foot - top + w);
}

/** The basins with the lines of the hours, then the waves that ran through them: a line where one began, and as wide as it was long a veil,
 *  which is thinner where that is wide. */
function drawGround(ctx, S) {
  const { ax, u, G, over } = S, pad = PAD * u, X = ax.x0 - pad, W = ax.now - X + pad;
  for (const b of G.bands) {
    ctx.fillStyle = tone('--well');
    ctx.beginPath();
    ctx.roundRect(X, b.y0, W, b.y1 - b.y0, 0.2 * u);
    ctx.fill();
    for (const k of ax.ticks) if (k.t > ax.t0 && Math.abs(ax.x(k.t) - ax.now) > 2) { ctx.fillStyle = tone(k.day ? '--line-2' : '--line'); vertical(ctx, ax.x(k.t), b.y0, b.y1); }
  }
  ctx.fillStyle = tone('--crit');
  for (const { w, text } of S.flags) {
    if (!text && over.wave !== w) continue;                                // the small ones are only strokes in the row of the flags
    const a = ax.x(w.t), e = Math.max(a + 2, ax.x(w.t_end)), k = over.wave === w ? 2 : over.wave || over.at ? 0.5 : 1;
    for (const b of G.bands) {
      if (w.band !== null && w.band !== b.band.id) continue;
      ctx.globalAlpha = k * clamp(1 / (e - a), 0.07, 0.2);
      ctx.fillRect(a, b.y0, e - a, b.y1 - b.y0);
      ctx.globalAlpha = k * 0.3;
      ctx.fillRect(Math.round(a), b.y0, 1, b.y1 - b.y0);
    }
  }
  ctx.globalAlpha = 1;
}

function drawRuns(ctx, S, q) {
  const { ax, u, dpr, lit } = S, dot = 1 / dpr, high = Math.max(dot, q.pitch - Math.max(dot, Math.round(Math.min(0.3 * u, q.pitch * 0.22) * dpr) / dpr));
  const worded = high >= 1.3 * u, over = high < 1.6 ? 0.68 : OVER, r1 = high >= 0.8 * u ? corner(high) : 0;      // a hairline needs more colour to be seen as one
  for (const r of q.runs) {
    const a = ax.x(r.from), e = ax.x(r.until ?? S.to), mean = !lit || lit(r);
    if (e < ax.x0 - 1 || a > ax.x1) continue;
    const bright = lit ? (mean ? 1 : 0.16) : r.until === null || r.until > ax.last ? 1 : over, color = tone(r.color), w = Math.max(0.8, e - a - 0.6), cap = Math.min(3, Math.max(1.6, w));
    for (let j = 0; j < r.gpus; j++) {
      const Y = q.y + (r.row + j) * q.pitch;
      ctx.globalAlpha = bright;
      ctx.fillStyle = color;
      if (r1) { ctx.beginPath(); ctx.roundRect(a, Y, w, high, r.end ? [r1, 0, 0, r1] : r1); ctx.fill(); } else ctx.fillRect(a, Y, w, high);
      // How it ended is a mark at the end of the line, not another colour of the line.
      if (r.end) { ctx.globalAlpha = mean ? 1 : 0.3; ctx.fillStyle = tone(r.end === 'taken' ? '--crit' : '--ink'); ctx.fillRect(e - cap, Y - 0.3, cap, high + 0.6); }
    }
    if (worded) { ctx.globalAlpha = mean ? 1 : 0.4; ctx.fillStyle = bright === 1 ? inkOn(color) : tone('--ink'); words(ctx, S, r, Math.max(a, ax.x0), Math.min(e, ax.x1), q.y + r.row * q.pitch, high); }
  }
  ctx.globalAlpha = 1;
}

/** The name in a line that is high enough, and below it or behind it what became of the run. */
function words(ctx, S, r, a, e, y, high) {
  const { u } = S, room = e - a - 1.4 * u, font = (size, weight) => { ctx.font = `${weight} ${size * u}px ${tone('--font')}`; }, fits = (text) => text && ctx.measureText(text).width <= room;
  if (room < 1.4 * u) return;
  const low = high >= 3.1 * u ? S.say(r) : null;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  font(low ? 1.2 : 1.1, 600);
  const name = [r.name, r.tail].find(fits) || (room > 5 * u ? fitText(ctx, r.name, room) : null), mid = y + high / 2;
  if (name) ctx.fillText(name, a + 0.7 * u, low ? mid - 0.35 * u : mid + 0.4 * u);
  const used = low ? 0 : ctx.measureText(name || '').width + 0.8 * u;
  if (!low && name !== r.name) return;
  font(1.1, 400);
  const text = (low || S.say(r)).find((v) => ctx.measureText(v).width <= room - used);
  if (text) ctx.fillText(text, a + 0.7 * u + used, low ? mid + 1.15 * u : mid + 0.4 * u);
}

function drawWaits(ctx, S, q) {
  const { ax, u, dpr, lit } = S, high = q.pitch >= 4 ? q.pitch - Math.max(1, Math.min(0.3 * u, q.pitch * 0.2)) - fine(dpr) : q.pitch;
  for (const r of q.runs) {
    const a = Math.max(ax.x(r.from), ax.x0 - 4), e = r.until === null ? ax.now + (ax.live ? 0 : 4) : ax.x(r.until), mean = !lit || lit(r);
    if (e < ax.x0 - 1 || a > ax.x1) continue;
    ctx.fillStyle = tone(r.color);
    ctx.globalAlpha = !mean ? 0.18 : r.until !== null && !lit ? 0.6 : 0.95;
    for (let j = 0; j < r.gpus; j++) hollow(ctx, { a, e, y: q.y + (r.row + j) * q.pitch, h: high, closed: r.until !== null, dpr });
    if (high < 1.3 * u) continue;
    ctx.fillStyle = tone('--ink-2');
    words(ctx, S, r, Math.max(a, ax.x0), Math.min(e, ax.now), q.y + r.row * q.pitch, high);
  }
  ctx.globalAlpha = 1;
}

/** Out of the basin: an open square where half of such requests have started, and a line to where eight in ten have. Low rows have a
 *  short stroke for the square, high ones say when that is. What is starting stands at the present. */
function drawStarts(ctx, S, q) {
  const { ax, u, dpr, lit } = S, low = q.pitch < 0.65 * u, box = Math.min(0.9 * u, q.pitch - 2), w = fine(dpr), from = ax.now + PAD * u + 1;
  if (ax.x1 < from + 2 * u) return;
  for (const r of q.runs) {
    if (r.until !== null) continue;
    const f = S.starts(r), X = f ? Math.max(from, ax.x(f.p50)) : from, Z = f && f.p80 !== null ? Math.max(X, ax.x(f.p80)) : X, mean = !lit || lit(r), seen = f && X <= ax.x1 - box;
    const said = q.pitch >= 1.6 * u ? sayStart(ctx, S, r, { from, X, Z, box, seen, y: q.y + (r.row + 0.5) * q.pitch, bright: mean ? 1 : 0.3 }) : null;
    // Beyond the right edge: the line leads to what is said of it.
    if (!seen) { if (f && said) { ctx.fillStyle = tone('--ink-4'); ctx.fillRect(from, Math.round(q.y + (r.row + 0.5) * q.pitch), Math.max(0, said[0] - from), w); } continue; }
    for (let j = 0; j < r.gpus; j++) {
      const Y = q.y + (r.row + j) * q.pitch, mid = low ? Math.round((Y + q.pitch / 2) * dpr) / dpr : Math.round(Y + q.pitch / 2), gap = j ? null : said;
      const line = (a, b, h = w) => { for (const [l, r2] of !gap || gap[1] < a || gap[0] > b ? [[a, b]] : [[a, gap[0]], [gap[1], b]]) if (r2 > l) ctx.fillRect(l, mid, r2 - l, h); };
      ctx.fillStyle = tone(r.color);
      ctx.globalAlpha = mean ? (low ? 0.5 : 1) : 0.15;
      line(low ? X : X + box, Math.min(Z, ax.x1));
      if (low) { ctx.globalAlpha = mean ? 1 : 0.25; ctx.fillRect(X, mid - w / 2, 0.35 * u, 2 * w); continue; }
      if (Z > X + box && Z < ax.x1) ctx.fillRect(Z, mid - 0.3 * u, 1, 0.6 * u + 1);
      ctx.fillStyle = tone('--ink-4');
      line(from, X);
      ctx.strokeStyle = tone(r.color);
      ctx.lineWidth = 0.15 * u;
      ctx.strokeRect(X + 0.08 * u, mid - box / 2 + 0.08 * u, box - 0.15 * u, box - 0.15 * u);
    }
  }
  ctx.globalAlpha = 1;
}
/** When it is likely to start, in words: on the line behind the square, else before it, else behind the end of the line. → the pixels the
 *  words take on it, or null. */
function sayStart(ctx, S, r, { from, X, Z, box, seen, y, bright }) {
  const { ax, u } = S, text = S.soon(r), after = X + box + 0.5 * u;
  ctx.font = `400 ${1.1 * u}px ${tone('--font')}`;
  const wide = ctx.measureText(text).width, room = (a, b) => b - a >= wide;
  const at = !seen ? (Z > from ? ax.x1 - wide : from + 0.4 * u) : Z === X || room(after, Z - 1.2 * u) ? after : room(from + u, X - 0.5 * u) ? X - 0.5 * u - wide : room(Z + 0.6 * u, ax.x1) ? Z + 0.6 * u : null;
  if (at === null || at + wide > ax.x1 + 1) return null;
  ctx.globalAlpha = bright;
  ctx.fillStyle = tone('--ink-2');
  ctx.textAlign = 'left';
  ctx.fillText(text, at, y + 0.4 * u);
  return [at - 0.4 * u, at + wide + 0.5 * u];
}

/** The run that is pointed at, open or pointed out: a ring, and the time it waited as an outline before it. */
function drawRing(ctx, S, q, r) {
  const { ax, dpr } = S, f = r.until === null && q.queue ? S.starts(r) : null, a = ax.x(r.from), e = ax.x(r.until ?? (f ? f.p80 || f.p50 : S.to)), Y = q.y + r.row * q.pitch, high = r.gpus * q.pitch - (q.pitch > 3 ? 1 : 0);
  if (!q.queue && isNum(r.asked) && r.asked < r.from) { ctx.fillStyle = tone(r.color); hollow(ctx, { a: ax.x(r.asked), e: a, y: Y, h: Math.max(2, high - 1), dpr }); }
  ctx.strokeStyle = tone('--ink');
  ctx.lineWidth = 1.5;
  ctx.strokeRect(a - 1.4, Y - 1.6, Math.max(2, e - a) + 2, high + 2.6);
}

/** The name of a run that is pointed out, on a small plate beside its line. → where that lies, or null. */
function drawName(ctx, S, q, r) {
  const { ax, u, G } = S, a = Math.max(ax.x0, ax.x(r.from)), Y = q.y + r.row * q.pitch, high = 2 * u;
  if (q.pitch >= 1.6 * u) return null;                                     // it stands in its line
  ctx.font = `600 ${1.2 * u}px ${tone('--font')}`;
  const wide = ctx.measureText(r.name).width + 1.2 * u, x = clamp(a, ax.x0, ax.x1 - wide), y = Y - high - 0.5 * u >= 0 ? Y - high - 0.5 * u : Math.min(G.tall - high, Y + r.gpus * q.pitch + 0.5 * u);
  ctx.fillStyle = tone('--ink');
  ctx.beginPath();
  ctx.roundRect(x - 1.4, y, wide, high, 0.2 * u);
  ctx.fill();
  ctx.fillStyle = tone('--on');
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  ctx.fillText(r.name, x + 0.6 * u - 1.4, y + 1.42 * u);
  return { x, y, wide, high };
}

/* --------------------------------------------------------------- the island */

function build(host, first) {
  let p = first, trays = [], bands = [], G = null, at = null, keyed = false, wave = null, flags = [], plate = null, picked = null, drag = null, shown = null, covered = null, W = 0, due = 0;
  host.classList.add('tl');
  const top = el('div', { class: 'tl-top' }), body = el('div', { class: 'tl-body', 'data-scroll': true }), inner = el('div', { class: 'tl-in' }), names = el('ol', { class: 'tl-names' }), away = el('div', { class: 'tl-away' }), said = el('b'), hair = el('i', { class: 'tl-hair', hidden: true }, said);
  host.append(top, body, away, hair);
  body.append(inner);
  // What has the focus is the drawing without the words beside it, for a ring around both would run through the words.
  const lanes = canvas(inner, drawLanes), axis = canvas(top, drawTop), plot = el('div', { class: 'tl-plot', role: 'img', tabindex: '0' });
  inner.append(plot, names);

  const scale = () => axisOf(p, W), etaOf = (r) => p.eta.get(r.key), soon = (r) => p.sooner(r) ? -1 : etaOf(r)?.p50 ?? Infinity;
  const starts = (r) => { const f = etaOf(r); return p.sooner(r) ? { p50: p.to, p80: null } : f && isNum(f.p50) ? { p50: p.to + f.p50 * 60, p80: isNum(f.p80) ? p.to + f.p80 * 60 : null } : null; };
  const whole = () => p.t1 - p.t0 >= p.to - p.from - 1, repaint = () => { lanes.repaint(); axis.repaint(); };
  const flagsOn = (ax) => flagsOf(p.waves, { x: ax.x, from: ax.x0, to: ax.x1, most: numbersIn((p.t1 - p.t0) / 3600), letters: p.letters });

  function sort() {
    bands = p.bands.map((band) => ({ band, trays: band.trays.map((t) => ({ queue: !!t.queue, runs: t.runs, rows: t.queue ? stack(t.runs, soon) : pack(t.runs, p.to) })) }));
    trays = bands.flatMap((b) => b.trays);
    if (at) at = where(at.run.key);
  }
  const where = (key) => { for (const q of trays) for (const run of q.runs) if (run.key === key) return { q, run }; return null; };

  function fit() {
    W = host.clientWidth;
    const u = rem(1);
    top.style.setProperty('height', (p.waves.length ? 4.6 : 2.2) * u + 'px');
    G = arrange(bands, body.clientHeight, u, Math.max(1, window.devicePixelRatio || 1));
    inner.style.setProperty('width', W + 'px');
    inner.style.setProperty('height', Math.max(G.tall, body.clientHeight) + 'px');
    plot.style.setProperty('left', rem(GUTTER) - PAD * u + 'px');
    for (const node of [names, away]) node.style.setProperty('width', rem(WORDS) + 'px');
    edge();
  }
  /* Where the lanes go on below the edge of the plate they fade out. */
  const edge = () => host.classList.toggle('has-more', body.scrollTop + body.clientHeight < G.tall - 2);

  /* ------------------------------------------------------------- drawing */

  /* Which runs are meant: those of the wave or run that is pointed at, else those the page has chosen, else those of the marked name. */
  function meant() {
    if (wave) return (r) => wave.hit.has(r.key);
    const like = (o) => (r) => r === o.run || (r.name === o.run.name && r.part === o.run.part);
    const mark = p.mark && !p.lit ? where(p.mark) : null;
    return at ? like(at) : p.lit || (mark ? like(mark) : null);
  }

  function drawLanes(ctx, w, H, dpr) {
    if (!G) return;
    const ax = scale(), S = { ax, u: rem(1), dpr, G, to: p.to, lit: meant(), over: { wave, at }, flags: flagsOn(ax), starts, say: p.say, soon: p.soon };
    drawGround(ctx, S);
    ctx.save();
    ctx.beginPath();
    ctx.rect(ax.x0, 0, ax.x1 - ax.x0 + 1, H);
    ctx.clip();
    for (const q of trays) {
      if (!q.queue) { drawRuns(ctx, S, q); continue; }
      drawWaits(ctx, S, q);
      drawStarts(ctx, S, q);
    }
    const mark = p.mark && where(p.mark), open = p.open && where(p.open);
    for (const o of [mark, open, at]) if (o) drawRing(ctx, S, o.q, o.run);
    plate = mark && drawName(ctx, S, mark.q, mark.run);
    ctx.restore();
    veil(ctx, ax, 0, H);
  }

  function drawTop(ctx, w, H) {
    const ax = scale(), u = rem(1), y = H - 0.75 * u, line = H - 2.2 * u;
    flags = flagsOn(ax);
    ctx.textBaseline = 'alphabetic';
    if (p.waves.length) {
      ctx.font = `400 ${1.2 * u}px ${tone('--font')}`;
      ctx.textAlign = 'left';
      ctx.fillStyle = tone('--ink-2');
      ctx.fillText(flags.length ? '回收潮，收回我的张数' : '这段时间没碰到回收潮', flags.length ? 1.6 * u : 0, line - 0.65 * u);
      if (flags.length) inkFlags(ctx, [{ w: KEY, X: 0.55 * u, text: ' ', at: 0, wide: 0 }], { top: line, foot: () => line });
      inkFlags(ctx, flags, { top: line, foot: () => line, on: wave });
    }
    inkHours(ctx, ax, y, { covered });
    ctx.font = `400 ${1.1 * u}px ${tone('--font')}`;
    ctx.textAlign = 'right';
    ctx.fillStyle = tone('--ink-3');
    ctx.fillText(p.note(moment()), rem(WORDS), y);
    veil(ctx, ax, line, H);
  }

  /* What will be left out when the pointer lets go steps back. */
  function veil(ctx, ax, y, H) {
    if (!picked) return;
    const [a, b] = picked.map(ax.x), x0 = ax.x0 - PAD * rem(1);
    ctx.fillStyle = tone('--surface');
    ctx.globalAlpha = 0.66;
    ctx.fillRect(x0, y, a - x0, H - y);
    ctx.fillRect(b, y, ax.x1 + 1 - b, H - y);
    ctx.globalAlpha = 1;
    ctx.fillStyle = tone('--ink');
    vertical(ctx, a, y, H);
    vertical(ctx, b - 1, y, H);
  }

  /* The words beside the bands say how many cards were in use at the moment that is pointed at. They are drawn before the next frame,
   * never while the page itself is drawn. */
  const moment = () => cursor.t !== null && cursor.t <= p.to ? cursor.t : null;
  const speak = () => { if (!due) due = requestAnimationFrame(heads); };
  function heads() {
    const u = rem(1), at = moment(), from = body.scrollTop, to = from + body.clientHeight;
    due = 0;
    // A band out of sight keeps its name at the foot of the words, or a colour would have none; and so does one whose words those would cover.
    let gone = [], foot = to;
    for (;;) {
      const hidden = G.bands.filter((b) => b.y0 + 2 * u > foot || b.y1 - 2 * u < from);
      if (hidden.length === gone.length) break;
      gone = hidden;
      foot = to - (2 * gone.length + 0.6) * u;
    }
    const lines = (b) => Math.max(1, Math.floor((Math.min(b.y1, foot) - Math.max(b.y0, from) + 0.1 * u) / (1.75 * u)));
    render(names, G.bands.map((b) => h('li', { key: b.band.id, style: { top: b.y0 + 'px', height: b.y1 - b.y0 + 'px' } }, p.head(b.band, { lines: lines(b), at }))));
    render(away, gone.map((b) => p.brief(b.band, { at, way: b.y0 > from ? 'down' : 'up', go: (e) => bring(b, e.detail === 0) })));
  }
  /* The button that leads to a band is gone when that is in sight: from the keyboard the name of the band gets the focus. */
  function bring(b, keys) {
    const from = body.scrollTop, to = Math.min(b.y0, inner.offsetHeight - body.clientHeight), i = G.bands.indexOf(b);
    animate(260, (k) => { body.scrollTop = from + (to - from) * k; }, () => { if (keys) names.children[i]?.querySelector('button')?.focus({ preventScroll: true }); });
  }

  /* The line of the moment that is pointed at, here or in another chart of the page, with its time in the row of the hours. */
  function follow(t) {
    const ax = scale(), on = t !== null && t >= p.t0 && t <= Math.min(p.to, ax.last) && !picked;
    hair.hidden = !on;
    if (on) {
      hair.style.setProperty('top', top.offsetHeight - rem(2.1) + 'px');
      hair.style.setProperty('height', rem(2.1) + Math.min(body.clientHeight, G.tall - body.scrollTop) + 'px');
    }
    covered = on ? placeTime(hair, said, t, ax.x(t), ax, W) : null;
    axis.repaint();
    speak();
  }

  /* ------------------------------------------------------ what is pointed at */

  function find(X, Y) {
    const q = trays.find((o) => Y >= o.y - 3 && Y <= o.y + o.h + 3), ax = scale(), t = ax.t(X), slack = 5 * (ax.t(1) - ax.t(0));
    const during = (o, r) => { const f = o.queue && r.until === null ? starts(r) : null; return t >= r.from - slack && t <= (r.until ?? (f ? f.p80 || f.p50 + 10 * slack : p.to)) + slack; };
    // A run that is pointed out is found at its ring and at its name, whatever lies beside it.
    const mark = p.mark && where(p.mark);
    if (mark) {
      const y = mark.q.y + mark.run.row * mark.q.pitch, over = Y >= y - 4 && Y <= y + mark.run.gpus * mark.q.pitch + 4 && during(mark.q, mark.run);
      if (over || (plate && X >= plate.x && X <= plate.x + plate.wide && Y >= plate.y && Y <= plate.y + plate.high)) return mark;
    }
    if (!q) return null;
    let run = null, off = 8;                                               // thin lines are hard to hit: the nearest within 8 pixels
    for (const r of q.runs) {
      if (!during(q, r)) continue;
      const d = Math.max(0, Math.abs(Y - q.y - (r.row + r.gpus / 2) * q.pitch) - r.gpus * q.pitch / 2);
      if (d < off) { off = d; run = r; }
    }
    return run && { q, run };
  }
  function point(next, flag, keys = false) {
    keyed = keys;
    if ((at && next ? at.run === next.run : at === next) && wave === flag) return;
    at = next;
    wave = flag;
    repaint();
  }
  const tell = (e, content) => { if (content) showTip(host, e.clientX, e.clientY, content); else hideTip(host); };
  const past = (X) => { const ax = scale(); return X >= ax.x0 - 2 && X <= ax.x1 + 2 ? Math.max(p.t0, ax.t(X)) : null; };
  function overLanes(X, Y, e) {
    const t = past(X), next = t === null ? null : find(X, Y);
    point(next, null);
    setCursor(t !== null && t <= p.to ? t : null, host);
    tell(e, next && p.tip(next.run));
    lanes.node.style.setProperty('cursor', next ? 'pointer' : t === null ? 'default' : whole() ? 'crosshair' : 'grab');
  }
  function overTop(X, Y, e) {
    const t = past(X), flag = t !== null && p.waves.length && Y < axis.height - rem(2.2) + 4 ? flagAt(flags, X) : null;
    point(null, flag ? flag.w : null);
    setCursor(t === null || t > p.to ? null : flag ? flag.w.t : t, host);
    tell(e, flag && p.waveTip(flag.w));
    axis.node.style.setProperty('cursor', flag ? 'pointer' : t === null ? 'default' : 'crosshair');
  }
  function clear() {
    point(null, null);
    hideTip(host);
    if (cursor.from === host) setCursor(null, null);
  }

  /* ------------------------------------------------------- moving the window */

  function move(a, b, smooth) {
    const span = clamp(b - a, SHORTEST, p.to - p.from), from = clamp(a, p.from, p.to - span);
    if (Math.abs(from - p.t0) >= 0.5 || Math.abs(from + span - p.t1) >= 0.5) p.onWindow(from, from + span, !!smooth);
  }
  function zoom(t, factor, smooth) {
    const mid = clamp(t, p.t0, p.t1), k = (mid - p.t0) / (p.t1 - p.t0), span = Math.max(SHORTEST, (p.t1 - p.t0) * factor);
    move(mid - span * k, mid + span * (1 - k), smooth);
  }
  const scrolls = (from) => { for (let n = from; n; n = n.parentElement) if (n.scrollHeight > n.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(n).overflowY)) return true; return false; };

  /* Both parts of the drawing are held and moved in the same way. Pulling along the hours takes out a piece of the time, and so does
   * pulling anywhere while there is nothing to move. */
  function handle(cv, over, hours) {
    const node = cv.node;
    node.addEventListener('wheel', (e) => {
      const upright = Math.abs(e.deltaY) > Math.abs(e.deltaX), pinch = e.ctrlKey || e.metaKey, ax = scale();
      if (upright && !pinch && scrolls(node.parentElement)) return;        // where something scrolls the wheel is for that
      e.preventDefault();
      if (pinch || upright) zoom(ax.t(e.clientX - node.getBoundingClientRect().left), Math.exp(clamp(e.deltaY, -120, 120) * (pinch ? 0.01 : 0.0022)));
      else { const d = e.deltaX * (ax.t(1) - ax.t(0)); move(p.t0 + d, p.t1 + d); }
      hideTip(host);
    }, { passive: false });
    node.addEventListener('pointerdown', (e) => {
      const left = node.getBoundingClientRect().left;
      if (e.button !== 0 || past(e.clientX - left) === null) return;
      e.preventDefault();
      plot.focus({ preventScroll: true });
      drag = { x: e.clientX, left, t0: p.t0, t1: p.t1, ax: scale(), moved: false, pick: hours || whole() };
      node.setPointerCapture(e.pointerId);
    });
    const drop = () => { const d = drag, s = picked; picked = null; setTimeout(() => { if (drag === d) drag = null; }, 0); if (s) { clear(); follow(null); } return s; };
    node.addEventListener('pointerup', () => { const s = drop(); if (s && s[1] - s[0] > 0) move(...atLeast(...s), true); });
    node.addEventListener('pointercancel', drop);
    node.addEventListener('dblclick', (e) => { if (!at && !wave) zoom(scale().t(e.clientX - node.getBoundingClientRect().left), e.shiftKey ? 2 : 0.5, true); });
    pointer(node, {
      move(X, Y, e) {
        if (!G) return;
        if (!drag || (!drag.moved && Math.abs(e.clientX - drag.x) <= 3)) { over(X, Y, e); return; }
        drag.moved = true;
        clear();
        if (drag.pick) {
          picked = [drag.x, e.clientX].map((x) => clamp(drag.ax.t(x - drag.left), p.t0, Math.min(p.t1, p.to))).sort((x, y) => x - y);
          tell(e, p.spanTip(...picked));
          repaint();
          return;
        }
        const d = (drag.x - e.clientX) * (drag.ax.t(1) - drag.ax.t(0));
        node.style.setProperty('cursor', 'grabbing');
        move(drag.t0 + d, drag.t1 + d);
      },
      leave() { if (!drag) clear(); },
      click() {
        if (drag && drag.moved) return;
        const w = wave, r = at && at.run;
        clear();
        if (w) p.onWave(w); else if (r) p.onPick(r.key);
      },
    });
  }
  handle(lanes, overLanes, false);
  handle(axis, overTop, true);

  /* The keyboard: left and right move the window, up and down go from run to run, Enter opens one. Above the first run stand the waves. */
  function step(way) {
    const runs = trays.flatMap((q) => q.runs.filter((r) => r.from <= p.t1 && (r.until ?? p.to) >= p.t0 && (!p.lit || p.lit(r))).sort((a, b) => a.row - b.row || a.from - b.from).map((run) => ({ q, run }))), list = [...flags, ...runs];
    if (!list.length) return;
    const here = at ? list.findIndex((o) => o.run && o.run === at.run) : wave ? flags.findIndex((f) => f.w === wave) : -1, i = here >= 0 ? here + way : way > 0 ? flags.length : list.length - 1, next = list[clamp(i, 0, list.length - 1)];
    if (next.w) { const top = axis.node.getBoundingClientRect(); point(null, next.w, true); setCursor(next.w.t, host); tell({ clientX: top.left + next.X, clientY: top.top + 12 }, p.waveTip(next.w)); return; }
    const ax = scale(), Y = next.q.y + (next.run.row + next.run.gpus / 2) * next.q.pitch;
    point(next, null, true);
    reveal(next);
    const box = lanes.node.getBoundingClientRect();
    tell({ clientX: box.left + clamp((ax.x(next.run.from) + ax.x(next.run.until ?? p.to)) / 2, ax.x0, ax.x1), clientY: box.top + Y }, p.tip(next.run));
  }
  function reveal({ q, run }) {
    const y = q.y + run.row * q.pitch, high = run.gpus * q.pitch, room = rem(3);
    if (y - room < body.scrollTop) body.scrollTop = Math.max(0, y - room);
    else if (y + high + room > body.scrollTop + body.clientHeight) body.scrollTop = y + high + room - body.clientHeight;
  }
  plot.addEventListener('keydown', (e) => {
    const span = p.t1 - p.t0, mid = (p.t0 + p.t1) / 2;
    // Escape leaves a run that was reached with the keys; one that only lies below the pointer keeps nobody from the last choice.
    if (e.key === 'Escape') { if (!picked && !((at || wave) && keyed)) return; drag = null; picked = null; clear(); follow(null); }
    else if (e.key === 'ArrowLeft') move(p.t0 - span / 4, p.t1 - span / 4, true);
    else if (e.key === 'ArrowRight') move(p.t0 + span / 4, p.t1 + span / 4, true);
    else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') step(e.key === 'ArrowUp' ? -1 : 1);
    else if (e.key === 'Enter' && at) { const { key } = at.run; clear(); p.onPick(key); }
    else if (e.key === 'Enter' && wave && keyed) { const w = wave; clear(); p.onWave(w); }
    else if (e.key === '+' || e.key === '=') zoom(mid, 0.5, true);
    else if (e.key === '-') zoom(mid, 2, true);
    else if (e.key === '0') move(p.from, p.to, true);
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  plot.addEventListener('blur', clear);

  /* A run that the address points out is brought into view once, when it is found. */
  function seek() {
    if (p.mark === shown) return;
    const o = p.mark ? where(p.mark) : null;
    if (o) reveal(o);
    if (o || !p.mark) shown = p.mark;
  }
  function settle() { fit(); follow(cursor.t); lanes.repaint(); seek(); }
  const off = onCursor(follow), ro = new ResizeObserver(settle);
  plot.setAttribute('aria-label', p.label);
  sort();
  settle();
  ro.observe(host);
  body.addEventListener('scroll', () => { edge(); follow(cursor.t); }, { passive: true });
  return {
    update(next) {
      const old = p;
      p = next;
      if (p.label !== old.label) plot.setAttribute('aria-label', p.label);
      if (p.bands !== old.bands || p.eta !== old.eta || p.waves !== old.waves) { sort(); fit(); }
      seek();
      follow(cursor.t);
      lanes.repaint();
    },
    destroy() { off(); ro.disconnect(); if (due) cancelAnimationFrame(due); lanes.destroy(); axis.destroy(); hideTip(host); if (cursor.from === host) setCursor(null, null); },
  };
}

export const Gantt = island({ create: build });
