/* 卡池: projects that hand each other the cards they have no use for. Which cards are lent, one wire per card; the few cards there are
 * only so many of; and who waits for the next one. When nothing is lent, what waits has the room, and when nothing waits either, the cards.
 *
 * Only what is in the pool counts here, for the figures as for the requests. The projects outside it are named, and that is all. */

import { h, classes, el, memo } from '../core/dom.js';
import { invalidate, local } from '../core/app.js';
import { state, use } from '../core/data.js';
import { average, byWork, cards, isIdle, SIGNS } from '../core/cards.js';
import { brief, clamp, isNum, join, listed, now, num, pct, spanParts, spanSec, sum, when } from '../core/format.js';
import { undoes } from '../core/keys.js';
import { bySlot, clusterShort, isDebug, project } from '../core/names.js';
import { asked, first, forecast, waiting } from '../core/queue.js';
import { go, hashFor, route, setArgs } from '../core/router.js';
import { isRunning, keyOf, tailOf, titleOf } from '../core/runs.js';
import { hideTip, ramp, showTip, themeVersion, timeTicks, told } from '../charts/core.js';
import { Exchange } from '../charts/exchange.js';
import { spark } from '../charts/small.js';
import { inkOn } from '../charts/wall.js';
import { levelIcon, longName, projectTag, rampKey, since, SUBMIT, swatch, WHERE } from '../parts/bits.js';
import { cardTip, requestTip } from '../parts/cards.js';
import { button } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { sockets } from '../parts/sockets.js';
import { table } from '../parts/table.js';

const HOUR = 3600;
const TURN = 6;                   // hours one project keeps the standard card while others wait for it
const DEBUG = 4, UNITS = 2;       // hours a job may run on a debug card, and how many of those cards a member can have
const SILENT = 600;               // seconds without a sign of a scheduler that are worth a warning; after 30 minutes it is out
const FEW = 3, ROOMY = 6;         // rows that share all the room there is, and that can be large ones
const PAIRS = 6;                  // pairs of projects whose last day is told one by one

/* Windows in which the lists have room for more than they need to say. */
const large = window.matchMedia('(min-width: 1600px)'), broad = window.matchMedia('(min-width: 1600px), (max-width: 1399px)');
for (const m of [large, broad]) m.addEventListener('change', invalidate);

const name = (id) => project(id).name;
const letGo = () => setArgs({ from: null, to: null });
const isBetween = (x, from, to) => (!from || x.from === from) && (!to || x.to === to);

export function view() {
  const s = state.snap;
  if (!s.pool) return h('section', { class: 'panel x-none' }, sockets('没有共用的卡池', { note: '几个项目的调度器共用一批卡时，这里会看到谁的卡在跑谁的任务', action: { text: '设置卡池目录', run: () => go('settings', { section: 'collect' }) } }));
  const c = cards(), on = memo('pool.read', [s, c.list, c.blind], () => read(s, c)), st = local('pool', { hot: null }), { from, to } = route.args;
  // A choice that no lent card meets any more has nothing left to say.
  const chosen = !!(from || to) && on.lent.some((x) => isBetween(x, from, to)), picked = memo('pool.picked', [from, to, chosen], () => chosen ? { from, to } : null);
  if (picked) undoes(letGo);
  return [board(on, c, picked, st), scarce(on, c), on.lent.length ? [lentOut(on, c, picked, st), inLine(on)] : on.queue.length ? sharers(on, c) : null];
}

/* ------------------------------------------------------------ who with whom */

/** The cards of the pool with whose they are and whom they work for, the projects that take part, what waits for them, and who stays outside. */
function read(s, c) {
  const { lines } = s.pool, home = (line) => { const l = lines.find((x) => x.line === line); return project((l && l.project) || line).id; };
  const all = c.list.slice().sort(c.blind ? (a, b) => b.age - a.age : byWork).map((x) => ({ key: x.key, card: x, from: project(x.project).id, to: project(x.serving || x.project).id }));
  const lent = all.filter((x) => x.from !== x.to).sort((a, b) => bySlot(project(a.from), project(b.from)) || bySlot(project(a.to), project(b.to))), filed = new Set(lines.map((l) => home(l.line)));
  // One that lends or is served without a file of its own has said nothing for so long that its file no longer counts.
  const gone = [...new Set(lent.flatMap((x) => [x.from, x.to]))].filter((id) => !filed.has(id)), members = [...filed, ...gone].map(project).sort(bySlot), isMember = (id) => filed.has(id) || gone.includes(id);
  const queue = waiting().filter((q) => isMember(project(q.project).id)).sort((a, b) => a.of.created - b.of.created), inside = all.filter((x) => isMember(x.from)), outs = new Map();
  for (const x of all) if (!isMember(x.from)) outs.set(x.from, (outs.get(x.from) || 0) + 1);
  const bands = members.map(({ id, name: called, color }) => {
    const waits = queue.filter((q) => project(q.project).id === id);
    return { id, name: called, color, home: inside.filter((x) => x.from === id && x.to === id).length, waits, asks: asked(waits).text };
  });
  return { s, home, inside, lent, queue, members, gone, bands, at: new Map(inside.map((x) => [x.key, x.card])), tiles: lent.map((x) => tileOf(x, c)), outs: [...outs].map(([id, n]) => ({ ...project(id), n })).sort(bySlot) };
}

function tileOf({ key, card, from, to }, c) {
  const known = isNum(card.util), said = c.blind ? '已跑 ' + spanSec(card.age * HOUR) : known ? `利用率 ${num(card.util)}%` : '还没采样';
  return { key, from, to, state: c.blind ? 'ok' : card.state, shade: c.shade(card), text: !c.blind && known ? num(card.util) : '', tail: tailOf(card.title), label: `${card.title}，${join(name(from), '的卡')}，${join('在跑', name(to), '的任务')}，${said}` };
}

/** What the cards of a list have in common: how hard they work, or how long they have run where that cannot be read. */
function common(some, blind) {
  const v = average(some, (x) => blind ? x.card.age : x.card.util), [value, unit] = !isNum(v) ? ['—', ''] : blind ? spanParts(v * 60) : [pct(v, 0), '%'];
  return { word: (some.length === 1 ? '' : '平均') + (blind ? '已跑' : '利用率'), known: isNum(v), value, unit, text: unit === '%' ? value + '%' : `${value} ${unit}`.trim() };
}

/* --------------------------------------------------------------- the board */

function board(on, c, picked, st) {
  const { lent, inside, bands, queue, tiles } = on, quiet = !lent.length, bare = quiet && !queue.length, few = bare && inside.length <= ROOMY, { tip, open } = ofCards(on), label = '谁的卡，在跑谁的任务';
  return panel({ id: 'exchange', class: classes('is-lead x-die', quiet && 'is-quiet', bare && 'is-bare'), name: '卡池', label, start: lead(on, c), table: inside.length ? () => figures(on, c) : null },
    h('div', { key: 'said', class: 'x-said' }, h('p', null, '几个项目共用一批卡：谁的卡空了，就先给别的项目跑'), quiet && !bare || !inside.length ? null : h('span', { key: 'ramp' }, c.blind ? '已跑' : '利用率', rampKey('0', c.blind ? '1 天' : '100%', ...c.ramp))),
    bare ? !inside.length ? sockets('任务开跑以后，这里会看到谁的卡在跑谁的任务', { note: SUBMIT, action: WHERE }) : few ? atWork(inside, c) : stock(on, c) : quiet ? ahead(queue) : h(Exchange, { key: 'x', class: 'x', label, rows: ['卡是谁的', '自己用的', '在跑谁的任务', '在排队'], bands, cards: tiles, ramp: c.ramp, picked, hot: st.hot,
      tip, tipOf: (from, to) => tipOf(lent, c, from, to), tipHome: (id) => tipHome(inside, c, id), tipWait: (id, key) => tipWait(on, id, key),
      onOpen: open, onHot: (key) => st.set({ hot: key }), onHome: (id) => go('wall', { project: id }), onWait: (id) => go('jobs', { project: id, state: 'queued' }),
      onPick: (from, to) => picked && (picked.from || null) === from && (picked.to || null) === to ? letGo() : setArgs({ from, to }) }),
    day(), foot(on, few ? bands.filter((b) => !b.home) : []));
}

/* A name in bold in the middle of a sentence: "奖励模型的", " Agent RL 的". */
const around = (whose, id) => [/^\w/.test(name(id)) ? ' ' : '', whose(id), /\w$/.test(name(id)) ? ' 的' : '的'];
const fact = (key, value, text, o) => h(o ? 'a' : 'p', { key, class: 'fact', ...o }, h('b', { class: classes('num', value === '—' && 'is-nil') }, value), h('span', null, text));

function lead({ inside, lent, members, queue }, c) {
  const n = lent.length, all = inside.length, used = common(n ? lent : inside, c.blind);
  return h('div', { class: 'lead' }, h('b', { class: classes('num big', !all && 'is-nil') }, num(n || all)),
    h('div', { class: 'lead-cap' }, h('small', null, n ? `卡池里一共 ${num(all)} 张` : members.length > 1 ? '卡池里一共' : '卡池里还没有别的项目'), n ? '张在给别的项目跑' : !all ? '张卡在用' : members.length < 2 ? '张卡在跑' : all > 1 ? '张卡，都在跑自己项目的任务' : '张卡，在跑自己项目的任务'),
    all ? fact('used', used.known ? [used.value, h('i', null, used.unit)] : used.value, (n ? '借出的卡' : '') + used.word) : null, next(queue));
}

/** The next card of the pool: one that starts by now, or when the first of all requests has likely begun; and whose it is, from 51% on. */
function next(queue) {
  const due = queue.filter((q) => q.of.phase === 'starting'), of = [...new Set(due.map((q) => project(q.project).id))], f = first(queue, forecast().eta), whose = (id) => h('b', { title: name(id) }, name(id));
  if (due.length) return fact('next', [num(sum(due, (q) => q.gpus)), h('i', null, '张')], of.length > 1 ? '正在启动' : ['正在启动，是', ...around(whose, of[0])], { href: '#spot' });
  if (!f) return null;
  const [n, unit] = spanParts(Math.max(1, f.p50)), at = now() + f.p50 * 60, [id, share] = f.share[0], part = (p) => p < 0.01 ? '不到 1%' : num(p * 100) + '%';
  return fact('next', [h('i', null, '约'), n, h('i', null, unit + '内')], ['下一张开跑', share > 0.995 ? ['，是', ...around(whose, id)] : share > 0.505 ? [`，${part(share)} 可能是`, ...around(whose, id)] : '，说不准是谁的'], { href: '#spot',
    ...told(() => ({ title: `一半可能在 ${when(at)} 前开跑`, at, rows: f.share.map(([one, p]) => ({ color: project(one).color, name: join('是', name(one), '的'), value: part(p) })), foot: queue.length > 1 ? `${num(queue.length)} 个请求里哪个先开跑都算，所以比单看一个要早` : null })) });
}

/** The projects that are not part of it, or have no card, and the schedulers: that they are there, or what follows when one is not. */
function foot({ s, home, gone, outs }, none) {
  const { lines } = s.pool, away = (l) => s.generated_at - l.at, oldest = Math.min(...lines.map((l) => l.at)), silent = lines.filter((l) => away(l) > SILENT), without = (id) => `没有它，${join(name(id), '的任务不会再交上去')}`;
  const newest = lines.map((l) => l.template || '').sort().pop(), behind = lines.filter((l) => l.template !== newest);
  const said = [
    ...gone.map((id) => ['critical', `${join(name(id), '的调度器 30 多分钟没动静')}，${without(id)}`]),
    ...silent.map((l) => ['warning', `${join(name(home(l.line)), '的调度器', spanSec(away(l)))}没动静，${without(home(l.line))}`]),
    ...(behind.length ? [['info', `${join(listed(behind.map((l) => name(home(l.line)))), '的调度器还是', listed([...new Set(behind.map((l) => l.template || '旧版'))]))}，别的是 ${newest}。借卡的新规则要两边都升级才管用`]] : [])];
  return h('div', { key: 'foot', class: 'x-foot-line' },
    none.length ? h('p', { key: 'none' }, join(listed(none.map((b) => b.name), 4), none.length > 4 ? '项目现在没有卡' : '现在没有卡')) : null,
    outs.length ? h('p', { key: 'outs' }, '不在卡池里，只跑自己的任务：', outs.map((p, i) => [i ? '，' : '', h('a', { key: p.id, href: hashFor('wall', { project: p.id }) }, p.name), ` ${num(p.n)} 张`])) : null,
    said.length ? said.map(([level, text], i) => h('p', { key: 'say' + i, class: 'is-said' }, levelIcon(level), text))
      : h('p', { key: 'lines', class: 'is-lines', ...told(() => ({ title: '调度器', note: '替我交任务的程序', rows: lines.map((l) => ({ color: project(home(l.line)).color, name: name(home(l.line)), value: spanSec(Math.max(0, now() - l.at)) + '前还在' })), foot: newest ? `都是 ${newest} 版` : null })) },
        '调度器是替我交任务的程序，', since(oldest, lines.length > 1 ? '都还在' : '还在')));
}

/** What was lent over the last day, or since it is written down, the largest first and all courses on one scale; nothing where the backend does not tell it. */
function day() {
  const { data } = use('/api/pool/history', { hours: 24 }, { every: 300 }), pairs = ((data && data.pairs) || []).filter((p) => p.gpu_hours >= 0.05).sort((a, b) => b.gpu_hours - a.gpu_hours);
  if (!pairs.length) return null;
  const span = data.coverage_from > data.from + 3600 ? `${when(data.coverage_from)} 起` : '近 24 小时';
  const shown = pairs.length > PAIRS ? pairs.slice(0, PAIRS - 1) : pairs, rest = pairs.slice(shown.length), top = Math.max(1, ...pairs.flatMap((p) => p.course || []).filter(isNum));
  const hours = (some) => h('b', { class: 'num' }, brief(sum(some, (p) => p.gpu_hours)), h('i', null, '卡时')), way = (p) => join(name(p.from), '借给', name(p.to));
  return h('div', { key: 'day', class: 'x-day' }, h('span', { class: 'x-day-name' }, span), h('ul', null,
    shown.map((p) => h('li', { key: p.from + '>' + p.to }, h('span', { title: way(p) }, way(p)), hours([p]), (p.course || []).filter(isNum).length > 6 ? spark(p.course, { w: 72, ht: 18, max: top, color: 'var(--m3)', line: true, label: `${way(p)} 的卡，${span}` }) : null)),
    rest.length ? h('li', { key: 'rest', ...told(() => ({ title: `${span}，另外借出的`, rows: rest.map((p) => ({ name: way(p), value: brief(p.gpu_hours) + ' 卡时' })) })) }, h('span', null, `另外 ${num(rest.length)} 对`), hours(rest)) : null));
}

/* ------------------------------------------------- what is said when pointed at */

const count = (n) => num(n) + ' 张';
const idleRow = (some) => { const n = some.filter((x) => isIdle(x.card)).length; return n ? { name: '没在算', value: count(n) } : null; };

/** About the cards that go from one project to another; one of the two may be missing. */
function tipOf(lent, c, from, to) {
  const some = lent.filter((x) => isBetween(x, from, to)), used = common(some, c.blind), others = from && to ? [] : [...new Set(some.map((x) => from ? x.to : x.from))];
  return { title: from && to ? join(name(from), '借给', name(to)) : from ? join(name(from), '借出的') : join(name(to), '借到的'), rows: [
    ...(others.length ? others.map((id) => ({ color: project(id).color, name: from ? join('给', name(id)) : join(name(id), '的'), value: count(some.filter((x) => (from ? x.to : x.from) === id).length) })) : [{ name: '卡', value: count(some.length) }]),
    { name: used.word, value: used.text }, idleRow(some)].filter(Boolean) };
}

/** About the cards of a project that do its own work. */
function tipHome(inside, c, id) {
  const some = inside.filter((x) => x.from === id && x.to === id), used = common(some, c.blind);
  return { title: join(name(id), '自己在用的'), rows: [{ name: '卡', value: count(some.length) }, { name: used.word, value: used.text }, idleRow(some)].filter(Boolean) };
}

/** About one request, or all of a project. */
function tipWait({ inside, bands }, id, key) {
  const { eta } = forecast(), { waits, asks } = bands.find((b) => b.id === id), one = waits.find((q) => q.key === key), f = first(waits, eta);
  return one ? requestTip(one, eta.get(key)) : { title: join(name(id), '在排队的'), rows: [{ name: '要的卡', value: asks }, { name: '现在在给它跑的', value: count(inside.filter((x) => x.to === id).length) },
    { name: '等得最久的', value: spanSec(now() - waits[0].of.created) }, { name: '下一张一半可能', value: f ? when(now() + f.p50 * 60) + ' 前开跑' : '说不准' }] };
}

/** About a scarce card: where the job is older than the turn of the project that has it now, it says since when that is. */
function tipUnit(card, who, from) {
  const box = cardTip(card);
  if (from > card.started + 60) box.appendChild(el('div', { class: 'tip-foot' }, `${join(name(who), '从', when(from))} 开始用这张卡`));
  return box;
}

function figures({ inside, members }, c) {
  const rows = members.flatMap((a) => members.map((b) => [a, b, inside.filter((x) => x.from === a.id && x.to === b.id)])).filter((r) => r[2].length);
  return { head: ['卡是谁的', '在跑谁的任务', { text: '卡', num: true }, { text: common([], c.blind).word, num: true }], rows: rows.map(([a, b, some]) => [a.name, b.name, some.length, common(some, c.blind).text]) };
}

/* -------------------------------------------------------------- cards as cells */

/** A card as a cell: as bright as it works, with its reading if there is room for it, or the sign of what it does instead. */
function cellOf(card, c, spoken) {
  const off = isIdle(card) || card.state === 'new', shade = off ? null : c.shade(card), fill = isNum(shade) ? ramp(...c.ramp)(shade) : null;
  return h('i', { key: card.key, 'data-key': card.key, class: classes('tile', off ? 'is-off' : !fill && 'is-none', card.state === 'new' && 'is-new'), style: { '--b': fill, '--on': fill && inkOn(fill) } }, off ? icon(SIGNS[card.state]) : spoken && isNum(card.util) ? num(card.util) : '');
}

/**
 * Cards side by side, or the places of requests. Those of every project have one width, so that `most` of them fit: a line that is longer means
 * more cards. The one that is pointed at tells about itself, and a click opens its run, whatever the row they stand in does.
 */
function cells(most, list, { tip, open }) {
  const key = (e) => { const cell = e.target.closest('[data-key]'); return cell && cell.dataset.key; };
  return h('span', { class: 'x-cells', style: { '--most': Math.max(1, most) },
    onpointermove: (e) => { const k = key(e); if (k) { e.stopPropagation(); showTip(e.currentTarget, e.clientX, e.clientY, tip(k)); } else hideTip(e.currentTarget); }, onpointerleave: (e) => hideTip(e.currentTarget),
    onclick: (e) => { const k = key(e); if (k) { e.stopPropagation(); open(k, e.currentTarget.closest('button, tr')); } } }, list);
}
const ofCards = ({ at }) => ({ tip: (key) => cardTip(at.get(key)), open: (key, node) => openRun(at.get(key).run, node) });
const ofRequests = ({ queue }) => { const find = (key) => queue.find((q) => q.key === key); return { tip: (key) => requestTip(find(key), forecast().eta.get(key)), open: (key, node) => openRun(find(key).of, node) }; };

/* ------------------------------------------- when nothing is lent: rows, at large */

/** The axis of time that rows have in common: where a moment stands on it, and the head with its hours, at most `most` of them. */
function axis(title, from, to, most, note) {
  const t = now(), x = (time) => clamp((time - from) / (to - from) * 100, 0, 100), pos = (time) => x(time).toFixed(2) + '%';
  const ticks = timeTicks(from, to, most, 1).map((k) => ({ ...k, off: Math.abs(x(k.t) - x(t)) })).filter((k) => k.off > 6.5 && x(k.t) < 97);
  return { x, pos, head: h('div', { key: 'axis', class: 'x-axis' }, h('h3', null, title),
    h('div', { class: 'x-times' }, ticks.map((k) => h('span', { key: k.t, class: k.off < 12 ? 'is-near' : null, style: { left: pos(k.t) } }, k.text)), h('b', { key: 'now', style: { left: pos(t) } }, '现在')), note ? h('p', null, note) : null) };
}
const sizeOf = (n) => n <= FEW ? 'is-few' : n > ROOMY && 'is-tight';
const rowsOf = (list) => h('ul', { key: 'rows', 'data-scroll': true, 'data-fade': true }, list);

/** What a row is about: its name, and below that the project with a few words. */
const who = (title, id, hollow, text) => h('span', { class: 'x-who' }, h('b', null, longName(title)), h('span', null, swatch(project(id).color, hollow), h('span', null, name(id)), text));

/** When a request is likely to begin: {at: the time by which half of those like it have, late: eight of ten, starting}. */
function startOf(q) {
  const f = forecast().eta.get(q.key), t = now(), starting = q.of.phase === 'starting';
  return { starting, at: starting ? t : f && isNum(f.p50) ? t + f.p50 * 60 : null, late: !starting && f && isNum(f.p80) ? t + f.p80 * 60 : null };
}
const sayStart = ({ starting, at }) => starting ? '启动中' : at === null ? '说不准' : ['约 ', h('b', { class: 'num' }, when(at)), ' 开跑'];

/**
 * Every request as a stretch of time: an outline from the moment it was handed in up to now, then hatched for as long as it may wait on, and
 * a place where it has begun in half of the cases, parted into the cards it asks for. A wait that is far longer than what is to come runs
 * out of the picture at the left.
 */
function ahead(queue) {
  const t = now(), rows = queue.map((q) => ({ q, ...startOf(q) })).sort((a, b) => (a.at ?? Infinity) - (b.at ?? Infinity));
  const on = Math.max(HOUR / 2, ...rows.map((r) => (r.late ?? t) - t)) * 1.06, back = Math.min(Math.max(...rows.map((r) => t - r.q.of.created)) * 1.04, on * 1.5), { x, pos, head } = axis('在等卡的', t - back, t + on, 12);
  return h('div', { key: 'ahead', class: classes('x-ahead', sizeOf(rows.length)) }, head,
    rowsOf(rows.map(({ q, starting, at, late }) => h('li', { key: q.key }, h('button', { type: 'button', onclick: (e) => openRun(q.of, e.currentTarget), ...told(() => requestTip(q, forecast().eta.get(q.key))) },
      who(q.title, q.project, true, `要 ${asked([q]).text}，等了 ${spanSec(t - q.of.created)}`),
      h('span', { class: 'x-lane' }, h('i', { key: 'now', class: 'is-now', style: { left: pos(t) } }), h('i', { key: 'was', class: classes('is-was', t - q.of.created > back && 'is-cut'), style: { left: pos(q.of.created), right: 100 - x(t) + '%' } }),
        late ? h('i', { key: 'may', class: 'is-may', style: { left: pos(t), right: 100 - x(late) + '%' } }) : null,
        at !== null ? h('span', { key: 'at', class: classes('x-asks', q.gpus > 1 && q.gpus <= 8 && 'is-parted'), style: { left: pos(at) } }, q.gpus > 8 ? h('i', { class: 'is-many' }, num(q.gpus)) : Array.from({ length: Math.max(1, q.gpus) }, (_, i) => h('i', { key: i }))) : null),
      h('span', { class: 'x-when' }, h('span', null, sayStart({ starting, at })), late ? h('small', null, `八成可能 ${when(late)} 前`) : null))))));
}

const NOBODY = '没有请求在排队';

/** A few cards, when nothing waits either: what each of them did in the last hours. */
function atWork(inside, c) {
  const t = now(), from = c.n ? c.from : t - 6 * HOUR, { x, pos, head } = axis('在用的', from, t, 6, NOBODY), drawn = memo('pool.courses', [inside, themeVersion()], () => new Map(inside.map(({ key, card }) => [key, course(card, c)])));
  return h('div', { key: 'work', class: classes('x-ahead is-work', sizeOf(inside.length), c.blind && 'is-blind') }, head,
    rowsOf(inside.map((one) => { const { key, card } = one, used = common([one], c.blind); return h('li', { key }, h('button', { type: 'button', onclick: (e) => openRun(card.run, e.currentTarget), ...told(() => cardTip(card)) },
      who(card.title, card.project, false, (card.gpus > 1 ? `第 ${num(card.gpu + 1)} 张，` : '') + (c.blind ? when(card.started) + ' 开跑' : '已跑 ' + spanSec(card.age * HOUR))),
      h('span', { class: 'x-lane' }, card.started > from && card.of.created < card.started ? h('i', { key: 'was', class: 'is-was', style: { left: pos(card.of.created), right: 100 - x(card.started) + '%' } }) : null,
        c.blind ? h('i', { key: 'ran', class: classes('is-ran', card.started < from && 'is-cut'), style: { left: pos(card.started), right: 0, background: ramp(...c.ramp)(c.shade(card)) } }) : drawn.get(key)),
      worked(used, isIdle(card) || card.state === 'new' ? working(card) : null))); })));
}

/** At the end of a row: how hard its cards work, or what one does instead. */
const worked = ({ known, value, unit, word }, instead) => h('span', { class: 'x-when' }, known ? h('span', null, h('b', { class: 'num' }, value), h('i', null, unit)) : null, instead || h('small', null, known ? word : '还没采样'));

/** The readings of a card as bars, as high and as bright as it worked, amber where it stood still, and a gap where there is none. */
function course({ hist, rests }, { ramp: [hue, last] }) {
  const all = hist.util, tint = ramp(hue, last);
  return h('svg', { key: 'course', class: 'x-course', viewBox: `0 0 ${Math.max(1, all.length)} 100`, preserveAspectRatio: 'none', 'aria-hidden': 'true' },
    all.map((v, i) => isNum(v) ? h('rect', { key: i, x: i + .08, y: 100 - Math.max(4, v), width: .84, height: Math.max(4, v), fill: rests[i] ? 'var(--warn)' : tint(Math.max(.1, v / 100)) }) : null));
}

/** Every project with its cards, when nothing waits either: they are all there is to see. */
function stock(on, c) {
  const { bands, inside } = on, rows = bands.map((b) => [b, inside.filter((x) => x.from === b.id)]), most = Math.max(...rows.map((r) => r[1].length));
  return h('div', { key: 'stock', class: 'x-ahead is-few is-stock' }, h('div', { key: 'axis', class: 'x-axis' }, h('h3', null, '在用的'), h('p', null, NOBODY)),
    rowsOf(rows.map(([b, some]) => { const n = some.length, used = common(some, c.blind); return h('li', { key: b.id }, h('button', { type: 'button', disabled: !n, onclick: () => go('wall', { project: b.id }), ...(n ? told(() => tipHome(inside, c, b.id)) : null) },
      h('span', { class: 'x-who' }, h('b', { title: b.name }, b.name), h('span', null, swatch(b.color), n ? '在用 ' + count(n) : '现在没有卡')), cells(most, some.map((x) => cellOf(x.card, c, most <= 16)), ofCards(on)), n ? worked(used) : null)); })));
}

/* ------------------------------------------------------------- the lists below */

/** In the place of a reading: that a card does nothing, or has only just begun. */
const working = (card) => h('span', { class: classes('x-off', isIdle(card) && 'is-idle') }, icon(SIGNS[card.state]), isIdle(card) ? '没在算' : '刚开跑');

/** The cards that are lent, all or those of the chosen way. */
function lentOut({ s, lent }, c, picked, st) {
  const { from, to } = picked || {}, rows = lent.filter((x) => isBetween(x, from, to)), begun = (x) => (s.pool.jobs[x.card.job] || {}).since, timed = lent.some((x) => isNum(begun(x)));
  return panel({ id: 'lent', title: '借出的卡', class: 'x-lent', note: !picked ? null : from && to ? join(name(from), '借给', name(to), '的') : from ? join(name(from), '的') : join('在跑', name(to), '的任务'), end: picked ? button('全部', letGo, { quiet: true }) : null },
    h('div', { class: 'x-scroll', 'data-scroll': true, 'data-fade': true }, table({ name: 'pool.lent', rows, rowHeight: 3, key: (x) => x.key, current: st.hot, onHover: (x) => st.set({ hot: x ? x.key : null }), onRow: (x, node) => openRun(x.card.run, node), columns: [
      { key: 'name', label: '任务', sort: (x) => x.card.title, cell: ({ card }) => card.gpus > 1 ? h('span', { class: 'x-one' }, longName(card.title), h('small', null, `第 ${num(card.gpu + 1)} 张`)) : longName(card.title) },
      large.matches ? { key: 'cluster', label: '集群', width: '7rem', sort: (x) => clusterShort(x.card.cluster), cell: (x) => clusterShort(x.card.cluster) } : null,
      { key: 'from', label: '卡是谁的', width: 'var(--who)', sort: (x) => name(x.from), cell: (x) => projectTag(x.from) },
      { key: 'to', label: '在跑谁的任务', width: 'var(--who)', sort: (x) => name(x.to), cell: (x) => projectTag(x.to) },
      timed ? { key: 'since', label: '已借', width: '7.6rem', num: true, sort: (x) => isNum(begun(x)) ? now() - begun(x) : null, cell: (x) => isNum(begun(x)) ? spanSec(now() - begun(x)) : null }
        : { key: 'began', label: '开跑', width: '8.4rem', num: true, sort: (x) => x.card.started, cell: (x) => when(x.card.started) },
      c.blind ? null : { key: 'util', label: '利用率', width: '7.4rem', num: true, sort: (x) => x.card.util, cell: ({ card }) => isIdle(card) || card.state === 'new' ? working(card) : isNum(card.util) ? [pct(card.util, 0), h('small', null, '%')] : null },
    ] })));
}

const HALF = '一半可能在这之前开跑';

/** What waits for a card, the one that starts first on top. */
function inLine({ queue }) {
  const start = new Map(queue.map((q) => [q, startOf(q)])), rows = queue.slice().sort((a, b) => (start.get(a).at ?? Infinity) - (start.get(b).at ?? Infinity)), waited = (q) => now() - q.of.created;
  return panel({ id: 'line', title: '在等卡的', class: 'x-line' }, h('div', { class: 'x-scroll', 'data-scroll': true, 'data-fade': true },
    table({ name: 'pool.line', rows, rowHeight: 3, key: (q) => q.key, onRow: (q, node) => openRun(q.of, node), empty: h('p', { class: 'none' }, '没有请求在排队'), columns: [
      { key: 'name', label: '任务', sort: (q) => q.title, cell: (q) => longName(q.title) },
      { key: 'project', label: '谁的', width: 'var(--who)', sort: (q) => name(q.project), cell: (q) => projectTag(q.project) },
      { key: 'gpus', label: '要几张', width: 'var(--few)', num: true, sort: (q) => q.gpus, cell: (q) => q.slices ? `${num(q.slices)} 份 MIG` : num(q.gpus) },
      broad.matches ? { key: 'waited', label: '等了', width: 'var(--span)', num: true, sort: waited, cell: (q) => spanSec(waited(q)) } : null,
      { key: 'at', label: '开跑', width: 'var(--start)', num: true, first: 'asc', hint: HALF, sort: (q) => start.get(q).at, cell: (q) => { const { starting, at } = start.get(q); return starting ? '启动中' : at === null ? '说不准' : h('span', { title: HALF }, `约 ${when(at)}`); } },
    ] })));
}

/** The projects of the pool, when nothing goes from one to another: a cell for every card, and an outline for every request, as wide as what it asks for. */
function sharers(on, c) {
  const { s, home, inside, bands } = on, { lines } = s.pool, rows = bands.map((b) => ({ ...b, some: inside.filter((x) => x.from === b.id), all: sum(b.waits, (q) => q.gpus || 1), line: lines.find((l) => home(l.line) === b.id) }));
  const most = Math.max(...rows.map((b) => b.some.length)), asks = Math.max(...rows.map((b) => b.all)), marks = (n, text, line) => h('span', { class: 'x-bits' }, h('span', { class: n ? null : 'is-nil' }, text), n ? line() : null);
  return panel({ id: 'sharers', title: '卡池里的项目', class: 'x-lent is-all' }, h('div', { class: 'x-scroll', style: { '--high': clamp(21.6 / rows.length, 4, 7.2).toFixed(1) + 'rem' }, 'data-scroll': true, 'data-fade': true },
    table({ name: 'pool.sharers', rows, rowHeight: 4, key: (b) => b.id, onRow: (b) => go('wall', { project: b.id }), columns: [
      { key: 'name', label: '项目', sort: (b) => b.name, cell: (b) => projectTag(b.id) },
      { key: 'n', label: '在用', width: '31%', sort: (b) => b.some.length, cell: (b) => marks(b.some.length, count(b.some.length), () => cells(most, b.some.map((x) => cellOf(x.card, c)), ofCards(on))) },
      { key: 'used', label: common([], c.blind).word, width: '13%', num: true, sort: (b) => average(b.some, (x) => c.blind ? x.card.age : x.card.util), cell: (b) => { const { known, value, unit } = common(b.some, c.blind); return known ? [value, h('small', null, unit)] : null; } },
      { key: 'waits', label: '在排队', width: '25%', sort: (b) => b.all, cell: (b) => marks(b.all, b.asks, () => cells(asks, b.waits.map((q) => h('i', { key: q.key, 'data-key': q.key, class: 'is-asked', style: { '--n': q.gpus || 1 } })), ofRequests(on))) },
      { key: 'line', label: '调度器', width: '15%', num: true, sort: (b) => b.line && b.line.at, cell: (b) => b.line ? since(b.line.at, '还在') : null },
    ] })));
}

/* -------------------------------------------------------- the scarce ones */

/** My standard card and the debug cards, those that nobody uses with a name only: {what, title, run, card, who, since, hours}. A job without a card takes none. */
function unitsOf({ s, home, inside }, c) {
  const jobs = s.jobs.filter((j) => j.mine && isRunning(j) && (j.gpus > 0 || j.mig > 0)), k = s.pool.standard, some = (j) => j.gpus > 1 ? ` ${num(j.gpus)} 张` : '';
  const unit = (what, j, hours) => ({ what, title: titleOf(j), run: keyOf(j), slice: !j.gpus, card: c.list.find((x) => x.job === j.name), who: project(j.serving || j.project).id, since: j.started, hours });
  const own = jobs.filter((j) => k ? j.name === k.job : j.quota === 'RESERVED' && !isDebug(j.cluster)), debug = jobs.filter((j) => isDebug(j.cluster) && !own.includes(j)), out = own.map((j) => unit('标准卡' + some(j), j, 0));
  if (k) out.splice(0, out.length, { ...(out[0] || { title: k.job, card: null }), what: '标准卡', who: home(k.serving || k.owner), since: k.since || (out[0] || {}).since, hours: TURN });
  else if (!out.length && s.config.reserved_quota_gpus > 0) out.push({ what: '标准卡' });
  if (!(s.clusters || []).some((x) => isDebug(x.name))) return out;
  out.push(...debug.map((j) => unit(j.gpus ? '调试卡' + some(j) : '切分的调试卡', j, DEBUG)));
  for (let n = sum(debug, (j) => j.gpus || j.mig); n < UNITS; n++) out.push({ what: '调试卡' });
  return out;
}

function scarce(on, c) {
  const units = unitsOf(on, c), alone = units.length < 2;
  return units.length ? panel({ id: 'scarce', title: alone ? units[0].what : '标准卡和调试卡', class: 'x-scarce' }, h('p', { class: 'x-under' }, `不会被收回，一共就这${alone ? '一' : '几'}张`), h('ul', { class: classes('x-units', alone ? 'is-one' : units.length > 3 && 'is-many'), 'data-scroll': units.length > 3, 'data-fade': units.length > 3, style: { '--n': units.length } }, units.map((x, i) => h('li', { key: i }, x.who ? inUse(x, alone ? x.title : x.slice && units.length > 3 ? '调试卡' : x.what, c)
    : h('div', { class: 'x-unit' }, h('i', { class: 'x-place' }), alone ? null : h('b', null, x.what), h('span', { class: 'x-by' }, '没人用')))))) : null;
}

function inUse({ title, run, slice, card, who, since: from, hours }, what, c) {
  const end = from + hours * HOUR, late = now() >= end;
  const until = !hours || !isNum(from) ? null : hours === TURN ? late ? '已满 6 小时，别的项目一等就换过去' : `${when(end)} 以后，别的项目在等就换过去` : late ? '已满 4 小时，马上结束' : `最晚 ${when(end)} 结束`;
  return h('button', { type: 'button', class: 'x-unit', title: card ? null : title, onclick: (e) => openRun(run, e.currentTarget), disabled: !run, ...(card ? told(() => tipUnit(card, who, from)) : null) },
    card ? cellOf(card, c, true) : h('i', { key: 'none', class: classes('tile', slice ? 'is-slice' : 'is-none') }, slice ? 'MIG' : ''),
    h('b', null, longName(what)), h('span', { class: 'x-by' }, projectTag(who), isNum(from) ? h('span', null, now() - from < 60 ? '刚开始用' : `用了 ${spanSec(now() - from)}`) : null), until ? h('span', { class: 'x-until' }, until) : null,
    hours && isNum(from) ? h('span', { class: 'x-turn', 'aria-hidden': 'true' }, Array.from({ length: hours }, (_, i) => h('i', { key: i, style: { '--k': clamp((now() - from) / HOUR - i, 0, 1).toFixed(2) } }))) : null);
}
