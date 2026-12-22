/* Card hours as cells. A day is a pile of them (Piles), the cards a project has in use on average are a strip of the same cells with the
 * figure behind it (Held), the last months lie in blocks (Months), and one day is a course over its hours (DayHours). All of them fill the
 * box they stand in.
 *
 * h(Piles, {
 *   label, days: [{key, total, used, parts: [{id, color, held, used}], missing, today}],
 *      card hours; used is null when nobody measured what the cards did
 *   hours: what a cell stands for (cellHours), by: 'work' or 'project', only: id, current: key,
 *   usual: {value, text: [line, line]}, what an average day comes to: a line over the last day, when that is not over yet, named at the axis,
 *   name: (day, i) => [line, line] or null, the names below the days, since: {key, text}, the day the records begin with,
 *   tip: day => tooltip, onPick(day)
 * })
 * by 'work': what the cards worked is lit from the floor up, what they were held for beyond that lies in quiet silver on top of it. Where
 * nobody measured it the pile has the stronger silver that says no more than that they were held.
 * by 'project': the same piles in silver, a layer for each project under a line of its colour. With `only` the cells of one project stand
 * on the floor and the others are a shadow above them, so the outline of the days stays.
 *
 * h(Held, {held, used, seen, most, text, widest, tip})   cards; seen: those of which it is known how much they worked, most: those of the
 *                                                        longest strip; text: the figure behind it, widest: the one of the longest strip
 *
 * h(Months, {label, months: [{key, name, sum, days: [{key, value, missing, lit}]}], max, current: key, picked: key, tip, onPick(day), onMonth(key)})
 * A block for every month, a week in a row. A day is a basin, filled as high as its card hours; `lit` are the days the page looks at.
 * Of the days without records and of those to come there is only the place.
 *
 * h(DayHours, {label, hours: [{t, parts: [{id, color, value}], usual}], only, waves, tip, waveTip, onWave})
 * The cards in use hour by hour, by project; the dashed line is what an average day has at that hour. With `only` the others are a
 * shadow of themselves. `waves` ([{t, n}]) stand above it as flags.
 */

import { el, island, svgEl } from '../core/dom.js';
import { clamp, clock, isNum, num, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { isDark } from '../core/theme.js';
import { animate, barPath, canvas, hideTip, linear, mix, onWidth, pointer, ramp, showTip, tone, valueTicks } from './core.js';
import { flagAt, flagsOf, HEAD as FLAGS, svgFlags } from './flags.js';
import { basin, corner, tile } from './tile.js';

/**
 * The mouse or the arrow keys light one mark of a chart and tell about it, a click or Enter picks it. The chart says which
 * mark lies at a point (find), where one is (place), which are the first and the last that are drawn (ends) and how far each key
 * goes (steps).
 */
function listen(host, node, o) {
  let at = -1, keys = false;
  const light = (i) => { if (i !== at) { at = i; o.light(i); } };
  const leave = () => { light(-1); hideTip(host); };
  const go = (i, x, y) => { if (i < 0) leave(); else { light(i); showTip(host, x, y, o.tip(i)); } };
  const pick = (i) => { if (i >= 0 && o.pick) o.pick(i); };
  pointer(node, { move: (x, y, e) => { keys = false; go(o.find(x, y), e.clientX, e.clientY); }, leave, hits: (x, y) => !!o.pick && o.find(x, y) >= 0, click: (x, y) => pick(o.find(x, y)) });
  node.addEventListener('keydown', (e) => {
    // Escape takes back the mark the keys went to; below the mouse there always is one, and there it is meant for the page.
    if (e.key === 'Escape' && at >= 0 && keys) { e.stopPropagation(); leave(); } else if ((e.key === 'Enter' || e.key === ' ') && at >= 0) { e.preventDefault(); pick(at); } else if (e.key in o.steps) {
      e.preventDefault();
      keys = true;
      const [from, to] = o.ends(), i = at < 0 ? to : clamp(at + o.steps[e.key], from, to), [x, y] = o.place(i), box = node.getBoundingClientRect();
      go(i, box.left + x, box.top + y);
    }
  });
  node.addEventListener('blur', leave);
  return { get at() { return at; }, leave };
}

/** A canvas that can write: write(text, x, y, tone) with the middle of the text at y, wide(text). */
function lettered(host, draw) {
  const cv = canvas(host, draw);
  cv.write = (text, x, y, color, { align = 'left', size = 11, weight = 500 } = {}) => {
    cv.ctx.font = `${weight} ${size * unit()}px ${tone('--font')}`;
    cv.ctx.textAlign = align;
    cv.ctx.textBaseline = 'middle';
    cv.ctx.fillStyle = tone(color);
    cv.ctx.fillText(text, x, y);
  };
  cv.wide = (text, size = 11, weight = 500) => { cv.ctx.font = `${weight} ${size * unit()}px ${tone('--font')}`; return cv.ctx.measureText(text).width; };
  return cv;
}

/** One that can be reached and read like the charts made of elements. */
function surface(host, draw) {
  const cv = lettered(host, draw);
  host.classList.add('is-fill');
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  cv.node.setAttribute('tabindex', '0');
  return cv;
}

const line = (ctx, color, points, width = 1, dash = []) => {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.beginPath();
  points.forEach(([x, y], i) => ctx[i ? 'lineTo' : 'moveTo'](x, y));
  ctx.stroke();
  ctx.setLineDash([]);
};
const box = (ctx, x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); };
/** Lengths in whole pixels of the screen: the nearest, and the largest that has room. */
const pixels = (dpr) => ({ near: (v) => Math.round(v * dpr) / dpr, under: (v) => Math.max(1, Math.floor(v * dpr)) / dpr });

/** The round values of an axis up to `most`: with fewer than two of them above the floor it has no scale to read from. */
function levels(most) {
  let values;
  for (const n of [3, 4, 6]) {
    values = valueTicks(most, n).values.filter((v) => v <= most);
    if (values.length > 2) break;
  }
  return values;
}

/* ------------------------------------------------------------- the cells */

const LARGEST = 28;                             // a cell of a pile or a strip is no larger, however few there are
const LONGEST = 110;                            // one of a strip of a few cards
const BEHIND = 8, APART = 34;                   // from the last cell of a strip to its figure, and from there to the next column at least

/**
 * How many cells side by side when `count` of them have to go into a pile: [across, width, height]. The best ones are large and
 * about square and make a pile as high as the room; where that is not to be had at once, the cells get higher than they are wide.
 */
function fit(room, high, count, cap = Infinity) {
  let best = [1, 0, 0], most = 0;
  for (let k = 1; k <= Math.min(40, count); k++) {
    const rows = Math.ceil(count / k), wide = Math.min(cap, room / k), tall = Math.min(cap, high / rows), w = Math.min(wide, tall * 1.25), h = Math.min(tall, wide * (k === 1 ? 3 : 1.6));
    const worth = Math.sqrt(w * h) * Math.min(w, h) * (h * rows / high) ** 2;
    if (worth > most) { most = worth; best = [k, w, h]; }
  }
  return best;
}

/**
 * What a cell of the piles stands for, in card hours: a card for a day. A few cards are told in parts of a day, so that a day still
 * is a pile, and where the cells would be no more than a texture one of them stands for several cards.
 */
export function cellHours(days, most) {
  const room = 1120 / days * 0.8, side = (hours) => { const [, w, h] = fit(room, 300, Math.ceil(most / hours)); return Math.min(w, h); };
  return [1, 3, 6, 12].find((hours) => side(hours) >= Math.min(11, room * 0.9)) || [24, 48, 120, 240, 480].find((hours) => side(hours) >= 5.5) || 1200;
}

/* A cell that worked has the colour of a card that computes, a little under the full load: there are hundreds of them side by side. */
const LIT = 0.85;
/** The same for a key beside the piles. */
export const litColor = () => ramp('--u', 4)(LIT);
/** One that was held and did nothing: silver, as quiet as it can be at three to one against the basin and the plate. */
export const idleColor = () => ramp('--m', 4)(isDark() ? 0.42 : 0.59);
/** One that was held, when that is all there is to say or to know: a stronger silver, so that it is not taken for the one above. */
export const heldColor = () => ramp('--m', 4)(isDark() ? 0.54 : 0.68);

/** The looks of a cell, with the tones of the theme as it is now. */
function painter(ctx) {
  const flat = (color) => (x, y, w, h) => { ctx.fillStyle = color; box(ctx, x, y, w, h, corner(Math.min(w, h))); ctx.fill(); }, solid = (color) => (x, y, w, h) => tile(ctx, x, y, w, h, color);
  return {
    lit: solid(litColor()), idle: solid(idleColor()), held: solid(heldColor()),
    ghost: flat(mix(tone('--well'), tone('--none'), 0.5)),
    edge: (color, h) => { const bright = tone(color), high = clamp(Math.round(h * 0.2), 1, 3); return (x, y, w) => { ctx.fillStyle = bright; ctx.fillRect(x, y, w, high); }; },
  };
}

/* ------------------------------------------------------------- the piles of days */

const FOOT = 38, HEAD = 22, FLOOR = 4;          // the names below the basin, the room for a figure above a pile, the cells above the edge of the basin
const UNIT = '卡时';

function buildPiles(host, first) {
  let p = first, geo = null, grow = 1, blend = 1, was = null, stop = null, W = 0;
  const cv = surface(host, draw), ctx = cv.ctx;
  const mark = listen(host, cv.node, { light: () => cv.repaint(), tip: (i) => p.tip(p.days[i]), ends: () => [0, p.days.length - 1], steps: { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity },
    find: (x) => geo && x >= 0 && x < geo.band * p.days.length ? Math.floor(x / geo.band) : -1, place: (i) => [geo.band * (i + 0.5), 20 * unit()], pick: (i) => { if (!p.days[i].missing) p.onPick(p.days[i]); } });

  /* As many cells side by side as give the largest squares, with all their edges on pixels of the screen. */
  function plan(W, H, dpr) {
    const u = unit(), { near, under } = pixels(dpr), n = p.days.length, most = Math.max(p.hours, p.usual ? p.usual.value : 0, ...p.days.map((d) => d.total || 0));
    const ticks = levels(most), texts = [UNIT, num(ticks[ticks.length - 1]), ...(p.usual ? p.usual.text : [])], end = Math.floor(W - Math.max(...texts.map((t) => cv.wide(t))) - 11 * u), floor = Math.floor(H - FOOT * u), base = near(floor - FLOOR * u), high = base - HEAD * u;
    const band = end / n, [across, wide, tall] = fit(band * 0.82, high, Math.round(most / p.hours), LARGEST * u), w = under(wide), ht = under(tall), gap = near(Math.min(w, ht) >= 8 ? 2 : 1);
    return { u, n, ticks, end, floor, base, band, across, w, ht, gap, y: (hours) => base - hours / p.hours / across * ht, left: (i) => near(band * i + (band - across * w + gap) / 2) };
  }

  const each = (x, from, to, paint) => { for (let k = from; k < to; k++) paint(x + (k % geo.across) * geo.w, geo.base - (Math.floor(k / geo.across) + 1) * geo.ht + geo.gap, geo.w - geo.gap, geo.ht - geo.gap); };
  /* The upper edge of a pile of so many hours. */
  const topOf = (hours) => geo.base - Math.ceil(Math.round(hours / p.hours) / geo.across) * geo.ht;

  /* What a pile is about: the whole day, or the part of the project that is looked at. */
  const about = (d) => p.only ? d.parts.find((q) => q.id === p.only) || { held: 0, used: null } : { held: d.total, used: d.used };

  /* The stretches of a pile from the floor up. Every border is rounded from the sum below it, so that the cells add up to the day. */
  function pile(d, x, by, looks) {
    const { held: total, used } = about(d), own = p.only ? d.parts.filter((q) => q.id === p.only) : d.parts, count = (hours) => Math.round(hours * grow / p.hours);
    if (by === 'project') {
      let hours = 0;
      for (const q of own) {
        const from = count(hours), to = count(hours += q.held);
        each(x, from, to, looks.held);
        each(x, Math.max(from, to - geo.across), to, looks.edge(q.color, geo.ht));
      }
    } else {
      const all = count(total), lit = used === null ? 0 : Math.min(all, count(used));
      each(x, 0, lit, looks.lit);
      each(x, lit, all, used === null ? looks.held : looks.idle);
    }
    each(x, count(total), count(d.total), looks.ghost);
  }

  function draw(_, width, H, dpr) {
    cv.node.setAttribute('aria-label', p.label || '');
    W = width;
    geo = plan(W, H, dpr);
    const { u, base, band, end, floor } = geo, days = p.days, looks = painter(ctx), current = days.findIndex((d) => d.key === p.current);
    basin(ctx, 0, 0, end, floor);
    if (mark.at >= 0) { ctx.fillStyle = tone('--hover'); ctx.fillRect(Math.round(band * mark.at), 0, Math.round(band), floor); }
    const usual = p.usual ? Math.max(geo.y(p.usual.value), 28 * u) : -Infinity;
    cv.write(UNIT, W, 7 * u, '--ink-3', { align: 'right' });
    for (const v of geo.ticks) {
      const y = Math.round(geo.y(v)) + 0.5;
      if (v) line(ctx, tone('--line'), [[0, y], [end, y]]);
      if (Math.abs(y - usual) > 24 * u) cv.write(num(v), W, v ? y : base - 3 * u, '--ink-3', { align: 'right' });
    }
    days.forEach((d, i) => {
      if (d.missing) return;
      if (blend < 1) { pile(d, geo.left(i), was, looks); ctx.globalAlpha = blend; }
      pile(d, geo.left(i), p.by, looks);
      ctx.globalAlpha = 1;
    });
    if (p.usual) average(usual);
    if (current >= 0) { ctx.strokeStyle = tone('--pick'); ctx.lineWidth = 1.5; box(ctx, Math.round(band * current) + 0.75, 0.75, Math.round(band) - 1.5, floor - 1.5, 2 * u); ctx.stroke(); }
    names(current);
    unknown();
    const held = days.map((d) => d.missing ? 0 : about(d).held), top = held.indexOf(Math.max(...held));
    if (grow === 1 && held[top] > 0) figure(top, held[top]);
  }

  /* The hours of the highest pile, or of the highest part that is looked at. */
  function figure(i, hours) {
    const { u, band, end } = geo, text = num(hours, hours < 10 ? 1 : 0), half = cv.wide(text, 11.5, 650) / 2, x = clamp(band * (i + 0.5), half + 4 * u, end - half - 4 * u), y = topOf(hours) - 9 * u;
    if (p.only) { ctx.fillStyle = tone('--well'); ctx.fillRect(x - half - 3 * u, y - 8 * u, 2 * half + 6 * u, 15 * u); }
    cv.write(text, x, y, '--ink', { align: 'center', size: 11.5, weight: 650 });
  }

  /* What an average day comes to, over the one that is not over yet. Its name stands at the axis: there it has room however high today is. */
  function average(at) {
    const { u, band, end } = geo, y = Math.round(geo.y(p.usual.value)) + 0.5;
    line(ctx, tone('--ink-2'), [[end - band + 2 * u, y], [end, y]], 1, [4, 3]);
    p.usual.text.forEach((t, i) => cv.write(t, W, at + (i ? 7 : -7) * u, i ? '--ink' : '--ink-2', { align: 'right' }));
  }

  /* Two lines below the days. Today comes first, then the picked day if there is room for it. Of the others, where they do not
   * all fit, every second or third is named, so that the first of a month is one of them: it says the month. */
  function names(current) {
    const { u, band, end, floor } = geo, named = p.days.map((d, i) => [i, p.name(d, i)]).filter((x) => x[1]), wide = (lines) => Math.max(...lines.map((t) => cv.wide(t || ''))), taken = [];
    const put = ([i, lines]) => {
      const half = wide(lines) / 2, x = clamp(band * (i + 0.5), half, end - half), strong = p.days[i].today || i === current, apart = (strong ? 8 : 2) * u;
      if (taken.some(([a, b]) => x - half < b && x + half > a)) return;
      taken.push([x - half - apart, x + half + apart]);
      lines.forEach((t, k) => { if (t) cv.write(t, x, floor + (14 + 15 * k) * u, ['--ink-2', '--ink-3', '--ink', '--ink-2'][k + (strong ? 2 : 0)], { align: 'center', weight: strong ? 650 : 500 }); });
    };
    const others = named.filter(([i]) => !p.days[i].today), begin = others.findIndex(([i]) => p.days[i].key.endsWith('-01')), from = begin < 0 ? others.length - 1 : begin, room = others.length > 1 ? (others[1][0] - others[0][0]) * band : end, step = Math.max(1, Math.ceil((Math.max(0, ...others.map((x) => wide(x[1]))) + 7 * u) / room));
    named.filter(([i]) => p.days[i].today).forEach(put);
    named.filter(([i]) => i === current).forEach(put);
    others.filter((_, k) => (k - from) % step === 0).forEach(put);
  }

  /* A day without records looks like one without cards, so it is said: since when there are any, and where some are missing. */
  function unknown() {
    const { u, band, floor } = geo, begin = p.since ? p.days.findIndex((d) => d.key === p.since.key) : 0, x = Math.round(band * begin) + 0.5, none = '没有记录';
    if (begin > 0) {
      line(ctx, tone('--line-2'), [[x, 0], [x, floor]], 1, [3, 3]);
      if (cv.wide(p.since.text) + 16 * u < x) cv.write(p.since.text, x - 8 * u, floor - 14 * u, '--ink-3', { align: 'right' });
    }
    for (let i = Math.max(0, begin), to; i < p.days.length; i = to + 1) {
      for (to = i; p.days[to] && p.days[to].missing;) to++;
      if (cv.wide(none) + 8 * u < band * (to - i)) cv.write(none, band * (i + to) / 2, floor - 14 * u, '--ink-3', { align: 'center' });
    }
  }

  function run(ms, step) {
    if (stop) stop();
    stop = animate(ms, (k) => { step(k); cv.repaint(); }, () => { stop = null; });
  }
  run(480, (k) => { grow = k; });
  return {
    update(next) {
      const old = p;
      p = next;
      if (['days', 'by', 'only', 'current', 'hours', 'since', 'usual'].every((k) => next[k] === old[k])) return;
      if (mark.at >= p.days.length) mark.leave();
      if (old.days.length !== p.days.length) { blend = 1; run(480, (k) => { grow = k; }); } else if (old.by !== p.by) { was = old.by; grow = 1; run(200, (k) => { blend = k; }); }
      cv.repaint();
    },
    destroy() { if (stop) stop(); cv.destroy(); hideTip(host); },
  };
}

export const Piles = island({ create: buildPiles });

/* ------------------------------------------------------------- the cards of a project */

function buildHeld(host, first) {
  let p = first;
  const cv = lettered(host, draw), ctx = cv.ctx, figure = el('b', { class: 'tab' }, p.text);
  host.classList.add('u-canvas');
  host.appendChild(figure);
  pointer(cv.node, { move: (x, y, e) => showTip(host, e.clientX, e.clientY, p.tip()), leave: () => hideTip(host) });

  /* The cells of all strips stand in as many lanes as make those of the longest one largest. In a single lane they are exact: the last
   * one is as wide as there is something of it, the one where the work ends lit in part; and a few of them are long ones, to be told
   * apart as bars are. What nobody measured lies at the end. */
  function draw(_, W, H, dpr) {
    const u = unit(), { near, under } = pixels(dpr), pad = near(3 * u), room = W - 2 * pad - (BEHIND + APART) * u - cv.wide(p.widest, 13), high = Math.min(62 * u, Math.max(H * 0.76, Math.min(H, 24 * u))) - 2 * pad;
    const count = Math.max(1, Math.ceil(p.most)), size = (k) => Math.min(LARGEST * u, high / k, room / Math.ceil(count / k));
    let lanes = 1;
    while (size(lanes + 1) > size(lanes)) lanes++;
    const exact = lanes === 1, side = under(size(lanes)), step = exact ? under(clamp(room / p.most, side, LONGEST * u)) : side, gap = near(side >= 8 ? 2 : 1), ht = side - gap, looks = painter(ctx), n = Math.max(1, exact ? Math.ceil(p.held - 0.05) : Math.round(p.held));
    const whole = (cards) => exact ? cards : Math.round(n * cards / p.held), lit = whole(p.used), seen = whole(p.seen), of = (i) => exact ? Math.max(3, Math.min(1, p.held - i) * step - gap) : ht;
    const full = Math.floor(n / lanes), left = n % lanes, top = near((H - Math.min(n, lanes) * side + gap) / 2), end = left ? full * step + ht : (full - 1) * step + of(full - 1);
    if (full) basin(ctx, 0, top - pad, (full - 1) * step + of(full - 1) + 2 * pad, lanes * side - gap + 2 * pad);
    if (left) basin(ctx, full * step, top - pad, ht + 2 * pad, left * side - gap + 2 * pad);
    for (let i = 0; i < n; i++) cell(looks, pad + Math.floor(i / lanes) * step, top + (i % lanes) * side, of(i), ht, i < seen - 0.01 ? clamp((lit - i) * step, 0, of(i)) : null);
    figure.style.left = pad + end + BEHIND * u + 'px';
  }

  /* A cell of which `lit` pixels worked; null: nobody knows. */
  function cell(looks, x, y, w, h, lit) {
    if (lit === null) looks.held(x, y, w, h);
    else if (lit > w - 1) looks.lit(x, y, w, h);
    else {
      looks.idle(x, y, w, h);
      if (lit < 1) return;
      ctx.save();
      ctx.beginPath();
      ctx.rect(x, y, lit, h);
      ctx.clip();
      looks.lit(x, y, w, h);
      ctx.restore();
    }
  }
  return {
    update(next) {
      const same = ['held', 'used', 'seen', 'most', 'widest'].every((k) => next[k] === p[k]);
      p = next;
      figure.textContent = p.text;
      if (!same) cv.repaint();
    },
    destroy() { cv.destroy(); hideTip(host); },
  };
}

export const Held = island({ tag: 'span', create: buildHeld });

/* ------------------------------------------------------------- the months */

function buildMonths(host, first) {
  let p = first, days = [], geo = null;
  const cv = surface(host, draw), ctx = cv.ctx, heads = [];
  host.classList.add('u-canvas');
  const mark = listen(host, cv.node, { light: () => cv.repaint(), tip: (i) => p.tip(days[i]), ends: () => [0, days.length - 1], steps: { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }, find,
    place: (i) => { const [x, y] = geo.at(i); return [x + geo.side, y + geo.side]; }, pick: (i) => { if (!days[i].missing) p.onPick(days[i]); } });

  function take() {
    days = p.months.flatMap((m) => m.days);
    while (heads.length < p.months.length) {
      const i = heads.length, node = el('button', { type: 'button', class: 'u-month', onclick: () => p.onMonth(p.months[i].key) }, el('b'), el('span', { class: 'tab' }));
      heads.push(node);
      host.appendChild(node);
    }
    while (heads.length > p.months.length) heads.pop().remove();
    p.months.forEach((m, i) => {
      const [name, value] = heads[i].children;
      name.textContent = m.name;
      value.textContent = m.sum;
      heads[i].setAttribute('aria-pressed', String(m.key === p.picked));
      heads[i].title = m.key === p.picked ? '看全部日子' : `只看 ${m.name}`;
    });
  }

  /* As many blocks side by side as give the largest days. */
  function plan(W, H, dpr) {
    const u = unit(), { under, near } = pixels(dpr), n = p.months.length, head = 23 * u, apart = 18 * u, below = 12 * u;
    const size = (k) => { const rows = Math.ceil(n / k); return Math.min(26 * u, (W - (k - 1) * apart) / k / 7, ((H - (rows - 1) * below) / rows - head) / 6); };
    let across = 1;
    for (let k = 2; k <= n; k++) if (size(k) > size(across)) across = k;
    const step = under(size(across)), wide = (W + apart) / across, tall = Math.min((H + below) / Math.ceil(n / across), head + 6 * step + 3 * below), starts = [];
    p.months.reduce((at, m) => { starts.push(at); return at + m.days.length; }, 0);
    const block = (m) => [near(m % across * wide), near(Math.floor(m / across) * tall)], of = p.months.map((m) => m.key.split('-').map(Number)), shift = of.map(([y, k]) => (new Date(y, k - 1, 1).getDay() + 6) % 7);
    const within = (m, i) => { const [x, y] = block(m), k = i + shift[m]; return [x + k % 7 * step, y + head + Math.floor(k / 7) * step]; };
    const at = (i) => { let m = n - 1; while (starts[m] > i) m--; return within(m, i - starts[m]); };
    return { u, step, side: step - 2, head, block, within, at, starts, shift, long: of.map(([y, k]) => new Date(y, k, 0).getDate()) };
  }

  function find(x, y) {
    if (!geo) return -1;
    for (let m = 0; m < p.months.length; m++) {
      const [left, top] = geo.block(m), c = Math.floor((x - left) / geo.step), r = Math.floor((y - top - geo.head) / geo.step), k = r * 7 + c - geo.shift[m];
      if (c >= 0 && c < 7 && r >= 0 && r < 6 && k >= 0 && k < p.months[m].days.length) return geo.starts[m] + k;
    }
    return -1;
  }

  function draw(_, W, H, dpr) {
    cv.node.setAttribute('aria-label', p.label || '');
    geo = plan(W, H, dpr);
    const { side } = geo, { near } = pixels(dpr), radius = corner(side);
    heads.forEach((node, m) => { const [x, y] = geo.block(m); node.style.left = x - 3 * geo.u + 'px'; node.style.top = y + 'px'; node.style.width = geo.step * 7 - 2 + 6 * geo.u + 'px'; });
    const place = (x, y, h, color) => { ctx.fillStyle = color; box(ctx, x, y + side - h, side, h, Math.min(radius, h / 2)); ctx.fill(); };
    days.forEach((d, i) => {
      const [x, y] = geo.at(i);
      place(x, y, side, tone(d.missing ? '--hover' : '--well'));
      if (d.value > 0) place(x, y, Math.max(1, near(side * Math.min(1, d.value / p.max))), tone(d.lit ? '--m3' : '--m1'));
    });
    p.months.forEach((m, k) => { for (let i = m.days.length; i < geo.long[k]; i++) place(...geo.within(k, i), side, tone('--hover')); });
    const around = (i, color, width) => { if (i < 0) return; const [x, y] = geo.at(i); ctx.strokeStyle = tone(color); ctx.lineWidth = width; box(ctx, x - 1, y - 1, side + 2, side + 2, radius + 1); ctx.stroke(); };
    around(mark.at, '--ink-2', 1.5);
    around(days.findIndex((d) => d.key === p.current), '--pick', 2);
  }

  take();
  return {
    update(next) { const same = ['months', 'max', 'current', 'picked'].every((k) => next[k] === p[k]); p = next; if (same) return; take(); if (mark.at >= days.length) mark.leave(); cv.repaint(); },
    destroy() { cv.destroy(); hideTip(host); },
  };
}

export const Months = island({ create: buildMonths });

/* ------------------------------------------------------------- the hours of a day */

function buildHours(host, first) {
  let p = first, width = 0, height = 0, geo = null;
  const svg = svgEl('svg', { class: 'plot', role: 'img', tabindex: '0' });
  host.classList.add('is-fill');
  host.appendChild(svg);
  const count = () => p.hours.length, light = (i) => { const on = i >= 0 && i < count(); geo.lit.setAttribute('x', on ? i * geo.band : 0); geo.lit.setAttribute('visibility', on ? 'visible' : 'hidden'); };
  // The flags come after the hours: the keys go on to them.
  const mark = listen(host, svg, { light, tip: (i) => i < count() ? p.tip(p.hours[i]) : p.waveTip(geo.flags[i - count()].w), ends: () => [0, count() + geo.flags.length - 1], steps: { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity }, find,
    place: (i) => i < count() ? [geo.band * (i + 0.5), geo.top] : [geo.flags[i - count()].X, 0], pick: (i) => { if (i >= count()) p.onWave(geo.flags[i - count()].w); } });

  function find(x, y) {
    if (!geo) return -1;
    const f = y < geo.top + 6 * unit() ? flagAt(geo.flags, x) : null;
    return f ? count() + geo.flags.indexOf(f) : x >= 0 && x < geo.band * count() ? Math.floor(x / geo.band) : -1;
  }

  function draw() {
    const u = unit(), W = width, H = height, most = Math.max(1, ...p.hours.map((q) => Math.max(sum(q.parts, (x) => x.value), q.usual || 0))), waves = p.waves || [];
    for (const [k, v] of [['width', W], ['height', H], ['viewBox', `0 0 ${W} ${H}`], ['aria-label', p.label || '']]) svg.setAttribute(k, v);
    svg.textContent = '';
    const top = (waves.length ? FLAGS : 4) * u, ticks = levels(most), end = W - (10 + num(most).length * 6.8) * u, y = linear(0, most, H - 20 * u, top), base = y(0), band = end / count();
    const grid = svgEl('g', { class: 'grid' }), bars = svgEl('g'), lit = svgEl('rect', { class: 'band', y: top, width: band, height: base - top, visibility: 'hidden' });
    const text = (x, Y, anchor, words) => { const t = svgEl('text', { class: 'tick', x, y: Y, 'text-anchor': anchor }); t.textContent = words; grid.appendChild(t); };
    const across = (Y, cls) => svgEl('line', { class: cls, x1: 0, x2: end, y1: Math.round(Y) + 0.5, y2: Math.round(Y) + 0.5 });
    for (const v of ticks) { if (v) grid.appendChild(across(y(v))); text(W, y(v) + 4 * u, 'end', num(v)); }
    let usual = '';
    const low = p.hours.map(() => 0);
    p.hours.forEach((q, i) => {
      if (new Date(q.t * 1000).getHours() % 6 === 0) text(i * band, H - 4 * u, 'start', clock(q.t));
      if (isNum(q.usual)) usual += `${usual ? 'L' : 'M'}${i * band} ${y(q.usual)}H${(i + 1) * band}`;
    });
    // Calm fills with bright upper edges, as wherever cards are stacked by project.
    (p.hours[0] ? p.hours[0].parts : []).forEach((one, k) => {
      let fill = '', edge = '';
      p.hours.forEach((q, i) => {
        const v = q.parts[k].value, x = (i + 0.09) * band, w = band * 0.82, from = y(low[i]) - (low[i] ? 1 : 0), to = y(low[i] += v);
        if (v <= 0) return;
        fill += barPath(x, Math.min(to, from - 0.75), w, Math.max(0.75, from - to), 0, 'top');
        edge += `M${x} ${to}h${w}v${Math.min(1.8, Math.max(0.75, from - to))}h${-w}z`;
      });
      const calm = p.only && p.only !== one.id ? 0.28 : 1;
      if (fill) bars.append(svgEl('path', { class: 'area is-columns', style: { '--c': one.color }, opacity: calm, d: fill }), svgEl('path', { class: 'area is-edge', style: { '--c': one.color }, opacity: calm, d: edge }));
    });
    svg.append(grid, lit, bars, across(base, 'base'));
    if (usual) svg.appendChild(svgEl('path', { class: 'ref u-usual', d: usual }));
    const flags = flagsOf(waves, { x: (t) => (t - p.hours[0].t) / 3600 * band, from: 0, to: end, most: 4 });
    svg.append(...svgFlags(flags, { top, foot: () => base }));
    geo = { band, lit, flags, top };
    light(mark.at);
  }

  const size = onWidth(host, (w, h) => { width = w; height = h; draw(); });
  return {
    update(next) { const same = ['hours', 'only', 'waves'].every((k) => next[k] === p[k]); p = next; if (width && !same) draw(); },
    destroy() { size.destroy(); hideTip(host); },
  };
}

export const DayHours = island({ create: buildHours });
