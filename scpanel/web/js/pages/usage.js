/* 用量: how many card hours the last days, a week or a month brought, how many of them were made use of, and which project they belong to.
 * Every day is a pile of cells, lit as far as the cards worked. A month (?month=2026-11), a span of days (?from=2026-12-14&to=2026-12-20), a
 * project (?project=) and a day (?day=) can be picked for the whole page. 周报 says the same in words, for any of these spans. */

import { h, classes, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { renew, state, use } from '../core/data.js';
import { clamp, clock, dayOf, isNum, join, midnight, now, num, pctText, signed, sum, weekday } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { bySlot, inShort, learn, project, projects } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { range } from '../core/range.js';
import { hashFor, route, setArgs } from '../core/router.js';
import { rowsOf } from '../core/runs.js';
import { saidAbove } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { cellHours, DayHours, Held, heldColor, idleColor, litColor, Months, Piles } from '../charts/calendar.js';
import { calm, told } from '../charts/core.js';
import { outcomeOf } from '../charts/lanes.js';
import { legend, longName, pending, projectTag, SUBMIT, swatch, TAKEN, waiting, WHERE, WORKED } from '../parts/bits.js';
import { sockets } from '../parts/sockets.js';
import { button, seg } from '../parts/controls.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { popOpen, togglePop } from '../parts/pop.js';
import { copyText } from '../parts/share.js';

const HOUR = 3600, DAY = 86400, RANGES = [7, 14, 30, 90], YEAR = 371;
const KEPT = 14;                 // days of which the single runs are asked for
const LEAST = 3;                 // the fewest days that are drawn
const BLOCKS = 6;                // months side by side in the calendar
const SAME = 0.05;               // a change below this is none
const UNSEEN = '没有采样，不知道用上了多少';
/** How runs end: the name in an answer, the word on the page, the name in the address of 任务. */
const ENDS = [['finished', '跑完', 'done'], ['reclaimed', '被收回', 'taken'], ['failed', '失败', 'failed'], ['stopped', '停掉', 'stopped']];
/** Heads of the columns in the panels' tables: amounts have a decimal, numbers have none. */
const amount = (text) => ({ text, num: true, digits: 1 }), number = (text) => ({ text, num: true });

const st = local('usage', { focus: null, report: null, back: 0 });
const again = () => renew('/api/usage');
const point = (id) => () => st.set({ focus: id });
const hrs = (v) => num(v, v > 0 && v < 10 ? 1 : 0);
const cardsText = (v) => v > 0 && v < 0.05 ? '<0.1' : num(v, v < 9.95 ? 1 : 0, true);
const share = (v) => pctText(v * 100, 0);

/* ------------------------------------------------------------- what is looked at */

const startOf = (key) => { const [y, m, d] = key.split('-').map(Number); return new Date(y, m - 1, d || 1).getTime() / 1000; };
const dayFrom = (key, n) => { const [y, m, d] = key.split('-').map(Number); return dayOf(new Date(y, m - 1, d + n).getTime() / 1000); };
const monthFrom = (key, n) => { const [y, m] = key.split('-').map(Number); return dayOf(new Date(y, m - 1 + n, 1).getTime() / 1000).slice(0, 7); };
const today = () => dayOf(now()), thisMonth = () => today().slice(0, 7);
/** "11 月"; one that could be taken for a month of this year has its year. */
const monthName = (key) => (key <= monthFrom(thisMonth(), -11) ? key.slice(0, 4) + ' 年 ' : '') + Number(key.slice(5)) + ' 月';
/** How many days there are from one on, with today. */
const since = (key) => Math.round((midnight(now()) - startOf(key)) / DAY) + 1;

/** A span of the calendar: `from` is its first day, `until` the one after its last, null when it is not over. */
const spread = (from, until, month) => ({ from, until: since(until) > 0 ? until : null, month });
const monthOf = (key) => spread(key + '-01', monthFrom(key, 1) + '-01', key);
const NAMED = {
  week: ['上周', () => { const monday = dayFrom(today(), -(new Date().getDay() + 6) % 7); return spread(dayFrom(monday, -7), monday); }],
  this: ['本月', () => monthOf(thisMonth())],
  last: ['上月', () => monthOf(monthFrom(thisMonth(), -1))],
};
/** What a choice stands for: a number of days, one of the names above, a month or two days by their dates. */
const spanOf = (v) => isNum(v) ? { days: v } : v in NAMED ? NAMED[v][1]() : v.length > 7 ? spread(v.slice(0, 10), dayFrom(v.slice(11), 1)) : monthOf(v);
const DATE = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
/** The choice as the control has it. What the address asks for by its dates is the name it has today. */
function chosen() {
  const { month, from, to, days } = route.args, kept = pref('usage_month', '', ['', ...Object.keys(NAMED)]), asked = DATE.test(month + '-01') ? month : DATE.test(from) && DATE.test(to) && from <= to ? from + '/' + to : null;
  const span = asked && spanOf(asked), same = (o) => o.from === span.from && o.until === span.until;
  if (span && since(span.from) > 0 && since(span.from) < YEAR) return Object.keys(NAMED).find((k) => same(spanOf(k))) || asked;
  return kept && !(Number(days) > 0) ? kept : range('usage_days', 14, RANGES, 'days');
}
/** Another range is no step for Back, as on the other pages. */
function choose(v) {
  setPref('usage_month', isNum(v) ? '' : v);
  if (isNum(v)) setPref('usage_days', v);
  if (['month', 'from', 'days'].some((k) => route.args[k])) setArgs({ month: null, from: null, to: null, days: null }, true);
}
const spanName = (v) => isNum(v) ? v + ' 天' : v in NAMED ? NAMED[v][0] : v.length > 7 ? `${v.slice(5, 10)} 到 ${v.slice(16)}` : monthName(v);
const spans = (v, set, label) => seg({ label, value: v, options: [...new Set([...RANGES, ...Object.keys(NAMED), v])].map((x) => [x, spanName(x)]), onChange: set });

export function tools() {
  return [h('button', { key: 'report', type: 'button', class: 'tb', id: 'report-button', 'aria-haspopup': 'dialog', 'aria-expanded': String(popOpen('report')),
    onclick: () => { st.report = null; togglePop('report', 'report-button', report, { align: 'end', label: '周报', class: 'is-report' }); } }, icon('report'), '周报'), spans(chosen(), choose, '看多久')];
}

const last = new Map();          // slot -> the last whole answer: {span, data}
/**
 * What /api/usage knows of the days that are looked at: {span, data, old, error}. The answers all end today, so a span that is over is what
 * there is since its first day without what there is since the day after its last. Until both are there the last one stays, with its own span.
 */
function answered(span, slot) {
  const get = (days, name) => use('/api/usage', { days }, { slot: name, every: 120 });
  const a = get(span.days || since(span.from), slot), b = span.until ? get(since(span.until), slot + '-rest') : null, all = b ? [a, b] : [a];
  if (all.some((x) => !x.data || x.old)) return Object.assign({ old: last.has(slot), error: (all.find((x) => x.error) || {}).error }, last.get(slot));
  last.set(slot, { span, data: b ? memo(slot + '.over', [a.data, b.data], () => without(a.data, b.data, span)) : a.data });
  return last.get(slot);
}

function without(a, b, span) {
  const daily = a.daily.filter((d) => d.day >= span.from && d.day < span.until), later = new Map(b.projects.map((p) => [p.id, p])), seen = (p) => p.util_pct ? p.util_hours * 100 / p.util_pct : 0;
  const added = ['gpu_hours', 'spot_hours', 'reserved_hours', 'util_hours', 'runs', ...ENDS.map(([k]) => k)], totals = {};
  for (const k of added) totals[k] = daily.some((d) => isNum(d[k])) ? sum(daily, (d) => d[k]) : null;
  return Object.assign({}, a, { daily, totals, previous: null, projects: a.projects.map((p) => {
    const q = later.get(p.id), own = Object.assign({}, p);
    if (!q || !isNum(p.gpu_hours)) return own;
    for (const k of added) if (isNum(p[k]) && isNum(q[k])) own[k] = p[k] - q[k];
    own.util_pct = seen(p) > seen(q) ? own.util_hours * 100 / (seen(p) - seen(q)) : null;
    return own;
  }) });
}

/** Show a day, or the calendar again when it is on show already. In a low window the day has to come into sight first. */
function pickDay(key) {
  const day = key === route.args.day ? null : key;
  setArgs({ day });
  if (day) after(() => { const p = document.getElementById('panel-day'); if (p) p.scrollIntoView({ block: 'nearest', behavior: calm() ? 'auto' : 'smooth' }); });
}
/** The button that closes a day goes with it: who came to it by the keys goes on at the piles. */
function closeDay(e) {
  const keys = e.currentTarget.matches(':focus-visible');
  setArgs({ day: null });
  if (keys) after(() => document.querySelector('.u-days .cv').focus());
}
const pickProject = (id) => setArgs({ project: id === route.args.project ? null : id });
const pickMonth = (month) => setArgs({ month: month === route.args.month ? null : month, from: null, to: null, day: null });

/* ------------------------------------------------------------------ the days */

const made = new WeakMap();
/** What the page says about an answer of /api/usage, worked out once for each: the charts keep what they drew as long as they get the same objects. */
function model(a) {
  let m = made.get(a);
  if (m) return m;
  learn(a.projects);
  const days = a.daily.map((d) => oneOf(d, a)), known = days.filter((d) => !d.missing), whole = known.filter((d) => d.whole), first = days.findIndex((d) => !d.missing);
  // Of the days before the records only as many are drawn as it takes to see that there were some.
  const shown = days.slice(clamp(first, 0, Math.max(0, days.length - LEAST))), most = Math.max(1, ...known.map((d) => d.total));
  m = { days, shown, known, whole, hours: cellHours(shown.length, most), total: sum(known, (d) => d.total), long: sum(known, (d) => d.hours), by: new Map(known.map((d) => [d.key, d])), scopes: new Map(), usual: new Map(),
    projects: [...new Set(known.flatMap((d) => d.parts.map((q) => q.id)))].map(project).sort(bySlot), since: first > 0 ? { key: days[first].key, text: days[first].key.slice(5) + ' 起有记录' } : null };
  made.set(a, m);
  return m;
}

/* A day of which nothing is known has no figures at all, one without samples has none for what the cards worked. Only whole days are
 * kept, so it is today alone that ends before midnight, or begins with the records. */
function oneOf(d, a) {
  const t = startOf(d.day), end = midnight(t + 26 * HOUR), today = d.day === a.today, from = today && a.coverage_from > t ? a.coverage_from : t, total = d.gpu_hours || 0, used = total > 0 && isNum(d.util_hours) ? d.util_hours : null;
  const hours = (Math.min(end, a.now) - from) / HOUR, each = (used !== null && d.util_by_project) || {}, ids = Object.keys(d.by_project || {}).filter((id) => d.by_project[id] > 0);
  // The shortest whole day has 23 hours, when the clocks go forward.
  return { key: d.day, t, from, end, of: d, today, whole: hours > 22.9, hours, missing: !isNum(d.gpu_hours), total, used,
    parts: ids.map(project).sort(bySlot).map((p) => ({ id: p.id, name: p.name, color: p.color, held: d.by_project[p.id], used: each[p.id] ?? null })) };
}

/** What a day had of a project: {held, used}; of all of them without one. */
const ofDay = (d, id) => id ? d.parts.find((q) => q.id === id) || { held: 0, used: null } : { held: d.total, used: d.used };
/** Several days together. `base` are the hours of those with samples: only of them is it known what came of them. */
function together(days, id) {
  const each = days.map((d) => ofDay(d, id)), seen = each.filter((x) => x.used !== null), held = sum(each, (x) => x.held);
  return { held, used: seen.length ? sum(seen, (x) => x.used) : null, base: sum(seen, (x) => x.held) };
}

/** The figures of the range, for all projects or for one: card hours, how many of them worked, as how many cards that never stop it comes, and what a day has on average. */
function scopeOf(a, m, id) {
  let s = m.scopes.get(id);
  if (s) return s;
  const own = (id ? (a.projects || []).find((p) => p.id === id) : a.totals) || {}, before = !a.previous ? null : id ? (a.previous.by_project || {})[id] : a.previous.gpu_hours;
  let { held: total, used, base } = together(m.known, id);
  // An answer may have the figure of a project for the whole range only.
  if (id && used === null && own.util_pct > 0) { used = own.util_hours; base = used * 100 / own.util_pct; }
  if (base > total * 0.99) base = total;
  s = { id, of: own, total, used, base, waste: used === null ? null : base - used, share: base ? used / base : null, cards: m.long > 0 ? total / m.long : 0, before, usual: m.whole.length ? sum(m.whole, (d) => ofDay(d, id).held) / m.whole.length : null };
  // From a few samples nothing is concluded about all of the cards.
  s.idle = base > total / 2 ? s.cards * (1 - s.share) : null;
  m.scopes.set(id, s);
  return s;
}

/** The projects of the range, the largest first. */
function rowsIn(a, m) {
  const last = (p) => p.id === 'other' ? 1 : 0;
  return m.rows || (m.rows = m.projects.map((p) => Object.assign({}, p, scopeOf(a, m, p.id))).sort((x, y) => last(x) - last(y) || y.total - x.total));
}

/**
 * The time before that a range is compared with: {name, note, of(id), mean}, where `of` has the card hours of all or of one project; those
 * of an average day (`mean`) for a month that is not over. null when that time is not on record as a whole.
 */
function earlier(a, m, span, far) {
  const n = m.days.length, first = m.days[0].key, from = span.month ? monthFrom(span.month, -1) + '-01' : dayFrom(first, -n), short = (key) => key.slice(5);
  const name = span.month ? monthName(from.slice(0, 7)) : `前 ${n} 天`, dates = `${name}是 ${short(from)} 到 ${short(dayFrom(first, -1))}`;
  if (m.known.length < n) return null;
  if (span.days) {
    // An answer whose projects do not come to its sum does not know them.
    const p = a.previous || {}, each = p.by_project || {}, split = Math.abs(sum(Object.values(each), (v) => v) - p.gpu_hours) < Math.max(1, p.gpu_hours / 100);
    return { name, note: `${dates}，最后一天也只算到 ${clock(a.now)}`, of: (id) => !id ? p.gpu_hours : split ? each[id] || 0 : null };
  }
  const days = far ? far.days.filter((d) => d.key >= from && d.key < first) : [], mean = !span.until, held = (id) => together(days, id).held;
  if (!days.length || days[0].key !== from || days.some((d) => d.missing) || (mean && !span.month)) return null;
  return { name, mean, note: mean ? `这个月还没过完，比的是平均每天。${name}平均每天 ${hrs(held(null) / days.length)} 卡时` : span.month ? `${name}一共 ${hrs(held(null))} 卡时` : dates, of: (id) => held(id) / (mean ? days.length : 1) };
}
/** How many times as much as before; null when there was nothing, or when there is no whole day yet. */
function grown(s, past) { const value = past.mean ? s.usual : s.total, before = past.of(s.id); return before > 0 && value > 0 ? value / before : null; }
/** Is there a time before to compare the projects with, too? */
const compares = (all, rows, past) => !!past && !!grown(all, past) && past.of(rows[0].id) !== null;

/** How many runs ended how between two moments, by project; under null all of them. */
function endsIn(answer, from, to) {
  const out = new Map([[null, {}]]), name = new Map(ENDS.map(([k, , state]) => [state, k]));
  for (const r of rowsOf(answer)) {
    const how = r.ended >= from && r.ended < to ? name.get(outcomeOf(r)) : null, id = project(r.project).id;
    if (!how) continue;
    if (!out.has(id)) out.set(id, {});
    for (const n of [out.get(null), out.get(id)]) n[how] = (n[how] || 0) + 1;
  }
  return out;
}

/* ------------------------------------------------------------------ the page */

export function view() {
  const a = answered(spanOf(chosen()), 'usage'), year = use('/api/usage', { days: YEAR }, { slot: 'usage-year', every: 600 });
  if (!a.data) return a.error ? offline(a) : [['u-days is-lead', 420], ['u-who', 280], ['u-side', 280]].map(([c, height]) => h('section', { key: c, class: 'panel ' + c }, waiting(height)));
  const { span } = a, m = model(a.data), far = year.data ? model(year.data) : null;
  if (route.args.month || route.args.from) undoes(() => setArgs({ month: null, from: null, to: null }));
  if (!m.total) return nothing(m, span, far);
  const only = m.projects.some((p) => p.id === route.args.project) ? route.args.project : null, day = m.by.get(route.args.day) || (far && far.by.get(route.args.day));
  if (only) undoes(() => setArgs({ project: null }));
  if (day) undoes(() => setArgs({ day: null }));
  // The records begin in the range, unless there are older ones: then the panel was closed for a while. The year is asked for less often and may still lack the first days.
  const all = far && far.known.length >= m.known.length ? far : m, begun = m.since && !(all.known[0].t < m.known[0].t) ? m.since : null, rows = rowsIn(a.data, m), several = rows.length > 1, past = earlier(a.data, m, span, far);
  // The single runs say what the sums leave out: how many were stopped, and which waves there were.
  const near = now() - m.days[0].t < KEPT * DAY, runs = near || (day && now() - day.t < KEPT * DAY) || !several ? use('/api/runs', { hours: KEPT * 24 }, { slot: 'usage-runs', every: 300 }) : null;
  const ends = near && runs.data && !runs.data.truncated ? memo('usage.ends', [runs.data, m], () => endsIn(runs.data, m.days[0].t, Math.min(m.days[m.days.length - 1].end, a.data.now))) : null;
  // In the first week with records the calendar has nothing to add to the piles. A single project needs no table: the last day has its place.
  const young = all.since && all.known.length < 8, one = day || (young || !several ? m.known[m.known.length - 1] : null), hours = one ? picked(one, a.data, m, year, far, only, runs, ends) : null;
  return [lead(a, m, span, past, only, begun, rows), several ? who(a.data, m, span, past, only, rows, ends, near, a.old) : hours, several && hours ? hours : young ? null : calendar(year, far, m, only)];
}

/* -------------------------------------------------------- how many, and what came of them */

/** "比前 14 天多 6%", "和前 14 天差不多"; from three times as much on, how many times: "是 10 月的 4.2 倍". */
const against = (k, name) => k >= 3 ? `${join('是', name)}的 ${num(k, k < 9.95 ? 1 : 0)} 倍` : Math.abs(k - 1) < SAME ? join('和', name) + '差不多' : `${join('比', name)}${k > 1 ? '多' : '少'} ${num(Math.abs(k - 1) * 100)}%`;
/** The same in a column, which has the name in its head: "比前 14 天", "每天比 11 月". */
const than = (past) => (past.mean ? '每天' : '') + join('比', past.name);
const change = (k) => k === null ? '之前没有' : k >= 3 ? num(k, k < 9.95 ? 1 : 0) + ' 倍' : Math.abs(k - 1) < SAME ? '差不多' : signed((k - 1) * 100) + '%';

/** What the range has against the time before: {text, note}. Days that are not on record come first. */
function versus(m, s, past, begun) {
  const lost = m.days.length - m.known.length, k = past && grown(s, past);
  if (begun) return null;
  return lost ? { text: `有 ${lost} 天没有记录` } : k ? { text: (past.mean ? '平均每天' : '') + against(k, past.name), note: past.note } : null;
}

/** The days the sum is of. One that is not over says since when, today being the last of them. */
function spanText(m, span, begun) {
  const from = m.known[0], to = m.known[m.known.length - 1], day = (d) => d.key.slice(5);
  return from === to && to.today ? `今天到 ${clock(to.from + to.hours * HOUR)}` : begun ? begun.text : to.today ? `${day(from)} 起，${m.known.length} 天` : span.month ? monthName(span.month) : `${day(from)} 到 ${day(to)}`;
}

const cellText = (hours) => `一格是${hours > 24 ? ` ${hours / 24} 张` : '一张'}卡开${{ 1: '一小时', 12: '半天' }[hours] || (hours < 24 ? ` ${hours} 小时` : '一天')}`;

function lead(a, m, span, past, only, begun, rows) {
  // Without a single sample there is nothing to say about what the cards did, but whose they were is known.
  const blind = scopeOf(a.data, m, null).used === null, choice = rows.length > 1 && !blind, by = blind ? 'project' : choice ? pref('usage_by', 'work', ['work', 'project']) : 'work', s = scopeOf(a.data, m, only), end = m.known[m.known.length - 1], look = st.focus || only;
  return panel({ id: 'days', class: 'u-days is-lead', label: '每天的卡时', name: '每天的卡时', start: head(m, s, span, versus(m, s, past, begun), begun, rows),
    table: () => { const ends = ENDS.filter(([k]) => m.known.some((d) => isNum(d.of[k]))); return { head: ['日期', amount('卡时'), amount('用上'), ...m.projects.map((p) => amount(p.name)), number('开跑'), ...ends.map(([, text]) => number(text)), number('最多（张）')],
      rows: m.days.slice().reverse().map((d) => [d.key, d.of.gpu_hours, d.used, ...m.projects.map((p) => d.missing ? null : d.of.by_project[p.id] || 0), d.of.runs, ...ends.map(([k]) => d.of[k]), d.of.peak_gpus]) }; },
  }, h('div', { key: 'key', class: 'u-key' }, by === 'project' ? legend(m.projects.map((q) => ({ id: q.id, name: q.name, color: q.color, shape: 'layer' })), { focus: look, onFocus: (id) => st.set({ focus: id }), onPick: pickProject }) : became(look ? scopeOf(a.data, m, look) : s), h('span', { class: 'u-cell' }, cellText(m.hours)),
    choice ? h('span', { class: 'is-end', 'data-nopicture': true }, seg({ label: '怎么分', value: by, options: [['work', '按利用率'], ['project', '按项目']], onChange: (v) => setPref('usage_by', v) })) : blind ? h('span', { class: 'u-cell is-end' }, UNSEEN) : null),
  h('div', { key: 'piles', class: classes('fill', a.old && 'is-old') }, h(Piles, { label: `${only ? project(only).name + '，' : ''}每天的卡时，一共 ${num(s.total)}`, days: m.shown, hours: m.hours, by, only: look, since: begun, current: route.args.day, usual: usualOf(m, scopeOf(a.data, m, look), end),
    name: (d) => nameOf(d, m.shown.length, d.key === route.args.day), tip: (d) => dayTip(d, s.usual, only, a.data.hours.t0), onPick: (d) => pickDay(d.key) })));
}

/** What an average day comes to, for the line over the day that is not over yet. The same object as long as nothing changed. */
function usualOf(m, s, end) {
  if (!end.today || end.whole || !s.usual) return null;
  if (!m.usual.has(s.id)) m.usual.set(s.id, { value: s.usual, text: ['平均一天', hrs(s.usual)] });
  return m.usual.get(s.id);
}

/** The names below a pile: the date and the weekday, the day of the month when there are many of them, the Mondays when there are very many. The picked day has its full name. */
function nameOf(d, n, current) {
  if (d.today) return ['今天', d.whole ? null : `到 ${clock(d.from + d.hours * HOUR)}`];
  const day = Number(d.key.slice(8));
  if (n <= 16 || current) return [d.key.slice(5), weekday(d.t)];
  if (n <= 45) return [String(day), day === 1 ? Number(d.key.slice(5, 7)) + ' 月' : null];
  return weekday(d.t) === '周一' ? [d.key.slice(5), null] : null;
}

/** A figure of the head with what it rests on. */
const fact = (key, value, unit, name, tip) => h('div', { key, class: 'fact', tabindex: '0', ...told(tip) }, h('b', { class: 'num' }, value, h('i', null, unit)), h('span', null, name));

/** The sum, how much of it was made use of, and what the rest comes to in cards: most of these belong to one project, which can be picked here. */
function head(m, s, span, said, begun, rows) {
  const only = s.id, others = only || rows.length < 2 ? [] : rows, worst = s.idle === null || !others.length ? null : others.reduce((x, y) => (y.idle || 0) > (x.idle || 0) ? y : x), cards = (p, value) => ({ color: p.color, name: p.name, value: cardsText(value) + ' 张' });
  return h('div', { class: 'lead' }, h('b', { key: 'big', class: 'big num' }, hrs(s.total)),
    h('div', { key: 'cap', class: 'lead-cap' }, h('small', null, only ? h('button', { type: 'button', class: 'u-only', 'aria-label': `${project(only).name}，看全部项目`, title: '看全部项目', onclick: () => pickProject(only) }, swatch(project(only).color), h('b', null, longName(project(only).name)), h('i', { 'data-nopicture': true }, icon('close'))) : null, spanText(m, span, begun)), '卡时', said ? h('span', said.note ? { tabindex: '0', ...told(() => ({ title: said.text, note: said.note })) } : null, said.text) : null),
    h('div', { key: 'facts', class: 'u-facts' }, s.share === null ? null : fact('work', num(s.share * 100), '%', '平均利用率', () => ({ title: `平均利用率 ${share(s.share)}`, note: WORKED, rows: partsOf(s) })),
      fact('cards', cardsText(s.cards), '张', '平均同时用着', () => ({ title: `平均同时用着 ${cardsText(s.cards)} 张`, note: `${hrs(s.total)} 卡时，分到 ${num(m.long)} 个小时`, rows: only ? [{ name: '全部项目', value: cardsText(m.total / m.long) + ' 张', dim: true }] : others.map((p) => cards(p, p.cards)) })),
      s.idle === null ? null : fact('idle', cardsText(s.idle), '张', worst && worst.idle > 0 ? ['没用上的，其中', blame(worst)] : '没用上', () => ({ title: `没用上的 ${hrs(idleOf(s))} 卡时，合 ${cardsText(s.idle)} 张卡`, rows: others.filter((p) => p.idle !== null).map((p) => cards(p, p.idle)) })),
      only && !span.until ? h('a', { key: 'jobs', class: 'btn is-quiet u-to', 'data-nopicture': true, href: hashFor('jobs', { project: only, hours: m.days.length * 24 }) }, icon('jobs'), '任务') : null));
}

/** Who leaves most of them unused. Pointing at it shows the project in the piles and in the table, pressing it picks the project. */
const blame = (p) => h('button', { type: 'button', class: classes('u-worst', st.focus === p.id && 'is-on'), onclick: () => pickProject(p.id), onpointerenter: point(p.id), onpointerleave: point(null), onfocus: point(p.id), onblur: point(null) }, swatch(p.color), h('b', null, longName(p.name)), h('b', { class: 'tab' }, cardsText(p.idle) + ' 张'));

/** The hours without work. Where all are measured they are what the two rounded figures beside them leave, so that these add up on the page. */
const idleOf = (s) => s.base === s.total && s.waste >= 10 ? Math.round(s.total) - Math.round(s.used) : s.waste;
/** What became of the hours, in the order in which the cells lie on each other. */
function partsOf(s) {
  const blind = s.total - s.base, part = (name, value, color, percent = share(value / s.total)) => ({ name, value: `${hrs(value)} · ${percent}`, hours: hrs(value), color, shape: 'area' }), rest = s.base === s.total ? 100 - Math.round(s.share * 100) + '%' : undefined;
  return [s.used === null ? null : part('用上', s.used, litColor()), s.used === null ? null : part('没用上', idleOf(s), idleColor(), rest), blind > s.total * 0.01 ? part('没有采样', blind, heldColor()) : null].filter(Boolean);
}
const became = (s) => h('ul', { class: 'legend' }, partsOf(s).map((q) => h('li', { key: q.name, tabindex: '0', ...told(() => ({ title: `${q.name} ${q.hours} 卡时`, note: q.name === '没有采样' ? UNSEEN : WORKED })) }, h('i', { class: 'key', style: { '--c': q.color } }), h('span', null, q.name), h('b', null, q.hours))));

/** What a day had: all projects, or the picked one and the sum of all. `t0`: since when there are figures for single hours. */
function dayTip(d, usual, only, t0) {
  if (d.missing) return { title: dayName(d), note: '没有记录' };
  const own = only ? Object.assign({}, project(only), ofDay(d, only)) : null, held = own ? own.held : d.total, row = (q) => ({ color: q.color, name: q.name, value: hrs(q.held) + (q.used === null ? '' : ` · ${share(q.used / q.held)}`) });
  const said = !d.whole ? `还没过完${usual ? `，平均一天 ${hrs(usual)}` : ''}` : usual ? against(held / usual, '平均一天') : null;
  return { title: d.today ? '今天，到 ' + clock(d.from + d.hours * HOUR) : dayName(d), note: [said, d.total && d.used === null ? UNSEEN : null].filter(Boolean).join('。') || null,
    rows: own ? [row(own), { name: '全部项目', value: hrs(d.total), dim: true }] : [{ name: '卡时', value: hrs(d.total) }, d.used === null ? null : { name: '用上', value: `${hrs(d.used)} · ${share(d.used / d.total)}` }, ...d.parts.slice().reverse().map(row)].filter(Boolean),
    foot: d.key === route.args.day ? '点一下不看这天' : isNum(t0) && d.t >= t0 - 60 ? '点开看这天的每个小时' : '点开看这天' };
}
const dayName = (d) => `${d.key.slice(5)} ${weekday(d.t)}`;

/* ------------------------------------------------------------------ for whom */

/** One of the numbers of runs, as a link to these runs on 任务 where that page reaches back so far. */
function endLink(n, name, how, id, hours) {
  if (!isNum(n)) return h('span', { class: 'tab' }, n === null ? '—' : '');
  if (!n || !hours || hours > 336) return h('span', { class: classes('tab', !n && 'is-zero') }, num(n));
  return h('a', { class: 'tab', href: hashFor('jobs', { project: id, state: how, hours }), title: `${name} ${num(n)} 个，去任务看` }, num(n));
}

function who(a, m, span, past, only, rows, ends, near, old) {
  const all = scopeOf(a, m, null), k = (p) => grown(p, past), before = compares(all, rows, past) ? { name: than(past), note: past.note, of: k } : null;
  // What the answer does not have for every project is counted from the runs, as long as these are asked for. That nobody stopped anything is not worth a column.
  const given = (key) => rows.every((p) => isNum(p.of[key])), of = (p, key) => given(key) ? p.of[key] : ends ? (ends.get(p.id) || {})[key] || 0 : near ? undefined : null;
  const counted = ENDS.filter(([key]) => (near || given(key)) && !(key === 'stopped' && rows.every((p) => of(p, key) === 0)));
  return panel({ id: 'who', class: 'u-who', title: '项目', name: '项目用量',
    table: () => ({ head: ['项目', amount('卡时'), ...(before ? [number(before.name + '（%）')] : []), ...['占比（%）', '平均同时用着（张）', '用上（卡时）', '没用上（卡时）', '没用上（张）', '平均利用率（%）'].map(amount), number('开跑'), ...counted.map(([, word]) => number(word))],
      rows: rows.map((p) => [p.name, p.total, ...(before ? [k(p) && (k(p) - 1) * 100] : []), p.total / m.total * 100, p.cards, p.used, p.waste, p.idle, isNum(p.share) ? p.share * 100 : null, p.of.runs, ...counted.map(([key]) => of(p, key))]) }),
  }, table(rows, { all, before, only, old, counted, of, hours: span.until ? 0 : m.days.length * 24 }));
}

/**
 * The projects as rows, each with its cards in it: those it had in use on average, on one scale for all of them, lit as far as they worked,
 * with the figure behind them. The last line has the sums. A row picks its project for the whole page.
 */
function table(rows, o) {
  const most = Math.max(...rows.map((p) => p.cards)), known = rows.some((p) => p.share !== null), figure = (v) => h('b', { class: 'tab' }, v), quiet = (v) => h('span', { class: 'tab' }, v), cards = (v) => cardsText(v) + ' 张', idle = (p) => p.idle === null ? quiet('—') : quiet(cards(p.idle));
  const said = (name, note) => h('span', { tabindex: '0', ...told(() => ({ title: name, note })) }, name), changed = (p) => { const text = change(o.before.of(p)); return h('span', { class: classes('tab', /\d/.test(text) ? 'u-more' : 'u-same') }, text); };
  const cols = [
    ['minmax(8rem, max-content)', '', (p) => h('button', { type: 'button', class: 'u-pick', 'aria-pressed': String(o.only === p.id), onfocus: point(p.id), onblur: point(null), onclick: () => pickProject(p.id) }, swatch(p.color), h('b', { title: p.name.length > 10 ? p.name : null }, longName(p.name))), h('b', null, '一共'), 'is-left'],
    ['max-content', '卡时', (p) => figure(hrs(p.total)), figure(hrs(o.all.total))],
    o.before ? ['max-content', said(o.before.name, o.before.note), changed, changed(o.all)] : null,
    ['minmax(15rem, 1fr)', '平均同时用着', (p) => h(Held, { held: p.cards, used: p.cards * p.used / p.total, seen: p.cards * p.base / p.total, most, text: cards(p.cards), widest: cards(most), tip: () => heldTip(p) }), h('span', { class: 'u-cell' }, h('b', { class: 'tab' }, cards(o.all.cards)), '一格是一张卡'), 'is-left is-chart'],
    rows.some((p) => p.idle !== null) ? ['max-content', '没用上', idle, idle(o.all)] : null,
    known ? ['max-content', said('平均利用率', WORKED), (p) => quiet(share(p.share ?? NaN)), quiet(share(o.all.share ?? NaN))] : null,
    ...o.counted.map(([k, name, how], i) => ['max-content', k === 'reclaimed' ? said(name, TAKEN) : name, (p) => endLink(o.of(p, k), name, how, p.id, o.hours), endLink(o.of(Object.assign({ id: null }, o.all), k), name, how, null, o.hours), i > 1 ? 'is-extra' : '']),
  ].filter(Boolean), tracks = (list) => list.map((c) => c[0]).join(' ');
  const line = (key, cls, i, more) => h('div', { key, class: classes('u-line', cls), ...more }, cols.map((c, k) => h('span', { key: k, class: c[4] }, typeof i === 'number' ? c[i] : c[2](i))));
  return h('div', { class: classes('u-table', o.old && 'is-old'), style: { '--cols': tracks(cols), '--few': tracks(cols.filter((c) => c[4] !== 'is-extra')), '--rows': rows.length } }, line('head', 'is-head', 1),
    rows.map((p) => line(p.id, classes('is-row', o.only === p.id && 'is-picked', st.focus === p.id && 'is-on'), p, { onpointerenter: point(p.id), onpointerleave: point(null), onclick: (e) => { if (!e.target.closest('a, button')) pickProject(p.id); } })), rows.length > 1 ? line('sum', 'is-sum', 3) : null);
}

function heldTip(p) {
  return { title: p.name, note: `平均同时用着 ${cardsText(p.cards)} 张${p.idle === null ? '' : `，没用上的合 ${cardsText(p.idle)} 张`}`, rows: [{ name: '卡时', value: hrs(p.total) }, ...partsOf(p)] };
}

/* ------------------------------------------------------------------ the months */

/** The months with records, their days on one scale, for all projects or for one: {max, months}. */
function monthsOf(far, m, id) {
  const max = Math.max(1, ...far.known.map((d) => ofDay(d, id).held)), months = [], first = far.known[0].key;
  for (const d of far.days) {
    const key = d.key.slice(0, 7);
    if (key < first.slice(0, 7)) continue;
    if (!months.length || months[months.length - 1].key !== key) months.push({ key, name: monthName(key), days: [] });
    months[months.length - 1].days.push({ key: d.key, missing: d.missing, value: d.missing ? null : ofDay(d, id).held, lit: m.by.has(d.key), day: d });
  }
  for (const x of months) x.sum = hrs(sum(x.days, (d) => d.value || 0));
  return { max, months };
}

function calendar(year, far, m, only) {
  if (!far) return panel({ id: 'calendar', class: 'u-side', title: '日历' }, pending(year, 110, again));
  const { max, months } = memo('usage.months', [far, m, only], () => monthsOf(far, m, only)), back = clamp(st.back, 0, Math.max(0, months.length - BLOCKS)), shown = memo('usage.blocks', [months, back], () => months.slice(Math.max(0, months.length - BLOCKS - back), months.length - back));
  const step = (n, name, text, off) => h('button', { type: 'button', class: 'icon-btn', 'aria-label': text, title: text, disabled: off, onclick: () => st.set({ back: clamp(back + n, 0, months.length - BLOCKS) }) }, icon(name));
  return panel({ id: 'calendar', class: 'u-side', title: '日历', note: only ? ['卡时，', projectTag(only)] : far.since ? '卡时，' + far.since.text : '卡时',
    end: months.length > BLOCKS ? h('span', { class: 'u-step', 'data-nopicture': true }, step(3, 'left', '更早的月份', back >= months.length - BLOCKS), step(-3, 'right', '更近的月份', !back)) : null,
    table: () => ({ head: ['日期', amount('卡时'), amount('用上')], rows: far.known.slice().reverse().map((d) => [d.key, ofDay(d, only).held, ofDay(d, only).used]) }),
  }, h('div', { class: 'fill' }, h(Months, { label: `每个月每天的卡时，最多 ${num(max)}`, months: shown, max, current: route.args.day, picked: route.args.month, tip: (d) => dayTip(d.day, null, only, year.data.hours.t0), onPick: (d) => pickDay(d.key), onMonth: pickMonth })));
}

/* ------------------------------------------------------------------ one day */

/** The cards an average day has in use at each hour of the clock, for all projects or for one. */
function typical(a, whole, only) {
  const { t0 } = a.hours, groups = a.hours.groups.filter((g) => !only || g.id === only), got = Array.from({ length: 24 }, () => []);
  for (const d of isNum(t0) ? whole : []) {
    if (d.t < t0 - 60) continue;
    for (let t = d.t; t < d.end; t += HOUR) { const i = Math.round((t - t0) / HOUR); got[new Date(t * 1000).getHours()].push(sum(groups, (g) => g.values[i] || 0)); }
  }
  return got.map((l) => l.length > 1 ? sum(l) / l.length : null);
}

/** The hours of a day with the cards of each project, the picked one first; null when no answer reaches back to it. */
function hoursOf(d, usual, only, answers) {
  const a = answers.find((x) => x && isNum(x.hours.t0) && x.hours.t0 <= d.t + 60), ahead = (p) => p.id === only ? 0 : 1;
  if (!a) return null;
  const { t0, groups } = a.hours, first = Math.round((d.t - t0) / HOUR), all = groups.map((g) => [project(g.id), g.values]).sort(([x], [y]) => ahead(x) - ahead(y) || bySlot(x, y));
  return Array.from({ length: Math.round((d.end - d.t) / HOUR) }, (_, i) => {
    // Of the hour that goes on, and of the one in which the records begin, there are card hours for a part only.
    const t = d.t + i * HOUR, from = Math.max(t, d.from), to = Math.min(t + HOUR, a.now), known = to > from, part = known ? (to - from) / HOUR : 1;
    return { t, title: known ? `${clock(from)} 到 ${clock(to)}` : clock(t), note: known ? null : t >= a.now ? '还没到' : '没有记录', usual: usual[new Date(t * 1000).getHours()],
      parts: all.map(([p, values]) => ({ id: p.id, name: p.name, color: p.color, value: (values[first + i] || 0) / part })) };
  });
}

function hourTip(q, only) {
  const all = hrs(sum(q.parts, (x) => x.value)), own = q.parts.find((x) => x.id === only), row = (x, unit) => ({ color: x.color, name: x.name, value: hrs(x.value) + unit }), usual = isNum(q.usual) ? { shape: 'line', color: 'var(--ink-2)', name: '平时', value: hrs(q.usual) + ' 张' } : null, base = { title: q.title, at: q.t };
  if (q.note) return { ...base, note: q.note, rows: [usual] };
  if (own) return { ...base, rows: [row(own, ' 张'), usual, { name: '全部在用', value: all + ' 张', dim: true }] };
  return { ...base, rows: [{ name: '在用', value: all + ' 张' }, usual, ...q.parts.slice().reverse().filter((x) => x.value > 0).map((x) => row(x, ''))] };
}

/** The waves of a day that took cards of mine, with a single project those that took some of its cards. */
const wavesOn = (d, answer, only) => wavesOf(answer.waves).filter((w) => w.t >= d.t && w.t < d.end && (!only || w.projects[only])).map((w) => only ? Object.assign({}, w, { n: w.projects[only] }) : w);

function picked(d, a, m, year, far, only, runs, all) {
  const hours = memo('usage.hours', [d, m, year.data, only], () => hoursOf(d, typical(a, m.whole, only), only, [a, year.data])), ago = a.now - d.t, single = runs && runs.data && ago < KEPT * DAY ? runs.data : null;
  const ends = single && !single.truncated ? memo('usage.dayends', [single, d.key], () => endsIn(single, d.t, d.end)) : null, waves = single && hours ? memo('usage.waves', [single, d.key, only], () => wavesOn(d, single, only)) : null;
  const next = (n) => dayOf(midnight(d.t + n * DAY + 12 * HOUR)), there = (key) => m.by.has(key) || (far && far.by.has(key)), reach = (t) => a.now - t < 7 * DAY;
  const step = (n, name, text) => h('button', { type: 'button', class: 'icon-btn', 'aria-label': text, title: text, disabled: !there(next(n)), onclick: () => setArgs({ day: next(n) }, !!route.args.day) }, icon(name));
  return panel({ id: 'day', class: 'u-side is-day', title: d.today ? '今天' : dayName(d), name: d.key, note: h('span', { class: 'u-step', 'data-nopicture': true }, step(-1, 'left', '前一天'), step(1, 'right', '后一天')),
    end: [reach(d.end) ? h('a', { key: 'line', class: 'btn is-quiet', 'data-nopicture': true, href: hashFor('timeline', { from: Math.round(Math.max(d.t, a.now - 7 * DAY)), to: Math.round(Math.min(d.end, a.now)) }) }, icon('timeline'), '时间线') : null,
      route.args.day ? h('button', { key: 'close', type: 'button', class: 'icon-btn', 'data-nopicture': true, 'aria-label': '不看这天', title: '不看这天', onclick: closeDay }, icon('close')) : null],
    table: hours ? () => ({ head: ['小时', ...hours[0].parts.map((x) => amount(x.name)), amount('平时')], rows: hours.map((q) => [clock(q.t), ...q.parts.map((x) => x.value), q.usual]) }) : null,
  }, figures(d, a, m, only, ends, all), hours ? h('div', { key: 'hours', class: 'fill' }, h(DayHours, { label: `${d.key} 每小时在用的卡数`, hours, only, waves, tip: (q) => hourTip(q, only), waveTip: (w) => waveTip(w, reach(w.t) ? undefined : null), onWave: (w) => { if (reach(w.t)) openWave(w); } })) : parted(d, year.data),
  hours ? legend([{ name: '平时', shape: 'dash', color: 'var(--ink-2)' }, waves && waves.length ? { name: only ? '回收潮，收回它的张数' : '回收潮，收回我的张数', shape: 'mark', color: 'var(--crit)' } : null]) : null);
}

/** The figures of a day over those of an average one of the range. */
function figures(d, a, m, only, ends, all) {
  const s = scopeOf(a, m, only), { held, used } = ofDay(d, only), days = m.whole.length > 1 ? m.whole.length : 0, mean = (f) => days ? hrs(sum(m.whole, f) / days) : null, own = ends && (ends.get(only) || {}), counted = all && (all.get(only) || {});
  const count = ([k, name]) => {
    const value = only || !isNum(d.of[k]) ? own && (own[k] || 0) : d.of[k], sums = isNum(s.of[k]) ? s.of[k] : counted ? counted[k] || 0 : null, usual = !only && isNum(d.of[k]) ? mean((x) => x.of[k] || 0) : sums === null ? '—' : hrs(sums / m.long * 24);
    return isNum(value) ? [k === 'reclaimed' ? h('span', { tabindex: '0', ...told(() => ({ title: name, note: TAKEN })) }, name) : name, num(value), usual] : null;
  };
  const cols = [['卡时', hrs(held), hrs(s.usual)], only ? ['占比', d.total ? share(held / d.total) : '—', share(s.total / m.total)] : null, s.share === null && used === null ? null : ['利用率', used === null ? '—' : share(used / held), share(s.share ?? NaN)],
    only || !isNum(d.of.peak_gpus) ? null : ['最多张数', num(d.of.peak_gpus), mean((x) => x.of.peak_gpus || 0)], ...ENDS.map(count)].filter(Boolean);
  const row = (name, i, cls) => h('tr', { key: i, class: cls }, h('th', { scope: 'row' }, name), cols.map((c, k) => h('td', { key: k, class: 'tab' }, c[i])));
  return h('table', { key: 'figures', class: 'u-figs' }, h('thead', null, h('tr', null, h('td'), cols.map((c, k) => h('th', { key: k, scope: 'col' }, c[0])))), h('tbody', null, row(d.today ? '到 ' + clock(a.now) : '这天', 1), days ? row(d.today ? '平时一天' : '平时', 2, 'is-usual') : null));
}

/** A day whose hours are not kept any more still has its projects. */
function parted(d, year) {
  const most = Math.max(...d.parts.map((q) => q.held), 1), kept = year && isNum(year.hours.t0) ? Math.round((midnight(year.now) - year.hours.t0) / DAY) + 1 : 0;
  return h('div', { key: 'parts', class: 'u-split' }, h('ul', null, d.parts.slice().sort((x, y) => y.held - x.held).map((q) => h('li', { key: q.id }, projectTag(q.id), h('span', { class: 'tab' }, hrs(q.held)),
    h('i', { style: { width: q.held / most * 100 + '%', background: idleColor() } }, q.used === null ? null : h('i', { style: { width: q.used / q.held * 100 + '%', background: litColor() } }))))), kept ? h('p', { class: 'u-cell' }, `每个小时只留 ${kept} 天`) : null);
}

/* ------------------------------------------------------------------ nothing to show */

/** Days with records and without a card, or no records at all. */
function nothing(m, span, far) {
  const recent = far && far.known.slice().reverse().find((d) => d.total > 0), name = span.days ? `近 ${span.days} 天` : span.month ? monthName(span.month) : `${span.from.slice(5)} 到 ${m.days[m.days.length - 1].key.slice(5)} `, month = recent && recent.key.slice(0, 7);
  return h('section', { class: 'panel is-lead u-none' }, sockets(m.known.length ? name + '没有用过卡' : span.days ? '还没有用量记录' : name + '没有记录',
    recent ? { note: `最近一次用卡是 ${recent.key.slice(5)}`, action: { text: `看 ${monthName(month)}`, run: () => pickMonth(month) } } : { note: SUBMIT, action: WHERE }));
}

/** The history cannot be read: the snapshot still knows the last 24 hours. */
function offline(a) {
  const s = state.snap, rows = projects().filter((p) => p.gpu_hours_24h > 0).sort((x, y) => y.gpu_hours_24h - x.gpu_hours_24h)
    .map((p) => ({ id: p.id, name: p.name, color: p.color, total: p.gpu_hours_24h, cards: p.gpu_hours_24h / 24, used: null, base: 0, share: null, idle: null, of: { finished: p.finished_24h, reclaimed: p.reclaimed_24h, failed: p.failed_24h } }));
  if (!rows.length) return h('section', { class: 'panel is-lead u-none' }, pending(a, 0, again));
  const total = sum(rows, (p) => p.total), before = s.deltas && s.deltas.gpu_hours_24h_prev, of = {}, counted = ENDS.filter(([k]) => rows.some((p) => isNum(p.of[k])));
  for (const [k] of ENDS) of[k] = sum(rows, (p) => p.of[k]);
  return panel({ id: 'days', class: 'is-lead u-off', label: '近 24 小时的卡时', start: h('div', { class: 'lead' }, h('b', { class: 'big num' }, hrs(total)), h('div', { class: 'lead-cap' }, h('small', null, '近 24 小时'), '卡时', before > 0 ? h('span', null, against(total / before, '前 24 小时')) : null),
    h('div', { class: 'fact' }, h('b', { class: 'num' }, cardsText(total / 24), h('i', null, '张')), h('span', null, '平均同时用着'))) },
  h('p', { class: 'u-late' }, icon('warning'), '历史读不出来，这里只有近 24 小时', saidAbove(a.error.message) ? null : button('再试一次', again, { quiet: true })),
  table(rows, { all: { total, cards: total / 24, idle: null, share: null, of }, only: null, counted, of: (p, k) => p.of[k], hours: 24 }));
}

/* ------------------------------------------------------------------ the report */

/** On a Monday or a Tuesday the week that is over is asked for, if there was anything in it, else what the page shows. */
function opening(far) {
  const { from, until } = spanOf('week');
  return [1, 2].includes(new Date().getDay()) && far && far.known.some((d) => d.total > 0 && d.key >= from && d.key < until) ? 'week' : chosen();
}

function report() {
  const year = use('/api/usage', { days: YEAR }, { slot: 'usage-year', every: 600 }), far = year.data ? model(year.data) : null, v = st.report || opening(far), { text, old, error } = reported(spanOf(v), far);
  return h('div', { class: 'u-report' }, h('header', null, spans(v, (x) => st.set({ report: x }), '周报说多久'), button('复制', () => copyText(text, '周报已复制'), { icon: 'copy', disabled: !text || old })),
    h('article', { key: text ? 'text' : 'none', class: classes(old && text && 'is-old') }, text ? blocksOf(text).map(block) : pending({ error }, 260, () => renew('/api/usage'))));
}

/**
 * The report of a span: the card hours as the page has them, in the same words, and what the backend knows besides, the waves and the
 * clusters. That is left out as long as the backend does not answer for just these days.
 */
function reported(span, far) {
  const a = answered(span, 'report-usage'), r = use('/api/report', span.until ? { from: span.from, to: dayFrom(span.until, -1) } : { days: span.days || since(span.from) }, { slot: 'report', every: 300 });
  const { to, markdown } = (!a.old && !r.old && r.data) || {}, more = markdown && (!span.until || (isNum(to) ? to <= startOf(span.until) + 60 : to < span.until)) ? markdown : '';
  return { text: a.data ? [written(a.data, a.span, far), beyond(more)].join('\n').trim() : null, old: a.old || (!r.error && (r.old || !r.data)), error: a.error };
}

/** The sections of the backend's report about the waves and the clusters, with the names and the words of the pages. */
const beyond = (text) => inShort(text.split(/^(?=## )/m).filter((x) => /^## .*(回收|集群)/.test(x)).join(''));

/** What the page knows about a span, in Markdown. */
function written(a, span, far) {
  const m = model(a), s = scopeOf(a, m, null), rows = rowsIn(a, m), title = `# 算力小结：${daysOf(a, m, span)}`, past = m.total && earlier(a, m, span, far);
  return [title, '', ...(m.total ? [...sentences(m, s, rows, past), '', '## 按项目', '', ...projectLines(rows, s, past), ...extremes(m)] : [m.known.length ? '没有用过卡。' : '没有记录。']), ''].join('\n');
}

function daysOf(a, m, span) {
  const first = m.known[0], end = m.known[m.known.length - 1], day = (d) => d.key.slice(5);
  if (!end || (span.month && span.until)) return spanName(span.days || span.month || `${span.from}/${span.until ? dayFrom(span.until, -1) : today()}`);
  return `${day(first)} 至 ${day(end)}${end.whole ? '' : `，到 ${clock(a.now)}`}`;
}

/** The head of the page as sentences. */
function sentences(m, s, rows, past) {
  const { of } = s, said = versus(m, s, past, m.since), held = m.known.filter((d) => d.total > 0), seen = held.filter((d) => d.used !== null).length, peak = Math.max(...m.known.map((d) => d.of.peak_gpus || 0));
  const worst = rows.reduce((x, y) => (y.idle || 0) > (x.idle || 0) ? y : x), cards = s.idle === null ? '' : `，合 ${cardsText(s.idle)} 张卡${rows.length > 1 && worst.idle > 0 ? `，其中 ${worst.name} ${cardsText(worst.idle)} 张` : ''}`;
  return [
    `用了 ${hrs(s.total)} 卡时${said ? '，' + said.text : ''}。${isNum(of.spot_hours) && isNum(of.reserved_hours) ? `闲时 ${hrs(of.spot_hours)}，标准 ${hrs(of.reserved_hours)}。` : ''}`,
    `平均同时用着 ${cardsText(s.cards)} 张卡${peak ? `，最多 ${num(peak)} 张` : ''}。`,
    s.used === null ? null : `平均利用率 ${share(s.share)}${seen < held.length ? `（${seen} 天有采样）` : ''}：用上 ${hrs(s.used)} 卡时，没用上 ${hrs(idleOf(s))} 卡时${cards}。`,
    isNum(of.runs) ? `开跑 ${num(of.runs)} 个${ENDS.filter(([k]) => isNum(of[k])).map(([k, word]) => `，${word} ${num(of[k])} 个`).join('')}。` : null,
  ].filter(Boolean).map((x) => '- ' + x);
}

/** The table of the projects. A column nobody has a figure for is left out. */
function projectLines(rows, s, past) {
  const has = (f) => rows.some((p) => isNum(f(p))), line = (cells) => `| ${cells.join(' | ')} |`;
  const cols = [
    ['项目', (p) => p.name.replace(/\|/g, '\\|')],
    ['卡时', (p) => hrs(p.total)],
    compares(s, rows, past) ? [than(past), (p) => change(grown(p, past))] : null,
    has((p) => p.share) ? ['平均利用率', (p) => share(p.share ?? NaN)] : null,
    has((p) => p.idle) ? ['没用上', (p) => p.idle === null ? '—' : cardsText(p.idle) + ' 张'] : null,
    ...ENDS.filter(([k]) => has((p) => p.of[k])).map(([k, word]) => [word, (p) => num(p.of[k])]),
  ].filter(Boolean);
  return [line(cols.map((c) => c[0])), '|---|' + '---:|'.repeat(cols.length - 1), ...rows.map((p) => line(cols.map((c) => c[1](p))))];
}

/** The day with the most and the one with the fewest. Today is not over and would always be the last. */
function extremes(m) {
  const days = m.whole.slice().sort((x, y) => y.total - x.total), say = (name, d) => `- ${name}：${dayName(d)}，${hrs(d.total)} 卡时。`;
  return days.length > 2 ? ['', '## 每天', '', say('最多', days[0]), say('最少', days[days.length - 1])] : [];
}

/** The few kinds of Markdown the report is written in: headings, lists, tables and paragraphs. */
function blocksOf(text) {
  const out = [];
  let open = null;
  for (const raw of text.split('\n')) {
    const line = raw.trim(), title = /^(#{1,3}) +(.*)/.exec(line), item = /^[-*] +(.*)/.exec(line), kind = !line ? null : title ? 'h' : item ? 'ul' : line[0] === '|' ? 'table' : 'p';
    if (!open || open.kind !== kind || kind === 'h') { open = kind && { kind, level: title ? title[1].length : 0, lines: [] }; if (open) out.push(open); }
    if (open) open.lines.push(title ? title[2] : item ? item[1] : line);
  }
  return out;
}

const cellsOf = (line) => line.replace(/\\\|/g, '\u0000').replace(/^\||\|$/g, '').split('|').map((c) => c.replace(/\u0000/g, '|').trim());
const rich = (text) => text.split(/(\*\*[^*]+\*\*)/).map((s, i) => i % 2 ? h('b', { key: i }, s.slice(2, -2)) : s);

function block(b, i) {
  if (b.kind === 'h') return h(b.level === 1 ? 'h2' : 'h3', { key: i }, b.lines[0]);
  if (b.kind === 'ul') return h('ul', { key: i }, b.lines.map((t, k) => h('li', { key: k }, rich(t))));
  if (b.kind === 'p') return h('p', { key: i }, rich(b.lines.join('')));
  const rows = b.lines.map(cellsOf), ruled = rows[1] && rows[1].every((c) => /^:?-+:?$/.test(c)), cls = (c) => ruled && /-:$/.test(rows[1][c]) ? 'num' : '';
  return h('table', { key: i, class: 'table is-dense' }, ruled ? h('thead', null, h('tr', null, rows[0].map((t, c) => h('th', { key: c, class: cls(c) }, t)))) : null,
    h('tbody', null, rows.slice(ruled ? 2 : 0).map((r, k) => h('tr', { key: k }, r.map((t, c) => h('td', { key: c, class: cls(c) }, rich(t)))))));
}
