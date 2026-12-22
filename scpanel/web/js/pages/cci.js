/* CCI: the containers of the workspace. One comes to see who has held a card for how long, and whether one holds one oneself. So the open ones
 * stand under each other, the longest first, each a bar as long as the time since it was created and as thick as its share of a card, mine in ink.
 * Those that are not open are lists below. */

import { h, classes, memo } from '../core/dom.js';
import { state } from '../core/data.js';
import { ago, beijing, isNum, num, now, spanParts, stampFull, sum, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { clusterShort } from '../core/names.js';
import { hashFor, route, setArgs } from '../core/router.js';
import { containerCommand } from '../core/runs.js';
import { fetched, kindOf, saidAbove } from '../core/status.js';
import { niceStep, told } from '../charts/core.js';
import { empty, levelIcon, longName, waiting } from '../parts/bits.js';
import { search } from '../parts/controls.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { copyText } from '../parts/share.js';
import { sockets } from '../parts/sockets.js';

/* ---------------------------------------------------------- the containers */

/* What the platform calls a state, as a word and a sign. One that is not here is shown as it comes. */
const STATES = { RUNNING: ['开着', 'running'], PROGRESSING: ['启动中', 'queued'], STARTING: ['启动中', 'queued'], PENDING: ['在排队', 'queued'], SUSPENDED: ['已挂起', 'pause'], STOPPED: ['已停止', 'stopped'], FAILED: ['失败', 'failed'] }, SHUT = ['SUSPENDED', 'STOPPED', 'FAILED'];
const WHOLE = 80, HOUR = 3600, DAY = 86400;     // WHOLE: GB of memory a whole card has
const memoryOf = (a) => { const m = /(\d+) ?GB$/i.exec(a.spec || ''); return m ? Number(m[1]) : null; };

/** An app with its names, whether it is open, and what it takes: `cards` with every instance of it up, `holds` by now. */
function read(a) {
  // A state nobody has heard of counts as open while instances of it are up.
  const shut = SHUT.includes(a.state), up = shut ? 0 : a.ready, n = Math.max(up, a.total, 1), [word, sign] = STATES[a.state] || [a.state || '状态不明', 'none'];
  return Object.assign({}, a, { id: a.name, name: a.display_name || a.name, word, sign, open: !shut && (up > 0 || a.state in STATES), holds: a.gpus * up,
    cards: a.gpus * n, cores: (a.vcpu || 0) * n, memory: (a.mem_gib || 0) * n, mig: /mig/i.test(a.cluster) || /\dg[-.]\d+g/i.test(a.spec || ''), gb: memoryOf(a) || WHOLE });
}

const made = new WeakMap();
/** The containers, worked out once per snapshot. Without the other members it is about mine alone. */
function model(s) {
  if (made.has(s)) return made.get(s);
  const named = s.config.show_other_users !== false, all = (s.cci_apps || []).filter((a) => named || a.mine).map(read), born = (a) => a.created || Infinity;
  // What takes a card comes before what takes none, and the oldest is the first of its kind; of those that are not open it is the newest.
  const open = all.filter((a) => a.open).sort((x, y) => (y.cards > 0) - (x.cards > 0) || born(x) - born(y)), shut = all.filter((a) => !a.open).sort((x, y) => (y.created || 0) - (x.created || 0));
  // Which cluster it is on is worth saying only where there is more than one.
  if ((s.clusters || []).length < 2 && new Set(all.map((a) => a.cluster)).size < 2) for (const a of all) a.alone = true;
  const m = { named, all, open, shut, mine: all.filter((a) => a.mine), scale: scaleOf(open) };
  made.set(s, m);
  return m;
}

/** How many of some containers are open, how many wait or are on their way, and how many are in a state nobody has heard of. */
function tally(list) {
  const as = (word) => list.filter((a) => a.word === word).length, open = as('开着'), waits = as('在排队'), coming = as('启动中');
  return { open, waits, coming, odd: list.filter((a) => a.open).length - open - waits - coming };
}

/** What some containers hold: "2 张卡", "5 份 MIG". */
const heldBy = (list) => [[false, '张卡'], [true, '份 MIG']].map(([mig, word]) => ({ n: sum(list, (a) => a.mig === mig ? a.holds : 0), word })).filter((x) => x.n);

const ageOf = (a) => a.created ? Math.max(0, now() - a.created) : 0;
/** Its age as a figure and its unit. Containers of hours and of weeks stand beside each other, so days begin after 24 hours: "30 小时" would look older than "3.2 天". */
const ageParts = (a) => { const s = ageOf(a); return s < DAY ? spanParts(s / 60) : [num(s / DAY, s < 9.95 * DAY ? 1 : 0), '天']; };
const age = (a) => ageParts(a).filter(Boolean).join(' ') + '前创建';

/* What a cell of a bar stands for: a day, an hour as long as none of them is much older than one, more than a day where that would be too narrow. */
const CELLS = [[HOUR, '小时', 1.5 * DAY], [DAY, '天', 45 * DAY], [7 * DAY, '周', 315 * DAY], [30 * DAY, '个月', Infinity]], HOURS = [1, 2, 3, 6];
/** One length for all: how long the longest is, what a cell is, and where the axis has its marks, in cells. */
function scaleOf(open) {
  const most = Math.max(HOUR, ...open.map(ageOf)), [cell, word] = CELLS.find((c) => most < c[2]), n = most / cell, step = cell === HOUR ? HOURS.find((k) => n / k <= 7) : niceStep(n, 7, true);
  return { most, cell, word, marks: Array.from({ length: Math.floor(n / step) + 1 }, (_, i) => i * step) };
}

/* ---------------------------------------------------------------- the page */

const MANY = 24;                                // from so many containers on there is a search
const WHAT = ['CCI 是写代码和调试用的容器，', '占了卡就一直占着，挂起才放开'];

export function view() {
  const s = state.snap, m = model(s), src = s.sources.cci || {}, only = !!route.args.mine, q = (route.args.q || '').trim().toLowerCase();
  if (!m.all.length) return h('section', { class: 'panel is-lead cc-none' }, fetched('cci') ? sockets(m.named ? '现在没有容器' : '我没有容器', { note: WHAT.join('') }) : src.ok === false ? empty('没有取到容器', { icon: 'warning', note: src.error }) : waiting(320));
  if (only) undoes(() => setArgs({ mine: null }), 'mine');
  if (q) undoes(() => setArgs({ q: null }), 'q');
  const words = q.split(/\s+/).filter(Boolean), finds = m.all.length > MANY || q ? search({ label: '找容器或成员', value: route.args.q || '', onChange: (v) => setArgs({ q: v || null }, true) }) : null;
  const text = (a) => [a.name, a.id, a.user, a.mine ? '我' : '', a.cluster, clusterShort(a.cluster), a.word, a.spec].join(' ').toLowerCase(), is = (a) => (!only || a.mine) && words.every((w) => text(a).includes(w));
  const open = m.open.filter(is), shut = m.shut.filter(is);
  return panel({ id: 'cci', name: 'CCI', label: '容器', class: 'is-lead cc', start: lead(m, only, !finds), end: finds, table: () => sheet([...open, ...shut]) },
    src.ok === false && !saidAbove(src.error) ? h('p', { class: 'cc-late' }, levelIcon('warning'), `${kindOf(src.error_kind, src.error) || '没有取到'}，这是${isNum(src.updated_at) ? ` ${ago(src.updated_at)}` : '上一次'}取到的`) : null,
    !open.length && !shut.length ? h('div', { class: 'cc-nil' }, sockets(route.args.q ? '没有符合的容器' : '我没有容器', { action: { text: '看全部', run: () => setArgs({ mine: null, q: null }) } }))
      : memo('cci.field', [m, only, q, Math.floor(now() / 60)], () => h('div', null, open.length ? [sums(open), field(open, shut, m.scale)] : null, shut.length ? lists(shut) : null)));
}

/** Everything in the head speaks of the open ones, mine too: whether I hold something is the first thing to know. `room`: its end is free for what CCI is. */
function lead(m, only, room) {
  const { open, waits, coming, odd } = tally(m.all), mine = m.mine.filter((a) => a.open).length;
  const fact = (n, word) => n ? h('div', { key: word, class: 'fact' }, h('b', { class: 'num' }, num(n)), h('span', null, word)) : null;
  return h('div', { class: classes('lead cc-lead', room && 'has-room') }, h('b', { class: classes('num big', !open && 'is-nil') }, num(open)), h('div', { class: 'lead-cap' }, h('small', null, `${m.named ? '一共' : '我一共'} ${num(m.all.length)} 个`), '个容器开着'),
    heldBy(m.open).map((x) => fact(x.n, x.word)), fact(waits, '在排队'), fact(coming, '启动中'), fact(odd, '状态不明'),
    m.named ? h('button', { type: 'button', class: 'fact', disabled: !m.mine.length, 'aria-pressed': String(only), title: only ? '看全部容器' : '只看我的容器', onclick: () => setArgs({ mine: only ? null : true }) }, h('b', { class: classes('num', !mine && 'is-nil') }, num(mine)), h('span', null, '我的')) : null,
    h('p', { class: 'cc-what' }, WHAT.map((text) => h('span', { key: text }, text))));
}

/** What is on the page as a table, in the same order. A slice of a card is no card, so it has a column of its own. */
function sheet(list) {
  const amount = (text) => ({ text, num: true });
  return { head: ['容器', '编号', '成员', '集群', '状态', amount('就绪'), amount('实例'), amount('卡'), amount('MIG（份）'), amount('核'), amount('内存（GiB）'), '规格', '创建'],
    rows: list.map((a) => [a.name, a.id, a.user, a.cluster, a.word, a.ready, a.total, a.mig ? 0 : a.cards, a.mig ? a.cards : 0, isNum(a.vcpu) ? a.cores : null, isNum(a.mem_gib) ? a.memory : null, a.spec, stampFull(a.created)]) };
}

/* ------------------------------------------------------------ who holds how much */

const place = (a) => a.alone ? null : h('a', { key: a.cluster, class: 'cc-link', href: hashFor('clusters', { cluster: a.cluster }), title: `${a.cluster}，看这个集群` }, clusterShort(a.cluster));
const person = (a) => a.mine ? h('span', null, '我') : h('a', { key: a.user, class: 'cc-link', href: hashFor('members', { user: a.user }), title: `${a.user}，看这个人的用量` }, a.user);
const A_FEW = 5;

/** A line per cluster with the people and what each of them holds, the largest first: only where one would have to add it up from many bars. */
function sums(open) {
  const of = (list, key) => { const by = new Map(); for (const a of list) by.set(a[key], [...(by.get(a[key]) || []), a]); return [...by.values()]; }, holding = open.filter((a) => a.holds), several = of(holding, 'user').some((l) => l.length > 1);
  if (open.length <= A_FEW || !several) return null;
  const n = (list) => sum(list, (a) => a.holds), most = (x, y) => n(y) - n(x);
  return h('ul', { class: 'cc-sums' }, of(holding, 'cluster').sort(most).map((list) => h('li', { key: list[0].cluster }, list[0].alone ? null : h('b', null, place(list[0])), h('span', null, heldBy(list).map((x) => `${num(x.n)} ${x.word}`).join('，')),
    h('ul', null, of(list, 'user').sort(most).map((l) => h('li', { key: l[0].user }, person(l[0]), h('b', null, num(n(l)))))))));
}

/* --------------------------------------------------------------- the open ones */

/* How much of the window the rows share out among them: what is not theirs, in rem. The fewer they are the higher they stand, up to a limit where the plate ends. */
const AROUND = 32, LISTED = 7, LINE = 2.4, BESIDE = 3, PART = { 2: '半张卡', 4: '四分之一张卡', 8: '八分之一张卡' };

function field(open, shut, scale) {
  const n = open.length, size = n <= 7 ? 'is-large' : n <= 14 ? 'is-middle' : 'is-small', lines = shut.length ? LISTED + LINE * Math.ceil(shut.length / BESIDE) : 0, at = (k) => ({ '--at': k * scale.cell / scale.most });
  const has = (is) => open.some(is), slices = [...new Set(open.filter((a) => a.holds && a.mig).map((a) => a.gb))], row = (cls, text) => h('li', { key: cls }, h('i', { class: cls }), text);
  return h('div', { class: classes('cc-field', size, has((a) => a.mine && ageOf(a) > 0.6 * scale.most) && 'is-tight'), style: { '--n': sum(open, (a) => Math.max(1, a.cards)), '--rest': AROUND + lines + 'rem' } },
    h('div', { class: 'cc-axis', 'aria-hidden': 'true' }, scale.marks.map((k) => h('span', { key: k, style: at(k) }, k ? `${num(k)} ${scale.word}` : '创建'))),
    h('ol', { class: 'cc-rows' }, open.map((a) => bar(a, scale))),
    h('ul', { class: 'legend cc-key' }, has((a) => a.holds && !a.mig) ? row('is-card', '一张卡') : null, slices.length ? row('is-share', slices.length > 1 ? '一份 MIG，越粗越大' : `一份 MIG，${PART[WHOLE / slices[0]] || slices[0] + ' GB'}`) : null, has((a) => !a.cards) ? row('is-bare', '没有卡') : null, has((a) => a.cards > a.holds) ? row('is-coming', '还没拿到卡') : null,
      row('is-cell', `一格一${scale.word}，从创建到现在`)));
}

/** A container: what it is called and whose it is, how long it has been there, and what it takes. */
function bar(a, scale) {
  const [value, unit] = ageParts(a), cells = ageOf(a) / scale.cell, lane = (i) => h('span', { key: i, class: !a.cards ? 'is-bare' : i >= a.holds ? 'is-coming' : null, style: { '--share': Math.min(1, a.gb / WHOLE) } }, Array.from({ length: Math.max(1, Math.ceil(cells - 0.01)) }, (_, k) => h('i', { key: k, style: { 'flex-grow': 100 * Math.min(1, Math.max(0.01, cells - k)) } })));
  return h('li', Object.assign({ key: a.id, class: classes('cc-row', a.mine && 'is-mine', !a.cards && 'has-none') }, told(() => tipOf(a))),
    h('div', { class: 'cc-who' }, h('b', { class: 'cc-name' }, longName(a.name)), h('span', { class: 'cc-of' }, person(a), place(a))),
    h('div', { class: 'cc-line' }, a.created ? h('div', { class: 'cc-bar', style: { '--at': ageOf(a) / scale.most } }, Array.from({ length: Math.max(1, a.cards) }, (_, i) => lane(i))) : null,
      h('b', { class: 'num cc-age' }, a.created ? value : '—', a.created ? h('i', null, unit) : null), h('span', { class: 'cc-equip' }, a.word !== '开着' ? h('b', null, a.word) : null, takes(a)), a.mine ? press(a) : null));
}

const takes = (a) => [a.cards ? `${num(a.cards)} ${a.mig ? '份 MIG' : '张卡'}` : '没有卡', equipment(a)].filter(Boolean).join('，');
const equipment = (a) => [a.cores ? num(a.cores) + ' 核' : null, a.memory ? num(a.memory) + ' GiB' : null].filter(Boolean).join(' ');
const command = (a) => containerCommand(a.id, a.open);

/** For one of mine the command that suspends or starts it. */
function press(a) {
  const { onfocus, onblur } = told(() => tipOf(a)), does = a.open ? '挂起' : '启动';
  return h('button', { type: 'button', class: 'cc-copy', 'aria-label': `${a.name}，${does}：复制命令`, 'data-nopicture': true, onfocus, onblur, onclick: () => copyText(command(a), '已复制，粘到终端里执行') }, icon('copy'), `${does}：复制命令`);
}

/* ------------------------------------------------------------- those that are not */

/** Mine first, and that they hold nothing; then those of the others. */
function lists(shut) {
  const part = (id, whose, list, after) => list.length ? h('section', { key: id, class: classes('is-' + id, list[0].alone && 'is-alone') }, h('h4', null, `${whose} ${num(list.length)} 个，${shutAs(list)}${after}`), h('ul', null, list.map(line))) : null, mine = shut.filter((a) => a.mine);
  return h('div', { class: classes('cc-shut', mine.length && mine.length < shut.length && 'is-both') }, part('mine', '我的', mine, '，不占卡'), part('others', '别人的', shut.filter((a) => !a.mine), ''));
}

/** The state of those that are not open where they have one in common. */
const shutAs = (list) => list.every((a) => a.word === list[0].word) ? list[0].word : '没开着';

/** When it was made, or its state where that is another one than suspended. */
const line = (a) => h('li', Object.assign({ key: a.id }, told(() => tipOf(a))), h('span', { class: 'cc-name' }, longName(a.name)), a.mine ? null : person(a), place(a),
  a.state !== 'SUSPENDED' ? h('span', { class: 'cc-odd' }, icon(a.sign), a.word) : h('span', null, a.created ? age(a) : null), a.mine ? press(a) : null);

function tipOf(a) {
  const rows = [['状态', a.word], a.cards ? [a.holds ? '占着' : a.open ? '在等' : '开着时占', `${num(a.holds || a.cards)} ${a.mig ? '份 MIG' : '张卡'}，${a.gb} GB`] : ['卡', '没有'], ['核和内存', equipment(a).replace(' 核 ', ' 核，')],
    a.total > 1 ? ['实例', `${num(a.ready)}/${num(a.total)} 个就绪`] : null, a.created ? ['创建', [when(a.created), beijing(a.created)].filter(Boolean).join('，')] : null, ['编号', a.id], ['规格', a.spec], a.priority && a.priority !== 'NORMAL' ? ['优先级', a.priority] : null];
  return { title: a.name, note: [a.mine ? '我' : a.user, a.alone ? null : clusterShort(a.cluster)].filter(Boolean).join('，'), rows: rows.filter((r) => r && r[1]).map(([name, value]) => ({ name, value })), foot: a.mine ? command(a) : null };
}
