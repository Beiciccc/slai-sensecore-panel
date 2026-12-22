/* The last day as one picture, to be read from five metres: a plate with a channel for every project. From the left its cards of
 * the day run as threads towards the present, in the middle every card in use is a cell, and on the right the requests that
 * wait stand as outlines at the time they will probably start. Those of which nobody can say when have a field of their own, behind
 * all others.
 *
 * h(Pulse, {
 *   label, t: the present, span: the seconds of the past that are known, near: those of them that 现在 and 接下来 show,
 *   layers: [{id, name, color, figure, note: what stands behind the name,
 *             threads: [{key, name, from, to (null: still running), gpus, end: 'taken' | 'failed' | null}],
 *             cards: [{key, run, name, v: 0…1 or null, state: 'ok' | 'new' | 'idle' | 'stall' | 'none',
 *                      text, word, brief: the figure of a large cell, what it is, and that of a smaller one,
 *                      course: {from, step, v: [0…1 or null]} or null}],
 *             lost: [{key, run, name}],                       taken a short while ago, the newest first
 *             queue: [{key, name, gpus, at: when it probably starts, or null}]}],
 *   few: whether so few requests wait that each stands exactly at its time, and says which it is,
 *   ramp: ['--u', 4],                             the colours of the cells, as cards() gives them
 *   waves: [{key, t, n: cards of mine}],
 *   scene: 'now' | 'day' | 'next',                which part of the picture gets the most room
 *   notes: {day, now, next},                      what stands above each part, made with h(), the last one below it where many wait
 *   fate: (run) => 'taken' | 'failed' | 'done',   how a run ended whose cells are gone
 *   tip: ('card' | 'lost' | 'thread' | 'queue' | 'wave', key) => content,
 *   onLoss(n): so many cards were just taken back
 * })
 * There is at least one layer, and `layers` has to stay the same object while nothing in it changes.
 *
 * A thread is as thick as a cell is high, divided by the cells in a row. So the threads that are still running arrive in
 * exactly the height of the cells they become, the oldest at the bottom, whatever the scene makes of the cells. The scenes are
 * movements of one camera: the picture itself stays the same.
 */

import { classes, el, island, render, svgEl } from '../core/dom.js';
import { clamp, isNum, spanSec, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { alpha, animate, calm, canvas, hideTip, ramp, showTip, themeVersion, timeTicks, tone } from './core.js';
import { flagsOf } from './flags.js';
import { GONE, PAUSE, RING, START } from './tile.js';
import { inkOn } from './wall.js';

const TYPE = 36;                            // the size of all text, in units: nothing smaller is read from five metres
const APART = 240;                          // seconds between two threads in one row
const RED = 1600;                           // milliseconds a card that was taken back stays in its place, red
const LOW = 1 / 3;                          // a lane that only has a past is so high, compared with one that has a card
const TWO = 96;                             // units: a lane of this height has room for two lines,
const ROOM = 440;                           // and a past of this width for its hours,
const SOON = 130;                           // as the future has when it is so far from the present to the last start
const UNSURE = '说不准';

/* Down to a whole pixel of the screen: the edges of the cells are sharp then, and the gaps between them equal. */
const pixel = () => 1 / (window.devicePixelRatio || 1), whole = (v) => Math.floor(v / pixel() + 0.01) * pixel();
const gpus = (q) => q.gpus;

/** Rows for the threads of a layer, looking back from the present: each takes the lowest one that was free. Returns the rows used. */
function stack(threads) {
  const since = [], end = (r) => r.to === null ? Infinity : r.to;
  for (const r of threads.slice().sort((a, b) => end(b) - end(a) || a.from - b.from || (a.key < b.key ? -1 : 1))) {
    const fits = (row) => { for (let i = 0; i < r.gpus; i++) if (since[row + i] !== undefined && end(r) + APART > since[row + i]) return false; return true; };
    let row = 0;
    while (!fits(row)) row++;
    r.row = row;
    for (let i = 0; i < r.gpus; i++) since[row + i] = r.from;
  }
  return since.length;
}

/**
 * How high the layers are, and the columns of the wall, the same in all of them: {cols, wide, high: a cell with its gap, low: the
 * height of a thread that is over as a share of one that still runs, rows: the height of each layer in cells}. A handful of cards
 * have a lane each: its past, and the card at the end of it, as wide as its name needs (`says`: of a lane of this height) where there is
 * room for that. More of them stand in rows, as large as the height allows at the number of columns that brings the wall nearest to the
 * wanted width. What is over takes no more room than its threads need to be seen. `now`: the columns there are, which stay as long as
 * others would not be much better.
 */
function arrange(layers, room, wanted, u, says, now) {
  const own = layers.map((l) => l.cards.length + l.lost.length), least = layers.map((l, i) => own[i] ? 1 : l.queue.length ? 0.7 : LOW), over = (l) => Math.max(0, l.deep - l.cards.length);
  // A long day of a handful of cards takes no more room than they do.
  const slim = Math.min(LOW, 0.4 * sum(layers, (l) => l.cards.length) / Math.max(1, sum(layers, over)) || LOW);
  const deep = (l, low) => l.cards.length + over(l) * low, lanes = layers.map((l, i) => Math.max(least[i], deep(l, slim))), lane = Math.min(300 * u, room / sum(lanes));
  if (lane >= 56 * u) {
    const most = Math.min(520 * u, wanted), plain = clamp(lane * 2.45, Math.min(230 * u, most), Math.min(420 * u, most));
    return { cols: 1, wide: says(lane) <= most ? Math.max(plain, says(lane)) : plain, high: lane, low: slim, rows: lanes };
  }
  const rows = (cols, low) => layers.map((l, i) => Math.max(cols < 8 ? least[i] : 1, Math.ceil(own[i] / cols), deep(l, low) / cols));
  let best = null;
  for (let cols = 2; cols <= Math.max(2, ...own); cols++) for (const share of [1, 2 / 3, 1 / 2, LOW]) {
    // All threads that run are equally many pixels thick, and so are all that are over: else some would stand out for no reason.
    const fit = room / sum(rows(cols, share)) / cols, runs = whole(fit) || fit, done = share < 1 ? whole(runs * share) : runs;
    if (!done) continue;
    const high = runs * cols, wide = clamp(wanted / cols, high, high * 1.8), merged = share < 1 && done < Math.max(2 * pixel(), 1.4 * u);
    const worth = Math.log(wide * high) / 2 - 1.3 * Math.abs(Math.log(cols * wide / wanted)) - 0.2 * Math.log(wide / high) - (merged ? 0.1 : 0) + (cols === now ? 0.1 : 0);
    if (!best || worth > best.worth) best = { worth, cols, wide, high, low: done / runs, rows: rows(cols, done / runs) };
  }
  return best;
}

/**
 * A place for every waiting card: the column of its time, from the bottom; when that one is full, the nearest with room. Before
 * `lead`, the time of the first of all requests, only when there is none behind it. `fine` steps make a column, and the last
 * request begins in column `end`.
 */
export function places(queue, cols, end, rows, share, fine, lead) {
  const last = (cols - 1) * fine, first = Math.round(lead * end * fine), used = new Array(cols * fine).fill(0), level = (s) => Math.max(...used.slice(s, s + fine)), sorted = queue.slice().sort((a, b) => share(a) - share(b));
  let found = [], full = false;
  for (const q of sorted) for (let i = 0; i < q.gpus; i++) {
    const want = Math.round(share(q) * end * fine);
    let at = want;
    for (const least of [first, 0]) for (let d = 1; level(at) >= rows && d <= last; d++) at = [want + d, want - d].find((s) => s >= least && s <= last && level(s) < rows) ?? at;
    const row = level(at);
    if (row >= rows) full = true;
    found.push({ col: at / fine, row });
    used.fill(row + 1, at, at + fine);
  }
  // The gaps between them are lost. Without these all find room: one pile beside the other, each as near to its time as that allows.
  if (full) {
    const want = sorted.flatMap((q) => Array.from({ length: q.gpus }, () => Math.round(share(q) * end * fine))), at = [];
    for (let k = 0; k * rows < want.length; k++) at.push(Math.max(k ? at[k - 1] + fine : 0, want[k * rows]));
    for (let k = at.length - 1; k >= 0; k--) at[k] = Math.max(0, Math.min(at[k], k + 1 < at.length ? at[k + 1] - fine : last));
    found = want.map((_, i) => ({ col: at[Math.floor(i / rows)] / fine, row: i % rows }));
  }
  // Some had to give way to the left: what starts later still stands further to the right.
  found.sort((a, b) => a.col - b.col || a.row - b.row);
  return sorted.flatMap((q) => Array.from({ length: q.gpus }, (_, i) => ({ q, i, id: q.key + '#' + i, ...found.shift() })));
}

const SIGNS = { idle: RING, stall: PAUSE, new: START, gone: GONE };
function sign(name) {
  const svg = svgEl('svg', { class: 'ic', viewBox: '0 0 18 18', 'aria-hidden': 'true' });
  svg.appendChild(svgEl('path', { d: SIGNS[name], class: name === 'gone' ? 'f' : null }));
  return svg;
}

function build(host, first) {
  let p = first, G = null, cam = null, goal = null, stop = null, owed = false, hold = 0, turn = 0, W = 0, H = 0, said = {}, low = false, over = null, theme = themeVersion();
  const cells = new Map(), holes = new Map(), names = new Map(), beds = new Map(), red = new Map(), rule = document.createElement('canvas').getContext('2d');
  host.classList.add('pulse');
  host.setAttribute('role', 'img');
  const ground = el('div', { class: 'pulse-beds' }), wall = el('div', { class: 'pulse-wall' }), next = el('div', { class: 'pulse-next' });
  const notes = Object.fromEntries(['day', 'now', 'next'].map((k) => [k, el('div', { class: 'pulse-note is-' + k })])), head = el('div', { class: 'pulse-head' }, Object.values(notes));
  host.appendChild(ground);
  const cv = canvas(host, draw);
  for (const n of [wall, next, head]) host.appendChild(n);

  /* --------------------------------------------------------------- places */

  function layout() {
    if (!W || !H || !p.layers.length) { G = null; return; }
    const { layers } = p, n = layers.length;
    for (const l of layers) if (l.deep === undefined) l.deep = stack(l.threads);
    // One pixel of the drawing, which is made for 1920 × 1080: the stylesheet gives the host text a hundred times as large.
    const style = getComputedStyle(host), u = parseFloat(style.fontSize) / 100, tall = H > W * 0.8, gap = 9 * u, pad = 8 * u;
    const wide = (text, weight = 500) => { rule.font = `${weight} ${TYPE * u}px ${style.fontFamily}`; return rule.measureText(text).width; };
    // The same in wide digits, of a size: the canvas has none.
    const figure = (text, size) => size * (wide(text, 600) / (TYPE * u) + 0.12 * (text.match(/[\d%]/g) || []).length);
    const digits = 42 * u * Math.max(...layers.map((l) => l.figure.length)), left = columnOf(layers, wide, digits, tall, u), right = W - 34 * u;
    const top = (tall ? 128 : 74) * u, bottom = H - 66 * u, room = bottom - top - n * 2 * pad - (n - 1) * gap, cards = layers.flatMap((l) => l.cards), aside = (c) => (SIGNS[c.state] ? 78 : 28) * u;
    // How wide a cell is that says its figure and its name, one below the other where a lane is that high.
    const says = (lane) => Math.max(...cards.map((c) => lane >= TWO * u ? Math.max(28 * u + wide(c.name, 560), aside(c) + figure(c.text, 46 * u)) : aside(c) + figure(c.text, Math.min(44 * u, lane * 0.62)) + 14 * u + wide(c.name, 560)));
    const a = arrange(layers, room, (right - left) * 0.46, u, says, G ? G.cols : 0);
    a.raw = [a.wide, a.high];
    a.wide = whole(a.wide);
    a.high = whole(a.high);
    const queue = layers.flatMap((l) => l.queue), due = queue.filter((q) => isNum(q.at)).sort((x, y) => x.at - y.at), spare = Math.max(0, room - sum(a.rows) * a.high) / n, seam = whole(14 * u);
    let y = top;
    G = {
      ...a, u, tall, text: wide, figure, says, slim: Math.max(190 * u, ...cards.map((c) => aside(c) + figure(c.text, 38 * u))), digits, left, right, top, bottom, pad, seam, thread: a.high / a.cols, air: Math.max(1, whole(clamp(a.high * 0.07, 2 * u, 4 * u))), layers: [],
      any: layers.some((l) => l.cards.length || l.lost.length), waits: queue.length, few: p.few, first: due[0] || null, dark: queue.length > due.length,
      until: Math.max(1800, ...due.map((q) => q.at - p.t)), gulf: (due.length ? 2.5 : 4) * seam,       // from the cells to where the future begins
    };
    // When the first of them probably starts, on the way from the present to the last. Where all are late there has to be room before it.
    G.lead = G.first ? Math.min(0.6, Math.max(0, G.first.at - p.t) / G.until) : 0;
    layers.forEach((l, i) => {
      const h = a.rows[i] * a.high + 2 * pad + spare, base = whole(y + h - pad), own = l.cards.length;
      // The lower edge of the thread in a row, counted from the bottom.
      G.layers.push({ l, y, h, base, due: l.queue.filter((q) => isNum(q.at)), dark: l.queue.filter((q) => !isNum(q.at)), edge: (r) => base - (Math.min(r, own) + Math.max(0, r - own) * a.low) * G.thread });
      y += h + gap;
    });
    G.grid = block(p.scene);
  }

  /* Where the channels begin: the names need so much room. Beside each other stand the count, the name and how hard its cards work, on an
   * upright screen the name below the other two. A very long name goes on in a second line. */
  function columnOf(layers, wide, digits, tall, u) {
    const name = (l) => 25 * u + wide(l.name, 580), note = (l) => l.note ? 12 * u + wide(l.note, 450) : 0;
    return tall ? 52 * u + Math.min(270 * u, Math.max(...layers.map((l) => Math.max(name(l), digits + note(l))))) : Math.max(400 * u, 72 * u + digits + Math.min(310 * u, Math.max(...layers.map((l) => name(l) + note(l)))));
  }

  /* How the cells stand in a scene. Beside the day and beside what comes they are smaller, with fewer of them in a row, and
   * a row is still as high as the threads that run into it. */
  function block(scene) {
    const { cols, wide, high, raw, thread } = G, own = { cols, wide, high, raw };
    if (scene === 'now' || (scene === 'next' && !G.waits)) return own;
    if (cols === 1) return { ...own, wide: Math.min(wide, whole(G.slim)), raw: [Math.min(raw[0], G.slim), raw[1]] };
    const fits = (n) => G.layers.every((g) => Math.ceil((g.l.cards.length + g.l.lost.length) / n) * n * thread <= g.h - 2 * G.pad + 1), off = (n) => Math.abs(Math.log(n * n * thread / (G.right - G.left) / 0.26));
    let best = 0;
    for (let n = cols; n > 1; n--) if (fits(n) && (!best || off(n) < off(best))) best = n;
    return best ? { cols: best, wide: best * thread, high: best * thread, raw: [best * raw[1] / cols, best * raw[1] / cols] } : own;
  }

  /** Where the card `i` of a layer stands: [x, y, width, height]. */
  function spot(g, i) {
    const { cols, wide, high } = G.grid, col = i % cols, row = Math.floor(i / cols), edge = (r) => whole(cols > 1 ? g.base - r * high : g.edge(r));
    const x = whole(col * wide), y = edge(row + 1);
    return [x, y + G.air, whole((col + 1) * wide) - x - G.air, edge(row) - y - G.air];
  }

  /** The places of the cards that were taken: after the others, or, where every card has its lane, at the end of their thread, if that is high enough to show it. */
  function lostAt(g) {
    const n = g.l.cards.length, row = new Map(g.l.threads.map((r) => [r.key, r.row])), nth = new Map(), full = new Set();
    if (G.cols > 1) return g.l.lost.map((x, i) => [x, n + i]);
    if (G.high * G.low < TYPE * G.u) return [];
    return g.l.lost.map((x) => { const k = nth.get(x.run) ?? 0; nth.set(x.run, k + 1); return [x, (row.get(x.run) ?? -1) + k]; }).filter(([, r]) => r >= n && !full.has(r) && full.add(r));
  }

  const rowsIn = (g, pitch) => Math.floor((g.h - 2 * G.pad + G.air + 1) / pitch);
  /* How far a request is on the way from now to the last start, and where the cards of all that have a time stand in a view. */
  const shareOf = (q) => clamp((q.at - p.t) / G.until, 0, 1);
  const placed = (g, c) => places(g.due, c.cols, c.end, rowsIn(g, c.pitch), shareOf, G.few ? 8 : 1, G.lead);
  /* The same for all channels at once. Of a few requests none stands further to the left than one of another channel that starts before it. */
  function stands(c) {
    const all = G.layers.map((g) => placed(g, c));
    if (!G.few) return all;
    const piles = all.flatMap((list, g) => [...new Set(list.map((x) => x.col))].map((col) => { const own = list.filter((x) => x.col === col); return { g, own, col, from: Math.min(...own.map((x) => x.q.at)) }; }));
    piles.sort((a, b) => b.from - a.from || b.col - a.col);
    piles.forEach((x, i) => { x.to = Math.min(x.col, ...piles.slice(0, i).map((y) => y.to - (y.g === x.g ? 1 : 0))); });
    if (piles.every((x) => x.to >= 0)) for (const x of piles) for (const one of x.own) one.col = x.to;
    return all;
  }

  /**
   * How the outlines stand, where they have so much width: as large as `most`, or as small as it takes for all of them to find a place.
   * pitch: of one with its gap, cols and step: the columns, end: the one of the last request, reach: how far that is from the first,
   * width: of all, open: of those with a time, field: where those without one begin, named: whether all of them say which they are,
   * heap: there is no room for hours, they stand close to each other, the first ones first.
   */
  function outlines(width, most) {
    const { u, air } = G, list = G.layers.map((g) => ({ g, due: sum(g.due, gpus), dark: sum(g.dark, gpus) })).filter((x) => x.due + x.dark), gap = G.dark && G.first ? 44 * u : 0;
    if (width - (gap && gap + G.text(UNSURE)) < 170 * u) {
      const colsOf = (pitch) => Math.max(1, Math.floor((width + air) / pitch));
      let size = most;
      while (size > 7 * u && !list.every(({ g, due, dark }) => colsOf(whole(size)) * rowsIn(g, whole(size)) >= due + dark)) size *= 0.96;
      return { pitch: whole(size), cols: colsOf(whole(size)), step: 0, end: 0, reach: 0, width, open: 0, field: 0, named: 0, heap: 1 };
    }
    // The cards of one request stand together.
    const biggest = G.few ? Math.max(1, ...list.flatMap(({ g }) => g.l.queue.map(gpus))) : 1, stand = biggest > 2 ? 2 : 1;
    const plan = (size, named) => {
      const pitch = whole(size), rows = (g) => Math.max(1, rowsIn(g, pitch)), beside = (which) => named ? Math.max(0, ...list.flatMap(({ g }) => g[which].map((q) => 28 * u + G.text(q.name)))) : 0;
      const field = G.dark ? Math.max(G.text(UNSURE), Math.max(...list.map(({ g, dark }) => Math.ceil(dark / rows(g)))) * pitch - air + beside('dark')) : 0, open = Math.max(0, width - field - gap), room = open - beside('due'), cols = Math.max(1, Math.floor((room + air) / pitch));
      // Many take the whole width; of a few, the cards of one request stay close to each other.
      const step = G.few ? pitch : whole((room + air) / cols), end = Math.max(0, cols - Math.ceil(biggest / Math.min(...list.map(({ g }) => rows(g)))));
      const fits = (G.first ? room >= pitch - air : field <= width) && list.every(({ g, due }) => rowsIn(g, pitch) >= stand && (cols - Math.round(G.lead * (cols - 1))) * rowsIn(g, pitch) >= due);
      return { pitch, cols, step, end, reach: end * step, width, open, field: G.first ? open + gap : 0, named: named ? 1 : 0, heap: 0, fits };
    };
    const best = (named) => {
      let size = most;
      while (size > 7 * u && !plan(size, named).fits) size *= 0.96;
      // A few stand where their time is, as long as they are large enough to be seen from afar.
      const exact = (c) => c.fits && G.layers.every((g) => placed(g, c).every((x) => x.i || Math.abs(x.col - shareOf(x.q) * c.end) < 0.3));
      if (G.few && G.first) for (let s = size; s >= 40 * u; s *= 0.97) { const c = plan(s, named); if (exact(c) && (!named || labels(c))) return c; }
      return plan(size, named);
    };
    const plain = best(false), told = G.few && list.length ? best(true) : null;
    // When they start is asked before which they are: the names must not cost the hours.
    return told && told.fits && told.pitch >= Math.min(plain.pitch, 40 * u) && (told.reach > SOON * u || plain.reach <= SOON * u) && labels(told) ? told : plain;
  }

  /* What the camera sees: where the past ends, how long a second is in it, how wide the cells are and how the outlines stand. `out`:
   * whether the future is seen, `day`: whether the day leads, `hours`: whether the past is wide enough for them. */
  function sight(scene) {
    const { u, left, right, seam } = G, wide = G.any ? G.grid.cols * G.grid.wide - G.air : 0, room = right - left - seam - wide - G.gulf, near = p.near || p.span, most = G.few ? 130 * u : G.high, usual = room * (G.dark && G.first ? 0.5 : 0.4);
    if (scene === 'day' || !G.waits) {
      const x = whole(right - (wide ? wide + seam : 0)), day = scene === 'day';
      return { x, second: (x - left) / (day ? p.span : near), wide, out: 0, day: day ? 1 : 0, hours: x - left > ROOM * u ? 1 : 0, ...outlines(usual, most) };
    }
    const ahead = scene === 'next' ? room * 0.9 : usual;
    return { x: whole(left + room - ahead), second: (room - usual) / near, wide, out: 1, day: 0, hours: room - ahead > ROOM * u ? 1 : 0, ...outlines(ahead, scene === 'next' ? most * 1.3 : most) };
  }

  const wallAt = (c) => c.x + G.seam;
  /* While the camera moves, what leaves has gone before what comes is seen: the second half of the way is for the new. The future also has to
   * have faded before it is carried over the edge of the plate. */
  const comes = (v) => clamp(v * 2 - 1, 0, 1), shine = (c) => clamp(c.out * 1.6 - 0.6, 0, 1);
  const aheadAt = (c) => wallAt(c) + c.wide + G.gulf;
  const nowAt = (c) => Math.min(c.x + (G.any ? G.seam : 0), G.right - G.text('现在', 660));
  const past = (t) => cam.x - Math.max(0, p.t - t) * cam.second;
  const later = (t) => aheadAt(cam) + (t - p.t) / G.until * cam.reach;

  function look(c) {
    cam = c;
    const { u } = G, x0 = wallAt(c), x1 = aheadAt(c), put = (n, x, up = 0) => n.style.setProperty('transform', `translate(${x.toFixed(1)}px, ${up.toFixed(1)}px)`);
    put(wall, x0);
    put(next, x1);
    next.style.setProperty('opacity', shine(c).toFixed(2));
    // The notes stand above their parts. On an upright screen the first two have a line of their own, with that of the scene at its beginning. In the
    // second line there is room as well, but for the numbers of the flags when the day leads.
    const end = G.right + 8 * u, show = (n, share) => n.style.setProperty('opacity', share.toFixed(2));
    if (G.tall) {
      const [a, b] = said.scene === 'day' ? ['day', 'now'] : ['now', 'day'], fits = 30 * u + said[a] + 28 * u + said[b] <= end;
      put(notes[a], 30 * u, -54 * u);
      put(notes[b], end - said[b], fits ? -54 * u : 0);
      show(notes[a], 1);
      show(notes[b], fits || said.scene !== 'day' ? 1 : 0);
    } else {
      put(notes.day, 30 * u);
      put(notes.now, Math.min(x0, Math.max(30 * u, end - said.now)));
      show(notes.day, 1);
      show(notes.now, said.scene === 'day' ? 1 : comes(1 - c.day));       // it is long, and has no room beside the day
    }
    // How many wait stands at the foot, below their outlines, as 现在 does below the cells. It stands above them where 说不准 has that place, and of a
    // few, which have their hours there, unless the note of the present is too long for that.
    low = said.next > 0 && (!!G.first || goal.heap > 0) && (G.tall || !p.few || Math.max(aheadAt(goal), wallAt(goal) + said.now + 28 * u) + said.next > end + 1);
    next.style.setProperty('--edge', Math.max(0, end - x1).toFixed(1) + 'px');
    if (low) {
      const x = Math.min(x1, (G.dark && c.heap < 0.5 ? x1 + c.field - 28 * u : end) - said.next);
      put(notes.next, x, G.bottom - G.top + 71 * u);
      show(notes.next, x >= nowAt(c) + G.text('现在', 660) + 28 * u ? comes(c.out) : 0);
    } else {
      const x = G.tall ? Math.min(x1, end - said.next) : Math.max(x1, x0 + said.now + 28 * u);
      put(notes.next, x);
      show(notes.next, x + said.next <= end + 1 ? shine(c) : 0);
    }
    cv.repaint();
  }

  function move(scene) {
    if (stop) stop();
    light(null);
    hideTip(host);                                      // what it pointed at moves away
    host.classList.add('is-moving');
    G.grid = block(scene);
    settle();                                           // the cells find their places by themselves
    const a = cam, b = goal = sight(scene), from = new Map([...holes].map(([k, t]) => [k, t.at])), to = queued(b), mid = (x, y, k) => x + (y - x) * k;
    stop = animate(1300, (e) => {
      // animate() only eases out; a camera also starts gently.
      const r = 1 - Math.cbrt(1 - e), k = r < 0.5 ? 4 * r ** 3 : 1 - (2 - 2 * r) ** 3 / 2;
      for (const [id, t] of holes) { const f = from.get(id), g = to.get(id); if (f && g) place(t, f.map((v, i) => mid(v, g[i], k))); }
      look(Object.fromEntries(Object.keys(b).map((i) => [i, mid(+a[i], +b[i], k)])));
    }, () => {
      stop = null;
      cam = b;
      requestAnimationFrame(() => host.classList.remove('is-moving'));
      if (owed) all(); else wait();
    });
  }

  /* ---------------------------------------------------------------- marks */

  function place(t, at) {
    const [x, y, w, h] = at;
    t.at = at;
    t.node.style.setProperty('translate', `${x.toFixed(1)}px ${y.toFixed(1)}px`);
    t.node.style.setProperty('width', w.toFixed(1) + 'px');
    t.node.style.setProperty('height', h.toFixed(1) + 'px');
  }

  function entitle() {
    const seen = new Set();
    for (const g of G.layers) {
      let b = beds.get(g.l.id);
      if (!b) {
        const figure = el('b', { class: 'num' }), name = el('span'), note = el('small');
        b = { node: el('div', { class: 'pulse-bed' }, figure, el('div', null, name, ' ', note), el('i')), figure, name, note };
        beds.set(g.l.id, b);
        ground.appendChild(b.node);
      }
      seen.add(g.l.id);
      // A long name goes on in a second line, and the note behind it stands only where all of it has room. On an upright screen that is behind the count.
      const low = g.h < (G.tall ? 82 : 92) * G.u, room = G.left - 82 * G.u - (G.tall ? 0 : G.digits), fits = (G.tall && !low) || G.text(g.l.name, 580) + G.text(g.l.note) + 10 * G.u <= room * (low ? 1 : 1.8);
      b.node.className = classes('pulse-bed', low && 'is-low', !g.l.cards.length && 'is-none');
      b.figure.textContent = g.l.figure;
      b.name.textContent = g.l.name;
      b.note.textContent = fits ? g.l.note : '';
      b.node.style.setProperty('--c', g.l.color);
      b.node.style.setProperty('top', g.y.toFixed(1) + 'px');
      b.node.style.setProperty('height', g.h.toFixed(1) + 'px');
    }
    for (const [k, b] of beds) if (!seen.has(k)) { b.node.remove(); beds.delete(k); }
    // One size for all figures: that of the lowest layer.
    for (const [k, v] of [['--low', Math.min(300 * G.u, ...G.layers.filter((g) => g.l.cards.length).map((g) => g.h))], ['--from', G.left - 10 * G.u], ['--digits', G.digits]]) host.style.setProperty(k, v.toFixed(1) + 'px');
  }

  /* What the cells of the wall say is decided once, for all of them, by their size before it is cut to whole pixels and with a little to
   * spare: it must not depend on the screen, and no cell speaks alone. With a lane each they say their name, or none of them does. */
  function voice() {
    const { u } = G, [wide, high] = G.grid.raw;
    G.two = high >= TWO * u;
    G.named = G.cols === 1 && high >= 56 * u && G.says(high) <= wide + 1;
    G.brief = G.cols > 1 && wide >= 82 * u && high >= 54 * u;
    // Figures of one kind are equally large: how hard the cards work, and how long the others have done nothing.
    G.size = {};
    for (const c of G.cols === 1 ? G.layers.flatMap((g) => g.l.cards) : []) {
      const { figure, fit } = saying(c, c.state, wide - G.air, high - G.air), kind = !!SIGNS[c.state];
      if (figure) G.size[kind] = Math.min(G.size[kind] ?? fit, fit);
    }
  }

  /** What a cell in a lane says: {figure, fit: the size it has room for, beside: what the figure is, or the name, below: the name}. */
  function saying(c, state, w, h) {
    const { u, two } = G, name = G.named ? c.name : '', room = w - (SIGNS[state] ? 78 : 28) * u, fits = (t) => t && G.text(t, 560) <= room ? t : '';
    if (state === 'gone') return { beside: h < 44 * u ? '' : fits(name) };
    if (!c.text) return two ? { beside: fits(c.word), below: name } : { beside: name || fits(c.word) };
    const tall = two ? Math.min(96 * u, (h * 0.92 - 52 * u) / 0.8) : Math.min(60 * u, h * 0.66), em = G.figure(c.text, 1), word = two || !name ? c.word : name, left = word ? room - G.text(word, 560) - 14 * u : 0, beside = left >= em * Math.min(tall, 40 * u) ? word : '';
    // A span whose word has no room stays as large as the spans that have theirs.
    const fit = Math.min(tall, word && !beside ? 40 * u : tall, (beside ? left : room) / em);
    return { figure: fit >= TYPE * u ? c.text : '', fit, beside, below: two ? name : '' };
  }

  function write(node, c, state, [, , w, h]) {
    const lanes = G.cols === 1, { figure = '', beside = '', below = '', fit = 0 } = lanes ? saying(c, state, w, h) : G.brief && state === 'ok' ? { figure: c.brief } : {}, all = [lanes, state, figure, beside, below].join('|');
    node.classList.toggle('is-said', lanes);
    node.style.setProperty('--h', h.toFixed(1) + 'px');
    node.style.setProperty('--fit', Math.min(fit, G.size[!!SIGNS[state]] ?? fit).toFixed(1) + 'px');
    if (node.dataset.said === all) return;
    node.dataset.said = all;
    node.textContent = '';
    const line = [SIGNS[state] ? sign(state) : '', figure ? el('b', { class: lanes ? 'num' : null }, figure) : '', beside ? el('small', null, beside) : ''];
    node.append(...(lanes ? [el('span', null, line), below ? el('small', null, below) : ''] : line));
  }

  const seat = (t, c, state, at) => { write(t.node, c, state, at); place(t, at); };

  function settle() {
    voice();
    host.dataset.scene = p.scene;
    host.style.setProperty('--rad', Math.min(3 * G.u, Math.min(G.grid.wide, G.grid.high) * 0.06).toFixed(1) + 'px');
    for (const g of G.layers) {
      g.l.cards.forEach((c, i) => { const t = cells.get(c.key); if (t) seat(t, c, c.state, spot(g, i)); });
      for (const [x, i] of lostAt(g)) { const t = cells.get('lost:' + x.key); if (t) seat(t, x, 'gone', spot(g, i)); }
    }
  }

  function stock(quiet) {
    const seen = new Set(), nth = new Map(), color = ramp(...p.ramp);
    for (const g of G.layers) {
      for (const c of g.l.cards) {
        const k = nth.get(c.run) ?? 0;
        nth.set(c.run, k + 1);
        seen.add(c.key);
        let t = cells.get(c.key), fresh = null;
        if (!t) {
          t = add(c.key, 'card');
          // A card that was waited for comes from where its outline stood.
          const was = quiet ? null : holes.get(c.run + '#' + k);
          fresh = quiet ? null : was ? 'is-arriving' : 'is-coming';
          if (was) place(t, [was.at[0] + cam.wide + G.gulf, ...was.at.slice(1)]);
        }
        const lit = isNum(c.v) ? color(c.v) : null, off = c.state === 'idle' || c.state === 'stall' || c.state === 'new';
        t.run = c.run;
        t.node.className = classes('tile', off ? 'is-off' : lit === null && 'is-none', c.state === 'new' && 'is-new', fresh);
        if (lit !== null && !off) { t.node.style.setProperty('--b', lit); t.node.style.setProperty('--on', inkOn(lit)); }
      }
      for (const [x] of lostAt(g)) {
        const key = 'lost:' + x.key;
        seen.add(key);
        // The red cell itself becomes the empty place.
        if (!cells.has(key) && red.has(x.run) && red.get(x.run).length) { const t = red.get(x.run).pop(); cells.set(key, t); t.node.dataset.lost = x.key; delete t.node.dataset.card; }
        (cells.get(key) || add(key, 'lost', x.key)).node.className = 'tile is-lost';
      }
    }
    for (const [k, t] of cells) if (!seen.has(k)) { cells.delete(k); fade(t); }
    for (const list of red.values()) list.forEach(fade);
    red.clear();
    if (!quiet) wall.getBoundingClientRect();           // so that those that arrive are seen where they start
    settle();
  }

  function add(key, kind, name = key) {
    const t = { node: el('span') };
    t.node.dataset[kind] = name;
    cells.set(key, t);
    wall.appendChild(t.node);
    return t;
  }
  /* A card that is done goes back to the left, where the past is. */
  const fade = (t) => { t.node.classList.add('is-gone'); setTimeout(() => t.node.remove(), 900); };

  /** Every hole with its place in the view `c`: id → [x, y, width, height, its request]. */
  function queued(c) {
    const at = new Map(), size = whole(c.pitch - Math.min(c.pitch * 0.12, G.air)), put = (g, x, row, id, q) => at.set(id, [x, g.base - row * c.pitch - size, size, size, q]);
    if (c.heap) {
      for (const g of G.layers) { let k = 0; for (const q of [...g.due, ...g.dark]) for (let i = 0; i < q.gpus; i++, k++) put(g, (k % c.cols) * c.pitch, Math.floor(k / c.cols), q.key + '#' + i, q); }
      return at;
    }
    stands(c).forEach((list, i) => { for (const x of list) put(G.layers[i], whole(x.col * c.step), x.row, x.id, x.q); });
    for (const g of G.layers) { const rows = Math.max(1, rowsIn(g, c.pitch)); let k = 0; for (const q of g.dark) for (let i = 0; i < q.gpus; i++, k++) put(g, whole(c.field) + Math.floor(k / rows) * c.pitch, k % rows, q.key + '#' + i, q); }
    return at;
  }

  /** The names beside the outlines in the view `c`: request → [x, y], or null where one would lie on another, on an outline or over an edge. */
  function labels(c) {
    const { u } = G, all = [...queued(c).values()], high = 44 * u, out = new Map(), boxes = [];
    for (const g of G.layers) for (const q of g.l.queue) {
      const own = all.filter((a) => a[4] === q), x = Math.max(...own.map((a) => a[0] + a[2])) + 14 * u, middle = (Math.min(...own.map((a) => a[1])) + Math.max(...own.map((a) => a[1] + a[3]))) / 2;
      const y = clamp(middle - high / 2, g.y + 4 * u, g.base - high), end = x + G.text(q.name), meets = (a) => a[0] < end + 10 * u && a[2] > x && a[1] < y + high && a[3] > y;
      if (end > (isNum(q.at) ? c.open : c.width) + 1 || boxes.some(meets) || all.some((a) => a[4] !== q && meets([a[0], a[1], a[0] + a[2], a[1] + a[3]]))) return null;
      boxes.push([x, y, end, y + high]);
      out.set(q, [x, y]);
    }
    return out;
  }

  function wait() {
    const at = queued(cam), color = new Map(G.layers.flatMap((g) => g.l.queue.map((q) => [q.key, g.l.color]))), said = cam.named ? labels(cam) : null, asked = new Set();
    for (const [id, a] of at) {
      let t = holes.get(id);
      if (!t) {
        t = { node: el('span', { class: 'hole' }) };
        t.node.dataset.queue = a[4].key;
        holes.set(id, t);
        next.appendChild(t.node);
      }
      t.node.style.setProperty('--c', color.get(a[4].key));
      place(t, a.slice(0, 4));
    }
    for (const [k, t] of holes) if (!at.has(k)) { t.node.remove(); holes.delete(k); }
    for (const [q, [x, y]] of said || []) {
      if (!names.has(q.key)) { const node = el('span', { class: 'pulse-name' }, q.name); node.dataset.queue = q.key; names.set(q.key, node); next.appendChild(node); }
      names.get(q.key).style.setProperty('translate', `${x.toFixed(1)}px ${y.toFixed(1)}px`);
      asked.add(q.key);
    }
    for (const [k, node] of names) if (!asked.has(k)) { node.remove(); names.delete(k); }
  }

  function all(quiet) {
    // A movement is not disturbed: what is new is drawn at its end.
    if (stop && !quiet) { owed = true; return; }
    if (stop) { stop(); stop = null; }
    owed = false;
    hold = 0;
    if (quiet) G = null;                                // drawn anew, it is also arranged anew
    layout();
    if (!G) return;
    host.setAttribute('aria-label', p.label);
    host.classList.toggle('is-tall', G.tall);
    entitle();
    tell();
    look(goal = sight(p.scene));
    stock(quiet);
    wait();
  }

  /* The notes, how wide they are, and of which scene they speak. */
  function tell() {
    said = { scene: p.scene };
    for (const [k, n] of Object.entries(notes)) { render(n, p.notes[k]); said[k] = n.offsetWidth; }
  }

  /* --------------------------------------------------------------- canvas */

  function draw(ctx, w, h, dpr) {
    if (!G || !cam) return;
    const font = getComputedStyle(host).fontFamily;
    const pen = { ctx, dpr, crisp: (v) => Math.round(v * dpr) / dpr, type: (weight) => { ctx.font = `${weight} ${TYPE * G.u}px ${font}`; } };
    hours(pen);
    for (const g of G.layers) for (const r of g.l.threads) thread(pen, g, r);
    flags(pen);
    if (cam.out === 1 && !cam.heap && G.few && G.first) stretch(pen);
  }

  /* The hours: a hairline through the channels, and its time below. A narrow past only says how long it is. */
  function hours({ ctx, dpr, crisp, type }) {
    const { u } = G, line = Math.max(1 / dpr, crisp(u)), foot = G.bottom + 47 * u, round = (k) => k.day ? 3 : k.text.endsWith(':00') ? 2 : k.text.endsWith(':30') ? 1 : 0;
    const faint = (share, draws) => { ctx.globalAlpha = share; draws(); ctx.globalAlpha = 1; };
    const ticks = (list, at, lo, hi, least = 1) => {
      const used = [];
      // Not every time that is offered finds room. A full hour goes before a half one.
      for (const k of list.sort((a, b) => round(b) - round(a) || a.t - b.t)) {
        const x = at(k.t), half = G.text(k.text) / 2;
        if (x - half >= lo - 12 * u && x + half <= hi && used.every((v) => Math.abs(v.x - x) >= 2 * half + 22 * u)) used.push({ x, half, text: k.text });
      }
      for (const { x, half, text } of used.length < least ? [] : used) {
        ctx.fillStyle = tone('--line');
        for (const g of G.layers) ctx.fillRect(crisp(x), g.y, line, g.h);
        ctx.fillStyle = tone('--ink-2');
        ctx.fillText(text, x - half, foot);
      }
    };
    // One or two times are no scale: then they stand closer.
    const scale = (t0, t1, width, room, close) => { const list = timeTicks(t0, t1, width, room * u); return list.length > 2 ? list : timeTicks(t0, t1, width, close * u); };
    const seen = Math.min(p.span, (cam.x - G.left) / cam.second), x1 = aheadAt(cam), long = spanSec(seen) + '前', here = nowAt(cam);
    type(500);
    if (cam.hours > 0.5) faint(comes(cam.hours), () => ticks(scale(p.t - seen, p.t - 80 * u / cam.second, seen * cam.second, 190, 118), past, G.left, cam.x - 6 * u));
    ctx.fillStyle = tone('--ink-2');
    if (cam.hours < 0.5) faint(comes(1 - cam.hours) * clamp((cam.x - G.left - G.text(long)) / (8 * u), 0, 1), () => ctx.fillText(long, G.left, foot));
    if (G.dark && cam.heap < 1) faint(shine(cam) * (1 - cam.heap), () => ctx.fillText(UNSURE, x1 + cam.field, foot));
    if (cam.out === 1 && !low && G.first && cam.reach > SOON * u) ticks(scale(p.t + 600, p.t + G.until * cam.open / cam.reach, cam.open, 150, 90), later, here + G.text('现在', 660) + 34 * u, G.dark ? x1 + cam.open : G.right + 12 * u, 2);
    type(660);
    ctx.fillStyle = tone('--ink');
    ctx.fillText('现在', here, foot);
  }

  /* A run is a thread: dim when it is over, bright while it runs. Where there is room for it, it is a calm band under a bright
   * edge, and the course of the card stands in it. */
  function thread({ ctx, dpr, type }, g, r) {
    const { u } = G, on = r.to === null, x1 = on ? cam.x : past(r.to), x0 = Math.max(G.left, past(r.from));
    if (x1 < G.left + 3 * u || (!on && x0 > cam.x - 1)) return;
    const c = tone(g.l.color), y1 = whole(g.edge(r.row)), top = whole(g.edge(r.row + r.gpus)), room = y1 - top, lit = over === r.key, day = cam.day;
    // Threads of one or two pixels have no gap between them: a television halves the colour of every second line. They are one matter then, and dimmer for it.
    const merged = room < 2.9 / dpr, y0 = top + (merged ? 0 : room > 12 * u ? G.air : Math.max(1 / dpr, whole(Math.min(1.5 * u, room / 3)))), w = Math.max(1, x1 - x0);
    if (room <= 12 * u) {
      ctx.fillStyle = lit ? tone('--ink') : alpha(c, (on ? 0.56 + 0.2 * day : 0.27 + 0.1 * day) * (merged ? 0.6 : 1));
      ctx.fillRect(x0, y0, w, Math.max(1 / dpr, y1 - y0));
    } else {
      ctx.fillStyle = alpha(c, lit ? 0.3 : on ? 0.16 : 0.1);
      ctx.fillRect(x0, y0, w, y1 - y0);
      if (on) for (let k = 0; k < r.gpus; k++) course(ctx, g.l.cards[r.row + k], x0, whole(g.edge(r.row + k + 1)) + G.air, whole(g.edge(r.row + k)));
      ctx.fillStyle = lit ? tone('--ink') : alpha(c, on ? 1 : 0.6);
      ctx.fillRect(x0, y0, w, Math.max(1, 2 * u));
      type(500);
      if (!on && room >= 50 * u && G.text(r.name) < w - 28 * u) { ctx.fillStyle = tone('--ink-2'); ctx.fillText(r.name, x0 + 14 * u, (y0 + y1) / 2 + 13 * u); }
    }
    if (r.end === 'taken') { ctx.fillStyle = tone('--crit'); ctx.fillRect(Math.max(x0, x1 - 3 * u), y0, 3 * u, Math.max(1 / dpr, y1 - y0)); }
  }

  /* How hard a card worked, as columns of the colours of the cells. */
  function course(ctx, card, x0, y0, y1) {
    const s = card && card.course;
    if (!s) return;
    const f = ramp('--u', 4), per = Math.max(1, Math.ceil(6 * G.u / (s.step * cam.second))), wide = per * s.step * cam.second, room = y1 - y0 - 6 * G.u;
    for (let i = s.v.length % per; i < s.v.length; i += per) {
      const got = s.v.slice(i, i + per).filter(isNum), x = past(s.from + i * s.step);
      if (!got.length || x + wide < x0 || x > cam.x) continue;
      const v = sum(got) / got.length, h = Math.max(3 * G.u, v * room);
      ctx.fillStyle = v > 0.05 ? f(v) : tone('--warn');
      ctx.fillRect(Math.max(x, x0), y1 - h, Math.max(1, Math.min(x + wide, cam.x) - Math.max(x, x0) - 1.4 * G.u), h);
    }
  }

  /* The reclaim waves of the day. When the day leads they say how many cards they took, by the rule of all other charts, worked out in the size
   * those are drawn in: the largest have a number, and the others become short strokes. */
  function flags({ ctx, dpr, crisp, type }) {
    const { u } = G, y = G.top - 22 * u, k = TYPE * u / (12 * unit());
    type(640);
    for (const f of flagsOf(p.waves, { x: (t) => past(t) / k, from: G.left / k, to: cam.x / k })) {
      const x = f.X * k, flag = f.text ? 1 : comes(1 - cam.day), wide = Math.max(1 / dpr, crisp(1.6 * u));
      ctx.fillStyle = tone('--crit');
      ctx.globalAlpha = 1 - flag;
      if (flag < 1) ctx.fillRect(crisp(x - 0.8 * u), G.top - 4 * u, 2 * wide, f.tall * k);
      ctx.globalAlpha = flag * (0.36 + 0.34 * cam.day);
      ctx.fillRect(crisp(x - 0.8 * u), y - 8 * u, wide, G.bottom - y + 8 * u);
      ctx.globalAlpha = flag;
      ctx.beginPath();
      ctx.moveTo(x - 10 * u, y - 24 * u); ctx.lineTo(x + 10 * u, y - 24 * u); ctx.lineTo(x, y - 7 * u);
      ctx.fill();
      ctx.globalAlpha = f.text ? comes(cam.day) : 0;
      ctx.fillStyle = tone('--ink');
      if (f.text) ctx.fillText(f.text, f.at > f.X ? x + 16 * u : x - 16 * u - ctx.measureText(f.text).width, y);
      ctx.globalAlpha = 1;
    }
  }

  /* From the cards to the first request that starts: how long that still is. */
  function stretch({ ctx, crisp, type }) {
    const { u } = G, t = holes.get(G.first.key + '#0'), x0 = aheadAt(cam) - G.gulf + 6 * u, x1 = t && t.at ? aheadAt(cam) + t.at[0] - 10 * u : 0, text = spanSec(G.first.at - p.t), w = G.text(text, 640);
    if (G.first.at <= p.t || x1 - x0 < w + 70 * u) return;
    const y = crisp(t.at[1] + t.at[3] / 2), mid = (x0 + x1) / 2, line = Math.max(1, 2 * u);
    ctx.fillStyle = tone('--ink-3');
    ctx.fillRect(x0, y, mid - w / 2 - 14 * u - x0, line);
    ctx.fillRect(mid + w / 2 + 14 * u, y, x1 - mid - w / 2 - 14 * u, line);
    for (const x of [x0, x1]) ctx.fillRect(x, y - 9 * u, line, 18 * u + line);
    type(640);
    ctx.fillStyle = tone('--ink');
    ctx.fillText(text, mid - w / 2, y + 13 * u);
  }

  /* -------------------------------------------------------------- pointer */

  /** What is under the pointer: [kind, key], or null. */
  function hit(e) {
    const n = e.target.closest('.tile, .hole, .pulse-name');
    if (n) return Object.entries(n.dataset).find(([k]) => k !== 'said');
    if (!G || !cam) return null;
    const b = host.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top, t = p.t - (cam.x - x) / cam.second;
    if (x < G.left || x > cam.x) return null;
    if (y < G.top) { const w = p.waves.filter((v) => Math.abs(past(v.t) - x) < 22 * G.u).sort((a, c) => Math.abs(past(a.t) - x) - Math.abs(past(c.t) - x))[0]; return w ? ['wave', w.key] : null; }
    const g = G.layers.find((q) => y >= q.y && y <= q.y + q.h);
    const r = g && g.l.threads.find((q) => y <= g.edge(q.row) && y > g.edge(q.row + q.gpus) && q.from <= t && (q.to === null || q.to >= t));
    return r ? ['thread', r.key] : null;
  }
  const light = (key) => { if (key !== over) { over = key; cv.repaint(); } };
  host.addEventListener('pointermove', (e) => {
    const at = hit(e), c = at && p.tip(...at);
    light(at && at[0] === 'thread' ? at[1] : null);
    if (c) showTip(host, e.clientX, e.clientY, c);
    else hideTip(host);
  });
  host.addEventListener('pointerleave', () => { light(null); hideTip(host); });

  const ro = new ResizeObserver((list) => {
    const b = list[list.length - 1].contentRect;
    if (b.width === W && b.height === H) return;
    W = b.width; H = b.height;
    host.classList.add('is-still');
    all(true);
    requestAnimationFrame(() => host.classList.remove('is-still'));
  });
  ro.observe(host);

  /* New data: first what was taken back turns red where it stood, and only then the wall closes up. */
  function change() {
    const keep = new Set(p.layers.flatMap((l) => l.cards.map((c) => c.key)));
    let taken = 0;
    for (const [k, t] of cells) {
      if (keep.has(k) || t.node.dataset.lost || p.fate(t.run) !== 'taken') continue;
      cells.delete(k);
      t.node.classList.add('is-taken');
      if (!red.has(t.run)) red.set(t.run, []);
      red.get(t.run).push(t);
      taken++;
    }
    if (taken && p.onLoss) p.onLoss(taken);
    clearTimeout(hold);
    if (red.size && !calm()) hold = setTimeout(all, RED);
    else all();
  }

  return {
    update(q) {
      const old = p;
      p = q;
      if (!W) return;
      if (theme !== themeVersion()) { theme = themeVersion(); all(true); }
      else if (q.layers !== old.layers || q.t !== old.t || q.waves !== old.waves) change();
      else if (G && q.scene === old.scene) { tell(); if (!stop) look(cam); }
      if (q.scene === old.scene || !G) return;
      if (calm()) { all(true); return; }
      // The words above change as the figure of the scene does: the old ones are gone before the new ones come.
      head.classList.add('is-out');
      clearTimeout(turn);
      turn = setTimeout(() => { tell(); look(cam); head.classList.remove('is-out'); }, 130);
      move(q.scene);
    },
    destroy() { ro.disconnect(); cv.destroy(); hideTip(host); clearTimeout(hold); clearTimeout(turn); if (stop) stop(); },
  };
}

export const Pulse = island({ create: build });
