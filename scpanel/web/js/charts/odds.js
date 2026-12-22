/* What becomes of a job on a cluster: ten requests for it, a row each, and above them the job, as long as its work takes. How jobs
 * end there is worked out in core/advice.js.
 *
 * The drawings stand on the same columns of half an hour. All requests start at the same place, so the end of the job is one
 * line through all clusters, and the rows that reach it are the jobs that get through in one go.
 *   h(JobStrip, {label, text, lead, job, cards, onJob(columns)})
 *     The job as cells, a line for every card, below the hours. Its end is a slider, and the grip says how long it is.
 *   h(OddsChart, {label, lead, job, wait, once, known, best, few, tip: (column) => content, onJob(columns), onRows(n)})
 *     Outlines while a request waits, cells while its card is there, a red triangle where it is taken back. The cells that a job takes
 *     which gets through are the bright ones. A row is a tenth of the requests, or a twentieth where there is room for twenty: onRows says so.
 *   leadOf([wait, …])       columns left of the start: enough for the waits of all clusters, but for the few that are far longer
 *   h(WaitChart, {label, wait, scale, best, tip: (column) => content})
 *     Where nothing is known of the time after the start: ten requests made now, the first that starts on top, below the hours.
 *   scaleOf([wait, …])      the columns for these: {step: minutes a column, group: columns between two of the wider gaps, span}
 *   stillOf(wait)           the share of requests that still wait, by minutes
 * wait: {p20, p50, p80, p90} in minutes, those that are known. once: the share of cards still there after every column, known: the
 * columns that were ever observed; the basin is empty beyond them, and says so. best: the cluster the job should go to. few: the record is thin,
 * so its rows are paler.
 */

import { SPAN, waits } from '../core/advice.js';
import { island } from '../core/dom.js';
import { clamp } from '../core/format.js';
import { unit } from '../core/size.js';
import { canvas, hideTip, pointer, showTip, tone } from './core.js';
import { basin, outline, tile } from './tile.js';

const GROUP = 12, FIVE = 5;              // columns and rows between two of the wider gaps, which help to count
const LEAST = 5, MOST = 10;              // columns left of the start
const TEN = 10;

/* ------------------------------------------------------------------- the rows */

export const stillOf = (wait) => waits([[wait.p20, 0.8], [wait.p50, 0.5], [wait.p80, 0.2], [wait.p90, 0.1]]);

/** How many whole columns of `step` minutes the requests of `rows` rows wait: the first tenth of them, the second one, and so on. */
function waited(wait, rows, step = 30) {
  const still = stillOf(wait);
  return Array.from({ length: rows }, (_, k) => {
    let lo = 0, hi = 7 * 1440;
    while (hi - lo > 1) { const m = (lo + hi) / 2; if (1 - still(m) < (k + 0.5) / rows) lo = m; else hi = m; }
    return Math.round(lo / step);
  });
}

export const leadOf = (list) => clamp(Math.max(...list.map((wait) => waited(wait, TEN)[TEN - 1])), LEAST, MOST);

/** Some requests as the record has them: [{wait, life}] in whole columns, the one whose card stays longest first. So the share of rows
 *  that reach a column is the share of cards left then. A long wait does not make a long life, so the waits are dealt out over the rows. */
function sample({ wait, once }, rows) {
  const order = Array.from({ length: rows }, (_, k) => k).sort((a, b) => (a + 1) * 0.618034 % 1 - (b + 1) * 0.618034 % 1), long = [];
  waited(wait, rows).forEach((w, i) => { long[order[i]] = w; });
  return long.map((w, k) => { let c = 0; while (c < SPAN && once[c + 1] > (k + 0.5) / rows) c++; return { wait: w, life: c }; });
}

/* ------------------------------------------------------------------ the columns */

const HALVES = { step: 30, group: GROUP, span: SPAN };

/** Where the columns stand in a basin `W` wide: `lead` before the start, `span` after it. All of them are equally wide in the pixels of
 *  the screen; what is left over lies at the far end of the waiting, or in the wider gaps where there is no waiting. */
function columns(W, dpr, lead, { step, group, span } = HALVES) {
  const u = unit(), px = (v) => Math.round(v * dpr) / dpr, pad = px(4 * u), before = Math.ceil(lead / group), rifts = before + span / group - 1, least = px(4 * u);
  const w = Math.floor((W - 2 * pad - rifts * least) / (lead + span) * dpr) / dpr, gap = Math.max(1, px(Math.min(w * 0.17, 4 * u))), over = W - 2 * pad - rifts * least - (lead + span) * w + gap;
  const rift = lead || !rifts ? least : least + Math.floor(over / rifts * dpr) / dpr, from = pad + (lead ? over : 0);
  const x = (c) => from + (c + lead) * w + (Math.floor(c / group) + before) * rift;
  const end = (c) => x(c - 1) + w - gap / 2 + (c % group || c === span ? 0 : rift / 2);
  return { x, w, gap, pad, end, wide: w - gap, px, dpr, step, group, span,
    column(X) { let c = -lead; while (c < span - 1 && x(c + 1) <= X) c++; return c; },
    nearest(X) { let c = 1; while (c < span && (end(c) + end(c + 1)) / 2 < X) c++; return c; } };
}

/** Where `n` rows stand between `top` and `bottom`: equally high in the pixels of the screen too, in the middle, in groups of five. */
function rowsIn(g, top, bottom, n) {
  const split = g.px(3 * unit()), splits = (n / FIVE - 1) * split, each = Math.floor((bottom - top - splits) / n * g.dpr) / g.dpr, gap = Math.max(1, Math.min(g.gap, g.px(each * 0.17)));
  const from = g.px((top + bottom - n * each - splits + gap) / 2);
  return { high: each - gap, y: (k) => from + k * each + Math.floor(k / FIVE) * split };
}

/** The hours above the gaps they stand for, the last one with the unit, where `free(from, to)` says that there is room. */
function hourNames(ctx, g, first, y, free = () => true) {
  ctx.font = `500 ${11 * unit()}px ${tone('--font')}`;
  ctx.fillStyle = tone('--ink-3');
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  for (let c = 0; c <= g.span; c += g.group) {
    const last = c === g.span, text = c ? c * g.step / 60 + (last ? ' 小时' : '') : first, w = ctx.measureText(text).width, x = !c ? g.x(0) : last ? g.x(c - 1) + g.wide - w : g.end(c) - w / 2;
    if (free(x, x + w)) ctx.fillText(text, x, y);
  }
}

/** The end of the job follows the pointer from where it is taken hold of; may(X) says where that is possible. */
function draggable(node, { may, to }) {
  let held = false;
  const at = (e) => e.clientX - node.getBoundingClientRect().left;
  node.addEventListener('pointerdown', (e) => { if (e.button !== 0 || !may(at(e))) return; held = true; node.setPointerCapture(e.pointerId); to(at(e)); });
  node.addEventListener('pointermove', (e) => { if (held) to(at(e)); });
  for (const name of ['pointerup', 'pointercancel']) node.addEventListener(name, () => { held = false; });
  return () => held;
}

/* ------------------------------------------------- what the clusters have in common */

const charts = new Set();
let over = null;                          // the column that is pointed at, the same for all clusters
function point(c) { if (c === over) return; over = c; for (const repaint of charts) repaint(); }

/** A basin with columns that can be pointed at, with the pointer or with the keys. now(): what it shows, {g, from, start, tip}: the
 *  columns, the first of them, and the one where the keys begin. */
function basinOf(host, draw, now) {
  const cv = canvas(host, draw), { node } = cv, leave = () => { point(null); hideTip(host); };
  node.setAttribute('role', 'img');
  node.setAttribute('tabindex', '0');
  node.removeAttribute('aria-hidden');
  charts.add(cv.repaint);
  const tell = (c, x, y) => { const { from, tip } = now(); point(Math.max(from, c)); showTip(host, x, y, tip(c)); };
  node.addEventListener('blur', leave);
  node.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && over !== null) { e.stopPropagation(); leave(); return; }
    const { g, from, start } = now(), at = over ?? start, to = g && { ArrowLeft: at - 1, ArrowRight: at + 1, Home: from, End: g.span - 1 }[e.key];
    if (to === undefined || !g) return;
    e.preventDefault();
    const c = clamp(to, from, g.span - 1), b = node.getBoundingClientRect();
    tell(c, b.left + g.x(c) + g.w, b.top + b.height / 2);
  });
  return { node, leave, tell, repaint: cv.repaint, destroy() { charts.delete(cv.repaint); leave(); cv.destroy(); } };
}

/** The columns from `a` to `b` as the ones that are pointed at. */
function pointed(ctx, g, a, b, H) {
  ctx.fillStyle = tone('--pick-soft');
  ctx.fillRect(g.x(a) - g.gap, 0, g.x(b) + g.w - g.x(a) + g.gap, H);
}

/* ----------------------------------------------------------------- the requests */

function buildOdds(host, first) {
  let p = first, g = null, rows = 0, list = null, from = null;
  const c = basinOf(host, draw, () => ({ g, from: -1, start: p.job, tip: p.tip })), name = () => c.node.setAttribute('aria-label', p.label);

  function draw(ctx, W, H, dpr) {
    g = columns(W, dpr, p.lead);
    const n = H > 15 * g.w ? 2 * TEN : TEN;
    if (n !== rows) p.onRows(n);
    if (n !== rows || p.wait !== from) { rows = n; from = p.wait; list = sample(p, n); }
    const u = unit(), r = rowsIn(g, g.pad, H - g.pad, rows), hollow = tone('--ink-4'), left = tone('--line-2'), red = tone('--crit'), bright = tone(p.best ? '--m4' : '--m3'), dim = tone(p.best ? '--m2' : '--m1'), ink = p.few ? 0.55 : 1;
    basin(ctx, 0, 0, W, H);
    if (over !== null) pointed(ctx, g, over < 0 ? -p.lead : over, over, H);
    list.forEach(({ wait, life }, k) => {
      const y = r.y(k), through = life >= p.job;
      for (let i = -Math.min(wait, p.lead); i < Math.min(life + 1, SPAN); i++) {
        const x = g.x(i);
        // What waits longer than the basin is wide goes on beyond its edge.
        ctx.globalAlpha = ink * (i === -p.lead && wait > p.lead ? 0.45 : 1);
        if (i < 0) outline(ctx, x, y, g.wide, r.high, hollow, 1);
        else if (i === life) taken(ctx, x, y, g.wide, r.high, left, red);
        else if (i < p.known) tile(ctx, x, y, g.wide, r.high, through && i < p.job ? bright : dim);
      }
    });
    ctx.globalAlpha = 1;
    if (p.known < SPAN) noRecord(ctx, r, W, u);
    ctx.fillStyle = tone('--ink');
    ctx.fillRect(g.px(g.end(p.job) - u), 0, 2 * u, H);
  }

  /** No card has run longer than the record goes. The words stand beside the rows that end with it, or below them where that is too narrow, and
   *  never under the end of the job. */
  function noRecord(ctx, r, W, u) {
    const text = '没有更长的记录', pitch = r.y(1) - r.y(0), ends = list.filter((x) => x.life >= p.known).length, below = Math.ceil(14 * u / pitch), job = g.end(p.job), air = 9 * u;
    ctx.font = `500 ${11 * u}px ${tone('--font')}`;
    const w = ctx.measureText(text).width, right = W - g.pad - 5 * u;
    const free = (from, to) => [[from, Math.min(to, job - air)], [Math.max(from, job + air), to]].filter(([a, b]) => b - a >= w), under = list.slice(ends, ends + below);
    const [beside] = ends ? free(g.end(p.known) + air, right) : [], [low] = under.length === below ? free(g.end(Math.min(SPAN, under[0].life + 1)) + air, right).reverse() : [];
    if (!beside && !low) return;
    const first = beside ? 0 : ends, last = beside ? ends - 1 : ends + below - 1;
    ctx.fillStyle = tone('--ink-3');
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, beside ? beside[0] : low[1] - w, (r.y(first) + r.y(last) + r.high) / 2);
  }

  const near = (X) => g && Math.abs(X - g.end(p.job)) < 7 * unit(), held = draggable(c.node, { may: near, to: (X) => p.onJob(g.nearest(X)) });
  pointer(c.node, { leave: c.leave, move(X, Y, e) {
    c.node.style.setProperty('cursor', held() || near(X) ? 'ew-resize' : 'default');
    if (held()) c.leave(); else if (g) c.tell(g.column(X), e.clientX, e.clientY);
  } });
  name();
  return { update(next) { if (next === p) return; p = next; name(); c.repaint(); }, destroy: c.destroy };
}
export const OddsChart = island({ create: buildOdds });

/** An empty place with a red triangle. */
function taken(ctx, x, y, w, h, line, red) {
  const s = Math.min(w, h) * 0.3, X = x + w / 2, Y = y + h / 2;
  outline(ctx, x, y, w, h, line, 1);
  ctx.fillStyle = red;
  ctx.beginPath();
  ctx.moveTo(X - s, Y - s * 0.6);
  ctx.lineTo(X + s, Y - s * 0.6);
  ctx.lineTo(X, Y + s * 0.8);
  ctx.fill();
}

/* --------------------------------------------------------------- the waits alone */

const STEPS = [[5, 12], [10, 6], [15, 4], [30, 4], [60, 6], [120, 12]];    // minutes a column, and columns in a group
const FINE = 36;                          // more columns would be too narrow to be counted

export function scaleOf(list) {
  const longest = Math.max(...list.map((wait) => waited(wait, TEN, 1)[TEN - 1])), [step, group] = STEPS.find(([each]) => longest / each < FINE) || STEPS[STEPS.length - 1];
  // The column in which the last request starts has to be there too.
  return { step, group, span: Math.ceil((Math.round(longest / step) + 1) / group) * group };
}

function buildWaits(host, first) {
  let p = first, g = null;
  const c = basinOf(host, draw, () => ({ g, from: 0, start: -1, tip: p.tip })), name = () => c.node.setAttribute('aria-label', p.label);

  function draw(ctx, W, H, dpr) {
    g = columns(W, dpr, 0, p.scale);
    const u = unit(), top = 22 * u, r = rowsIn(g, top, H - g.pad, TEN), hollow = tone(p.best ? '--ink-3' : '--ink-4'), full = tone(p.best ? '--m4' : '--m3');
    basin(ctx, 0, 0, W, H);
    if (over !== null) pointed(ctx, g, over, over, H);
    ctx.fillStyle = tone('--line');
    for (let i = g.group; i < g.span; i += g.group) ctx.fillRect(g.px(g.end(i) - 0.5), top, 1, H - top);
    hourNames(ctx, g, '现在', 15 * u);
    waited(p.wait, TEN, g.step).forEach((n, k) => {
      for (let i = 0; i < Math.min(n, g.span); i++) outline(ctx, g.x(i), r.y(k), g.wide, r.high, hollow, 1);
      if (n < g.span) tile(ctx, g.x(n), r.y(k), g.wide, r.high, full);
    });
  }

  pointer(c.node, { leave: c.leave, move(X, Y, e) { if (g) c.tell(g.column(X), e.clientX, e.clientY); } });
  name();
  return { update(next) { if (next === p) return; p = next; name(); c.repaint(); }, destroy: c.destroy };
}
export const WaitChart = island({ create: buildWaits });

/* ---------------------------------------------------------------------- the job */

const GRIP = 18;                          // units: wide enough to be seen and taken hold of

function buildJob(host, first) {
  let p = first, g = null, hot = false;
  host.classList.add('job');
  host.tabIndex = 0;
  host.setAttribute('role', 'slider');
  host.setAttribute('aria-valuemin', 0.5);
  host.setAttribute('aria-valuemax', SPAN / 2);
  const cv = canvas(host, draw);

  function draw(ctx, W, H, dpr) {
    g = columns(W, dpr, p.lead);
    const u = unit(), out = g.px(3 * u), top = g.px(19 * u), high = H - top - out, from = g.x(0) - g.pad, lines = Math.min(8, p.cards);
    host.style.setProperty('--from', from + 'px');       // the ring of the focus begins with the strip
    basin(ctx, from, top, W - from, high);
    const each = Math.floor((high - 2 * g.pad + 1) / lines * dpr) / dpr, gap = lines > 1 ? 1 : 0, lit = tone('--m4'), rest = tone('--m0');
    for (let k = 0; k < lines; k++) for (let c = 0; c < SPAN; c++) tile(ctx, g.x(c), top + g.pad + k * each, g.wide, each - gap - (gap ? 0 : 1), c < p.job ? lit : rest);
    grip(ctx, clamp(g.px(g.end(p.job) - GRIP / 2 * u), 0, W - GRIP * u), top - out, H - top + out, u);
    length(ctx, u, W);
  }

  /** A handle that stands out of the strip, with the two ways it can go. */
  function grip(ctx, x, y, h, u) {
    const w = GRIP * u, mid = y + h / 2, step = (hot ? 5 : 4) * u;
    ctx.fillStyle = tone('--surface');
    ctx.beginPath(); ctx.roundRect(x - 1.5 * u, y - 1.5 * u, w + 3 * u, h + 1.5 * u, 4 * u); ctx.fill();
    ctx.fillStyle = tone('--ink');
    ctx.beginPath(); ctx.roundRect(x, y, w, h, 3 * u); ctx.fill();
    ctx.strokeStyle = tone('--surface');
    ctx.lineWidth = 1.6 * u;
    ctx.lineCap = ctx.lineJoin = 'round';
    for (const way of [-1, 1]) {
      const X = x + w / 2 + way * step;
      ctx.beginPath(); ctx.moveTo(X - way * 2.4 * u, mid - 3.6 * u); ctx.lineTo(X + way * 0.6 * u, mid); ctx.lineTo(X - way * 2.4 * u, mid + 3.6 * u); ctx.stroke();
    }
  }

  /** The length above the grip, and the hours where they are not in its way. */
  function length(ctx, u, W) {
    const y = 11 * u;
    ctx.font = `640 ${12 * u}px ${tone('--font')}`;
    const half = ctx.measureText(p.text).width / 2, at = clamp(g.end(p.job), g.x(0) + half, W - g.pad - half), room = 8 * u;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = tone('--ink');
    ctx.fillText(p.text, at, y);
    hourNames(ctx, g, '开跑', y, (from, to) => to < at - half - room || from > at + half + room);
  }

  // Kept here as well: the next key may come before the page has been drawn with the new length.
  const to = (c) => { if (c !== p.job) { p = Object.assign({}, p, { job: c }); p.onJob(c); } };
  const warm = (on) => { if (hot !== on) { hot = on; cv.repaint(); } };
  draggable(host, { may: () => !!g, to: (X) => to(g.nearest(X)) });
  host.addEventListener('pointerenter', () => warm(true));
  host.addEventListener('pointerleave', () => warm(false));
  host.addEventListener('keydown', (e) => {
    const next = { ArrowLeft: p.job - 1, ArrowDown: p.job - 1, ArrowRight: p.job + 1, ArrowUp: p.job + 1, PageDown: p.job - GROUP, PageUp: p.job + GROUP, Home: 1, End: SPAN }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    to(clamp(next, 1, SPAN));
  });
  function name() {
    host.setAttribute('aria-label', p.label);
    host.setAttribute('aria-valuenow', p.job / 2);
    host.setAttribute('aria-valuetext', p.text);
  }
  name();
  return { update(next) { if (next === p) return; p = next; name(); cv.repaint(); }, destroy() { cv.destroy(); } };
}
export const JobStrip = island({ create: buildJob });
