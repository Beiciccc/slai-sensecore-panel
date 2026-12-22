/* A cluster as a hall, drawn like a plan: every card that is in use stands in it, and in the lane before it the requests that wait stand
 * in line, each as wide as the cards it asks for: so many have to come free for it together.
 *
 * h(Hall, {
 *   label,
 *   groups: [{id, name, note, label, color, n, apart,   a basin each; `apart`: from here on they belong to other people
 *             cards: [{key, run, who, v: 0…1 or null, state: 'ok'|'idle'|'stall'|'none'|'other', level, text, tail,
 *                      name, word, hist, label}]}],     as in charts/wall.js; 'other' is a card nobody can look into
 *   beside: [groups, …],                                the halls that are compared with this one: their cells are of one size
 *   high: rem,                                          what the rows of cells may take in height
 *   ramp: ['--u', 4], none: 'text',                     what stands in a hall without a card
 *   line: [{key, run, who, gpus, color, name, tail, label}],   in their order; color: null for the request of somebody else
 *   more: n,                                            cards that are waited for, but nobody says who stands where: one mark that says so
 *   slots: n,                                           the cards in the longest of the lines that are compared; 0: no lane
 *   first: key,                                         my first request: the Tab key goes there
 *   lit: Set of `who` or null,                          whose cards and requests are meant, the others step back
 *   tip: (key, all) => content, onPick(key, button), onLight(list of `who` or null), onGroup(id)
 * })
 * The hall is as high as its content, and sets the height of its host. Cells, requests and names are buttons; the arrow keys go
 * from one to the next. A request that has got its card moves from the line to its place.
 */

import { classes, el, island, svgEl } from '../core/dom.js';
import { num, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { hideTip, onWidth, ramp, showTip, wide } from './core.js';
import { cameFrom, tracked } from './flight.js';
import { corner, PAUSE, RING, START } from './tile.js';
import { inkOn, plateOf } from './wall.js';

/* In pixels of a normal window. */
const GAP = 3, SET = 4, EDGE = 2 * SET - GAP;             // between two cells, around them in their basin
const BETWEEN = 11, APART = 26, STORY = 12;               // between basins, before other people's, between lines of basins
const HEAD = 41, SINGLE = 21;                             // the name and the figures above a basin; only the name where everybody has one card
const MOST = 60, BROAD = 1.25;                            // the largest cell, and how much wider than high it may be
const PLATE = [128, 250, 112, 52];                        // a handful of cards: the least and the greatest width, the height, and without readings
const NAME = [[130, 1], [92, .85], [60, .7]];             // how much of a long name is shown, and how much larger the cells must get for less of it
const FLOOR = 14, MARK = 27;                              // from the basins to the lane, the height of a request
const SLOT = [3, 34], FRONT = 30, ASIDE = 20;             // the least and the greatest room of a card in the line, what stands before the first one, and before those who stand apart

/* ------------------------------------------------------------------ the plan */

/** The width the name and the figures of a group ask for; `needsOf` tells it for all of them, group → width. */
const need = (g, long) => 5 + Math.max(Math.min(long, (g.color ? 16 : 0) + wide(g.name, 12)), num(g.n).length * 14.5 + (g.note ? 7 + wide(g.note, 12) : 0));

const needsOf = (halls, long) => new Map(halls.flat().map((g) => [g, need(g, long)]));

const gutters = (groups) => sum(groups, (g) => g === groups[0] ? 0 : g.apart ? APART : BETWEEN);

/** How wide a cell with its gap can be when these groups stand side by side in W; no group is narrower than it needs. */
function fit(groups, rows, W, needs) {
  const cols = groups.map((g) => Math.ceil(g.n / rows)), least = groups.map((g) => needs.get(g)), named = new Set();
  for (;;) {
    let left = W - gutters(groups), n = 0;
    groups.forEach((g, i) => { if (named.has(i)) left -= least[i]; else { left -= EDGE; n += cols[i]; } });
    if (!n) return left < 0 ? 0 : Math.min(...groups.map((g, i) => (least[i] + left / groups.length - EDGE) / cols[i]));
    const w = left / n, i = groups.findIndex((g, k) => !named.has(k) && cols[k] * w + EDGE < least[k]);
    if (i < 0) return w;
    named.add(i);
  }
}

/** The groups in `lines` lines of about the same length. Two lines rather part mine from the others, or end anywhere else. */
function cuts(groups, lines) {
  if (lines === 1) return [[groups]];
  if (groups.length < lines) return [];
  const all = sum(groups, (g) => g.n + 4), out = [[]], at = groups.findIndex((g) => g.apart), two = (i) => [groups.slice(0, i), groups.slice(i)];
  let so = 0;
  groups.forEach((g, i) => {
    if (out[out.length - 1].length && out.length < lines && (so >= all * out.length / lines - (g.n + 4) / 2 || groups.length - i === lines - out.length)) out.push([]);
    out[out.length - 1].push(g);
    so += g.n + 4;
  });
  return lines > 2 ? [out] : [...(at > 0 ? [two(at)] : []), out, ...groups.slice(1).map((g, i) => two(i + 1))];
}

/** The groups in as few lines as their names have room in. */
function wrapped(groups, W, needs) {
  const out = [];
  let left = 0;
  for (const g of groups) {
    const more = needs.get(g) + (g.apart ? APART : BETWEEN);
    if (more <= left) { out[out.length - 1].push(g); left -= more; } else { out.push([g]); left = W - needs.get(g); }
  }
  return out;
}

/**
 * The cells of all halls that are compared: the largest ones with which each hall has room in W × high.
 * → {w, h: a cell with its gap, rows: in each line, lines: how many, of: [[[groups of a line]]] per hall, long: see NAME, head, plate}
 */
function plan(halls, W, high) {
  const most = NAME[0][0], needs = needsOf(halls, most), across = Math.min(...halls.map((g) => g.length ? fit(g, 1, W, needs) : Infinity)), read = halls.some((l) => l.some((g) => g.color));
  if (across >= PLATE[0] + GAP) return { w: Math.min(across, PLATE[1] + GAP), h: PLATE[read ? 2 : 3] + GAP, rows: 1, lines: 1, of: halls.map((g) => [g]), long: most, head: halls.flat().every((g) => g.n === 1) ? SINGLE : HEAD, plate: true };
  let best = null;
  for (const [long, worth] of NAME) { const a = largest(halls, W, high, long); if (a && (!best || a.worth * worth > best.worth)) best = Object.assign(a, { worth: a.worth * worth }); }
  return best || { w: 5, h: 5, rows: 40, lines: 1, of: halls.map((g) => [g]), long: NAME[2][0], head: HEAD };
}

function largest(halls, W, high, long) {
  // Whatever the cells are like, the names of a line have to find room.
  const needs = needsOf(halls, long), holds = (line) => gutters(line) + sum(line, (g) => needs.get(g)) <= W;
  let best = null;
  for (let lines = 1; lines <= 4; lines++) {
    const ways = halls.map((groups) => [...cuts(groups, Math.min(lines, groups.length)), wrapped(groups, W, needs)].filter((c) => c.length <= lines && c.every(holds)));
    if (ways.some((w) => !w.length)) continue;
    for (let rows = 1; rows <= 40; rows++) {
      const tall = Math.min(MOST + GAP, (high - (lines - 1) * (HEAD + EDGE + STORY)) / rows / lines);
      if (tall < 5 || (best && tall * 1.12 < best.worth)) break;
      let across = Infinity;
      const of = halls.map((groups, i) => {
        let most = 0, chosen = [groups];
        for (const c of ways[i]) { const w = Math.min(tall * BROAD, ...c.map((g) => fit(g, rows, W, needs))); if (w > most * 1.03) { most = w; chosen = c; } }
        if (groups.length) across = Math.min(across, most);
        return chosen;
      });
      const h = Math.min(tall, across), w = Math.min(across, h * BROAD), worth = Math.sqrt(w * h) * (1 - 0.06 * (lines - 1));
      if (h >= 5 && (!best || worth > best.worth * 1.01)) best = { worth, w, h, rows, lines, of, long, head: HEAD };
    }
  }
  return best;
}

/* --------------------------------------------------------------- the drawing */

/** Is there room for the figure and the short name in a cell? */
const readable = (w, h) => w >= 46 && h >= 42;

/** How the requests of mine are named: marks of one width show all of them the name, cut in its middle where that has to be, or only
 *  its end, or nothing. */
function wording(line, broad) {
  const mine = line.filter((q) => q.color), kinds = new Map();
  for (const n of new Set(mine.map((q) => q.gpus))) {
    const same = mine.filter((q) => q.gpus === n), room = broad(n) - 8, fits = (k) => same.every((q) => !q[k] || wide(q[k], 11) <= room);
    kinds.set(n, room >= wide('0123456789', 11) || fits('name') ? 'name' : fits('tail') ? 'tail' : null);
  }
  return (q) => (q.color && q[kinds.get(q.gpus)]) || '';
}
const named = (text, end) => text !== end && end && text.endsWith(end) ? el('long-name', null, el('name-head', null, text.slice(0, -end.length)), el('name-tail', null, end)) : text;

function sign(state) {
  const svg = svgEl('svg', { class: 'ic', viewBox: '0 0 18 18', 'aria-hidden': 'true' });
  svg.appendChild(svgEl('path', { d: { stall: PAUSE, new: START }[state] || RING }));
  return svg;
}

const place = (node, b) => {
  node.style.setProperty('translate', `${b.x.toFixed(2)}px ${b.y.toFixed(2)}px`);
  node.style.setProperty('width', b.w.toFixed(2) + 'px');
  if (b.h !== undefined) node.style.setProperty('height', b.h.toFixed(2) + 'px');
};

function build(host, first) {
  let p = first, W = 0, quiet = true, came = false, over = null;
  const plot = svgEl('svg', { class: 'basins', 'aria-hidden': 'true' }), none = el('p', { class: 'hall-none' }), front = el('span', { class: 'hall-front' }, '队头'), rest = el('span', { class: 'hall-rest' }), rule = el('i', { class: 'hall-rule' });
  const cells = new Map(), marks = new Map(), names = new Map();     // key → {node, at: {x, y, w, h}, who, kind}
  let inHall = [], inLine = [];                                       // the keys in the order of the arrow keys
  let last = rest;                                                    // a new button goes behind the one before it: Tab follows the eye
  host.classList.add('hall', 'is-still');
  host.setAttribute('role', 'group');
  host.append(rule, plot, none, front, rest);

  function draw() {
    // Cells and places in the line are whole pixels of the screen, so that all are of one size and all gaps alike.
    const u = unit(), room = W / u, dpr = window.devicePixelRatio || 1, snap = (v) => Math.round(v * u * dpr) / dpr, whole = (v) => Math.floor(v * u * dpr) / dpr / u;
    const a = plan([p.groups, ...p.beside], room, p.high * 10), gone = new Set([...cells.keys(), ...marks.keys(), ...names.keys()]);
    if (a) { a.w = whole(a.w); a.h = whole(a.h); }
    const story = a ? a.head + a.rows * a.h + EDGE : 0, some = p.groups.length > 0;
    // Where nobody holds a card the hall is only as high as the sentence that says so, unless one beside it is higher.
    const tall = a ? a.lines * story + (a.lines - 1) * STORY : 64, H = snap(tall + (p.slots ? FLOOR + MARK + 2 * SET : 0)) + 1;
    host.setAttribute('aria-label', p.label || '');
    host.style.setProperty('height', H + 'px');
    plot.setAttribute('width', W);
    plot.setAttribute('height', H);
    plot.textContent = '';
    inHall = [];
    inLine = [];
    last = rest;
    const stood = new Map([...marks.values()].map((m) => [m.run, m.at]));
    if (some) a.of[0].forEach((line, l) => {
      const y = l * (story + STORY), widths = line.map((g) => Math.max(Math.ceil(g.n / a.rows) * a.w + EDGE, need(g, a.long)));
      // A little room that is left goes between mine and the others, so that the basins end where the lane does.
      const left = room - gutters(line) - sum(widths), full = left < 2 * APART, parts = line.slice(1).filter((g) => g.apart).length;
      let x = 0;
      line.forEach((g, k) => {
        const across = widths[k];
        if (k) x += g.apart ? APART + (full ? Math.max(0, left) / parts : 0) : BETWEEN;
        name(g, { x: snap(x), y: snap(y), w: snap(across) }, a, gone);
        plot.appendChild(svgEl('path', { d: outline(x, y + a.head, g.n, a, snap) }));
        g.cards.forEach((c, i) => {
          const col = Math.floor(i / a.rows), row = i % a.rows;
          cell(c, { x: snap(x + SET + col * a.w), y: snap(y + a.head + SET + row * a.h), w: snap(a.w - GAP), h: snap(a.h - GAP) }, a, stood, gone);
        });
        x += across;
      });
    });
    none.textContent = some ? '' : p.none || '';
    place(none, { x: 0, y: 0, w: W, h: snap(tall) });
    queue(room, tall, snap, whole, gone);
    for (const map of [cells, marks, names]) for (const [k, m] of map) if (gone.has(k)) { map.delete(k); m.node.classList.add('is-leaving'); setTimeout(() => m.node.remove(), 180); }
    reach();
    light();
    if (quiet) {
      quiet = false;
      const from = came || !some ? null : cameFrom(host);
      came = came || some;
      if (from) {
        for (const [k, m] of cells) { const q = from(k); if (q) place(m.node, q); }
        host.getBoundingClientRect();
        host.classList.remove('is-still');
        for (const m of cells.values()) place(m.node, m.at);
      } else requestAnimationFrame(() => host.classList.remove('is-still'));
    }
  }

  /** The basin under n cells that fill columns of a.rows: it ends where they end. */
  function outline(x, y, n, a, snap) {
    const full = Math.floor(n / a.rows), part = n % a.rows, X = (c) => snap(x + c * a.w + EDGE) + 0.5, Y = (r) => snap(y + r * a.h + EDGE) + 0.5, x0 = snap(x) - 0.5, y0 = snap(y) - 0.5;
    if (!full) return `M${x0} ${y0}H${X(1)}V${Y(part)}H${x0}z`;
    return part ? `M${x0} ${y0}H${X(full + 1)}V${Y(part)}H${X(full)}V${Y(a.rows)}H${x0}z` : `M${x0} ${y0}H${X(full)}V${Y(a.rows)}H${x0}z`;
  }

  function name(g, at, a, gone) {
    const key = 'name ' + g.id;
    let m = names.get(key);
    if (!m) {
      const text = el('span', { class: 'hall-who' }), n = el('b', { class: 'num' }), note = el('i');
      m = { node: el('button', { type: 'button', class: 'hall-name' }, el('span', null, el('i', { class: 'sw' }), text), el('span', null, n, note)), text, n, note };
      m.node.dataset.name = key;
      names.set(key, m);
      last.after(m.node);
    }
    last = m.node;
    gone.delete(key);
    Object.assign(m, { id: g.id, who: [...new Set(g.cards.map((c) => c.who))] });
    m.node.classList.toggle('is-mine', !!g.color);
    m.node.classList.toggle('is-single', a.head === SINGLE);
    m.node.style.setProperty('--c', g.color || 'transparent');
    m.text.textContent = g.name;
    m.n.textContent = num(g.n);
    // Where every card says its own figure, that of a single one is not repeated above it.
    m.note.textContent = g.n === 1 && (a.plate || readable(a.w - GAP, a.h - GAP)) ? '' : g.note || '';
    m.node.setAttribute('aria-label', g.label);
    place(m.node, at);
  }

  function cell(c, at, a, stood, gone) {
    let m = cells.get(c.key);
    const u = unit(), plate = a.plate && !!c.name, off = c.state === 'idle' || c.state === 'stall' || c.state === 'new', other = c.state === 'other', fill = typeof c.v === 'number' ? ramp(...p.ramp)(c.v) : null;
    const large = !plate && readable(at.w / u, at.h / u) && !!c.tail;
    if (!m) {
      m = { node: el('button', { type: 'button', tabindex: '-1' }) };
      m.node.dataset.key = c.key;
      cells.set(c.key, m);
      last.after(m.node);
      const from = stood.get(c.run);
      if (from) { place(m.node, from); m.node.getBoundingClientRect(); }
    }
    last = m.node;
    gone.delete(c.key);
    Object.assign(m, { at, who: [c.who] });
    inHall.push(c.key);
    m.node.className = classes('tile', other ? 'is-other' : fill === null && !off && 'is-none', off && 'is-off', c.state === 'new' && 'is-new', off && c.level && at.h >= 12 && 'is-level', large && 'is-large', plate && 'is-plate');
    m.node.style.setProperty('--rad', corner(Math.min(at.w, at.h)).toFixed(1) + 'px');
    if (fill) { m.node.style.setProperty('--b', fill); m.node.style.setProperty('--on-tile', inkOn(fill)); } else { m.node.style.removeProperty('--b'); m.node.style.removeProperty('--on-tile'); }
    if (off && c.level) m.node.style.setProperty('--lv', Math.round(c.level * 100) + '%');
    const said = [plate, large, off && at.w >= 11 * u && c.state, plate || large ? [c.text, c.name, c.word, c.tail].join('|') : ''].join('/');
    if (m.said !== said) {
      m.said = said;
      m.node.textContent = '';
      if (plate) m.node.append(...(other ? [el('span', { class: 'plate-name' }, c.name), el('span', { class: 'plate-word' }, c.word || '')] : plateOf(c, off)));
      else {
        if (large && !off && c.text) m.node.appendChild(el('b', null, c.text));
        if (off && at.w >= 11 * u) m.node.appendChild(sign(c.state));
        if (large) m.node.appendChild(el('i', null, c.tail));
      }
    }
    m.node.setAttribute('aria-label', c.label);
    place(m.node, at);
  }

  /** The lane, cut into the plate like the basins, and in it the requests from the first one on. Those of which nobody says where they stand are one
   *  mark at the other end, with the words for it: they may belong anywhere in the line, so that nobody is said to be the first of it, and alone
   *  they are the line. What has no room any more is told as a number. */
  function queue(room, tall, snap, whole, gone) {
    front.hidden = rest.hidden = true;
    if (!p.slots) return;
    const u = unit(), known = sum(p.line, (q) => q.gpus), first = SET + (known && !p.more ? FRONT : 0), most = room - 2 * SET - FRONT - ASIDE, slot = whole(Math.max(SLOT[0], Math.min(SLOT[1], most / p.slots)));
    const top = snap(tall + FLOOR), y = snap(tall + FLOOR + SET), h = snap(MARK), broad = (n) => Math.max(1.5, snap(n * slot - Math.min(2.6, slot * 0.3))), word = wording(p.line, (n) => broad(n) / u);
    plot.appendChild(svgEl('path', { d: `M-0.5 ${top - 0.5}H${W + 0.5}V${snap(tall + FLOOR + MARK + 2 * SET) + 0.5}H-0.5z` }));
    // The mark of those who are not known is at least as wide as what it says.
    const left = room - SET - first - known * slot - (known ? ASIDE : 0), apart = (text) => Math.max(p.more * slot, wide(text, 11) + 16), said = (known ? [`另外 ${num(p.more)} 张，不知道排在哪`, `另外 ${num(p.more)} 张`] : [`${num(p.more)} 张，不知道是谁的`, `${num(p.more)} 张`]).find((text) => apart(text) <= left);
    const fits = p.more ? !!said : left >= -1, end = fits ? room : room - 96;
    let x = first, shown = 0;
    const mark = (q, w, text, cls) => {
      let m = marks.get(q.key);
      if (!m) {
        m = { node: el('button', { type: 'button', tabindex: '-1' }) };
        m.node.dataset.key = q.key;
        marks.set(q.key, m);
        last.after(m.node);
      }
      last = m.node;
      gone.delete(q.key);
      Object.assign(m, { run: q.run, who: [q.who], at: { x: snap(x), y, w, h } });
      m.node.className = classes('asked', cls, q.color && 'is-mine');
      m.node.style.setProperty('--c', q.color || 'var(--ink-4)');
      m.node.style.setProperty('--rad', corner(Math.min(w, h)).toFixed(1) + 'px');
      if (m.said !== text) { m.said = text; m.node.replaceChildren(named(text, q.tail)); }
      m.node.setAttribute('aria-label', q.label);
      place(m.node, m.at);
      inLine.push(q.key);
    };
    for (const q of p.line) { if (x + q.gpus * slot > end + 1) break; mark(q, broad(q.gpus), word(q)); x += q.gpus * slot; shown += q.gpus; }
    if (p.more && said) { const w = apart(said); if (known) x = room - SET - w; mark({ key: 'more', run: 'more', who: 'others', label: `${known ? '另外 ' : ''}${num(p.more)} 张在排队，不知道${known ? '排在哪' : '是谁的'}` }, snap(w), said, 'is-more'); }
    front.hidden = first === SET;
    place(front, { x: snap(SET + 3), y, w: snap(FRONT - 3), h });
    rest.hidden = fits;
    rest.textContent = `后面还有 ${num(known + p.more - shown)} 张`;
    place(rest, { x: snap(x + 6), y, w: snap(90), h });
  }

  /* --------------------------------------------------------------- whose they are */

  function light() {
    host.classList.toggle('has-lit', !!p.lit);
    for (const map of [cells, marks, names]) for (const m of map.values()) m.node.classList.toggle('is-lit', !!p.lit && m.who.some((w) => p.lit.has(w)));
  }

  const find = (node) => { const b = node && node.closest ? node.closest('button') : null, k = b && host.contains(b) ? b.dataset.key || b.dataset.name : null; return k ? [k, cells.get(k) || marks.get(k) || names.get(k)] : [null, null]; };
  function point(key, m, x, y) {
    if (key !== over) { over = key; if (p.onLight) p.onLight(m ? m.who : null); }
    const said = m && p.tip ? p.tip(m.id ? m.id : key, !!m.id) : null;
    if (said) showTip(host, x, y, said); else hideTip(host);
  }
  host.addEventListener('pointermove', (e) => { const [k, m] = find(e.target); point(k, m, e.clientX, e.clientY); });
  host.addEventListener('pointerleave', () => { point(null, null); });
  host.addEventListener('focusin', (e) => {
    const [k, m] = find(e.target);
    if (!m || !e.target.matches(':focus-visible')) return;
    const b = m.node.getBoundingClientRect();
    point(k, m, b.right, b.bottom);
  });
  host.addEventListener('focusout', () => point(null, null));
  host.addEventListener('click', (e) => { const [k, m] = find(e.target); if (!m) return; if (m.id) p.onGroup(m.id); else p.onPick(k, m.node); });

  /** One cell and one request can be reached with the Tab key, the others from there with the arrow keys. */
  function reach() {
    const now = document.activeElement;
    for (const [map, list] of [[cells, inHall], [marks, inLine]]) {
      const held = list.find((k) => map.get(k).node === now) || list.find((k) => k === p.first) || list[0];
      for (const k of list) map.get(k).node.tabIndex = k === held ? 0 : -1;
    }
  }
  host.addEventListener('keydown', (e) => {
    const [key, m] = find(e.target), list = cells.has(key) ? inHall : marks.has(key) ? inLine : null, map = list === inHall ? cells : marks;
    if (!list || !e.key.startsWith('Arrow')) return;
    const i = list.indexOf(key), down = e.key === 'ArrowDown', right = e.key === 'ArrowRight';
    let to = list[i + (down || right ? 1 : -1)];
    if (list === inHall && (right || e.key === 'ArrowLeft')) {
      // The nearest cell in that direction on about the same height.
      let near = Infinity;
      to = null;
      for (const k of list) { const q = map.get(k).at, dx = (q.x - m.at.x) * (right ? 1 : -1), far = dx + Math.abs(q.y - m.at.y) * 4; if (dx > 1 && far < near) { near = far; to = k; } }
    }
    e.preventDefault();
    if (!to) return;
    m.node.tabIndex = -1;
    map.get(to).node.tabIndex = 0;
    map.get(to).node.focus();
  });

  // Another width or another theme: everything is at its new place at once. The width is read from an element without height,
  // because drawing changes the height of the host, and an observer must not change what it looks at.
  const size = onWidth(rule, (w) => {
    W = w;
    host.classList.add('is-still');
    quiet = true;
    draw();
  });
  const forget = tracked(host, () => [...cells].map(([k, m]) => [k, m.at]));
  const SAME = ['groups', 'beside', 'high', 'ramp', 'line', 'more', 'slots', 'first'];
  return {
    update(next) {
      const same = SAME.every((k) => next[k] === p[k]);
      p = next;
      if (!W) return;
      if (same) light(); else draw();
    },
    destroy() { forget(); size.destroy(); hideTip(host); },
  };
}

export const Hall = island({ create: build });
