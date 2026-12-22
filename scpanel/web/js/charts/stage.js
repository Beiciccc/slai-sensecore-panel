/* The stage: where every card stood at one moment, and what was just becoming of it. Below it the whole range in small.
 *
 * const time = player();                   the moment: it runs, follows the pointer, jumps, or is the present
 * h(Stage, {
 *   label, time, range: what the fields are of; as long as that is the same the cards keep their rows, unless others are clearly better
 *   fields: [{id, name, small: few cards are expected, trays: [{id, seats}] of mine, others: the most cards the others had at once, waits: the most
 *             that waited at once, rest: the changes of the others [{t, was, is, taken}], line: the runs that waited here, the first one first,
 *             count: (t) => ({mine, others, waits, theirs})}],
 *   runs: [{key, field: index, tray, group, color: token, name, tail: the end of the name, head: what tells it from others with the same end,
 *             seats: [place], gpus, asked, left, from, until, end, went: how it ended in a word}],
 *          mine; those in a `line` are like them, and `mine` says whose they are
 *   waves: [{field: index, from, t_end}], from: when the first of its cards was gone
 *   mark: a moment to compare with, or null; focus: the project that is meant, or null; lit: keys of the runs that get a ring
 *   tip: (what, t) => content, for {run, was: in a comparison the run that had its place before}, for {field}: the cards of the others, or for
 *        {before, after}: a place of mine without a card; t is the moment, and in a comparison the later of the two
 *   onPick(run)
 * })
 * h(Scrubber, {label, time, load: levels(...) by part, parts: [{color: token}], waves: [{t, t_end, n, letter}], mark, tip: (t) => content,
 *              waveTip: (wave) => content, onWave(wave), text: (t) => string})
 *
 * A cell is a card. Mine stand in basins that have a place for every card that was there at once within the range; a place without a card
 * is only a dot, for it is no free card. The others are a mass that grows and shrinks at its end. What waits stands in the lane below them, the
 * first one first and as wide as the cards it asks for; when it gets them they rise from there to their places, and those behind it move up.
 * How much the cards say is decided once for all of them: every one has a name on it or none has.
 *
 * Two moments are always compared from the earlier to the later one, whichever of them was marked: more is what has come in the meantime.
 *
 * What becomes of a card takes a span of the time that is shown, and nothing is kept from one picture to the next: whether one got to a
 * moment by playing, dragging backwards or jumping, the picture is the same. Once the time stands nothing is on its way any more, so that a
 * picture one looks at shows as many cards as the figures say.
 */

import { el, h, island, render } from '../core/dom.js';
import { clamp, clock, monthDay, num, spanParts, stamp, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { icon } from '../parts/icons.js';
import { alpha, calm, canvas, hideTip, lastAt, mix, pointer, showTip, themeVersion, timeTicks, tone } from './core.js';
import { flagAt, flagsOf, inkFlags, numbersIn } from './flags.js';
import { basin, corner, outline, tile } from './tile.js';
import { inkOn } from './wall.js';

const mid = (a, b, k) => a + (b - a) * k;
const slow = (k) => 1 - (1 - clamp(k, 0, 1)) ** 3;                           // fast at first

/** A time as it is said at the moment `t`: with its day only where that is another one. */
export const near = (x, t) => monthDay(x) === monthDay(t) ? clock(x) : stamp(x);

/** A name in the room there is: whole, or without some of its middle parts, or only its end. It is cut where it has a hyphen; a single long word loses
 *  its last letters, and a sign says so. */
export function nameIn(ctx, name, room) {
  const fits = (text) => ctx.measureText(text).width <= room, parts = name.split(/(?=[-_])/), end = parts.pop();
  if (fits(name)) return name;
  for (let n = parts.length; n > 0; n--) { const text = parts.slice(0, n).join('') + (n < parts.length ? '…' : '') + end; if (fits(text)) return text; }
  if (parts.length && fits(end.slice(1))) return end.slice(1);
  let n = name.length - 1;
  while (n > 1 && !fits(name.slice(0, n) + '…')) n--;
  return n > 1 ? name.slice(0, n) + '…' : '';
}

/* --------------------------------------------------------------- the moment */

export const SPEEDS = [60, 300, 900, 3600];       // seconds that pass in one
const CUT = 0.24, LAG = 0.05;                     // seconds in which one picture gives way to another, and by which the moment is behind the pointer
const THROUGH = 2.6, LEAST = 150;                 // a wave takes so many seconds, or passes at this pace when it is short

/**
 * The moment that is shown: `t` between `from` and `to`; `live` when it is the present, which goes on by itself. `slow`: the
 * stretches [{from, to}] through which it does not hurry. `cut` is there while the picture before a jump or a stop fades. Nothing runs
 * while nothing changes.
 */
export function player() {
  const heard = new Set(), p = { t: 0, from: 0, to: 0, speed: 300, live: true, playing: false, slow: [], cut: null };
  let frame = 0, timer = 0, last = 0, goal = null, way = null;
  const tell = () => { for (const f of heard) f(p); };
  const wake = () => { if (!frame) { last = performance.now(); frame = requestAnimationFrame(tick); } };
  const moves = () => !calm() && (goal !== null || !!way || p.playing);
  /* It brakes before a wave and picks up speed after it, by the distance alone. */
  const pace = () => Math.min(p.speed, ...p.slow.map((z) => Math.max(LEAST, (z.to - z.from) / THROUGH) + 4 * Math.max(0, z.from - p.t, p.t - z.to)));

  function tick(now) {
    const dt = clamp((now - last) / 1000, 0.001, 0.1), ran = moves();
    last = now;
    if (p.cut && (p.cut.k += dt / CUT) >= 1) p.cut = null;
    if (goal !== null) {
      const close = Math.abs(goal - p.t) < 1;
      p.t = close ? goal : mid(p.t, goal, 1 - Math.exp(-dt / LAG));
      if (close) goal = null;
    } else if (way) {
      // A jump that leads up to it is shown first.
      if (!p.cut) { way.k = Math.min(1, way.k + dt / way.seconds); p.t = mid(way.a, way.b, way.k); }
      if (way.k === 1) way = null;
    } else if (p.playing) {
      p.t = Math.min(p.to, p.t + pace() * dt);
      if (p.t >= p.to) { p.playing = false; p.live = true; }
    }
    // What was on its way when the time stopped arrives.
    if (ran && !moves()) p.cut = { k: 0 };
    frame = p.cut || moves() ? requestAnimationFrame(tick) : 0;
    tell();
  }
  function jump(t) {
    const old = p.t;
    p.t = clamp(t, p.from, p.to);
    p.live = p.t >= p.to;
    goal = way = null;
    if (!calm() && Math.abs(p.t - old) > 1) { p.cut = { k: 0 }; wake(); }
    tell();
  }
  /* Where movement is not welcome the picture changes once a second, and no step leaps over the beginning of a wave. */
  function step() {
    const to = p.t + pace(), gate = p.slow.find((z) => z.from > p.t && z.from < to);
    jump(gate ? gate.from : to);
    if (p.live) p.pause();
    else if (p.playing) timer = setTimeout(step, 1000);
  }

  return Object.assign(p, {
    jump,
    /** Whether the time goes on just now, so that something can be on its way. */
    moves,
    on(f) { heard.add(f); return () => heard.delete(f); },
    still: () => !frame,
    /** Where it is going, or where it is. */
    aim: () => goal !== null ? goal : way ? way.b : p.t,
    /** Let the time run to a moment, forwards or backwards. */
    run(to, seconds) {
      if (calm()) { jump(to); return; }
      goal = null;
      way = { a: p.t, b: clamp(to, p.from, p.to), k: 0, seconds };
      p.live = way.b >= p.to;
      wake();
    },
    /** Follow the pointer; called with every movement of it. */
    drag(t) {
      if (calm()) { jump(t); return; }
      way = null;
      goal = clamp(t, p.from, p.to);
      p.live = goal >= p.to;
      wake();
    },
    play() {
      if (p.t >= p.to) jump(p.from);
      goal = way = null;
      p.playing = true;
      p.live = false;
      if (calm()) timer = setTimeout(step, 1000);
      else wake();
      tell();
    },
    pause() {
      if (p.playing && !calm()) { p.cut = { k: 0 }; wake(); }
      p.playing = false;
      clearTimeout(timer);
      tell();
    },
    /** The range of a new answer. The present moves on with its end; the first time `at` is where it begins. */
    range(from, to, at) {
      const first = !p.to;
      p.from = from;
      p.to = to;
      if (first) { p.t = clamp(at, from, to); p.live = p.t >= to; }
      else if (p.live && p.t < to) p.run(to, 0.5);
      else p.t = clamp(p.t, from, to);
    },
  });
}

/* --------------------------------------------------------------- the places */

/* In pixels of a normal window. */
const LARGEST = [250, 190], ALONE = 46, SMALLEST = 5, PAD = 4;  // a card of mine, a card of the others where I have none, the least; around the cells of a basin
const BROAD = 1.6, SHAPE = 1.45;                              // a card is not higher than wide and at most so much wider; this is the shape a name reads best on
const FINE = [9, 14], ROWS = 3;                               // the others' cells, and in how many rows they stand where there is width for it
const HEAD = 56, LINE = 19, ROOM = 14;                        // name and count of a field, a line of text, what is free above it
const MARK = 20, SLOT = [4.5, 14];                            // in the lane: the height of a request, the room of a card
const SCREENS = [1, 0.8, 2 / 3, 0.5];                         // the pixels of the usual screens

/**
 * Where everything goes: the fields stand next to each other, and the same thing is at the same height in all of them. A card of mine
 * gets the most room at which everything fits. u: the unit of lengths, px: a pixel of the screen, before: how it was arranged until now, which stays unless
 * something else is clearly better, so that a new answer with one card more does not turn everything over. `sure`: how large a card is on every screen.
 */
export function arrange(fields, W, H, u, px, before = null) {
  // In how many rows is decided with pixels of half a unit and only then fitted to those there are, so that every screen comes to the same picture.
  const plan = layout(fields, W, H, u, u / 2).best(before);
  if (!plan) return null;
  const fitted = (x) => layout(fields, W, H, u, x), size = (x) => fitted(x).largest(plan.R, plan.joined), a = size(px), all = [a, ...SCREENS.map(size)].filter(Boolean);
  return a && Object.assign(fitted(px).settle(a), { sure: [Math.min(...all.map((x) => x.s)), Math.min(...all.map((x) => x.d))] });
}

function layout(fields, W, H, u, px) {
  const whole = (v) => Math.round(v / px) * px, down = (v) => Math.floor(v / px + 1e-6) * px, n = fields.length, pad = whole(PAD * u), apart = whole(6 * u), head = whole(HEAD * u), between = Math.min(28 * u, W * 0.04);
  const least = fields.map((f) => Math.min((f.small ? 96 : 132) * u, (W - between * (n - 1)) / n));
  const own = fields.some((f) => f.trays.length), others = fields.some((f) => f.others), waits = fields.some((f) => f.waits);
  // Without a card of mine the others are what one looks at, and their count stands in the head.
  const above = others && own ? whole((ROOM + LINE) * u) : 0, lane = waits ? whole((ROOM + LINE + MARK + 2 * PAD) * u) : 0;

  /* How wide a card of mine can be, the largest first, each with the size of the others' cells: whole pixels, and two or more of those
   * cells to a card, so that everything keeps to one grid and mine are what one looks at. */
  const list = [], [low, high] = FINE.map((v) => Math.round(v * u / px));
  for (let s = Math.floor((own ? LARGEST[0] : ALONE) * u / px); s >= SMALLEST * u / px; s--) {
    let k = own ? Math.max(2, Math.ceil(s / high)) : 1;
    while (s % k) k++;
    if (k <= 2 || s / k >= low) list.push([s * px, s / k * px]);
  }
  /* One basin per project, or one for all of them where there is little room. */
  function traysOf(f, i, s, R, joined) {
    const all = sum(f.trays, (g) => g.seats);
    if (!all) return [];
    if (!f.small && !joined) return f.trays.map((g) => ({ of: [g], seats: g.seats, rows: Math.min(R, g.seats) }));
    // The few places of a small field lie flat: as many side by side as its words take, and not more than four on top of each other.
    const flat = clamp(Math.floor((least[i] - 2 * pad) / s), Math.ceil(all / 4), all);
    return [{ of: f.trays, seats: all, rows: Math.min(R, f.small ? Math.ceil(all / flat) : all) }];
  }
  const colsOf = (b) => Math.ceil(b.seats / b.rows);
  /* How it looks with cards of a width in R rows; null when that does not fit. `d` is how high they are then, `ideal` how large they would be on a
   * screen with pixels of any size. */
  function attempt([s, o], R, joined) {
    const trays = fields.map((f, i) => traysOf(f, i, s, R, joined)), flat = trays.flat(), rows = Math.max(0, ...flat.map((b) => b.rows));
    const wide = trays.map((l, i) => Math.max(least[i], sum(l, (b) => colsOf(b) * s + 2 * pad) + apart * Math.max(0, l.length - 1))), over = W - between * (n - 1) - sum(wide);
    let fits = null;
    for (let free = over; free >= 0; free -= o) {
      const deep = fields.map((f, i) => Math.ceil(f.others / Math.max(1, Math.floor((wide[i] - 2 * pad) / o)))), Ro = Math.max(...deep);
      const room = H - head - above - lane - (others ? Ro * o + 2 * pad : 0) - (rows ? 2 * pad : 0), d = rows ? Math.min(s, down(LARGEST[1] * u), down(room / rows)) : 0;
      if (rows ? d * BROAD >= s : room >= 0) {
        const w = rows ? s + over / sum(flat, colsOf) : s, tall = rows ? Math.min(w, LARGEST[1] * u, room / rows) : s;
        fits = { s, d, o, Ro, R, joined, wide: wide.slice(), trays, free, spare: room - rows * d, ideal: [Math.min(w, tall * BROAD), tall] };
      }
      if (fits && Ro <= (own ? ROWS : 1)) return fits;
      // The field with the most rows of others gets wider.
      wide[deep.indexOf(Ro)] += o;
    }
    return fits;
  }
  /** The widest cards that fit in R rows. */
  function largest(R, joined) {
    const all = sum(fields, (f) => sum(f.trays, (g) => g.seats));
    for (const size of list) { const a = size[0] ** 2 / BROAD * all <= W * H && attempt(size, R, joined); if (a) return a; }
    return null;
  }
  /** The rows that give the cards the most room; all projects of a field in one basin only where that makes much of a difference. */
  function best(before) {
    const [apart, together] = [false, true].map((joined) => () => {
      const most = Math.max(1, ...fields.flatMap((f) => joined ? sum(f.trays, (g) => g.seats) : f.trays.map((g) => g.seats)));
      let found = null, top = 0;
      for (let R = 1; R <= most && R * SMALLEST * u <= H; R++) {
        const a = largest(R, joined);
        if (!a) continue;
        const [w, tall] = a.ideal, worth = w * tall * (1 - 0.25 * Math.abs(Math.log(w / tall / SHAPE))) * (before && before.R === R && before.joined === joined ? 1.1 : 1);
        if (worth > top) { top = worth; found = a; }
      }
      return found;
    });
    const a = apart(), b = !a || a.d < 15 * u ? together() : null;
    return b && (!a || b.s * b.d > a.s * a.d * 1.3) ? b : a;
  }

  /* What is left of the width goes between the fields first and then into them, what is left of the height into equal parts above the
   * others and above the lane. Alone, the others stand right below the heads. */
  function settle({ s, d, o, Ro, R, joined, wide, trays, free, spare }) {
    const gap = n > 1 ? between + Math.min(30 * u, free / (n - 1)) : 0, open = fields.filter((f) => !f.small).length || n, wider = (W - gap * (n - 1) - sum(wide)) / open;
    let x = 0;
    const placed = fields.map((f, i) => {
      const field = { x: whole(x), w: whole(wide[i] + (f.small && open < n ? 0 : wider)), trays: [] };
      let left = field.x;
      for (const b of trays[i]) {
        const cols = colsOf(b), first = new Map();
        let seats = 0;
        for (const g of b.of) { first.set(g.id, seats); seats += g.seats; }
        field.trays.push({ x: left, y: head, rows: b.rows, cols, seats, first });
        left += cols * s + 2 * pad + apart;
      }
      x += field.w + gap;
      return field;
    });
    const y = own ? whole(H - lane - (others ? Ro * o + 2 * pad : 0) - (waits ? spare / 2 : 0)) : head, foot = whole(H - (MARK + 2 * PAD) * u);
    // A card in the lane has the room of one of the others' cells, or about half of it so that the longest line of the range fits; the debug
    // clusters must not decide it.
    const long = Math.min(SLOT[1] * u, ...fields.map((f, i) => f.waits && (!f.small || open === n) ? (placed[i].w - 2 * pad) / f.waits : Infinity));
    let z = o;
    for (let k = 2; z > long && o / k >= SLOT[0] * u; k++) z = o / k;
    return { s, d, o, Ro, R, joined, pad, own, z: Math.max(px, Math.round(z / px) * px), fields: placed,
      theirs: others ? { line: own ? y - whole(LINE * u) : null, y } : null, lane: waits ? { line: whole(foot - LINE * u), y: foot } : null };
  }
  return { largest, best, settle };
}

/* ------------------------------------------------------- what a card looks like */

const WAITS = 1, RUNS = 2;
/** What a run was at a moment: 0 nothing, 1 waiting for a card, 2 on one. */
export const stateAt = (r, t) => t < r.asked ? 0 : r.left === null || t < r.left ? WAITS : r.from !== null && (r.until === null || t < r.until) ? RUNS : 0;

/** For so long after its last card a wave is what one asks about: the signs stay in the places, beside the counts and in the head. */
export const AFTER = 3600;
/* All in seconds of the time that is shown: how long a card needs from the lane to its place, to come where it did not wait, and to go; how
 * long one that is taken back is lit before it falls, and the frame of its place stays; and how long a gap in the lane needs to close. */
const FLY = 60, GROW = 50, FADE = 150, LIT = 45, FALL = 110, SCAR = 600, CLOSE = 60;
/* A card wears its full colour in its first minutes, and in six hours it has come to rest. */
const YOUNG = 180, OLD = 21600, REST = 0.52, STEPS = 24;
const strength = (age) => 1 - clamp(Math.log(Math.max(1, age / YOUNG)) / Math.log(OLD / YOUNG), 0, 1);

let paints = new Map(), painted = -1;
/** A colour token at rest (0), at full strength (1), or in between. */
export function paint(color, k) {
  if (painted !== themeVersion()) { paints = new Map(); painted = themeVersion(); }
  const step = Math.round(k * STEPS), key = color + step;
  if (!paints.has(key)) paints.set(key, mix(mix(tone('--well'), tone(color), REST), tone(color), step / STEPS));
  return paints.get(key);
}

/* ---------------------------------------------------------------- the stage */

/** A sign on a card, about (x, y) and `size` wide: a triangle that points down for one that was taken, a cross for one that failed, a tick for one that is done. */
export function sign(ctx, kind, x, y, size, color) {
  const r = size / 2, line = (...points) => points.forEach(([a, b], i) => ctx[i ? 'lineTo' : 'moveTo'](x + a * r, y + b * r));
  ctx.fillStyle = ctx.strokeStyle = color;
  ctx.lineWidth = Math.max(1.2, size * 0.2);
  ctx.beginPath();
  if (kind === 'taken') { line([-1, -0.72], [1, -0.72], [0, 0.78]); ctx.fill(); return; }
  if (kind === 'done') line([-0.95, 0.05], [-0.3, 0.7], [0.95, -0.65]); else { line([-0.8, -0.8], [0.8, 0.8]); line([0.8, -0.8], [-0.8, 0.8]); }
  ctx.stroke();
}

/* What the cards say, all of them alike: nothing; the end of the name; above it what tells that from the same end of another; the time as well;
 * the time in large; the whole name, the time and how it ends. [least width, least height] of a card for the last three. */
const MUTE = 0, ONE = 1, TWO = 2, TIMED = 3, LARGE = 4, ALL = 5, NEEDS = { [ALL]: [118, 92], [LARGE]: [72, 66], [TIMED]: [62, 46] };
/* What the first part of a name may take, in steps, so that all screens come to the same words. */
const STEPPED = [24, 30, 36, 44, 56, 70, 88, 110, 140, 180, 230];
const CORNER = 17;                                             // what a sign takes from the line of the name on a large card

function buildStage(host, first) {
  let p = first, G = null, made = null, places = new Map(), widths = new Map(), labels = new Map(), notes = new Map(), over = null, under = null, said = '', faded = null;
  host.classList.add('stage');
  const cv = canvas(host, draw), words = el('div', { class: 'stage-words' }), before = document.createElement('canvas');
  host.appendChild(words);
  cv.node.tabIndex = 0;
  cv.node.setAttribute('role', 'img');
  cv.node.removeAttribute('aria-hidden');

  /** The two moments of a comparison, the earlier one first, or null; and the moment the picture is of. */
  const pair = () => p.mark === null ? null : [Math.min(p.mark, p.time.t), Math.max(p.mark, p.time.t)];
  const moment = () => p.mark === null ? p.time.t : Math.max(p.mark, p.time.t);

  /* Sizes and places; worked out again when the room, the theme or the number of places changes. */
  function fit(ctx, W, H, dpr) {
    const u = unit(), size = [W, H, dpr, u, themeVersion()].join(), same = made && made.size === size;
    if (same && made.fields === p.fields) return;
    const side = 11 * u, top = 2 * u, a = p.fields.length ? arrange(p.fields, W - 2 * side, H - 2 * top, u, 1 / dpr, same && made.range === p.range ? G : null) : null;
    const snap = (v) => Math.round(v * dpr) / dpr, slit = (s) => Math.max(1, snap(Math.min(s * 0.11, 5 * u)));
    made = { size, fields: p.fields, range: p.range };
    places = new Map();
    widths = new Map();
    labels = new Map();
    said = '';
    G = a && Object.assign(a, { u, side: snap(side), top: snap(top), snap, gap: slit(Math.min(a.s, a.d)), v: a.o - slit(a.o), mark: snap(MARK * u) });
    if (!G) return;
    Object.assign(G, { w: G.s - G.gap, tall: G.d - G.gap });
    G.rim = clamp(G.w * 0.07, 3 * u, 10 * u);
    // Who stood in a place, one after the other.
    for (const f of G.fields) for (const b of f.trays) b.runs = Array.from({ length: b.seats }, () => []);
    for (const r of p.runs) if (r.from !== null) for (const n of r.seats) trayOf(r).runs[trayOf(r).first.get(r.tray) + n].push(r);
    for (const f of G.fields) for (const b of f.trays) for (const l of b.runs) l.sort((x, y) => x.from - y.from);
    G.voice = G.own ? voice(ctx) : MUTE;
    G.ground = ground(W, H, dpr);
  }
  const trayOf = (r) => G.fields[r.field].trays.find((b) => b.first.has(r.tray));

  /* How much they all say, with letters as narrow as the longest name of a basin needs, or of all of them where the names are titles. It goes by the
   * smallest card and the widest slit of any screen. `room`: for a line; `whole`: every name has room for what stands before its end. */
  function voice(ctx) {
    const { u } = G, [s, d] = G.sure.map((v) => v / u), slit = Math.max(1, Math.min(s * 0.11, d * 0.11, 5) + 0.5), w = s - slit, tall = d - slit, large = [ALL, LARGE, TIMED].find((k) => w >= NEEDS[k][0] && tall >= NEEDS[k][1]);
    const trays = G.fields.flatMap((f) => f.trays), room = G.room = (w - 2 * clamp(w * 0.07, 3, 10) - (large === LARGE ? CORNER : 0)) * u, all = (b, font, text) => b.runs.every((l) => l.every((r) => widthOf(ctx, font, text(r)) <= room));
    G.step = Math.max(0, ...STEPPED.filter((v) => v * u <= room)) * u;
    for (const b of trays) b.letters = large ? PLAIN : SMALL.find(([, font]) => all(b, font, (r) => r.tail));
    G.title = large === ALL && TITLES.find((font) => trays.every((b) => all(b, font, (r) => r.name))) || TITLES[0];
    G.whole = !!large && trays.every((b) => all(b, PLAIN[0], frontOf));
    // One name that has no room would leave a card without one beside the others.
    return large || (tall < 14 || trays.some((b) => !b.letters) ? MUTE : tall < 25 ? ONE : TWO);
  }
  const frontOf = (r) => r.tail ? r.name.slice(0, -r.tail.length).replace(/[-_]$/, '') : '';

  /* What the cards stand in, drawn once and then only copied. */
  function ground(W, H, dpr) {
    const node = document.createElement('canvas'), g = node.getContext('2d'), { u, side, top, pad } = G;
    node.width = Math.round(W * dpr);
    node.height = Math.round(H * dpr);
    g.scale(dpr, dpr);
    // A basin ends where its cells end.
    const hole = (x, y, n, rows, wide, high, slit) => {
      const full = Math.floor(n / rows), rest = n % rows, rim = 2 * pad - slit;
      if (full) basin(g, x, y, full * wide + rim, rows * high + rim);
      if (rest) basin(g, x + full * wide, y, wide + rim, rest * high + rim);
    };
    G.fields.forEach((f, i) => {
      const x = side + f.x, { others, waits } = p.fields[i];
      for (const b of f.trays) {
        hole(side + b.x, top + b.y, b.seats, b.rows, G.s, G.d, G.gap);
        // In a place with room for words they say who left it.
        for (let k = 0; k < b.seats && G.voice < LARGE; k++) spot(g, seatAt(b, k));
      }
      if (others) basin(g, x, top + G.theirs.y, f.w, G.Ro * G.o - (G.o - G.v) + 2 * pad);
      if (waits) basin(g, x, top + G.lane.y, f.w, G.mark + 2 * pad);
    });
    return node;
  }

  /* A place without a card. */
  function spot(ctx, [x, y]) {
    const { w, tall, snap, u } = G, dot = snap(clamp(Math.min(w, tall) * 0.07, 1.5, 3 * u));
    ctx.fillStyle = tone('--line-2');
    ctx.fillRect(snap(x + (w - dot) / 2), snap(y + (tall - dot) / 2), dot, dot);
  }
  /* The upper left corners of the cards of a run. */
  const seatAt = (b, i) => [G.side + b.x + G.pad + Math.floor(i / b.rows) * G.s, G.top + b.y + G.pad + i % b.rows * G.d];
  function placeOf(r) {
    let at = places.get(r);
    if (!at) {
      const b = trayOf(r);
      places.set(r, at = r.seats.map((n) => seatAt(b, b.first.get(r.tray) + n)));
    }
    return at;
  }
  const dim = (r) => p.focus && p.focus !== r.group ? 0.2 : 1;

  /* --------------------------------------------------------------- the picture */

  function draw(ctx, W, H, dpr) {
    fit(ctx, W, H, dpr);
    if (!G) return;
    const { cut } = p.time, two = pair(), t = moment(), live = p.time.moves() && t === p.time.t;
    ctx.drawImage(G.ground, 0, 0, W, H);
    p.fields.forEach((f, i) => mass(ctx, f, G.fields[i], t, live));
    if (G.lane) p.fields.forEach((f, i) => waiting(ctx, i, t, live));
    if (two) changes(ctx, two); else cards(ctx, t, live);
    ctx.globalAlpha = 1;
    for (const r of p.runs) if (p.lit.includes(r.key)) ring(ctx, r, t);
    if (over && over.run) ring(ctx, over.run, t);
    if (cut) { ctx.globalAlpha = (1 - cut.k) ** 2; ctx.drawImage(before, 0, 0, W, H); ctx.globalAlpha = 1; }
    write(t);
  }

  /* My cards: what the empty places say, what stands with its words, and above it what is on its way. */
  function cards(ctx, t, live) {
    const here = [], gone = [], rising = [];
    for (const r of p.runs) {
      if (r.from === null || t < r.from) continue;
      if (r.until === null || t < r.until) (live && G.lane && r.from > r.asked && t - r.from < FLY ? rising : here).push(r);
      else if (t - r.until < (r.end === 'taken' ? AFTER : FADE)) gone.push(r);
    }
    if (G.voice >= LARGE) for (const f of G.fields) for (const b of f.trays) b.runs.forEach((_, i) => empty(ctx, lastIn(b, i, t), seatAt(b, i), t));
    for (const r of gone) if (r.end === 'taken') scar(ctx, r, t, live);
    for (const r of here) stand(ctx, r, t - r.from, live);
    speak(ctx);
    if (!live) return;
    for (const r of gone) if (r.end !== 'taken') leave(ctx, r, (t - r.until) / FADE); else if (t - r.until < LIT + FALL) fall(ctx, r, t - r.until);
    for (const r of rising) rise(ctx, r, slow((t - r.from) / FLY));
  }
  /* A card about the middle of its place, k as large as that. */
  function put(ctx, [x, y], k, color) { const w = G.w * k, h = G.tall * k; tile(ctx, x + (G.w - w) / 2, y + (G.tall - h) / 2, w, h, color); }
  /* What is faint or hollow covers the dot of its place all the same. */
  function clear(ctx, [x, y]) {
    const a = ctx.globalAlpha;
    ctx.globalAlpha = 1;
    ctx.fillStyle = tone('--well');
    ctx.fillRect(x, y, G.w, G.tall);
    ctx.globalAlpha = a;
  }
  function stand(ctx, r, age, live) {
    const color = paint(r.color, strength(age)), k = live && age < GROW ? mid(0.4, 1, slow(age / GROW)) : 1;
    ctx.globalAlpha = dim(r);
    for (const at of placeOf(r)) { if (ctx.globalAlpha < 1) clear(ctx, at); put(ctx, at, k, color); if (k === 1) inscribe(ctx, r, at, age, color); }
  }
  /* It has got its cards: each leaves the line for its place and fills up on the way. */
  function rise(ctx, r, k) {
    const [x0, y0, , h0] = markAt(r.field, startOf(r), 1);
    placeOf(r).forEach(([x, y], i) => {
      const X = mid(x0 + i * G.z, x, k), Y = mid(y0, y, k), w = mid(G.z, G.w, k), tall = mid(h0, G.tall, k);
      ctx.globalAlpha = dim(r) * k;
      tile(ctx, X, Y, w, tall, paint(r.color, 1));
      ctx.globalAlpha = dim(r);
      outline(ctx, X, Y, w, tall, tone(r.color));
    });
  }
  /* One that is done goes out where it stood. */
  function leave(ctx, r, k) {
    ctx.globalAlpha = dim(r) * (1 - k);
    for (const at of placeOf(r)) put(ctx, at, 1 - 0.3 * k, paint(r.color, 0));
  }
  /* One that is taken back is struck by the colour of a loss and falls out of its place. */
  function fall(ctx, r, age) {
    const k = clamp((age - LIT) / FALL, 0, 1), big = 1 + 0.14 * Math.max(0, 1 - age / LIT) ** 2, w = G.w * big, tall = G.tall * big;
    ctx.globalAlpha = dim(r) * (1 - k ** 1.6);
    placeOf(r).forEach(([x, y], i) => {
      const lean = ((r.seats[i] * 37) % 9 - 4) / 4;
      ctx.save();
      ctx.translate(x + G.w / 2 + lean * k * G.w * 0.35, y + G.tall / 2 + k * k * Math.min(G.d * 2.6, 130 * G.u));
      ctx.rotate(lean * k * 0.4);
      tile(ctx, -w / 2, -tall / 2, w, tall, tone('--crit'));
      ctx.restore();
    });
  }
  /* The place it falls out of stays marked for a while and says whose it was; the sign appears once the card is out of the way. Where another one has
   * stood since, nothing is said of the one before it. */
  function scar(ctx, r, t, live) {
    const age = t - r.until, k = Math.min(live ? clamp((age - LIT) / FALL * 2 - 1, 0, 1) : 1, 4 * (1 - age / AFTER)), b = trayOf(r);
    for (const [i, at] of placeOf(r).entries()) {
      if (lastIn(b, b.first.get(r.tray) + r.seats[i], t) !== r) continue;
      ctx.globalAlpha = dim(r) * k;
      left(ctx, r, at, 'taken', tone('--ink-4'));
      if (age < SCAR) { ctx.globalAlpha = dim(r) * (1 - age / SCAR); outline(ctx, ...at, G.w, G.tall, tone('--crit')); }
    }
  }
  /* An empty place with the sign of how its card went, and the name of that where the cards have names. */
  function left(ctx, r, at, kind, color, width) {
    clear(ctx, at);
    outline(ctx, ...at, G.w, G.tall, color, width);
    signs(ctx, at, [kind], kind === 'taken' ? tone('--crit') : tone('--ink-2'));
    if (G.voice === TWO || G.voice === TIMED) nameAt(ctx, r, at, tone('--ink-2'), true);
  }

  /* The signs of a card stand in its middle, above the end of the name where it has one, or in the corner that the words of a large one leave free. */
  function signs(ctx, [x, y], kinds, color) {
    const { u, w, tall, rim, voice } = G, size = voice <= ONE ? clamp(Math.min(w, tall) * 0.44, 5 * u, 15 * u) : voice < LARGE ? 9 * u : 13 * u, step = size + 3 * u, all = kinds.length * step - 3 * u;
    const X = voice <= ONE ? x + (w - all) / 2 : voice < LARGE ? x + rim : x + w - rim - all, Y = voice <= ONE ? y + tall / 2 : voice < LARGE ? y + rim + size / 2 : y + tall - rim - size / 2;
    kinds.forEach((kind, i) => { const at = X + i * step + size / 2; if (kind === 'more' || kind === 'less') stroke(ctx, kind, at, Y, size, color); else sign(ctx, kind, at, Y, size, color); });
  }
  /* A plus or a minus, on whole pixels. */
  function stroke(ctx, kind, x, y, size, color) {
    const { snap, u } = G, line = snap(Math.max(1.5, size * 0.18)), long = line + 2 * snap((size - line) / 2), X = snap(x - long / 2), Y = snap(y - long / 2), d = (long - line) / 2;
    ctx.fillStyle = color;
    ctx.fillRect(X, Y + d, long, line);
    if (kind === 'more') ctx.fillRect(X + d, Y, line, long);
  }

  /* ------------------------------------------------------- what is written on them */

  /* What stands above the end of a name, and that; on small cards in narrow letters. */
  const STRETCH = { expanded: '125%', condensed: '75%', 'extra-condensed': '62.5%', 'ultra-condensed': '50%' };
  const PLAIN = [[11, 500], [11, 640]], SMALL = Object.keys(STRETCH).slice(1).map((wide) => PLAIN.map((font) => [...font, wide])), TITLES = [undefined, 'condensed', 'extra-condensed'].map((wide) => [13, 640, wide]);
  /* A font of the canvas: [size, weight, how wide its letters are]. Not every browser takes the width from the font itself, but all of them take it from
   * the element. */
  function use(ctx, [size, weight, wide]) {
    cv.node.style.fontStretch = STRETCH[wide] || '';
    ctx.font = `${weight} ${wide ? wide + ' ' : ''}${size * unit()}px ${tone('--font')}`;
  }
  /* To set a font costs more than to write with it: what is measured is kept, and all words are written at the end, one font after the other. */
  function kept(ctx, font, text, find) {
    const key = [font, text].join();
    if (!widths.has(key)) { use(ctx, font); widths.set(key, find()); }
    return widths.get(key);
  }
  const widthOf = (ctx, font, text) => kept(ctx, font, text, () => ctx.measureText(text).width);
  const cutTo = (ctx, font, name, room) => kept(ctx, font, name + ' ' + Math.round(room), () => nameIn(ctx, name, room));
  function say(ctx, font, text, x, y, color) {
    if (!text) return;
    if (!notes.has(String(font))) notes.set(String(font), { font, list: [] });
    notes.get(String(font)).list.push([text, x, y, color, ctx.globalAlpha]);
  }
  function speak(ctx) {
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';
    for (const { font, list } of notes.values()) {
      use(ctx, font);
      for (const [text, x, y, color, a] of list) { ctx.globalAlpha = a; ctx.fillStyle = color; ctx.fillText(text, x, y); }
    }
    notes = new Map();
  }
  /* A time and its word, below each other where one line has no room for both. */
  const inLines = (ctx, time, word, room) => widthOf(ctx, [12, 500], `${time} ${word}`) <= room ? [`${time} ${word}`] : [time, word];

  /** What a card calls its run: [the upper line, the lower one]. Where there is room for it that is the whole name, on two lines when it needs them. Else the
   *  lower line is the end of the name and the upper one as many whole parts as fit of what tells that from the same end of another: gaia, s4. A name
   *  without a short end is there as a whole or cut. */
  function lines(ctx, r) {
    let l = labels.get(r.key);
    if (l) return l;
    const { room, step } = G, [upper, lower] = trayOf(r).letters, fits = (font, text) => widthOf(ctx, font, text) <= step, parts = r.head ? r.head.split('-') : [];
    let n = parts.length;
    while (n && !fits(upper, parts.slice(0, n).join('-'))) n--;
    l = G.whole && fits(lower, r.name) ? ['', r.name] : [G.whole ? frontOf(r) : parts.slice(0, n).join('-'), r.tail && widthOf(ctx, lower, r.tail) <= room ? r.tail : cutTo(ctx, lower, r.name, room)];
    labels.set(r.key, l);
    return l;
  }
  /* The name at the foot of a card, or in the middle of a flat one. On a low card a sign takes the place of the upper line. */
  function nameAt(ctx, r, [x, y], ink, signed) {
    const { u, tall, rim, voice } = G, [upper, lower] = trayOf(r).letters, [head, end] = lines(ctx, r), foot = voice === ONE ? y + tall / 2 + 4 * u : y + tall - rim - 0.5 * u;
    if (voice > TWO || (voice === TWO && !signed)) say(ctx, upper, head, x + rim, foot - 12 * u, ink);
    say(ctx, lower, end, x + rim, foot, ink);
  }
  /* `signed`: how many signs of a comparison stand on it as well. */
  function inscribe(ctx, r, [x, y], age, color, signed = 0) {
    const { u, tall, rim, voice, title, room } = G, ink = inkOn(color), t = moment();
    // On flat cards there is room for the signs of a comparison or for names, so that all of them have the same.
    if (voice === MUTE || (voice === ONE && p.mark !== null)) return;
    const [n, word] = spanParts(age / 60), large = [28, 600, 'expanded'], number = [voice === LARGE ? 16 : 13, 600, 'expanded'];
    if (voice === ALL) {
      say(ctx, title, cutTo(ctx, title, r.name, room), x + rim, y + rim + 11 * u, ink);
      say(ctx, large, n, x + rim - 1, y + rim + 45 * u, ink);
      say(ctx, [13, 500], word, x + rim + widthOf(ctx, large, n) + 5 * u, y + rim + 45 * u, ink);
      // What becomes of it is what one came to see.
      const then = r.until !== null ? inLines(ctx, near(r.until, t), r.went, room - (signed && 2 + 16 * signed) * u) : p.time.to - t < 120 ? [] : [p.mark === null ? '到现在还在跑' : '还在跑'];
      then.forEach((text, i) => say(ctx, [12, 500], text, x + rim, y + tall - rim - (1 + 16 * (then.length - 1 - i)) * u, ink));
      return;
    }
    if (voice === LARGE || (voice === TIMED && !signed)) {
      const line = y + rim + (voice === LARGE ? 13 : 10.5) * u;
      say(ctx, number, n, x + rim, line, ink);
      say(ctx, [11, 500], word, x + rim + widthOf(ctx, number, n) + 3 * u, line, ink);
    }
    nameAt(ctx, r, [x, y], ink, signed);
  }
  /* A place with room for words says who left it, for as long as a card needs to come to rest; then it is a dot like all the others. `r`: who stood
   * there last, if anybody. */
  function empty(ctx, r, at, t) {
    if (r && (r.until === null || r.until > t)) return;
    ctx.globalAlpha = r ? dim(r) : 1;
    if (r && t - r.until < OLD) remember(ctx, r, at, t); else spot(ctx, at);
  }
  function remember(ctx, r, [x, y], t) {
    const { u, rim, room } = G, all = G.voice === ALL, title = [13, 500, G.title[2]], ink = tone('--ink-3'), time = near(r.until, t);
    if (all) {
      say(ctx, title, cutTo(ctx, title, r.name, room), x + rim, y + rim + 11 * u, ink);
      inLines(ctx, time, r.went, room).forEach((text, i) => say(ctx, [12, 500], text, x + rim, y + rim + (30 + 16 * i) * u, ink));
      return;
    }
    say(ctx, [11, 500], time, x + rim, y + rim + 10 * u, ink);
    say(ctx, [11, 500], r.went, x + rim, y + rim + 25 * u, ink);
    nameAt(ctx, r, [x, y], ink, false);
  }

  /* ----------------------------------------------------- what is not mine, and what waits */

  /* The others: so many cells, whoever they belong to. What came or went last did so at the end. */
  function mass(ctx, f, { x }, t, live) {
    if (!f.others) return;
    const k = lastAt(f.rest, t, (e) => e.t), n = k < 0 ? 0 : f.rest[k].is, faint = p.focus && p.focus !== 'others' ? 0.2 : 1, { v } = G;
    // Small ones are plain squares, large ones cells like mine.
    const cell = (i, color, fallen = 0) => { const X = G.side + x + G.pad + Math.floor(i / G.Ro) * G.o, Y = G.top + G.theirs.y + G.pad + i % G.Ro * G.o + fallen; if (G.own) { ctx.fillStyle = color; ctx.fillRect(X, Y, v, v); } else tile(ctx, X, Y, v, v, color); };
    ctx.globalAlpha = faint;
    for (let i = 0; i < n; i++) cell(i, tone('--strip'));
    for (let j = k; live && j >= 0 && t - f.rest[j].t < LIT + FALL; j--) {
      const e = f.rest[j], age = t - e.t, way = clamp((age - LIT) / FALL, 0, 1);
      if (e.is > e.was) continue;
      ctx.globalAlpha = faint * (e.taken ? 1 - way ** 1.6 : Math.max(0, 1 - age / FADE));
      for (let i = Math.max(n, e.is); i < e.was; i++) cell(i, tone(e.taken ? '--crit' : '--strip'), e.taken ? way * way * G.o * 1.6 : 0);
    }
    ctx.globalAlpha = 1;
  }

  /* Who stands in the lane of a field, and how many cards are before each of them. Where one has left, those behind it move up. */
  function lineAt(i, t, live) {
    const marks = [];
    let at = 0;
    for (const r of p.fields[i].line) {
      if (r.asked > t) break;
      if (r.left === null || t < r.left) { marks.push({ r, at }); at += r.gpus; } else if (live) at += r.gpus * (1 - slow((t - r.left) / CLOSE));
    }
    return { marks, cards: at };
  }
  /** Where in the line it stood when it got its cards. */
  function startOf(r) {
    let at = 0;
    for (const q of p.fields[r.field].line) { if (q === r) break; at += q.left === null || r.left < q.left ? q.gpus : q.gpus * (1 - slow((r.left - q.left) / CLOSE)); }
    return Math.min(at, roomIn(r.field, at));
  }
  /* So many cards of the line have room; the end of a longer one is only a number. */
  function roomIn(i, cards) {
    const W = G.fields[i].w - 2 * G.pad, all = Math.floor(W / G.z);
    return cards <= all ? all : Math.floor((W - 30 * G.u) / G.z);
  }
  const slit = () => G.snap(clamp(G.z * 0.16, 1, 2 * G.u));
  const markAt = (i, at, cards) => [G.side + G.fields[i].x + G.pad + G.snap(at * G.z), G.top + G.lane.y + G.pad, cards * G.z - slit(), G.mark];
  function waiting(ctx, i, t, live) {
    const { marks, cards } = lineAt(i, t, live), room = roomIn(i, cards);
    for (const { r, at } of marks) {
      if (at >= room) break;
      ctx.globalAlpha = dim(r);
      outline(ctx, ...markAt(i, at, Math.min(r.gpus, room - at)), tone(r.mine ? r.color : '--ink-4'));
    }
    ctx.globalAlpha = 1;
    if (cards <= room) return;
    const [x, y, , h] = markAt(i, room, 1);
    say(ctx, [11, 500], '+' + num(Math.round(cards) - room), x + 5 * G.u, y + h / 2 + 4 * G.u, tone('--ink-2'));
  }

  /* ------------------------------------------------------------- two moments at once */

  /* What stayed steps back. What has come stands in its colour with a plus, and what is gone has left its place empty, with a minus or the sign of a
   * loss. Where one came after another there are both signs and the colour is at rest: they make no difference in number, so that what is bright
   * and what is empty say by how much there is more or less. */
  function changes(ctx, [from, to]) {
    for (const f of G.fields) for (const b of f.trays) for (let k = 0; k < b.seats; k++) {
      const at = seatAt(b, k), is = standing(b, k, to), was = standing(b, k, from), how = was && was.end === 'taken' && was.until <= to ? 'taken' : 'less';
      ctx.globalAlpha = is || was ? dim(is || was) : 1;
      if (!is && !was) { if (G.voice >= LARGE) spot(ctx, at); continue; }
      if (!is) {
        left(ctx, was, at, how, tone(was.color), 1.5 * G.u);
        if (G.voice >= LARGE) remember(ctx, was, at, to);
        continue;
      }
      if (is === was) ctx.globalAlpha *= 0.55;
      const color = was ? paint(is.color, 0) : tone(is.color);
      clear(ctx, at);
      put(ctx, at, 1, color);
      const kinds = is === was ? [] : was ? [how, 'more'] : ['more'];
      inscribe(ctx, is, at, to - is.from, color, kinds.length);
      signs(ctx, at, kinds, inkOn(color));
    }
    speak(ctx);
  }
  /* Who came to a place last, and who had it at a moment. */
  const lastIn = (b, k, t) => b.runs[k][lastAt(b.runs[k], t, (r) => r.from)];
  function standing(b, k, t) {
    const r = lastIn(b, k, t);
    return r && stateAt(r, t) === RUNS ? r : null;
  }
  const showsAt = (r, t) => stateAt(r, t) === RUNS || (r.from !== null && (p.mark !== null ? stateAt(r, pair()[0]) === RUNS : r.end === 'taken' && t >= r.until && t - r.until < AFTER));

  /** Where a run is to be seen, in the lane or in its places, which are its own for a minute after it: [[x, y, w, h]]. */
  function boxesOf(r, t) {
    if (r.mine && (showsAt(r, t) || (r.from !== null && r.until !== null && t >= r.until && t - r.until < 60))) return placeOf(r).map(([x, y]) => [x, y, G.w, G.tall]);
    if (!G.lane || stateAt(r, t) !== WAITS) return [];
    const { marks, cards } = lineAt(r.field, t), room = roomIn(r.field, cards), m = marks.find((x) => x.r === r);
    return m && m.at < room ? [markAt(r.field, m.at, Math.min(r.gpus, room - m.at))] : [];
  }
  function ring(ctx, r, t) {
    const around = [];
    // Cards of a run that stand below each other have one ring.
    for (const [x, y, w, h] of boxesOf(r, t)) { const last = around[around.length - 1]; if (last && last[0] === x) last[3] = y + h - last[1]; else around.push([x, y, w, h]); }
    ctx.strokeStyle = tone('--pick');
    ctx.lineWidth = 2;
    for (const [x, y, w, h] of around) { ctx.beginPath(); ctx.roundRect(x - 2, y - 2, w + 4, h + 4, corner(Math.min(w, h)) + 1); ctx.stroke(); }
  }

  /* ----------------------------------------------------------------- the words */

  function write(t) {
    const two = pair(), now = p.fields.map((f, i) => {
      const w = two ? null : p.waves.filter((x) => x.field === i && t >= x.from && t < x.t_end + AFTER).pop();
      return Object.assign({ hit: w && (t <= w.t_end ? 'wave' : 'flag'), was: two && f.count(two[0]).mine }, f.count(t));
    });
    const key = JSON.stringify(now);
    if (key === said) return;
    said = key;
    render(words, now.map((c, i) => heading(p.fields[i], G.fields[i], c)));
  }
  function heading(f, { x, w }, c) {
    const at = (y) => ({ left: G.side + x + 'px', width: w + 'px', top: G.top + y + 'px' }), figure = (n) => h('b', null, num(n)), all = c.waits + c.theirs;
    return [
      h('div', { key: f.id, class: 'field-head', style: at(0) }, h('b', null, f.name),
        h('span', null, G.own && c.was !== null && c.was !== c.mine ? h('span', { class: 'num is-was' }, num(c.was)) : null,
          h('b', { class: G.own && !c.mine ? 'num is-nil' : 'num' }, num(G.own ? c.mine : c.others)), G.own ? '我的' : '在用', c.hit ? h('span', { class: 'field-hit', 'data-kind': c.hit }, icon(c.hit)) : null)),
      G.own && f.others ? h('div', { key: f.id + '/others', class: 'field-line', style: at(G.theirs.line) }, '别人的 ', figure(c.others)) : null,
      f.waits ? h('div', { key: f.id + '/lane', class: 'field-line', style: at(G.lane.line) }, all ? ['在排队 ', figure(all), G.own && c.waits ? ['，我的 ', figure(c.waits)] : null] : '没有任务在排队') : null,
    ];
  }

  /* ---------------------------------------------------------- what is pointed at */

  /* What is under a point: a run, a place of mine where none is, or the others of a field. */
  function find(X, Y) {
    const t = moment(), on = ([x, y, w, h]) => X >= x - 2 && X <= x + w + 2 && Y >= y - 2 && Y <= y + h + 2, inside = (r) => placeOf(r).some(([x, y]) => on([x, y, G.w, G.tall]));
    const run = p.runs.find((r) => stateAt(r, t) === RUNS && inside(r)) || p.runs.find((r) => showsAt(r, t) && inside(r));
    if (run) return { run, was: p.mark === null || stateAt(run, t) !== RUNS ? null : p.runs.find((r) => r !== run && stateAt(r, pair()[0]) === RUNS && inside(r)) };
    const i = G.fields.findIndex((f) => X >= G.side + f.x - 2 && X <= G.side + f.x + f.w + 2), f = G.fields[i];
    if (!f) return null;
    for (const b of f.trays) for (let k = 0; k < b.seats; k++) {
      const [x, y] = seatAt(b, k), l = b.runs[k], j = lastAt(l, t, (r) => r.from);
      if (on([x, y, G.w, G.tall])) return { before: l[j], after: l[j + 1] };
    }
    if (G.theirs) {
      const row = Math.floor((Y - G.top - G.theirs.y - G.pad) / G.o), col = Math.floor((X - G.side - f.x - G.pad) / G.o);
      if (row >= 0 && row < G.Ro && col >= 0 && col * G.Ro + row < p.fields[i].count(t).others) return { field: i };
    }
    const { marks, cards } = G.lane && p.fields[i].waits ? lineAt(i, t) : { marks: [] }, room = marks.length ? roomIn(i, cards) : 0, m = marks.find(({ r, at }) => at < room && on(markAt(i, at, Math.min(r.gpus, room - at))));
    return m ? { run: m.r } : null;
  }
  function light(what, x, y) {
    if ((what && what.run) !== (over && over.run)) cv.repaint();
    over = what;
    cv.node.style.setProperty('cursor', what && what.run && what.run.mine ? 'pointer' : 'default');
    if (what) showTip(host, x, y, p.tip(what, moment())); else hideTip(host);
  }
  /* The cards change under a pointer that rests: while the time runs it is looked at ten times a second. */
  let looked = 0;
  function look() {
    const now = performance.now();
    if (!under || !G || (!p.time.still() && now - looked < 100)) return;
    looked = now;
    light(find(under[0], under[1]), under[2], under[3]);
  }
  const pick = () => { if (over && over.run && over.run.mine) p.onPick(over.run); };
  pointer(cv.node, { move(X, Y, e) { under = [X, Y, e.clientX, e.clientY]; look(); }, leave() { under = null; light(null); }, click: pick });
  /* Up and down go through my cards, on from the last one; left and right are for the time. Escape takes back the card the keys went to;
   * below the pointer there nearly always is one, and there it is meant for the page. */
  let stood = null;
  cv.node.addEventListener('keydown', (e) => {
    const d = { ArrowDown: 1, ArrowUp: -1 }[e.key], t = moment();
    if (e.key === 'Enter') { pick(); if (!under) light(null); }
    else if (e.key === 'Escape' && over && !under) { e.stopPropagation(); light(null); }
    if (!d || !G) return;
    e.preventDefault();
    const place = (r) => placeOf(r)[0], own = p.runs.filter((r) => stateAt(r, t) === RUNS).sort((a, b) => a.field - b.field || place(a)[0] - place(b)[0] || place(a)[1] - place(b)[1]);
    if (!own.length) return;
    const at = over && over.run ? over.run.key : stood, run = own[clamp(own.findIndex((r) => r.key === at) + d, 0, own.length - 1)], b = cv.node.getBoundingClientRect();
    stood = run.key;
    light({ run }, b.left + place(run)[0] + G.w / 2, b.top + place(run)[1] + G.tall / 2);
  });
  cv.node.addEventListener('blur', () => { if (!under) light(null); });

  /* The picture before a jump or a stop is kept, to fade over the new one. */
  const off = p.time.on(({ cut }) => {
    if (cut && cut !== faded) { before.width = cv.node.width; before.height = cv.node.height; before.getContext('2d').drawImage(cv.node, 0, 0); }
    faded = cut;
    cv.repaint();
    look();
  });
  const name = () => cv.node.setAttribute('aria-label', p.label);
  name();
  return {
    update(next) {
      const same = ['runs', 'fields', 'waves', 'mark', 'focus'].every((k) => next[k] === p[k]) && String(next.lit) === String(p.lit);
      // A new answer brings every run as a new object; the one that is pointed at stays the same.
      if (next.runs !== p.runs && over && over.run) over = { run: next.runs.find((r) => r.key === over.run.key) };
      p = next;
      name();
      if (!same) cv.repaint();
    },
    destroy() { off(); cv.destroy(); hideTip(host); },
  };
}

export const Stage = island({ create: buildStage });

/* ---------------------------------------------------------- the whole range */

const START = 6, END = 42;                        // left of the strip there is room for half a flag, right of it for the figure of the scale

/** The course of the cards over the range, drawn once in the projects' colours for what has been and once in grey for what comes. */
function courseOf({ load: { times, rows, all }, parts }, W, H, dpr, { from, x, y, right }) {
  const xs = [], at = [];
  for (let i = Math.max(0, lastAt(times, from)); i < times.length && x(times[i]) <= right; i++) {
    const X = Math.max(x(from), x(times[i]));
    // Changes closer together than half a pixel are drawn as one.
    if (xs.length && X - xs[xs.length - 1] < 0.5) at[at.length - 1] = i; else { xs.push(X); at.push(i); }
  }
  xs.push(right);
  const make = (layers) => {
    const node = document.createElement('canvas'), g = node.getContext('2d'), under = at.map(() => 0);
    node.width = Math.round(W * dpr);
    node.height = Math.round(H * dpr);
    g.scale(dpr, dpr);
    for (const { color, edge, fill, of } of layers) {
      const area = new Path2D(), up = new Path2D(), over = at.map((i, j) => under[j] + of(i));
      at.forEach((_, j) => { area.lineTo(xs[j], y(over[j])); area.lineTo(xs[j + 1], y(over[j])); if (over[j] > under[j]) { if (j) up.lineTo(xs[j], y(over[j])); else up.moveTo(xs[j], y(over[j])); up.lineTo(xs[j + 1], y(over[j])); } else up.moveTo(xs[j + 1], y(over[j])); });
      for (let j = at.length - 1; j >= 0; j--) { area.lineTo(xs[j + 1], y(under[j])); area.lineTo(xs[j], y(under[j])); }
      g.fillStyle = alpha(color, fill);
      g.fill(area);
      g.strokeStyle = edge;
      g.lineWidth = 1.5;
      g.stroke(up);
      over.forEach((v, j) => { under[j] = v; });
    }
    return node;
  };
  return { past: make(parts.map((q, k) => ({ color: tone(q.color), edge: tone(q.color), fill: 0.42, of: (i) => rows[i][k] }))), next: make([{ color: tone('--strip'), edge: tone('--ink-4'), fill: 0.3, of: (i) => all[i] }]) };
}

function buildScrubber(host, first) {
  let p = first, kept = null, flag = null, flagged = [], hair = null, held = false;
  host.classList.add('scrub');
  const cv = canvas(host, draw);
  host.setAttribute('role', 'slider');
  host.tabIndex = 0;

  const size = () => { const u = unit(); return { u, top: Math.round(19 * u), base: Math.round(cv.height - 22 * u), start: Math.round(START * u), end: Math.round(cv.width - END * u) }; };
  const xOf = (t) => { const c = p.time, { start, end } = size(); return start + 1 + (t - c.from) / (c.to - c.from) * (end - start - 2); };
  const tOf = (x) => { const c = p.time, { start, end } = size(); return clamp(c.from + (x - start - 1) / (end - start - 2) * (c.to - c.from), c.from, c.to); };

  function course(W, H, dpr, { top, base, end }) {
    const c = p.time, key = [W, H, dpr, c.from, c.to, themeVersion()].join();
    if (kept && kept.key === key && kept.load === p.load) return kept;
    const { times, all } = p.load, most = Math.max(1, ...all.slice(Math.max(0, lastAt(times, c.from)))), y = (v) => base - v / (most * 1.06) * (base - top - 2);
    // The scale is one round figure, the largest that begins the count of the highest moment: 100 of 136, 50 of 57.
    const p10 = 10 ** Math.floor(Math.log10(most)), round = Math.floor(most / p10) * p10;
    return kept = Object.assign({ key, load: p.load, round, line: Math.round(y(round)) }, courseOf(p, W, H, dpr, { from: c.from, x: xOf, y, right: end - 1 }));
  }

  const font = (px, weight) => `${weight} ${px * unit()}px ${tone('--font')}`;
  function draw(ctx, W, H, dpr) {
    const c = p.time, s = size(), { u, top, base, start, end } = s, ink = tone('--ink');
    if (!(c.to > c.from)) return;
    const X = xOf(c.t), { past, next, round, line } = course(W, H, dpr, s), copy = (pic, a, b) => { if (b > a) ctx.drawImage(pic, a * dpr, 0, (b - a) * dpr, pic.height, a, 0, b - a, H); };
    basin(ctx, start, top, end - start, base - top);
    copy(next, X, end);
    copy(past, start, X);
    ctx.fillStyle = tone('--line-2');
    ctx.fillRect(start, line, end - start, 1);
    ctx.fillStyle = tone('--ink-3');
    ctx.font = font(11, 400);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(num(round) + ' 张', end + 6 * u, line + 1);
    const post = (x, color, from, wide) => { ctx.fillStyle = color; ctx.fillRect(Math.round(x * dpr) / dpr - wide / 2, from, wide, base - from); };
    const tags = [tag(ctx, X, c.t, s)];
    if (p.mark !== null && Math.abs(xOf(p.mark) - X) >= 1) {
      const M = xOf(p.mark), g = tag(ctx, M, p.mark, s), [hand] = tags, side = M < X ? hand.x - g.w - 4 * u : hand.x + hand.w + 4 * u;
      ctx.fillStyle = alpha(ink, 0.13);
      ctx.fillRect(Math.min(X, M), top, Math.abs(X - M), base - top);
      post(M, tone('--ink-2'), top - 2 * u, 1.5);
      // The tag of the mark makes way for that of the hand.
      g.x = M < X ? Math.min(g.x, side) : Math.max(g.x, side);
      if (g.x >= start && g.x + g.w <= end) tags.push(g);
    }
    flagged = flagsOf(p.waves, { x: xOf, from: start, to: end, most: numbersIn((c.to - c.from) / 3600), letters: true });
    inkFlags(ctx, flagged, { top, foot: () => base, on: flag });
    if (hair !== null) post(xOf(hair), alpha(ink, 0.5), top, 1);
    post(X, ink, top - 3 * u, 2.5 * u);
    axis(ctx, tags, s);
  }
  function tag(ctx, x, t, { start, end }) {
    const text = clock(t), u = unit(), present = end - 33 * u;
    ctx.font = font(12, 640);
    const w = ctx.measureText(text).width + 11 * u;
    // It leaves 现在 its place as long as it still lies below its hand.
    return { text, w, x: x + w / 2 > present && x < present - 3 * u ? present - w : clamp(x - w / 2, start, end - w) };
  }
  /* The axis, with the time of the hand and of the mark in the places of its ticks. */
  function axis(ctx, tags, { u, base, start, end }) {
    const c = p.time, ink = tone('--ink'), free = (a, b) => tags.every((g) => b < g.x - 6 * u || a > g.x + g.w + 6 * u), Y = base + 16 * u;
    ctx.textBaseline = 'alphabetic';
    ctx.textAlign = 'center';
    for (const k of timeTicks(c.from, c.to, end - start, 66 * u)) {
      const x = xOf(k.t);
      if (x < start + 16 * u || x > end - 48 * u || !free(x - 16 * u, x + 16 * u)) continue;
      ctx.font = font(11, k.day ? 640 : 400);
      ctx.fillStyle = tone(k.day ? '--ink' : '--ink-3');
      ctx.fillText(k.text, x, Y);
    }
    ctx.font = font(12, 640);
    if (free(end - 26 * u, end)) { ctx.textAlign = 'right'; ctx.fillStyle = tone('--ink-2'); ctx.fillText('现在', end, Y); }
    ctx.textAlign = 'center';
    for (const [i, g] of tags.entries()) {
      ctx.fillStyle = i ? tone('--surface') : ink;
      ctx.beginPath();
      ctx.roundRect(g.x, base + 3 * u, g.w, 17 * u, 2 * u);
      ctx.fill();
      if (i) { ctx.strokeStyle = tone('--ink-2'); ctx.lineWidth = 1.25; ctx.stroke(); }
      ctx.fillStyle = i ? ink : tone('--surface');
      ctx.fillText(g.text, g.x + g.w / 2, Y);
    }
  }

  /* ----------------------------------------------------------------- pointing */

  function hover(X, Y, e) {
    const at = Y < size().top + 2 ? flagAt(flagged, X) : null;
    flag = at ? at.w : null;
    hair = at ? null : tOf(X);
    showTip(host, e.clientX, e.clientY, flag ? p.waveTip(flag) : p.tip(hair));
    cv.repaint();
  }
  const clear = () => { flag = hair = null; hideTip(host); cv.repaint(); };
  pointer(host, { move(X, Y, e) { if (held) p.time.drag(tOf(X)); else hover(X, Y, e); }, leave() { if (!held) clear(); } });
  host.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    // The press gives it the focus by itself, without the ring that is for the keyboard.
    const w = flag;
    clear();
    if (w) { p.onWave(w); return; }
    held = true;
    host.setPointerCapture(e.pointerId);
    p.time.jump(tOf(e.clientX - host.getBoundingClientRect().left));
  });
  for (const end of ['pointerup', 'pointercancel']) host.addEventListener(end, () => { held = false; });
  host.addEventListener('blur', clear);
  host.addEventListener('keydown', (e) => {
    const c = p.time, to = { Home: c.from, End: c.to, PageUp: c.aim() - 3600, PageDown: c.aim() + 3600 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    c.jump(to);
  });

  function tell() {
    const c = p.time;
    for (const [k, v] of [['label', p.label], ['valuemin', Math.round(c.from)], ['valuemax', Math.round(c.to)], ['valuenow', Math.round(c.t)], ['valuetext', p.text(c.t)]]) host.setAttribute('aria-' + k, v);
  }
  const off = p.time.on((c) => { cv.repaint(); if (c.still()) tell(); });
  tell();
  return {
    update(next) { const same = ['load', 'waves', 'mark'].every((k) => next[k] === p[k]); p = next; tell(); if (!same) cv.repaint(); },
    destroy() { off(); cv.destroy(); hideTip(host); },
  };
}

export const Scrubber = island({ create: buildScrubber });
