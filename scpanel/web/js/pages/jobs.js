/* 任务: what became of every job, and which names keep losing their cards. One row per name with all its runs on a lane of time,
 * or one row per run; below them the names that are picked, side by side, or two runs with what their cards did one over the other.
 * What is shown is in the address (project, state, kind, cluster, quota, size, user, q, again, left, scope, view, pick, only, pair), so that
 * other pages can link to any part of it. */

import { h, classes, memo } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { state, use } from '../core/data.js';
import { ago, clamp, gpuText, isNum, median, midnight, monthDay, now, num, pctText, quotaText, spanLong, spanMin, spanSec, stampFull, sum, when } from '../core/format.js';
import { average, cards, isIdle, stillFor } from '../core/cards.js';
import { bySlot, clusterShort, project } from '../core/names.js';
import { undoes } from '../core/keys.js';
import { pref, setPref } from '../core/prefs.js';
import { first, forecast, isLate, usualOf } from '../core/queue.js';
import { beyond, range, setRange } from '../core/range.js';
import { route, setArgs } from '../core/router.js';
import { isMine, isSlice, present, rowsOf, runByKey, titleOf, upToDate } from '../core/runs.js';
import { rem, unit } from '../core/size.js';
import { partial } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { hideTip, ramp, showTip, told } from '../charts/core.js';
import { CurveChart } from '../charts/curve.js';
import { atRun, ENDS, endName, laid, Lane, LaneAxis, leaveRun, lifeOf, nameOf, stepRun } from '../charts/lanes.js';
import { dated, halfLife, hoursAlong, lifeAxis, lifeBar, lifeScale, Pipes } from '../charts/lives.js';
import { pending, phase, SUBMIT, swatch, TAKEN, WHERE } from '../parts/bits.js';
import { button, pick, search, seg } from '../parts/controls.js';
import { openRun, runTip } from '../parts/drawer.js';
import { nobody, whoAmI } from '../parts/first.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { moreButton, openMenu, popOpen } from '../parts/pop.js';
import { copyText, saveRows } from '../parts/share.js';
import { sockets } from '../parts/sockets.js';
import { sortRows, table } from '../parts/table.js';

const HOUR = 3600, RANGES = [[24, '24 小时'], [72, '3 天'], [168, '7 天'], [336, '14 天']], VIEWS = [['names', '按任务名'], ['runs', '每个任务']];
const FEW = 24;                  // so many names and fewer share the height of the plate, and their lanes say in words what became of the runs
const SIDE = 8;                  // so many names and fewer are set side by side without being picked
const NAMED = 5;                 // so many runs and fewer are told by how long each lasted, more by the half of them
const st = local('jobs', { top: 0, asked: '' }), room = local('jobs.room', { w: 0, h: 0 }), NOTHING = new Map();

const HOURS = RANGES.map((r) => r[0]), MOST = 336, hours = () => range('jobs_hours', 24, HOURS);
/* The width of the plate in rem, before it was measured from the window. */
const plate = () => (room.w || window.innerWidth - 24 * 10 * unit()) / unit() / 10;
const rangeName = () => RANGES.find((r) => r[0] === hours())[1];
/** From 7 days on whole days count, as on 用量 and 成员. */
const since = () => hours() < 168 ? `近 ${rangeName()}` : `${monthDay(midnight(now() - (hours() / 24 - 1) * 24 * HOUR))} 起`;
const shown = () => VIEWS.some((v) => v[0] === route.args.view) ? route.args.view : pref('jobs_view', 'names', VIEWS.map((v) => v[0]));
/* A moment in a column: the time, with its day pale before it when that is not today. */
const moment = (t, ref) => { const [time, day] = when(t, ref).split(' ').reverse(); return day ? [h('span', { class: 'j-day' }, day), ' ' + time] : time; };
/* Mine have the colour of their project, those of other people none. */
const colorOf = (r) => r.mine ? project(r.project).color : 'var(--px)';

export function tools() {
  return seg({ label: '看多久', value: hours(), options: RANGES, onChange: (v) => setRange('jobs_hours', v) });
}

/* ------------------------------------------------------------------ the runs */

const made = new WeakMap();
/** Every run of the answer with what this page asks of it, once per answer. `raw` is the answer as it came: the runs that go on are taken from
 * the snapshot, which does not know how hard their cards worked. */
function model(a, me, raw) {
  let m = made.get(a);
  if (m) return m;
  const { to } = a, days = Math.round((to - a.from) / 24 / HOUR), from = days < 7 ? a.from : midnight(to - (days - 1) * 24 * HOUR), extra = raw && raw.fields.some((k) => k === 'util' || k === 'near') ? new Map(rowsOf(raw).map((r) => [r.key, r])) : NOTHING;
  const inside = (w) => w.t >= from, mine = wavesOf(a.waves).filter(inside), every = a.scope === 'all' ? wavesOf(a.waves, true).filter(inside) : mine;
  const runs = rowsOf(a).filter((r) => !isNum(r.ended) || r.ended >= from).map((r) => {
    const own = isMine(r), more = extra.get(r.key) || r, life = lifeOf(r, to), gpus = r.gpus || 0;
    return Object.assign(life, { key: r.key, of: r, name: titleOf(r), user: r.user || (own ? me : NOBODY), mine: own, project: own ? project(r.project).id : null, cluster: r.cluster, quota: r.quota, size: isSlice(r) ? 'mig' : String(gpus),
      // `hours` are those of the whole run, as its panel has them; `within`, the part of them in the range, is what stands in the rows, so that they add up to the other pages.
      hours: (life.ran || 0) / HOUR * gpus, within: isNum(r.started) ? Math.max(0, Math.min(r.ended ?? to, to) - Math.max(r.started, from)) / HOUR * gpus : 0,
      // Taken in a wave: the same rule as in the panel of a run.
      wave: life.state === 'taken' && (own ? mine : every).some((w) => w.cluster === r.cluster && r.ended > w.t - 60 && r.ended < w.t_end + 60),
      near: more.near ?? null, util: isNum(more.util) ? more.util : null, samples: more.samples || 0 });
  });
  const some = (f) => [...new Set(runs.map(f))].filter((v) => typeof v === 'string').sort(), size = (v) => v === 'mig' ? Infinity : +v;
  m = { from, to, runs, by: new Map(runs.map((r) => [r.key, r])), waves: mine, cut: !!a.truncated, known: a.known, projects: some((r) => r.project).map(project).sort(bySlot), clusters: some((r) => r.cluster), quotas: some((r) => r.quota), sizes: some((r) => r.size).sort((x, y) => size(x) - size(y)), users: some((r) => r.user),
    letters: runs.reduce((n, r) => Math.max(n, r.name.length), 0), say: inWords(to) };
  made.set(a, m);
  return m;
}

/* What a run is found by: its name and number, whose it is, where it ran, how it ended; the image and the size of the machine as well, which only those know
 * that go on or ended last. */
const NOBODY = '不知道是谁', FOUND_BY = '名字、任务号、项目、成员、集群、结果，几个词用空格分开。镜像和规格只认得在跑、在排队和最近结束的', texts = new WeakMap();
function textOf(r) {
  let t = texts.get(r);
  if (!t) { const o = runByKey(r.key) || r.of; texts.set(r, t = [r.name, r.of.name, r.user, r.cluster, clusterShort(r.cluster), clusterShort(r.cluster).replace(/ /g, ''), quotaText(r.quota), r.project ? project(r.project).name : '', nameOf(r.of), gpuText(r.of), o.image, o.spec, o.spec_desc].filter(Boolean).join(' ').toLowerCase()); }
  return t;
}

/** The runs as rows, one per name (and person). */
function byName(runs, m) {
  const out = new Map();
  for (const r of runs) {
    const k = r.user + '/' + r.name;
    let row = out.get(k);
    if (!row) out.set(k, row = { key: k, pick: r.mine ? r.name : k, name: r.name, user: r.user, mine: r.mine, project: r.project, runs: [], alive: [], waits: [], gone: [], hours: 0, within: 0, count: 0 });
    row.runs.push(r);
    row.hours += r.hours;
    row.within += r.within;
    if (r.ran !== null) row.count++;
    if (r.state === 'taken') row.gone.push(r);
    if (r.state === 'running') row.alive.push(r);
    if (r.state === 'queued') row.waits.push(r);
  }
  for (const row of out.values()) {
    // What a name is doing now is said by what still goes on, else by the end that came last.
    row.now = row.alive[0] || row.waits[0] || row.runs.reduce((a, b) => (b.of.ended || 0) > (a.of.ended || 0) ? b : a);
    row.state = row.now.state;
    row.taken = row.gone.length;
    row.life = halfLife(row.runs);
    row.share = covered(row.runs, m);
    row.wait = median(row.runs.filter((r) => r.ran !== null).map((r) => r.waited));
    // Again and again: three times and more, and most of what has ended.
    row.again = row.taken >= 3 && row.taken * 3 >= (row.count - row.alive.length) * 2;
    row.boxes = laid(row.runs.map((r) => r.of));
  }
  return [...out.values()];
}

/** The part of the range, from 0 to 1, in which at least one of the runs had its cards. */
function covered(runs, m) {
  let held = 0, end = m.from;
  for (const r of runs.filter((x) => isNum(x.of.started) && (x.of.gpus > 0 || isSlice(x.of))).sort((a, b) => a.of.started - b.of.started)) {
    const a = Math.max(end, r.of.started), b = Math.min(m.to, r.of.ended ?? m.to);
    if (b > a) { held += b - a; end = b; }
  }
  return held / (m.to - m.from);
}

/** How long runs lasted: a few are named, of many the half. "跑了 35 分钟", "跑了 4 分钟和 4 小时", "跑了 4 分钟到 1.2 小时", "一半跑了不到 1.5 小时". */
function lengths(runs, how = '跑了') {
  const s = runs.map((r) => r.ran ?? r.waited).sort((a, b) => a - b), said = (v) => spanSec(Math.max(60, v)), a = said(s[0]), b = said(s[s.length - 1]);
  if (s.length > NAMED) return `一半${how}不到 ${said(median(s))}`;
  return a === b ? `${s.length > 1 ? '都' : ''}${how} ${a}` : `${how} ${a.split(' ')[1] === b.split(' ')[1] ? a.split(' ')[0] + ' ' : a}${s.length > 2 ? '到' : '和'} ${b}`;
}

/** "7 次开跑，5 次被收回，跑了 4 分钟到 1.2 小时", "10 次开跑，7 次被收回，其中一半跑了不到 4.9 小时", for one name or several together; `brief` leaves the lengths out. */
function often(rows, brief) {
  const starts = sum(rows, (r) => r.count), gone = rows.flatMap((r) => r.gone), n = gone.length;
  if (!n) return starts ? `开跑 ${num(starts)} 次，没有被收回过` : '还没开跑过';
  if (starts === 1) return `开跑 1 次，${spanSec(Math.max(60, gone[0].ran))}后被收回`;
  if (brief) return `${num(starts)} 次开跑${n === starts ? '都被收回' : `，${num(n)} 次被收回`}`;
  return `${num(starts)} 次开跑${n === starts ? '都被收回' : `，${num(n)} 次被收回`}，${n === 1 ? '那次' : n > NAMED && n < starts ? '其中' : ''}${lengths(gone)}`;
}

/* What became of a run in words for its lane, at three lengths; of several at a time only how many ended how, and of very many also
 * how many cards they had at once. */
const HOW = { running: ['已经跑了', ''], taken: ['跑了', '被收回'], failed: ['跑了', '失败'], done: ['用', '跑完'], stopped: ['跑了', '停掉'] };
const inWords = (to) => (list, held) => {
  if (list.length > 1) { const said = together(list); return held ? [`最多同时用 ${num(held)} 张，${said[0]}`, said[0], said[1]] : said; }
  const l = lifeOf(list[0].of, to), waited = `等了 ${spanLong(l.waited)}`;
  if (l.ran === null) return [waited, waited, spanSec(l.waited)];
  const [how, end] = HOW[l.state], ran = `${how} ${spanLong(l.ran)}${end}`;
  return [l.waited > 90 ? `${waited}，${ran}` : ran, ran, spanSec(l.ran)];
};
function together(list) {
  const n = ENDS.map(([k, name]) => [k, name, list.filter((b) => b.end === k).length]).filter((e) => e[2]), taken = n.find((e) => e[0] === 'taken'), all = `${num(list.length)} 次`;
  if (n.length === 1) { const same = `${all}${taken ? '都' : ''}${n[0][1]}`; return [same, same, all]; }
  return [n.map(([k, name, m]) => `${num(m)} ${k === 'running' || k === 'queued' ? '个' : '次'}${name}`).join('，'), taken ? `${all}，${num(taken[2])} 次被收回` : all, all];
}

/* --------------------------------------------------------------- the filters */

const NONE = { project: null, state: null, kind: null, cluster: null, quota: null, size: null, user: null, q: null, again: null, left: null, only: null };
const ALSO = { succeeded: 'done', finished: 'done', reclaimed: 'taken', starting: 'queued', recovering: 'running', stopping: 'running' };
const KINDS = [['wave', '个在回收潮里'], ['alone', '个不在']];      // of what was taken: with many others at once, or alone
const BETWEEN = '~';             // between the picked names in the address, and between two runs

function filters(me) {
  const a = route.args, s = ALSO[a.state] || a.state, end = ENDS.some((e) => e[0] === s) ? s : '', parts = (text) => (text || '').split(BETWEEN).filter(Boolean), picks = memo('jobs.pick', [a.pick], () => new Set(parts(a.pick)));
  const q = (a.q || '').trim().toLowerCase();
  return { project: a.project || '', cluster: a.cluster || '', quota: a.quota || '', size: a.size || '', user: a.user === me ? '' : a.user || '', q, words: memo('jobs.words', [q], () => q.split(/\s+/).filter(Boolean)), state: end, kind: end === 'taken' && KINDS.some((k) => k[0] === a.kind) ? a.kind : '',
    again: a.again === '1', left: a.left === '1', picks, only: a.only === '1' && picks.size > 0, pair: memo('jobs.pair', [a.pair], () => parts(a.pair).slice(0, 2)) };
}

/** What the filters leave: {runs, names, waves, n: how many ended how, before the toggles, lit: the runs a lane shows in full, picked}. */
function chosen(m, f) {
  const every = memo('jobs.every', [m], () => byName(m.runs, m));
  const by = ['project', 'cluster', 'quota', 'size', 'user'].filter((k) => f[k]), base = !by.length ? every : memo('jobs.base', [m, f.project, f.cluster, f.quota, f.size, f.user], () => byName(m.runs.filter((r) => by.every((k) => r[k] === f[k])), m));
  return memo('jobs.found', [base, f.q, f.state, f.kind, f.again, f.left, f.only, f.picks], () => {
    const found = (r) => f.words.every((w) => textOf(r).includes(w)), meant = (r) => (!f.state || r.state === f.state) && (!f.kind || r.wave === (f.kind === 'wave'));
    const some = base.filter((x) => (!f.only || f.picks.has(x.pick)) && x.runs.some(found)), rows = some.filter((x) => (!f.again || x.again) && (!f.left || x.state === 'taken'));
    const runs = rows.flatMap((x) => x.runs).filter(found), n = Object.fromEntries(ENDS.map((e) => [e[0], 0]));
    for (const r of runs) n[r.state]++;
    // A name that is there because of one of its runs keeps the others beside it, pale. A wave is told where one of them could have been in it.
    const names = rows.filter((x) => x.runs.some((r) => found(r) && meant(r))), at = new Set(names.flatMap((x) => x.runs.filter((r) => r.quota !== 'RESERVED').map((r) => r.cluster)));
    return { n, all: runs.length, every: runs, runs: runs.filter(meant), names, waves: m.waves.filter((w) => at.has(w.cluster)), again: some.filter((x) => x.again), gone: some.filter((x) => x.state === 'taken'), lost: base.filter((x) => x.state === 'taken').length,
      lit: f.q || f.state ? (b) => { const r = m.by.get(b.key); return !!r && found(r) && meant(r); } : null, picked: f.picks.size ? [...f.picks].map((k) => every.find((x) => x.pick === k)).filter(Boolean) : [] };
  });
}

/* ------------------------------------------------------------------ the page */

export function view() {
  const { config } = state.snap, others = config.show_other_users !== false, me = config.user_name || '', f = filters(me), all = others && (route.args.scope === 'all' || !!f.user);
  const whose = others ? seg({ label: '谁的任务', value: all, options: [[false, '我的'], [true, '所有人']], onChange: (v) => setArgs(v ? { scope: 'all' } : { scope: null, user: null }) }) : null, head = whose ? h('div', { class: 'j-bar is-end' }, whose) : null;
  if (nobody() && !all) return h('section', { class: 'panel is-lead j-main' }, head, h('div', { class: 'j-first' }, others ? whoAmI({ text: '看所有人的', run: () => setArgs({ scope: 'all' }) }) : whoAmI()));
  const a = use('/api/runs', all ? { hours: hours(), scope: 'all' } : { hours: hours() }, { every: hours() > 24 ? 300 : 60, follow: hours() <= 24 });
  const data = a.data ? upToDate(a.data, state.snap) : a.error ? present(state.snap, hours(), all) : null;
  if (!data) return h('section', { class: 'panel is-lead j-main' }, pending(a, 420));
  const m = model(data, me, a.data);
  if (all) undoes(() => setArgs({ scope: null, user: null }));
  if (!m.runs.length) return h('section', { class: 'panel is-lead j-main' }, head, noJobs(all));
  for (const k of ['user', 'cluster', 'quota', 'size', 'project', 'again', 'left', 'state', 'kind', 'q']) if (f[k]) undoes(() => setArgs(k === 'state' ? { state: null, kind: null } : { [k]: null }), k);
  if (f.picks.size) undoes(() => setPicks([]));
  const c = chosen(m, f), runs = shown() === 'runs', util = measured(m), list = runs ? oneByOne(m, c, f, all, util) : names(m, c, f, all, util);
  const own = !c.picked.length && !runs && f.state !== 'queued' && c.names.length <= SIDE && c.names.some((r) => r.count > 1), side = runs ? [] : own ? list.rows.filter((r) => r.count) : f.only ? list.rows : c.picked, alone = side.length === 1 ? side[0] : null;
  const pair = f.pair.map((k) => m.by.get(k)).filter((r) => r && (runs || (alone && alone.runs.includes(r))));
  if (pair.length) undoes(() => setPair([]));
  begin(JSON.stringify([route.args.project, f.cluster, f.quota, f.size, f.user, f.q, f.state, f.kind, f.again, f.left, f.only, runs, all]));
  screen = { rows: list.rows, columns: list.columns, tall: list.row, toggle: runs ? (r) => tick(r.key) : toggle, picks: runs ? null : f.picks };
  // What changes the figure that leads stands in its line, as much of it as has room there.
  const spare = plate() - headWidth(c, f) - 19, places = where(m, f), up = [whose && spare >= 12.5 && whose, places && spare >= (whose ? 28 : 14.5) && places].filter(Boolean);
  const views = seg({ label: '每行一个', value: shown(), options: VIEWS, onChange: (v) => { setPref('jobs_view', v); setArgs({ view: v }, true); } }), narrow = spare < 0;
  return [panel({ id: 'jobs', key: 'list', class: 'is-lead j-main', label: '任务', start: outcomes(c, f), end: [...up.reverse(), narrow ? null : views,
    moreButton('jobs-more', () => more(list, runs), { label: '任务：更多' })] },
  bar(m, c, f, all, me, [whose, places, narrow && views].filter((x) => x && !up.includes(x))),
  h('div', { key: runs ? 'runs' : 'names', class: classes('j-scroll', a.old && 'is-old'), 'data-scroll': true, ref: attach, onscroll: (e) => { st.top = e.currentTarget.scrollTop; }, onkeydown: through },
    list.rows.length ? list.view() : h('div', { class: 'j-none' }, sockets('没有这样的任务', { lanes: true, action: { text: '看全部', run: () => setArgs(NONE) } })))),
  runs ? pair.length ? twoRuns(m, pair, util, list.rows.length * list.row < 40) : null : side.length ? sideBySide(m, side, f, own, util, pair) : null];
}

/* Another choice of rows begins at its top. */
function begin(key) {
  if (st.asked && st.asked !== key) { st.top = 0; after(() => { const box = document.querySelector('.j-scroll'); if (box) box.scrollTop = 0; }); }
  st.asked = key;
}

/* Nothing in this range: whether there is something in a longer one, else how one submits. */
function noJobs(all) {
  const far = hours() < MOST ? use('/api/runs', all ? { hours: MOST, scope: 'all' } : { hours: MOST }, { every: 300, slot: 'jobs far' }) : null, n = far && far.data ? rowsOf(far.data).length : 0;
  return h('div', { class: 'j-first' }, far && far.pending && !far.data ? pending(far, 160) : n ? sockets(`近 ${rangeName()}没有任务`, { lanes: true, note: `近 14 天里有 ${num(n)} 个`, action: { text: '看近 14 天', run: () => setRange('jobs_hours', MOST) } })
    : sockets(far ? '还没有任务' : '近 14 天没有任务', { lanes: true, note: SUBMIT, action: WHERE }));
}

const outcomesOf = (c, f) => ENDS.filter(([k]) => c.n[k] || f.state === k || (c.all && k !== 'stopped'));
/* About how wide they are, in rem. */
const digits = (n) => [...num(n)].reduce((w, x) => w + (x === ',' ? 0.4 : 1), 0);
const headWidth = (c, f) => digits(c.all) * 5.2 + 9 + sum(outcomesOf(c, f), ([k, name]) => Math.max(digits(c.n[k]) * 2, name.length * 1.3 + 2.2) + 2.8);
/* The figures of the head. What each end is like is told when it is pointed at. */
function outcomes(c, f) {
  const one = (k, name, on) => h('button', { key: k, type: 'button', class: 'fact', disabled: !c.n[k] && !on, 'aria-pressed': String(on), onclick: () => setArgs({ state: on ? null : k, kind: null, left: null }), ...told(() => endTip(c, k, name, on)) },
    h('b', { class: 'num' }, num(c.n[k])), h('span', null, h('i', { class: 'end-mark is-' + k }), name));
  return h('div', { class: classes('lead outs', c.all > 9999 && 'is-long'), role: 'group', 'aria-label': '只看一种结果' }, h('b', { class: classes('big num', !c.all && 'is-nil') }, num(c.all)), h('div', { class: 'lead-cap' }, h('small', null, since()), '个任务'),
    outcomesOf(c, f).map(([k, name]) => one(k, name, f.state === k)));
}
function endTip(c, k, name, on) {
  const list = c.every.filter((r) => r.state === k), held = sum(list, (r) => r.of.gpus || 0), wave = list.filter((r) => r.wave).length;
  return { title: list.length ? typical(list, k) : `没有${name}的`, note: k === 'taken' ? TAKEN : '',
    rows: k === 'taken' && list.length ? [{ name: '在回收潮里', value: num(wave) + ' 个' }, { name: '不在', value: num(list.length - wave) + ' 个' }] : (k === 'running' || k === 'queued') && held ? [{ name: k === 'running' ? '用着' : '要', value: num(held) + ' 张' }] : [],
    foot: on ? '再点一下看全部' : list.length ? '点一下只看这些' : '' };
}

/* "43 个跑完，一半用了不到 1.6 小时", "3 个失败，跑了 4 分钟和 1.6 小时，1 个没开跑" */
function typical(runs, end) {
  const ran = runs.filter((r) => r.ran !== null), never = runs.length - ran.length, said = `${num(runs.length)} 个${endName(end)}`;
  if (end === 'queued') return `${said}，${runs.length > 1 ? '最久的' : ''}等了 ${spanSec(runs.reduce((n, r) => Math.max(n, r.waited), 0))}`;
  if (end === 'running') return `${said}，${ran.length > NAMED ? `一半已经跑了 ${spanSec(median(ran.map((r) => r.ran)))}以上` : lengths(ran, '已经跑了')}`;
  return [said, ran.length ? lengths(ran, end === 'done' ? '用了' : '跑了') : '', never && ran.length ? `${num(never)} 个没开跑` : never ? '都没开跑' : ''].filter(Boolean).join('，');
}

/* The projects stand beside each other where there is room for them and the rest of the line, else in a menu. */
const wide = (text) => [...text].reduce((n, x) => n + (x > '\u2e80' ? 1.3 : 0.76), 0);
const fits = (m, all) => m.projects.length > 1 && sum(m.projects, (p) => wide(p.name) + 3.6) < plate() - (all ? 88 : 76);

/* One line at every width: the projects, the names that fare badly and what there is to say of them, then what else can be chosen. */
function bar(m, c, f, all, me, rest) {
  const one = (key, label, every, list) => list.length > 1 || f[key] ? pick({ label, value: f[key], options: [['', every], ...list], onChange: (v) => setArgs({ [key]: v || null }), class: 'j-pick-' + key }) : null;
  return h('div', { class: classes('j-bar', f.state === 'taken' && 'is-taken') },
    fits(m, all) ? h('div', { key: 'parts', class: 'j-parts', role: 'group', 'aria-label': '项目' }, m.projects.map((p) => h('button', { key: p.id, type: 'button', 'aria-pressed': String(f.project === p.id), onclick: () => setArgs({ project: f.project === p.id ? null : p.id }) }, swatch(p.color), p.name)))
      : one('project', '项目', '所有项目', m.projects.map((p) => [p.id, p.name])),
    c.again.length || f.again ? h('button', { type: 'button', class: 'j-again', 'aria-pressed': String(f.again), onclick: () => setArgs({ again: f.again ? null : 1 }), ...told(() => againTip(c, f)) }, icon('taken'), '反复被收回', h('b', null, num(c.again.length))) : null,
    says(m, c, f),
    Object.keys(NONE).some((k) => f[k]) ? button('看全部', () => setArgs(NONE), { icon: 'close', quiet: true }) : null, rest,
    all ? one('user', '成员', '所有成员', m.users.filter((x) => x !== me).map((x) => [x, x])) : null,
    search({ label: '找任务', hint: FOUND_BY, value: route.args.q || '', onChange: (v) => setArgs({ q: v || null }, true) }));
}
const againTip = (c, f) => ({ title: '反复被收回', note: '至少三次，而且占结束了的三分之二以上', rows: c.again.slice().sort(harder).slice(0, 6).map((r) => ({ name: r.name, value: `${num(r.count)} 次里 ${num(r.taken)} 次` })), foot: f.again ? '再点一下看全部' : c.again.length > 6 ? `一共 ${num(c.again.length)} 个，点一下只看它们` : '点一下只看它们' });

/* The clusters, the kinds of quota and how many cards a job takes in one menu, which says what is chosen. */
const sizeText = (v) => v === 'mig' ? 'MIG' : v === '0' ? '不用卡' : `${v} 张`;
function where(m, f) {
  const groups = [['cluster', '集群', '所有集群', m.clusters, clusterShort], ['quota', '资源', '所有资源', m.quotas, quotaText], ['size', '卡数', '所有卡数', m.sizes, sizeText]].filter(([k, , , list]) => list.length > 1 || f[k]), set = groups.filter(([k]) => f[k]);
  if (!groups.length) return null;
  const count = (k) => { const n = new Map(); for (const r of m.runs) n.set(r[k], (n.get(r[k]) || 0) + 1); return n; };
  const items = () => groups.flatMap(([k, title, every, list, name], i) => { const n = count(k); return [i ? 'line' : null, { title }, { text: every, checked: !f[k], run: () => setArgs({ [k]: null }) }, ...list.map((x) => ({ text: name(x), note: num(n.get(x) || 0), checked: f[k] === x, run: () => setArgs({ [k]: x }) }))]; });
  return h('button', { type: 'button', class: classes('j-where', set.length && 'is-set'), 'aria-haspopup': 'menu', 'aria-expanded': String(popOpen('jobs-where')), onclick: (e) => openMenu('jobs-where', e.currentTarget, items(), { align: 'end', label: '集群、资源和卡数' }) },
    h('span', null, set.length ? set.map(([k, , , , name]) => name(f[k])).join('，') : groups.map((g) => g[1]).join(groups.length > 2 ? '、' : '和')), icon('chevron'));
}

/* The two runs of a name that began last. */
const lately = (row) => row.runs.filter((r) => r.ran !== null).sort((a, b) => begun(b) - begun(a)).slice(0, 2).map((r) => r.key);
/* Which of two names loses its cards more easily: by the share that was taken, then by how long it usually keeps them. */
const harder = (a, b) => b.taken / b.count - a.taken / a.count || a.life.s - b.life.s;

/* What there is to say about the rows, behind the names it speaks of: that they are not all; which name fares worst, with the row it leads to; or
 * what the chosen end is like. */
function says(m, c, f) {
  const slot = (...kids) => h('div', { key: 'says', class: 'j-slot' }, kids), plain = (text) => slot(h('p', { key: 'plain', class: 'j-said', ...told(() => ({ note: text })) }, text));
  const why = m.known !== undefined ? `历史读不出来，这里是现在的任务和最近结束的 ${num(m.known)} 个` : m.cut ? '只取到最新的 20,000 个' : partial(hours()) || (beyond(HOURS) ? '任务最多看近 14 天' : '');
  if (why) return h('p', { key: 'why', class: 'j-why' }, why);
  if (!c.names.length) return slot();
  // The notice leads here with the names it means.
  if (f.left) return h('p', { key: 'why', class: 'j-why' }, f.only ? `这 ${num(c.names.length)} 个任务名被收回以后没有再排队` : `${num(c.names.length)} 个任务名被收回以后没有再排队`,
    f.only && c.lost > c.names.length ? ['，', h('button', { key: 'all', type: 'button', onclick: () => setArgs({ only: null, pick: null }) }, `${since()}一共 ${num(c.lost)} 个`)] : null);
  if (f.kind) return slot(kinds(c, f), h('p', { key: 'plain', class: 'j-said', ...told(() => ({ note: lengths(c.runs) })) }, lengths(c.runs)));
  if (f.state === 'taken') return slot(kinds(c, f), c.gone.length ? h('button', { key: 'gone', type: 'button', class: 'j-said is-link', onclick: () => setArgs({ state: null, left: 1 }) }, `${num(c.gone.length)} 个任务名没有再排队`) : null);
  if (f.state) return plain(typical(c.runs, f.state));
  const worst = c.names.length > 1 && c.names.filter((r) => r.taken >= 3).sort(harder)[0], text = worst && often([worst]), brief = worst && often([worst], true), rest = worst && text.startsWith(brief) ? text.slice(brief.length) : '';
  const last = shown() === 'runs' && c.names.length === 1 && !f.pair.length ? lately(c.names[0]) : [];
  if (last.length > 1) return slot(h('p', { key: 'plain', class: 'j-said' }, often(c.names)), h('button', { key: 'last', type: 'button', class: 'j-said is-link', onclick: () => setPair(last) }, '比较最近两次'));
  return worst ? slot(h('button', { key: 'worst', type: 'button', class: 'j-said is-link is-parts', onclick: () => reveal(worst), ...told(() => ({ title: worst.name, note: text, foot: '点开看它每次跑了多久' })) }, h('span', null, '最容易被收回的是 ', h('b', null, worst.name), '：' + brief), rest ? h('span', null, rest) : null)) : plain(often(c.names));
}

/* Of what was taken: together with many others, or not. The second kind is where a program may have ended by itself. */
function kinds(c, f) {
  const list = c.every.filter((r) => r.state === 'taken');
  return KINDS.map(([k, word]) => {
    const some = list.filter((r) => r.wave === (k === 'wave')), on = f.kind === k;
    return h('button', { key: k, type: 'button', class: 'j-kind', disabled: !some.length && !on, 'aria-pressed': String(on), onclick: () => setArgs({ kind: on ? null : k }), ...told(() => kindTip(k, some, on)) }, k === 'wave' ? icon('flag', 'crit') : null, h('b', null, num(some.length)), word);
  });
}
function kindTip(k, list, on) {
  const near = list.filter((r) => r.near !== null), lonely = near.filter((r) => !r.near).length;
  return { title: k === 'wave' ? '在回收潮里被收回' : '不在回收潮里', note: k === 'wave' ? '同一个集群在几分钟里收回了一批卡' : near.length ? '平台也会零散地收回，自己退出的程序也算在这里' : '平台零散收回的，和自己退出的程序，都在这里',
    rows: [{ name: '开跑以后', value: list.length ? lengths(list) : '' }, k === 'alone' && near.length ? { name: '前后 5 分钟没有别人的卡被收回', value: num(lonely) + ' 个' } : null], foot: on ? '再点一下看全部被收回的' : '点一下只看这些' };
}

/* An entry of a menu that copies a list, one to a line. */
const copies = (text, list, what, icon) => ({ text, note: num(list.length), icon, disabled: !list.length, run: () => copyText(list.join('\n'), `已复制 ${num(list.length)} 个${what}`) });
const more = (list, runs) => [copies('复制任务名', [...new Set(list.rows.map((r) => r.name))], '任务名', 'copy'),
  { text: '导出 CSV', note: num(list.rows.length), icon: 'save', disabled: !list.rows.length, run: () => saveRows(runs ? '每个任务' : '按任务名', ...list.save()) }];

/* ------------------------------------------------------- the pointer and keys */

/* The rows and columns on screen and what is picked of them, for the handlers that are attached once. */
let screen = { rows: [], columns: [], tall: 3, toggle: () => {}, picks: null }, anchor = null;
const sized = new ResizeObserver((list) => { const b = list[list.length - 1].contentRect; room.set({ w: Math.round(b.width), h: Math.round(b.height) }); });
/* A row opens its run on a click. With ⌘, Ctrl or ⇧ held, and with the space bar, it is picked instead; that has to be caught before the
 * row and the lane in it see the event. */
function attach(el) {
  el.scrollTop = st.top;
  sized.disconnect();
  sized.observe(el);
  const at = (e) => { const tr = e.target.closest('tr[aria-rowindex]'); return tr && el.contains(tr) ? screen.rows[tr.getAttribute('aria-rowindex') - 2] : null; };
  const own = (e) => { e.stopPropagation(); e.preventDefault(); };
  el.addEventListener('mousedown', (e) => { if (e.shiftKey && at(e)) e.preventDefault(); }, true);
  el.addEventListener('click', (e) => {
    const row = at(e);
    if (!row || !(e.metaKey || e.ctrlKey || e.shiftKey)) return;
    own(e);
    if (e.shiftKey && screen.picks) pickTo(row); else screen.toggle(row);
  }, true);
  el.addEventListener('keydown', (e) => {
    const row = e.target.matches('tr') ? at(e) : null;
    if (row && e.key === ' ') { own(e); screen.toggle(row); }
  }, true);
  el.addEventListener('focusout', (e) => { if (e.target.matches('tr')) leaveRun(e.target); });
}

const setPicks = (list) => setArgs({ pick: list.join(BETWEEN) || null, only: list.length ? route.args.only : null, pair: null });
function toggle(row) {
  const next = new Set(screen.picks || filters('').picks);
  if (!next.delete(row.pick)) next.add(row.pick);
  anchor = row.pick;
  setPicks([...next]);
}
/* From the name that was picked last to this one, as they stand in the list. */
function pickTo(row) {
  const list = screen.rows.map((r) => r.pick), a = list.indexOf(anchor), b = list.indexOf(row.pick);
  if (a < 0) { toggle(row); return; }
  setPicks([...new Set([...screen.picks, ...list.slice(Math.min(a, b), Math.max(a, b) + 1)])]);
}
/* Pick a name and bring its row into view, a third of the way down. */
function reveal(row) {
  setPicks([row.pick]);
  after(() => { const box = document.querySelector('.j-scroll'), i = screen.rows.findIndex((r) => r.pick === row.pick); if (box && i >= 0) box.scrollTop = Math.max(0, i * rem(screen.tall) - box.clientHeight / 3); });
}

/* Two runs are compared: of a third one the one that was ticked first gives way. */
const setPair = (list) => setArgs({ pair: list.join(BETWEEN) || null });
function tick(key) {
  const { pair } = filters('');
  setPair(pair.includes(key) ? pair.filter((k) => k !== key) : [...pair.slice(-1), key]);
}

/* ←→ go through the runs of the row that has the focus. */
function through(e) {
  const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (!way || !e.target.matches('tr')) return;
  e.preventDefault();
  stepRun(e.target, way);
}

/* ------------------------------------------------------------ what both tables share */

/** The rows in the order the header asks for. Kept here, because table() would sort thousands of them on every drawing. */
function ordered(name, rows, columns, first, more) {
  const t = local('table.' + name, { by: first[0], dir: first[1] });
  return memo('order.' + name, [rows, t.by, t.dir, more], () => sortRows(rows, columns.find((c) => c.key === t.by), t.dir));
}
/* What does not exist is left out; a dash in every other cell would be the loudest thing in the table. */
const blank = () => h('span');
const percent = (v) => [v > 0 && v < 1 ? '<1' : num(v), h('small', null, '%')];

/* The parts of a name or number that were searched for, with what stands around them where there is no room for all. */
function marked(text, words, fit = Infinity) {
  const low = text.toLowerCase(), hits = words.map((w) => [low.indexOf(w), w.length]).filter((x) => x[0] >= 0).sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  if (!hits.length || hits[0][1] === text.length) return text;
  const [i, n] = hits[0], from = text.length > fit ? clamp(i - Math.floor((fit - n) / 2), 0, text.length - fit) : 0, out = [from ? '…' : ''];
  let at = from;
  for (const [a, k] of hits) if (a + k > at) { const b = Math.max(a, at); out.push(text.slice(at, b), h('mark', null, text.slice(b, a + k))); at = a + k; }
  return [...out, text.slice(at)];
}
const has = (text, w) => text.toLowerCase().includes(w), byNumber = (words) => (r) => words.some((w) => has(r.of.name, w) && !has(r.name, w));

/* The names have as much room as the longest needs, up to a quarter of the plate. */
const LETTER = 0.73, BESIDE = 4.8;
const nameWidth = (m) => clamp(m.letters * LETTER + BESIDE, 13, Math.max(17, plate() * 0.24)).toFixed(1);
/* What tells long names apart is often at their end, so a longer one is left out in the middle: the last part stays, from where a word begins. */
function shortened(name, fit) {
  const from = name.length - Math.round(fit * 0.42), next = name.slice(from).search(/[-_.]/), cut = from + (next >= 0 && next < 6 ? next : 0);
  return [h('span', null, name.slice(0, cut)), h('span', null, name.slice(cut))];
}

const isOpen = (r) => !!route.args.job && (r.key === route.args.job || r.of.name === route.args.job);
const RANK = Object.fromEntries(ENDS.map(([k], i) => [k, i]));

/* A few names share the height of the plate, as long as a row does not become a page of its own. */
const rowHeight = (n, head = 6.2) => n > FEW ? 3 : clamp(Math.floor(((room.h || window.innerHeight - 24 * 10 * unit()) / unit() / 10 - head) / n * 10) / 10, 3, 7.4);
/* With the second plate below them they have a good half of the window, their head included; higher than usual only when many of the
 * same name run side by side. */
function besideHeight(names) {
  const deep = names.reduce((n, r) => r.boxes.reduce((k, b) => Math.max(k, b.rows), n), 0);
  return clamp(Math.floor((window.innerHeight / unit() / 10 * 0.6 - 26) / names.length * 10) / 10, 4.4, clamp(deep * 0.3, 7.4, 16));
}

/* A cluster can be called 调试 MIG 07x as well as 集群 A. `of` is the run a row speaks of. */
const clusterWidth = (m) => clamp(m.clusters.reduce((n, x) => Math.max(n, [...clusterShort(x)].reduce((k, c) => k + (c > '\u2e80' ? 1.32 : c === ' ' ? 0.4 : 0.85), 0)), 0) + 2, 7.4, 13).toFixed(1) + 'rem';
const clusterOf = (m, of, hide) => ({ key: 'cluster', label: '集群', width: clusterWidth(m), hide, sort: (r) => clusterShort(of(r).cluster), cell: (r) => h('span', told(() => ({ title: of(r).cluster })), clusterShort(of(r).cluster)) });
const cardsOf = (m, of) => ({ key: 'gpus', label: '卡', width: m.clusters.some((x) => /mig/i.test(x)) ? '4.8rem' : '4rem', num: true, tip: { title: '一个任务用几张卡' }, sort: (r) => of(r).of.gpus, cell: (r) => { const o = of(r).of, text = isSlice(o) ? 'MIG' : num(o.gpus || 0); return o.nodes > 1 || o.mig > 1 ? h('span', told(() => ({ title: `${o.gpus > 0 ? num(o.gpus) + ' 张' : gpuText(o)}${o.nodes > 1 ? `，分在 ${num(o.nodes)} 个节点上` : ''}` })), text) : text; } });
/* What never had a card says nothing, and stands last whichever way the column is sorted. */
const hoursOf = (width, hide) => ({ key: 'hours', label: '卡时', width, num: true, hide, tip: { title: '卡时', note: `1 张卡用 1 小时是 1 卡时。只算这 ${rangeName()}里的，更早就开跑的，指着看一共多少` }, sort: (r) => r.within || null,
  cell: (r) => r.within ? h('span', r.hours - r.within > 0.05 ? told(() => ({ title: `${num(r.within, 1, true)} 卡时`, note: `连同更早的一共 ${num(r.hours, 1, true)}` })) : null, r.within < 0.05 ? '<0.1' : num(r.within, 1, true)) : blank() });
/* `list`: every mean of the column, for the head says how far back the readings go where they are not of whole runs. */
const utilOf = (get, list) => ({ key: 'util', label: '平均利用率', width: '9.2rem', num: true, hide: 'sm', tip: { title: '平均利用率', note: '每个任务从开跑到结束的读数都算进去，跑得久的占得多' + (partly(list) ? `。开跑更早的，这里只有${partly(list)}的读数` : '') }, sort: (r) => (get(r) || {}).v ?? null,
  cell: (r) => { const u = get(r); return u ? h('span', { class: 'j-util', ...(u.part ? told(() => ({ title: `平均利用率 ${pctText(u.v, 0)}`, note: u.part + '的读数' })) : {}) }, h('i', { style: { background: ramp('--u', 4)(u.v / 100) } }), h('span', null, percent(u.v))) : blank(); } });
const partly = (list) => (list.find((u) => u.part && u.part !== NOW) || {}).part || '';
const userOf = () => ({ key: 'user', label: '成员', width: '10.4rem', cell: (r) => h('span', { class: r.mine ? '' : 'dim' }, r.user) });

/* When the first of some requests is likely to start: {t, text, note}. Nothing is said as long as the answer is on its way. */
function dueOf(list) {
  if (list.some((r) => r.of.phase === 'starting')) return { text: '启动中' };
  const { eta, data, pending: asked } = forecast(), p = list.length > 1 ? first(list, eta) : eta.get(list[0].key), at = (min) => (data.now || now()) + min * 60;
  if (!p || !isNum(p.p50)) return { text: asked && !data ? '' : '说不准', note: '这样的请求最近开跑得太少' };
  const t = at(p.p50);
  return { t, text: `约 ${when(t)} 开跑`, note: `一半可能 ${when(t)} 前开跑${isNum(p.p80) ? ` · 八成可能 ${when(at(p.p80))} 前` : ''}` };
}
/* Whether one of the rows waits for a start on another day, which takes more room to say. */
const later = (rows, of) => memo('jobs.later', [rows, forecast().data], () => rows.some((r) => { const list = of(r), t = list.length ? dueOf(list).t : 0; return t > 0 && when(t).includes(' '); }));
/* Why one of them has the sign of the notice: it has waited longer than eight in ten such requests. */
const lateOf = (list) => { const r = list.find((x) => isLate(x.of)), u = r && usualOf(r.of); return u ? `等得比八成的请求都久：近 ${u.days} 天要 ${num(r.of.gpus)} 张的，八成等 ${spanMin(u.p80)}以内` : ''; };
const usualFor = (list) => list.map((r) => usualOf(r.of)).find(Boolean) || null;
const longestOf = (list) => list.reduce((n, r) => Math.max(n, r.waited), 0);
const waitTip = (list, due, late) => { const u = usualFor(list); return { title: due.t ? due.text : nameOf(list[0].of), note: due.t || due.text === '说不准' ? due.note : '', rows: [{ name: list.length > 1 ? '最久的等了' : '等了', value: spanSec(longestOf(list)) }, u && { name: '近 3 天一般等', value: spanMin(u.p50) }], foot: late }; };

/* The columns for what waits, the longest first: for how long and until when, where, for how many cards, and what is usual there. */
const waitsOf = (m, of) => [
  { key: 'waited', label: h('span', null, h('span', { class: 'hide-md' }, '等了，'), '什么时候开跑'), width: 'var(--j-wait)', first: 'desc', tip: { title: '什么时候开跑', note: '一半可能在这个时间之前。按同一集群、同样大小的请求最近等了多久估的' }, sort: (r) => longestOf(of(r)),
    cell: (r) => { const list = of(r), due = dueOf(list), late = lateOf(list); return h('span', { class: 'j-state is-wait', ...told(() => waitTip(list, due, late)) }, h('span', { class: 'hide-md' }, `${list.length > 1 ? `${num(list.length)} 个，最久` : ''}等了 ${spanSec(longestOf(list))}`), h('i', null, late ? icon('warning') : null), h('b', null, due.text)); } },
  clusterOf(m, (r) => of(r)[0]), cardsOf(m, (r) => of(r)[0]),
  m.runs.some((r) => r.state === 'queued' && usualFor([r])) && { key: 'usual', label: '一般等', width: '8rem', num: true, hide: 'sm', tip: { title: '一般等', note: '同一集群、要同样多张卡的请求，近 3 天一半在这段时间里开跑' }, sort: (r) => (usualFor(of(r)) || {}).p50 ?? null, cell: (r) => { const u = usualFor(of(r)); return u ? spanMin(u.p50) : blank(); } },
].filter(Boolean);

/* ----------------------------------------------------------- one row per name */

/* The figures of a row. With one run to a name: what became of it, in figures only where the lanes do not say it. */
const figuresOfOne = (m, say) => [clusterOf(m, (r) => r.now),
  !say && { key: 'waited', label: '等了', width: '7.4rem', num: true, hide: 'sm', sort: (r) => r.now.waited, cell: (r) => spanSec(r.now.waited) },
  !say && { key: 'ran', label: '跑了', width: '7.4rem', num: true, hide: 'sm', sort: (r) => r.now.ran, cell: (r) => r.now.ran === null ? blank() : spanSec(r.now.ran) },
  cardsOf(m, (r) => r.now), hoursOf('6.4rem')];
/* With several: what came of them together. */
const figuresOfAll = (rows) => [
  { key: 'share', label: '有卡的时间', width: '9.2rem', num: true, tip: { title: '有卡的时间', note: `近 ${rangeName()}里有百分之几的时间拿着至少一张卡` }, cell: (r) => r.share ? h('span', told(() => ({ title: `这 ${rangeName()}里有 ${pctText(Math.max(1, r.share * 100), 0)} 的时间拿着卡` })), percent(r.share * 100)) : h('span', { class: 'j-zero' }, '0', h('small', null, '%')) },
  { key: 'taken', label: '被收回', width: takenWidth(rows), num: true, tip: { title: '被收回的次数，和开跑的次数', note: TAKEN }, sort: (r) => r.count ? r.taken + r.taken / r.count / 10 : null, cell: (r) => r.count ? takenCell(r) : blank() },
  { key: 'life', label: '一般跑', width: '8.4rem', num: true, tip: { title: '一般跑多久', note: '开跑的里面一半跑得比这久，怎么结束的都算。还在跑的按至少这么久算' }, sort: (r) => r.life ? r.life.s : null, cell: (r) => r.life ? lived(r.life) : blank() },
  hoursOf('7rem', 'md'),
  { key: 'wait', label: '一般等', width: '7.8rem', num: true, hide: 'lg', tip: { title: '一般等多久', note: '开跑了的里面一半等得比这久' }, cell: (r) => r.wait === null ? blank() : spanSec(r.wait) },
];
/** The time half of the runs outlived, in words. */
const lived = (life) => (life.least ? '>' : '') + spanSec(life.s);

function names(m, c, f, all, util) {
  const n = c.names.length, queue = f.state === 'queued', once = c.names.every((r) => r.runs.length === 1), ended = (!!f.state || f.left) && !queue && (f.left || !['running', 'taken'].includes(f.state)), one = (r) => spoken(r, f), id = queue ? 'waits' : once ? 'once' : ended ? 'ends' : 'jobs', from = queue ? ['waited', 'desc'] : once || ended ? ['state', 'asc'] : ['taken', 'desc'];
  const flagged = c.waves.some((w) => w.t >= m.from && w.t <= m.to), row = n <= SIDE && !once ? besideHeight(c.names) : rowHeight(n, flagged ? 6.2 : 4.9), say = row >= 3.5 && !queue ? m.say : null;
  const width = nameWidth(m), fit = Math.floor((width - BESIDE) / LETTER), numbered = c.names.some((r) => r.runs.some(byNumber(f.words)));
  const read = readings(), mean = means(c.names, util), far = c.n.queued > 0 && later(c.names, (r) => r.waits), open = c.names.find((r) => r.runs.some(isOpen));
  const columns = [
    { key: 'name', label: ['任务名', h('b', null, num(n)), flagged ? h('span', { class: 'j-waves', 'aria-hidden': 'true' }, icon('flag', 'crit'), '回收潮，收回我的张数') : null], width: 'var(--j-name)', cell: (r) => nameCell(r, one(r), f.words, fit, f.picks.has(r.pick), r.runs.find(byNumber(f.words))) },
    all && userOf(),
    { key: 'lane', label: h(LaneAxis, { t0: m.from, t1: m.to, waves: c.waves, tip: waveTip, onWave: openWave }), sortable: false, cls: 'j-lane', cell: (r) => lane(r, m, c, say) },
    ...queue ? waitsOf(m, (r) => r.waits) : [
      { key: 'state', label: '状态', width: far ? '19.4rem' : '16.4rem', first: 'asc', sort: (r) => { const x = one(r); return ended ? -x.of.ended : (still(r, read).length ? -1 : RANK[r.state]) * 1e11 - (x.of.ended ?? 0) + (x.of.started ?? x.of.created) / 1e3; }, cell: (r) => stateCell(r, m, read, say, one(r)) },
      mean.size > 0 && utilOf((r) => mean.get(r.key), [...mean.values()]),
      ...once ? figuresOfOne(m, say) : figuresOfAll(c.names)],
  ].filter(Boolean);
  const sorted = ordered(id, c.names, columns, from, queue ? forecast().data : mean), rows = sorted;
  return { rows, columns, row,
    view: () => h('div', { class: classes('j-names', !flagged && 'is-calm', far && 'is-far'), style: { '--j-name': +width + (numbered ? 9 : 0) + 'rem', '--row': row + 'rem' } },
      table({ name: id, columns, rows, presorted: true, sort: from, key: (r) => r.key, rowHeight: row, current: open && open.key, rowClass: (r) => f.picks.has(r.pick) && 'is-picked',
        onRow: (r, el) => { const b = atRun(el); openRun(b ? b.of : one(r).of, el); } })),
    save: () => saved(rows, mean),
  };
}

/* Both tables for other programs: numbers without units, those are in the head. */
const NAMES_SAVED = ['任务名', '成员', '项目', '状态', '平均利用率（%）', '有卡的时间（%）', '开跑', '被收回', '其中在回收潮里', '一般跑（小时）', '一般等（分钟）', '卡时', '其中这段时间里的卡时', '统计的小时数'];
const RUNS_SAVED = ['任务名', '任务号', '成员', '项目', '集群', '资源', '卡', '提交', '开跑', '结束', '结果', '在回收潮里', '等了（分钟）', '跑了（小时）', '平均利用率（%）', '卡时'];
const saved = (rows, mean) => [NAMES_SAVED, rows.map((r) => [r.name, r.user, r.mine ? project(r.project).name : '', endName(r.state), mean.has(r.key) ? Math.round(mean.get(r.key).v) : null, Math.round(r.share * 100), r.count, r.taken, r.gone.filter((x) => x.wave).length,
  r.life ? +(r.life.s / HOUR).toFixed(2) : null, r.wait === null ? null : Math.round(r.wait / 60), +r.hours.toFixed(2), +r.within.toFixed(2), hours()])];
const savedRuns = (rows, util) => [RUNS_SAVED, rows.map((r) => [r.name, r.of.name, r.user, r.mine ? project(r.project).name : '', r.cluster, quotaText(r.quota), r.of.gpus, ...[r.of.created, r.of.started, r.of.ended].map((t) => isNum(t) ? stampFull(t) : ''), endName(r.state),
  r.state === 'taken' ? r.wave ? '是' : '不是' : '', Math.round(r.waited / 60), r.ran === null ? null : +(r.ran / HOUR).toFixed(2), util.has(r.key) ? Math.round(util.get(r.key).v) : null, +r.hours.toFixed(2)])];

/* The mark says how the newest run stands, and gives way to the box when the row is pointed at or picked. The number of a job
 * stands there only when it is what was searched for. */
function nameCell(row, r, words, fit, on, by) {
  const cut = row.name.length > fit && !words.some((w) => has(row.name, w));
  return h('span', { class: 'j-name' }, h('span', { class: 'j-mark' }, phase(r.of),
    h('button', { type: 'button', class: 'j-box', role: 'checkbox', tabindex: '-1', 'aria-checked': String(on), 'aria-label': `选 ${row.name}`, onclick: () => screen.toggle(row) }, icon('tick'))),
  h('span', { class: classes('j-word', cut && 'is-long'), ...(cut || row.again ? told(() => ({ title: row.name, note: row.again ? often([row]) : '' })) : {}) }, cut ? shortened(row.name, fit) : marked(row.name, words, fit)), by ? h('code', null, marked(by.of.name, words)) : null);
}

function lane(r, m, c, say) {
  return h(Lane, { runs: r.boxes, t0: m.from, t1: m.to, waves: c.waves, color: colorOf(r), lit: c.lit, selected: route.args.job || null, say, label: often([r]), tip: (b, all) => runTip(b.of, m.to, all), onPick: (b, el) => openRun(b.of, el) });
}

function takenWidth(rows) { return clamp(rows.reduce((n, r) => Math.max(n, num(r.taken).length + num(r.count).length), 0) * 0.8 + 4.8, 7.2, 12).toFixed(1) + 'rem'; }
function takenCell(r) {
  const wave = r.gone.filter((x) => x.wave).length;
  return h('span', { class: classes('j-taken', r.again && 'is-again'), ...(r.taken ? told(() => ({ title: often([r]), rows: [{ name: '在回收潮里', value: num(wave) + ' 次' }, { name: '不在', value: num(r.taken - wave) + ' 次' }] })) : {}) },
    r.again ? icon('taken') : null, h('b', { class: r.taken ? '' : 'j-zero' }, num(r.taken)), h('span', null, '/' + num(r.count)));
}

/* The run a row speaks of: the one that says how the name stands, or while one way to end is chosen the last that ended so. */
function spoken(r, f) {
  const those = !f.state || f.state === r.state || f.state === 'running' ? [] : f.state === 'queued' ? r.waits.slice(0, 1) : r.runs.filter((x) => x.state === f.state);
  return those.length ? those.reduce((a, b) => (b.of.ended || 0) > (a.of.ended || 0) ? b : a) : r.now;      // a name that is compared may have none
}

/* The cards of a name that are held without computing. */
const still = (r, read) => r.alive.flatMap((x) => read.get(x.key) || []).filter(isIdle);
/* What a name does now and since when; a card that holds still is said first. Where the lane says for how long it runs, this says since when. */
function stateCell(r, m, read, say, one) {
  const at = (word, rest, props) => h('span', { ...props, class: classes('j-state', props && props.class) }, h('b', null, word), rest ? h('span', null, rest) : null);
  if (one !== r.now) return at(nameOf(one.of), ago(one.of.ended, m.to), { class: 'is-over' });
  if (r.state === 'queued') { const due = dueOf(r.waits), late = lateOf(r.waits), soon = due.text === '启动中'; return at([late ? icon('warning') : null, soon ? due.text : endName('queued')], soon ? '' : due.text, told(() => waitTip(r.waits, due, late))); }
  if (r.state !== 'running') return at(nameOf(r.now.of), ago(r.now.of.ended, m.to), { class: 'is-over' });
  const low = still(r, read);
  if (low.length) return at([icon(low.every((c) => c.state === 'idle') ? 'ring' : 'halt'), '没在算'], r.alive.length > 1 ? `${num(low.length)} 张` : stillFor(low.reduce((a, b) => b.idleMin > a.idleMin ? b : a)));
  return r.alive.length > 1 ? at('在跑', `${num(r.alive.length)} 个`) : at(nameOf(r.now.of), say ? `${when(r.now.of.started, m.to)} 起` : spanSec(r.now.ran));
}

/* The readings of the cards that run, by run. */
const grouped = new WeakMap();
function readings() {
  const { list } = cards();
  let by = grouped.get(list);
  if (!by) { grouped.set(list, by = new Map()); for (const c of list) { if (!by.has(c.run)) by.set(c.run, []); by.get(c.run).push(c); } }
  return by;
}

/* How hard the cards of each run worked: {v, sum, n, part}, the sum and the number of its readings, so that a mean over several is one over all of
 * their readings. The answer about the runs has that for the whole life of each. Without it the readings of the range are taken, as far back as
 * they go; `part` says how far that is for a run that began earlier: "近 24 小时". Before there are any of these, the ones of now. */
const measures = new WeakMap(), NOW = '现在';
function measured(m) {
  const a = m.runs.some((r) => r.util !== null) ? null : use('/api/gpu/matrix', { hours: hours(), all: 1 }, { every: 300 }).data, read = readings();
  if (a && !measures.has(a)) {
    const by = new Map();
    let at = a.n;
    for (const c of a.cards || []) { const k = c.job + ':' + c.uid, x = by.get(k) || { sum: 0, n: 0 }, v = c.util.filter(isNum), i = c.util.findIndex(isNum);
      // That answer holds the last reading for another step when a run has ended: it counts once.
      if (isNum(c.ended) && v.length > 1 && v[v.length - 1] === v[v.length - 2]) v.pop();
      if (i >= 0 && i < at) at = i;
      x.sum += sum(v);
      x.n += v.length;
      by.set(k, x);
    }
    measures.set(a, { by, from: a.from + at * a.step });
  }
  return memo('jobs.measured', [m, a, read], () => {
    const out = new Map(), { by, from } = a ? measures.get(a) : { by: NOTHING, from: Infinity }, put = (r, s, n, part = '') => out.set(r.key, { v: s / n, sum: s, n, part });
    const back = a && (a.now - from > hours() * HOUR * 0.9 ? `近 ${rangeName()}` : `近 ${spanSec(a.now - from)}`);
    for (const r of m.runs) {
      const x = by.get(r.key), last = (read.get(r.key) || []).filter((c) => isNum(c.util));
      if (r.util !== null) put(r, r.util * Math.max(1, r.samples), Math.max(1, r.samples));
      else if (x && x.n) put(r, x.sum, x.n, r.of.started < from - 2 * a.step ? back : '');
      else if (last.length) put(r, sum(last, (c) => c.util), last.length, r.ran > 900 ? NOW : '');
    }
    return out;
  });
}
/** The mean of each name, over all readings of its runs. */
const means = (rows, util) => memo('jobs.means', [rows, util], () => new Map(rows.map((r) => {
  const list = r.runs.map((x) => util.get(x.key)).filter(Boolean), n = sum(list, (x) => x.n);
  return [r.key, n ? { v: sum(list, (x) => x.sum) / n, part: partly(list) || (list.find((x) => x.part) || {}).part || '' } : null];
}).filter((e) => e[1])));

/* ------------------------------------------------------- names side by side */

/** The names that are picked, or all when they are few: how long each of their runs lasted, the longest first, and the figures to compare. One
 * alone has its runs in the order of time, and two of them can be ticked. */
function sideBySide(m, rows, f, own, util, pair) {
  const alone = rows.length === 1, single = alone && rows[0].runs.length === 1, mean = means(rows, util), two = pair.length ? inOrder(pair) : null;
  const groups = memo('jobs.pipes', [rows, !!two, room.w], () => rows.map((r) => ({ key: r.key, color: colorOf(r), half: r.life && r.count > NAMED ? r.life.s : null, bars: alone ? inTime(r.runs, m, !!two) : byLength(r.runs) })));
  return h('section', { key: 'side', class: classes('panel j-side', (own || f.only) && 'is-tall', single && 'is-single'), 'aria-label': '并排比较' },
    h('header', { class: 'panel-head' }, h('h3', { class: 'j-who' }, own && !alone ? '每次跑了多久' : alone ? [swatch(colorOf(rows[0])), rows[0].name] : `比较 ${num(rows.length)} 个任务名`),
      h('p', { class: 'panel-note' }, two ? twoSaid(m, two, util) : longest(rows)), h('div', { class: 'panel-end' }, actions(rows, mean, f, own, pair))),
    h('div', { class: classes('j-cols', two && 'has-two'), 'data-scroll': true }, h('div', { class: 'j-wide', style: { '--n': rows.length } },
      h('ul', { class: 'j-ones' }, rows.map((r) => one(r, mean.get(r.key), own, alone, lettersBeside(rows.length, own)))),
      single ? null : h('div', { class: 'fill' }, h(Pipes, { label: `每次跑了多久：${rows.map((r) => `${r.name} ${often([r])}`).join('；')}`, height: 'fill', timed: alone, word: '一般', groups, selected: route.args.job || null,
        tip: (b) => runTip(b.of, m.to), onPick: (b, el) => openRun(b.of, el) })),
      alone && rows[0].count > 1 && rows[0].runs.length <= FEW ? ticks(m, groups[0].bars, pair) : null), two ? duo(m, two, util) : null));
}
/* In the order of time; where there is room each says its day and its time. */
const inTime = (runs, m, two) => { const bars = dated(runs); return bars.length * 8 > plate() * (two ? 0.36 : 0.94) ? bars : bars.map((b) => ({ ...b, under: when(begun({ of: b.of }), m.to) })); };
const byLength = (runs) => runs.filter((x) => x.ran !== null).sort((a, b) => b.ran - a.ran).map((x) => ({ key: x.key, s: x.ran, end: x.state, of: x.of }));

/* Under each pipe the box that takes this run into the comparison. */
const ticks = (m, bars, pair) => h('div', { class: 'j-ticks', role: 'group', 'aria-label': '勾两次来比较' }, h('small', null, '勾两次'), bars.map((b) => h('span', { key: b.key }, b.s === null ? null
  : h('button', { type: 'button', class: 'j-tick', role: 'checkbox', 'aria-checked': String(pair.some((r) => r.key === b.key)), 'aria-label': `比较 ${when(b.of.started, m.to)} 开跑的这次`, onclick: () => tick(b.key) }, icon('tick')))));

/* What can be done with them. */
function actions(rows, mean, f, own, pair) {
  const jobs = rows.flatMap((r) => r.runs), ids = (list) => list.map((r) => r.of.name), last = rows.length === 1 && !pair.length ? lately(rows[0]) : [];
  const menu = () => [copies('任务名', rows.map((r) => r.name), '任务名'), copies('在跑的任务号', ids(jobs.filter((r) => r.state === 'running')), '任务号'), copies('所有任务号', ids(jobs), '任务号')];
  return [
    last.length > 1 ? button('比较最近两次', () => setPair(last), { quiet: true }) : null,
    own ? null : button('只看这些', () => setArgs({ only: f.only ? null : 1 }), { quiet: true, class: classes('j-only', f.only && 'is-on') }),
    h('button', { type: 'button', class: 'btn is-quiet', 'aria-haspopup': 'menu', onclick: (e) => openMenu('jobs-copy', e.currentTarget, menu(), { align: 'end', label: '复制' }) }, icon('copy'), '复制'),
    button('导出 CSV', () => saveRows('任务对比', ...saved(rows, mean)), { icon: 'save', quiet: true }),
    own ? null : h('button', { type: 'button', class: 'icon-btn', 'aria-label': '清掉所选', title: '清掉所选（esc）', onclick: () => setPicks([]) }, icon('close'))];
}

/* How long its runs usually last, or how long the only one ran or waits. */
const leading = (r) => r.count > 1 ? [lived(r.life), '一般跑'] : r.now.ran === null ? [spanSec(r.now.waited), '等了'] : [spanSec(r.now.ran), '跑了'];

/* The letters of a name there is room for above one of n columns: beside it stand the colour and the cross. */
const lettersBeside = (n, own) => Math.floor((Math.max(14, (plate() - 7.8) / n) - (own ? 2.3 : 4.9)) / LETTER);

function one(r, util, own, alone, fit) {
  const fact = (value, word, cls) => h('div', { class: cls }, h('b', { class: 'num' }, value), h('span', null, word)), long = r.name.length > fit;
  return h('li', { key: r.key }, alone ? null : h('div', { class: 'j-who' }, swatch(colorOf(r)),
    h('button', { type: 'button', class: classes('j-word', long && 'is-long'), onclick: (e) => openRun(spoken(r, filters('')).of, e.currentTarget), ...(long ? told(() => ({ title: r.name })) : {}) }, long ? shortened(r.name, fit) : r.name),
    own ? null : h('button', { type: 'button', class: 'j-drop', 'aria-label': `不比较 ${r.name}`, title: '不比较', onclick: () => toggle(r) }, icon('close'))),
  h('div', { class: 'j-facts' }, fact(...leading(r), 'is-lead'),
    r.count ? [fact([num(r.taken), h('small', null, '/' + num(r.count))], '被收回'), fact(percent(r.share * 100), '有卡的时间'), util ? fact(percent(util.v), '平均利用率') : null, fact(num(r.within, r.within < 100 ? 1 : 0), '卡时')] : null));
}

/* Of one name whether its cards were taken together with many others or alone, for the rest stands in its figures. */
function inWaves(r) {
  const n = r.taken, wave = r.gone.filter((x) => x.wave).length;
  return !n ? often([r]) : `被收回 ${num(n)} 次，${n === 1 ? wave ? '在' : '不在' : wave === n ? '都在' : wave ? `${num(wave)} 次在` : '都不在'}回收潮里`;
}

/* Which of them usually runs longest, and which shortest. */
function longest(rows) {
  if (rows.length === 1) return inWaves(rows[0]);
  const list = rows.filter((r) => r.life && r.count > 1).sort((a, b) => b.life.s - a.life.s), a = list[0], b = list[list.length - 1], said = (r) => (r.life.least ? '至少 ' : '') + spanSec(r.life.s);
  if (list.length < 2) return often(rows);
  if (a.life.s - b.life.s < a.life.s * 0.1) return `${list.length > 2 ? `${num(list.length)} 个` : `${a.name} 和 ${b.name} `}差不多，一般都跑 ${said(b)}`;
  return `${a.name} 一般跑得最久，${said(a)}，最短的${list.filter((r) => said(r) === said(b)).length > 1 ? '' : ` ${b.name} `}是 ${said(b)}`;
}

/* ------------------------------------------------------------------ two runs */

const begun = (r) => r.of.started ?? r.of.created, inOrder = (pair) => pair.slice().sort((a, b) => begun(b) - begun(a));
const COURSES = ['var(--u3)', 'var(--ink-2)'];          // of the later one and of the earlier one

/** The plate for two runs of the list, or for one that waits for its second. */
function twoRuns(m, pair, util, tall) {
  const list = inOrder(pair), [a, b] = list, last = b ? null : m.runs.filter((r) => r.name === a.name && r.user === a.user && r.ran !== null && begun(r) < begun(a)).reduce((x, y) => !x || begun(y) > begun(x) ? y : x, null);
  return h('section', { key: 'side', class: classes('panel j-side', tall && 'is-tall'), 'aria-label': '比较两次' },
    h('header', { class: 'panel-head' }, h('h3', { class: 'j-who' }, !b || (a.name === b.name && a.user === b.user) ? [swatch(colorOf(a)), a.name] : '比较两个任务'), h('p', { class: 'panel-note' }, twoSaid(m, list, util)),
      h('div', { class: 'panel-end' }, last ? button('和上一次比', () => setPair([last.key, a.key]), { quiet: true }) : null, h('button', { type: 'button', class: 'icon-btn', 'aria-label': '清掉所选', title: '清掉所选（esc）', onclick: () => setPair([]) }, icon('close')))),
    h('div', { class: 'j-cols' }, duo(m, list, util)));
}

/* What the cards of a run did, where that was read: only mine are. */
const pastOf = (r) => r.mine && r.ran !== null ? use('/api/job/history', { key: r.key }, { every: 300, follow: r.state === 'running', slot: 'job:' + r.key }) : { data: null, pending: false };
/* The mean of one measure over the readings of a run: as the list has it when that is of the whole run, else from its own history. */
function meanOf(r, util, at = 1) {
  const u = at === 1 ? util.get(r.key) : null;
  return u && !u.part ? u.v : average(((pastOf(r).data || {}).cards || []).flatMap((c) => c.points), (q) => q[at]) ?? (u ? u.v : null);
}
/* What its cards did on average, step by step from the start: [[hours, 0..1], …]. The last reading holds until the end, which comes less than
 * a step later. */
function courseOf(answer, r, step) {
  const by = new Map();
  for (const c of (answer && answer.cards) || []) for (const q of c.points) {
    const t = q[0] - r.of.started, k = Math.floor(t / step), s = by.get(k) || [0, 0, 0];
    if (isNum(q[1]) && t > -1) by.set(k, [s[0] + t, s[1] + q[1], s[2] + 1]);
  }
  const out = [...by.values()].map(([t, v, n]) => [t / n, v / n / 100]).sort((a, b) => a[0] - b[0]), last = out[out.length - 1];
  if (last && r.ran > last[0] && r.ran - last[0] < 1.5 * step) out.push([r.ran, last[1]]);
  // Hours without a reading stay empty: a line through them would invent one. How far apart readings are depends on the settings.
  const far = 2.5 * Math.max(step, median(out.slice(1).map((q, i) => q[0] - out[i][0])) || 0);
  return out.flatMap(([t, v], i) => [...(i && t - out[i - 1][0] > far ? [[(t + out[i - 1][0]) / 2 / HOUR, null]] : []), [t / HOUR, v]]);
}

/* "后一次多跑 40 分钟，利用率高 12 个百分点", from the figures that stand below it. */
function twoSaid(m, [a, b], util) {
  if (!b) return '再勾一个，两次的利用率就从开跑起叠在一起';
  const same = a.name === b.name && a.user === b.user, A = same ? '后一次' : a.name + ' ', B = same ? '前一次' : b.name + ' ', both = same ? '两次' : '两个', on = [a, b].filter((r) => r.state === 'running'), out = [a, b].find((r) => r.ran === null);
  if (out) return `${out === a ? A : B}还没开跑，等了 ${spanSec(out.waited)}`;
  const u = [a, b].map((r) => meanOf(r, util)), d = u.every(isNum) ? Math.round(u[0]) - Math.round(u[1]) : null, close = Math.abs(a.ran - b.ran) < Math.max(300, 0.1 * Math.max(a.ran, b.ran)), alike = d === null || Math.abs(d) <= 5;
  const work = d === null ? '' : alike ? '，利用率差不多' : `，利用率${d > 0 ? '高' : '低'} ${num(Math.abs(d))} 个百分点`;
  if (on.length === 2) return `${both}都在跑，${alike ? work.slice(1) || '还没有读数' : (A + work.slice(1)).replace(' 利', ' 的利')}`;
  if (on.length) return `${on[0] === a ? A : B}还在跑，已经 ${spanSec(on[0].ran)}${on[0] === a ? work : d === null || alike ? work : `，利用率${d < 0 ? '高' : '低'} ${num(Math.abs(d))} 个百分点`}`;
  if (close && alike) return `${both}差不多，${spanSec(a.ran) === spanSec(b.ran) ? `都跑了 ${spanSec(a.ran)}` : `跑了 ${spanSec(a.ran)}和 ${spanSec(b.ran)}`}`;
  return `${A}${close ? '跑得差不多久' : `${a.ran > b.ran ? '多' : '少'}跑 ${spanSec(Math.abs(a.ran - b.ran))}`}${work}`;
}

/* The figures of both in two columns, the later one first, and what their cards did, one course over the other, each from its own start. Where the
 * two have the same figure it stands back. */
function duo(m, list, util) {
  const [a, b] = list, same = b && a.name === b.name && a.user === b.user, heads = list.map((r, i) => !b ? '这一次' : same ? i ? '前一次' : '后一次' : r.name), past = list.map(pastOf), said = (v) => isNum(v) ? num(v) + '%' : '';
  const rows = [['开跑', (r) => r.ran === null ? '还没有' : when(r.of.started, m.to)], ['跑了', (r) => r.ran === null ? '' : spanSec(r.ran)], ['平均利用率', (r) => said(meanOf(r, util))], ['平均显存', (r) => said(meanOf(r, util, 2))],
    ['结果', (r) => nameOf(r.of)], ['等了', (r) => spanSec(r.waited)], ['集群', (r) => clusterShort(r.cluster)], list.some((r) => r.of.gpus > 1) && ['卡', (r) => num(r.of.gpus) + ' 张']].filter(Boolean).map(([word, f]) => [word, list.map(f)]).filter(([, v]) => v.some(Boolean));
  const far = Math.max(300, ...list.map((r) => r.ran || 0)), answers = past.map((p) => p.data);
  return h('div', { key: 'duo', class: 'j-duo' },
    h('table', { class: 'j-two' }, h('thead', null, h('tr', null, h('td'), list.map((r, i) => h('th', { key: r.key, scope: 'col' }, h('span', { class: 'j-who' }, swatch(COURSES[i]), h('button', { type: 'button', class: 'j-word', onclick: (e) => openRun(r.of, e.currentTarget), ...told(() => runTip(r.of, m.to)) }, heads[i]),
      h('button', { type: 'button', class: 'j-drop', 'aria-label': '不比较这次', title: '不比较', onclick: () => tick(r.key) }, icon('close'))))))),
    h('tbody', null, rows.map(([word, v]) => h('tr', { key: word, class: v.length > 1 && v[0] === v[1] ? 'is-same' : '' }, h('th', { scope: 'row' }, word), v.map((text, i) => h('td', { key: i }, text)))))),
    h('div', { class: 'fill' }, memo('jobs.duo', [...list.map((r) => r.key + ' ' + Math.round((r.ran || 0) / 60)), ...answers, past.some((p) => p.pending)], () => {
      const step = Math.max(300, far / 120), lines = list.map((r, i) => courseOf(answers[i], r, step));
      if (!lines.some((l) => l.length)) return past.some((p) => p.pending) ? h('div', { class: 'j-none' }) : h('p', { class: 'j-unread' }, list.every((r) => r.mine) ? '没有读到利用率' : '别人的卡读不到利用率');
      return h(CurveChart, { label: `利用率，从开跑算起：${heads.join('和')}`, height: 'fill', x1: far / HOUR, max: 1, ticks: along(far), axis: (v) => num(v * 100) + '%', format: (v) => pctText(v * 100, 0), at: (v) => `开跑 ${spanMin(v * 60)}以后`,
        series: list.map((r, i) => ({ id: r.key, name: heads[i], color: COURSES[i], points: lines[i], fill: !i })),
        marks: list.map((r, i) => ({ r, last: lines[i][lines[i].length - 1] })).filter((x) => x.last && x.r.state !== 'running').map(({ r, last }) => ({ x: last[0], y: last[1], name: endName(r.state) })) });
    })));
}
/* The names under the axis: the start, then hours, and minutes where it is short. */
function along(s) {
  const least = [300, 600, 900, 1800].find((n) => s / n <= 6);
  return [[0, '开跑'], ...s < 1.5 * HOUR && least ? Array.from({ length: Math.floor(s / least) }, (_, i) => [(i + 1) * least / HOUR, (i + 1) * least / 60 + ' 分钟']) : hoursAlong(s, 0.1).map((n) => [n, n < 48 ? n + ' 小时' : n / 24 + ' 天'])];
}

/* ------------------------------------------------------------ one row per run */

function oneByOne(m, c, f, all, util) {
  const queue = f.state === 'queued', id = queue ? 'runs.waits' : 'runs', from = [queue ? 'waited' : 'started', 'desc'], width = nameWidth(m), fit = Math.floor((width - BESIDE) / LETTER), row = Math.min(4, rowHeight(c.runs.length)), cut = usualLives(c.runs), s = lifeScale('runs', cut.lives), hint = (r) => (e) => showTip(e.currentTarget, e.clientX, e.clientY, runTip(r.of, m.to));
  const self = (r) => r, columns = [
    { key: 'name', label: ['任务名', h('b', null, num(c.runs.length))], width: 'var(--j-name)', cell: (r) => nameCell(r, r, f.words, fit, f.pair.includes(r.key)) },
    { key: 'id', label: '任务号', width: '10.8rem', hide: 'md', sort: (r) => r.of.name, cell: (r) => h('code', null, marked(r.of.name, f.words)) },
    all && userOf(), !queue && clusterOf(m, self, 'sm'),
    { key: 'quota', label: '资源', width: '5.4rem', hide: 'lg', cell: (r) => quotaText(r.quota) },
    !queue && cardsOf(m, self),
    !queue && { key: 'started', label: '开跑', width: '11.4rem', num: true, sort: (r) => r.of.started ?? null, cell: (r) => startCell(r, m) },
    !queue && { key: 'waited', label: '等了', width: '7.6rem', num: true, cell: (r) => spanSec(r.waited) },
    { key: 'span', label: lifeAxis(s), sortable: false, cls: 'j-lane', cell: (r) => lifeBar(cut.short(r), s, colorOf(r), { class: classes('life', r.ran > cut.ran && 'is-longer', r.waited > cut.waited && 'is-earlier'), onpointermove: hint(r), onpointerleave: (e) => hideTip(e.currentTarget) }) },
    ...queue ? waitsOf(m, (r) => [r]) : [
      { key: 'ran', label: '跑了', width: '7.4rem', num: true, cell: (r) => r.ran === null ? blank() : spanSec(r.ran) },
      { key: 'state', label: '结果', width: '6.4rem', first: 'asc', sort: (r) => RANK[r.state], cell: (r) => nameOf(r.of) },
      { key: 'ended', label: '结束', width: '11.4rem', num: true, hide: 'lg', sort: (r) => r.of.ended ?? null, cell: (r) => isNum(r.of.ended) ? moment(r.of.ended, m.to) : blank() },
      util.size > 0 && utilOf((r) => util.get(r.key), c.runs.map((r) => util.get(r.key)).filter(Boolean)), hoursOf('6.8rem', 'lg')],
  ].filter(Boolean);
  const rows = ordered(id, c.runs, columns, from, queue ? forecast().data : util);
  return { rows, columns, row,
    view: () => h('div', { class: classes('j-runs', queue && later(c.runs, (r) => [r]) && 'is-far'), style: Object.assign({ '--j-name': width + 'rem', '--row': row + 'rem' }, s.lines) },
      table({ name: id, columns, rows, presorted: true, sort: from, key: (r) => r.key, rowHeight: row, current: (rows.find(isOpen) || {}).key, rowClass: (r) => f.pair.includes(r.key) && 'is-picked', onRow: (r, el) => openRun(r.of, el) })),
    save: () => savedRuns(rows, util),
  };
}
/* One that ran for days would press all others into nothing. So the strip ends where all but a twentieth of them do, and the bar of a longer one is
 * broken: how long it was stands beside it. */
const usualLives = (runs) => memo('jobs.usual', [runs], () => {
  const end = (f) => { const v = runs.map(f).filter((x) => x > 0).sort((a, b) => b - a), next = v[Math.max(1, Math.floor(v.length / 20))]; return v.length >= SIDE && v[0] > 1.5 * next ? next : Infinity; };
  const ran = end((r) => r.ran || 0), waited = end((r) => r.waited), short = (r) => r.ran > ran || r.waited > waited ? { ...r, ran: r.ran === null ? null : Math.min(r.ran, ran), waited: Math.min(r.waited, waited) } : r;
  return { ran, waited, short, lives: runs.map(short) };
});
/* When it started, or when that is likely. */
function startCell(r, m) {
  if (isNum(r.of.started)) return moment(r.of.started, m.to);
  if (r.state !== 'queued') return blank();
  const due = dueOf([r]);
  return h('span', { class: 'dim', ...told(() => waitTip([r], due, lateOf([r]))) }, due.t ? ['约 ', moment(due.t, m.to)] : due.text);
}
