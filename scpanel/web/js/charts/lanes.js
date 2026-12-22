/* What became of runs on a strip of time: a hollow thread while a run waits, a solid one for each of its cards while it runs,
 * a red cap where it was taken away, a cap in ink where it failed. What runs now is bright, what is over stands back. A thread too
 * thin to be hollow is two lines while it waits, closed where the wait began. Where so many run at once that there is no room for
 * threads, the lane shows how many (pile.js).
 *
 * h(Lane, {runs: laid(...), t0, t1, waves, color, lit: (run) => boolean or null, selected: key, label, tip: (run, all) => content,
 *          onPick(run, element), say: (runs, held) => three texts, each shorter than the one before, or null})
 *   All runs of one name, one lane in every row of a table. The waves and the lines of the axis are drawn over the whole height
 *   of every lane, so that they run through all rows without a layer of their own; the rows must not have a border between
 *   them. With `say` each run has its words below it, those that overlap have them together. A lane says all of them at one length,
 *   the longest that has room. Where only their number is shown `all` is {held, asked}, the cards of that moment, and `held` the most
 *   there were at once.
 * h(LaneAxis, {t0, t1, waves: [{t, t_end, n, letter}], tip: (wave) => content, onWave(wave)})
 *   The axis the lanes share, in the header of the table.
 */

import { el, island } from '../core/dom.js';
import { clamp, isNum, num, phaseText, when } from '../core/format.js';
import { unit } from '../core/size.js';
import { canvas, cursor, hideTip, linear, onCursor, onWidth, pointer, setCursor, showTip, timeTicks, tone } from './core.js';
import { flagsOf, numbersIn } from './flags.js';
import { drawPile, pile, pileAt } from './pile.js';
import { corner } from './tile.js';

const APART = 120;               // seconds two runs may overlap without being drawn one below the other
const ROOM = 56;                 // pixels the time under a line of the axis needs
const THREADS = 16;              // more than so many side by side are shown as a pile, however high the lane is
export const OVER = 0.5;         // how strongly a run that is over is drawn

/** What can have become of a run, in the order they are named: [key, word]. */
export const ENDS = [['running', '在跑'], ['queued', '在排队'], ['done', '跑完'], ['taken', '被收回'], ['failed', '失败'], ['stopped', '停掉']];
export const endName = (key) => (ENDS.find((e) => e[0] === key) || [])[1] || '';
/** The word for one run: between waiting, running and the end it can be starting, coming back after a fault, or being stopped. What the platform no
 * longer has, or calls by a name nobody knows, is counted with those that were stopped, but not called so. */
export const nameOf = (r) => ['starting', 'recovering', 'stopping', 'deleted'].includes(r.phase) ? phaseText(r.phase) : r.phase === 'unknown' ? '状态不明' : endName(outcomeOf(r));
/** Which of them it is for a run with {started, ended, phase, reclaimed}. */
export function outcomeOf(r) {
  if (!isNum(r.ended)) return isNum(r.started) ? 'running' : 'queued';
  return r.reclaimed ? 'taken' : r.phase === 'succeeded' ? 'done' : r.phase === 'failed' ? 'failed' : 'stopped';
}
/** What a run has behind it at the moment `to`: {state, waited, ran} in seconds; ran is null when it never started. */
export function lifeOf(r, to) {
  const end = r.ended ?? to, started = isNum(r.started);
  return { state: outcomeOf(r), waited: Math.max(0, (started ? r.started : end) - r.created), ran: started ? Math.max(0, end - r.started) : null };
}

/**
 * The runs of one name with their places in the lane: [{key, from, start, until, end, gpus, row, rows, group, of}]. Those that
 * overlap (`group`) share the height for as long as they do, one that is alone has all of it.
 */
export function laid(runs, apart = APART) {
  const out = runs.map((r) => ({ key: r.key, from: r.created ?? r.started, start: r.started ?? null, until: r.ended ?? null, end: outcomeOf(r), gpus: Math.max(1, r.gpus || 1), row: 0, rows: 1, of: r }))
    .sort((a, b) => a.from - b.from);
  let group = [], free = [], over = -Infinity;
  const close = () => { for (const b of group) { b.rows = free.length; b.group = group; } group = []; free = []; over = -Infinity; };
  for (const b of out) {
    if (b.from >= over - apart) close();
    const row = free.findIndex((t) => t - apart <= b.from);
    b.row = row < 0 ? free.length : row;
    free[b.row] = b.until ?? Infinity;
    over = Math.max(over, free[b.row]);
    group.push(b);
  }
  close();
  return out;
}

/* All lanes of a table have the same lines, so they are worked out once. Days alone may stand closer to each other than days and times. Until
 * the next answer the range grows by minutes: the first hundredth is left out, so that this alone does not change the step. */
let last = { key: '', list: [] };
function linesOf(t0, t1, width) {
  const key = t0 + '|' + t1 + '|' + width, days = (list) => list.every((k) => k.day), ticks = (room) => timeTicks(t0 + (t1 - t0) / 100, t1, width, room * unit());
  if (last.key !== key) {
    const wide = ticks(ROOM), close = days(wide) ? ticks(40) : wide;
    last = { key, list: days(close) ? close : wide };
  }
  return last.list;
}

/* ------------------------------------------------------------------ one lane */

/* The waves that run through the rows: all of them, or in two weeks with very many the largest, or the rows could not be seen for them. */
const MOST = 24, chosen = new WeakMap();
function through(waves) {
  let list = chosen.get(waves);
  if (!list) chosen.set(waves, list = waves.length <= MOST ? waves : waves.slice().sort((a, b) => b.n - a.n).slice(0, MOST));
  return list;
}

const built = new WeakMap();      // element -> what the keyboard needs of the lane

function buildLane(host, first) {
  let p = first, at = null, stack = null;
  host.classList.add('lane');
  const cv = canvas(host, draw);
  cv.node.removeAttribute('aria-hidden');
  cv.node.setAttribute('role', 'img');
  const name = () => cv.node.setAttribute('aria-label', p.label || '');
  name();

  /* The part of the height the runs have: without the margins and the words. */
  const TOP = 5, room = (H) => H - (2 * TOP + (p.say ? 14 : 0)) * unit();
  /* A thread and the ground beside it need two pixels. */
  const many = (H) => p.runs.some((b) => b.rows > Math.min(THREADS, room(H) / 2 / unit()));

  /* Where a run is drawn. A thread is as thick for one card in every lane, as long as all that are to stand there have room. Where
   * many do they stand closer, or there would be more ground between them than thread. */
  function place(b, x, W, H) {
    const u = unit(), all = room(H), apart = Math.min(2 * u, 0.34 * all / b.rows), share = (all - (b.rows - 1) * apart) / b.rows, gap = u;
    const one = Math.min(clamp(H * 0.23, 7 * u, 13 * u), (share - (b.gpus - 1) * gap) / b.gpus), n = one < 1.3 ? 1 : b.gpus, thread = one < 1.3 ? share : one, h = n * thread + (n - 1) * gap;
    const a = Math.max(-6, x(b.from)), m = b.start === null ? null : Math.max(-6, x(b.start)), e = b.until === null ? W + (b.start === null ? 6 : 0) : x(b.until);
    return { a, m, e, y: TOP * u + b.row * (share + apart) + (share - h) / 2, h, n, thread, gap };
  }

  function draw(ctx, W, H, dpr) {
    const u = unit(), x = linear(p.t0, p.t1, 0, W), inset = 2 * u;
    ctx.fillStyle = tone('--well');
    ctx.beginPath();
    ctx.roundRect(0, inset, W, H - 2 * inset, 2 * u);
    ctx.fill();
    for (const k of linesOf(p.t0, p.t1, W)) { ctx.fillStyle = tone(k.day ? '--line-2' : '--line'); ctx.fillRect(Math.round(x(k.t)), 0, 1, H); }
    ctx.fillStyle = tone('--crit');
    ctx.globalAlpha = p.waves.length > 16 ? 0.16 : 0.22;
    for (const w of through(p.waves)) { const a = x(w.t), e = Math.max(a + 2, x(w.t_end)); if (e > 0 && a < W) ctx.fillRect(a, 0, e - a, H); }
    const color = tone(p.color), seen = p.runs.map((b) => [b, place(b, x, W, H)]).filter(([, q]) => q.e >= 0 && q.a <= W), base = TOP * u + room(H);
    stack = many(H) ? pile(p.runs, x, W, p.lit) : null;
    if (stack) drawPile(ctx, stack, { base, room: room(H), color, over: OVER, u });
    else threads(ctx, seen, color, u, dpr);
    if (p.say) words(ctx, seen, W, H);
    for (const [b, q] of seen) if (b === at || b.key === p.selected) { if (stack) span(ctx, q, base, u); else ring(ctx, q, u); }
  }

  function threads(ctx, seen, color, u, dpr) {
    for (const [b, q] of seen) {
      const pale = p.lit && !p.lit(b), alive = b.until === null;
      ctx.globalAlpha = pale ? 0.16 : alive ? 1 : OVER;
      wait(ctx, q, color, u, dpr);
      if (q.m === null) { if (!pale && b.end === 'failed') cap(ctx, b, q, u); continue; }
      ran(ctx, b, q, color);
      if (!pale) cap(ctx, b, q, u);
    }
    ctx.globalAlpha = 1;
  }

  /* What waits is an outline at every height. A thread lower than four pixels is two lines of one pixel with a closed left end, and where
   * even these would run together, one line between two short strokes. All of them stand on whole pixels of the screen. */
  function wait(ctx, q, color, u, dpr) {
    const w = (q.m === null ? q.e : q.m) - q.a - 0.5, on = (v) => Math.round(v * dpr) / dpr;
    if (w < 0.4) return;
    ctx.fillStyle = ctx.strokeStyle = color;
    if (w < 3.5) { const was = ctx.globalAlpha; ctx.globalAlpha = was * 0.45; ctx.fillRect(q.a, q.y, w, q.h); ctx.globalAlpha = was; return; }
    if (q.h >= 4 * u) {
      ctx.lineWidth = Math.min(1.1 * u, q.h * 0.28);
      ctx.strokeRect(q.a + 0.6, q.y + 0.6, w - 1.2, Math.max(0.1, q.h - 1.2));
      return;
    }
    const a = on(q.a), top = on(q.y), foot = Math.max(top + 1, on(q.y + q.h)), line = foot - top < 2.5 ? [on((top + foot - 1) / 2)] : [top, foot - 1];
    for (const y of line) ctx.fillRect(a, y, w, 1);
    ctx.fillRect(a, top, 1, foot - top);
    if (line.length < 2 && q.m === null) ctx.fillRect(a + w - 1, top, 1, foot - top);
  }

  function ran(ctx, b, q, color) {
    const w = Math.max(1, q.e - q.m - (b.until === null ? 0 : 0.75));
    ctx.fillStyle = color;
    for (let i = 0; i < q.n; i++) { ctx.beginPath(); ctx.roundRect(q.m, q.y + i * (q.thread + q.gap), w, q.thread, Math.min(corner(q.thread), w / 2)); ctx.fill(); }
  }

  /* How it ended is a mark at the end of the run, not another colour of the run. */
  function cap(ctx, b, q, u) {
    if (b.end !== 'taken' && b.end !== 'failed') return;
    const more = b.end === 'taken' ? 2 * u : 0.5 * u;
    ctx.globalAlpha = 1;
    ctx.fillStyle = tone(b.end === 'taken' ? '--crit' : '--ink');
    ctx.fillRect(q.e - 2.5 * u, q.y - more, 2.5 * u, q.h + 2 * more);
  }

  /* The words begin below the run they are about, or the first of several that overlap, and end before those of the next. Where that is too
   * soon they begin earlier, over free ground, but not below another run: only what goes on may, for it stands at the right end. What finds no
   * room at any length is left to the tooltip. A pile has one sentence. */
  function words(ctx, seen, W, H) {
    const u = unit(), left = 5 * u, list = [];
    let now = null, before = 0, reach = 0;          // how far the runs go that stand before this group
    for (const [b, q] of seen) {
      const group = stack ? p.runs : b.group;
      if (group !== now) { now = group; before = reach; }
      reach = Math.max(reach, q.e);
      if ((p.lit && !p.lit(b)) || (list.length && list[list.length - 1].group === group)) continue;
      list.push({ group, before, a: q.a, m: q.m ?? q.a, says: p.say(p.lit ? group.filter(p.lit) : group, stack && stack.held), alive: group.some((x) => x.until === null) });
    }
    ctx.font = `450 ${11.5 * u}px ${tone('--font')}`;
    ctx.textBaseline = 'alphabetic';
    const at = (length) => {
      let free = left;
      return list.map((l, i) => {
        const text = l.says[length], w = ctx.measureText(text).width, end = list[i + 1] ? Math.max(0, list[i + 1].a) - 10 * u : W - left, X = Math.max(free, Math.min(length ? l.m : l.a, end - w));
        if (X + w > end + 0.5 || (!l.alive && X < Math.min(l.a - 16 * u, l.before ? l.before + 8 * u : left) - 0.5)) return null;
        free = X + w + 12 * u;
        return { l, text, X };
      });
    };
    let best = null;
    for (let length = 0; length < 3 && (!best || best.includes(null)); length++) { const some = at(length); if (!best || some.filter(Boolean).length > best.filter(Boolean).length) best = some; }
    for (const { l, text, X } of best.filter(Boolean)) {
      ctx.fillStyle = tone(l.alive ? '--ink' : '--ink-2');
      ctx.fillText(text, X, H - 6.5 * u);
    }
  }

  function ring(ctx, q, u) {
    const a = Math.max(0.8, q.a - 2);
    ctx.strokeStyle = tone('--pick');
    ctx.lineWidth = 1.5 * u;
    ctx.beginPath();
    ctx.roundRect(a, q.y - 2.5, Math.min(cv.width - 0.8, q.e + 2) - a, q.h + 5, 2 * u);
    ctx.stroke();
  }

  /* One of many has no place of its own: its time is underlined. */
  function span(ctx, q, base, u) {
    const a = Math.max(0, q.a);
    ctx.fillStyle = tone('--pick');
    ctx.fillRect(a, base, Math.max(2 * u, Math.min(cv.width, q.e) - a), 2 * u);
  }

  const time = (X) => p.t0 + clamp(X / cv.width, 0, 1) * (p.t1 - p.t0);
  /* All of the moment t, and which of them stands at the height Y. */
  const among = (t, Y) => pileAt(p.runs, t, (TOP * unit() + room(cv.height) - Y) / room(cv.height), stack.most, p.lit);

  /* The run under the pointer; a very short one is met from a few pixels away. */
  function find(X, Y) {
    if (stack) return among(time(X), Y).run;
    const x = linear(p.t0, p.t1, 0, cv.width);
    let best = null, least = 4;
    for (const b of p.runs) {
      const q = place(b, x, cv.width, cv.height), dx = Math.max(q.a - X, X - q.e, 0), dy = Math.max(q.y - Y, Y - q.y - q.h, 0), d = dx + (b.rows > 1 ? dy * 2 : 0);
      if (d < least || (d === least && best && b.from > best.from)) { best = b; least = d; }
    }
    return best;
  }
  function light(b, cx, cy, t) {
    if (at !== b) { at = b; host.classList.toggle('is-at', !!b); cv.repaint(); }
    if (b && p.tip) showTip(host, cx, cy, p.tip(b, stack && among(t, 0)));
    else hideTip(host);
  }
  function leave() { light(null); if (cursor.from === host) setCursor(null, null); }

  pointer(cv.node, {
    move(X, Y, e) { setCursor(time(X), host); light(find(X, Y), e.clientX, e.clientY, time(X)); },
    leave,
    click(X, Y, e) { const b = find(X, Y); if (b && p.onPick) { e.stopPropagation(); p.onPick(b, host.closest('tr') || host); } },
  });

  built.set(host, {
    at: () => at, leave,
    step(way) {
      const seen = p.runs.filter((b) => (b.until ?? p.t1) > p.t0);
      if (!seen.length) return;
      const i = at ? seen.indexOf(at) + way : way > 0 ? 0 : seen.length - 1, b = seen[clamp(i, 0, seen.length - 1)];
      const box = host.getBoundingClientRect(), q = place(b, linear(p.t0, p.t1, 0, cv.width), cv.width, cv.height), t = Math.max(p.t0, b.start ?? b.from);
      setCursor(t, host);
      light(b, box.left + clamp((q.a + q.e) / 2, 0, box.width), box.bottom - 6, t);
    },
  });
  return {
    update(next) {
      const same = ['runs', 't0', 't1', 'waves', 'selected', 'lit', 'color', 'say'].every((k) => next[k] === p[k]);
      if (at && next.runs !== p.runs) at = next.runs.find((b) => b.key === at.key) || null;
      if (next.label !== p.label) { p = next; name(); }
      p = next;
      if (!same) cv.repaint();
    },
    destroy() { leave(); cv.destroy(); },
  };
}
export const Lane = island({ create: buildLane });

/** The keyboard in a row with a lane: ←→ go through its runs, atRun() is the one they stand on. */
const laneIn = (row) => { const host = row && row.querySelector('.lane'); return host ? built.get(host) : null; };
export const stepRun = (row, way) => { const l = laneIn(row); if (l) l.step(way); };
export const atRun = (row) => { const l = laneIn(row); return l ? l.at() : null; };
export const leaveRun = (row) => { const l = laneIn(row); if (l) l.leave(); };

/* ------------------------------------------------------------------ the axis */

function buildAxis(host, first) {
  let p = first, width = 0;
  host.classList.add('lane-axis');
  const flags = el('div', { class: 'lane-flags' }), ticks = el('div', { class: 'lane-ticks' }), said = el('b'), hair = el('i', { class: 'lane-hair', hidden: true }, said);
  host.append(flags, ticks, hair);

  function draw() {
    const x = linear(p.t0, p.t1, 0, width), u = unit(), word = 34 * u;
    ticks.textContent = '';
    for (const k of linesOf(p.t0, p.t1, width)) {
      const X = x(k.t), half = k.text.length * 3.4 * u;
      if (X - half >= 0 && X + half <= width - word) ticks.appendChild(el('span', { class: k.day ? 'is-day' : '', style: { left: X + 'px' } }, k.text));
    }
    ticks.appendChild(el('span', { class: 'is-now' }, '现在'));
    // The flag that has the focus keeps it when a new answer comes.
    const had = [...flags.children].indexOf(document.activeElement);
    flags.textContent = '';
    const many = new Set(p.waves.map((w) => w.cluster)).size > 1;
    // Here the small ones stand on the line of the numbers. One that would run through a number is left to the bands below.
    const list = flagsOf(p.waves.filter((w) => w.t >= p.t0 && w.t <= p.t1), { x, from: 0, to: width, most: numbersIn((p.t1 - p.t0) / 3600), letters: many });
    // A number stands left of its flag only at the end of the strip: between two flags nobody could tell whose it is.
    for (const g of list) if (g.text && g.at < g.X && g.X + 7 * u + g.wide <= width) g.text = null;
    // A number needs a gap to what comes after it, or the smaller of the two goes without: seven units to a flag, more to another number.
    for (let i = 1, on = list.filter((g) => g.text); i < on.length;) {
      const a = on[i - 1], b = on[i], left = b.at < b.X;
      if ((left ? b.at - 14 * u : b.X - 12 * u) >= a.at + a.wide) { i++; continue; }
      (a.w.n > b.w.n ? b : a).text = null;
      on = on.filter((g) => g.text);
      i = Math.max(1, i - 1);
    }
    for (const g of list) if (g.text || !list.some((f) => f.text && g.X > f.at - 5 * u && g.X < f.at + f.wide + 7 * u)) flags.appendChild(flag(g, u));
    const at = flags.children[had] || flags.lastElementChild;
    for (const b of flags.children) b.tabIndex = b === at ? 0 : -1;
    if (had >= 0 && at) at.focus({ preventScroll: true });
  }
  /* All flags are one stop of the Tab key, the latest first; the arrows go from one to the next. */
  flags.onkeydown = (e) => {
    const from = document.activeElement, to = e.key === 'ArrowLeft' ? from.previousElementSibling : e.key === 'ArrowRight' ? from.nextElementSibling : null;
    if (!to || from.parentNode !== flags) return;
    e.preventDefault();
    e.stopPropagation();
    from.tabIndex = -1;
    to.tabIndex = 0;
    to.focus();
  };

  /* The same flags as above the charts, each one a button. */
  function flag(g, u) {
    const b = el('button', { type: 'button', class: 'lane-flag' + (!g.text ? ' is-small' : g.at < g.X ? ' is-left' : ''), 'aria-label': `${when(g.w.t)} 回收潮，收回我的 ${num(g.w.n)} 张` }, el('i'), g.text ? el('span', null, el('small', null, g.text.slice(0, g.text.indexOf('−'))), g.text.slice(g.text.indexOf('−'))) : null);
    b.style.setProperty('left', g.X + 'px');
    if (!g.text) b.style.setProperty('--tall', g.tall / u / 10 + 'rem');
    const tell = (cx, cy) => { setCursor(g.w.t, flags); if (p.tip) showTip(host, cx, cy, p.tip(g.w)); };
    b.onpointermove = (e) => tell(e.clientX, e.clientY);
    b.onfocus = () => { if (b.matches(':focus-visible')) { const q = b.getBoundingClientRect(); tell(q.left, q.bottom); } };
    b.onpointerleave = b.onblur = () => { hideTip(host); if (cursor.from === flags) setCursor(null, null); };
    b.onclick = () => { hideTip(host); if (p.onWave) p.onWave(g.w); };
    return b;
  }

  /* The line of the shared cursor hangs from the header down through all lanes, so that no lane is drawn again for it. */
  function follow(t) {
    const on = t !== null && t >= p.t0 && t <= p.t1 && width > 0;
    hair.hidden = !on;
    if (!on) return;
    const X = linear(p.t0, p.t1, 0, width)(t), box = host.closest('table').getBoundingClientRect(), view = (host.closest('[data-scroll]') || document.documentElement).getBoundingClientRect(), top = ticks.getBoundingClientRect().bottom;
    hair.style.setProperty('transform', `translateX(${Math.round(X)}px)`);
    hair.style.setProperty('height', Math.max(0, Math.min(box.bottom, view.bottom) - top) + 'px');
    said.textContent = when(t);
    said.style.setProperty('transform', `translateX(${Math.round(clamp(-50, -100 * X / Math.max(1, said.offsetWidth), 100 * (width - X) / Math.max(1, said.offsetWidth) - 100))}%)`);
  }
  const off = onCursor(follow), size = onWidth(host, (w) => { width = w; draw(); follow(cursor.t); });
  return {
    update(next) { if (next.t0 === p.t0 && next.t1 === p.t1 && next.waves === p.waves) { p = next; return; } p = next; if (width) { draw(); follow(cursor.t); } },
    destroy() { off(); size.destroy(); hideTip(host); },
  };
}
export const LaneAxis = island({ create: buildAxis });
