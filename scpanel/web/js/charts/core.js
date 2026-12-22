/* What all charts share: scales, ticks, the theme's colours, canvases, the tooltip and the common time cursor. */

import { el, svgEl } from '../core/dom.js';
import { beijing, clamp, clock, isNum, midnight, monthDay, weekday } from '../core/format.js';
import { keyed } from '../core/keys.js';
import { unit } from '../core/size.js';

/* ---------------------------------------------------------------- scales */

export function linear(d0, d1, r0, r1) {
  const k = d1 === d0 ? 0 : (r1 - r0) / (d1 - d0);
  const f = (v) => r0 + (v - d0) * k;
  f.invert = (p) => k === 0 ? d0 : d0 + (p - r0) / k;
  f.domain = [d0, d1];
  f.range = [r0, r1];
  return f;
}

/** A round step for about n ticks over a span: 1, 2, 2.5 or 5 times a power of ten. */
export function niceStep(span, n, whole) {
  if (!(span > 0)) return 1;
  const raw = span / Math.max(1, n);
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  let s = (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
  if (whole) s = Math.max(1, s === 2.5 ? 3 : Math.round(s));
  return s;
}

/** Ticks from 0 to at least `max`: {max, step, values}. Counts of cards get whole steps. */
export function valueTicks(max, n = 4, whole = true) {
  const top = max > 0 ? max : 1;
  const step = niceStep(top, n, whole);
  const end = Math.ceil(top / step - 1e-9) * step;
  const values = [];
  for (let i = 0; i * step <= end + step * 1e-6; i++) values.push(+(i * step).toPrecision(12));
  return { max: end, step, values };
}

const TIME_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 259200, 604800];

/**
 * Ticks of a time axis at round local times: [{t, text, day}]. `day` marks a midnight, whose label is the date. `room` is
 * the width one label needs.
 */
export function timeTicks(t0, t1, width, room = 64) {
  const most = Math.max(2, Math.floor(width / room));
  const step = TIME_STEPS.find((s) => (t1 - t0) / s <= most) || TIME_STEPS[TIME_STEPS.length - 1];
  const out = [];
  const seen = new Set();
  const days = step >= 86400 ? step / 86400 : 1;
  let day = midnight(t0), n = 0;
  while (day <= t1) {
    // Each day is counted from its own midnight, so a change of the clocks does not shift the labels.
    const next = midnight(day + 90000);
    if (step >= 86400) {
      if (n % days === 0 && day >= t0) out.push({ t: day, text: monthDay(day), day: true });
    } else {
      for (let s = 0; day + s < next - 1; s += step) {
        // Steps of more than an hour go by the clock on the wall: a day has 23, 24 or 25 hours.
        const t = step > 3600 ? new Date(day * 1000).setHours(0, 0, s) / 1000 : day + s;
        if (t < t0 || t > t1 || t >= next || seen.has(t)) continue;
        seen.add(t);
        out.push(t === day ? { t, text: monthDay(t), day: true } : { t, text: clock(t), day: false });
      }
    }
    day = next;
    n++;
  }
  return out;
}

export const dayLabel = (t) => monthDay(t) + ' ' + weekday(t);

/** Index of the last value <= t in a sorted list, or -1. */
export function lastAt(list, t, get = (x) => x) {
  let lo = 0, hi = list.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (get(list[m]) <= t) lo = m + 1;
    else hi = m;
  }
  return lo - 1;
}
export function nearest(list, t, get = (x) => x) {
  const i = lastAt(list, t, get);
  if (i < 0) return list.length ? 0 : -1;
  if (i + 1 < list.length && get(list[i + 1]) - t < t - get(list[i])) return i + 1;
  return i;
}

/* ---------------------------------------------------------------- colours */

let sheet = new Map(), version = 0;
const painters = new Set(), waiting = new Set();

/** The value of a colour token as the page has it now: tone('--p0'), or tone('var(--p0)'). */
export function tone(name) {
  if (name && name[0] === 'v') name = name.slice(4, -1);
  let v = sheet.get(name);
  if (v === undefined) {
    v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    sheet.set(name, v);
  }
  return v;
}

/** Called when the theme changed: every canvas is drawn again with the new colours. */
export function themeChanged() {
  sheet = new Map();
  ramps.clear();
  version++;
  for (const p of painters) p();
}
export const themeVersion = () => version;
/* The same window on a screen with other pixels: nothing changes its size, and what was drawn would stay as coarse as it is. The browser says so by
 * its media query or not at all, so it is looked at after every drawing as well. */
let ratio = window.devicePixelRatio || 1;
function sharpen() {
  if ((window.devicePixelRatio || 1) === ratio) return;
  ratio = window.devicePixelRatio || 1;
  for (const p of painters) p();
  watchRatio();
}
function watchRatio() { window.matchMedia(`(resolution: ${ratio}dppx)`).addEventListener('change', sharpen, { once: true }); }
watchRatio();
window.addEventListener('resize', sharpen);
/** Paint every canvas that waits for the next frame. */
export function paintNow() { for (const p of [...waiting]) p(); }

const parsed = new Map();
/** "#rrggbb" (or #rgb, #rrggbbaa, rgb()) as [r, g, b, a]. */
export function rgb(color) {
  let c = parsed.get(color);
  if (c) return c;
  const s = color.trim();
  if (s[0] === '#') {
    const x = s.length <= 5 ? s.slice(1).split('').map((d) => d + d).join('') : s.slice(1);
    c = [0, 2, 4].map((i) => parseInt(x.slice(i, i + 2), 16));
    c.push(x.length > 6 ? parseInt(x.slice(6, 8), 16) / 255 : 1);
  } else {
    const n = (s.match(/[\d.]+/g) || [0, 0, 0]).map(Number);
    c = [n[0], n[1], n[2], n.length > 3 ? n[3] : 1];
  }
  parsed.set(color, c);
  return c;
}
export const alpha = (color, a) => { const [r, g, b] = rgb(color); return `rgba(${r},${g},${b},${a})`; };

const toLin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
const toSrgb = (v) => Math.round(255 * clamp(v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055, 0, 1));

function oklab([r, g, b]) {
  const R = toLin(r), G = toLin(g), B = toLin(b);
  const l = Math.cbrt(0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B);
  const m = Math.cbrt(0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B);
  const s = Math.cbrt(0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function fromOklab([L, a, b]) {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [toSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    toSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    toSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)];
}

/** The colour a share `k` of the way from one colour to another, mixed as the eye sees it. */
export function mix(from, to, k) {
  const a = oklab(rgb(from)), b = oklab(rgb(to));
  const c = fromOklab(a.map((v, i) => v + (b[i] - v) * k));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

const ramps = new Map();
/** A ramp through the colours of the tokens `<prefix>0` … `<prefix>n`: ramp('--heat-', 6)(0…1) → a colour string. */
export function ramp(prefix, last) {
  const key = prefix + last;
  let r = ramps.get(key);
  if (!r) {
    const stops = [];
    for (let i = 0; i <= last; i++) stops.push(tone(prefix + i));
    const table = [];
    for (let i = 0; i <= 100; i++) {
      const x = i / 100 * last, j = Math.min(last - 1, Math.floor(x));
      table.push(mix(stops[j], stops[j + 1], x - j));
    }
    r = (v) => table[Math.round(clamp(v, 0, 1) * 100)];
    ramps.set(key, r);
  }
  return r;
}

/* --------------------------------------------------------------- canvases */

/**
 * A canvas that fills `host` and keeps its size and sharpness. draw(ctx, width, height) is called after every change of
 * size, theme or data (repaint()), at most once per frame, and not while the page is hidden.
 */
export function canvas(host, draw) {
  const node = el('canvas', { class: 'cv', 'aria-hidden': 'true' });
  host.appendChild(node);
  const ctx = node.getContext('2d');
  let w = 0, h = 0, due = 0, dirty = true;
  function paint() {
    due = 0;
    waiting.delete(flush);
    if (!w || !h) return;
    if (document.hidden) { dirty = true; return; }
    dirty = false;
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    const W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (node.width !== W || node.height !== H) { node.width = W; node.height = H; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    draw(ctx, w, h, dpr);
  }
  function repaint() { if (!due) { due = requestAnimationFrame(paint); waiting.add(flush); } }
  function flush() { if (due) { cancelAnimationFrame(due); paint(); } }
  const ro = new ResizeObserver((list) => {
    const box = list[list.length - 1].contentRect;
    if (box.width === w && box.height === h) return;
    w = box.width; h = box.height;
    if (due) cancelAnimationFrame(due);
    paint();                                   // at once, so that a resized canvas is never seen empty
  });
  ro.observe(host);
  const shown = () => { if (!document.hidden && dirty) repaint(); };
  document.addEventListener('visibilitychange', shown);
  painters.add(repaint);
  return {
    node, ctx, repaint,
    get width() { return w; },
    get height() { return h; },
    destroy() {
      ro.disconnect();
      painters.delete(repaint);
      waiting.delete(flush);
      document.removeEventListener('visibilitychange', shown);
      if (due) cancelAnimationFrame(due);
    },
  };
}

/**
 * For charts made of elements: call `draw(width, height)` now and whenever the size or the theme changes. `height` is that of
 * the host; charts with a fixed height do not use it.
 */
export function onWidth(host, draw) {
  let w = 0, h = 0;
  const ro = new ResizeObserver((list) => {
    const box = list[list.length - 1].contentRect, W = Math.floor(box.width), H = Math.floor(box.height);
    if (W > 0 && (W !== w || (H !== h && host.classList.contains('is-fill')))) { w = W; h = H; draw(w, h); }
    else h = H;
  });
  ro.observe(host);
  const again = () => { if (w) draw(w, h); };
  painters.add(again);
  return {
    get width() { return w; },
    get height() { return h; },
    redraw: again,
    destroy() { ro.disconnect(); painters.delete(again); },
  };
}

/** A chart with the height 'fill' takes the room its panel leaves; else its height is in pixels of a normal window. */
export function heightOf(host, p, h, usual) {
  const fill = p.height === 'fill';
  host.classList.toggle('is-fill', fill);
  return fill ? Math.max(24, h) : Math.round((p.height || usual) * unit());
}

/** Whether movement is welcome: not when the system asks for less, not in a hidden window. */
const still = window.matchMedia('(prefers-reduced-motion: reduce)');
export const calm = () => still.matches || document.hidden;

/** Run step(k) with k from 0 to 1 over ms milliseconds, eased; returns a function that stops it. */
export function animate(ms, step, done) {
  if (calm() || ms <= 0) { step(1); if (done) done(); return () => {}; }
  let id = 0, t0 = 0;
  const tick = (t) => {
    if (!t0) t0 = t;
    const k = clamp((t - t0) / ms, 0, 1);
    step(1 - (1 - k) ** 3);
    if (k < 1) id = requestAnimationFrame(tick);
    else if (done) done();
  };
  id = requestAnimationFrame(tick);
  return () => cancelAnimationFrame(id);
}

/* ---------------------------------------------------------------- tooltip */

let tip = null, tipOwner = null;

/* What the keys bring up is read out as well: nobody hears a tooltip that only appears. */
let spoken = null;               // there before the first words, or a screen reader does not know of it
const words = (n) => n.nodeType === 3 ? n.nodeValue : [...n.childNodes].map(words).filter(Boolean).join(' ');

function tipNode() {
  if (!tip) {
    tip = el('div', { class: 'tip', role: 'tooltip', hidden: true });
    document.body.appendChild(tip);
    // It has said what there is to say when something is pressed, and would lie on top of what opens.
    // A key sends no pointerdown, only the click that comes of it.
    for (const type of ['pointerdown', 'click']) addEventListener(type, () => hideTip(), true);
  }
  return tip;
}

/**
 * Show the tooltip at a point of the window. content: {title, at, note, rows: [{color, shape, name, value, dim}], foot}, or an
 * element. `at` is the moment the title speaks of: where the clock on the wall is not Beijing's, that one is told as well. It stays inside the window and does not cover the pointer.
 */
export function showTip(owner, x, y, content) {
  const node = tipNode();
  tipOwner = owner;
  node.textContent = '';
  node.appendChild(content instanceof Node ? content : tipBody(content));
  node.hidden = false;
  const w = node.offsetWidth, h = node.offsetHeight, gap = 14;
  const W = document.documentElement.clientWidth, H = window.innerHeight;
  let left = x + gap, top = y + gap;
  if (left + w > W - 8) left = x - gap - w;
  if (left < 8) left = clamp(x - w / 2, 8, Math.max(8, W - w - 8));
  if (top + h > H - 8) top = y - gap - h;
  if (top < 8) top = clamp(y - h / 2, 8, Math.max(8, H - h - 8));
  node.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
  if (spoken && keyed()) spoken.textContent = words(node);
}
/** Whether the tooltip that is shown belongs to this chart. */
export const hasTip = (owner) => !!tip && !tip.hidden && tipOwner === owner;

export function hideTip(owner) {
  if (!tip || (owner && owner !== tipOwner)) return;
  tip.hidden = true;
  tipOwner = null;
}

/** Called after every drawing: what has left the page takes its tooltip along, and the moment that it pointed at. */
export function settleTip() {
  if (!spoken) spoken = document.body.appendChild(el('div', { class: 'sr', role: 'status', 'aria-live': 'polite' }));
  if (tipOwner instanceof Node && !tipOwner.isConnected) hideTip();
  if (cursor.from instanceof Node && !cursor.from.isConnected) setCursor(null, null);
  sharpen();
}

/** The same tooltip for an element of a page: h('div', {...told(() => content), …}). The keyboard gets it too, where the element can have the focus. */
export const told = (content) => ({
  onpointermove: (e) => showTip(e.currentTarget, e.clientX, e.clientY, content()),
  onpointerleave: (e) => hideTip(e.currentTarget),
  onfocus: (e) => { if (e.currentTarget.matches(':focus-visible')) { const b = e.currentTarget.getBoundingClientRect(); showTip(e.currentTarget, b.left + b.width / 2, b.bottom, content()); } },
  onblur: (e) => hideTip(e.currentTarget),
});

function tipBody(c) {
  const box = el('div', { class: 'tip-in' });
  const there = beijing(c.at);
  if (c.title) box.appendChild(el('div', { class: there ? 'tip-title is-row' : 'tip-title' }, there ? [el('span', null, c.title), el('span', { class: 'tip-there' }, there)] : c.title));
  if (c.note) box.appendChild(el('div', { class: 'tip-note' }, c.note));
  if (c.rows && c.rows.length) {
    const list = el('div', { class: 'tip-rows' });
    for (const r of c.rows) {
      if (!r) continue;
      list.appendChild(el('div', { class: r.dim ? 'tip-row is-dim' : 'tip-row' },
        el('span', { class: 'tip-key' + (r.color ? '' : ' is-none') + (r.shape ? ' is-' + r.shape : ''),
          style: r.color ? { '--c': r.color } : null }),
        el('span', { class: 'tip-name' }, r.name),
        el('span', { class: 'tip-value' }, r.value)));
    }
    box.appendChild(list);
  }
  if (c.foot) box.appendChild(el('div', { class: 'tip-foot' }, c.foot));
  return box;
}

window.addEventListener('scroll', () => hideTip(), { passive: true, capture: true });
window.addEventListener('blur', () => hideTip());

/** Pointer handling for a plot: move(x, y, event) in the element's own coordinates, leave(), click(x, y), and hits(x, y): whether a click
 *  there does something, which the pointer then shows. */
export function pointer(node, on) {
  const at = (e) => { const b = node.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  node.addEventListener('pointermove', (e) => { const [x, y] = at(e); on.move(x, y, e); if (on.hits) node.style.setProperty('cursor', on.hits(x, y) ? 'pointer' : 'default'); });
  node.addEventListener('pointerleave', (e) => on.leave(e));
  if (on.click) node.addEventListener('click', (e) => { const [x, y] = at(e); on.click(x, y, e); });
}

/* ----------------------------------------------------------- time cursor */

/* All charts with a time axis on one page show the same moment: pointing at one of them draws a hairline in the others. */
const cursors = new Set();
export const cursor = { t: null, from: null };
export function setCursor(t, from) {
  if (cursor.t === t && cursor.from === from) return;
  cursor.t = t;
  cursor.from = from;
  for (const f of cursors) f(t, from);
}
export function onCursor(f) { cursors.add(f); return () => cursors.delete(f); }

/* ------------------------------------------------------------------ paths */

const r1 = (v) => Math.round(v * 10) / 10;

/** A ramp as a CSS gradient from left to right, for the keys beside the charts. */
export const rampCss = (prefix = '--u', last = 4) => { const f = ramp(prefix, last); return `linear-gradient(90deg, ${[0, .2, .4, .6, .8, 1].map(f).join(', ')})`; };

/** About how wide a text is at a size in pixels, where there is nothing yet to measure it on. */
export const wide = (text, px) => [...text].reduce((w, c) => w + (c > '\u2e80' ? 1.02 : c === ' ' || c === ',' ? 0.3 : 0.63), 0) * px;

/**
 * The ends of the names of some cards, each with as much of what tells it from the others in front of it as `room` pixels hold: gaia-s4,
 * swe-s2. It is cut at its hyphens only; where the first part of it has no room, the end stands alone: s4. list: [{key, head, tail}] → Map of key to text.
 */
const ends = new Map();
let pen = null;
export function endsIn(list, room, px) {
  const id = [Math.floor(room), px, ...list.map((c) => c.key + '|' + (c.head || '') + '|' + (c.tail || ''))].join(';');
  let out = ends.get(id);
  if (out) return out;
  if (!pen) pen = document.createElement('canvas').getContext('2d');
  pen.font = `500 ${px}px ${tone('--font')}`;
  // Names with the same beginning are cut at the same place, by the longest of them: gaia-s2 as gaia-s12.
  const widthOf = (s) => pen.measureText(s).width, partsOf = (c) => (c.head || '').split('-').filter(Boolean), widest = new Map();
  for (const c of list) partsOf(c).forEach((_, i, all) => { const k = all.slice(0, i + 1).join('-'); widest.set(k, Math.max(widest.get(k) || 0, widthOf(k + '-' + c.tail))); });
  const cut = (c) => { const all = partsOf(c); let n = all.length; while (n && widest.get(all.slice(0, n).join('-')) > room) n--; return [...all.slice(0, n), c.tail].join('-'); };
  out = new Map(list.map((c) => [c.key, c.tail && widthOf(c.tail) <= room ? cut(c) : '']));
  if (ends.size > 60) ends.clear();
  ends.set(id, out);
  return out;
}

/** The longest beginning of a text that has room on a canvas. */
export function fitText(ctx, text, room) {
  let n = text.length;
  while (n > 1 && ctx.measureText(n < text.length ? text.slice(0, n) + '…' : text).width > room) n--;
  return n < text.length ? text.slice(0, n) + '…' : text;
}

/** A line through [x, y] points; a null y breaks it. */
export function linePath(points) {
  let d = '', pen = false;
  for (const [x, y] of points) {
    if (!isNum(y)) { pen = false; continue; }
    d += (pen ? 'L' : 'M') + r1(x) + ' ' + r1(y);
    pen = true;
  }
  return d;
}

/** The band between an upper and a lower line with the same x values. */
export function bandPath(xs, upper, lower) {
  let d = '';
  for (let i = 0; i < xs.length; i++) d += (i ? 'L' : 'M') + r1(xs[i]) + ' ' + r1(upper[i]);
  for (let i = xs.length - 1; i >= 0; i--) d += 'L' + r1(xs[i]) + ' ' + r1(lower[i]);
  return d + 'Z';
}

/** A bar with rounded corners only at its data end. side: 'top' | 'right'. */
export function barPath(x, y, w, h, r, side) {
  const q = Math.max(0, Math.min(r, w / (side === 'top' ? 2 : 1), h / (side === 'top' ? 1 : 2)));
  if (side === 'top') {
    return `M${r1(x)} ${r1(y + h)}V${r1(y + q)}Q${r1(x)} ${r1(y)} ${r1(x + q)} ${r1(y)}H${r1(x + w - q)}Q${r1(x + w)} ${r1(y)} ${r1(x + w)} ${r1(y + q)}V${r1(y + h)}Z`;
  }
  return `M${r1(x)} ${r1(y)}H${r1(x + w - q)}Q${r1(x + w)} ${r1(y)} ${r1(x + w)} ${r1(y + q)}V${r1(y + h - q)}Q${r1(x + w)} ${r1(y + h)} ${r1(x + w - q)} ${r1(y + h)}H${r1(x)}Z`;
}

export { svgEl };
