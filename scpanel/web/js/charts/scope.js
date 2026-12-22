/* What cards measured over the last hours, as an instrument.
 *
 * h(Scope, {
 *   label, t0, step, n,                  n steps of so many seconds, the last one is the present
 *   rows: [{id, name, values: [a number or null for every step], lo, hi, format: v => text, ramp: ['--u', 4],
 *           figure, unit: what is written behind the name, a dash for null and nothing for undefined, more: a small line below that,
 *           said: the name in the tooltip, when it is another one, rests: [which steps lie in a time without work]}],
 *   asked, started,                      when the run was submitted and when it began: the time it waited is an outline
 *   since: text                          written where the run begins, when there is room before it
 *   axis: false                          the hours are written below another one
 *   onPick: () => …                      for a click, and for Enter
 * })
 *   One card: the first measure as bars, below it the others as courses, each with its name and its figure at its right end.
 *
 * h(Abreast, {label, t0, step, n, asked, started, since, axis, onPick,  as above
 *   lo, hi, format, ramp, heads: ['平均', '显存', …],
 *   named: whether the heads are written, numbered: whether room is kept for the numbers of the cards,
 *   rows: [{id, nth: '1', name: '第 1 张', values, rests, cells: [[figure, unit, a small line below], …]}],
 *   lit: id or null, onLight: (id or null) => …
 * })
 *   Cards below each other, all over the same time: the same measure of each in a lane of its own, so that one that falls behind is seen,
 *   and behind the lane its figures as the row of a table. `lit` is the card that is pointed at outside of it.
 *
 * On a page with several of them all show the same moment, and the hours and the heads are written once.
 */

import { island } from '../core/dom.js';
import { clamp, clock, isNum, monthDay } from '../core/format.js';
import { unit } from '../core/size.js';
import { canvas, hasTip, hideTip, onCursor, pointer, ramp, setCursor, showTip, timeTicks, tone } from './core.js';
import { outline } from './tile.js';

const CELL = 62, WIDE = 64, NTH = 22, FOOT = 19, HEAD = 20, LEAST = 0.1;

function build(host, first, many) {
  let p = first, G = null, at = null;              // at: the column that is pointed at
  host.classList.add('scope');
  const cv = canvas(host, draw);
  cv.node.tabIndex = 0;
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  cv.node.setAttribute('aria-label', p.label);

  /* Steps put together to columns that fill the whole width. Every edge lies on a pixel, so one column may be a pixel wider than another. */
  function columns(left, right, u, dpr) {
    const room = right - left, each = Math.max(1, Math.ceil(p.n * 4 * u / room)), n = Math.ceil(p.n / each), pitch = room / n;
    return { each, n, pitch, x0: left, right, lead: n * each - p.n, at: (k) => Math.round((left + k * pitch) * dpr) / dpr };
  }
  /* The mean of a measure in every column, and whether the card rested all that time. */
  function put(row, c) {
    return Array.from({ length: c.n }, (_, k) => {
      const a = Math.max(0, k * c.each - c.lead), all = row.values.slice(a, (k + 1) * c.each - c.lead), got = all.filter(isNum);
      return got.length ? { v: got.reduce((x, y) => x + y, 0) / got.length, rest: !!row.rests && all.every((v, i) => !isNum(v) || row.rests[a + i]) } : null;
    });
  }

  function draw(ctx, W, H, dpr) {
    const u = unit(), snap = (v) => Math.round(v * dpr) / dpr, family = tone('--font'), t1 = p.t0 + p.n * p.step;
    // A table of figures behind the lanes; where there is little room for them the first one, their mean, is left out.
    const from = many && W < 560 * u ? 1 : 0, right = !many ? 66 + 12 * Math.max(...p.rows.map((r) => r.name.length)) : (p.heads.length - 1) * CELL + (from ? 0 : WIDE), c = columns(many && p.numbered ? NTH * u : 0, W - right * u, u, dpr);
    const bottom = H - (p.axis === false ? 1 : FOOT * u), top = (many && p.named ? HEAD : 6) * u, x = (t) => c.right - (t1 - t) / (c.each * p.step) * c.pitch;
    const word = (text, X, Y, color, align = 'left', weight = 400, size = 11) => { ctx.font = `${weight} ${size * u}px ${family}`; ctx.textAlign = align; ctx.fillStyle = color; ctx.fillText(text, X, Y); };
    const line = (X, Y, w, ht, color) => { ctx.fillStyle = color; ctx.fillRect(X, Y, w, ht); };
    /* A figure in the wide face with its unit behind it, ending at X. */
    const figure = (value, name, X, Y, size) => {
      if (value !== null && name) { word(name, X, Y + 0.5 * u, tone('--ink-2'), 'right', 500, 11); X -= ctx.measureText(name).width + 3 * u; }
      cv.node.style.fontStretch = '125%';
      word(value === null ? '—' : value, X, Y, tone('--ink'), 'right', 600, size);
      cv.node.style.fontStretch = '100%';
    };
    /* One measure as bars, standing on y1 and as high as y0 when it is all it can be. */
    const bars = (cols, m, y0, y1, dim) => {
      const color = ramp(...m.ramp);
      cols.forEach((q, k) => {
        if (!q) return;
        const share = clamp((q.v - m.lo) / (m.hi - m.lo), 0, 1), Y = snap(Math.min(y1 - share * (y1 - y0), y1 - 2 * u));
        ctx.globalAlpha = dim ? 0.28 : at === null || at === k ? 1 : 0.55;
        line(c.at(k), Y, c.at(k + 1) - c.at(k) - (c.pitch >= 3 ? 1 : 0), y1 - Y, q.rest ? tone('--warn') : color(Math.max(LEAST, share)));
      });
      ctx.globalAlpha = 1;
      line(c.x0, y1, c.right - c.x0, 1, tone('--line-2'));
    };
    G = { c, t1, top, lanes: [] };
    ctx.textBaseline = 'middle';
    cv.node.style.fontStretch = '100%';

    // The hours run through all of it.
    for (const q of timeTicks(p.t0, t1, c.right - c.x0, 74 * u)) {
      const X = snap(x(q.t));
      if (X < c.x0 + 1) continue;
      line(X, top, 1, bottom - top, tone('--line'));
      if (p.axis !== false && X > c.x0 + 18 * u && X < c.right - 46 * u) word(q.text, X, H - 6 * u, tone(q.day ? '--ink' : '--ink-3'), 'center', q.day ? 640 : 400);
    }
    if (p.axis !== false) word('现在', c.right, H - 6 * u, tone('--ink'), 'right', 640);

    const base = many ? abreast() : closely();

    // What came before: it waited, and the outline says so as on every other page.
    if (isNum(p.started) && p.started > p.t0) {
      const X = snap(x(p.started)), since = isNum(p.asked) ? Math.max(c.x0, x(p.asked)) : X;
      if (X - since > 3 * u) outline(ctx, snap(since), base - 9 * u, X - snap(since) - 1, 9 * u, tone('--ink-4'), 1);
      line(X, top, 1, bottom - top, tone('--line-2'));
      ctx.font = `400 ${11 * u}px ${family}`;
      if (p.since && X - 7 * u - ctx.measureText(p.since).width > c.x0) word(p.since, X - 7 * u, top + 9 * u, tone('--ink-2'), 'right');
    }

    // The moment that is pointed at, here or in another chart of the page.
    if (at !== null && at < c.n) {
      const X = snap(c.x0 + (at + 0.5) * c.pitch);
      line(X, top, 1, bottom - top, tone('--ink-3'));
      for (const l of G.lanes) if (l.y && l.cols[at]) { ctx.beginPath(); ctx.arc(X + 0.5, l.y(l.cols[at].v), 3 * u, 0, 7); ctx.fillStyle = tone('--ink'); ctx.fill(); }
    }

    /* Every card in its lane. */
    function abreast() {
      const place = (k) => W - (p.heads.length - from - 1 - k) * CELL * u, n = p.rows.length, gap = clamp((bottom - top) * 0.035, 5 * u, 14 * u), high = (bottom - top - gap * (n - 1)) / n, size = high < 32 * u ? 13 : 15;
      if (p.named) p.heads.slice(from).forEach((name, k) => word(name, place(k), 5 * u, tone('--ink-3'), 'right'));
      p.rows.forEach((row, i) => {
        const y0 = snap(top + i * (high + gap)), y1 = snap(top + i * (high + gap) + high), mid = (y0 + y1) / 2, dim = !!p.lit && p.lit !== row.id, cols = put(row, c);
        line(c.x0, y0, c.right - c.x0, 1, tone('--line'));
        bars(cols, p, y0, y1, dim);
        if (row.nth) word(row.nth, 1 * u, mid, tone(dim ? '--ink-4' : '--ink-2'), 'left', 600, 13);
        ctx.globalAlpha = dim ? 0.4 : 1;
        row.cells.slice(from).forEach(([value, name, more], k) => { figure(value, name, place(k), mid, size); if (more && high > 44 * u) word(more, place(k), mid + 15 * u, tone('--ink-3'), 'right'); });
        ctx.globalAlpha = 1;
        G.lanes.push({ row, cols, y0, y1 });
      });
      return G.lanes[n - 1].y1;
    }

    /* One card: its first measure, and below it the others over the same columns. */
    function closely() {
      const [main, ...rest] = p.rows, room = bottom - top, high = clamp(room * 0.14, 24 * u, 60 * u), gap = clamp(room * 0.045, 9 * u, 18 * u), foot = snap(bottom - rest.length * (high + gap));
      const y = (v) => foot - clamp((v - main.lo) / (main.hi - main.lo), 0, 1) * (foot - top), cols = put(main, c), side = c.right + 14 * u;
      const say = (row, Y) => {
        if (row.more) Y -= 7 * u;
        word(row.name, side, Y, tone('--ink-2'), 'left', 400, 12);
        if (row.figure !== undefined) figure(row.figure, row.unit, W, Y, 15);
        if (row.more) word(row.more, W, Y + 15 * u, tone('--ink-3'), 'right');
      };
      for (const v of [main.hi, (main.lo + main.hi) / 2]) {
        line(c.x0, snap(y(v)), c.right - c.x0, 1, tone('--line'));
        word(main.format(v), side, y(v) + (v === main.hi ? 3 * u : 0), tone('--ink-3'));
      }
      bars(cols, main, top, foot, false);
      G.lanes.push({ row: main, cols });
      say(main, foot - 9 * u);
      rest.forEach((row, i) => {
        const y1 = snap(foot + (i + 1) * (high + gap)), got = put(row, c), Y = (v) => y1 - clamp((v - row.lo) / (row.hi - row.lo), 0, 1) * high;
        course(got, Y, y1);
        say(row, y1 - high / 2);
        G.lanes.push({ row, cols: got, y: Y });
      });
      return foot;
    }
    /* A measure as a line over its ground, broken where nothing was measured. */
    function course(q, y, y1) {
      line(c.x0, y1, c.right - c.x0, 1, tone('--line'));
      for (let a = 0; a < q.length; a++) {
        if (!q[a]) continue;
        let b = a;
        while (b + 1 < q.length && q[b + 1]) b++;
        ctx.beginPath();
        ctx.moveTo(c.at(a), y1);
        for (let k = a; k <= b; k++) { ctx.lineTo(c.at(k), y(q[k].v)); ctx.lineTo(c.at(k + 1), y(q[k].v)); }
        ctx.lineTo(c.at(b + 1), y1);
        ctx.fillStyle = tone('--m1');
        ctx.globalAlpha = 0.45;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.beginPath();
        for (let k = a; k <= b; k++) { const v = y(q[k].v); if (k === a) ctx.moveTo(c.at(k), v); else ctx.lineTo(c.at(k), v); ctx.lineTo(c.at(k + 1), v); }
        ctx.strokeStyle = tone('--m3');
        ctx.lineWidth = 1.5;
        ctx.stroke();
        a = b;
      }
    }
  }

  const timeOf = (k) => [G.t1 - (G.c.n - k) * G.c.each * p.step, G.t1 - (G.c.n - k - 1) * G.c.each * p.step];
  function tell(k, X, Y) {
    const [a, b] = timeOf(k), far = monthDay(p.t0) !== monthDay(G.t1), all = G.lanes.map(({ row, cols }) => [row, cols[k]]), any = all.some(([, q]) => q), rested = all.filter(([, q]) => q && q.rest).map(([row]) => row);
    showTip(host, X, Y, { title: `${far ? monthDay(a) + ' ' : ''}${clock(a)} 到 ${clock(b)}`, at: a, note: any ? null : isNum(p.started) && b < p.started ? (isNum(p.asked) && b > p.asked ? '在排队' : '还没提交') : '没有采到',
      rows: any ? all.map(([row, q]) => ({ name: row.said || row.name, value: q ? (row.format || p.format)(q.v) : '—' })) : [], foot: !rested.length ? null : many && rested.length < all.length ? `第 ${rested.map((r) => r.nth).join('、')} 张没在算` : '没在算' });
  }
  function point(k, X, Y) {
    if (k !== at) { at = k; cv.repaint(); }
    if (k === null) { hideTip(host); setCursor(null, null); return; }
    const [a, b] = timeOf(k);
    setCursor((a + b) / 2, host);
    if (X !== undefined) tell(k, X, Y);
  }
  const under = (X) => { if (!G) return null; const k = Math.floor((X - G.c.x0) / G.c.pitch); return k >= 0 && k < G.c.n ? k : null; };
  const light = (Y) => { if (p.onLight) p.onLight(Y === null ? null : (G.lanes.find((l) => Y < l.y1 + 3) || G.lanes[G.lanes.length - 1]).row.id); };
  pointer(cv.node, { move(X, Y, e) { point(under(X), e.clientX, e.clientY); if (G) light(Y); }, leave() { point(null); light(null); }, hits: () => !!p.onPick, click() { if (p.onPick) p.onPick(cv.node); } });
  cv.node.addEventListener('keydown', (e) => {
    const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (e.key === 'Escape' && hasTip(host)) { e.stopPropagation(); point(null); return; }
    if (e.key === 'Enter' && p.onPick) { p.onPick(cv.node); return; }
    if (!way || !G) return;
    e.preventDefault();
    const k = clamp((at === null ? G.c.n : at) + way, 0, G.c.n - 1), b = cv.node.getBoundingClientRect();
    point(k, b.left + G.c.x0 + (k + 1) * G.c.pitch, b.top + G.top);
  });
  cv.node.addEventListener('blur', () => point(null));
  const off = onCursor((t, from) => {
    if (from === host || !G) return;
    const k = t === null ? null : Math.floor(G.c.n - (G.t1 - t) / (G.c.each * p.step)), next = k === null || k < 0 || k >= G.c.n ? null : k;
    if (next !== at) { at = next; cv.repaint(); }
  });
  return {
    update(next) { p = next; cv.node.setAttribute('aria-label', p.label); cv.repaint(); },
    destroy() { off(); cv.destroy(); hideTip(host); },
  };
}

export const Scope = island({ create: (host, props) => build(host, props, false) });
export const Abreast = island({ create: (host, props) => build(host, props, true) });
