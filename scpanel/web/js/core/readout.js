/* What a log says about its own work. Programs that train or evaluate print the same line again and again, with a step and some
 * figures in it. From these lines come how far the work is, when it will be through, and the course of every figure.
 *
 *   const r = readout();
 *   r.add(text, n, at)      a line, its number in the log, and the second it came (null for what had been written before)
 *   r.clock()               the time the last line with a date tells, in seconds of its own clock, or null
 *   r.way()                 {word, now, total, left} or null: "step", 6013 of 9198, and the seconds to go or null
 *   r.figures()             [{name, unit, points: [{n, v, step, t}], last}]: those that say most first
 *
 * Nothing is asked for in the program: what is not found is not shown.
 */

import { isNum } from './format.js';

const NUMBER = '[-+]?(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.\\d+)?(?:[eE][-+]?\\d+)?';
const STEPS = /(^|[^\w/.-])((?:global[ _-]?)?(?:step|iter(?:ation)?|update|batch|episode|sample|example|task|question|prompt|request|round|epoch)s?)\b["']?\s*[:=#[(]?\s*(\d[\d,]*)(?![\d.]*[%\w])(?:\s*(?:\/|of)\s*(\d[\d,]*))?/gi;
// A bar of tqdm: "Training:  45%|████▌     | 450/1000 [05:00<06:06,  1.50it/s]".
const BAR = /([^|%\]\r]{0,60}?)\s*(\d{1,3})%\|[^|]*\|\s*(\d[\d.,]*)([kKMG]?)\/(\d[\d.,]*)([kKMG]?)(?:\s*\w+)?(?:\s*\[(?:[\d:]+)<([\d:]+))?/;
const PAIR = new RegExp(`(^|[^\\w/.])["']?([A-Za-z][\\w./@-]*(?: [A-Za-z][\\w./@-]*){0,3})["']?\\s*[:=]\\s*\\[*["']?(${NUMBER})([kKMG]?)\\s?(%|[A-Za-z]+/[A-Za-z]+)?(?![\\w:/]|[.-]\\w)`, 'g');
const NAMED = new RegExp(`^([A-Za-z][\\w./@-]*(?: [A-Za-z][\\w./@-]*){0,2})\\s+(${NUMBER})([kKMG]?)\\s*(%|[A-Za-z]+/[A-Za-z]+)?$`);
const RATE = new RegExp(`^(${NUMBER})([kKMG]?)\\s*([A-Za-z]+/[A-Za-z]+)$`);
const LEVEL = /^(?:(?:INFO|DEBUG|WARN(?:ING)?|ERROR|the|a|and|with|at|of|is|has|train(?:ing)? step) +)+/;
const PIECES = /\s*[|,;{}]\s*|\s+-\s+|\s{2,}|\t/;
// What counts, names or times something is no course worth looking at.
const DULL = /^(?:epochs?|time|date|eta|elapsed|remaining|took|rank|local[_ ]rank|pid|seed|port|gpus?|line|version|total|count|n|num\w*|len\w*|size|nodes?|workers?|id|\w*[_ ]?id|index|idx|device|cuda|world[_ ]size|batch[_ ]size|max\w*|min\w*|consumed\w*|consumed samples|samples|tokens|\w+ tokens|top\w*|exit\w*|code|attempt|retry|part|shard|v_num|skipped|[\w./-]*\.(?:py|sh|c|cc|cpp|h|rs|go|js|yaml|json))$/i;
const HELD_OUT = /\b(?:eval\w*|valid\w*|val|test)\b/i;
const TELLING = [/(^|[/_. ])loss|loss$/i, /reward|return|success|acc|score|win|solve|\bem\b|f1|bleu|rouge/i, /ppl|perplexity|(^|[/_. ])(?:approx_)?kl|entropy/i, /grad/i, /^(?:[\w/]*\/)?(?:lr|learning[_ ]rate)$/i, /\/(?:s|sec|it)$|throughput|speed/i];
const SIZE = { k: 1e3, K: 1e3, M: 1e6, G: 1e9 };
const MOST = 3000;                     // points that are kept of a figure: beyond that the older half is thinned out
const FEW = 5;                         // so many values make a course

const value = (text, size) => +text.replace(/,/g, '') * (SIZE[size] || 1);
/** "06:06" and "3:10:00" as seconds. */
const spanOf = (text) => text.split(':').reduce((s, x) => s * 60 + +x, 0);

/** The time a line begins with, in seconds of its own clock, as if that were UTC; `day`: whether it tells the date. */
export function clockOf(text) {
  const head = text.slice(0, 60), d = /(\d{4})[-/.](\d\d)[-/.](\d\d)[ T_](\d\d):(\d\d):(\d\d)/.exec(head);
  if (d) return { t: Date.UTC(+d[1], d[2] - 1, +d[3], +d[4], +d[5], +d[6]) / 1000, day: true };
  const c = /(?:^|[^\d:])(\d\d):(\d\d):(\d\d)(?![\d:])/.exec(head.slice(0, 32));
  return c ? { t: c[1] * 3600 + c[2] * 60 + +c[3], day: false } : null;
}

export function readout() {
  const ways = new Map(), figures = new Map();
  let days = 0, loose = null, dated = null, lines = 0;

  /* A clock without a date begins again at midnight. */
  function secondsOf(text) {
    const c = clockOf(text);
    if (!c) return null;
    if (c.day) return dated = c.t;
    if (loose !== null && c.t + days < loose - 43200) days += 86400;
    return loose = c.t + days;
  }

  function step(word, now, total, o) {
    const key = word.toLowerCase().replace(/s$/, '') + '/' + (total || '');
    let w = ways.get(key);
    if (!w) ways.set(key, w = { word, total, seen: [], again: false, steps: 0, left: null });
    const last = w.seen[w.seen.length - 1];
    if (last && now < last.now) { w.again = true; w.seen = []; }
    if (!last || now !== last.now) w.steps++;
    w.left = o.left ?? null;
    w.line = lines;
    w.seen.push({ now, done: now, t: o.t, at: o.at, n: o.n });
    if (w.seen.length > MOST) w.seen.splice(1, 1);
    return w;
  }

  function put(name, unit, v, o) {
    if (DULL.test(name) || !isFinite(v)) return;
    if (o.held) name = /eval|val|test/i.test(name) ? name : 'eval ' + name;
    const key = name.toLowerCase();
    let f = figures.get(key);
    if (!f) figures.set(key, f = { name, unit: unit || '', points: [], values: new Set(), up: 0, first: null, same: true });
    const last = f.points[f.points.length - 1];
    if (last && last.n === o.n) return;            // twice in one line: the first is meant
    if (last) {
      const d = v - last.v;
      if (d > 0) f.up++;
      if (f.first === null) f.first = d; else if (Math.abs(d - f.first) > Math.abs(f.first) * 1e-6) f.same = false;
    }
    if (f.values.size < 4) f.values.add(v);
    f.points.push({ n: o.n, v, step: o.step, t: o.t });
    if (f.points.length > MOST) f.points = f.points.filter((p, i) => i >= MOST / 2 || i % 2);
  }

  return {
    /** `open`: the line is still being written, so it says where the work is and nothing more. */
    add(text, n, at = null, open = false) {
      if (text.length > 4000) return;
      lines++;
      const t = secondsOf(text), o = { n, t, at, left: null, step: '', held: false };
      let rest = text;
      const bar = text.includes('%|') && BAR.exec(text);
      if (bar) {
        const word = bar[1].replace(/^.*[\])]\s*/, '').replace(/[:\s]+$/, '').trim();
        step(word || 'step', value(bar[3], bar[4]), value(bar[5], bar[6]), Object.assign({}, o, { left: bar[7] ? spanOf(bar[7]) : null }));
        rest = text.replace(bar[0], ' | ');
      }
      let epoch = null;                              // its number tells which one is under way, and what counts behind it how far that one is
      const within = (now, total) => { if (epoch && total) { const z = epoch.seen[epoch.seen.length - 1]; z.done = z.now - 1 + now / total; } };
      const said = bar ? [`${bar[3]}${bar[4]}/${bar[5]}${bar[6]}`] : [];
      rest = rest.replace(STEPS, (all, before, word, now, total) => {
        const v = value(now), of = total ? value(total) : null;
        if (of !== null && v > of) return all;
        // "consumed samples: 3808" goes on as well, but it is the iteration that people speak of.
        if (said.length && /^(?:sample|example|question|prompt|request|task)/i.test(word)) return before + ' | ';
        if (said.length < 2) said.push(all.slice(before.length).trim());
        const w = step(word, v, of, o);
        if (/^epoch/i.test(word)) epoch = w; else within(v, of);
        return before + ' | ';
      });
      // "[ 250/7330]" behind the epoch, as several trainers write it.
      if (!bar) rest = rest.replace(/\[\s*(\d+)\/(\d+)\]/, (all, now, total) => {
        if (+now > +total) return all;
        step('step', +now, +total, o);
        within(+now, +total);
        said.push(`${now}/${total}`);
        return ' | ';
      });
      if (epoch && /^[\W_]*$/.test(rest)) within(0, 1);        // a heading: it begins
      if (open) return;
      o.step = said.join(' ').replace(/["'{[(:=#]+/g, ' ').replace(/\s+/g, ' ').replace(/ ?\/ ?/g, '/').replace(/[,\s]+$/, '');
      rest = rest.replace(/^\W*(?:\d{2,4}[-/.]\d\d[-/.]\d\d)?[ T_]?(?:\d\d:\d\d:\d\d(?:[.,]\d+)?Z?)?\W*/, '');
      const pairs = [], loose = rest.replace(PAIR, (all, before, name, v, size, unit) => { pairs.push([name.replace(LEVEL, '').trim(), unit, value(v, size)]); return before + ' | '; });
      o.held = HELD_OUT.test(loose);
      for (const [name, unit, v] of pairs) put(name, unit, v, o);
      for (const piece of loose.split(PIECES)) {
        const p = piece.replace(/^[^\w+-]+|[\s.:]+$/g, ''), named = NAMED.exec(p), rate = !named && RATE.exec(p);
        // Words that stand before a number in a sentence are no name of a figure: there it needs a step in the line, or a neighbour.
        if (named && (pairs.length || said.length)) put(named[1], named[4], value(named[2], named[3]), o);
        else if (rate) put(rate[3], '', value(rate[1], rate[2]), o);
      }
    },

    clock: () => dated,

    /** How far the whole work is: the count with an end that never began again and has gone on for the longest time. */
    way() {
      let best = null;
      for (const w of ways.values()) {
        if (!(w.total > 1) || w.again || w.steps < 3 || lines - w.line > Math.max(400, lines / 2)) continue;
        if (!best || w.seen[w.seen.length - 1].n - w.seen[0].n > best.seen[best.seen.length - 1].n - best.seen[0].n) best = w;
      }
      if (!best) return null;
      const a = best.seen, z = a[a.length - 1], left = best.total - z.done;
      const pace = (key) => { const own = a.filter((x) => isNum(x[key])); if (own.length < 3) return null; const s = own[0], e = own[own.length - 1]; return e.done > s.done && e[key] - s[key] >= 5 ? (e[key] - s[key]) / (e.done - s.done) : null; };
      const each = pace('t') ?? pace('at');
      return { word: best.word, now: z.now, done: z.done, total: best.total, left: !left ? 0 : each !== null ? each * left : best.left };
    },

    /** The figures with a course. What only counts on, by the same amount each time, is left out. */
    figures() {
      const rank = (f) => { const i = TELLING.findIndex((r) => r.test(f.name)); return (i < 0 ? TELLING.length : i) + (/^eval /.test(f.name) ? 0.5 : 0); };
      return [...figures.values()].filter((f) => f.points.length >= FEW && f.values.size > 2 && !(f.same && f.up === f.points.length - 1))
        .sort((a, b) => rank(a) - rank(b) || b.points.length - a.points.length)
        .map((f) => ({ name: f.name, unit: f.unit, points: f.points, last: f.points[f.points.length - 1] }));
    },
  };
}
