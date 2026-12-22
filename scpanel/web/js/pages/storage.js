/* 存储: until when AFS can still be written, drawn as the memory it is, and what takes the space in the object storage. */

import { h, classes } from '../core/dom.js';
import { invalidate, local } from '../core/app.js';
import { post } from '../core/api.js';
import { loadSnapshot, state, use } from '../core/data.js';
import { ago, bytes, bytesParts, clamp, clock, coarse, dayOf, isNum, midnight, monthDay, now, num, pct, pctText, spanSec, stamp, sum, TB, weekday, when } from '../core/format.js';
import { range, setRange } from '../core/range.js';
import { go } from '../core/router.js';
import { kindOf, saidAbove } from '../core/status.js';
import { lastAt, told } from '../charts/core.js';
import { Added, Level } from '../charts/level.js';
import { levelIcon, longName, since, swatch } from '../parts/bits.js';
import { button, seg } from '../parts/controls.js';
import { command } from '../parts/form.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { togglePop } from '../parts/pop.js';
import { sockets } from '../parts/sockets.js';
import { toast } from '../parts/toast.js';

const HOUR = 3600, DAY = 86400, GB = 1024 ** 3, MB = 1024 ** 2;

/* How many days are told. */
const RANGES = [7, 14, 30];
const shown = () => range('storage_days', 14, RANGES, 'days');
export const tools = () => seg({ label: '看多少天', value: shown(), options: RANGES.map((n) => [n, n + ' 天']), onChange: (n) => setRange('storage_days', n, 'days') });

const st = local('storage', { busy: false, ready: 0, over: null, open: null });

export function view() {
  const { afs, aoss } = state.snap, days = shown(), counted = !!(aoss && aoss.enabled && aoss.buckets.length), read = !!(afs && isNum(afs.used_bytes) && afs.quota_bytes > 0);
  const a = use('/api/history', { hours: days * 24 }, { every: 300 }), past = use('/api/aoss/history', { hours: days * 24 }, { every: 600 });
  // The day it is full must not move with the days that are told: it always goes by the last two weeks.
  const weeks = days === 14 ? a : use('/api/history', { hours: 14 * 24 }, { every: 300, slot: 'afs-weeks' });
  const sides = [read ? disk(afs, a, weeks.data || a.data, days) : noDisk(counted), counted ? objects(aoss, past, days, !read) : noObjects(aoss)];
  return counted && !read ? sides.reverse() : sides;         // the one with something to show comes first, the line about the other below it
}

/* ------------------------------------------------- amounts, written one way */

/** Two figures that count and no more, for what is only an estimate: ["38", "GB"], ["1.2", "TB"], ["510", "MB"]. */
function roughly(b) {
  const g = Math.abs(b) / GB;
  if (g >= 1000) return [num(g / 1024, 1), 'TB'];
  const v = g < 1 ? g * 1024 : g, step = 10 ** Math.max(0, Math.floor(Math.log10(Math.max(1, v))) - 1);
  return [num(Math.round(v / step) * step), g < 1 ? 'MB' : 'GB'];
}
const STILL = GB / 10;          // a change smaller than this is none
function change(b) {
  const [n, unit] = roughly(b);
  return Math.abs(b) < STILL ? ['持平', ''] : [(b > 0 ? '+' : '−') + n, unit];
}
/** How many: ["30.1", "万"] from `from` on, to the last one below it. */
const many = (n, from = 1e5) => n >= 1e8 ? [num(n / 1e8, 1), '亿'] : n >= from ? [num(n / 1e4, n < 1e6 ? 1 : 0), '万'] : [num(n), ''];
const text = (parts) => parts.filter(Boolean).join(' ');
const count = (n) => text(many(n, 1e6));
/** What a cell of a drawing stands for. */
const cellText = (one) => one >= TB / 10 ? `${num(one / TB, 1)} TB` : one >= GB ? text(roughly(one)) : bytes(one);

/* ---------------------------------------------------------------------- AFS */

const made = new WeakMap(), NONE = {};

const readings = (d) => (d && d.points || []).filter((q) => isNum(q.afs_used));

/** What the picture of AFS needs, once per reading and answer: the chart keeps its drawing as long as it gets the same object. `weeks`
 *  is the answer about the last two weeks, by which the day it is full is told. */
function model(afs, a, weeks, days) {
  const t = now(), of = [afs.used_bytes, afs.quota_bytes, afs.growth_bytes_per_day, afs.level_bytes, afs.days_to_full, afs.full_from, afs.full_to, days, !!a.error, Math.floor(t / 600)].join();
  const key = a.data || NONE, old = made.get(key);
  if (old && old.of === of && old.weeks === weeks) return old;
  const quota = afs.quota_bytes, step = stepOf(afs), growth = afs.growth_bytes_per_day, rate = !isNum(growth) ? null : Math.abs(growth) < STILL ? 0 : growth, points = readings(a.data), long = readings(weeks);
  const course = points.length ? steps(points, step, afs.used_bytes, t) : null, since = Math.max(t - 7 * DAY, afs.growth_since || 0, course ? course[0][0] : 0), size = (b) => step < TB / 20 && Math.abs(b) < TB ? bytes(b) : coarse(b, quota);
  const m = { of, weeks, days, now: t, quota, ...rowOf(quota), cells: 10, course, size, step, week: Math.max(1, Math.round((t - since) / DAY)), since, rate, ...levelOf(afs, step, rate, long, t), jumps: jumps(points, step, quota) };
  m.fresh = rate > 0 ? rate * (t - since) / DAY : 0;
  m.outlook = outlook(afs, m, long);
  m.due = m.outlook.due || null;
  m.names = namesOf(afs, a, m);
  m.freeing = freeingOf(m);
  made.set(key, m);
  return m;
}

/** The step in which the platform reports the amount, 0 where it is exact. Before 1.0 the backend did not say it. */
const stepOf = (afs) => afs.step_bytes === undefined ? (afs.quota_bytes >= TB ? TB / 10 : 0) : afs.step_bytes || 0;

/** The size of a row: a round one of which at most 32 make up the quota, and the unit it is round in. */
function rowOf(quota) {
  const base = quota >= 0.3 * TB && Math.abs(quota / TB * 10 - Math.round(quota / TB * 10)) < 0.01 ? TB : GB;
  return { base, row: base * ([0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find((s) => quota / (s * base) <= 32.01) || 10000) };
}

/** What is written now, and between which amounts that can be. The platform tells it in steps of 0.1 TB, which are days apart. But at the
 *  moment its reading rose (`rose`, as closely as that is known) it was just at `low`, and since then it has grown at the present pace.
 *  Before 1.0 the backend did not say the level: then it follows from that, or, where nobody saw it rise, from the day it is full. */
function levelOf(afs, step, rate, points, t) {
  const at = (b) => Math.round(b / step), used = Math.min(step ? at(afs.used_bytes) * step : afs.used_bytes, afs.quota_bytes), low = used - step / 2, high = Math.min(afs.quota_bytes, used + step / 2);
  if (afs.used_bytes >= afs.quota_bytes) return { level: afs.quota_bytes, low, high, rose: null };
  if (isNum(afs.level_bytes)) return { level: clamp(afs.level_bytes, low, high), low, high, rose: isNum(afs.rose_at) ? [afs.rose_at, afs.rose_at] : null };
  let i = step && rate > 0 ? points.length - 1 : -1;
  while (i >= 0 && at(points[i].afs_used) === at(used)) i--;
  const rose = i >= 0 && at(points[i].afs_used) === at(used) - 1 ? [points[i].t, i + 1 < points.length ? points[i + 1].t : t] : null;
  const level = rose ? low + rate * (t - (rose[0] + rose[1]) / 2) / DAY : rate > 0 && afs.days_to_full > 0 ? afs.quota_bytes - afs.days_to_full * rate : used;
  return { level: clamp(level, low, high), low, high, rose };
}

/** How fast and how slowly it may go on. What was written since `since` is known to half a step, so a day may bring `off` more or less;
 *  and there were days in the last two weeks that brought most and least: two of them, or half as many as are left. */
function paces(points, m) {
  const { step, rate, now: t } = m, span = clamp((m.quota - m.level) / rate / 2, 2, 5) * DAY, off = Math.round(step / 2 / Math.max(0.5, (t - m.since) / DAY) / GB) * GB, line = [];
  points.forEach((q, i) => {
    if (!step) { line.push([q.t, q.afs_used]); return; }
    const a = i ? Math.round(points[i - 1].afs_used / step) : 0, b = Math.round(q.afs_used / step), half = b > a ? 0.5 : -0.5, x = i ? (points[i - 1].t + q.t) / 2 : 0;
    if (i && a !== b) line.push([x, (a + half) * step], [x, (b - half) * step]);
  });
  line.push([t, m.level]);
  const at = (x) => { const k = lastAt(line, x, (q) => q[0]), a = line[k], b = line[k + 1] || a; return a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0] || 1); };
  let fast = rate + off, slow = rate - off;
  for (const [k] of line) for (const x of [k, k - span]) if (x >= line[0][0] && x + span <= t + 1) { const by = (at(x + span) - at(x)) / span * DAY; fast = Math.max(fast, by); slow = Math.min(slow, by); }
  return { fast, slow: Math.max(slow, rate / 4), off: fast === rate + off && slow === rate - off ? off : null };
}

/** The readings as steps [t, bytes]; the last one is the present. */
function steps(points, step, used, t) {
  const out = [], round = (b) => step ? Math.round(b / step) * step : b;
  for (const q of points) { const b = round(q.afs_used); if (!out.length || out[out.length - 1][1] !== b) out.push([q.t, b]); }
  out.push([t, round(used)]);
  return out;
}

/** What went up or down at once, within two hours. One step of the platform may be no more than rounding. */
function jumps(points, step, quota) {
  const least = Math.max(1.5 * step, quota / 25), out = [];
  for (let i = 1, j = 0; i < points.length; i++) {
    while (j < i - 1 && points[i].t - points[j].t > 2 * HOUR) j++;
    const t = points[i].t, from = points[j].afs_used, to = points[i].afs_used, last = out[out.length - 1];
    if (Math.abs(to - from) < least || t - points[j].t > 6 * HOUR) continue;
    if (last && t - last.t < 3 * HOUR && to > from === last.by > 0) { last.by = to - last.from; last.t = t; } else out.push({ t, from, by: to - from });
  }
  return out;
}

/** What the present pace comes to: `kind`, what is said of it, and the day it is full where there is one, as closely as that is known. */
function outlook(afs, m, points) {
  const n = (m.quota - m.level) / m.rate, jump = afs.jump_bytes;
  if (afs.used_bytes >= m.quota) return { kind: 'full', said: `${m.size(m.quota)} 的配额用完了` };
  if (m.rate === null) return { kind: 'early', said: jump ? `刚${jump < 0 ? '腾出' : '写入'} ${text(roughly(jump))}，过一天才看得出快慢` : '记录还太短，看不出快慢' };
  if (!(m.rate > 0)) return { kind: m.rate ? 'falls' : 'flat', said: `近 ${m.week} 天${m.rate ? '在变少' : '几乎没有变'}` };
  if (n > 1100) return { kind: 'far', said: '照现在的速度，3 年也写不满' };
  // The bell goes by what the backend says, so this does as well. Before 1.0 it did not say it: then it goes on from the moment the
  // reading rose, or, where that is not known, from now with half a step more or less.
  const given = isNum(afs.full_from) && isNum(afs.full_to), pace = given ? {} : paces(points, m), on = (x, b, rate) => x + Math.max(0, m.quota - b) / rate * DAY, t = given ? m.now + afs.days_to_full * DAY : on(m.now, m.level, m.rate);
  const from = given ? afs.full_from : Math.max(on(m.now, m.high, pace.fast), m.rose ? on(m.rose[0], m.low, pace.fast) : 0), to = given ? afs.full_to : on(m.rose ? m.rose[1] : m.now, m.low, pace.slow);
  const kind = dayOf(t) === dayOf(m.now) ? 'today' : n <= 60 ? 'day' : n <= 330 ? 'month' : 'year';
  const span = { today: '不到 1 天', day: `还有 ${num(Math.round((midnight(t) - midnight(m.now)) / DAY))} 天`, month: `还有 ${num(n / 30)} 个月`, year: `还有 ${num(n / 365, 1)} 年` }[kind];
  return { kind, said: `照现在的速度，${span}`, due: { t, from: Math.min(from, t), to: Math.max(to, t), ...pace } };
}
/** The day as it is written everywhere: 12-26, 3 月, 2028 年. */
const dayText = ({ kind, due: { t } }) => { const d = new Date(t * 1000); return { today: '今天', day: monthDay(t), month: `${d.getMonth() + 1} 月`, year: `${d.getFullYear()} 年` }[kind]; };
const about = (o) => o.kind === 'today' ? '今天' : `约 ${dayText(o)}`;
/** Between which days that can be; nothing where it is one day, or where days are not what is spoken of. */
const between = ({ kind, due }) => kind === 'day' && monthDay(due.from) !== monthDay(due.to) ? `${monthDay(due.from)} 到 ${monthDay(due.to)}` : null;

/** The earliest day, when it counts: with less than a week left, and where it is another one. */
const soonest = ({ kind, due }, t) => kind !== 'day' || due.t - t > 7 * DAY || dayOf(due.from) === dayOf(due.t) ? null : { [dayOf(t)]: '今天', [dayOf(t + DAY)]: '明天' }[dayOf(due.from)] || monthDay(due.from);

function namesOf(afs, a, m) {
  const { size, course, outlook: o } = m, past = course && course[0][0] <= m.now - 0.9 * m.days * DAY ? '' : a.error && (a.old || !course) ? '没有取到以前的' : course ? `${monthDay(course[0][0])} 起有记录` : '';
  const used = size(afs.used_bytes), all = bytes(m.quota), cell = `一格 ${cellText(m.row / 10)}`;
  return { limit: [`我的配额 ${all}，已用 ${used}，${cell}`, `已用 ${used} / ${all}，${cell}`, `已用 ${used} / ${all}`], calendar: m.due ? '哪天写到哪一格' : null,
    fresh: m.fresh > 0 ? `近 ${m.week} 天写入 ${text(roughly(m.fresh))}` : null, due: m.due ? `${about(o)}写满`.replace(/(\d)写/, '$1 写') : null, range: m.due ? between(o) : null, past };
}

/** What it brings to free as much as a row of the picture holds, and then every five of them; nothing while that is months away. */
function freeingOf(m) {
  const { kind } = m.outlook, full = kind === 'full', from = full ? m.now : kind === 'today' || kind === 'day' ? m.due.t : null, note = ['删旧的检查点，或者搬去对象存储', '删旧检查点，或搬去对象存储'];
  const rows = (n) => { const v = Math.round(n * m.row / m.base * 1000) / 1000; return m.base === TB && v < 1 ? v * 1000 * GB : v * m.base; };
  if (from === null) return [];
  if (!(m.rate > 0)) return [{ by: rows(1), words: ['先腾出一些地方'], note }];
  return [1, 5, 10, 15, 20, 25, 30].map(rows).filter((by) => by < m.level).map((by, i) => {
    const days = by / m.rate, amount = `腾出 ${text(roughly(by))}`, t = from + days * DAY, d = new Date(t * 1000);
    return i ? { by, words: [amount, `撑到约 ${t - m.now > 300 * DAY ? `${d.getFullYear()} 年 ${d.getMonth() + 1} 月` : monthDay(t)}`] }
      : { by, words: [amount, `${full ? '能写' : '多撑'} ${days < 1 ? `${num(Math.max(1, days * 24))} 小时` : `${num(days, days < 2 ? 1 : 0)} 天`}`], note };
  });
}

function disk(afs, a, weeks, days) {
  const m = model(afs, a, weeks, days), src = state.snap.sources.afs;
  return panel({ id: 'afs', class: 'afs is-lead', name: 'AFS 用量', label: 'AFS', start: lead(afs, m),
    table: m.course ? () => ({ head: ['从什么时候起', { text: '已用（TB）', num: true, digits: 1 }, { text: '变化（TB）', num: true, digits: 1 }], rows: m.course.slice(0, -1).map(([t, b], i, all) => [stamp(t), b / TB, i ? (b - all[i - 1][1]) / TB : null]).reverse() }) : null,
  }, src && src.ok === false && !saidAbove(src.error) ? h('p', { class: 'afs-late' }, levelIcon('warning'), `${kindOf(src.error_kind, src.error) || '没有取到'}，这是${isNum(src.updated_at) ? ` ${ago(src.updated_at)}` : '上一次'}取到的`) : null,
  h('div', { class: classes('fill', a.old && 'is-old') }, h(Level, { label: spoken(afs, m), height: 'fill', class: 'layers', data: m, tip: (x) => tipOf(x, m), reach: 7 * DAY, onPick: (t) => go('timeline', { from: Math.round(t - 2 * HOUR), to: Math.round(Math.min(now(), t + 2 * HOUR)) }) })));
}

/** The date in large figures, or, without one, what is left. */
function lead(afs, m) {
  const o = m.outlook, d = m.due && new Date(m.due.t * 1000), found = (state.snap.insights || []).find((x) => x.kind === 'afs') || (state.snap.alerts || []).find((x) => x.kind === 'afs_high'), free = roughly(m.quota - m.level), first = m.due ? soonest(o, m.now) : null, used = pct(afs.used_pct);
  const big = { day: () => [d.getMonth() + 1, '月', d.getDate(), '日'], month: () => [d.getMonth() + 1, '月'], year: () => [d.getFullYear(), '年'] }[o.kind], word = { today: '今天', full: '写满了' }[o.kind];
  return h('div', { class: classes('lead', o.kind === 'day' && String(d.getMonth() + 1).length + String(d.getDate()).length > 2 && 'is-long') },
    h('b', { key: 'big', class: classes('num big', word && 'is-word'), tabindex: word === '写满了' ? null : '0', ...(word === '写满了' ? {} : told(() => m.due ? dueTip(m) : freeTip(afs, m))) }, word ? null : h('small', null, '约'), word || (big ? big() : free).map((x, i) => i % 2 ? h('i', { key: i }, x) : String(x))),
    h('div', { key: 'cap', class: 'lead-cap' }, h('small', null, o.said), h('span', { class: 'afs-what', tabindex: '0', ...told(() => whatTip(afs)) }, o.kind === 'full' ? levelIcon('critical') : found && found.level !== 'info' ? levelIcon(found.level) : null, m.due ? 'AFS 写满' : o.kind === 'full' ? 'AFS 写不进去了' : 'AFS 还能写', first ? h('i', null, `最早 ${first}`) : null)),
    m.due ? fact('left', [...free, true], `还剩，已用 ${used}%`, () => freeTip(afs, m)) : o.kind === 'full' ? null : fact('used', [used, '%'], `已用 ${m.size(afs.used_bytes)}`),
    m.rate ? fact('rate', change(m.rate), `每天，近 ${m.week} 天`) : null,
    afs.files_quota > 0 && afs.used_files / afs.files_quota > 0.5 ? fact('files', [pct(100 * afs.used_files / afs.files_quota), '%'], '文件个数的上限') : null);
}
/** A figure beside the lead, with 约 before it when it is an estimate. */
const fact = (key, [value, unit, rough], said, tip) => h('div', { key, class: `fact is-${key}`, ...(tip ? { tabindex: '0', ...told(tip) } : {}) }, h('b', { class: 'num' }, rough ? h('i', null, '约') : null, value, unit ? h('i', null, unit) : null), h('span', null, said));

/** What a stranger has to know: what this is, and what happens when it is full. */
const whatTip = (afs) => ({ title: 'AFS', note: '大家共用的硬盘，任务直接读写，每人有上限。写满以后什么都写不进去，在跑的任务会失败。平台只给总量，看不出是哪个文件夹在长。',
  rows: [isNum(afs.used_files) ? { name: '我的文件', value: `${text(many(afs.used_files))}个` } : null, afs.dir ? { name: '目录', value: afs.dir, dim: true } : null, afs.volume_id ? { name: '卷', value: afs.volume_id, dim: true } : null] });

/** By which paces the earliest and the latest day are told. */
function dueTip(m) {
  const { t, from, to, fast, slow, off } = m.due, at = (name, x, rate) => ({ name: rate ? `${name}，每天 ${text(roughly(rate))}` : name, value: dayAndWeek(x) }), days = between(m.outlook);
  return { title: `AFS ${m.names.due}`, note: !days ? null : !fast ? `平台按 ${m.size(m.step)} 一档报用量，所以差几天` : off ? `平台按 ${m.size(m.step)} 一档报用量，每天写多少只准到 ±${text(roughly(off))}` : '最早和最晚按近两周写得最多、最少的几天算',
    rows: days ? [at('最早', from, fast), at(`照近 ${m.week} 天`, t, m.rate), at('最晚', to, slow)] : [{ name: `近 ${m.week} 天每天`, value: text(change(m.rate)) }] };
}

/** How much room is left, and how that is known more closely than the platform tells it. */
function freeTip(afs, m) {
  const used = m.step ? m.size(afs.used_bytes) : bytes(afs.used_bytes), half = m.step / 2, all = { name: '配额', value: bytes(m.quota), dim: true }, fine = (b) => `${num(b / TB, 2)} TB`;
  const known = m.rose ? [{ name: `${when((m.rose[0] + m.rose[1]) / 2, m.now)} 换到 ${used}`, value: fine(m.low) }, { name: `照每天 ${text(roughly(m.rate))}，现在`, value: `约 ${fine(m.level)}` }] : [{ name: '已用', value: m.step ? `${num((afs.used_bytes - half) / TB, 2)} 到 ${fine(afs.used_bytes + half)}` : used }];
  return { title: `AFS 还剩约 ${text(roughly(m.quota - m.level))}`, note: m.step ? `平台按 ${m.size(m.step)} 一档报用量${m.rose ? '，换档的时候最准' : ''}` : null, rows: [...known, all] };
}

function spoken(afs, m) {
  const said = `AFS 已用 ${m.size(afs.used_bytes)}，配额 ${m.size(m.quota)}`, first = m.due && soonest(m.outlook, m.now);
  return m.due ? `${said}，近 ${m.week} 天每天多 ${text(roughly(m.rate))}，照这样${m.names.due}${first ? `，最早 ${first}` : ''}` : `${said}，${m.outlook.said}`;
}

const dayAndWeek = (t) => `${monthDay(t)} ${weekday(t)}`;
function tipOf(x, m) {
  if (x.t !== undefined) {
    const ahead = x.t > m.now, title = ahead ? dayAndWeek(x.t) : when(x.t, m.now), foot = !ahead && x.t > m.now - 7 * DAY ? '点一下看那时候在跑的任务' : null;
    if (x.level === null) return { title, note: ahead ? '看不出快慢' : '没有记录', foot };
    if (ahead && x.level >= m.quota) return { title, note: '照现在的速度，这时候已经写满' };
    return { title, at: ahead ? null : x.t, rows: [{ name: ahead ? '照现在的速度' : '已用', value: ahead ? `约 ${m.quota >= TB ? `${num(x.level / TB, 2)} TB` : bytes(x.level)}` : m.size(x.level) }, { name: '还剩', value: `约 ${text(roughly(m.quota - x.level))}`, dim: true }], foot };
  }
  if (x.free) return { title: '还空着', rows: x.at === null ? [] : [{ name: '照现在的速度写到这里', value: x.at - m.now < 2 * DAY ? when(x.at, m.now) : dayAndWeek(x.at) }] };
  return { title: `${m.size(x.from)} 到 ${m.size(x.to)}`, rows: [{ name: '写入', value: x.at !== null ? when(x.at, m.now) : m.course ? `${monthDay(m.course[0][0])} 以前` : '没有记录' }, { name: '腾到这里，要删', value: `约 ${text(roughly(x.freed))}` },
    x.until ? { name: '就能撑到', value: `约 ${x.until - m.now > 300 * DAY ? dayOf(x.until) : dayAndWeek(x.until)}` } : null] };
}

/** Without a number from AFS, or without a limit: a line while the object storage has something to show, else the memory without anything in it. */
function noDisk(narrow) {
  const { sources, afs, config } = state.snap, src = sources.afs || {}, fill = { text: '去设置', run: () => go('settings', { at: 'connection' }) }, check = { text: '自检', run: () => go('settings', { section: 'check' }) }, late = src.enabled !== false && src.ok !== false && !src.ok;
  const grows = afs && isNum(afs.growth_bytes_per_day) && Math.abs(afs.growth_bytes_per_day) >= STILL ? `，近 7 天每天 ${text(change(afs.growth_bytes_per_day))}` : '';
  const [title, note, action] = src.enabled === false ? ['还不知道看哪个 AFS 目录', config.user_name ? '有任务挂过 AFS 以后会自己认出来，也可以在设置里填上' : '先填账号，才认得出哪个是我的目录', fill]
    : afs && isNum(afs.used_bytes) ? [`AFS 已用 ${bytes(afs.used_bytes)}`, `平台没有给配额，看不出什么时候写满${grows}`]
    : src.ok === false ? ['没有取到 AFS 用量', saidAbove(src.error) ? null : `${kindOf(src.error_kind, src.error) || '出错'}：${src.error || '没有说明'}`, check]
    : late ? ['正在读取 AFS 用量'] : ['没有找到这个 AFS 目录', '卷里没有它的配额，在设置里核对一下 AFS 目录', fill];
  return narrow ? strip('afs', title, note, action) : h('section', { key: 'afs', class: 'panel afs is-lead', 'aria-label': 'AFS' }, sockets(title, { note, action, class: late && 'is-late' }));
}

const strip = (key, title, note, action) => h('section', { key, class: `panel ${key} is-strip`, 'aria-label': title }, icon('storage'), h('b', null, title), h('p', null, note || null), action ? button(action.text, action.run) : null);

/* ------------------------------------------------------------ object storage */

const KEYLESS = new Set(['no_credentials', 'bad_credentials', 'invalid_key', 'signature']);   // what another key puts right
/* The reason of an error in a few words; the backend's hint, which also says what to do, opens from it. */
const REASONS = { denied: '从这台电脑列不出来', no_bucket: '没有这个名字的桶', region: '区域填得不对', redirect: '地址或区域填得不对', unreachable: '连不上 AOSS', timeout: '等了太久没有回音', tls: '证书没有通过校验', rate_limited: '请求太密，要慢一点', server: 'AOSS 那边出错了', cut_off: '列到一半断了，会从头再列', parse: '看不懂它的回答', clock_skew: '这台电脑的时间不准' };
const toStore = { text: '去设置', run: () => go('settings', { at: 'store' }) };
const noObjects = (a) => a && a.enabled ? strip('os', '还没有填存储桶', '填上桶名，就能看到每个文件夹占多少', toStore) : strip('os', '对象存储没有打开', '打开以后定时把桶列一遍，看每个文件夹占多少，只读不写', toStore);

/** A bucket as the list shows it. Before 1.0 the backend did not say which folders are lower bounds: then all of a capped scan are. */
function bucketOf(b) {
  const s = b.scan, cut = !!(s && s.truncated), row = (x, name, n = 1) => ({ name, n, bytes: x.bytes, objects: x.objects, least: x.truncated === undefined ? cut : x.truncated });
  const all = s ? s.folders.map((f) => row(f, f.name || (b.prefix ? '直接放在这一层' : '直接放在桶里'))) : [];
  if (s && s.other) all.push(row(s.other, `另外 ${num(s.other.folders)} 个文件夹`, s.other.folders));
  return { of: b, name: b.spec, scan: s, cut, all, rows: gathered(all, s ? s.total_bytes : 0), total: s ? s.total_bytes : -1, pass: b.pass || null, running: b.state === 'running', error: b.error && b.error.kind ? b.error : null };
}

/** The large folders each for itself; those of which not even a hair would be seen, together. */
function gathered(all, total) {
  const small = all.filter((r) => r.bytes < total * 0.005);
  if (small.length < 2) return all;
  return [...all.filter((r) => !small.includes(r)), { name: `其他 ${num(sum(small, (r) => r.n))} 个`, small, bytes: sum(small, (r) => r.bytes), objects: sum(small, (r) => r.objects), least: small.some((r) => r.least) }];
}

function objects(a, past, days, leads) {
  const list = a.buckets.map(bucketOf).sort((x, y) => !!y.error - !!x.error || y.total - x.total || (x.name < y.name ? -1 : 1)), known = list.filter((b) => b.scan);
  return panel({ id: 'objects', class: classes('os', leads && 'is-lead'), name: '对象存储', label: '对象存储', start: total(list, known, leads), table: known.length ? () => tableOf(known) : null },
    keyless(list, a) || h('div', { class: 'os-body' }, daily(past, days), folders(list, known, a), foot(list, known, a)));
}

const WHAT = () => ({ title: '对象存储', note: '按文件存取，容量大，适合放不常用的' });
function total(list, known, leads) {
  const only = list.length === 1 ? list[0] : null, [value, unit] = bytesParts(sum(known, (b) => b.total)), [n, of] = many(sum(known, (b) => b.scan.objects), 1e6);
  return h('div', { class: 'lead' }, known.length ? h('b', { key: 'total', class: classes('num', leads ? 'big' : 'os-total') }, list.some((b) => !b.scan || b.cut) ? h('small', null, '至少') : null, value, h('i', null, unit)) : null,
    h('div', { key: 'cap', class: 'lead-cap' }, h('small', null, only ? '对象存储' : `${num(list.length)} 个桶${known.length && known.length < list.length ? `里的 ${num(known.length)} 个` : ''}`, known.length ? h('i', null, `，${n} ${of}个对象`) : null), h('span', { tabindex: '0', ...told(WHAT) }, only ? longName(only.name) : '对象存储')));
}

/* The folders of a bucket from the largest on; what comes after the third is told apart by its place. */
const toneOf = (i) => `var(--m${Math.max(0, 3 - i)})`;

function folders(list, known, a) {
  const most = Math.max(1, ...known.map((b) => b.total)), single = list.length === 1;
  const first = list.find((b) => b.rows.length), heads = h('div', { key: 'heads', class: 'os-row is-heads' }, ['文件夹', '对象', '平均', '大小', '占比'].map((t, i) => h('span', { key: i }, t)));
  return h('div', { class: 'os-list', 'data-scroll': true, 'data-fade': true, tabindex: '0', role: 'group', 'aria-label': '每个文件夹占多少' },
    list.map((b) => h('section', { key: b.name, class: classes('os-bucket', b.of.stale && 'is-stale') }, single ? null : title(b), standing(b, a), b.rows.length ? [bar(b, most), b === first ? heads : null, rows(b)] : slots(b, single ? 6 : 2))));
}

/** The name of a bucket, how fast it grows, and how much it holds or when that will be known. */
function title(b) {
  const grows = b.scan && b.scan.objects ? b.scan.growth_bytes_per_day : null, [value, unit] = b.scan ? bytesParts(b.total) : [];
  return h('header', { class: 'os-title' }, b.error ? levelIcon('warning') : null, h('h3', null, longName(b.name)), h('span', null, b.error ? b.error.label : isNum(grows) ? Math.abs(grows) < STILL ? '近 7 天没有变' : `每天 ${text(change(grows))}` : null),
    b.scan ? h('b', { class: 'num' }, b.cut ? h('i', { key: 'least', class: 'is-before' }, '至少') : null, value, h('i', { key: 'unit' }, unit)) : again(b));
}
const again = (b) => { const t = b.of.next_at > now() ? clock(b.of.next_at) : null; return t ? h('span', { class: 'os-again' }, t + (b.error ? ' 再试' : b.cut ? ' 接着数' : ' 开始扫')) : null; };

/** What is to be said of a bucket besides its numbers: why it could not be read, or that it was not read to the end. */
function standing(b, a) {
  const e = b.error, line = e && KEYLESS.has(e.kind) && a.credentials && a.credentials.key_command, words = saying(b);
  const why = e && !line ? h('button', { key: 'why', type: 'button', onclick: (ev) => togglePop('os-why', ev.currentTarget, () => h('div', { class: 'os-hint' }, h('b', null, e.label), h('p', null, e.hint)), { label: '为什么没有数', focus: false }) }, REASONS[e.kind] || e.label, icon('right')) : null;
  return [why || words ? h('p', { key: 'say', class: 'os-say' }, why, words ? h('span', { key: 'words' }, words) : null) : null, line ? h('div', { key: 'key', class: 'os-key' }, command(line)) : null];
}
function saying(b) {
  const s = b.scan, p = b.pass;
  if (b.of.elsewhere) return '另一份面板正在扫描';
  if (!s) return b.running ? '正在扫第一遍，扫完就有数' : b.error || b.of.next_at > now() ? null : '还没有扫过';
  if (b.cut) return p ? `第一遍还没扫完，数到 ${p.at || '一半'}` : `只数了前 ${num(s.pages || s.max_pages)} 页，没有数完`;
  return !s.objects ? '桶是空的' : b.of.stale ? [since(s.finished_at), '的数'] : null;
}

/** A bucket as one bar, all of them on one scale, cut by its folders. What was not counted to the end stays open there. */
function bar(b, most) {
  return h('div', { key: 'bar', class: classes('os-bar', b.total < most / 8 && 'is-short'), style: { width: `${100 * b.total / most}%` }, role: 'img', 'aria-label': b.rows.map((r) => `${r.name} ${bytes(r.bytes)}`).join('，'), onpointerleave: () => st.set({ over: null }) },
    b.rows.map((r, i) => h('i', { key: r.name, class: classes(st.over && st.over !== b.name + r.name && 'is-back'), style: { 'flex-grow': Math.max(r.bytes, b.total / 1000), '--c': toneOf(i) }, ...lights(b, r), ...told(() => folderTip(b, r)) })), b.cut ? h('u', { key: 'more', ...told(() => ({ title: '后面还没有数到', note: saying(b) })) }) : null);
}
const lights = (b, r) => ({ onpointerenter: () => st.set({ over: b.name + r.name }) });
const share = (b, r) => b.cut ? null : pctText(100 * r.bytes / (b.total || 1));
function folderTip(b, r) {
  const rest = r.small ? r.small.slice().sort((x, y) => y.bytes - x.bytes) : null;
  return { title: r.name, note: b.name, rows: rest ? [...rest.slice(0, 8).map((x) => ({ name: x.name, value: bytes(x.bytes) })), rest.length > 8 ? { name: `另外 ${num(rest.length - 8)} 个`, value: bytes(sum(rest.slice(8), (x) => x.bytes)), dim: true } : null]
    : [{ name: '大小', value: (r.least ? '至少 ' : '') + bytes(r.bytes) }, b.cut ? null : { name: '占这个桶', value: share(b, r) }, { name: '对象', value: num(r.objects) }, r.objects ? { name: '平均一个', value: bytes(r.bytes / r.objects), dim: true } : null] };
}

function rows(b) {
  const open = st.open === b.name, line = (r, i, inner) => {
    const inside = [h('span', { key: 'name', class: 'os-name' }, inner ? null : swatch(toneOf(i)), longName(r.name), r.small ? icon('chevron') : null), h('span', { key: 'n' }, count(r.objects)), h('span', { key: 'mean' }, r.objects ? bytes(r.bytes / r.objects) : '—'), h('b', { key: 'size' }, r.least ? h('i', null, '≥ ') : null, bytes(r.bytes)), h('span', { key: 'share' }, share(b, r) || '—')];
    const o = { key: (inner ? 'in ' : '') + r.name, class: classes('os-row os-folder', inner ? 'is-inner' : st.over === b.name + r.name && 'is-lit'), ...lights(b, inner || r), onpointerleave: () => st.set({ over: null }) };
    return r.small ? h('button', { type: 'button', ...o, 'aria-expanded': String(open), onclick: () => st.set({ open: open ? null : b.name }) }, inside) : h('div', o, inside);
  };
  return b.rows.map((r, i) => [line(r, i), r.small && open ? r.small.map((x) => line(x, i, r)) : null]);
}

/** Empty places for what is still being counted. */
function slots(b, n) {
  return !b.scan && (b.running || b.of.state === 'pending') ? h('div', { key: 'slots', class: 'os-slots', 'aria-hidden': 'true' }, [100, 74, 51, 33, 18, 9].slice(0, n).map((w) => h('i', { key: w, style: { width: w + '%' } }))) : null;
}

/** The key is the same for all buckets: without one, and without any numbers, that is all there is to say. */
function keyless(list, a) {
  const e = list.map((b) => b.error).find((x) => x && KEYLESS.has(x.kind)), line = a.credentials && a.credentials.key_command;
  if (!e || !line || list.some((b) => b.scan)) return null;
  const { exists, readable } = a.credentials, title = e.kind !== 'no_credentials' ? e.label : exists && !readable ? '读不了 AOSS 密钥' : exists ? '文件里没有要用的 AOSS 密钥' : '还没有 AOSS 密钥';
  return h('div', { class: 'os-none' }, icon('log'), h('h3', null, title), exists && e.hint ? h('p', { key: 'why' }, e.hint) : [h('p', { key: 'how' }, '在终端里运行这一句，按提示输入'), command(line)]);
}

/** The exact figures; shares and means follow from them and are in the list. */
function tableOf(known) {
  const cut = known.some((b) => b.cut);
  return { head: ['桶', '文件夹', { text: '大小（MB）', num: true, digits: 0 }, { text: '对象', num: true }, cut && '数完了吗'].filter(Boolean),
    rows: known.flatMap((b) => b.all.map((r) => [b.name, r.name, r.bytes / MB, r.objects, ...(cut ? [r.least ? '没有' : '是'] : [])])) };
}

/* what every day added to the buckets and took from them, as far as they were counted to the end */

const counted = new WeakMap();
const dayStart = (k) => { const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + k); return d.getTime() / 1000; };

function addedOf(answer, days) {
  const of = days + dayOf(now());
  let m = counted.get(answer);
  if (m && m.of === of) return m;
  const lists = Object.entries(answer.buckets || {}).map(([name, l]) => ({ name, l: l.filter((q) => !q.truncated) })).filter((x) => x.l.length > 1).sort((x, y) => y.l[y.l.length - 1].bytes - x.l[x.l.length - 1].bytes), at = (l, t) => l[Math.max(0, lastAt(l, t, (q) => q.t))].bytes;
  const all = Array.from({ length: days }, (_, i) => {
    const t = dayStart(i + 1 - days), end = dayStart(i + 2 - days), parts = lists.filter((x) => x.l[0].t < end).map((x) => ({ name: x.name, by: at(x.l, end) - at(x.l, t), all: at(x.l, end) }));
    return { key: t, missing: !parts.length, parts, up: sum(parts, (q) => Math.max(0, q.by)), down: -sum(parts, (q) => Math.min(0, q.by)), total: sum(parts, (q) => q.all) };
  });
  // Days before the first count say nothing; a week always has its place.
  const from = Math.max(0, all.findIndex((d) => !d.missing)), list = all.slice(Math.min(from, days - 7)), top = Math.max(...list.map((d) => Math.max(d.up, d.down)));
  const one = [MB, 10 * MB, 100 * MB, GB, 10 * GB, 100 * GB, TB, 10 * TB].find((b) => top / b <= 64) || 100 * TB;
  m = { of, days: list, one, any: all.some((d) => !d.missing) && top > 0, since: from ? all[from].key : null, sum: sum(list, (d) => d.up - d.down), name: (d, i) => i === list.length - 1 ? '今天' : monthDay(d.key), text: (b) => text(roughly(b)) };
  counted.set(answer, m);
  return m;
}

function daily(past, days) {
  const m = past.data ? addedOf(past.data, days) : null;
  if (!m || !m.any) return null;
  const span = m.since ? `${monthDay(m.since)} 起` : `近 ${days} 天`, said = text(change(m.sum));
  return h('div', { key: 'days', class: 'os-days' }, h('p', { class: 'os-cap' }, h('b', null, `${span} ${said}`), `每天多了多少，一格 ${cellText(m.one)}`),
    h('div', { class: classes('fill', past.old && 'is-old') }, h(Added, { label: `${span}对象存储 ${said}`, height: 'fill', class: 'layers', data: m, tip: addedTip })));
}
function addedTip(d) {
  const title = `${monthDay(d.key)} ${weekday(d.key)}`, by = (b) => Math.abs(b) < STILL ? '没有变' : text(change(b));
  return d.missing ? { title, note: '没有记录' } : { title, rows: [...(d.parts.length > 1 ? d.parts.map((q) => ({ name: q.name, value: by(q.by) })) : [{ name: '变化', value: by(d.up - d.down) }]), { name: '到这天一共', value: bytes(d.total), dim: true }] };
}

/* ----------------------------------------------------------------- scanning */

let ticking = 0;

/** When the buckets were counted, when that is done again, and doing it now. */
function foot(list, known, a) {
  const on = list.find((b) => b.pass && isNum(b.pass.progress)), tip = told(() => ({ title: '每个桶什么时候扫的', rows: list.map((b) => ({ name: b.name, value: [b.scan ? `${when(b.scan.finished_at)} 扫完${isNum(b.scan.duration_s) ? `，用了 ${spanSec(b.scan.duration_s)}` : ''}` : '还没有扫成', b.error && isNum(b.of.last_attempt_at) ? `${when(b.of.last_attempt_at)} 没扫成` : null, b.of.next_at > now() ? `${clock(b.of.next_at)} 再扫` : null].filter(Boolean).join('，') })),
    foot: a.requests_month ? `本月请求了 ${num(a.requests_month.requests)} 次` : null }));
  return h('footer', { class: 'os-foot' }, h('span', { tabindex: '0', ...tip }, on ? `在扫下一遍，${pctText(100 * on.pass.progress, 0)}` : known.length ? [since(Math.min(...known.map((b) => b.scan.finished_at)), '扫完'), !a.running && a.next_scan_at > now() ? `，${clock(a.next_scan_at)} 再扫` : null] : missed(list, a)), h('div', { 'data-nopicture': true }, scanButton(a)));
}

/** Nothing was ever counted: when that failed last, and when it is tried again. */
function missed(list, a) {
  const at = Math.max(0, ...list.filter((b) => b.error).map((b) => b.of.last_attempt_at || 0));
  return at && !a.running ? [since(at, '没扫成'), a.next_scan_at > now() ? `，${clock(a.next_scan_at)} 再试` : null] : null;
}

function scanButton(a) {
  const left = Math.ceil(Math.max(a.manual_ready_at || 0, st.ready) - now()), busy = a.running || st.busy;
  if (left > 0 && !busy && !ticking) ticking = setTimeout(() => { ticking = 0; invalidate(); }, 1000);
  return button(busy ? '正在扫描' : left > 0 ? `${num(left)} 秒后可以再扫` : '立即扫描', scan, { quiet: true, disabled: busy || left > 0 });
}

async function scan() {
  st.set({ busy: true });
  try {
    const d = await post('/api/aoss/scan');
    toast(d.started === false ? '已经在扫描了' : '已开始扫描，桶大时要几分钟');
  } catch (e) {
    const wait = e.data && e.data.retry_after;
    if (wait) st.set({ ready: now() + wait });
    toast(wait ? `刚扫过，${num(wait)} 秒以后可以再扫` : '现在不能扫描：' + e.message, { kind: 'warning' });
  }
  await loadSnapshot();
  st.set({ busy: false });
}
