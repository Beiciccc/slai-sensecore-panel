/* The wall: one tile per card, in a tray per group; requests that wait stand in the same tray as outlines.
 *
 * h(Wall, {
 *   label,
 *   groups: [{id, name, color, tray, value, note,        the two figures above the tray
 *             cards: [{key, v: 0…1 or null, text, tail: a second line on large tiles, head: what stands before it where there is room, level: 0…1, how much memory a card without work
 *             holds, state: 'ok'|'idle'|'stall'|'none', label, mark: colour of a small square on the tile,
 *             flag: 'idle' or 'stall', a small sign beside a reading that does not say it,
 *             name, hist: [0…1 or null], word: with a handful of cards each tile is a plate with these on it; of several words
 *             those are seen that have room}],
 *             queue: [{key, gpus, label}]}],
 *   ramp: ['--u', 4], numbers: true to write each card's text on its tile,
 *   selected: key, over: key that is pointed at in another chart, focus: Set of keys that are meant (the others step back) or null,
 *   tip: (key) => content of the tooltip, onPick(key), onHover(key or null), onGroup(id),
 *   gutter: room at the left of the trays, lanes: an object of lanes() that is told where every tray stands,
 *   head: height of the line above the trays, narrow: the least width of a tray, max: the largest tile,
 *   sides: ['a', 'b']                                    the die: one row per group, its cards at the left or the right of its name
 *   apart: a word below the cards that stand beside the name
 * })
 * On the die a card says where it stands with `side` (0, 1, or -1: beside the name). A group may have
 * lost: [{key, side, label}], the places of cards that were taken a short while ago.
 * The host's height is given by the page, and the trays fill it.
 *
 * The tiles are buttons, so they can be reached and read without a pointer; the arrow keys move between them.
 */

import { classes, el, island, svgEl } from '../core/dom.js';
import { unit } from '../core/size.js';
import { endsIn, hideTip, ramp, rgb, showTip, wide } from './core.js';
import { cameFrom, tracked } from './flight.js';
import { GONE, PAUSE, RING, START } from './tile.js';

/** Where the trays stand, for a chart below them that continues each tray. */
export function lanes() {
  const all = new Set();
  let at = new Map(), last = '';
  return {
    get: () => at,
    set(next) { const now = [...next].map(([k, b]) => [k, b.x, b.w, b.each].map((v) => typeof v === 'number' ? v.toFixed(2) : v).join('/')).join(); at = next; if (now === last) return; last = now; for (const f of all) f(); },
    on(f) { all.add(f); return () => all.delete(f); },
  };
}

const luminance = ([r, g, b]) => {
  const f = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
};

/** Black or white, whichever has more contrast on a colour: 4.5 to 1 or better on every one (the sheen of a tile is allowed for). */
export const inkOn = (color) => luminance(rgb(color)) < 0.172 ? '#ffffff' : '#000000';

function sign(state) {
  const svg = svgEl('svg', { class: 'ic', viewBox: '0 0 18 18', 'aria-hidden': 'true' });
  svg.appendChild(svgEl('path', { d: { stall: PAUSE, gone: GONE, new: START }[state] || RING, class: state === 'gone' ? 'f' : null }));
  return svg;
}

/** The course of a card as a path of thin columns in a box of 100 × 100; hist: values from 0 to 1, or null. */
export function sparkOf(hist, n = 40) {
  if (!hist || !hist.length) return '';
  const k = Math.max(1, Math.ceil(hist.length / n)), out = [];
  for (let i = hist.length % k; i < hist.length; i += k) { const got = hist.slice(i, i + k).filter((v) => typeof v === 'number'); out.push(got.length ? got.reduce((a, b) => a + b, 0) / got.length : null); }
  const w = 100 / out.length;
  return out.map((v, i) => v === null ? '' : `M${(i * w).toFixed(2)} 100v${(-Math.max(2, v * 100)).toFixed(1)}h${(w * 0.78).toFixed(2)}v${Math.max(2, v * 100).toFixed(1)}z`).join('');
}
/* A handful of cards may stand as plates, the fewer the broader; with more of them they become tiles. */
const PLATE = [100, 56];
const roomFor = (n) => n <= 4 ? { max: 104, broad: 3.1 } : n <= 9 ? { max: 96, broad: 2.3 } : n <= 18 ? { max: 92, broad: 1.75 } : null;

/** The width of a tile when trays with these numbers of columns fill the width; no tray is narrower than its heading. */
function fill(cols, least, W, { gap, pad, between }) {
  const pinned = cols.map(() => false), all = W - between * (cols.length - 1);
  for (;;) {
    let n = 0, fixed = 0, open = 0;
    cols.forEach((c, i) => { if (pinned[i]) fixed += least[i]; else { n += c; open++; } });
    if (!open) {
      // Few cards: every heading is wider than its tiles, and the trays share the width by their headings.
      const k = all / fixed, wide = least.map((w) => w * k);
      return { size: Math.min(...cols.map((c, i) => (wide[i] - 2 * pad + gap) / c - gap)), wide };
    }
    const size = (all - fixed - 2 * pad * open - gap * (n - open)) / n;
    let more = false;
    cols.forEach((c, i) => { if (!pinned[i] && c * (size + gap) - gap + 2 * pad < least[i]) { pinned[i] = true; more = true; } });
    if (!more) return { size, wide: cols.map((c, i) => pinned[i] ? least[i] : c * (size + gap) - gap + 2 * pad) };
  }
}

/** Cut the groups into `lines` runs of about the same number of tiles. */
function cut(counts, lines) {
  const cuts = [], total = counts.reduce((a, b) => a + b, 0), n = counts.length;
  let run = [], sum = 0, left = lines;
  counts.forEach((c, i) => {
    run.push(i);
    sum += c;
    if (left > 1 && sum >= total / lines * (lines - left + 1) - c / 2 && n - i - 1 >= left - 1) { cuts.push(run); run = []; left--; }
  });
  if (run.length) cuts.push(run);
  return cuts;
}

/**
 * How many rows and columns the trays get. The trays fill the whole field, so a tile may be a little wider than high; the
 * numbers of rows are chosen at which it is closest to its best shape. When one line of trays makes the tiles too small
 * (a narrow window, many groups), there are two or three. least: the width each heading needs.
 */
export function arrange(counts, least, W, H, o) {
  const { gap, pad, between, head, max, shape = 1.06 } = o, all = counts.reduce((a, b) => a + b, 0);
  let best = null;
  for (let lines = 1; lines <= Math.min(3, counts.length); lines++) {
    const cuts = cut(counts, lines), own = cuts.map((ids) => ids.map((i) => least[i])), rows = cuts.map(() => 1);
    const room = H - between * (cuts.length - 1) - cuts.length * (head + 2 * pad - gap), about = Math.sqrt(W * Math.max(room, 40) / all);
    let tried = '';
    // `s` is the width a tile should have; the wider it is, the more rows a line needs.
    for (let s = about * 0.4; s < Math.min(W, about * 2.4); s *= 1.06) {
      const sides = cuts.map((ids, l) => {
        for (;; rows[l]++) {
          const cols = ids.map((i) => Math.ceil(counts[i] / rows[l])), f = fill(cols, own[l], W, o);
          if (f.size >= s || cols.every((c) => c === 1)) return { ids, cols, rows: rows[l], size: f.size, wide: f.wide };
        }
      });
      const key = rows.join();
      if (key === tried) continue;
      tried = key;
      const tall = room / rows.reduce((a, b) => a + b, 0) - gap;
      if (tall < 3 && best) break;
      // Never much higher than wide, nor much wider than high: what is left over stays free in the tray.
      const wide = Math.min(...sides.map((x) => x.size)), h = Math.max(2, Math.min(tall, max, wide * (o.broad ? 0.9 : 1.15)));
      let cost = 0, waste = 0;
      for (const x of sides) {
        cost = Math.max(cost, Math.abs(Math.log(Math.min(x.size, max * (o.broad || 1.2)) / Math.min(tall, max) / shape)));
        x.ids.forEach((i, k) => { if (x.cols[k] > 1) waste += x.rows * x.cols[k] - counts[i]; });
      }
      const worth = Math.log(Math.sqrt(h * Math.min(wide, h * (o.broad || 1.45)))) - cost - 0.9 * waste / all - 0.14 * (lines - 1);
      if (!best || worth > best.worth) best = { worth, tall, h, lines: sides };
    }
  }
  return best;
}

/**
 * The die: rows of cells to both sides of a column of names, filled from the middle outwards, so that the length of a block
 * is the number of cards. counts: [[left, right]] per row; o: {gap, pad, between, label, gutter, max, high: least height per row}.
 * → {cols, w, h, rows, tall, top}: the cells are as large as the field allows.
 */
export function arrangeDie(counts, W, H, o) {
  const S = Math.max(1, counts[0] ? counts[0].length : 1), R = counts.length, wide = (W - o.label - o.gutter * S) / S, room = H - o.between * (R - 1);
  let best = null;
  for (let c = 1; c <= 80; c++) {
    const w = (wide - 2 * o.pad + o.gap) / c - o.gap;
    if (w < 4 && best) break;
    const rows = counts.map((n) => Math.max(1, ...n.map((k) => Math.ceil(k / c)))), high = rows.map((r, i) => r > 1 ? o.high[i] : Math.min(o.high[i], o.line)), pinned = rows.map(() => false);
    let h = 0;
    for (;;) {
      let fixed = 0, open = 0, n = 0;
      rows.forEach((r, i) => { if (pinned[i]) fixed += high[i]; else { open += r; n++; } });
      h = open ? (room - fixed - n * (2 * o.pad - o.gap)) / open - o.gap : Math.min(...rows.map((r, i) => (high[i] - 2 * o.pad + o.gap) / r - o.gap));
      let more = false;
      if (open) rows.forEach((r, i) => { if (!pinned[i] && r * (h + o.gap) - o.gap + 2 * o.pad < high[i]) { pinned[i] = true; more = true; } });
      if (!more) break;
    }
    if (h < 3) continue;
    const tall = Math.min(h, o.max, w * 1.12), broad = Math.min(w, o.max * (o.broad ? o.broad : 1.15), tall * (o.broad || 1.3)), worth = Math.sqrt(tall * broad) - 0.12 * Math.abs(tall - broad);
    if (!best || worth > best.worth) best = { worth, cols: c, w: broad, h: tall, rows, high };
  }
  if (!best) return null;
  const tall = best.rows.map((r, i) => Math.max(best.high[i], r * (best.h + o.gap) - o.gap + 2 * o.pad)), left = H - tall.reduce((a, b) => a + b, 0) - o.between * (R - 1);
  const between = o.between + Math.max(0, Math.min(left / Math.max(1, R), o.between * 1.4));
  return Object.assign(best, { tall, wide, between, top: Math.max(0, (H - tall.reduce((a, b) => a + b, 0) - between * (R - 1)) / 2) });
}

/** What stands on a plate: the name, the reading with its word (`bare`: without it), and the course of the last hours along its lower edge. */
export function plateOf(card, off, short, bare) {
  const line = svgEl('svg', { class: 'plate-line', viewBox: '0 0 100 100', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
  line.appendChild(svgEl('path', { d: sparkOf(card.hist) }));
  return [line, el('span', { class: 'plate-name' }, short && card.tail || card.name), el('span', { class: 'plate-fig' }, off ? sign(card.state) : null, el('b', { class: 'num' }, card.text || '–'), ...(bare ? [] : [].concat(card.word || [])).map((s) => el('span', { class: 'plate-word' }, s)))];
}

function build(host, first) {
  let p = first, W = 0, H = 0, place = new Map(), order = [], quiet = true;
  const tiles = new Map(), holes = new Map(), trays = new Map();
  host.classList.add('wall');
  host.classList.toggle('is-die', !!p.sides);
  host.setAttribute('role', 'group');

  const middles = new Map();
  // The size of a tile before it is rounded to whole pixels: what fits on one of them fits on all.
  let basins = null, cellW = 0, cellH = 0, short = false, bare = false;
  const platy = () => cellW >= PLATE[0] * unit() && cellH >= PLATE[1] * unit();
  /* The plates carry whole names, or, when one of them is too long for its plate, the ends of all of them; and the words beside the figures
   * on all of them or on none. */
  const shorten = (groups, w) => {
    const u = unit(), room = w - 20 * u;
    short = groups.some((g) => [...g.cards, ...(g.lost || [])].some((c) => c.name && c.tail && c.name.length * 7.1 * u > room));
    bare = groups.some((g) => g.cards.some((c) => c.word && (c.text || '–').length * 17.5 * u + 9 * u + Math.max(0, ...[].concat(c.word).map((s) => wide(s, 12 * u))) > room));
  };

  function layoutDie() {
    const S = p.sides.length, groups = p.groups, u = unit(), o = { gap: 2.2 * u, pad: 3 * u, between: 8 * u, gutter: 15 * u, max: (p.max || 60) * u, line: 23 * u };
    const on = groups.map((g) => p.sides.map((_, k) => ({ cards: g.cards.filter((x) => x.side === k), lost: (g.lost || []).filter((x) => x.side === k) })));
    const mids = groups.map((g) => middle(g)), counts = on.map((r) => r.map((x) => x.cards.length + x.lost.length));
    const roomy = groups.some((g) => g.cards.some((x) => x.name)) && roomFor(counts.flat().reduce((a, b) => a + b, 0));
    if (roomy) Object.assign(o, { max: roomy.max * u, broad: roomy.broad });
    // A card that belongs to neither half (a debug cluster) stands at the right end of the column of names.
    const apart = groups.map((g) => g.cards.filter((x) => x.side === -1)), box = 27 * u, side = Math.max(0, ...apart.map((l) => l.length ? l.length * (box + o.gap) + 9 * u : 0));
    o.label = Math.max(96 * u, Math.max(0, ...mids.map((m) => m.need())) + side);
    o.high = groups.map(() => 47 * u);
    host.setAttribute('aria-label', p.label || '');
    ground();
    const seen = new Set(), seenHoles = new Set(), names = new Set(), a = W > 0 && H > 0 && groups.length ? arrangeDie(counts, W, H, o) : null;
    place = new Map();
    order = [];
    if (a) {
      const color = ramp(...(p.ramp || ['--u', 4])), dot = 1 / (window.devicePixelRatio || 1), snap = (v) => Math.round(v / dot) * dot;
      host.style.setProperty('--rad', Math.min(2.4 * u, Math.min(a.w, a.h) * 0.12).toFixed(1) + 'px');
      const labelX = S === 1 ? 0 : a.wide + o.gutter, stepX = a.w + o.gap, stepY = a.h + o.gap;
      cellW = a.w; cellH = a.h;
      shorten(groups, a.w);
      name(groups, a.w);
      let top = a.top;
      groups.forEach((g, i) => {
        const r = a.rows[i], tall = a.tall[i], m = mids[i], line = r === 1 && tall < 40 * u;
        names.add(g.id);
        m.node.classList.toggle('is-line', line);
        move(m.node, labelX, top, o.label - side, tall);
        on[i].forEach((x, k) => {
          const all = x.cards.length + x.lost.length;
          if (!all) return;
          const dir = S > 1 && k === 0 ? -1 : 1, inner = S > 1 && k === 0 ? a.wide : labelX + o.label + o.gutter;
          basin(inner, top, dir, all, r, stepX, stepY, o, snap);
          let n = 0;
          const cell = () => {
            const c = Math.floor(n / r), q = n % r, x0 = dir > 0 ? inner + o.pad + c * stepX : inner - o.pad - c * stepX - a.w, X0 = snap(x0), Y0 = snap(top + o.pad + q * stepY);
            n++;
            return [X0, Y0, snap(x0 + a.w) - X0, snap(top + o.pad + q * stepY + a.h) - Y0, c, q];
          };
          for (const card of x.cards) {
            const [cx, cy, cw, ch, c, q] = cell();
            seen.add(card.key);
            place.set(card.key, { x: cx, y: cy, w: cw, h: ch, c, r: q, group: i, n: order.length });
            order.push(card.key);
            tile(card, cx, cy, cw, ch, color, g);
          }
          for (const l of x.lost) {
            const [cx, cy, cw, ch, c, q] = cell(), key = 'lost:' + l.key;
            seenHoles.add(key);
            place.set(key, { x: cx, y: cy, w: cw, h: ch, c, r: q, group: i, n: order.length });
            order.push(key);
            gone(key, l, cx, cy, cw, ch, g);
          }
        });
        const s = snap(Math.min(box, tall - 2)), word = line || !p.apart ? 0 : 15 * u;
        m.apart.textContent = apart[i].length && word ? p.apart : '';
        m.apart.style.setProperty('width', apart[i].length * (box + o.gap) + 'px');
        m.apart.style.setProperty('translate', `${side}px ${Math.round((tall - s - word) / 2 + s)}px`);
        apart[i].forEach((card, k) => {
          const cx = snap(labelX + o.label - (apart[i].length - k) * (box + o.gap) + o.gap + (box - s) / 2), cy = snap(top + (tall - s - word) / 2);
          seen.add(card.key);
          place.set(card.key, { x: cx, y: cy, w: s, h: s, c: k, r: 0, group: i, n: order.length });
          order.push(card.key);
          cellW = cellH = s;
          tile(card, cx, cy, s, s, color, g);
          cellW = a.w; cellH = a.h;
        });
        top += tall + a.between;
      });
    }
    for (const [k, m] of middles) if (!names.has(k)) { middles.delete(k); m.node.remove(); }
    sweep([[tiles, seen], [holes, seenHoles]]);
    host.classList.toggle('has-focus', !!p.focus);
  }

  /* The basins the cells are set into: they follow the outline of the block, so the plate begins where the cards end. */
  function ground() {
    if (!basins) { basins = svgEl('svg', { class: 'basins', 'aria-hidden': 'true' }); host.prepend(basins); }
    basins.setAttribute('width', W);
    basins.setAttribute('height', H);
    basins.textContent = '';
  }
  function basin(x, y, dir, n, rows, stepX, stepY, o, snap) {
    if (!n) return;
    const full = Math.floor(n / rows), part = n % rows, y0 = snap(y) - 0.5, X = (d) => snap(x) + dir * d + 0.5, wide = (c) => snap(c * stepX - o.gap + 2 * o.pad), high = (r) => snap(r * stepY - o.gap + 2 * o.pad);
    basins.appendChild(svgEl('path', { d: !full ? `M${X(0)} ${y0}H${X(wide(1))}v${high(part)}H${X(0)}z`
      : part ? `M${X(0)} ${y0}H${X(wide(full + 1))}v${high(part)}H${X(wide(full))}V${y0 + high(rows)}H${X(0)}z` : `M${X(0)} ${y0}H${X(wide(full))}v${high(rows)}H${X(0)}z` }));
  }

  function middle(g) {
    let m = middles.get(g.id);
    if (!m) {
      const name = el('span', { class: 'mid-name' }), value = el('b', { class: 'num' }), note = el('span', { class: 'mid-note' }), apart = el('span', { class: 'mid-apart' });
      const node = el(p.onGroup ? 'button' : 'div', { class: 'mid', type: p.onGroup ? 'button' : null }, el('span', { class: 'mid-top' }, el('i', { class: 'sw' }), name), el('span', { class: 'mid-figs' }, value, note), apart);
      if (p.onGroup) node.onclick = () => p.onGroup(g.id);
      m = { node, name, value, note, apart, need: () => { node.style.setProperty('width', 'max-content'); return node.offsetWidth; } };
      middles.set(g.id, m);
      host.appendChild(node);
    }
    m.node.style.setProperty('--c', g.color || 'var(--px)');
    m.name.textContent = g.name;
    m.value.textContent = g.value === undefined ? String(g.cards.length) : g.value;
    m.value.classList.toggle('is-nil', m.value.textContent === '0');
    m.note.textContent = g.note || '';
    return m;
  }

  function layout() {
    if (p.sides) { layoutDie(); return; }
    const groups = p.groups.filter((g) => g.cards.length || (g.queue && g.queue.length) || (g.lost && g.lost.length));
    const u = unit(), o = { gap: 3.4 * u, pad: 5 * u, between: 9 * u, head: (p.head === undefined ? 52 : p.head) * u, max: (p.max || 64) * u };
    const roomy = groups.some((g) => g.cards.some((x) => x.name)) && roomFor(groups.reduce((s, g) => s + g.cards.length + (g.lost || []).length, 0));
    if (roomy) Object.assign(o, { max: roomy.max * 1.3 * u, shape: 1.6, broad: roomy.broad });
    const counts = groups.map((g) => g.cards.length + (g.queue || []).reduce((s, q) => s + q.gpus, 0) + (g.lost || []).length);
    host.setAttribute('aria-label', p.label || '');
    const seen = new Set(), seenHoles = new Set(), seenTrays = new Set();
    place = new Map();
    order = [];
    ground();
    const gutter = (p.gutter || 0) * u, rects = new Map();
    if (groups.length && W > 0 && H > 0) {
      const least = groups.map((g) => { const t = tray(g); t.top.hidden = o.head < 10; return Math.min(170 * u, Math.max((p.narrow || 64) * u, t.need())); });
      const a = arrange(counts, least, W - gutter, H, o);
      const color = ramp(...(p.ramp || ['--u', 4])), dot = 1 / (window.devicePixelRatio || 1), snap = (v) => Math.round(v / dot) * dot;
      const widthOf = (line) => Math.max(2, Math.min(line.size, a.h * (o.broad || 1.45), o.max * (o.broad || 1.2)));
      let top = 0;
      if (a) for (const f of [shorten, name]) f(groups, Math.min(...a.lines.map(widthOf)));
      for (const line of a ? a.lines : []) {
        const { cols, rows, wide } = line, w = widthOf(line), tall = rows * (a.tall + o.gap) - o.gap + 2 * o.pad;
        cellW = w; cellH = a.h;
        host.style.setProperty('--rad', Math.min(2.4 * u, Math.min(w, a.h) * 0.12).toFixed(1) + 'px');
        let x0 = gutter;
        line.ids.forEach((gi, k) => {
          const g = groups[gi], t = tray(g);
          seenTrays.add(g.id);
          move(t.top, x0, top, wide[k]);
          const inX = x0 + o.pad, inY = top + o.head + o.pad;
          basin(x0, top + o.head, 1, counts[gi], rows, w + o.gap, a.h + o.gap, o, snap);
          if (a.lines.length === 1) rects.set(g.id, { x: x0, pad: o.pad, w: cols[k] * (w + o.gap) - o.gap + 2 * o.pad, each: w / rows, rows, pitch: w + o.gap });
          let n = 0;
          const cell = () => {
            const c = Math.floor(n / rows), r = n % rows, X = snap(inX + c * (w + o.gap)), Y = snap(inY + r * (a.h + o.gap));
            n++;
            return [X, Y, snap(inX + c * (w + o.gap) + w) - X, snap(inY + r * (a.h + o.gap) + a.h) - Y, c, r];
          };
          for (const card of g.cards) {
            const [x, y, cw, ch, c, r] = cell();
            seen.add(card.key);
            place.set(card.key, { x, y, w: cw, h: ch, c, r, group: gi, n: order.length });
            order.push(card.key);
            tile(card, x, y, cw, ch, color, g);
          }
          for (const q of g.queue || []) {
            for (let i = 0; i < q.gpus; i++) {
              const [x, y, cw, ch] = cell(), key = q.key + '#' + i;
              seenHoles.add(key);
              hole(key, q, x, y, cw, ch, g);
            }
          }
          for (const l of g.lost || []) {
            const [x, y, cw, ch, c, r] = cell(), key = 'lost:' + l.key;
            seenHoles.add(key);
            place.set(key, { x, y, w: cw, h: ch, c, r, group: gi, n: order.length });
            order.push(key);
            gone(key, l, x, y, cw, ch, g);
          }
          x0 += wide[k] + o.between;
        });
        top += o.head + tall + o.between;
      }
    }
    if (p.lanes) p.lanes.set(rects);
    sweep([[tiles, seen], [holes, seenHoles], [trays, seenTrays]]);
    host.classList.toggle('has-focus', !!p.focus);
  }

  /** What is no longer there leaves quietly. */
  function sweep(sets) {
    for (const [map, keep] of sets) {
      for (const [k, t] of map) {
        if (keep.has(k)) continue;
        map.delete(k);
        for (const n of t.nodes) { n.classList.add('is-leaving'); setTimeout(() => n.remove(), 180); }
      }
    }
  }

  const move = (n, x, y, w, ht) => {
    n.style.setProperty('translate', `${x.toFixed(1)}px ${y.toFixed(1)}px`);
    n.style.setProperty('width', w.toFixed(1) + 'px');
    if (ht !== undefined) n.style.setProperty('height', ht.toFixed(1) + 'px');
  };

  function tray(g) {
    let t = trays.get(g.id);
    if (!t) {
      const name = el('span', { class: 'tray-name' }), value = el('b', { class: 'num' }), note = el('span', { class: 'tray-note' });
      const top = el(p.onGroup ? 'button' : 'div', { class: 'tray-head', type: p.onGroup ? 'button' : null },
        el('span', { class: 'tray-top' }, el('i', { class: 'sw' }), name), el('span', { class: 'tray-figures' }, value, note));
      if (p.onGroup) top.onclick = () => p.onGroup(g.id);
      // The width the heading takes by itself.
      const need = () => { top.style.setProperty('width', 'max-content'); return top.offsetWidth; };
      t = { top, name, value, note, need, nodes: [top] };
      trays.set(g.id, t);
      host.appendChild(top);
    }
    t.top.style.setProperty('--c', g.color || 'var(--px)');
    t.top.classList.toggle('is-plain', !g.color);
    t.name.textContent = g.name;
    t.value.textContent = g.value === undefined ? String(g.cards.length) : g.value;
    t.value.classList.toggle('is-nil', t.value.textContent === '0');
    t.note.textContent = g.note || '';
    return t;
  }

  /* The ends of the names stand on the cards of the whole wall when all of them have room, or on none. */
  let named = null;
  const name = (groups, w) => {
    const all = groups.flatMap((g) => g.cards), part = (flag, room) => endsIn(all.filter((c) => !!c.flag === flag), w - room * unit(), 11 * unit()), own = new Map([...part(false, 7), ...part(true, 23)]);
    named = all.every((c) => !c.tail || own.get(c.key)) ? own : null;
  };

  function tile(card, x, y, w, ht, color, g) {
    let t = tiles.get(card.key);
    if (!t) {
      const node = el('button', { type: 'button', class: 'tile', tabindex: '-1' });
      node.dataset.key = card.key;
      t = { node, nodes: [node], state: null, text: null };
      tiles.set(card.key, t);
      host.appendChild(node);
    }
    const plate = !!card.name && platy();
    const off = card.state === 'idle' || card.state === 'stall' || card.state === 'new', large = !plate && p.numbers && !!card.tail && cellW >= 36 * unit() && cellH >= 35 * unit();
    const fill = card.v === null || card.v === undefined ? null : color(card.v), tiny = !plate && Math.min(cellW, cellH) < 34 * unit();
    const cls = classes('tile', tiny && 'is-tiny', !tiny && !plate && cellW < 48 * unit() && 'is-snug', off && 'is-off', card.state === 'new' && 'is-new', fill === null && !off && 'is-none', card.key === p.selected && 'is-selected', card.key === p.over && 'is-over', card.mark && w >= 20 && ht >= 20 && 'is-marked', off && card.level && ht >= 12 && 'is-level', large && 'is-large', plate && 'is-plate', card.flag && !off && w >= 20 && ht >= 20 && 'is-flag', p.focus && p.focus.has(card.key) && 'is-meant');
    if (t.node.className !== cls) t.node.className = cls;
    if (fill !== t.fill) {
      t.fill = fill;
      if (fill === null) { t.node.style.removeProperty('--b'); t.node.style.removeProperty('--on'); }
      else { t.node.style.setProperty('--b', fill); t.node.style.setProperty('--on', inkOn(fill)); }
    }
    t.node.style.setProperty('--tray', g.tray || 'var(--well)');
    if (card.mark) t.node.style.setProperty('--m', card.mark);
    if (off && card.level) t.node.style.setProperty('--lv', Math.round(card.level * 100) + '%');
    // On a small tile the sign that a card does nothing takes the place of the reading.
    const tail = plate ? [card.name, card.word, short, bare, sparkOf(card.hist)].join('|') : (large && named && named.get(card.key)) || '', flag = card.flag && !off ? card.flag : '';
    const text = (plate || (p.numbers && !off && !(tiny && flag) && w >= 20 && ht >= 13)) ? card.text || '' : '';
    if (text !== t.text || card.state !== t.state || tail !== t.tail || flag !== t.flag) {
      Object.assign(t, { text, state: card.state, tail, flag });
      t.node.textContent = '';
      if (plate) t.node.append(...plateOf(card, off, short, bare));
      else {
        if (text) t.node.appendChild(el('b', null, text));
        if (off && w >= 11) t.node.appendChild(sign(card.state));
        if (tail) t.node.appendChild(el('i', null, tail));
      }
      if (flag) t.node.appendChild(sign(flag));
    }
    t.node.setAttribute('aria-label', card.label || card.key);
    move(t.node, x, y, w, ht);
  }

  /* The place of a card that was taken a short while ago. Its run can still be opened, so it is a button like a tile. */
  function gone(key, l, x, y, w, ht, g) {
    hole(key, { key, lost: true }, x, y, w, ht, g);
    const t = holes.get(key), plate = !!l.name && platy(), said = plate ? [short && l.tail || l.name, ...[].concat(l.word || [])].join('|') : ' ', cls = classes('hole is-lost', plate && 'is-plate', p.focus && p.focus.has(key) && 'is-meant');
    if (t.node.className !== cls) t.node.className = cls;
    if (t.said === said) return;
    t.said = said;
    t.node.setAttribute('aria-label', [l.name || l.title, ...(l.word ? [].concat(l.word) : ['被收回'])].filter(Boolean).join('，'));
    t.node.textContent = '';
    t.node.append(...(plate ? [el('span', { class: 'plate-name' }, short && l.tail || l.name), el('span', { class: 'plate-word' }, sign('gone'), [].concat(l.word || []).join('，'))] : [sign('gone')]));
  }

  function hole(key, q, x, y, w, ht, g) {
    let t = holes.get(key);
    if (!t) {
      const node = q.lost ? el('button', { type: 'button', class: 'hole', tabindex: '-1' }) : el('span', { class: 'hole' });
      node.dataset[q.lost ? 'key' : 'queue'] = q.key;
      t = { node, nodes: [node] };
      holes.set(key, t);
      host.appendChild(node);
    }
    t.node.style.setProperty('--c', g.color || 'var(--px)');
    move(t.node, x, y, w, ht);
  }

  /* One tile can be reached with the Tab key: the selected one, or the first. */
  function reach() {
    const key = place.has(p.selected) ? p.selected : order[0];
    for (const [k, t] of [...tiles, ...holes]) if (t.node.dataset.key) t.node.tabIndex = k === key ? 0 : -1;
  }

  function draw() {
    if (quiet) host.classList.add('is-still');
    layout();
    reach();
    if (quiet && order.length) {
      quiet = false;
      const from = cameFrom(host);
      if (from) {
        // From where they were on the last page; without that the first places are taken without a movement.
        for (const [k, t] of tiles) {
          const r = from(k);
          if (r) move(t.node, r.x, r.y, r.w, r.h);
        }
        host.getBoundingClientRect();
        host.classList.remove('is-still');
        layout();
      } else requestAnimationFrame(() => host.classList.remove('is-still'));
    }
  }

  const keyOf = (e) => { const t = e.target.closest && e.target.closest('.tile, .hole'); return t && host.contains(t) ? t.dataset.key || t.dataset.queue : null; };
  let over = null;
  host.addEventListener('pointermove', (e) => {
    const key = keyOf(e);
    if (key !== over) { over = key; if (p.onHover) p.onHover(key); }
    const c = key && p.tip ? p.tip(key) : null;
    if (c) showTip(host, e.clientX, e.clientY, c);
    else hideTip(host);
  });
  host.addEventListener('pointerleave', () => { over = null; hideTip(host); if (p.onHover) p.onHover(null); });
  host.addEventListener('click', (e) => { const key = keyOf(e); if (key && p.onPick) p.onPick(key); });
  host.addEventListener('focusin', (e) => {
    const key = keyOf(e);
    if (!key || !e.target.matches(':focus-visible')) return;
    const b = e.target.getBoundingClientRect(), c = p.tip && p.tip(key);
    if (c) showTip(host, b.right, b.bottom, c);
  });
  host.addEventListener('focusout', () => hideTip(host));
  host.addEventListener('keydown', (e) => {
    const at = place.get(e.target.dataset && e.target.dataset.key);
    if (!at) return;
    let to = null;
    if (e.key === 'ArrowDown') to = order[at.n + 1];
    else if (e.key === 'ArrowUp') to = order[at.n - 1];
    else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      // The nearest tile in that direction on about the same height.
      const dir = e.key === 'ArrowRight' ? 1 : -1;
      let best = Infinity;
      for (const [k, q] of place) {
        const dx = (q.x - at.x) * dir, dy = Math.abs(q.y - at.y);
        if (dx > 1 && dx + dy * 4 < best) { best = dx + dy * 4; to = k; }
      }
    } else return;
    e.preventDefault();
    if (to) (tiles.get(to) || holes.get(to)).node.focus();
  });

  const ro = new ResizeObserver((list) => {
    const b = list[list.length - 1].contentRect;
    if (Math.abs(b.width - W) < 1 && Math.abs(b.height - H) < 1) return;
    W = b.width; H = b.height;
    host.classList.add('is-still');
    draw();
    requestAnimationFrame(() => host.classList.remove('is-still'));
  });
  ro.observe(host);
  const forget = tracked(host, () => place);
  return {
    update(next) { p = next; if (W) draw(); },
    destroy() { forget(); ro.disconnect(); hideTip(host); },
  };
}

export const Wall = island({ create: build });
