/* 成员: everybody on one time axis. Who holds the cards and who held them, whom a wave hit, where I stand; beside it one member closely. */

import { classes, h, memo } from '../core/dom.js';
import { after } from '../core/app.js';
import { cards } from '../core/cards.js';
import { state, use } from '../core/data.js';
import { brief, clamp, clock, isNum, join, median, midnight, monthDay, now, num, pct, pctText, quotaText, signed, spanSec, sum, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { clusterShort, isDebug, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { asked, waiting } from '../core/queue.js';
import { range, setRange } from '../core/range.js';
import { hashFor, route, setArgs } from '../core/router.js';
import { isQueued, isRunning, isSlice, keyOf, rowsOf, titleOf, upToDate } from '../core/runs.js';
import { partial, saidAbove } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { told } from '../charts/core.js';
import { endName, outcomeOf } from '../charts/lanes.js';
import { levels } from '../charts/levels.js';
import { Alone, people } from '../charts/people.js';
import { empty, longName, pending, phase, since, swatch, TAKEN, WHERE } from '../parts/bits.js';
import { cardTip, requestTip } from '../parts/cards.js';
import { seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';

const HOUR = 3600, WEEK = 168, RANGES = [[24, '24 小时'], [72, '3 天'], [WEEK, '7 天']], HOURS = RANGES.map((r) => r[0]), REST = '别人', ALL = '所有人', NOBODY = '?';
const SAME = 0.05;               // a change below this is none, as on 用量

/** The span that was chosen, or that a link asks for. */
const chosen = () => range('members_hours', 24, HOURS);
export function tools() {
  return seg({ label: '看多久', value: chosen(), options: RANGES, onChange: (v) => setRange('members_hours', v) });
}

/* ------------------------------------------------------------- the last days */

/** A moment so many days earlier, at the same time by the clock. */
const daysBack = (t, n) => { const d = new Date(t * 1000); return d.setDate(d.getDate() - n) / 1000; };
/** What is counted (from `start`), and the time before it, just as long, that it is compared with (`back` to `until`). A week are seven days of the
 *  calendar and today is the last of them, as on 用量, so that both pages have the same sums; what is shorter goes back from now. */
const spanned = (hours, to) => hours < WEEK ? { start: to - hours * HOUR, back: to - 2 * hours * HOUR, until: to - hours * HOUR }
  : { start: midnight(daysBack(to, 6)), back: midnight(daysBack(to, 13)), until: daysBack(to, 7) };

/** The card hours a run had between two moments. */
const held = (r, t0, t1, to) => isNum(r.started) ? (r.gpus || 0) * Math.max(0, Math.min(r.ended ?? to, t1) - Math.max(r.started, t0)) / HOUR : 0;
/** What some runs come to: the card hours of the range and of the time before it, and how many cards they held when. */
function counted(runs, { from, back, until, to }) {
  const inside = runs.filter((r) => isNum(r.started) && r.started < to && (r.ended ?? to) > from);
  return { hours: sum(inside, (r) => held(r, from, to, to)), before: sum(runs, (r) => held(r, back, until, to)),
    course: levels(inside.map((r) => ({ from: Math.max(r.started, from), until: isNum(r.ended) && r.ended < to ? r.ended : null, gpus: r.gpus || 0, part: 0 })), [0]) };
}
/** The latest wave of a list on this cluster at this moment. */
const waveAt = (list, cluster, t) => list.find((v) => v.cluster === cluster && t >= v.t && t <= v.t_end);

const made = new WeakMap();
/**
 * What the runs say about everybody, once per answer. An answer goes back twice the range, so that there is something to compare with:
 * {hours, from, to, start, back, until, late, waves, past: the card hours of the time before, null where not all of it is known,
 *  by: user → {runs, hours, before, course, lost: Map(wave → cards)}}. What is counted begins with the record: later than the range (`late`) when the
 * panel is new, or when there were too many runs to send. `only`: the one member to be told of; the snapshot has the runs of the others also when
 * they are hidden. `want`: the range that was asked for, null while the answer is one of another range; with a short record the answer goes back less.
 */
function history(a, known, only, want) {
  let m = made.get(a);
  if (m && m.known === known && m.only === only && (!want || m.hours === want)) return m;
  const rows = only === null ? rowsOf(a) : rowsOf(a).filter((r) => r.user === only), to = a.to || a.now, hours = want || nearest((to - a.from) / HOUR / 2), { start, back, until } = spanned(hours, to);
  const first = Math.max(a.from, known, a.truncated ? rows.reduce((t, r) => Math.min(t, r.created), to) : 0), from = clamp(first, start, to - HOUR), by = new Map(), runs = new Map();
  // Whose a run is, is not always known; the snapshot calls that person ?.
  for (const r of rows) { const who = r.user || NOBODY; (runs.get(who) || runs.set(who, []).get(who)).push(r); }
  const told = a.waves.filter((w) => w.t > from), waves = wavesOf(told, true);
  for (const [user, list] of runs) {
    const x = Object.assign({ runs: list, lost: new Map() }, counted(list, { from, back, until, to }));
    for (const r of list) {
      const w = r.reclaimed && isNum(r.ended) && waveAt(told, r.cluster, r.ended), v = w && waveAt(waves, w.cluster, w.t);
      if (v) x.lost.set(v, (x.lost.get(v) || 0) + (r.gpus || 0));
    }
    by.set(user, x);
  }
  // The oldest record moves on while the answer is on its way; a fiftieth of the range is not missed.
  const whole = first <= back + hours * HOUR / 50;
  m = { known, only, hours, from, to, start, back, until, by, waves, late: from > start + HOUR / 2, past: whole ? sum([...by.values()], (x) => x.before) : null };
  made.set(a, m);
  return m;
}
const NOTHING = levels([], [0]), NO_WAVES = [];
/** Equal pieces of a course as runs, so that several courses can be added up. */
const pieces = (course, part) => course.times.map((t, i) => ({ from: t, until: course.times[i + 1] ?? null, gpus: course.all[i], part }));
const peakOf = (course) => ({ n: course.most, t: course.times[course.all.indexOf(course.most)] });

/** With the others hidden the backend only tells what the whole workspace has: that less mine is everybody else, as one more member. */
function withRest(m, { all, mine }) {
  const own = new Map(mine.t.map((t, i) => [t, sum(mine.groups, (g) => g.values[i])]));
  let last = 0;
  const steps = all.t.map((t, i) => { last = own.get(t) ?? last; return { started: t, ended: all.t[i + 1] ?? null, gpus: Math.max(0, sum(all.groups, (g) => g.values[i]) - last) }; }), x = { runs: null, lost: null, ...counted(steps, m) };
  return { ...m, by: new Map(m.by).set(REST, x), past: isNum(m.past) ? m.past + x.before : null };
}

/* ------------------------------------------------------------------ the rows */

/** How long some cards are held already: half of them at least as long as `ran`, one as long as `longest`. A card nobody knows the start
 *  of counts as the youngest, and then the longest is not known either. Null where too few are known. */
function agesOf(list) {
  const t = now(), ages = list.filter((b) => isNum(b.t)).map((b) => t - b.t).sort((a, b) => b - a), all = ages.length === list.length;
  return { ran: all ? median(ages) : ages[Math.ceil(list.length / 2) - 1] ?? null, longest: all && ages.length ? ages[0] : null };
}
/** Every member with the cards of the moment, and the course and the card hours of the range. */
function rowsNow(m, hours) {
  const s = state.snap, mineNow = cards(6).list, me = s.config.user_name;
  return memo('members.rows', [s, m, hours, mineNow], () => {
    const out = new Map(), jobs = new Map();
    for (const j of s.jobs || []) if (!j.mine) (jobs.get(j.user) || jobs.set(j.user, []).get(j.user)).push(j);
    const add = (key, u, x, own) => {
      // The others together have a source of their own for what was, and it can be missing while the runs are there.
      const course = x ? x.course : m ? NOTHING : null, peak = course && course.most ? peakOf(course) : null, dark = own.rest && !x;
      out.set(key, Object.assign({ key, name: key === me ? '我' : key === NOBODY ? '不知道是谁' : key, mine: key === me, running: 0, queued: 0, slices: 0, cards: [], queue: [], of: u, course, peak, runs: x ? x.runs : null, lost: x ? x.lost : null,
        hours: x ? x.hours : dark ? null : m ? 0 : hours === 24 ? u ? u.gpu_hours_24h : 0 : null, before: x ? x.before : 0, most: m && !dark ? Math.max(peak ? peak.n : 0, own.running || 0) : null }, own, agesOf(own.cards || [])));
    };
    for (const u of s.users || []) add(u.user, u, m && m.by.get(u.user), u.mine ? myCards(u, mineNow) : theirCards(u, jobs.get(u.user) || []));
    // Whoever had cards within the range, but neither now nor in the last day.
    if (m) for (const [user, x] of m.by) if (!out.has(user)) add(user, null, x, {});
    // I am always there, also before my first run.
    if (me && !out.has(me)) add(me, null, null, {});
    if (s.config.show_other_users === false) {
      const w = s.summary.ws, own = out.get(me) || { running: 0, queued: 0 };
      add(REST, null, m && m.by.get(REST), Object.assign({ rest: true }, theirCards({ running_gpus: Math.max(0, w.running_gpus - own.running), queued_gpus: Math.max(0, w.queued_gpus - own.queued) }, [])));
    }
    // There is no share as long as the hours of one of them are not known.
    const list = [...out.values()].filter((r) => r.mine || r.rest || involved(r)), all = list.every((r) => isNum(r.hours)) ? sum(list, (r) => r.hours) : null;
    for (const r of list) {
      r.share = isNum(all) ? (all ? r.hours / all * 100 : 0) : null;
      r.moved = m && isNum(m.past) ? movedOf(r) : null;
      r.said = `${[r.name, `在用 ${num(r.running)} 张`, ranText(r)].filter(Boolean).join('，')}${waits(r) ? `，在排队 ${askedOf(r)}` : ''}${isNum(r.hours) ? `，${num(r.hours)} 卡时` : ''}${isNum(r.share) ? `，占 ${pctText(r.share)}` : ''}`;
    }
    return list;
  });
}
/** How many times as many card hours as in the time before; null when there were none. */
const grown = ({ hours, before }) => isNum(hours) && before >= 0.5 ? hours / before : null, times = (k) => num(k, k < 9.95 ? 1 : 0) + ' 倍';
/** That in the words of 用量: in a column that has the time before in its head, and in a sentence. */
const movedOf = (r) => { const k = grown(r), same = k !== null && Math.abs(k - 1) < SAME; return isNum(r.hours) ? h('span', { class: same || k === null ? 'is-same' : null }, k === null ? '之前没有' : same ? '差不多' : k >= 3 ? times(k) : signed((k - 1) * 100) + '%') : null; };
const against = (k, name) => k >= 3 ? `是${name}的 ${times(k)}` : Math.abs(k - 1) < SAME ? `和${name}差不多` : `比${name}${k > 1 ? '多' : '少'} ${num(Math.abs(k - 1) * 100)}%`;

const byAge = (a, b) => (a.t ?? Infinity) - (b.t ?? Infinity) || (a.key < b.key ? -1 : 1);
/** One entry per card, and one per card or slice that is waited for, the oldest first: {key, t: since when, cluster, name, job}. A run that needs no
 *  card has none. */
function myCards(u, list) {
  const own = list.map((x) => ({ key: x.key, t: x.started, cluster: x.cluster, name: x.clusterName, job: x.of, card: x })), asks = waiting(), { cards: queued, slices } = asked(asks);
  const queue = asks.flatMap((q) => Array.from({ length: q.cards || q.slices }, (_, i) => ({ key: q.key + '/' + i, t: q.of.created, cluster: q.cluster, name: q.of.cluster_display, job: q.of, slice: !q.cards, request: q })));
  return { cards: own.sort(byAge), queue: queue.sort(byAge), running: Math.max(u.running_gpus, own.length), queued, slices };
}
/** The jobs say where the cards of another member are; without them there is still the number. */
function theirCards(u, jobs) {
  const cell = (j, i, at) => ({ key: keyOf(j) + '/' + i, t: j[at], cluster: j.cluster, name: j.cluster_display, job: j });
  const each = (list, n, at) => {
    const out = list.flatMap((j) => Array.from({ length: j.gpus || 0 }, (_, i) => cell(j, i, at))).sort(byAge);
    for (let i = out.length; i < n; i++) out.push({ key: '#' + i });
    return out;
  };
  const own = each(jobs.filter(isRunning), u.running_gpus, 'started'), queue = each(jobs.filter(isQueued), u.queued_gpus, 'created'), slices = jobs.filter((j) => isQueued(j) && isSlice(j));
  return { cards: own, queue: [...queue, ...slices.map((j) => ({ ...cell(j, 0, 'created'), slice: true }))], running: own.length, queued: queue.length, slices: slices.length };
}
/** What someone waits for: "24 张和 1 份 MIG". */
const waits = (r) => r.queued > 0 || r.slices > 0, askedOf = (r) => asked([{ cards: r.queued, slices: r.slices }]).text;

const SORTS = ['share', 'hours', 'running', 'ran', 'queued'];
const sorted = (rows, by) => memo('members.sorted', [rows, by], () => rows.slice().sort((a, b) => (b[by] || 0) - (a[by] || 0) || (b.hours || 0) - (a.hours || 0) || b.running - a.running || (a.key < b.key ? -1 : 1)));

/** Everybody together: mine at the bottom, above it whoever has a tenth of it or more, then the rest as one. */
function together(rows, m) {
  const w = state.snap.summary.ws, me = rows.find((r) => r.mine), others = rows.filter((r) => !r.mine).sort((a, b) => b.hours - a.hours), named = others.filter((r) => r.share >= 10 || r.rest).slice(0, 2), left = others.filter((r) => !named.includes(r) && r.hours > 0);
  const parts = [me && me.hours > 0 && { id: me.key, name: '我', color: '--ink' }, ...named.map((r, i) => ({ id: r.key, name: r.name, color: ['--px', '--ink-4'][i] })),
    left.length && { id: REST, name: left.length > 1 ? `另外 ${num(left.length)} 人` : left[0].name, color: '--strip' }].filter(Boolean);
  const ids = parts.map((p) => p.id), rest = rows.find((r) => r.rest), partOf = (r) => ids.includes(r.key) ? r.key : REST;
  // A week of runs takes a while to add up, and the sum stays the same until they are asked for again.
  const course = memo('members.course', [m, rest && rest.course, ids.join()], () => levels(rows.flatMap((r) => pieces(r.course, partOf(r))), ids)), total = { hours: sum(rows, (r) => r.hours), before: m.past };
  for (const p of parts) p.now = sum(rows.filter((r) => partOf(r) === p.id), (r) => r.running);
  return { name: ALL, parts, course, peak: peakOf(course), ...total, moved: isNum(m.past) ? movedOf(total) : null, ...agesOf(rows.flatMap((r) => r.cards)), running: w.running_gpus, queued: w.queued_gpus, slices: sum(rows, (r) => r.slices) };
}

/* ------------------------------------------------------------------ the page */

/** Has had cards within the range, has some now or waits for some. */
const involved = (r) => r.hours > 0 || r.running > 0 || waits(r);
const nearest = (n) => HOURS.slice().sort((x, y) => Math.abs(x - n) - Math.abs(y - n))[0];
const spanOf = (hours) => RANGES.find((r) => r[0] === hours)[1], earlier = (hours) => '前 ' + spanOf(hours);
/** The span the figures cover, in words: how long it is, or when it begins. */
const covered = (hours, m) => m && m.late ? `${when(m.from)} 起` : m && hours === WEEK ? `${monthDay(m.start)} 起` : `近 ${spanOf(hours)}`;
/** Which days the time before is, for tooltips. */
const datesOf = (m) => m.hours < WEEK ? `${earlier(m.hours)}是 ${when(m.back)} 到 ${when(m.until)}` : `${earlier(m.hours)}是 ${monthDay(m.back)} 到 ${monthDay(m.until)}，最后一天也只算到 ${clock(m.until)}`;

export function view() {
  const s = state.snap, want = chosen(), slow = { every: want > 24 ? 300 : 60, follow: want <= 24 }, hidden = s.config.show_other_users === false;
  const a = use('/api/runs', { hours: 2 * want, scope: 'all' }, Object.assign({ slot: 'members.runs' }, slow)), all = hidden ? totals(2 * want, slow) : null;
  // While another range loads, the page goes on saying what the last answer covers.
  const known = a.data ? history(upToDate(a.data, s), s.sources.jobs_recent.coverage_from || 0, hidden ? s.config.user_name : null, a.old ? null : want) : null, m = known && all && all.series ? memo('members.rest', [known, all.series], () => withRest(known, all.series)) : known;
  const hours = m ? m.hours : want, by = pref('members_sort', 'share', SORTS), list = sorted(rowsNow(m, hours), by);
  if ((!m && !a.error) || (all && all.wait)) return [h('section', { key: 'wait', class: 'panel is-lead mem-wait' }, pending({}, 420)), h('section', { key: 'one', class: 'panel' })];
  if (!list.some(involved)) return h('section', { class: 'panel is-lead mem-none' }, empty(`近 ${spanOf(hours)}没有人用卡`, { icon: 'members' }));
  // I am the one that is looked at closely, until somebody else is picked.
  const single = list.filter((r) => !r.rest), me = list.find((r) => r.mine), home = me || single[0], who = route.args.user;
  // Somebody who has had no card in this time is said to have had none, where that is known.
  const one = single.find((r) => r.key === who) || (who && m && !hidden ? { key: who, name: who, running: 0, queued: 0, slices: 0, hours: 0, cards: [], queue: [], runs: null, peak: null } : home);
  // Who was picked on another page is let go by going back to that page.
  if (one !== home) undoes(() => route.came ? window.history.back() : setArgs({ user: null }));
  return [everybody(list, me, one, home, by, hours, m, a), one ? member(one, home, hours, m, a.old) : null];
}
/** The cards of the whole workspace and mine at the same moments, when the members are not shown one by one. */
function totals(hours, slow) {
  const both = ['all', 'mine'].map((scope) => use('/api/series', { hours, by: 'cluster', scope }, Object.assign({ slot: 'members.' + scope }, slow))), [all, mine] = both.map((x) => x.data);
  return { series: all && mine ? memo('members.totals', [all, mine], () => ({ all, mine })) : null, wait: both.some((x) => !x.data && !x.error) };
}

/** What the figures lack, in one line; nothing when the strip above the page or the caption says it already. */
const missing = (hours, m, a, list) => m ? list.some((r) => !isNum(r.hours)) ? '读不到别人的历史' : m.late ? null : partial(hours) : saidAbove(a.error.message) ? null : '读不到历史，只有现在的卡';

function everybody(list, me, one, home, by, hours, m, a) {
  const past = m && isNum(m.past), whole = m && list.length > 1 && isNum(list[0].share) ? memo('members.whole', [list, m], () => together(list, m)) : null, t1 = m ? m.to : now(), why = missing(hours, m, a, list);
  return panel({ id: 'members', class: 'is-lead mem-main', name: '成员', label: '每个成员的卡', start: lead(list, me, hours, m),
    table: () => ({ head: ['成员', { text: '占比（%）', num: true, digits: 1 }, { text: '卡时', num: true, digits: 1 }, past ? { text: earlier(hours) + '卡时', num: true, digits: 1 } : null, { text: '最多', num: true }, { text: '在用', num: true }, { text: '一半跑了（小时）', num: true, digits: 1 }, { text: '最久（小时）', num: true, digits: 1 }, { text: '在排队', num: true }, ...(m ? Object.keys(ENDED).map((k) => ({ text: endName(k), num: true })) : [])].filter(Boolean),
      rows: list.map((r) => [r.mine ? r.key : r.name, r.share, r.hours, ...(past ? [r.before] : []), r.most, r.running, r.ran === null ? null : r.ran / HOUR, r.longest === null ? null : r.longest / HOUR, r.queued, ...(m ? endsOf(r, m) : [])]) }),
  }, why ? h('p', { key: 'why', class: 'mem-why' }, icon('warning'), why) : null,
  people({ label: '每个成员一行，左边是用过的卡，右边是现在的卡', past: !!m, old: a.old, from: m ? m.from : t1 - hours * HOUR, to: t1, waves: m ? m.waves : NO_WAVES, onWave: openWave, rows: list, whole, before: past ? { text: '比' + earlier(hours), note: datesOf(m) } : null, by, onSort: (v) => setPref('members_sort', v),
    current: one ? one.key : null, onPick: (key) => setArgs({ user: key === home.key || key === one.key ? null : key }), tip: (at) => tipOf(at, list, whole, hours, m) }));
}

/** Where I stand in one figure and how that changed, how many are here, and how often cards were taken back. */
function lead(list, me, hours, m) {
  const w = state.snap.summary.ws, alone = list.length === 1, hidden = alone || list.some((r) => r.rest), mine = me && me.hours > 0 && isNum(me.share), span = covered(hours, m), k = mine && m && isNum(m.past) ? grown(me) : null, before = earlier(hours);
  const fact = (key, value, text, more) => h('div', Object.assign({ key, class: 'fact' }, more), h('b', { class: 'num' }, value), h('span', null, text)), sign = h('i', null, '%');
  const [big, small, noun] = !mine ? [num(w.running_gpus), ALL + '现在', '张卡在用'] : alone ? [num(me.hours), `${span}只有我用过卡`, '卡时'] : [[pct(me.share), sign], `${span}的 ${num(sum(list, (r) => r.hours))} 卡时里`, `${num(me.hours)} 卡时是我的`];
  const here = list.filter((r) => r.running).length, had = list.filter((r) => r.hours > 0).length;
  return h('div', { class: 'lead' }, h('b', { class: 'big num' }, big), h('div', { class: 'lead-cap' }, h('small', null, small), noun,
    k ? h('span', told(() => ({ title: against(k, before), note: datesOf(m), rows: [{ name: before + '我的', value: num(me.before) + ' 卡时' }, alone ? null : { name: '那时占' + ALL + '的', value: pctText(me.before / m.past * 100) }] })), against(k, before)) : null),
    hidden ? null : fact('people', num(here), ['人在用卡', had > here ? also(`，${num(had)} 人用过`) : null]), m && m.waves.length ? wavesFact(m.waves) : null);
}
/** What a narrow plate leaves out: the rows and the flags say it as well. */
const also = (text) => h('span', { class: 'mem-also' }, text);
/** How many waves there were and how large the largest was; pressed it opens that one. */
function wavesFact(waves) {
  const top = waves.reduce((a, b) => b.n > a.n ? b : a);
  return h('button', Object.assign({ key: 'waves', type: 'button', class: 'fact is-waves', onclick: () => openWave(top) }, told(() => waveTip(top))), h('b', { class: 'num' }, num(waves.length)),
    h('span', null, '次回收潮', also(`，${waves.length > 1 ? '最大一次' : ''}收回 ${num(top.n)} 张`)));
}

/* ------------------------------------------------------------------ what is said about a mark */

const cardsText = (n) => num(n) + ' 张', layered = (p) => ({ name: p.name, color: `var(${p.color})`, shape: 'stack' });
/** Since when somebody holds cards: "一半跑了 4.8 小时以上，最久 13 小时". */
const ranText = (r) => r.ran === null ? null : r.longest === null ? `一半跑了 ${spanSec(r.ran)}以上` : spanSec(r.ran) === spanSec(r.longest) ? `跑了 ${spanSec(r.ran)}` : `一半跑了 ${spanSec(r.ran)}以上，最久 ${spanSec(r.longest)}`;
function tipOf({ row, whole: all, t, wave, card, request }, list, whole, hours, m) {
  const r = row || whole;
  if (wave) return hitTip(wave, row, list);
  if (all) { const at = whole.course.at(t); return { title: when(t), at: t, rows: [...whole.parts.map((p, i) => ({ ...layered(p), value: cardsText(at[i]) })).reverse(), { name: '合计', value: cardsText(sum(at)) }, { name: '在用卡的人', value: num(list.filter((x) => x.course.total(t) > 0).length) }] }; }
  if (isNum(t) && isNum(r.hours)) { const n = r.course.total(t), of = whole ? whole.course.total(t) : n; return { title: `${r.name}，${when(t)}`, at: t, rows: [{ name: '在用', value: cardsText(n) }, of ? { name: `占 ${cardsText(of)}里的`, value: pctText(n / of * 100) } : null] }; }
  const b = card || request;
  if (b && b.card) return cardTip(b.card);
  if (b && b.request) return requestTip(b.request);
  if (b && b.job) return { title: titleOf(b.job), note: [r.name, clusterShort(b.name || b.cluster), quotaText(b.job.quota)].join(' · '), rows: [{ name: card ? '已跑' : '已经等了', value: spanSec(now() - b.t) }] };
  if (b) return { title: `${r.name} ${card ? '在用的卡' : '在排队的请求'}`, rows: [{ name: '一共', value: card ? cardsText(r.running) : askedOf(r) }] };
  const e = m && r.runs ? endings(r, m) : null, ends = e ? Object.keys(ENDED).filter((k) => e.count[k]) : [];
  return { title: r.mine ? `我（${r.key}）` : r.name, note: r.rest ? '设置里关了“显示其他成员”，所以合成一行' : ranText(r), rows: [{ name: '在用', value: cardsText(r.running) }, waits(r) ? { name: '在排队', value: askedOf(r) } : null,
    r.peak ? { name: `最多，${when(r.peak.t)}`, value: cardsText(r.peak.n) } : null, isNum(r.hours) ? { name: covered(hours, m), value: brief(r.hours) + ' 卡时' } : null,
    isNum(r.share) ? { name: '占全部卡时', value: pctText(r.share) } : null, m && isNum(m.past) ? { name: earlier(hours), value: num(r.before) + ' 卡时' } : null,
    ...ends.map((k) => ({ name: endName(k), value: num(e.count[k]) + ' 个', dim: true }))] };
}
/** A wave, and whom it hit most; the row that is pointed at comes first. Only the flags themselves open its list. */
function hitTip(v, own, list) {
  const hit = list.filter((r) => r.lost && r.lost.has(v)).map((r) => ({ r, n: r.lost.get(v) })).sort((a, b) => (b.r === own) - (a.r === own) || b.n - a.n), shown = hit.slice(0, 5), left = v.n - sum(shown, (x) => x.n), more = hit.length - shown.length;
  return Object.assign(waveTip(v, own ? '' : undefined), { rows: [...shown.map(({ r, n }) => ({ name: r.name, color: r.mine ? 'var(--ink)' : 'var(--px)', value: '−' + num(n) })), left > 0 ? { name: more ? `另外 ${num(more)} 人` : REST, value: '−' + num(left) } : null] });
}

/* ---------------------------------------------------------------- one member */

const FEW = 5;                   // runs that are listed by name, each with its line
const QUICK = 300, AGAIN = 3;    // seconds after its start, and how many times in a row: then a run fails by itself
const SPANS = [[3, '3 小时'], [6, '6 小时'], [12, '12 小时'], [24, '24 小时'], [48, '2 天'], [96, '4 天'], [168, '7 天'], [336, '14 天'], [720, '30 天']];

/** The button that lets go of a member goes with it: who came to it by the keys goes on at the row that is shown now. */
function letGo(e) {
  const keys = e.currentTarget.matches(':focus-visible');
  setArgs({ user: null });
  if (keys) after(() => { const row = document.querySelector('.member[aria-pressed="true"]'); if (row) row.focus(); });
}

/** The runs of a member on 任务, over the same time. */
const jobsOf = (r, hours, more) => hashFor('jobs', Object.assign({ user: r.mine ? null : r.key, hours }, more));

function member(r, home, hours, m, old) {
  return memo('members.one', [r, m, hours, old, r.key === home.key, Math.floor(now() / 30)], () => {
    const e = m ? memo('members.ends', [r.runs, m], () => endings(r, m)) : null, runs = runsOf(r), queue = requestsOf(r);
    // One list goes on for as long as there is height: what ended last, else the longer one of what runs and what waits.
    const free = e && e.list.length ? 'ends' : runs && runs.length > queue.length ? 'holds' : 'asks';
    return h('section', { key: 'one', id: 'panel-one', class: 'panel mem-one', 'aria-label': r.name },
      h('header', { class: 'mem-name' }, h('h3', null, longName(r.name)), r.mine ? h('span', { class: 'mono dim' }, r.key) : null,
        h('a', { class: 'mem-more', href: jobsOf(r, hours) }, '任务', icon('right')), r.key === home.key ? null : h('button', { type: 'button', class: 'mem-shut', 'aria-label': `不再看 ${r.name}`, title: home.mine ? '回到我' : null, onclick: letGo }, icon('close'))),
      involved(r) || (e && e.list.length) ? h('div', { class: 'mem-body', 'data-scroll': true }, r.peak ? alone(r, hours, m, old) : null, holds(r, runs, hours, free === 'holds'), waits(r) ? asks(r, queue, hours, free === 'asks') : null, e ? ended(r, e, hours, m) : null)
        : empty(join(covered(hours, m), r.name, '没有用过卡'), { icon: 'members', note: r.mine ? '交了任务以后，我的卡和排队在这里' : null, action: r.mine ? WHERE : null }));
  });
}

const bold = (text) => h('b', null, text);
const part = (key, title, note, ...content) => h('div', { key, class: 'mem-part is-' + key }, h('h4', null, bold(title), note ? h('span', null, note) : null), content);
const say = (text) => h('p', { class: 'mem-say' }, text);
/** Runs by their names; a `free` list gets as high as the plate allows, and fades out at its end. */
const names = (list, line, free, kind) => h('ul', { key: 'names', class: classes('mem-list', kind, free && 'is-free') }, list.map(line));
/** A run in a list: its sign, its name and how long; under it where it is, or nothing. */
const line = (j, sign, last, under) => h('li', { key: keyOf(j) }, h('button', { type: 'button', onclick: (e) => openRun(j, e.currentTarget) }, sign, h('b', null, longName(titleOf(j))), last, under ? h('small', null, under) : null));
const signOf = (r, j, hollow) => swatch(r.mine ? project(j.project).color : hollow ? 'var(--ink-3)' : 'var(--px)', hollow);
/** Where a run is and what it has there, two things beside each other. */
const placeOf = (j) => [h('span', null, clusterShort(j.cluster_display || j.cluster)), h('span', null, j.gpus ? cardsText(j.gpus) : num(j.mig || 1) + ' 份')];
const lasts = (word, sec) => h('span', { class: 'tab' }, word + spanSec(sec));

/** What was: the course of the range, as high as the plate has room. */
const alone = (r, hours, m, old) => part('past', covered(hours, m), ['最多 ', bold(cardsText(r.peak.n)), '，', when(r.peak.t)],
  h(Alone, { class: classes(old && 'is-old'), label: `${r.name} ${covered(hours, m)}在用的卡，最多 ${num(r.peak.n)} 张`, row: r, from: m.from, to: m.to, tip: (t) => ({ title: when(t), at: t, rows: [{ name: '在用', value: cardsText(r.course.total(t)) }] }) }));

/** The clusters of a member with the cards there and those that are waited for; empty when only the numbers are known. */
function clustersOf(r) {
  const by = new Map(), at = (b) => by.get(b.cluster) || by.set(b.cluster, { id: b.cluster, name: clusterShort(b.cluster), full: b.name || b.cluster, held: 0, asked: 0 }).get(b.cluster);
  for (const b of r.cards) if (b.cluster) at(b).held++;
  for (const b of r.queue) if (b.cluster) at(b).asked++;
  return [...by.values()].sort((x, y) => isDebug(x.id) - isDebug(y.id) || (x.id < y.id ? -1 : 1));
}
/** What runs, one entry per run, the longest held first; null when there are cards nobody knows the run of. */
const runsOf = (r) => r.cards.every((b) => b.job) ? [...new Map(r.cards.map((b) => [keyOf(b.job), { j: b.job, t: b.t }])).values()] : null;
/** What waits, the longest first. */
const requestsOf = (r) => [...new Map(r.queue.filter((b) => b.job).map((b) => [keyOf(b.job), b.job])).values()].sort((a, b) => a.created - b.created);

/** Where the cards are and how long they are held already. */
function holds(r, runs, hours, free) {
  const list = clustersOf(r);
  if (!r.running && !list.length) return part('holds', '现在', null, say('没有卡在用'));
  if (!list.length) return part('holds', '现在', null, say(cardsText(r.running) + '在用'));
  if (runs && runs.length && runs.length <= FEW) return part('holds', '现在在跑的卡', null, byName(r, runs, now()));
  return part('holds', '现在', !r.running ? '没有卡在用' : r.ran === null ? null : ['一半的卡跑了 ', bold(spanSec(r.ran)), '以上'], byCluster(r, list, hours),
    free && runs ? names(runs.slice(0, 60), ({ j, t: from }) => line(j, signOf(r, j), lasts('', now() - from)), true) : null);
}
const width = (share) => ({ width: clamp(share * 100, 1.5, 100).toFixed(1) + '%' });
/** A few runs, each by its name with a line from its start to the present. The axis goes back to the oldest one. */
function byName(r, runs, t) {
  const oldest = (t - runs[0].t) / HOUR, [span, text] = SPANS.find((x) => x[0] >= oldest) || SPANS[SPANS.length - 1];
  return [names(runs, ({ j, t: from }) => line(j, signOf(r, j), lasts('跑了 ', t - from), [placeOf(j), h('i', { style: width((t - from) / HOUR / span) })]), false, classes('is-few', r.mine && 'is-mine')),
    h('p', { key: 'axis', class: 'mem-axis' }, h('span', null, text + '前'), h('span', null, '现在'))];
}
/** Many cards by where they are, solid what runs and hollow what waits, all on one scale. */
function byCluster(r, list, hours) {
  const most = Math.max(...list.map((c) => c.held + c.asked));
  return h('ul', { key: 'where', class: classes('mem-where', r.mine && 'is-mine') }, list.map((c) => h('li', { key: c.id }, h('a', { href: hashFor('clusters', { cluster: c.id, hours }), title: c.full }, c.name),
    h('span', { class: 'mem-bar' }, c.held ? h('i', { style: width(c.held / most) }) : null, c.asked ? h('i', { class: 'is-hollow', style: width(c.asked / most) }) : null), h('b', null, num(c.held)), h('span', null, c.asked ? [h('i', { class: 'hole-key' }), num(c.asked)] : null))));
}

const asks = (r, list, hours, free) => part('asks', '在排队', h('a', { href: jobsOf(r, hours, { state: 'queued' }) }, askedOf(r)),
  list.length ? names(list.slice(0, free ? 40 : 8), (j) => line(j, signOf(r, j, true), lasts('等了 ', now() - j.created), placeOf(j)), free) : null);

/** The four ways to end, each as a run that did, for its sign. */
const ENDED = { done: { phase: 'succeeded' }, taken: { phase: 'failed', reclaimed: true }, failed: { phase: 'failed' }, stopped: { phase: 'stopped' } };
/** How the runs of the range ended: how many of each, how many were stopped before they began, and the last ones. Of mine, `broken` are the newest
 *  runs of the names that went down again and again right after their start: that is rather their own fault than the platform's. */
function endings(r, m) {
  const list = (r.runs || []).filter((x) => isNum(x.ended) && x.ended > m.from).sort((a, b) => b.ended - a.ended), count = {}, by = new Map();
  for (const x of list) {
    const k = outcomeOf(x);
    count[k] = (count[k] || 0) + 1;
    (by.get(titleOf(x)) || by.set(titleOf(x), []).get(titleOf(x))).push((k === 'taken' || k === 'failed') && x.ended - x.started < QUICK ? x : null);
  }
  return { list: list.slice(0, 30), count, never: list.filter((x) => !isNum(x.started)).length, broken: new Set(r.mine ? [...by.values()].filter((l) => l.length >= AGAIN && l.slice(0, AGAIN).every(Boolean)).map((l) => l[0]) : []) };
}
/** How many runs ended in which way, for the table; nothing where the runs are not known. */
function endsOf(r, m) { const e = r.runs && endings(r, m); return Object.keys(ENDED).map((k) => e ? e.count[k] || 0 : null); }
/** Stands in the place of the time where a run most likely goes down by its own fault. */
const look = () => h('span', Object.assign({ class: 'mem-look' }, told(() => ({ title: '先看日志', note: `连着 ${AGAIN} 次开跑不到 ${QUICK / 60} 分钟就断了，很可能是程序自己出错` }))), icon('warning'), '先看日志');
function ended(r, e, hours, m) {
  if (!e.list.length) return part('ends', '结束的任务', covered(hours, m), say('没有'));
  const figure = (k) => h('li', { key: k }, h('a', Object.assign({ href: jobsOf(r, hours, { state: k }) }, k === 'taken' ? told(() => ({ title: '被收回', note: TAKEN })) : null), h('b', { class: classes('num', !e.count[k] && 'is-none') }, num(e.count[k] || 0)), h('span', null, phase(ENDED[k]), endName(k)),
    k === 'stopped' && e.never ? h('small', null, `${num(e.never)} 个没开跑`) : null));
  return part('ends', '结束的任务', covered(hours, m), h('ul', { key: 'count', class: 'mem-outs' }, Object.keys(ENDED).filter((k) => e.count[k] || k === 'done' || k === 'taken').map(figure)),
    names(e.list, (x) => line(x, phase(x), e.broken.has(x) ? look() : since(x.ended)), true));
}
