/* The exchange: which cards run for another project than the one they belong to. It is drawn like a board. Above stand the
 * projects with their cards, below what runs for each of them. The cards that stay at home are one flat band of quiet metal, as wide as
 * they are many, that goes straight down: there is nothing to follow. The room belongs to the ones that are lent: each has a cell of its
 * own, and from there one wire, as bright as it works, over to the project it works for.
 *
 * h(Exchange, {
 *   label, rows: [above, at home, below, waiting],          what the four rows are called, at the left
 *   bands: [{id, name, color, home: how many of its cards do its own work, waits: [{key, gpus}], its requests, asks: what they ask for in words}],
 *   cards: [{key, from, to, shade: 0…1 or null, state: 'ok'|'new'|'idle'|'stall'|'none', label, text, tail}],       the lent ones
 *   ramp: ['--u', 4], picked: {from, to} or null; one of the two may be missing, hot: the key of a card that is pointed at, or null,
 *   tip: (key) => content, tipOf: (from, to) => content, one of the two may be missing, tipHome: (band) => content,
 *   tipWait: (band, key or null) => content, onOpen(key, node), onPick(from, to), onHome(band), onWait(band), onHot(key or null)
 * })
 * `bands` and `cards` are compared with ===: a page that gives the same ones again changes nothing but the choice.
 */

import { classes, el, island, svgEl } from '../core/dom.js';
import { clamp, join, num, signed, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { animate, canvas, hideTip, ramp, showTip, themeVersion, tone } from './core.js';
import { corner, outline, PAUSE, RING, START } from './tile.js';
import { inkOn } from './wall.js';

/* Sizes in tenths of 1rem. */
const GUTTER = 96;                // the names of the rows
const HEAD = 58, FOOT = 37;       // a project with its sum above its cards, its sum below its contacts
const LEAST = 118, GAP = 30;      // the room for a name and its sums, and what parts two projects at least
const FLAT = 12, SHARE = 0.3;     // a card at home is this wide at most, and all of them take no more than this part of the room
const TEETH = 3;                  // device pixels a card at home needs to stand on its own beside the next one
const LENT = 72, THIN = 4;        // a lent card and its wire, as wide as there is room
const LARGE = 40, CLOSE = 27;     // a cell this wide says more than its reading; in a narrower one than the second the reading is set closer
const READ = 18, SLIM = 16;       // below this it has no room for its reading, nor for the usual marks
const SEAM = 14, PAD = 3;         // between two groups of pins; between the cells of a group and the rim of their basin
const LOW = 8, PLACE = 10;        // the height of a contact, and of the place of a request
const CUT = 3, SPECK = 4;         // a wire is interrupted this far beside the one that crosses it; what would be left between two is no smaller than this
const DIM = 0.16;                 // what is not meant steps back this far

const ORDER = ['x-row', 'tray', 'x-head', 'x-home', 'tile', 'x-count', 'x-foot', 'x-wait'];   // the parts in the document, and so on the way of Tab

/* ---------------------------------------------------------------- the plan */

/** groups[i][j]: the cards of band i that work for band j. */
function pairs({ bands, cards }) {
  const at = new Map(bands.map((b, i) => [b.id, i])), groups = bands.map(() => bands.map(() => []));
  for (const c of cards) groups[at.get(c.from)][at.get(c.to)].push(c);
  return groups;
}

/**
 * What stands side by side in band i, from the left: {kind: 'out', the cells it lends, 'in', the contacts of what it borrows, or 'home', cards, n}.
 * Its own cards are in the middle, with what it borrows on both sides of them, so that below everything that works for it stands
 * together. What it lends stands outside, towards the band it goes to. Two wires cross once at most in this order.
 */
function pinsOf(groups, { home }, i) {
  const n = groups.length, out = [], add = (kind, cards) => { if (cards.length) out.push({ kind, cards, n: cards.length }); };
  for (let j = 0; j < i; j++) add('out', groups[i][j]);
  for (let k = i - 1; k >= 0; k--) add('in', groups[k][i]);
  if (home) out.push({ kind: 'home', cards: [], n: home });
  for (let k = n - 1; k > i; k--) add('in', groups[k][i]);
  for (let j = i + 1; j < n; j++) add('out', groups[i][j]);
  return out;
}

/** The widest lent cards with which all bands fit: {each: the width of one card by the kind of its group, widths: of the bands, gap: between two}. */
function spread(pins, room, u, dpr) {
  const n = pins.length, least = Math.min(LEAST * u, (room - (n - 1) * GAP * u) / n), all = sum(pins, (l) => sum(l, (g) => g.kind === 'home' ? g.n : 0));
  const widthsOf = (each) => pins.map((l) => Math.max(least, sum(l, (g) => g.n * each[g.kind]) + (l.length - 1) * SEAM * u)), over = (widths) => sum(widths) + (n - 1) * GAP * u > room;
  // In whole pixels, so that all of them look alike; where a card has less than one, they are a block.
  const whole = (v) => v * dpr >= 1 ? Math.floor(v * dpr) / dpr : v;
  let flat = whole(Math.min(FLAT * u, room * SHARE / Math.max(1, all))), out = LENT * u, each, widths;
  do {
    each = { out, in: Math.round(clamp(out * 0.45, THIN * u, 12 * u) * dpr) / dpr, home: flat };
    widths = widthsOf(each);
    if (out > THIN * u) out = Math.max(THIN * u, out - 1 / dpr); else flat = whole(flat * 0.9);
  } while (over(widths) && flat > 0.4);
  return { each, widths, gap: n > 1 ? (room - sum(widths)) / (n - 1) : 0 };
}

/** What stands where in a box of W × H, in CSS pixels. */
function plan(p, W, H, u, dpr) {
  const snap = (v) => Math.round(v * dpr) / dpr, n = p.bands.length, groups = pairs(p), pins = p.bands.map((b, i) => pinsOf(groups, b, i)), { each, widths, gap } = spread(pins, W - GUTTER * u, u, dpr);
  const pad = snap(PAD * u), size = { out: each.out - clamp(snap(each.out * 0.1), 1 / dpr, 6 * u), in: each.in - clamp(snap(each.in * 0.25), 1 / dpr, 3 * u) };
  const a = new Map(), b = new Map(), beds = [], bands = [];
  let x = GUTTER * u;
  p.bands.forEach((band, i) => {
    let at = snap(x), upper = null, lower = null, home = null;
    for (const g of pins[i]) {
      const w = g.n * each[g.kind];
      if (g.kind === 'home') home = { x: at, w: Math.max(1 / dpr, snap(at + w) - at), n: g.n, each: each.home, slit: each.home * dpr >= TEETH ? 1 / dpr : 0 };
      else g.cards.forEach((c, k) => (g.kind === 'out' ? a : b).set(c.key, at + k * each[g.kind] + size[g.kind] / 2));
      if (g.kind === 'out') beds.push({ from: g.cards[0].from, to: g.cards[0].to, x: at - pad, w: w - each.out + size.out + 2 * pad });
      if (g.kind !== 'in') upper = upper ?? at;
      if (g.kind !== 'out') lower = lower ?? at;
      at = snap(at + w + SEAM * u);
    }
    bands.push({ band, x: snap(x), end: i < n - 1 ? x + widths[i] + gap - 10 * u : W, home, given: band.home + sum(groups[i], (l) => l.length), served: band.home + sum(groups, (row) => row[i].length), top: upper ?? snap(x), bottom: lower ?? snap(x) });
    x += widths[i] + gap;
  });
  const lines = lineUp(bands, u), rows = Math.max(...lines.map((l) => l.rows)), top = HEAD * u + pad, y1 = snap(H - (LOW + FOOT + [6, 28, 41][rows]) * u), tall = snap(clamp((y1 - top) * 0.3, 36 * u, 62 * u));
  bands.forEach((s, i) => { s.line = lines[i]; });
  const m = { W, H, u, pitch: each.out, foot: each.in, wide: size.out, pin: size.in, pad, top, tall, y0: top + tall + pad, y1, low: LOW * u, wait: y1 + (LOW + FOOT + 12) * u, feet: feetOf(bands, u), beds, bands };
  return Object.assign(m, route(groups, a, b, m));
}

/** How the sums below are written so that each has room in its band: with what they gained or gave in words, without the words, or smaller as well. */
function feetOf(bands, u) {
  const digits = (n) => num(Math.abs(n)).length, spare = bands.map((b) => (b.end - b.x) / u - 21 * digits(b.served) - (b.served === b.given ? 0 : 31 + 21 * digits(b.served - b.given))), least = Math.min(...spare);
  return least < 0 ? 'is-bare is-small' : bands.some((b, i) => b.served !== b.given && spare[i] < 44) ? 'is-bare' : '';
}

/**
 * The requests of every project as places in a line, each as wide as the cards it asks for. They are made a little smaller, all
 * alike, if every line then fits in one row. Otherwise it has two at most.
 */
function lineUp(bands, u) {
  const rooms = bands.map((s) => s.end - s.bottom - 40 * u), each = clamp(Math.min(...bands.map((s, i) => rooms[i] / Math.max(1, sum(s.band.waits, (q) => q.gpus)))), 5 * u, 13 * u), gap = Math.max(1.2, each * 0.2);
  return bands.map(({ band: { waits } }, i) => {
    const per = Math.max(1, Math.floor(rooms[i] / each + 0.01)), places = [];
    let col = 0, row = 0;
    for (const { key, gpus } of waits) {
      const n = Math.min(gpus, per);
      if (col + n > per) { col = 0; row++; }
      if (row > 1) break;
      places.push({ key, x: col * each, w: n * each - gap, row });
      col += n;
    }
    return { rows: waits.length ? Math.min(2, row + 1) : 0, places, end: Math.max(0, ...places.map((r) => r.x + r.w)) };
  });
}

/**
 * The way of every wire. They go in bundles, and each bundle runs across at a height of its own, the ones that go far above the
 * others; two that do not meet share one.
 */
function route(groups, a, b, m) {
  const { u, y0, y1 } = m, bundles = [], shelves = [], wires = new Map(), ends = (cards, at) => { const xs = cards.map((c) => at.get(c.key)); return [Math.min(...xs), Math.max(...xs)]; };
  groups.forEach((row, i) => row.forEach((cards, j) => {
    if (i === j || !cards.length) return;
    const up = ends(cards, a), down = ends(cards, b);
    bundles.push({ i, j, cards, right: j > i, up, down, from: Math.min(up[0], down[0]) - 8 * u, to: Math.max(up[1], down[1]) + 8 * u });
  }));
  bundles.sort((p, q) => Math.abs(q.i - q.j) - Math.abs(p.i - p.j) || p.from - q.from);
  for (const q of bundles) {
    let shelf = shelves.find((s) => s.every((o) => o.to <= q.from || o.from >= q.to));
    if (!shelf) shelves.push(shelf = []);
    shelf.push(q);
  }
  // The shelves as far apart as a number is high, if there is room, and the wires of one as near as their contacts stand.
  const deep = shelves.map((s) => Math.max(...s.map((q) => q.cards.length))), all = sum(deep), seams = shelves.length - 1, room = y1 - y0 - 44 * u;
  const step = clamp((room - seams * 15 * u) / Math.max(1, all), 1.5, Math.min(m.foot, 9 * u)), apart = clamp((room - all * step) / Math.max(1, seams), step, 26 * u), bend = clamp(step * 1.6, 5 * u, 14 * u);
  let top = (y0 + y1 - all * step - seams * apart) / 2;
  shelves.forEach((s, level) => {
    for (const q of s) {
      const n = q.cards.length;
      Object.assign(q, { level, half: n / 2 * step, y: top + n / 2 * step });
      q.cards.forEach((card, k) => wires.set(card.key, { card, bundle: q, a: a.get(card.key), b: b.get(card.key), y: top + ((q.right ? n - 1 - k : k) + 0.5) * step }));
    }
    top += deep[level] * step + apart;
  });
  const way = { bundles, wires, step, bend, thick: clamp(step * 0.4, 1.25, 3.5 * u) };
  number(Object.assign({}, m, way));
  return way;
}

/* ---- where the numbers stand */

/** What a bundle covers: its pieces down, across and down again, as boxes. */
const covers = (q, { y0, y1, thick: t }) => [
  { q, x0: q.up[0] - t, x1: q.up[1] + t, y0, y1: q.y + q.half }, { q, x0: q.down[0] - t, x1: q.down[1] + t, y0: q.y - q.half, y1 },
  { q, x0: Math.min(q.up[0], q.down[0]), x1: Math.max(q.up[1], q.down[1]), y0: q.y - q.half, y1: q.y + q.half }];

/** The longest part of a stretch that no block reaches into. */
function longest([from, to], blocks) {
  let list = [[from, to]];
  for (const [x0, x1] of blocks) list = list.flatMap(([p, q]) => [[p, Math.min(q, x0)], [Math.max(p, x1), q]].filter(([s, t]) => t > s));
  return list.reduce((s, t) => t[1] - t[0] > s[1] - s[0] ? t : s, [0, 0]);
}

/**
 * The number of a bundle stands on a straight piece of its way that crosses nothing, so that every wire can be followed from end to end: in the
 * middle of the longest such piece across, else on one that goes down. q.at: {x, y, w, h}, or null: there is no room, but the wires can
 * still be counted, and pointed at.
 */
function number(m) {
  const { u, bundles, bands, bend } = m, taken = [...bands.filter((b) => b.home).map((b) => ({ x0: b.home.x, x1: b.home.x + b.home.w, y0: m.y0, y1: m.y1 })), ...bundles.flatMap((q) => covers(q, m))], air = 5 * u;
  const near = (q, x0, x1, y0, y1) => taken.filter((o) => o.q !== q && o.x0 < x1 + air && o.x1 > x0 - air && o.y0 < y1 + air && o.y1 > y0 - air);
  for (const q of bundles) {
    const n = q.cards.length, w = broad(n, u), ht = high(n, m.step, u), level = q.right ? [q.up[1] + bend, q.down[0] - bend] : [q.down[1] + bend, q.up[0] - bend];
    const over = longest(level, near(q, level[0], level[1], q.y - ht / 2, q.y + ht / 2).map((o) => [o.x0 - air, o.x1 + air]));
    q.at = over[1] - over[0] >= w + 14 * u ? { x: (over[0] + over[1]) / 2, y: q.y, w, h: ht } : null;
    for (const [xs, ys] of [[q.down, [q.y + q.half + bend, m.y1 - 4 * u]], [q.up, [m.y0 + 4 * u, q.y - q.half - bend]]]) {
      if (q.at) break;
      const x = (xs[0] + xs[1]) / 2, across = Math.max(w, xs[1] - xs[0] + m.thick + 6 * u), down = across > 64 * u ? [0, 0] : longest(ys, near(q, x - across / 2, x + across / 2, ys[0], ys[1]).map((o) => [o.y0 - air, o.y1 + air]));
      if (down[1] - down[0] >= 32 * u) q.at = { x, y: (down[0] + down[1]) / 2, w: across, h: 21 * u };
    }
    if (q.at) taken.push({ x0: q.at.x - q.at.w / 2, x1: q.at.x + q.at.w / 2, y0: q.at.y - q.at.h / 2, y1: q.at.y + q.at.h / 2 });
  }
  // In a crowd a single wire goes without its number: it is one wire.
  if (bundles.some((q) => !q.at)) for (const q of bundles) if (q.cards.length === 1) q.at = null;
}

/** The box of a number on its bundle. Its upper and lower edge run between two wires, or beside all of them, and never along one. */
const broad = (n, u) => (12 + 10 * num(n).length) * u;
function high(n, step, u) {
  const odd = n % 2 / 2;
  return n * step <= 21 * u ? 21 * u : 2 * step * (Math.ceil(9 * u / step - odd) + odd);
}

/* ------------------------------------------------------------- the drawing */

/** The way of one wire as points: down, over with cut corners, and down again. */
function wayOf(w, m) {
  const d = w.b - w.a, c = Math.min(m.bend, Math.abs(d) / 2), s = Math.sign(d);
  return c < 0.3 ? [[w.a, m.y0], [w.b, m.y1]] : [[w.a, m.y0], [w.a, w.y - c], [w.a + s * c, w.y], [w.b - s * c, w.y], [w.b, w.y + c], [w.b, m.y1]];
}

function line(ctx, points, color, width) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.beginPath();
  points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
  ctx.stroke();
}

const lengthOf = (points) => points.reduce((s, [x, y], i) => i ? s + Math.hypot(x - points[i - 1][0], y - points[i - 1][1]) : 0, 0);

/** How far a point is from a wire. */
function distance(points, x, y) {
  let best = Infinity;
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1], dx = points[i][0] - x0, dy = points[i][1] - y0, t = clamp(((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy || 1), 0, 1);
    best = Math.min(best, Math.hypot(x - x0 - t * dx, y - y0 - t * dy));
  }
  return best;
}

/* A card without work, or one that has not begun to: a sign takes the place of its reading. */
const isOff = (c) => c.state === 'idle' || c.state === 'stall' || c.state === 'new';
const sameWay = (a, b) => a.wires.size === b.wires.size && a.y0 === b.y0 && a.y1 === b.y1 && [...b.wires].every(([key, w]) => { const o = a.wires.get(key); return o && o.a === w.a && o.b === w.b && o.y === w.y; });

function signOf(state) {
  const svg = svgEl('svg', { class: 'ic', viewBox: '0 0 18 18', 'aria-hidden': 'true' });
  svg.appendChild(svgEl('path', { d: { stall: PAUSE, new: START }[state] || RING }));
  return svg;
}

function build(host, first) {
  // m: the plan. was: the one before it, while the wires move from there. shown: how far the wires have grown at first.
  let p = first, m = null, was = null, moved = 1, shown = 0, theme = 0, hot = null, over = null, at = null;
  const parts = new Map(), layer = el('div', { class: 'x-layer' }), cv = canvas(host, (ctx, W, H, dpr) => {
    if (!m || m.W !== W || m.H !== H) layout(W, H, dpr);
    else if (theme !== themeVersion()) place();
    paint(ctx);
  });
  host.setAttribute('role', 'group');
  host.appendChild(layer);
  let stop = animate(620, (k) => { shown = k; cv.repaint(); });

  function layout(W, H, dpr) {
    m = plan(p, W, H, unit(), dpr);
    was = null;
    host.classList.add('is-still');
    place();
    requestAnimationFrame(() => host.classList.remove('is-still'));
  }

  /* ---- the bands, the wires, the contacts, and what waits */

  /** What is pointed at, or else what is picked, stands out and passes over the rest; the other lent cards step back. */
  const meant = ({ from, to }) => { const q = over || p.picked; return !q || ((!q.from || q.from === from) && (!q.to || q.to === to)); };
  /** Only a card that computes is lit. One that is lent and does nothing is a dead wire, thin and grey. */
  const isDead = (c) => c.state === 'idle' || c.state === 'stall';
  const colorOf = (c) => isDead(c) ? tone('--ink-4') : c.shade === null ? tone('--ink-3') : ramp(...p.ramp)(Math.max(0.3, c.shade));
  const thickOf = (c) => isDead(c) ? Math.max(1, m.thick / 2) : m.thick;

  /** A wire on its way from where it was. */
  function between(w) {
    const o = was && moved < 1 ? was.wires.get(w.card.key) : null, mid = (a, b) => a + (b - a) * moved;
    return o ? { a: mid(o.a, w.a), b: mid(o.b, w.b), y: mid(o.y, w.y) } : w;
  }

  function paint(ctx) {
    ctx.lineJoin = 'round';
    ctx.globalAlpha = 1;
    for (const { home } of m.bands) if (home) {
      ctx.fillStyle = tone('--hover');
      ctx.fillRect(home.x, m.top + m.tall, home.w, m.y1 - m.top - m.tall);
      comb(ctx, home, m.top, m.tall, '--m0');
    }
    for (const q of m.bundles.slice().sort((s, t) => meant(s.cards[0]) - meant(t.cards[0]) || t.level - s.level)) bundle(ctx, q);
    if (hot && m.wires.has(hot)) {
      const w = m.wires.get(hot), way = wayOf(between(w), m);
      line(ctx, way, tone('--ink'), m.thick + 2.5);
      line(ctx, way, colorOf(w.card), m.thick);
    }
    for (const w of m.wires.values()) contact(ctx, w);
    for (const b of m.bands) {
      if (b.home) comb(ctx, b.home, m.y1, m.low, '--strip');
      for (const r of b.line.places) outline(ctx, b.bottom + r.x, m.wait + r.row * 13 * m.u, r.w, PLACE * m.u, tone('--ink-3'), 1);
    }
  }

  /** The cards that stay at home, side by side: a hair of the plate shows between two of them. */
  function comb(ctx, { x, w, n, each, slit }, y, ht, color) {
    ctx.fillStyle = tone(color);
    if (!slit) ctx.fillRect(x, y, w, ht);
    else for (let k = 0; k < n; k++) ctx.fillRect(x + k * each, y, each - slit, ht);
  }

  /** The wires on one way. They pass over what they cross: it is cut away beside every wire, and between two of them where hardly
   *  anything of it would be left. */
  function bundle(ctx, q) {
    const ways = q.cards.map((c) => wayOf(between(m.wires.get(c.key)), m)), beside = m.thick + 2 * CUT * m.u;
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'destination-out';
    for (const way of ways) line(ctx, way, '#000', beside);
    if (ways.length > 1) for (const [piece, apart] of [[(way) => way.slice(0, 2), m.pitch], [(way) => way.slice(-2), m.foot]]) if (apart < beside + SPECK * m.u) ways.forEach((way) => line(ctx, piece(way), '#000', apart + 1));
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = meant(q.cards[0]) ? 1 : DIM;
    ways.forEach((way, k) => {
      if (shown < 1) { const all = lengthOf(way); ctx.setLineDash([all * shown, all]); }
      line(ctx, way, colorOf(q.cards[k]), thickOf(q.cards[k]));
      ctx.setLineDash([]);
    });
    ctx.globalAlpha = 1;
  }

  function contact(ctx, w) {
    ctx.globalAlpha = meant(w.card) ? 1 : DIM * 2;
    ctx.fillStyle = shown === 1 ? colorOf(w.card) : tone('--strip');
    ctx.fillRect(between(w).b - m.pin / 2, m.y1, m.pin, m.low);
    ctx.globalAlpha = 1;
  }

  /* ---- the cards, the names and the figures */

  /** The element that is called `key`, made when it is new. What place() does not ask for is removed. */
  function part(key, tag, cls) {
    let node = parts.get(key);
    if (!node || node.localName !== tag) {
      if (node) node.remove();
      parts.set(key, node = el(tag, tag === 'button' ? { type: 'button' } : null));
      node.rank = ORDER.indexOf(cls.split(' ')[0]);
      layer.insertBefore(node, [...layer.children].find((o) => o.rank > node.rank) || null);
    }
    node.className = cls;
    node.wanted = true;
    return node;
  }

  function set(node, x, y, w, ht) {
    node.style.translate = `${x.toFixed(2)}px ${y.toFixed(2)}px`;
    if (w !== undefined) node.style.width = w.toFixed(2) + 'px';
    if (ht !== undefined) node.style.height = ht.toFixed(2) + 'px';
  }

  function place() {
    theme = themeVersion();
    for (const node of parts.values()) node.wanted = false;
    host.setAttribute('aria-label', p.label);
    m.order = p.cards.slice().sort((s, t) => m.wires.get(s.key).a - m.wires.get(t.key).a).map((c) => c.key);
    if (!m.order.includes(at)) at = m.order[0];
    names();
    m.beds.forEach(bed);
    m.bands.forEach(home);
    p.cards.forEach(tile);
    m.bundles.forEach(count);
    stand(m.bands.flatMap((b) => [[head(b), b, 'top', 0], [foot(b), b, 'bottom', m.y1 + m.low + 9 * m.u]]));
    m.bands.forEach(waits);
    for (const [key, node] of parts) if (!node.wanted) { node.remove(); parts.delete(key); }
  }

  /** What the rows are called, each on the line of the figures it names. */
  function names() {
    const { u } = m, middles = [m.top + m.tall / 2, m.bands.some(isTold) && m.top + m.tall + 12 * u, m.y1 + m.low + 24 * u, p.bands.some((b) => b.waits.length) && m.wait + PLACE / 2 * u];
    p.rows.forEach((text, i) => {
      if (middles[i] === false) return;
      const node = part('row ' + i, 'span', 'x-row');
      node.textContent = text;
      set(node, 0, middles[i] - 9 * u);
    });
  }

  /** The basin the lent cards of one way stand in. */
  function bed(b) {
    const picked = p.picked && (!p.picked.from || p.picked.from === b.from) && (!p.picked.to || p.picked.to === b.to);
    set(part(`bed ${b.from} > ${b.to}`, 'i', classes('tray', picked && 'is-picked')), b.x, m.top - m.pad, b.w, m.tall + 2 * m.pad);
  }

  /** The cards that stay at home, all as one, and below them how many there are, where that has room. */
  const isTold = (b) => !!b.home && b.home.w >= 32 * m.u;
  function home(b) {
    if (!b.home) return;
    const { id, name, home: n } = b.band, node = part('home ' + id, 'button', 'x-home');
    node.replaceChildren(el('span', null, isTold(b) ? num(n) + ' 张' : ''));
    node.setAttribute('aria-label', join(name, `的 ${num(n)} 张卡在跑自己的任务`));
    node.onclick = () => p.onHome(id);
    node.onpointermove = (e) => showTip(host, e.clientX, e.clientY, p.tipHome(id));
    node.onfocus = () => { const box = node.getBoundingClientRect(); if (node.matches(':focus-visible')) showTip(host, box.right, box.bottom, p.tipHome(id)); };
    node.onpointerleave = node.onblur = () => hideTip(host);
    set(node, b.home.x, m.top, b.home.w, m.tall + 21 * m.u);
  }

  /**
   * Puts the texts of the bands, as [node, band, 'top' or 'bottom', y], at their pins if there is room; else where the band
   * begins, or, when that is far away, as near as they fit. The band keeps where they stand. All are measured at once, so that
   * the page is laid out only once.
   */
  function stand(texts) {
    for (const [node] of texts) node.style.maxWidth = '';
    const wide = texts.map(([node]) => node.offsetWidth);
    texts.forEach(([node, b, side, y], i) => {
      const last = b.end - wide[i];
      if (b[side] > last) b[side] = last - b.x < LEAST * m.u ? b.x : last;
      node.style.maxWidth = (b.end - b[side]).toFixed(1) + 'px';
      set(node, b[side], y);
    });
  }

  const figure = (n) => el('b', { class: n ? 'num' : 'num is-nil' }, num(n));

  /** The name of a project and how many cards are its own, above them. */
  function head(b) {
    const { id, name, color } = b.band, lends = m.bundles.some((q) => m.bands[q.i] === b);
    const node = part('head ' + id, lends ? 'button' : 'div', classes('x-head', isPicked(id, null) && 'is-on'));
    node.replaceChildren(el('span', { class: 'x-name', title: name }, el('i', { class: 'sw', style: { '--c': color } }), el('span', null, name)), figure(b.given));
    pointed(node, lends, id, null);
    return node;
  }

  /** What works for a project, below its contacts, and what it gained or gave by the exchange. */
  function foot(b) {
    const { id } = b.band, net = b.served - b.given, borrows = m.bundles.some((q) => m.bands[q.j] === b);
    const node = part('foot ' + id, borrows ? 'button' : 'div', classes('x-foot', m.feet, isPicked(null, id) && 'is-on'));
    node.replaceChildren(figure(b.served), net ? el('span', { class: 'num' }, signed(net)) : '', net ? el('small', null, net > 0 ? '净借入' : '净借出') : '');
    pointed(node, borrows, null, id);
    return node;
  }

  /** How many cards go one way, on their wires. */
  function count(q) {
    if (!q.at) return;
    const from = p.bands[q.i], to = p.bands[q.j], node = part(`${from.id} > ${to.id}`, 'button', classes('x-count num', isPicked(from.id, to.id) && 'is-on', !meant(q.cards[0]) && 'is-dim'));
    node.textContent = num(q.cards.length);
    node.setAttribute('aria-label', join(from.name, `的 ${num(q.cards.length)} 张卡在给`, to.name, '跑'));
    pointed(node, true, from.id, to.id);
    set(node, q.at.x - q.at.w / 2, q.at.y - q.at.h / 2, q.at.w, q.at.h);
  }

  /** The cards a project asks for, beside their places. The button reaches over the places, which are drawn on the canvas. */
  function waits({ band, bottom, line }) {
    if (!band.waits.length) return;
    const { u } = m, node = part('wait ' + band.id, 'button', 'x-wait');
    const placeAt = (e) => { const b = node.getBoundingClientRect(), dx = e.clientX - b.left, row = e.clientY - b.top < 16 * u ? 0 : 1; return (line.places.find((r) => r.row === row && dx >= r.x - 1 && dx <= r.x + r.w + 1) || {}).key || null; };
    node.textContent = band.asks;
    node.setAttribute('aria-label', join(band.name, `在排队，要 ${band.asks}`));
    node.onclick = () => p.onWait(band.id);
    node.onpointermove = (e) => showTip(host, e.clientX, e.clientY, p.tipWait(band.id, placeAt(e)));
    node.onfocus = () => { const b = node.getBoundingClientRect(); if (node.matches(':focus-visible')) showTip(host, b.right, b.bottom, p.tipWait(band.id, null)); };
    node.onpointerleave = node.onblur = () => hideTip(host);
    node.style.paddingLeft = (line.end + 7 * u).toFixed(1) + 'px';
    set(node, bottom, m.wait - 4 * u, undefined, (line.rows > 1 ? 31 : 18) * u);
  }

  function tile(c) {
    const { u, wide, tall } = m, off = isOff(c), fill = off || c.shade === null ? null : ramp(...p.ramp)(c.shade), large = wide >= LARGE * u;
    const node = part(c.key, 'button', classes('tile', off && 'is-off', c.state === 'new' && 'is-new', !off && !fill && 'is-none', large && 'is-large', wide < SLIM * u && 'is-slim', wide < CLOSE * u && 'is-close', c.text.length > 2 && 'is-long', c.key === hot && 'is-over', !meant(c) && 'is-dim'));
    node.dataset.key = c.key;
    node.tabIndex = c.key === at ? 0 : -1;
    node.setAttribute('aria-label', c.label);
    node.style.setProperty('--rad', corner(Math.min(wide, tall)).toFixed(1) + 'px');
    node.style.setProperty('--b', fill || 'transparent');
    node.style.setProperty('--on', fill ? inkOn(fill) : 'inherit');
    node.replaceChildren(...(large ? [off ? signOf(c.state) : el('b', null, c.text), el('i', null, c.tail)] : off ? wide >= 8 * u ? [signOf(c.state)] : [] : wide >= READ * u ? [c.text] : []));
    set(node, m.wires.get(c.key).a - wide / 2, m.top, wide, tall);
  }

  /* ---- pointing and picking */

  const isPicked = (from, to) => !!p.picked && (p.picked.from || null) === from && (p.picked.to || null) === to;

  /** Singles out the wires of what is pointed at, with their cells and their number. */
  function single(what) {
    over = what;
    for (const c of p.cards) for (const key of [c.key, `${c.from} > ${c.to}`]) if (parts.has(key)) parts.get(key).classList.toggle('is-dim', !meant(c));
    cv.repaint();
  }

  /** Pointing at a name, a sum or a number singles out its wires; a click keeps them. */
  function pointed(node, can, from, to) {
    const say = (x, y) => showTip(host, x, y, p.tipOf(from, to)), leave = () => { single(null); hideTip(host); };
    node.onclick = can ? () => p.onPick(from, to) : null;
    node.onpointermove = can ? (e) => { if (!over) single({ from, to }); say(e.clientX, e.clientY); } : null;
    node.onfocus = can ? () => { if (!node.matches(':focus-visible')) return; const b = node.getBoundingClientRect(); single({ from, to }); say(b.right, b.bottom); } : null;
    node.onpointerleave = node.onblur = can ? leave : null;
  }

  /** What is meant at a point: {key} of a card, by its cell or its wire, or {home} of a band. */
  function find(e) {
    const node = e.target.closest('.tile');
    if (node) return { key: node.dataset.key };
    if (e.target !== cv.node || !m) return {};
    const box = host.getBoundingClientRect(), x = e.clientX - box.left, y = e.clientY - box.top;
    let best = 5 * m.u, key = null;
    if (y < m.y0 || y > m.y1 + m.low) return {};
    for (const [k, w] of m.wires) { const d = distance(wayOf(w, m), x, y); if (d < best) { best = d; key = k; } }
    const band = key ? null : m.bands.find((b) => b.home && x >= b.home.x - 2 && x <= b.home.x + b.home.w + 2);
    return { key, home: band ? band.band.id : null };
  }

  function point(key) {
    if (hot === key) return;
    for (const k of [hot, key]) if (parts.has(k)) parts.get(k).classList.toggle('is-over', k === key);
    hot = key;
    cv.repaint();
  }
  const meet = (key) => { point(key); p.onHot(key); };

  host.addEventListener('pointermove', (e) => {
    if (e.target.closest('.x-head, .x-foot, .x-count, .x-wait, .x-home')) { meet(null); return; }
    const { key, home } = find(e);
    meet(key || null);
    cv.node.style.cursor = key || home ? 'pointer' : '';
    if (key) showTip(host, e.clientX, e.clientY, p.tip(key)); else if (home) showTip(host, e.clientX, e.clientY, p.tipHome(home)); else hideTip(host);
  });
  host.addEventListener('pointerleave', () => { meet(null); hideTip(host); });
  host.addEventListener('click', (e) => {
    const { key, home } = find(e), w = key && m.wires.get(key);
    if (home) p.onHome(home);
    else if (w && e.target !== cv.node) p.onOpen(key, e.target.closest('.tile'));
    else if (w) p.onPick(w.card.from, w.card.to);
  });
  host.addEventListener('focusin', (e) => {
    const key = e.target.dataset.key, box = e.target.getBoundingClientRect();
    if (!key || !e.target.matches(':focus-visible')) return;
    meet(key);
    showTip(host, box.right, box.bottom, p.tip(key));
  });
  host.addEventListener('focusout', () => { meet(null); hideTip(host); });
  host.addEventListener('keydown', (e) => {
    const i = m.order.indexOf(e.target.dataset.key), to = i < 0 ? null : { ArrowRight: m.order[i + 1], ArrowLeft: m.order[i - 1], Home: m.order[0], End: m.order[m.order.length - 1] }[e.key];
    if (!to) return;
    e.preventDefault();
    parts.get(at).tabIndex = -1;
    parts.get(at = to).tabIndex = 0;
    parts.get(to).focus();
  });

  return {
    update(next) {
      const same = next.cards === p.cards && next.bands === p.bands && next.ramp === p.ramp, chose = next.picked !== p.picked;
      p = next;
      if (!m) return;
      if (p.hot !== hot) point(p.hot);
      if (same && !chose) return;
      if (!same) {
        was = m;
        m = plan(p, m.W, m.H, unit(), Math.min(3, window.devicePixelRatio || 1));
      }
      place();
      if (same || sameWay(was, m)) { cv.repaint(); return; }
      stop();
      shown = 1;
      stop = animate(460, (k) => { moved = k; cv.repaint(); });
    },
    destroy() { stop(); cv.destroy(); hideTip(host); },
  };
}

export const Exchange = island({ create: build });
