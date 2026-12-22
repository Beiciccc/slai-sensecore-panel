/* The log of a running job. It follows the end until the person scrolls away from it. The search steps through what it finds,
 * and a strip beside the text shows where in the whole log it is, together with the errors and warnings. Above the text stands
 * what the program says of its work (core/readout.js): how far it is, and the course of its figures.
 *
 * h(LogView, {name, started, over, rest}) for a job of this account. started, over: when it began and, if it is over, when that was;
 * rest: for how many seconds its cards have done nothing. The platform only hands out the log of a job that runs.
 */

import { classes, el, h, island, render } from '../core/dom.js';
import { address, api, post } from '../core/api.js';
import { clamp, isNum, now, num, spanSec, when } from '../core/format.js';
import { bind } from '../core/keys.js';
import { pref, setPref } from '../core/prefs.js';
import { clockOf, readout } from '../core/readout.js';
import { unit } from '../core/size.js';
import { canvas, hideTip, lastAt, linePath, pointer, showTip, tone } from '../charts/core.js';
import { CourseChart, columnsOf } from '../charts/course.js';
import { meter } from '../charts/small.js';
import { button, search } from './controls.js';
import { icon } from './icons.js';
import { closePop, togglePop } from './pop.js';
import { copyText, saveText } from './share.js';

const KEEP = 20000;                    // lines that are held
const BLOCK = 60;                      // lines that are drawn together
const NEAR = 1000;                     // pixels above and below the window that are drawn as well
const TILE = 118;                      // pixels of a normal window that a figure needs
const SILENT = 6000;                   // after so many ms without a first line it is the job that says nothing, not the connection
const FRESH = 120, QUIET = 900;        // seconds: up to the first a log goes on, after the second it is worth a warning

let shown = null;                      // the log that is open, for the shortcut
bind('mod+f', () => shown.seek(), { group: '日志', text: '在日志里找', when: () => !!shown });

/* -------------------------------------------------------------- what a line says */

// The backend takes colours and control characters out. Should one be left, it must not reach the page.
const ODD = /\x1b\[[\d;?]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]/g;
// Only what names a level or an exception: "error" alone is also a measured value in many logs.
const ERROR = /\b(?:ERROR|CRITICAL|FATAL)\b|\berror:|[a-z](?:Error|Exception)\b|\bTraceback \(most|\b(?:OOM|out of memory|core dumped|Segmentation fault)\b|^Killed\b/;
const WARNING = /\bWARN(?:ING)?\b|\bwarning:|[a-z]Warning\b/;
const TRACE = /^(.*?)Traceback \(most recent call last\):\s*$/;
// Date, time and an ordinary level at the beginning say little and are drawn pale.
const HEAD = /^(?:[[(]?(?:INFO|DEBUG|\d{2,4}[-/]\d\d(?:[-/]\d\d)?|\d\d:\d\d:\d\d(?:[.,]\d+)?Z?)[\])]?[ T:,|-]*)+/;
const LEVELS = [['error', '错误', 'critical'], ['warning', '警告', 'warning']];

/** Gives every line its level. What follows "Traceback" belongs to that error, up to the first line that is not indented. */
function reader() {
  let trace = null;                    // what stands before each line of the traceback, such as "[rank0]: "
  return (text) => {
    if (trace !== null && text.startsWith(trace)) {
      if (/^\S/.test(text.slice(trace.length))) trace = null;
      return 'trace';
    }
    const m = TRACE.exec(text);
    if (m) trace = m[1];
    return ERROR.test(text) ? 'error' : WARNING.test(text) ? 'warning' : '';
  };
}

/** Where `find` stands in a text: the beginnings. */
function placesIn(text, find) {
  const out = [], low = find ? text.toLowerCase() : '';
  for (let i = find ? low.indexOf(find) : -1; i >= 0; i = low.indexOf(find, i + find.length)) out.push(i);
  return out;
}

/* ----------------------------------------------------------- the lines in the page */

/* Only the lines near the window are in the page. They are kept in blocks, and one that is far away is an empty box, as high
 * as it was or as it is likely to be. So twenty thousand lines cost no more than two hundred, also when they wrap. */
function roll(body, after, drawn) {
  let blocks = [], high = 19;          // pixels of a line, on average
  let held = null;                     // what is being read: see `topmost`
  const live = new Set();

  const guess = (b) => b.el.style.setProperty('height', b.lines.length * high + 'px');
  const first = () => Math.max(0, lastAt(blocks, body.scrollTop, (b) => b.el.offsetTop));
  // A selection would lose the text it stands on.
  const selected = (b) => { const s = getSelection(); return s.rangeCount > 0 && !s.isCollapsed && s.containsNode(b.el, true); };
  function fill(b) {
    if (live.has(b)) return;
    live.add(b);
    b.el.style.removeProperty('height');
    b.el.replaceChildren(...b.lines.map(drawn));
  }
  function empty(b) {
    const px = b.el.offsetHeight;
    high = px / b.lines.length;
    live.delete(b);
    b.el.replaceChildren();
    b.el.style.setProperty('height', px + 'px');
  }
  /* The line at the top of the window (its block and its place in it) and how far from the edge it begins. */
  const nodeOf = (b, i) => live.has(b) && b.el.children[i] || b.el;
  function topmost() {
    const b = blocks[first()], i = b && live.has(b) ? [...b.el.children].findIndex((n) => n.offsetTop + n.offsetHeight > body.scrollTop) : -1;
    return b && { b, i, at: nodeOf(b, i).offsetTop - body.scrollTop };
  }
  /* What is being read stays where it is, whatever `change` does above it. Safari does not do this by itself. */
  function steady(change, line = topmost()) {
    change();
    if (!line || !line.b.el.isConnected) return;
    const off = nodeOf(line.b, line.i).offsetTop - body.scrollTop - line.at;
    if (off) body.scrollTop += off;
    held = line;
  }
  /* Draws what is near the window and empties the rest. A block gets its real height only when it is drawn, so everything is
   * measured from the line that is held, and that line decides where the window is. */
  function settle(line = topmost()) {
    if (!line) return;
    steady(() => {
      const near = new Set(), from = blocks.indexOf(line.b);
      const go = (i, way, room) => { for (; blocks[i] && room > 0; i += way) { near.add(blocks[i]); fill(blocks[i]); room -= blocks[i].el.offsetHeight; } };
      fill(line.b);
      const into = nodeOf(line.b, line.i).offsetTop - line.at - line.b.el.offsetTop;      // where the window begins in this block
      go(from, 1, into + body.clientHeight + NEAR);
      go(from - 1, -1, NEAR - into);
      near.add(line.b);
      for (const b of [...live]) if (!near.has(b) && !selected(b)) empty(b);
    }, line);
  }
  return {
    settle,
    add(lines) {
      for (const l of lines) {
        let b = blocks[blocks.length - 1];
        if (!b || b.lines.length >= BLOCK) {
          b = { el: el('div'), lines: [] };
          blocks.push(b);
          after.before(b.el);
        }
        b.lines.push(l);
        if (live.has(b)) b.el.append(drawn(l));
        else guess(b);
      }
    },
    set(lines) {
      for (const b of blocks) b.el.remove();
      blocks = [];
      live.clear();
      this.add(lines);
    },
    /** Takes away the blocks whose lines are all older than number n. */
    trim(n) {
      steady(() => { while (blocks.length > 1 && blocks[1].lines[0].n <= n) { const b = blocks.shift(); live.delete(b); b.el.remove(); } });
      settle();                   // whoever reads the first lines has others before them now
    },
    redraw() { for (const b of live) b.el.replaceChildren(...b.lines.map(drawn)); },
    /** After a change that gives the lines another height. The window may have it already: so the line is the one of before. */
    reflow(change = () => {}) {
      steady(() => {
        change();
        const b = [...live][0];
        if (b) high = b.el.offsetHeight / b.lines.length;
        for (const x of blocks) if (!live.has(x)) guess(x);
      }, held);
      settle();
    },
    toEnd() {
      for (let i = blocks.length - 1, room = body.clientHeight; i >= 0 && room > 0; i--) { fill(blocks[i]); room -= blocks[i].el.offsetHeight; }
      body.scrollTop = body.scrollHeight;
      settle();
    },
    /** Brings a line into the window, to its middle when it was not there. */
    show(line) {
      const b = blocks[lastAt(blocks, line.n, (x) => x.lines[0].n)];
      if (!b) return;
      fill(b);
      const i = b.lines.indexOf(line), node = nodeOf(b, i), room = body.clientHeight, at = node.offsetTop - body.scrollTop;
      settle({ b, i, at: at < 30 || at + node.offsetHeight > room - 30 ? room / 2 : at });
    },
    /** f(line, top) for every line, with its place in the text in pixels. */
    each(f) {
      for (const b of blocks) {
        const top = b.el.offsetTop, one = b.el.offsetHeight / b.lines.length;
        b.lines.forEach((l, i) => f(l, top + i * one));
      }
    },
  };
}

/* --------------------------------------------------------- the figures in the log */

/** A figure as short as it can be read: 1.983, 0.0045, 87.6k, 9.79e-6. */
export function figureText(v) {
  const a = Math.abs(v), text = a >= 1e6 || (a < 1e-3 && a > 0) ? a.toExponential(2).replace('e+', 'e') : a >= 1e4 ? +(a / 1000).toPrecision(3) + 'k' : String(+a.toPrecision(a < 1 ? 3 : 4));
  return (v < 0 ? '−' : '') + text;
}
const valueOf = (f, v) => figureText(v) + (f.unit === '%' ? '%' : '');
const nameOf = (f) => f.name + (f.unit && f.unit !== '%' ? ' ' + f.unit : '');

/** The course of a figure, as wide as its tile. */
function small(points) {
  const cols = columnsOf(points, 60), v = cols.map((c) => c.v), low = Math.min(...v), high = Math.max(...v), last = cols[cols.length - 1].i || 1;
  return h('svg', { class: 'log-small', viewBox: '0 0 100 30', preserveAspectRatio: 'none', 'aria-hidden': 'true' },
    h('path', { d: linePath(cols.map((c) => [c.i / last * 100, high > low ? 28 - (c.v - low) / (high - low) * 26 : 15])), 'vector-effect': 'non-scaling-stroke' }));
}

let chosen = null, front = null;       // the figure that is drawn large, and the one that was fetched from the list: for the next log too

/* ------------------------------------------------------------------ its clock */

/* A line tells the time by the clock of the program, and not which one that is: on this platform mostly that of Beijing, else UTC or that
 * of this computer. The job began before the line, and the line is not of tomorrow: often only one of them fits. A log that goes on
 * settles it, for the next one as well. */
const HERE = -new Date().getTimezoneOffset() / 60, ZONES = [...new Set([8, 0, HERE])], CLOCK = { 8: '北京时间', 0: 'UTC 时间' };
let learned = null;
export function zoneOf(t, { started, rest }) {
  const at = (z) => t - z * 3600, fits = ZONES.filter((z) => at(z) > (started || 0) - 120 && at(z) < now() + 90), live = fits.find((z) => now() - at(z) < 90);
  if (live !== undefined) learned = live;
  if (live !== undefined || fits.length < 2 || fits.includes(learned)) return { zone: live ?? (fits.length < 2 ? fits[0] : learned), sure: true };
  // The last thing it said is seldom far from the moment its cards stopped.
  const near = (z) => Math.abs(now() - at(z) - rest);
  return isNum(rest) ? { zone: fits.reduce((a, b) => near(b) < near(a) ? b : a), sure: true } : { zone: Math.min(...fits), sure: false };
}

/* ------------------------------------------------------------------- the view */

const SAID = { live: '实时', ended: '已结束', closed: '已断开', error: '已断开', shut: '没有打开' };

function build(host, first) {
  const { name } = first;
  let about = first;
  let id = null, next = 0, state = 'opening', since = 0, error = null, timer = 0, gone = false, levelOf = reader();
  let lines = [], follow = true, unseen = 0, wrap = true;
  let typed = '', find = '', level = null, only = false, found = [], here = -1, wait = 0;
  let notes = readout(), picked = null;      // the line that was asked for in the chart
  const count = { error: 0, warning: 0 };

  const bar = el('div', { class: 'log-bar' }), says = el('div', { class: 'log-says', hidden: true }), over = el('div', { class: 'log-over' }), view = el('i'), map = el('div', { class: 'log-map', 'aria-hidden': 'true' }, view);
  const rest = el('div', { class: 'log-line', hidden: true }, el('span', { class: 'log-n' }), el('span', { class: 'log-text' }));      // the line that is still being written
  const body = el('div', { class: 'log-body is-wrap', tabindex: '0', role: 'log', 'aria-live': 'off', 'aria-label': `${name} 的日志` }, rest);
  host.classList.add('log');
  const foot = el('p', { class: 'log-foot' });
  let past = null;                  // what is said of the log of a run that is over
  host.append(bar, says, el('div', { class: 'log-main' }, body, map, over), foot);
  const text = roll(body, rest, drawn), strip = canvas(map, marks);

  function drawn(line) {
    if (line.gap) return el('div', { class: 'log-gap' }, `中间少了 ${num(line.gap)} 行`);
    const now = here >= 0 && found[here].line === line ? found[here] : null, cell = el('span', { class: 'log-text' }), head = line.level ? '' : (HEAD.exec(line.text) || [''])[0];
    let i = head.length;
    if (head) cell.append(el('span', { class: 'log-head' }, ...marked(head, 0, now)));
    cell.append(...marked(line.text.slice(i), i, now));
    return el('div', { class: classes('log-line', line.level && 'is-' + line.level, (now || line === picked) && 'is-now') }, el('span', { class: 'log-n' }, String(line.n + 1)), cell);
  }
  /* A piece of a line, which begins at its character `from`, with what was found in it. */
  function marked(piece, from, now) {
    const out = [];
    let i = 0;
    for (const at of placesIn(piece, find)) {
      out.push(piece.slice(i, at), el('mark', { class: now && now.at === from + at ? 'is-now' : '' }, piece.slice(at, at + find.length)));
      i = at + find.length;
    }
    out.push(piece.slice(i));
    return out.filter(Boolean);
  }

  /* ---------------------------------------------------------- what is looked for */

  const seeking = () => !!(find || level), meant = (l) => !l.gap && (level ? l.level === level : placesIn(l.text, find).length > 0);
  const hits = (l) => l.gap ? [] : level ? (l.level === level ? [{ line: l, at: 0 }] : []) : placesIn(l.text, find).map((at) => ({ line: l, at }));

  /* A text or a level, not both. It begins with the last one that is not below the window: a log is read from its end. */
  function look(what, of = null) {
    clearTimeout(wait);
    picked = null;
    typed = what;
    find = what.trim().toLowerCase();
    level = of;
    found = seeking() ? lines.flatMap(hits) : [];
    const last = lowest();
    here = found.length ? Math.max(0, lastAt(found, last, (f) => f.line.n)) : -1;
    if (only) { only = seeking(); refill(); } else text.redraw();
    if (here >= 0) reveal();
    else if (follow) text.toEnd();
    all();
  }
  /* The number of the last line in the window. */
  function lowest() {
    if (follow) return Infinity;
    let n = 0;
    text.each((l, top) => { if (top < body.scrollTop + body.clientHeight) n = l.n; });
    return n;
  }
  function reveal() {
    text.show(found[here].line);
    follow = atEnd();
  }
  function step(way) {
    if (!found.length) return;
    here = (here + way + found.length) % found.length;
    text.redraw();
    reveal();
    all();
  }
  function refill() { text.set(only ? lines.filter(meant) : lines); if (follow) text.toEnd(); else text.settle(); }

  /* -------------------------------------------------------------- what comes in */

  function add(list) {
    for (const l of list) if (l.level in count) count[l.level]++;
    lines.push(...list);
    if (seeking()) {
      found.push(...list.flatMap(hits));
      if (here < 0 && found.length) here = found.length - 1;
    }
    const more = only ? list.filter(meant) : list;
    text.add(more);
    if (lines.length > KEEP + 500) trim();
    if (follow) text.toEnd();
    else unseen += more.length;
  }
  function trim() {
    for (const l of lines.splice(0, lines.length - KEEP)) if (l.level in count) count[l.level]--;
    const oldest = lines[0].n, gone = lastAt(found, oldest - 1, (f) => f.line.n) + 1;
    found.splice(0, gone);
    here = found.length ? Math.max(0, here - gone) : -1;
    text.trim(oldest);
  }
  function reset() {
    lines = []; found = []; here = -1; next = 0; unseen = 0; follow = true;
    count.error = count.warning = 0;
    levelOf = reader();
    notes = readout();
    picked = null;
    rest.hidden = true;
    text.set([]);
  }

  /* ------------------------------------------------------- the bar and the strip */

  const tool = (name, label, onclick, o = {}, sign = name) => h('button', { key: name, type: 'button', class: 'log-tool', title: label, 'aria-label': label, 'aria-pressed': o.on === undefined ? null : String(o.on), disabled: o.off, onclick }, icon(sign));

  /* The newest line: {at: when it was written, age, sure, zone}, or null when the lines do not tell it. */
  function newest() {
    const t = notes.clock(), z = t === null ? null : zoneOf(t, about);
    return z && z.zone !== undefined ? { at: t - z.zone * 3600, age: Math.max(0, now() - t + z.zone * 3600), sure: z.sure, zone: z.zone } : null;
  }
  /* A connection that stands says little: what counts is how old the last line is. */
  function standing(word) {
    const n = newest(), old = word === 'live' && n && n.age >= FRESH, stale = old && n.age >= QUIET;
    return [n && n.zone !== HERE && CLOCK[n.zone] && !seeking() ? h('span', { key: 'clock', class: 'log-clock', title: `比本机${n.zone > HERE ? '快' : '慢'} ${num(Math.abs(n.zone - HERE))} 小时。指着一行的时间，会显示本机时间` }, `日志里是${CLOCK[n.zone]}`) : null,
      h('span', { key: 'state', class: classes('log-state', 'is-' + word, stale && 'is-stale'), role: 'status', title: old ? `最后一行 ${when(n.at)}` : null }, stale ? icon('warning') : null,
        stale ? [h('b', null, `${n.sure ? '' : '至少 '}${spanSec(n.age)}没有新输出`), seeking() ? null : h('span', null, `最后一行 ${when(n.at)}`)] : old ? `最后一行 ${spanSec(n.age)}前` : SAID[word] || '')];
  }

  function all() {
    const none = !found.length, word = error ? id ? 'error' : state === 'closed' ? 'shut' : 'error' : silent() ? 'live' : state;
    render(bar, [
      search({ label: '在日志里找', value: typed, onChange: (v) => { typed = v; clearTimeout(wait); wait = setTimeout(() => look(v), 120); } }),
      LEVELS.map(([k, word, sign]) => count[k] || level === k ? h('button', { key: k, type: 'button', class: 'log-level is-' + k, 'aria-pressed': String(level === k), onclick: () => look('', level === k ? null : k) }, icon(sign), word, h('b', { class: 'tab' }, num(count[k]))) : null),
      seeking() ? h('span', { key: 'steps', class: 'log-steps' },
        h('span', { class: 'tab', role: 'status' }, none ? '没找到' : `${num(here + 1)} / ${num(found.length)}`),
        tool('up', '上一处（回车）', () => step(-1), { off: none }), tool('down', '下一处（Shift 回车）', () => step(1), { off: none }),
        tool('filter', '只看找到的行', () => { only = !only; refill(); if (here >= 0) reveal(); all(); }, { on: only, off: none })) : null,
      standing(word),
      told() ? tool('says', '进度和指标', () => { setPref('log_says', !pref('log_says', true)); all(); }, { on: pref('log_says', true) }, 'chart') : null,
      tool('wrap', '自动换行', () => { wrap = !wrap; text.reflow(() => body.classList.toggle('is-wrap', wrap)); if (follow) text.toEnd(); all(); }, { on: wrap }),
      tool('copy', only ? '复制找到的行' : '复制全部', () => { const kept = lines.filter((l) => !l.gap && (!only || meant(l))); copyText(kept.map((l) => l.text).join('\n'), `已复制 ${num(kept.length)} 行`); }, { off: !lines.length }),
      tool('save', only ? '把找到的行存成文件' : '存成文件', () => saveText('log-' + name, lines.filter((l) => !only || meant(l)).map((l) => l.gap ? `…… 中间少了 ${num(l.gap)} 行 ……` : l.text).join('\n') + '\n'), { off: !lines.length }),
    ]);
    work();
    edge();
  }

  const told = () => !!notes.way() || notes.figures().length > 0;
  /* How far the work is, and its figures. One of them is drawn large when it is asked for; a point of it leads to its line. */
  function work() {
    const way = notes.way(), list = notes.figures(), shown = pref('log_says', true) && !!(way || list.length);
    says.hidden = !shown;
    if (!shown) return;
    list.sort((a, b) => (b.name === front) - (a.name === front));
    const fit = clamp(Math.floor((host.clientWidth / unit() - (way ? 210 : 0) - 40) / TILE), 2, 7), some = list.length > fit ? list.slice(0, fit - 1) : list, one = list.find((f) => f.name === chosen);
    render(says, [
      h('div', { key: 'row', class: 'log-row' },
        way ? h('div', { key: 'way', class: 'log-way', title: way.left ? `按这份日志里每一步用的时间算，约 ${when(now() + way.left)} 走完` : null },
          h('p', { class: 'log-way-n' }, h('b', { class: 'num' }, num(Math.floor(way.done / way.total * 100))), '%', way.left ? h('span', null, '还要约 ', spanSec(way.left)) : null),
          meter(way.done / way.total, { label: '进度' }),
          h('p', null, `${way.word} ${num(way.now)}/${num(way.total)}`)) : null,
        some.map((f) => h('button', { key: f.name, type: 'button', class: 'log-fig', 'aria-pressed': String(f === one), title: `${nameOf(f)}：${f === one ? '收起' : '看大图'}`, onclick: () => { chosen = f === one ? null : f.name; all(); if (follow) text.toEnd(); } },
          h('span', { class: 'log-fig-name' }, nameOf(f)), h('b', { class: 'num' }, valueOf(f, f.last.v)), small(f.points))),
        some.length < list.length ? h('button', { key: 'more', type: 'button', id: 'log-more', class: 'log-fig is-more', 'aria-haspopup': 'dialog', onclick: (e) => togglePop('log-figures', e.currentTarget, choice, { label: '日志里的指标', align: 'end' }) }, h('b', { class: 'num' }, '+' + num(list.length - some.length)), h('span', { class: 'log-fig-name' }, '个指标')) : null),
      one ? h('div', { key: 'one', class: 'log-one' }, h(CourseChart, { label: `${nameOf(one)} 的走势`, name: nameOf(one), height: 132, points: one.points, format: (v) => valueOf(one, v), seen: inWindow(), onPick: toLine })) : null,
    ]);
  }
  /* All figures there are, for a log that prints many. */
  const choice = () => h('div', { class: 'log-choice', 'data-scroll': true }, notes.figures().map((f) => h('button', { key: f.name, type: 'button', class: 'log-choose', 'aria-pressed': String(f.name === chosen), onclick: () => { chosen = front = f.name; closePop(); all(); } },
    h('span', null, nameOf(f)), small(f.points), h('b', { class: 'tab' }, valueOf(f, f.last.v)))));
  function toLine(point) {
    const i = lastAt(lines, point.n, (l) => l.n);
    if (i < 0) return;
    if (only) { only = false; refill(); }
    picked = lines[i];
    text.redraw();
    text.show(picked);
    follow = atEnd();
    all();
  }
  /* The numbers of the first and the last line in the window. */
  function inWindow() {
    let a = null, b = null;
    text.each((l, top) => { if (top >= body.scrollTop - 10 && top < body.scrollTop + body.clientHeight) { if (a === null) a = l.n; b = l.n; } });
    return a === null ? null : [a, b];
  }
  const silent = () => !!id && !lines.length && state !== 'ended' && performance.now() - since > SILENT;
  /* What lies over the text: why there is none, or the way back to the end. */
  function edge() {
    const note = error && about.over ? '脚本自己写到 AFS 上的，去那里找' : null, word = error || (lines.length || !rest.hidden ? null : silent() ? '已连接，还没有新的输出' : state === 'ended' ? '没有输出' : state === 'opening' ? '正在接上' : null);
    render(over, [
      word ? h('div', { key: 'word', class: classes('log-word', lines.length && 'is-foot') }, h('p', null, word), note ? h('small', null, note) : null, id || state === 'opening' || about.over ? null : button('重新接上', open)) : null,
      follow || word ? null : h('button', { key: 'down', type: 'button', class: 'btn log-down', onclick: () => { follow = true; unseen = 0; text.toEnd(); edge(); body.focus({ preventScroll: true }); } }, icon('down'), unseen ? `${num(unseen)} 行新日志` : '回到最新'),
    ]);
    foot.hidden = !lines.length;
    foot.textContent = past || '任务一结束，平台就不再给日志。要留着就下载，或者让脚本同时写到 AFS';
    strip.repaint();
    place();
  }
  const scale = () => map.clientHeight / Math.max(body.scrollHeight, 1);
  function place() {
    const k = scale();
    view.style.setProperty('height', Math.max(14, body.clientHeight * k) + 'px');
    view.style.setProperty('transform', `translateY(${body.scrollTop * k}px)`);
  }
  /* What the strip marks, as y → line: the errors and warnings, and beside them what was found. */
  let spots = [new Map(), new Map()];
  function marks(ctx, W, H) {
    const k = scale(), hit = new Set(find ? found.map((f) => f.line) : []), edge = hit.size ? W / 2 : W, now = here >= 0 ? found[here].line : null;
    spots = [new Map(), new Map()];
    text.each((l, top) => {
      const y = Math.min(H - 2, Math.round(top * k));
      if (l.level === 'error' || (l.level === 'warning' && !spots[0].has(y))) spots[0].set(y, l);
      if (hit.has(l)) spots[1].set(y, l);
    });
    for (const [y, l] of spots[0]) { ctx.fillStyle = tone(l.level === 'error' ? '--crit' : '--warn'); ctx.fillRect(3, y, edge - 5, 2); }
    ctx.fillStyle = tone('--ink-3');
    for (const [y, l] of spots[1]) if (l !== now) ctx.fillRect(edge + 2, y, W - edge - 5, 1);
    ctx.fillStyle = tone('--pick');
    for (const [y, l] of spots[1]) if (l === now) ctx.fillRect(edge, y - 1, W - edge, 3);
  }

  /* ---------------------------------------------------------- what the person does */

  const atEnd = () => body.scrollHeight - body.scrollTop - body.clientHeight < 24;
  let wide = 0, tall = 0;              // the size for which the text was last laid out
  body.addEventListener('scroll', () => {
    // The drawer is just changing its width: that is not the person leaving the end, and the observer below puts the text right.
    if (body.clientWidth !== wide || body.clientHeight !== tall) return;
    text.settle();
    const end = atEnd();
    if (end !== follow) { follow = end; if (end) unseen = 0; edge(); }
    if (chosen && !says.hidden) work();
    place();
  }, { passive: true });
  bar.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || !e.target.matches('input')) return;
    e.preventDefault();
    if (typed.trim().toLowerCase() !== find) look(typed);
    else step(e.shiftKey ? 1 : -1);
  });
  const to = (y) => { body.scrollTop = clamp(y / map.clientHeight, 0, 1) * body.scrollHeight - body.clientHeight / 2; };
  map.addEventListener('pointerdown', (e) => { map.setPointerCapture(e.pointerId); hideTip(map); to(e.offsetY); });
  pointer(map, {
    move(x, y, e) {
      if (map.hasPointerCapture(e.pointerId)) { to(y); return; }
      const list = spots[spots[1].size && x > map.clientWidth / 2 ? 1 : 0], near = [...list.keys()].filter((s) => Math.abs(s - y) < 5).sort((a, b) => Math.abs(a - y) - Math.abs(b - y))[0], l = list.get(near);
      if (l) showTip(map, e.clientX, e.clientY, { title: `第 ${num(l.n + 1)} 行`, note: l.text.trim().slice(0, 160) });
      else hideTip(map);
    },
    leave: () => hideTip(map),
  });

  /* ----------------------------------------------------------------- the stream */

  async function open() {
    error = past = null;
    state = 'opening';
    all();
    try {
      const s = await post('/api/logs/open', { name });
      if (gone) { shut(s.id); return; }
      reset();
      id = s.id;
      since = performance.now();
      read();
    } catch (e) { state = 'closed'; error = about.over ? `${when(about.over)} 已经结束，平台不留结束了的日志` : e.message; all(); }
  }
  const shut = (which) => { post('/api/logs/close', { id: which }).catch(() => {}); };

  async function read() {
    let a;
    try { a = await api(address('/api/logs/read', { id, after: next })); } catch (e) {
      if (gone) return;
      if (e.status === 404) { id = null; state = 'closed'; all(); wake(); return; }      // nobody had read it for a while
      error = e.message;
      all();
      timer = setTimeout(read, 3000);
      return;
    }
    if (gone) return;
    // What was printed before this moment has no time of its own, unless the line tells it.
    const at = lines.length ? performance.now() / 1000 : null;
    const list = a.lines.map((raw, i) => { const t = raw.replace(ODD, ''); notes.add(t, a.first + i, at); return { n: a.first + i, text: t, level: levelOf(t) }; });
    if (a.partial) notes.add(a.partial.replace(ODD, ''), a.next, performance.now() / 1000, true);
    if (a.dropped && lines.length) list.unshift({ n: a.first - .5, gap: a.dropped, text: '', level: '' });
    ({ state, next } = a);
    if (state === 'ended') past = `${lines.length || !a.first ? '任务已经结束，日志' : `任务已经结束，只留了最后 ${num(list.length)} 行，`}${isNum(a.until) ? `到 ${when(a.until)} 为止` : '到此为止'}。面板关掉就没有了，要留着就下载`;
    // `closed`: a third log was opened, and this one had to make room.
    error = state === 'error' || state === 'closed' ? a.error || '读日志时出错了' : null;
    if (state === 'ended' || state === 'error' || state === 'closed') id = null;
    rest.hidden = !a.partial || only;
    rest.lastChild.textContent = (a.partial || '').replace(ODD, '');
    add(list);
    all();
    // Quickly while there is a backlog, slowly in a window that is not seen.
    if (id) timer = setTimeout(read, list.length >= 500 ? 30 : document.hidden ? 5000 : 1000);
  }

  const wake = () => { if (!document.hidden && !id && state === 'closed' && !error && !about.over) open(); };
  document.addEventListener('visibilitychange', wake);
  const size = new ResizeObserver(() => {
    const other = body.clientWidth !== wide;
    wide = body.clientWidth;
    tall = body.clientHeight;
    if (other) text.reflow();
    if (follow) text.toEnd();
    edge();
  });
  size.observe(body);
  /* The time of a line on this computer, for whoever points at it. */
  body.addEventListener('pointermove', (e) => {
    const head = e.target.closest && e.target.closest('.log-head'), c = head && clockOf(head.textContent), n = c && c.day ? newest() : null;
    if (n && n.zone !== HERE) showTip(body, e.clientX, e.clientY, { title: '本机时间 ' + when(c.t - n.zone * 3600) });
    else hideTip(body);
  });
  body.addEventListener('pointerleave', () => hideTip(body));
  shown = { seek() { const f = bar.querySelector('input'); f.focus(); f.select(); } };
  const own = shown;
  open();
  return {
    update(next) { about = next; },
    destroy() {
      gone = true;
      if (shown === own) shown = null;
      clearTimeout(timer);
      clearTimeout(wait);
      if (id) shut(id);
      document.removeEventListener('visibilitychange', wake);
      size.disconnect();
      strip.destroy();
      hideTip(map);
      hideTip(body);
    },
  };
}

export const LogView = island({ create: build });
